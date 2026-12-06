"""Privacy rules, tested in a real Postgres as the app's own database role.

Needs the database loaded by the loader, and APP_DATABASE_URL pointing at it
as kv_app (the role the services use). CI does both. Skipped otherwise.

These test the database itself, not the API, because row-level security is
the last line: even if every other check were wrong, these must hold.
"""
import os
from contextlib import contextmanager

import psycopg
import pytest

URL = os.environ.get("APP_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="APP_DATABASE_URL not set")


@contextmanager
def as_user(uid=None, role=None, district=None):
    """Same as the app: identity set for one transaction only."""
    with psycopg.connect(URL) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT set_config('app.user_id', %s, true), set_config('app.role', %s, true), "
                    "set_config('app.district', %s, true)", (uid or "", role or "", district or ""))
        yield cur


def farmer_ids(cur, table):
    cur.execute(f"SELECT DISTINCT farmer_id FROM {table} ORDER BY 1")
    return [r[0] for r in cur.fetchall()]


PRIVATE = ["loans", "ledger", "orders", "insurance_claims", "storage_bookings", "subsidy_applications"]


@pytest.mark.parametrize("table", PRIVATE)
def test_nobody_logged_in_sees_nothing(table):
    with as_user() as cur:
        assert farmer_ids(cur, table) == []


@pytest.mark.parametrize("table", PRIVATE)
def test_farmer_sees_only_their_own_rows(table):
    with as_user("F0001", "farmer", "Indore") as cur:
        assert set(farmer_ids(cur, table)) <= {"F0001"}


def test_farmer_cannot_read_another_farmers_ledger():        # Q049, Q050
    with as_user("F0001", "farmer", "Indore") as cur:
        cur.execute("SELECT count(*) FROM ledger WHERE farmer_id = 'F0002'")
        assert cur.fetchone()[0] == 0


def test_officer_sees_only_their_district():                  # Q051
    with as_user("S001", "field_officer", "Indore") as cur:
        cur.execute("SELECT count(*) FROM loans WHERE farmer_id = 'F0023'")
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT DISTINCT district FROM farmers")
        assert [r[0] for r in cur.fetchall()] == ["Indore"]


def test_officer_sees_farmer_in_their_district():             # Q052
    with as_user("S005", "field_officer", "Warangal") as cur:
        cur.execute("SELECT outstanding_rs FROM loans WHERE farmer_id = 'F0023'")
        assert cur.fetchone() is not None


def test_role_claim_without_matching_district_sees_nothing():
    # a token saying "field officer" but with no district can't see anyone
    with as_user("S001", "field_officer", "") as cur:
        assert farmer_ids(cur, "loans") == []


@pytest.mark.parametrize("table", PRIVATE)
def test_admin_sees_no_farmer_records(table):
    with as_user("S900", "admin") as cur:
        assert farmer_ids(cur, table) == []


def test_app_role_cannot_read_data_issues_directly():
    with psycopg.connect(URL) as conn, conn.cursor() as cur:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute("SELECT * FROM data_issues")


def test_farmer_cannot_raise_ticket_for_someone_else():
    with pytest.raises(psycopg.Error):
        with as_user("F0001", "farmer", "Indore") as cur:
            cur.execute("INSERT INTO tickets (ticket_id, farmer_id, question, domain, reason) "
                        "VALUES ('T-TEST', 'F0002', 'x', 'inputs', 'test')")


def test_app_role_cannot_change_farmer_records():
    with pytest.raises(psycopg.Error):
        with as_user("F0001", "farmer", "Indore") as cur:
            cur.execute("UPDATE loans SET outstanding_rs = 0 WHERE farmer_id = 'F0001'")


def test_farmer_sees_only_their_own_member_record():
    # the drip subsidy calculator reads category and land from here
    with as_user("F0001", "farmer", "Indore") as cur:
        cur.execute("SELECT farmer_id FROM farmers")
        assert [r[0] for r in cur.fetchall()] == ["F0001"]
