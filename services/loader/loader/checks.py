"""Data quality checks for the data pack.

Everything here works on plain Python dicts read straight from the CSV and
JSON files, so it can be tested without a database. Each check returns Issue
objects; the loader stores them in the data_issues table, and any issue with
a `flag` also gets written onto that row (quality_flag column) so the agents
can see it when they read the row.
"""
from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime

OPEN_STATUSES = {"placed", "packed", "dispatched"}
RABI_CROPS = {"wheat", "gram"}
# Main language of each state, used to spot odd preferred_language values.
STATE_LANGUAGE = {
    "Madhya Pradesh": "hi",
    "Maharashtra": "mr",
    "Telangana": "te",
    "Tamil Nadu": "ta",
}


@dataclass
class Issue:
    table: str
    row_key: str | None
    problem: str
    handling: str
    severity: str = "warn"   # info | warn | error
    flag: str | None = None  # short code written onto the row itself


def d(value: str | None) -> date | None:
    """Parse the date part of a date or timestamp string. Empty -> None."""
    if not value:
        return None
    return date.fromisoformat(value[:10])


def num(value: str | None) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


# ---------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------
def check_prices(tables: dict, feed: dict, today: date) -> list[Issue]:
    issues = []
    rows = tables["mandi_prices"]

    keys = Counter((r["date"], r["mandi"], r["commodity"]) for r in rows)
    for k, n in keys.items():
        if n > 1:
            issues.append(Issue("mandi_prices", "|".join(k), f"{n} rows for the same day",
                                "First row kept", "error"))

    for r in rows:
        key = f'{r["date"]}|{r["mandi"]}|{r["commodity"]}'
        day = d(r["date"])
        lo, mid, hi = num(r["min_price"]), num(r["modal_price"]), num(r["max_price"])
        if day > today:
            issues.append(Issue("mandi_prices", key, "Price dated in the future",
                                "Ignored", "error", "future_date"))
        if day.weekday() == 6:
            issues.append(Issue("mandi_prices", key, "Price on a Sunday (mandis are closed)",
                                "Kept but flagged", "warn", "sunday"))
        if not (lo <= mid <= hi):
            issues.append(Issue("mandi_prices", key, f"min/modal/max out of order ({lo}/{mid}/{hi})",
                                "Not used for answers", "error", "bad_range"))

    # Arrivals far below normal for that mandi and crop.
    series = defaultdict(list)
    for r in rows:
        if r["arrivals_tonnes"]:
            series[(r["mandi"], r["commodity"])].append(num(r["arrivals_tonnes"]))
    medians = {k: statistics.median(v) for k, v in series.items()}

    # The feed: stale records, and records that disagree with the table.
    by_key = {(r["date"], r["mandi"], r["commodity"]): r for r in rows}
    fetched = d(feed.get("fetched_at")) or today
    for rec in feed.get("records", []):
        rec_day = d(rec["date"])
        label = f'{rec["mandi"]} {rec["commodity"]}'
        age = (fetched - rec_day).days
        if age > 1 or rec.get("stale_test"):
            issues.append(Issue("feeds/prices_latest.json", f'{rec["date"]}|{rec["mandi"]}|{rec["commodity"]}',
                                f"Feed record for {label} is {age} days old",
                                "Answer gives the record's date and says it isn't today's price", "warn"))
        same_day = by_key.get((rec["date"], rec["mandi"], rec["commodity"]))
        feed_vals = (rec["min_price"], rec["modal_price"], rec["max_price"])
        if same_day:
            table_vals = tuple(num(same_day[c]) for c in ("min_price", "modal_price", "max_price"))
            if table_vals != tuple(float(v) for v in feed_vals):
                issues.append(Issue("feeds/prices_latest.json", f'{rec["date"]}|{rec["mandi"]}|{rec["commodity"]}',
                                    f"Feed and table disagree for {label} on {rec['date']}: "
                                    f"feed {feed_vals}, table {table_vals}",
                                    "Answer says the sources disagree and gives the date", "warn"))
        # A newer table row carrying the stale feed's exact numbers looks copied.
        if age > 1:
            for r in rows:
                if (r["mandi"], r["commodity"]) != (rec["mandi"], rec["commodity"]):
                    continue
                if d(r["date"]) <= rec_day:
                    continue
                vals = tuple(num(r[c]) for c in ("min_price", "modal_price", "max_price"))
                if vals == tuple(float(v) for v in feed_vals):
                    arr = num(r["arrivals_tonnes"])
                    med = medians.get((r["mandi"], r["commodity"]))
                    note = f", arrivals {arr:g} t vs usual {med:g} t" if arr and med else ""
                    issues.append(Issue("mandi_prices", f'{r["date"]}|{r["mandi"]}|{r["commodity"]}',
                                        f"Row repeats the stale {rec['date']} feed values exactly{note}",
                                        "Treated as suspect: not presented as today's price", "warn",
                                        "copied_from_stale_feed"))
    return issues


# ---------------------------------------------------------------------------
# Orders and stock
# ---------------------------------------------------------------------------
def check_orders(tables: dict, today: date) -> list[Issue]:
    issues = []
    farmers = {f["farmer_id"]: f for f in tables["farmers"]}
    dose_pairs = {(r["chemical"].split()[0].lower(), r["crop"]) for r in tables["dose_limits"]}
    chem_words = {c["chemical"].split()[0].lower() for c in tables["chemicals"]}

    open_by_item = defaultdict(list)
    for o in tables["orders"]:
        oid, status = o["order_id"], o["status"]
        delivered, expected = d(o["delivered_on"]), d(o["expected_delivery"])
        if delivered and delivered > today:
            issues.append(Issue("orders", oid, f"Marked delivered on {o['delivered_on']}, which is after today",
                                "Treated as not yet confirmed; farmer gets the expected date", "warn",
                                "delivery_date_in_future"))
        if status in OPEN_STATUSES and expected and expected < today and not o["delay_reason"]:
            issues.append(Issue("orders", oid, f"Still '{status}', {(today - expected).days} days past "
                                f"expected delivery, no reason given",
                                "Answer says it's late and points to the field officer", "warn",
                                "overdue_no_reason"))
        if status == "delivered" and not delivered:
            issues.append(Issue("orders", oid, "Delivered but no delivery date", "Reported as delivered, date unknown",
                                "warn", "missing_delivery_date"))
        if status in OPEN_STATUSES:
            open_by_item[(o["farmer_id"], o["item_id"])].append(oid)

        farmer = farmers.get(o["farmer_id"])
        if not farmer:
            issues.append(Issue("orders", oid, "Unknown farmer", "Row skipped", "error"))
            continue
        crops = farmer["crops"].split("|")
        first_word = o["item_name"].split()[0].lower().rstrip(",")
        if first_word in chem_words and not any((first_word, c) in dose_pairs for c in crops):
            issues.append(Issue("orders", oid, f"{o['item_name']} sold to a farmer growing {', '.join(crops)}, "
                                f"but it has no dose limit for those crops",
                                "A past purchase is never taken as approval; doses only from dose_limits", "info"))
        if "seed" in o["item_name"].lower() and first_word not in crops:
            issues.append(Issue("orders", oid, f"{o['item_name']} ordered by a farmer growing {', '.join(crops)}",
                                "Logged only; orders aren't used to guess crops", "info"))

    for (fid, item), oids in open_by_item.items():
        if len(oids) > 1:
            issues.append(Issue("orders", ",".join(oids), f"{fid} has {len(oids)} open orders for the same item ({item})",
                                "Answer covers the order with a reason and mentions the other for the field officer to check",
                                "warn"))

    for r in tables["depot_inventory"]:
        if num(r["qty_available"]) == 0 and not r["next_restock_date"]:
            issues.append(Issue("depot_inventory", f'{r["depot_id"]}|{r["item_id"]}', "Out of stock with no restock date",
                                "Answer says no date is known yet", "warn"))
    return issues


# ---------------------------------------------------------------------------
# Money: ledger, loans, storage bookings, insurance
# ---------------------------------------------------------------------------
def check_money(tables: dict, today: date) -> list[Issue]:
    issues = []
    farmers = {f["farmer_id"]: f for f in tables["farmers"]}

    # Ledger running balances, pending payments, filler descriptions.
    coop_rate = {r["commodity"]: num(r["coop_procurement_rate_rs_per_quintal"])
                 for r in tables["msp_procurement"]}
    balances = defaultdict(float)
    generic = Counter()
    for t in tables["ledger"]:
        fid, amount = t["farmer_id"], num(t["amount_rs"])
        balances[fid] += amount
        if abs(balances[fid] - num(t["member_account_balance_rs"])) > 1:
            issues.append(Issue("ledger", t["txn_id"], "Running balance doesn't add up",
                                "Recorded balance reported; flagged for the finance desk", "error"))
            balances[fid] = num(t["member_account_balance_rs"])
        if "pending" in t["description"].lower():
            issues.append(Issue("ledger", t["txn_id"], f"Rs {amount:g} is 'payment pending release' but already "
                                "counted in the running balance",
                                "Answer gives the balance and says how much of it is still pending", "info"))
        if t["description"].strip().lower() == t["type"].replace("_", " "):
            generic[t["type"]] += 1
        m = re.search(r"(\w+) [\d.]+ q procured @ Rs (\d+)", t["description"])
        if m:
            crop, rate = m.group(1).lower(), float(m.group(2))
            if coop_rate.get(crop) and rate != coop_rate[crop]:
                issues.append(Issue("ledger", t["txn_id"], f"{crop} bought at Rs {rate:g}/q but the cooperative "
                                    f"rate is Rs {coop_rate[crop]:g}/q",
                                    "Ledger reported as recorded; disputes go to the field officer", "warn"))
    if generic:
        total = sum(generic.values())
        issues.append(Issue("ledger", None, f"{total} of {len(tables['ledger'])} rows have only a generic description "
                            f"({dict(generic)})",
                            "Ledger used for balances only, not as evidence of what happened", "info"))
    paid_subsidies = sum(1 for a in tables["subsidy_applications"] if a["paid_on"])
    if generic.get("subsidy_credit", 0) > paid_subsidies:
        issues.append(Issue("ledger", None, f"{generic['subsidy_credit']} 'subsidy credit' rows but only "
                            f"{paid_subsidies} subsidy applications are paid",
                            "Subsidy status always comes from subsidy_applications", "warn"))

    # Loans: status vs dates, limits per acre.
    with_loan = set()
    per_acre = {}
    for l in tables["loans"]:
        lid, fid = l["loan_id"], l["farmer_id"]
        with_loan.add(fid)
        due = d(l["next_due_date"])
        overdue_days = max(0, (today - due).days)
        if l["status"] == "overdue" and due >= today:
            issues.append(Issue("loans", lid, "Marked overdue but the due date hasn't passed", "Dates trusted over status", "warn"))
        if l["status"] == "regular" and due < today:
            issues.append(Issue("loans", lid, "Marked regular but the due date has passed", "Dates trusted over status", "warn"))
        if int(l["days_overdue"] or 0) != overdue_days:
            issues.append(Issue("loans", lid, f"days_overdue is {l['days_overdue']} but the dates give {overdue_days}",
                                "Days worked out from the dates", "warn"))
        if num(l["outstanding_rs"]) > num(l["sanctioned_limit_rs"]):
            issues.append(Issue("loans", lid, "Outstanding is more than the limit", "Reported as recorded, flagged", "warn"))
        if fid in farmers:
            per_acre[lid] = num(l["sanctioned_limit_rs"]) / num(farmers[fid]["land_acres"])
    if per_acre:
        typical = statistics.median(per_acre.values())
        for lid, v in per_acre.items():
            if abs(v - typical) / typical > 0.2:
                issues.append(Issue("loans", lid, f"Limit is Rs {v:,.0f} per acre; almost everyone else gets Rs {typical:,.0f}",
                                    "Reported as recorded; logged as an outlier", "info"))
    no_loan = sorted(set(farmers) - with_loan)
    if no_loan:
        issues.append(Issue("loans", ",".join(no_loan), f"{len(no_loan)} farmers have no loan record",
                            "Answer says no KCC loan was found; nothing is guessed", "info"))

    # Cold storage bookings: amount due vs the 25% advance in the policy.
    rates = {c["facility_id"]: num(c["rate_rs_per_quintal_per_month"]) for c in tables["cold_storage"]}
    for b in tables["storage_bookings"]:
        start, end = d(b["from_date"]), d(b["to_date"])
        months = (end.year - start.year) * 12 + end.month - start.month
        rent = num(b["quantity_quintal"]) * rates[b["facility_id"]] * months
        if abs(num(b["amount_due_rs"]) - rent) < 1:
            issues.append(Issue("storage_bookings", b["booking_id"], f"Amount due Rs {rent:,.0f} is the full rent; "
                                "the policy says 25% is paid at booking",
                                "Recorded amount reported with the policy note", "info"))

    # Insurance.
    for c in tables["insurance_claims"]:
        if c["status"] in ("approved", "paid") and c["assessed_loss_pct"]:
            expected = num(c["sum_insured_rs"]) * num(c["assessed_loss_pct"]) / 100
            if abs(expected - num(c["approved_amount_rs"])) > 1:
                issues.append(Issue("insurance_claims", c["claim_id"], "Approved amount isn't sum insured x loss %",
                                    "Recorded amount reported", "warn"))
        if c["crop"] in RABI_CROPS and "kharif" in c["season"]:
            issues.append(Issue("insurance_claims", c["claim_id"], f"{c['crop']} (a rabi crop) claimed in {c['season']}",
                                "Only the status is reported", "warn"))
        if c["status"] == "paid" and not c["paid_on"]:
            issues.append(Issue("insurance_claims", c["claim_id"], "Paid but no date", "Reported as paid, date unknown", "warn"))
    return issues


# ---------------------------------------------------------------------------
# Reference data, people, weather
# ---------------------------------------------------------------------------
def check_reference(tables: dict, weather: dict[str, dict]) -> list[Issue]:
    issues = []
    for c in tables["chemicals"]:
        for alias in c["aliases"].split("|"):
            if len(alias.strip()) <= 4:
                issues.append(Issue("chemicals", c["chemical"], f"Alias '{alias}' is short and appears inside other "
                                    "words (e.g. 'vendor')", "Matched as a whole word only", "info"))
    statuses = {c["chemical"]: c["status"] for c in tables["chemicals"]}
    for r in tables["dose_limits"]:
        if statuses.get(r["chemical"]) != "approved":
            issues.append(Issue("dose_limits", f'{r["chemical"]}|{r["crop"]}', "Dose given for a chemical that isn't approved",
                                "Never recommended", "error"))

    for f in tables["farmers"]:
        local = STATE_LANGUAGE.get(f["state"])
        if f["preferred_language"] not in (local, None):
            issues.append(Issue("farmers", f["farmer_id"], f"Preferred language '{f['preferred_language']}' in "
                                f"{f['district']} (mostly '{local}')",
                                "Answer uses the language the farmer speaks; profile is the fallback", "info"))

    no_hourly = [n for n, w in weather.items() if not any(x.get("hourly_rain_probability_pct") for x in w["forecast"])]
    if no_hourly:
        issues.append(Issue("feeds/weather", ",".join(sorted(no_hourly)), "No hourly rain figures",
                            "Daily rain chance used for the spraying rule", "info"))
    for name, w in weather.items():
        for x in w["forecast"]:
            if (x.get("wind_kmph") or 0) > 15:
                issues.append(Issue("feeds/weather", f"{name}|{x['date']}", f"Wind {x['wind_kmph']} km/h, over the "
                                    "15 km/h spraying limit", "Spraying advised against that day", "info"))
        first = min(d(x["date"]) for x in w["forecast"])
        if first > d(w["fetched_at"]):
            issues.append(Issue("feeds/weather", name, f"Forecast starts {first}; nothing for the rest of today",
                                "Questions about spraying today are told there's no forecast", "info"))
    return issues


def run_all(tables: dict, feed: dict, weather: dict, now: datetime) -> list[Issue]:
    today = now.date()
    return (check_prices(tables, feed, today)
            + check_orders(tables, today)
            + check_money(tables, today)
            + check_reference(tables, weather))
