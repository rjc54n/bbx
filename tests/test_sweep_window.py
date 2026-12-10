from datetime import datetime, timedelta, timezone

import pytest

from core.sweep_window import has_backup_headroom, in_sweep_window, recent_run_reason


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


@pytest.mark.parametrize("now, expected", [
    # British Summer Time (UTC+1): window is 20:00-00:00 UTC.
    (utc(2026, 10, 2, 19, 59), False),
    (utc(2026, 10, 2, 20, 0), True),
    (utc(2026, 10, 2, 20, 48), True),
    (utc(2026, 10, 2, 23, 59), True),
    (utc(2026, 10, 3, 0, 0), False),
    (utc(2026, 10, 3, 3, 0), False),   # nightly backup
    (utc(2026, 10, 3, 14, 0), False),  # shopping hours
    # GMT after 25 October: window is 21:00-01:00 UTC, trimmed to 00:30 by backup headroom.
    (utc(2026, 11, 2, 20, 59), False),
    (utc(2026, 11, 2, 21, 0), True),
    (utc(2026, 11, 3, 0, 30), True),
    (utc(2026, 11, 3, 0, 31), False),
    (utc(2026, 11, 3, 1, 0), False),
])
def test_window_follows_uk_time(now, expected):
    assert in_sweep_window(now) is expected


NOW = utc(2026, 10, 4, 21, 30)


def test_runs_when_last_sweep_was_last_night():
    assert recent_run_reason([("completed", NOW - timedelta(hours=24), NOW - timedelta(hours=23))], NOW) is None


def test_runs_after_a_late_start_last_night():
    # Last night's sweep started at 00:25 UTC; tonight's 21:30 trigger may run.
    assert recent_run_reason([("completed", NOW - timedelta(hours=21, minutes=5), NOW - timedelta(hours=21))], NOW) is None


@pytest.mark.parametrize("status", ["completed", "partial"])
def test_skips_within_nightly_cadence(status):
    assert recent_run_reason([(status, NOW - timedelta(hours=19), NOW - timedelta(hours=18))], NOW)


def test_skips_second_trigger_on_the_same_night():
    assert recent_run_reason([("completed", NOW - timedelta(minutes=40), NOW - timedelta(minutes=20))], NOW)


def test_failed_run_waits_for_next_night_then_retries():
    tonight = [("failed", NOW - timedelta(hours=1), None)]
    last_night = [("failed", NOW - timedelta(hours=24), None)]
    assert recent_run_reason(tonight, NOW)
    assert recent_run_reason(last_night, NOW) is None


def test_no_history_runs():
    assert recent_run_reason([], NOW) is None


@pytest.mark.parametrize("now, expected", [
    (utc(2026, 10, 3, 0, 30), True),
    (utc(2026, 10, 3, 0, 31), False),
    (utc(2026, 10, 3, 2, 0), False),
    (utc(2026, 10, 3, 4, 59), False),
    (utc(2026, 10, 3, 5, 0), True),
    (utc(2026, 10, 3, 12, 0), True),
])
def test_manual_job_keeps_backup_headroom(now, expected):
    assert has_backup_headroom(now) is expected
