"""Runs the checks on the real data pack and makes sure the problems I found
by hand are all picked up, and that clean data isn't flagged."""
import os
from datetime import datetime
from pathlib import Path

import pytest

os.environ.setdefault("DATA_DIR", str(Path(__file__).resolve().parents[3] / "data-pack"))

from loader.checks import run_all  # noqa: E402
from loader.main import read_pack  # noqa: E402

NOW = datetime.fromisoformat("2026-12-01T21:30:00+05:30")


@pytest.fixture(scope="module")
def issues():
    tables, feed, weather = read_pack()
    return run_all(tables, feed, weather, NOW)


def keys(issues, table, flag=None):
    return {i.row_key for i in issues if i.table == table and (flag is None or i.flag == flag)}


def test_stale_groundnut_row_is_flagged(issues):
    assert "2026-12-01|Erode|groundnut" in keys(issues, "mandi_prices", "copied_from_stale_feed")


def test_stale_feed_record_and_mismatch(issues):
    feed_issues = [i for i in issues if i.table == "feeds/prices_latest.json"]
    assert any("days old" in i.problem and "groundnut" in i.problem for i in feed_issues)
    assert any("disagree" in i.problem for i in feed_issues)


def test_fresh_prices_are_not_flagged(issues):
    flagged = keys(issues, "mandi_prices")
    assert "2026-12-01|Indore|soybean" not in flagged
    assert "2026-12-01|Lasalgaon|onion" not in flagged


def test_future_deliveries(issues):
    assert {"O00012", "O00046", "O00061", "O00065"} <= keys(issues, "orders", "delivery_date_in_future")


def test_overdue_orders_without_reason(issues):
    overdue = keys(issues, "orders", "overdue_no_reason")
    assert "O00003" in overdue
    assert "O90001" not in overdue          # has a delay reason


def test_two_open_dap_orders_for_f0001(issues):
    assert any(i.table == "orders" and "O00003" in (i.row_key or "") and "O90001" in i.row_key
               for i in issues)


def test_money_issues(issues):
    problems = " ".join(i.problem for i in issues)
    assert "T00005" in keys(issues, "ledger")                         # pending payment
    assert "B0001" in keys(issues, "storage_bookings")                # full rent, not 25%
    assert "CL0006" in keys(issues, "insurance_claims")               # wheat in kharif
    assert {"L0007", "L0023"} <= keys(issues, "loans")                # limit per acre outliers
    assert "rate is Rs 5400" in problems                              # soybean bought at 4560


def test_loans_with_correct_dates_are_not_flagged(issues):
    loan_issues = {i.row_key for i in issues if i.table == "loans" and "days_overdue" in i.problem}
    assert loan_issues == set()


def test_short_alias(issues):
    assert any(i.table == "chemicals" and "'endo'" in i.problem for i in issues)


def test_wind_over_limit(issues):
    assert "nalgonda|2026-12-07" in keys(issues, "feeds/weather")
