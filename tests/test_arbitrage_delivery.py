# tests/test_arbitrage_delivery.py
# Delivery correctness for the arbitrage bot's main():
#   - state is persisted ONLY after a confirmed Slack send
#   - a rejected send fails the job and persists nothing
#   - dry runs neither send nor persist

import pytest

import apps.arbitrage_bot.run_arbitrage as bot
from core.pipeline import ScanOutcome


def _candidate(sku="S1", ask=100.0):
    return {
        "sku": sku, "ask": ask, "name": "Test Wine", "vintage": 2010,
        "region": "Burgundy", "format_code": "06-00750", "case_format": "6x75cl",
        "mkt": 130.0, "last": None, "next_lowest": None,
        "pct_market": 23.0, "pct_last": None, "pct_next": None,
        "url": "https://www.bbr.com/x",
        "wine_searcher_url": "https://www.wine-searcher.com/find/Test%20Wine%202010",
    }


def test_format_slack_message_includes_wine_searcher_link():
    msg = bot.format_slack_message([_candidate("S1")])
    assert "https://www.bbr.com/x" in msg
    assert "https://www.wine-searcher.com/find/Test%20Wine%202010" in msg


def test_format_slack_message_omits_wine_searcher_link_when_absent():
    candidate = _candidate("S1")
    candidate["wine_searcher_url"] = None
    msg = bot.format_slack_message([candidate])
    assert "wine-searcher.com" not in msg


def test_single_candidate_leads_with_the_wine():
    msg = bot.format_slack_message([_candidate("S1")])
    first = msg.splitlines()[0]
    assert first.startswith("Test Wine (2010")
    assert "mkt (23.0%)" in first
    assert "last n/a | next n/a" in first
    assert "None" not in msg


def test_multiple_candidates_header_shows_best_actuals_sorted():
    a = _candidate("S1")
    b = {**_candidate("S2"), "name": "Better Wine", "pct_market": 31.5,
         "pct_last": 18.2}
    c = {**_candidate("S3"), "pct_next": 22.0}
    lines = bot.format_slack_message([a, b, c]).splitlines()
    assert lines[0] == (
        "BBX arbitrage: 3 candidates, best mkt 31.5% / last 18.2% / next 22.0%"
    )
    assert lines[1].startswith("1. Better Wine")
    assert ">=" not in lines[0]


def test_line_skips_vintage_and_region_already_in_name_and_tidies_prices():
    c = {**_candidate("S1"), "name": "2023 Beaune, Clos de la Mousse, Burgundy",
         "vintage": 2023, "region": "Burgundy", "ask": 342.0, "mkt": 468.5}
    line = bot.format_slack_message([c]).splitlines()[0]
    assert line.startswith("2023 Beaune, Clos de la Mousse, Burgundy (6x75cl) - ")
    assert "£342 ask | £468.50 mkt" in line


def test_line_keeps_region_missing_from_name():
    c = {**_candidate("S1"), "name": "2018 Galatrona", "vintage": 2018,
         "region": "Tuscany"}
    assert "2018 Galatrona (Tuscany, 6x75cl)" in bot.format_slack_message([c])


@pytest.fixture
def wire_bot(monkeypatch):
    """Patch the bot's collaborators; return dicts capturing sends and saves."""
    sends = []
    saves = []

    def _install(candidates=None, send_result=True, dry_run=False, state=None, outcome=None):
        scan_outcome = outcome if outcome is not None else ScanOutcome(candidates=candidates or [])
        monkeypatch.setattr(bot, "get_algolia_credentials", lambda: ("app", "key"))
        monkeypatch.setattr(bot, "load_notification_state", lambda p: dict(state or {}))
        monkeypatch.setattr(bot, "run_scan", lambda *a, **k: scan_outcome)
        monkeypatch.setattr(bot, "DRY_RUN", dry_run)

        def fake_send(msg):
            sends.append(msg)
            return send_result

        def fake_save(path, new_state):
            saves.append(new_state)

        monkeypatch.setattr(bot, "send_slack_message", fake_send)
        monkeypatch.setattr(bot, "save_notification_state", fake_save)
        return sends, saves

    return _install


def test_successful_send_persists_state(wire_bot):
    sends, saves = wire_bot([_candidate("S1")], send_result=True)
    bot.main()
    assert len(sends) == 1
    assert len(saves) == 1
    assert "S1|06-00750" in saves[0]  # recorded per parent_sku + format_code


def test_rejected_send_raises_and_persists_nothing(wire_bot):
    sends, saves = wire_bot([_candidate("S1")], send_result=False)
    with pytest.raises(RuntimeError):
        bot.main()
    assert len(sends) == 1   # we attempted delivery
    assert saves == []       # but persisted nothing -> re-alerts next run


def test_dry_run_never_sends_or_persists(wire_bot):
    sends, saves = wire_bot([_candidate("S1")], dry_run=True)
    bot.main()
    assert sends == []
    assert saves == []


def test_no_candidates_sends_and_saves_nothing(wire_bot):
    # Nothing notified -> nothing to deliver and no state change to persist.
    sends, saves = wire_bot([], send_result=True)
    bot.main()
    assert sends == []
    assert saves == []


def test_incomplete_coverage_raises_before_sending(wire_bot):
    # Half the book unpriced (failed REST batches) -> fail the job, send/persist
    # nothing, rather than alert on a partial scan.
    outcome = ScanOutcome(
        candidates=[_candidate("S1")],
        expected_skus=100, queried_skus=50, failed_skus=50,
    )
    sends, saves = wire_bot(outcome=outcome)
    with pytest.raises(RuntimeError):
        bot.main()
    assert sends == []
    assert saves == []


def test_total_pricing_wipeout_raises(wire_bot):
    # Transport OK (100% coverage, no failed batches) but nothing priced ->
    # endpoint likely changed shape; fail rather than report "no opportunities".
    outcome = ScanOutcome(
        candidates=[], expected_skus=80, queried_skus=80, failed_skus=0, priced_skus=0,
    )
    sends, saves = wire_bot(outcome=outcome)
    with pytest.raises(RuntimeError):
        bot.main()
    assert sends == []
    assert saves == []
