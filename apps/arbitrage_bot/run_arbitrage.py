# apps/arbitrage_bot/run_arbitrage.py
# --------------------------------------------------------------
# Automated BBX arbitrage scanner (thin wrapper over core.pipeline).
#
# Pipeline:
#   1) core.pipeline.run_scan  (Algolia -> REST -> GraphQL -> thresholds)
#   2) Deduplicate against prior notifications
#   3) Slack notify with compact summary
# --------------------------------------------------------------

import sys
from pathlib import Path

# Ensure the project root is on sys.path so "core" is importable
# when calling: python3 apps/arbitrage_bot/run_arbitrage.py
ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import os
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from core.pipeline import ScanConfig, run_scan
from core.slack import send_slack_message
from core.notification_state import (
    load_notification_state,
    save_notification_state,
    filter_new_or_improved,
)

# --------------------------------------------------------------
# PARAMETERS
# --------------------------------------------------------------

# Lookback window for Algolia "new_to_bbx" facet.
# Maps to "1 Day", "2 Days", "3 Days", "7 Days".
# "1 Day" is a calendar-day bucket, not a rolling 24 hours: it empties
# overnight (435 listings at 22:17 on 9 Dec 2026, 18 at 08:17 next morning),
# so anything listed after the last evening run was never scanned. "2 Days"
# keeps yesterday's listings in view; dedup state stops repeat alerts.
LOOKBACK_DAYS = 2

CONFIG = ScanConfig(
    days_label=f"{LOOKBACK_DAYS} Day" if LOOKBACK_DAYS == 1 else f"{LOOKBACK_DAYS} Days",
    colour_choice="Any",
    price_bands=None,
    bottle_format=None,
    min_pct_market=15.0,
    min_pct_last=15.0,
    min_pct_next=15.0,
    min_case_price=1.0,
    max_case_price=999.0,      # per case
    bottle_volume_ml=750,      # 75cl bottles only, any case size
)

# No alerts between 23:00 and 08:00 UK time. GitHub starts scheduled runs hours
# late, so a trigger meant for the evening can fire overnight. Applies to
# scheduled triggers only (ARBITRAGE_SCHEDULED=1); manual runs always go ahead.
# Overnight listings are picked up by the first run after 08:00 (the Algolia
# lookback spans yesterday as well, and nothing is marked notified while skipped).
QUIET_START_HOUR = 23
QUIET_END_HOUR = 8
LONDON = ZoneInfo("Europe/London")


def in_quiet_hours(now_utc: datetime) -> bool:
    hour = now_utc.astimezone(LONDON).hour
    return hour >= QUIET_START_HOUR or hour < QUIET_END_HOUR


# bbr.com's pricing endpoint times out around 10:17-10:30 UTC (failed scans on
# 15, 16, 17 and 20 Dec 2026, all fine in the minutes either side), so scheduled
# triggers in 10:00-10:59 UTC are skipped. UTC, not UK time: the cause is
# unknown, so it is not assumed to follow daylight saving. Scheduled triggers
# only; the 11:17 run covers the same listings.
BLACKOUT_UTC_HOUR = 10


def in_blackout(now_utc: datetime) -> bool:
    return now_utc.astimezone(timezone.utc).hour == BLACKOUT_UTC_HOUR


# Slack formatting limits
MAX_WINES_PER_ALERT = 20

# When True: print Slack messages locally but do not send
DRY_RUN = False

# Path for persistent notification state (used locally; CI uses S3)
STATE_FILE = ROOT_DIR / "data" / "arbitrage_state.json"

# GraphQL payload template
PAYLOAD_FILE = ROOT_DIR / "data" / "payload.json"

# Re-notification interval when ask is unchanged (in days)
REMINDER_INTERVAL_DAYS = 7

# A scheduled scan that priced less than this fraction of the discovered book
# is treated as failed: acting on partial data risks missing new opportunities
# (and, for a future full-book sweep, falsely marking listings gone).
REQUIRED_COVERAGE = 0.95

# Control whether we send "no new or improved opportunities" messages.
SEND_EMPTY_ALERTS = False


def get_algolia_credentials():
    """
    Read Algolia credentials from environment variables (local CLI or
    GitHub Actions). Requires ALGOLIA_APP_ID and ALGOLIA_API_KEY.
    """
    app_id = os.environ.get("ALGOLIA_APP_ID")
    api_key = os.environ.get("ALGOLIA_API_KEY")

    if not app_id or not api_key:
        raise RuntimeError(
            "Algolia credentials not found in environment. "
            "Set ALGOLIA_APP_ID and ALGOLIA_API_KEY before running."
        )
    return app_id, api_key


# --------------------------------------------------------------
# Slack message builder
# --------------------------------------------------------------

def _pct(value):
    """A discount for display; n/a when it can't be computed (no last trade,
    or no competing offer for next)."""
    return "n/a" if value is None else f"{value}%"


def _gbp(value):
    """£342 for whole pounds, £342.50 otherwise."""
    value = float(value)
    return f"£{value:,.0f}" if value.is_integer() else f"£{value:,.2f}"


def _summary_line(candidates):
    """First line for a multi-candidate alert: the best actual figure for each
    metric (each maximum taken on its own, so they may be different wines)."""
    def best(key):
        values = [c[key] for c in candidates if c.get(key) is not None]
        return _pct(max(values)) if values else "n/a"

    return (
        f"BBX arbitrage: {len(candidates)} candidates, best mkt {best('pct_market')}"
        f" / last {best('pct_last')} / next {best('pct_next')}"
    )


def format_slack_message(candidates, suppressed=None):
    """
    Build a compact Slack message summarising candidates.

    Parameters
    ----------
    candidates : list[dict]
        Candidates that will be notified this run.
    suppressed : list[dict] or None
        Candidates that were suppressed due to deduplication rules.
    """
    suppressed = suppressed or []
    suppressed_count = len(suppressed)

    if not candidates:
        base = "BBX arbitrage scan: no new or improved opportunities found."
        if suppressed_count:
            return (
                f"{base}\n"
                f"(Suppressed {suppressed_count} previously-notified opportunities this run.)"
            )
        return base

    # Best first, so the top line (the notification preview) is the strongest.
    candidates = sorted(candidates, key=lambda c: c["pct_market"], reverse=True)
    lines = [_summary_line(candidates)] if len(candidates) > 1 else []
    for i, c in enumerate(candidates[:MAX_WINES_PER_ALERT], start=1):
        # The BBX name usually already carries vintage and region; repeat them
        # only when it doesn't, so the price figures reach the preview sooner.
        details = [
            str(v) for v in (c.get("vintage"), c.get("region"))
            if v and str(v) not in (c.get("name") or "")
        ] + [c.get("case_format", "N/A")]
        prefix = f"{i}. " if len(candidates) > 1 else ""
        line = (
            f"{prefix}{c['name']} ({', '.join(details)}) - "
            f"{_gbp(c['ask'])} ask | {_gbp(c['mkt'])} mkt ({c['pct_market']}%) | "
            f"last {_pct(c['pct_last'])} | next {_pct(c['pct_next'])} - {c['url']}"
        )
        wine_searcher_url = c.get("wine_searcher_url")
        if wine_searcher_url:
            line += f" | {wine_searcher_url}"
        lines.append(line)

    if len(candidates) > MAX_WINES_PER_ALERT:
        lines.append(f"... and {len(candidates) - MAX_WINES_PER_ALERT} more.")

    if suppressed_count:
        lines.append(
            f"(Suppressed {suppressed_count} previously-notified opportunities this run.)"
        )

    return "\n".join(lines)


# --------------------------------------------------------------
# Entry point
# --------------------------------------------------------------

def main():
    logging.basicConfig(level=logging.INFO)
    if os.environ.get("ARBITRAGE_SCHEDULED") == "1":
        now = datetime.now(timezone.utc)
        if in_quiet_hours(now):
            logging.info("Quiet hours (23:00-08:00 UK time); skipping this scheduled trigger.")
            return
        if in_blackout(now):
            logging.info("BBR pricing blackout (10:00-10:59 UTC); skipping this scheduled trigger.")
            return
    logging.info("Starting BBX arbitrage scan...")

    app_id, api_key = get_algolia_credentials()

    # 1) Load prior notification state
    state = load_notification_state(STATE_FILE)

    # 2) Run the shared scan pipeline
    outcome = run_scan(app_id, api_key, CONFIG, payload_path=PAYLOAD_FILE)

    # 2a) Refuse to act on an incomplete scan. Raising here fails the job (and
    #     fires the workflow's Slack failure alert) instead of silently sending
    #     alerts derived from a fraction of the book.
    if outcome.coverage < REQUIRED_COVERAGE:
        raise RuntimeError(
            f"Scan coverage {outcome.coverage:.1%} below required "
            f"{REQUIRED_COVERAGE:.0%} ({outcome.failed_skus}/{outcome.expected_skus} "
            f"SKUs in failed REST batches); not sending partial alerts."
        )

    # 2b) Transport can succeed (no failed batches -> 100% coverage) while the
    #     REST endpoint returns pricing for nothing — e.g. its response shape or
    #     auth changed and every SKU comes back empty. Total wipeout is
    #     unambiguously broken, so fail rather than report "no opportunities".
    #     (Finer pricing-rate anomaly detection needs a baseline, which the
    #     Phase 1 history store will provide.)
    if outcome.expected_skus > 0 and outcome.priced_skus == 0:
        raise RuntimeError(
            f"REST returned no pricing for any of {outcome.expected_skus} SKUs "
            f"despite {outcome.coverage:.0%} transport coverage; endpoint may have "
            f"changed. Not sending."
        )

    # 3) Apply deduplication rules
    notified, suppressed, new_state = filter_new_or_improved(
        outcome.candidates,
        state,
        reminder_days=REMINDER_INTERVAL_DAYS,
    )

    # 4) Build Slack message
    msg = format_slack_message(notified, suppressed)

    # 5) Dry run: report only. Never send, never persist — otherwise a dry run
    #    would mark opportunities as notified and suppress the real alert.
    if DRY_RUN:
        print(msg)
        return

    # 6) Deliver, then persist state ONLY on a confirmed send. filter_new_or_improved
    #    only changes state for candidates it puts in `notified`, so when there is
    #    nothing to notify there is nothing new to persist. Persisting before Slack
    #    confirms would mark these SKUs notified and suppress them for
    #    REMINDER_INTERVAL_DAYS even though the alert never arrived.
    if notified:
        if not send_slack_message(msg):
            raise RuntimeError(
                "Slack rejected the alert; not persisting notification state so "
                "these opportunities re-alert on the next run."
            )
        save_notification_state(STATE_FILE, new_state)
    elif SEND_EMPTY_ALERTS:
        # No opportunities and no state change; a delivery failure here is not
        # data-corrupting, so it need not fail the job.
        send_slack_message(msg)


if __name__ == "__main__":
    main()
