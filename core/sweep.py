"""
Daily sweep orchestration: fetch full book → extract entities → diff → atomic commit.

This module is the bridge between the API-fetching pipeline and the persistent
scan store. It does not handle DB connections or entry-point concerns (env vars,
error reporting) — those belong in the caller (apps/daily_sweep/run_sweep.py).
"""
from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

from core.db import bootstrap_schema, placeholder
from core.fetch_listings import FetchResult, fetch_biddable_universe
from core.models import (
    ObservationEvent,
    Offer,
    Product,
    Sku,
    bottle_volume_to_ml,
    format_code_from,
    _now_utc,
)
from core.pipeline import fetch_rest_pricing_full
from core.slack import send_slack_message
from core.store import (
    commit_sweep,
    diff_offers,
    diff_products,
    diff_skus,
    get_last_completed_run_finished_at,
    load_current_offers,
    load_current_products,
    load_current_skus,
    mark_run_failed,
    load_rest_checks,
    prune_observation_events,
    start_run,
    update_run_discovery,
    update_run_rest,
    update_run_wave_pricing,
)

from core.publication import (next_rotation_bucket, publish_run, save_stages, sweep_lock)
from core.sweep_metrics import finish_metrics, snapshot
from core.store import _is_ambiguous_transport_failure

log = logging.getLogger(__name__)

REST_COVERAGE_THRESHOLD = 0.80
BIDDABLE_FULL_BOOK_SCOPE = "biddable_full_book"
REST_FRESHNESS_MAX_AGE_DAYS = 30
OBSERVATION_RETENTION_DAYS = 30


def apply_observation_retention(conn, run_id: str, now: str) -> dict:
    """Delete observation events older than the retention window.

    Non-fatal: the sweep's source data and caches are already committed and
    correct, so a failure only alerts. The workflow's own Slack alert fires
    only when the job fails, so this sends its own message.
    """
    # Midnight UTC, so each night's batch (all stamped ~21:45) is deleted on the
    # sweep 30 days later whatever minute it finishes. A time-of-day cutoff left
    # empty nights, and an empty scan of the table can exceed the 5s statement
    # timeout. Events are kept for 30-31 days.
    cutoff = (
        datetime.fromisoformat(now).astimezone(timezone.utc)
        .replace(hour=0, minute=0, second=0, microsecond=0)
        - timedelta(days=OBSERVATION_RETENTION_DAYS)
    ).isoformat()
    try:
        result = prune_observation_events(conn, cutoff)
    except Exception as exc:
        log.exception("Observation event retention failed after sweep %s", run_id)
        message = (
            f"BBX sweep {run_id}: source data committed, but observation event "
            f"retention failed ({type(exc).__name__}). Retention is incomplete; "
            "inspect the committed batch counts and backlog before retrying."
        )
        if not send_slack_message(message):
            log.warning("Retention failure alert for sweep %s was not delivered", run_id)
        return {**getattr(exc, "retention_progress", {}), "error": type(exc).__name__,
                "connection_uncertain": _is_ambiguous_transport_failure(exc)}
    log.info("Retention: %s", result)
    if result["budget_exhausted"]:
        log.warning("Retention backlog remains after the run budget: %s", result)
    return result


# ---------------------------------------------------------------------------
# Phase 4 Step 6: wave-pricing selection for the biddable universe.
#
# Wired into run_daily_sweep below (Option A: discovery source swapped to
# fetch_biddable_universe, REST pricing tiered by _is_listed_hit). See
# update_run_wave_pricing in core/store.py for the persisted auditability,
# and docs/PHASE3-4-IMPLEMENTATION.md Step 6 for the full design and the
# Option A/B trade-off this was decided against.
#
# index_last_update is UNVERIFIED as a price-change signal (it may move
# only on catalogue metadata, not on bid/price changes -- see the Step 6
# doc). That's exactly why delta selection always runs and is reported
# (delta_changed/shadow_only) regardless of delta_enabled: the intent is to
# compare it against real observed price changes on the already-fully-priced
# listed book for at least a week before it's allowed to affect what gets
# REST-priced.
# ---------------------------------------------------------------------------

# prod_biddable's index_last_update stamp, e.g. "23-07-2026 1pm" -- day-month
# -year, no zero-padding guaranteed, hour with am/pm and no minutes shown.
# NOT lexically sortable -- always compare parsed datetimes, never the raw
# strings (e.g. "9pm" > "10am" as strings, backwards from the actual times).
_INDEX_LAST_UPDATE_FORMAT = "%d-%m-%Y %I%p"


def parse_index_last_update(raw: Optional[str]) -> Optional[datetime]:
    """Parse prod_biddable's index_last_update stamp.

    Returns None for missing or unparseable input rather than raising -- a
    record with no usable stamp simply can't be delta-selected; that's a
    normal outcome, not a fatal error worth crashing a sweep over.
    """
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip().upper(), _INDEX_LAST_UPDATE_FORMAT)
    except ValueError:
        return None


def _parse_run_finished_at(
    raw: Optional[Union[str, datetime]],
) -> Optional[datetime]:
    """Normalise scan_runs.finished_at into a naive UTC datetime.

    SQLite returns the stored ISO8601 text, while psycopg2 decodes Postgres
    TIMESTAMPTZ columns to timezone-aware datetime objects. index_last_update
    carries no timezone info at all, so the comparison remains approximate
    around BST transitions. That is acceptable for delta selection, which
    only needs "roughly since last time", not a hard audit boundary.
    """
    if not raw:
        return None
    dt = raw if isinstance(raw, datetime) else datetime.fromisoformat(raw)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _index_last_update_flagged(
    hits: List[Dict[str, Any]],
    last_run_finished_at: Optional[datetime],
) -> Set[str]:
    """parent_skus whose index_last_update is newer than last_run_finished_at.

    Unlike select_biddable_rest_pricing, this makes no rotation/tiering
    decision -- it just answers "did Algolia's timestamp move since we last
    looked", so it's reusable over the LISTED tier too (external review,
    2026-07-24): select_biddable_rest_pricing is only ever called on
    unlisted_hits, so shadow-mode's delta_changed/shadow_only counts have no
    ground truth to check themselves against -- the listed tier is always
    fully REST-priced and diffed, so it's the one place we actually know
    whether a price changed. See run_daily_sweep's use of this for the
    listed tier, and docs/PHASE3-4-IMPLEMENTATION.md Step 6 for the query
    this is meant to feed once a week or so of data has accumulated.
    """
    if last_run_finished_at is None:
        return set()
    flagged: Set[str] = set()
    for hit in hits:
        psku = hit.get("parent_sku")
        if not psku:
            continue
        changed_at = parse_index_last_update(hit.get("index_last_update"))
        if changed_at is not None and changed_at > last_run_finished_at:
            flagged.add(str(psku))
    return flagged


# Fifteen successful source commits cover the book: 15 days at the nightly
# cadence (from 10 December 2026; 30 days at the earlier two-day cadence).
# Missed nights and failed source attempts do not skip a bucket.
ROTATION_BUCKETS = 15


def _sku_rotation_bucket(parent_sku: str, total_buckets: int = ROTATION_BUCKETS) -> int:
    """Stable bucket assignment for a parent_sku.

    Deliberately not Python's built-in hash(): string hashing is salted per
    process (PYTHONHASHSEED) for security reasons, so the same SKU would
    land in a different bucket every time the sweep process restarts --
    exactly wrong for a rotation meant to cycle predictably over 30 days.
    """
    digest = hashlib.sha256(parent_sku.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") % total_buckets


@dataclass
class RestPricingPlan:
    """Which parent_skus to REST-price this run, and why.

    delta_changed/shadow_only are always computed regardless of
    delta_enabled, so the shadow-logging comparison this step exists for can
    run continuously without waiting for the flag to flip.
    """
    to_price: List[str]
    rotation_selected: Set[str]
    overdue_selected: Set[str]
    delta_changed: Set[str]
    shadow_only: Set[str]   # what delta would add beyond rotation/overdue
    delta_enabled: bool


def _rest_check_is_overdue(
    raw: Any,
    *,
    run_date: str,
    max_age_days: int = REST_FRESHNESS_MAX_AGE_DAYS,
) -> bool:
    """Whether a parent needs a REST freshness catch-up.

    Missing and unparseable timestamps are treated as overdue. Postgres
    returns TIMESTAMPTZ as datetime while SQLite stores ISO8601 text, so both
    forms are accepted. A check becomes overdue once it is more than
    max_age_days old; the deterministic rotation remains the normal path at
    exactly 30 days.
    """
    if raw is None:
        return True
    try:
        checked_at = (
            raw
            if isinstance(raw, datetime)
            else datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        )
    except (TypeError, ValueError):
        return True
    cutoff = date.fromisoformat(run_date) - timedelta(days=max_age_days)
    return checked_at.date() < cutoff


def select_biddable_rest_pricing(
    hits: List[Dict[str, Any]],
    *,
    last_run_finished_at: Optional[datetime],
    run_date: str,
    delta_enabled: bool = False,
    rotation_buckets: int = ROTATION_BUCKETS,
    rotation_bucket: int = 0,
    last_rest_checked_at_by_parent: Optional[Dict[str, Any]] = None,
) -> RestPricingPlan:
    """
    Decide which parent_skus to REST-price this run: a rotating slice of the
    whole discovered book (always), overdue or never-checked parents (always),
    plus index_last_update-driven deltas (only once delta_enabled=True).

    last_run_finished_at=None (e.g. no prior completed run to compare
    against) means no delta selection is possible -- delta_changed stays
    empty rather than treating "no baseline" as "everything changed".
    """
    if not 0 <= rotation_bucket < rotation_buckets:
        raise ValueError("Rotation bucket outside the configured cycle")
    bucket = rotation_bucket
    rotation_selected: Set[str] = set()
    overdue_selected: Set[str] = set()
    delta_changed: Set[str] = set()

    for hit in hits:
        psku = hit.get("parent_sku")
        if not psku:
            continue
        psku = str(psku)

        if _sku_rotation_bucket(psku, rotation_buckets) == bucket:
            rotation_selected.add(psku)

        if (
            last_rest_checked_at_by_parent is not None
            and _rest_check_is_overdue(
                last_rest_checked_at_by_parent.get(psku),
                run_date=run_date,
            )
        ):
            overdue_selected.add(psku)

        if last_run_finished_at is not None:
            changed_at = parse_index_last_update(hit.get("index_last_update"))
            if changed_at is not None and changed_at > last_run_finished_at:
                delta_changed.add(psku)

    to_price = rotation_selected | overdue_selected
    if delta_enabled:
        to_price |= delta_changed

    return RestPricingPlan(
        to_price=sorted(to_price),
        rotation_selected=rotation_selected,
        overdue_selected=overdue_selected,
        delta_changed=delta_changed,
        shadow_only=delta_changed - rotation_selected - overdue_selected,
        delta_enabled=delta_enabled,
    )


def _determine_final_status(algolia_complete: bool, rest_coverage: float) -> str:
    if algolia_complete and rest_coverage >= REST_COVERAGE_THRESHOLD:
        return "completed"
    return "partial"


def _extract_products(hits: List[Dict[str, Any]]) -> Dict[str, Product]:
    products: Dict[str, Product] = {}
    for hit in hits:
        psku = hit.get("parent_sku")
        if not psku:
            continue
        psku = str(psku)
        if psku not in products:
            products[psku] = Product.from_algolia_hit(hit)
    return products


def _extract_skus(
    rest_data: Dict[str, List[Dict[str, Any]]],
) -> Dict[str, Sku]:
    skus: Dict[str, Sku] = {}
    for parent_sku, entries in rest_data.items():
        for entry in entries:
            sku = Sku.from_rest_entry(parent_sku, entry)
            key = f"{sku.parent_sku}|{sku.format_code}"
            skus[key] = sku
    return skus


# prod_product (fetch_listings) is a per-LISTING index -- objectID is the
# bbx_listing_id, and each record denormalises the full sibling-offer list
# for its parent_sku under purchase_options[]. prod_biddable
# (fetch_biddable_universe) is per-PRODUCT -- objectID is the parent_sku,
# and live listings for that product live under bbx_listings[] instead.
# Confirmed live 2026-07-24: the inner shape (case_size, bottle_volume,
# bbx_listing_id, prices.price_per_case_exact) is identical either way, only
# the array's key differs.
def _hit_listing_options(hit: Dict[str, Any]) -> List[Dict[str, Any]]:
    return hit.get("purchase_options") or hit.get("bbx_listings") or []


def _is_listed_hit(hit: Dict[str, Any]) -> bool:
    """True if this Algolia hit carries at least one live BBX listing --
    the tiering test for Phase 4 wave pricing (see run_daily_sweep):
    listed parent_skus are always REST-priced in full; unlisted ones go
    through select_biddable_rest_pricing."""
    return bool(_hit_listing_options(hit))


def _extract_offers(
    hits: List[Dict[str, Any]],
    known_format_codes: Dict[str, Set[str]],
) -> Dict[str, Offer]:
    offers: Dict[str, Offer] = {}
    for hit in hits:
        psku = hit.get("parent_sku")
        if not psku:
            continue
        psku = str(psku)
        for opt in _hit_listing_options(hit):
            if "bbx_listing_id" not in opt:
                continue
            codes = known_format_codes.get(psku)
            offer = Offer.from_purchase_option(psku, opt, known_format_codes=codes)
            if offer.price_per_case_p is not None:
                offers[offer.bbx_listing_id] = offer
    return offers


def _derive_listed_format_codes(hit: Dict[str, Any]) -> Set[str]:
    """Format codes with a live listing for this hit's parent_sku, derived
    the same way Offer.from_purchase_option infers a format code. Empty for
    an unlisted product (bbx_listings/purchase_options empty) and for any
    individual listing whose case_size/bottle_volume can't be parsed."""
    codes: Set[str] = set()
    for opt in _hit_listing_options(hit):
        cs = opt.get("case_size")
        bv_str = opt.get("bottle_volume", "")
        bv_ml = bottle_volume_to_ml(bv_str) if bv_str else None
        if cs is not None and bv_ml is not None:
            codes.add(format_code_from(cs, bv_ml))
    return codes


def _reconcile_listing_state(
    hits: List[Dict[str, Any]],
    current_skus: Dict[str, Dict[str, Any]],
    fresh_skus: Dict[str, Sku],
) -> None:
    """
    Listing presence is derived from Algolia discovery -- which runs in full
    every sweep, independent of REST wave-pricing tiering -- and persisted
    on every sku row as is_listed. Never inferred from least_listing_price_p
    being non-null: under wave pricing, a wine that loses its last listing
    is not necessarily REST-repriced the same day (it may not be selected by
    rotation/delta), so its stale ask would otherwise sit there looking like
    a live listing for up to ROTATION_BUCKETS days.

    Mutates fresh_skus in place:
      - every SKU that DID get fresh REST data this run has its is_listed
        set directly from this run's own discovery data;
      - every SKU that DIDN'T (a wave-pricing skip) still gets its
        is_listed reconciled against this run's discovery, and if it just
        lost its listing, least_listing_price_p is cleared immediately even
        though REST wasn't re-queried -- the ask itself, not just a flag
        about it, must not go stale.
    """
    listed_codes_by_psku: Dict[str, Set[str]] = {
        str(h["parent_sku"]): _derive_listed_format_codes(h)
        for h in hits if h.get("parent_sku")
    }

    for sku in fresh_skus.values():
        listed_codes = listed_codes_by_psku.get(sku.parent_sku)
        if listed_codes is not None:
            sku.is_listed = sku.format_code in listed_codes

    for key, cur in current_skus.items():
        if key in fresh_skus:
            continue  # already handled above with this run's fresh REST data
        psku = cur.get("parent_sku")
        listed_codes = listed_codes_by_psku.get(psku)
        if listed_codes is None:
            continue  # parent_sku not discovered this run -- disappearance
                       # logic handles that case, not this reconciliation
        is_listed_now = cur.get("format_code") in listed_codes
        was_listed = bool(cur.get("is_listed"))
        if is_listed_now == was_listed:
            continue  # no change

        least_listing_price_p = cur.get("least_listing_price_p")
        source_agreement = cur.get("source_agreement", "unchecked")
        if not is_listed_now:
            least_listing_price_p = None
            source_agreement = "unchecked"

        fresh_skus[key] = Sku(
            parent_sku=psku,
            format_code=cur.get("format_code"),
            case_size=cur.get("case_size"),
            bottle_volume_ml=cur.get("bottle_volume_ml"),
            least_listing_price_p=least_listing_price_p,
            market_price_p=cur.get("market_price_p"),
            last_transaction_p=cur.get("last_transaction_p"),
            highest_bid_p=cur.get("highest_bid_p"),
            qty_available=cur.get("qty_available"),
            source_agreement=source_agreement,
            is_listed=is_listed_now,
        )


def _compute_source_agreement(
    skus: Dict[str, Sku],
    offers: Dict[str, Offer],
) -> None:
    sku_by_parent: Dict[str, Dict[str, Sku]] = {}
    for key, sku in skus.items():
        sku_by_parent.setdefault(sku.parent_sku, {})[sku.format_code] = sku

    offer_floor_by_format: Dict[Tuple[str, str], int] = {}
    for offer in offers.values():
        if offer.format_code is None or offer.price_per_case_p is None:
            continue
        key = (offer.parent_sku, offer.format_code)
        current = offer_floor_by_format.get(key)
        if current is None or offer.price_per_case_p < current:
            offer_floor_by_format[key] = offer.price_per_case_p

    for (psku, fc), offer_floor in offer_floor_by_format.items():
        parent_skus = sku_by_parent.get(psku, {})
        sku = parent_skus.get(fc)
        if sku is None:
            continue
        if sku.least_listing_price_p is None:
            sku.source_agreement = "unchecked"
        elif sku.least_listing_price_p == offer_floor:
            sku.source_agreement = "ok"
        else:
            sku.source_agreement = "disagree"


def _known_format_codes_by_sku(
    rest_data: Dict[str, List[Dict[str, Any]]],
) -> Dict[str, Set[str]]:
    result: Dict[str, Set[str]] = {}
    for parent_sku, entries in rest_data.items():
        codes = set()
        for entry in entries:
            fmt = entry.get("format")
            if fmt:
                codes.add(fmt)
        if codes:
            result[parent_sku] = codes
    return result


def run_daily_sweep(conn, **kwargs):
    bootstrap_schema(conn)
    with sweep_lock(conn):
        return _run_daily_sweep_locked(conn, **kwargs)


def _run_daily_sweep_locked(
    conn,
    *,
    algolia_app_id: str,
    algolia_api_key: str,
    run_date: Optional[str] = None,
    delta_enabled: bool = False,
    progress: Optional[Callable] = None,
) -> Optional[str]:
    """
    Run one full-book sweep over the biddable universe and persist results.

    Phase 4: discovery covers prod_biddable's full ~52k-wine universe, not
    just the BBX-listed subset. REST pricing is tiered to stay within
    politeness budget: parent_skus with a live listing are always fully
    priced (unchanged behaviour/quality from before Phase 4); everything
    else goes through select_biddable_rest_pricing's wave pricing (a
    rotating slice, plus index_last_update-driven deltas once
    delta_enabled=True -- see docs/PHASE3-4-IMPLEMENTATION.md Step 6 for why
    that defaults to False).

    Returns the run_id on success, or None if a completed run already exists
    for today. Raises on fatal errors (the caller should catch and set
    status='failed' on the run if one was started).
    """
    if run_date is None:
        run_date = date.today().isoformat()

    run_id = start_run(conn, scope=BIDDABLE_FULL_BOOK_SCOPE, run_date=run_date)
    if run_id is None:
        log.info("Completed run already exists for %s — skipping.", run_date)
        return None

    log.info("Started sweep run %s for %s", run_id, run_date)
    before = snapshot(conn)
    summary = {"run_id": run_id, "stages": {}}
    stages = summary["stages"]
    connection_uncertain = False
    started = time.monotonic()
    try:
        rotation_bucket = next_rotation_bucket(conn, BIDDABLE_FULL_BOOK_SCOPE)
        cur = conn.cursor()
        p = placeholder()
        cur.execute(f"UPDATE scan_runs SET rotation_bucket={p} WHERE id={p}", (rotation_bucket, run_id))
        conn.commit()
        cur.close()
        # --- Phase 1: Algolia discovery (biddable universe) ---
        fetch_result = fetch_biddable_universe(algolia_app_id, algolia_api_key)
        stages["discovery"] = {"status": "completed", "seconds": round(time.monotonic() - started, 3)}
        save_stages(conn, run_id, stages)
        hits = fetch_result.hits
        algolia_complete = fetch_result.discovery_complete

        if fetch_result.collected_count > fetch_result.total_index_hits:
            log.warning(
                "Algolia collected %d hits but expected %d at sweep start — the "
                "index likely grew during the sweep window. Discovery is still "
                "treated as complete, but this is worth keeping an eye on.",
                fetch_result.collected_count, fetch_result.total_index_hits,
            )

        update_run_discovery(
            conn, run_id,
            algolia_complete=algolia_complete,
            algolia_hits_expected=fetch_result.total_index_hits,
            algolia_hits_collected=fetch_result.collected_count,
        )
        log.info(
            "Algolia: %d hits collected (expected %d, complete=%s)",
            fetch_result.collected_count, fetch_result.total_index_hits, algolia_complete,
        )

        # REST freshness is stored per parent because getBiddableCprStock is
        # called per parent_sku and returns all of that parent's formats.
        # Load it before selection so baseline retries, new products and
        # missed rotation days can be selected from evidence rather than run
        # history alone.
        #
        # Do not replay a lost request before inspecting the server outcome.
        load_started = time.monotonic()
        current_products = load_current_products(conn)
        # Freshness lives in product_rest_checks; products.last_rest_checked_at
        # is frozen (docs/REST-CHECK-DECOUPLING-2026-10-02.md).
        rest_checks = load_rest_checks(conn)
        last_rest_checked_at_by_parent = {
            psku: rest_checks.get(psku) for psku in current_products
        }

        stages["source_load"] = {"status": "completed", "seconds": round(time.monotonic() - load_started, 3)}
        save_stages(conn, run_id, stages)

        # --- Phase 2: REST pricing (tiered: listed always, unlisted wave-priced) ---
        all_parent_skus: Set[str] = set()
        listed_parent_skus: Set[str] = set()
        listed_hits: List[Dict[str, Any]] = []
        unlisted_hits: List[Dict[str, Any]] = []
        for hit in hits:
            psku = hit.get("parent_sku")
            if not psku:
                continue
            psku = str(psku)
            all_parent_skus.add(psku)
            if _is_listed_hit(hit):
                listed_parent_skus.add(psku)
                listed_hits.append(hit)
            else:
                unlisted_hits.append(hit)

        last_run_finished_at = _parse_run_finished_at(
            get_last_completed_run_finished_at(
                conn, scope=BIDDABLE_FULL_BOOK_SCOPE
            )
        )
        wave_plan = select_biddable_rest_pricing(
            unlisted_hits,
            last_run_finished_at=last_run_finished_at,
            run_date=run_date,
            delta_enabled=delta_enabled,
            last_rest_checked_at_by_parent=last_rest_checked_at_by_parent,
            rotation_bucket=rotation_bucket,
        )
        # Shadow-mode validation count for the listed tier. Per-SKU flags
        # were persisted as observation_events until 1 October 2026; the
        # history is in the offline backup and the evaluation runs there
        # (docs/STORAGE-RETENTION-PLAN-2026-10-01.md, step 6).
        listed_flagged = _index_last_update_flagged(listed_hits, last_run_finished_at)
        log.info(
            "index_last_update validation: %d/%d listed parent_skus flagged "
            "as changed since last run.",
            len(listed_flagged), len(listed_parent_skus),
        )
        log.info(
            "Wave pricing: %d unlisted parent_skus discovered, %d selected "
            "(rotation=%d, overdue=%d, delta_changed=%d, shadow_only=%d, "
            "delta_enabled=%s)",
            len(unlisted_hits), len(wave_plan.to_price),
            len(wave_plan.rotation_selected), len(wave_plan.overdue_selected),
            len(wave_plan.delta_changed), len(wave_plan.shadow_only),
            delta_enabled,
        )

        # The one-time backfill is driven entirely by live per-parent REST
        # freshness, not by whether a scan_run ever reaches status=completed.
        # That distinction matters: a completed run additionally requires
        # algolia_complete=True, and discovery has come back short of its
        # own expected count on every live run so far (reproducibly, not as
        # one-off drift -- see docs/PHASE3-4-IMPLEMENTATION.md). Gating
        # backfill-vs-steady-state on run completion would make
        # baseline_unchecked_before permanently irrelevant and wave_plan
        # permanently unused the moment discovery finished checking
        # everything it currently finds once -- silently freezing the
        # unlisted tier's rotation/delta pricing forever, for reasons
        # unrelated to REST at all.
        baseline_unchecked_before = {
            psku
            for psku in all_parent_skus
            if last_rest_checked_at_by_parent.get(psku) is None
        }
        if baseline_unchecked_before:
            # The listed tier is priced every day unconditionally -- that
            # invariant does not pause just because the one-time backfill
            # hasn't finished. Without this union, a listed parent that
            # already has a successful check (e.g. from a prior attempt)
            # drops out of baseline_unchecked_before and would silently stop
            # being priced until the remaining unchecked parents are found.
            parent_skus_to_price = sorted(
                baseline_unchecked_before | listed_parent_skus
            )
            log.info(
                "%s backfill in progress: %d/%d discovered parent_skus "
                "still need a successful REST check; %d parents selected "
                "(including %d always-priced listed parents).",
                BIDDABLE_FULL_BOOK_SCOPE,
                len(baseline_unchecked_before),
                len(all_parent_skus),
                len(parent_skus_to_price),
                len(listed_parent_skus),
            )
        else:
            parent_skus_to_price = sorted(listed_parent_skus | set(wave_plan.to_price))

        rest_started = time.monotonic()
        rest_data, failed_skus = fetch_rest_pricing_full(
            parent_skus_to_price, progress=progress
        )
        rest_failed_set = set(failed_skus)
        rest_checked_parent_skus = set(parent_skus_to_price) - rest_failed_set
        # Discovered but not attempted this run (wave-pricing skip). Neither
        # this run's price data nor its absence tells us anything about
        # these SKUs -- combined with rest_failed_set below, this is exactly
        # the "couldn't confidently verify" set the disappearance-exemption
        # logic in core/store.py needs.
        rest_unchecked_skus = all_parent_skus - set(parent_skus_to_price)

        rest_skus_expected = len(parent_skus_to_price)
        rest_skus_checked = len(rest_checked_parent_skus)
        rest_skus_priced = len(rest_data)
        rest_skus_failed = len(failed_skus)
        rest_coverage = (
            rest_skus_checked / rest_skus_expected
            if rest_skus_expected
            else 1.0
        )

        update_run_rest(
            conn, run_id,
            rest_skus_expected=rest_skus_expected,
            rest_skus_priced=rest_skus_priced,
            rest_skus_failed=rest_skus_failed,
            rest_failed_skus=failed_skus,
        )
        update_run_wave_pricing(
            conn, run_id,
            wave_delta_enabled=delta_enabled,
            wave_rotation_count=len(wave_plan.rotation_selected),
            wave_delta_changed_count=len(wave_plan.delta_changed),
            wave_shadow_only_count=len(wave_plan.shadow_only),
            wave_priced_count=len(wave_plan.to_price),
        )
        log.info(
            "REST: %d/%d attempted checked successfully, %d returned pricing, "
            "%d failed (coverage %.1f%%); "
            "%d discovered parent_skus not attempted this run (wave-pricing skip)",
            rest_skus_checked, rest_skus_expected, rest_skus_priced,
            rest_skus_failed, rest_coverage * 100, len(rest_unchecked_skus),
        )

        stages["rest_pricing"] = {"status": "completed", "seconds": round(time.monotonic() - rest_started, 3)}
        save_stages(conn, run_id, stages)
        diff_started = time.monotonic()

        # --- Phase 3: Extract entities ---
        fresh_products = _extract_products(hits)
        fresh_skus = _extract_skus(rest_data)
        # known_fcs only covers parent_skus_to_price -- for wave-skipped
        # parent_skus, Offer.from_purchase_option has no known-format list to
        # cross-check against and falls back to match_confidence="inferred"
        # unconditionally. Acceptable: these are predominantly newly-added
        # unlisted wines with no prior REST data to compare against anyway.
        known_fcs = _known_format_codes_by_sku(rest_data)
        fresh_offers = _extract_offers(hits, known_fcs)

        _compute_source_agreement(fresh_skus, fresh_offers)

        log.info(
            "Extracted %d products, %d SKUs, %d offers",
            len(fresh_products), len(fresh_skus), len(fresh_offers),
        )

        # --- Phase 4: Diff against current state ---
        now = _now_utc()

        log.info("Loading current state from store...")
        current_skus = load_current_skus(conn)
        current_offers = load_current_offers(conn)
        log.info(
            "Current store state: %d products, %d SKUs, %d offers",
            len(current_products), len(current_skus), len(current_offers),
        )

        # Reconcile listing state against THIS run's Algolia discovery for
        # every currently-known SKU, not just the ones REST re-priced --
        # discovery runs in full every day regardless of wave-pricing
        # tiering, so listing presence/loss is always current even when the
        # ask itself isn't. May add entries to fresh_skus (clearing a stale
        # ask the moment a wine loses its last listing).
        _reconcile_listing_state(hits, current_skus, fresh_skus)

        # An empty store means every entity is new. Diffing would emit an
        # "appeared" event per entity — ~75k rows on the first full-book
        # population, doubling an already-heavy write. Seed state instead
        # and record one summary event; real transitions start from run two.
        is_bootstrap = len(current_products) == 0

        if is_bootstrap:
            log.info(
                "Store is empty — bootstrap run, seeding state with a single "
                "summary event instead of one 'appeared' event per entity."
            )
            seen_products = list(fresh_products.values())
            seen_skus = list(fresh_skus.values())
            seen_offers = list(fresh_offers.values())
            all_events = [ObservationEvent(
                scan_run_id=run_id, entity_type="run", entity_key=run_id,
                event_type="bootstrap", observed_at=now,
                metadata={
                    "products": len(seen_products),
                    "skus": len(seen_skus),
                    "offers": len(seen_offers),
                },
            )]
        else:
            log.info("Diffing fresh vs current state...")
            seen_products, prod_events = diff_products(fresh_products, current_products, run_id, now)
            seen_skus, sku_events = diff_skus(fresh_skus, current_skus, run_id, now)
            seen_offers, offer_events = diff_offers(fresh_offers, current_offers, run_id, now)
            all_events = prod_events + sku_events + offer_events
            log.info("Diff complete: %d events", len(all_events))

        # --- Phase 5: Atomic commit ---
        baseline_unchecked_after = (
            all_parent_skus
            - {
                psku
                for psku, checked_at in last_rest_checked_at_by_parent.items()
                if checked_at is not None
            }
            - rest_checked_parent_skus
        )
        final_status = _determine_final_status(algolia_complete, rest_coverage)
        if baseline_unchecked_after:
            final_status = "partial"
            log.warning(
                "%s baseline remains incomplete: %d discovered parent_skus "
                "have never completed a successful REST check.",
                BIDDABLE_FULL_BOOK_SCOPE,
                len(baseline_unchecked_after),
            )

        stages["diff"] = {"status": "completed", "seconds": round(time.monotonic() - diff_started, 3)}
        save_stages(conn, run_id, stages)
        log.info("Committing sweep as '%s'...", final_status)
        source_result = commit_sweep(
            conn,
            run_id,
            products=seen_products,
            skus=seen_skus,
            offers=seen_offers,
            events=all_events,
            seen_product_keys=set(fresh_products.keys()),
            seen_sku_keys=set(fresh_skus.keys()),
            seen_offer_keys=set(fresh_offers.keys()),
            current_products=current_products,
            current_skus=current_skus,
            current_offers=current_offers,
            algolia_complete=algolia_complete,
            rest_unchecked_skus=rest_failed_set | rest_unchecked_skus,
            final_status=final_status,
            now=now,
            rest_checked_parent_skus=rest_checked_parent_skus,
        )

        stages["source"] = source_result
        save_stages(conn, run_id, stages)
        publish_run(conn, run_id)
        summary["retention"] = apply_observation_retention(conn, run_id, now)
        connection_uncertain = summary["retention"].get("connection_uncertain", False)
        summary["outcome"] = final_status
        log.info("Sweep %s published as '%s'; %d events recorded", run_id, final_status, len(all_events))
        return run_id

    except Exception as e:
        log.exception("Sweep run %s failed", run_id)
        connection_uncertain = _is_ambiguous_transport_failure(e)
        summary["outcome"] = "unknown" if connection_uncertain else "failed"
        if not connection_uncertain:
            conn.rollback()
            mark_run_failed(conn, run_id, f"{type(e).__name__}: {str(e)[:400]}")
        raise
    finally:
        summary["seconds"] = round(time.monotonic() - started, 3)
        if not connection_uncertain:
            from core.publication import load_publication_run
            try:
                recorded = load_publication_run(conn, run_id)
                summary["stages"] = recorded["publication_stages"]
                summary["source_committed_at"] = recorded["source_committed_at"]
                summary["published_at"] = recorded["published_at"]
                summary["coverage"] = {k: recorded[k] for k in (
                    "algolia_complete", "algolia_hits_expected", "algolia_hits_collected",
                    "rest_skus_expected", "rest_skus_priced", "rest_skus_failed")}
                conn.commit()
            except Exception:
                conn.rollback()
                log.exception("Could not load final publication evidence")
        finish_metrics(conn, before, summary, connection_uncertain=connection_uncertain)
