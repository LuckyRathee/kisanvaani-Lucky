"""data-api: read-only, typed queries over the cooperative's tables.

The agents never write SQL. They call these endpoints, and every answer comes
back as `facts` (value + table + row + date) so the final reply can be checked
number by number. Private tables are filtered by Postgres row-level security
using the identity in the caller's token.
"""
import json
import os
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel

from app import subsidy
from app.db import as_user, pool

NOW = datetime.fromisoformat(os.environ.get("APP_NOW", "2026-12-01T21:30:00+05:30"))
TODAY = NOW.date()
JWT_SECRET = os.environ["JWT_SECRET"]
PRICE_FEED = Path(os.environ.get("PRICE_FEED", "/feeds/prices_latest.json"))
WEATHER_DIR = Path(os.environ.get("WEATHER_DIR", "/feeds/weather"))

app = FastAPI(title="KisanVaani data-api")


@app.on_event("startup")
def _open_pool():
    pool.open(wait=True)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def current_user(authorization: str | None = Header(default=None)) -> dict | None:
    """Reads the login token. No token = anonymous (public data only)."""
    if not authorization:
        return None
    token = authorization.removeprefix("Bearer ").strip()
    try:
        claims = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401, "invalid or expired token")
    return {"id": claims["sub"], "role": claims["role"], "district": claims.get("district")}


def need_login(user=Depends(current_user)) -> dict:
    if not user:
        raise HTTPException(401, "login required")
    return user


def clean(value):
    """Make DB values JSON friendly: Decimal -> int/float, dates -> ISO."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def row(r: dict | None) -> dict | None:
    return {k: clean(v) for k, v in r.items()} if r else None


def fact(name: str, value, source: str, row_key: str, as_of=None, unit: str | None = None) -> dict:
    f = {"name": name, "value": clean(value), "source": source, "row": row_key}
    if as_of is not None:
        f["as_of"] = clean(as_of)
    if unit:
        f["unit"] = unit
    return f


def resolve_farmer(fid: str, user: dict) -> str:
    if fid == "me":
        if user["role"] != "farmer":
            raise HTTPException(400, "'me' only works for farmers")
        return user["id"]
    return fid


def not_visible(what: str):
    # Same message whether the row doesn't exist or the caller can't see it,
    # so nobody can probe for other farmers' records.
    raise HTTPException(404, f"no {what} found that you are allowed to see")


@app.get("/health")
def health():
    return {"ok": True}


# ---------------------------------------------------------------------------
# login lookup (internal: only the gateway calls this; port isn't published)
# ---------------------------------------------------------------------------
@app.get("/internal/users/{uid}")
def lookup_user(uid: str):
    with as_user(None) as cur:
        cur.execute("SELECT * FROM lookup_user(%s)", (uid.upper(),))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "unknown user")
    return row(r)


# ---------------------------------------------------------------------------
# market
# ---------------------------------------------------------------------------
@app.get("/prices")
def latest_price(mandi: str, commodity: str):
    """Latest price for a mandi and crop up to today. If the newest row is
    flagged as suspect, the last good row is returned too, with a warning."""
    with as_user(None) as cur:
        cur.execute(
            "SELECT * FROM mandi_prices WHERE lower(mandi) = lower(%s) AND lower(commodity) = lower(%s) "
            "AND date <= %s ORDER BY date DESC LIMIT 10",
            (mandi, commodity, TODAY))
        rows = cur.fetchall()
    if not rows:
        raise HTTPException(404, f"no prices for {commodity} at {mandi}")
    latest = rows[0]
    good = next((r for r in rows if not r["quality_flag"]), None)
    warnings = []
    if latest["quality_flag"]:
        warnings.append({"code": latest["quality_flag"],
                         "message": f"The {latest['date']} row looks wrong ({latest['quality_flag']}).",
                         "last_good_date": clean(good["date"]) if good else None})
    use = good or latest
    key = f"{use['date']}|{use['mandi']}|{use['commodity']}"
    facts = [fact(n, use[c], "mandi_prices.csv", key, use["date"], "Rs/quintal")
             for n, c in (("min_price", "min_price"), ("modal_price", "modal_price"), ("max_price", "max_price"))]
    stale_days = (TODAY - use["date"]).days
    if stale_days > 1:
        warnings.append({"code": "stale", "message": f"Latest usable price is from {use['date']} ({stale_days} days old)."})

    # Compare with the live price feed. If the feed is old, say its date.
    feed = feed_record(mandi, commodity)
    if feed:
        feed_date = date.fromisoformat(feed["date"])
        fkey = f"{feed['date']}|{feed['mandi']}|{feed['commodity']}"
        facts += [fact(f"feed_{c}", feed[c], "feeds/prices_latest.json", fkey, feed_date, "Rs/quintal")
                  for c in ("min_price", "modal_price", "max_price")]
        age = (TODAY - feed_date).days
        if age > 1:
            warnings.append({"code": "feed_stale",
                             "message": f"The live price feed's record is from {feed['date']} ({age} days old), "
                                        f"so it is not today's price."})
        elif feed_date == use["date"] and feed["modal_price"] != use["modal_price"]:
            warnings.append({"code": "feed_mismatch",
                             "message": f"The feed says {feed['modal_price']} but the table says {use['modal_price']}."})
    return {"price": row(use), "latest_row": row(latest), "feed": feed, "warnings": warnings, "facts": facts}


def feed_record(mandi: str, commodity: str) -> dict | None:
    """The price feed's record for this mandi and crop, if it has one."""
    try:
        records = json.loads(PRICE_FEED.read_text())["records"]
    except (OSError, ValueError, KeyError):
        return None
    for r in records:
        if r["mandi"].lower() == mandi.lower() and r["commodity"].lower() == commodity.lower():
            return r
    return None


@app.get("/prices/trend")
def price_trend(mandi: str, commodity: str, days: int = Query(30, ge=7, le=30)):
    """Describes the past month (the 30 days the data pack holds). Never a forecast.
    The starting level is the average of the first trading week, rounded to the
    nearest Rs 10 so it's easy to say out loud: Lasalgaon onion 2-7 Nov averages
    Rs 1,715 -> Rs 1,720."""
    start = TODAY - timedelta(days=days)
    with as_user(None) as cur:
        cur.execute(
            "SELECT date, modal_price FROM mandi_prices WHERE lower(mandi) = lower(%s) AND lower(commodity) = lower(%s) "
            "AND date > %s AND date <= %s AND quality_flag IS NULL ORDER BY date",
            (mandi, commodity, start, TODAY))
        rows = cur.fetchall()
    if len(rows) < 2:
        raise HTTPException(404, "not enough price history")
    first, last = rows[0], rows[-1]
    first_week = [r["modal_price"] for r in rows if r["date"] < first["date"] + timedelta(days=7)]
    first_week_avg = int(Decimal(sum(first_week) / len(first_week) / 10).quantize(Decimal("1"), "ROUND_HALF_UP") * 10)
    change_pct = round((last["modal_price"] - first_week_avg) / first_week_avg * 100)
    direction = "up" if change_pct > 2 else "down" if change_pct < -2 else "flat"
    src = "mandi_prices.csv"
    return {
        "from": clean(first["date"]), "to": clean(last["date"]), "direction": direction,
        "facts": [
            fact("first_week_avg_modal", first_week_avg, src, f"{first['date']}..{first['date'] + timedelta(days=6)}",
                 first["date"], "Rs/quintal"),
            fact("latest_modal", last["modal_price"], src, f"{last['date']}|{mandi}|{commodity}", last["date"], "Rs/quintal"),
            fact("change_pct", change_pct, src, "computed", last["date"], "%"),
            fact("window_days", days, src, "computed", unit="days"),
        ],
        "note": "Past prices only. This is not a prediction.",
    }


@app.get("/procurement")
def procurement(commodity: str):
    with as_user(None) as cur:
        cur.execute("SELECT * FROM msp_procurement WHERE lower(commodity) = lower(%s) ORDER BY season DESC", (commodity,))
        rows = cur.fetchall()
    if not rows:
        raise HTTPException(404, f"no procurement data for {commodity}")
    facts = []
    for r in rows:
        key = f"{r['commodity']}|{r['season']}"
        if r["msp_rs_per_quintal"] is not None:
            facts.append(fact("msp", r["msp_rs_per_quintal"], "msp_procurement.csv", key, unit="Rs/quintal"))
        if r["coop_procurement_rate_rs_per_quintal"] is not None:
            facts.append(fact("coop_rate", r["coop_procurement_rate_rs_per_quintal"], "msp_procurement.csv", key,
                              unit="Rs/quintal"))
    return {"rows": [row(r) for r in rows], "facts": facts}


# ---------------------------------------------------------------------------
# weather and crop protection limits
# ---------------------------------------------------------------------------
@app.get("/weather")
def weather(district: str):
    """The 7-day forecast for a district, from the weather feed."""
    if not district.isalpha():                       # it becomes a file name, so letters only
        raise HTTPException(400, "bad district name")
    path = WEATHER_DIR / f"{district.lower()}.json"
    if not path.exists():
        raise HTTPException(404, f"no forecast for {district}")
    feed = json.loads(path.read_text())
    src = f"feeds/weather/{path.name}"
    fetched = datetime.fromisoformat(feed["fetched_at"])
    age_min = int((NOW - fetched).total_seconds() // 60)
    warnings = []
    if age_min > feed.get("cache_ttl_minutes", 60):
        warnings.append({"code": "stale", "message": f"The forecast was fetched {age_min} minutes ago."})
    facts = []
    for day in feed["forecast"]:
        for col, unit in (("rain_probability_pct", "%"), ("rain_mm", "mm"), ("wind_kmph", "km/h"),
                          ("temp_min_c", "C"), ("temp_max_c", "C")):
            facts.append(fact(col, day[col], src, f"{feed['district']}|{day['date']}", day["date"], unit))
    return {"district": feed["district"], "fetched_at": feed["fetched_at"], "forecast": feed["forecast"],
            "warnings": warnings, "facts": facts}


@app.get("/dose-limits")
def dose_limits(crop: str, chemical: str | None = None, target: str | None = None):
    """The approved products for a crop (and pest), with the most that may be used per acre."""
    with as_user(None) as cur:
        cur.execute(
            "SELECT d.*, c.status FROM dose_limits d JOIN chemicals c USING (chemical) "
            "WHERE lower(d.crop) = lower(%s) AND c.status = 'approved' "
            "AND (%s::text IS NULL OR lower(d.chemical) LIKE lower(%s) || '%%') "
            "AND (%s::text IS NULL OR lower(d.target) LIKE '%%' || lower(%s) || '%%')",
            (crop, chemical, chemical, target, target))
        rows = cur.fetchall()
    if not rows:
        raise HTTPException(404, f"no approved product listed for {crop}" + (f" / {target}" if target else ""))
    facts = []
    for r in rows:
        k = f"{r['chemical']}|{r['crop']}|{r['target']}"
        facts += [fact("chemical", r["chemical"], "dose_limits.csv", k), fact("target", r["target"], "dose_limits.csv", k),
                  fact("max_dose_per_acre", r["max_dose_per_acre"], "dose_limits.csv", k, unit=r["dose_unit"]),
                  fact("water_litres_per_acre", r["water_litres_per_acre"], "dose_limits.csv", k, unit="litres"),
                  fact("pre_harvest_interval_days", r["pre_harvest_interval_days"], "dose_limits.csv", k, unit="days"),
                  fact("max_sprays_per_season", r["max_sprays_per_season"], "dose_limits.csv", k)]
    return {"rows": [row(r) for r in rows], "facts": facts,
            "rule": "Never more than max_dose_per_acre. Always say the water per acre and the days before harvest. "
                    "Never give a dose for mixing two products (pesticide_safety_policy.md)."}


# ---------------------------------------------------------------------------
# supply chain
# ---------------------------------------------------------------------------
@app.get("/depots/stock")
def depot_stock(item: str, village: str | None = None, district: str | None = None, user=Depends(current_user)):
    """Stock of an item at the depot that serves a village or district.
    With no place given, a logged-in farmer gets their own depot."""
    with as_user(user) as cur:
        if not village and not district and user and user["role"] == "farmer":
            cur.execute("SELECT village FROM farmers WHERE farmer_id = %s", (user["id"],))
            village = (cur.fetchone() or {}).get("village")
        cur.execute(
            "SELECT d.depot_id, d.name AS depot_name, d.district, d.open_hours, i.* "
            "FROM depots d JOIN depot_inventory i USING (depot_id) "
            "WHERE (%(v)s::text IS NULL OR lower(%(v)s) = ANY(SELECT lower(x) FROM unnest(d.villages_served) x)) "
            "AND (%(d)s::text IS NULL OR lower(d.district) = lower(%(d)s)) "
            "AND lower(i.item_name) LIKE '%%' || lower(%(item)s) || '%%'",
            {"v": village, "d": district, "item": item})
        rows = cur.fetchall()
    if not rows:
        raise HTTPException(404, f"no stock record for '{item}'")
    facts = []
    for r in rows:
        key = f"{r['depot_id']}|{r['item_id']}"
        facts += [fact("qty_available", r["qty_available"], "depot_inventory.csv", key, r["last_updated"], r["unit"]),
                  fact("price", r["price_rs_per_unit"], "depot_inventory.csv", key, r["last_updated"], f"Rs/{r['unit']}")]
        if r["next_restock_date"]:
            facts.append(fact("next_restock_date", r["next_restock_date"], "depot_inventory.csv", key, r["last_updated"]))
    return {"rows": [row(r) for r in rows], "facts": facts}


@app.get("/cold-storage")
def cold_storage(crop: str, district: str | None = None):
    with as_user(None) as cur:
        cur.execute(
            "SELECT * FROM cold_storage WHERE lower(%s) = ANY(SELECT lower(x) FROM unnest(suitable_for) x) "
            "AND (%s::text IS NULL OR lower(district) = lower(%s)) ORDER BY free_quintal DESC",
            (crop, district, district))
        rows = cur.fetchall()
    facts = []
    for r in rows:
        k = r["facility_id"]
        facts += [fact("free_quintal", r["free_quintal"], "cold_storage.csv", k, r["last_updated"], "quintal"),
                  fact("rate", r["rate_rs_per_quintal_per_month"], "cold_storage.csv", k, r["last_updated"],
                       "Rs/quintal/month"),
                  fact("min_booking", r["min_booking_quintal"], "cold_storage.csv", k, r["last_updated"], "quintal")]
    return {"rows": [row(r) for r in rows], "facts": facts,
            "note": "The assistant can check space and rates but can't confirm a booking."}


# ---------------------------------------------------------------------------
# a farmer's own records (row-level security does the filtering)
# ---------------------------------------------------------------------------
@app.get("/farmers/{fid}/profile")
def profile(fid: str, user=Depends(need_login)):
    fid = resolve_farmer(fid, user)
    with as_user(user) as cur:
        cur.execute("SELECT farmer_id, state, district, village, preferred_language, land_acres, category, crops, "
                    "field_officer_id FROM farmers WHERE farmer_id = %s", (fid,))
        r = cur.fetchone()
    if not r:
        not_visible("farmer")
    return row(r)


# What a flagged order means, in words a farmer can be told (see DATA_QUALITY.md).
ORDER_NOTES = {
    "overdue_no_reason": "This order is past its expected date and no reason is recorded. The field officer will check.",
    "delivery_date_in_future": "The delivery date in the records is after today, so delivery isn't confirmed. "
                               "The field officer will check.",
}


def order_row(r: dict) -> dict:
    out = row(r)
    flag = out.pop("quality_flag", None)
    if flag:
        out["note"] = ORDER_NOTES.get(flag, "This record looks wrong. The field officer will check.")
        if flag == "delivery_date_in_future":
            out.pop("delivered_on", None)
    return out


@app.get("/farmers/{fid}/orders")
def orders(fid: str, item: str | None = None, user=Depends(need_login)):
    fid = resolve_farmer(fid, user)
    with as_user(user) as cur:
        cur.execute(
            "SELECT o.*, i.qty_available AS depot_qty, i.next_restock_date AS depot_restock "
            "FROM orders o LEFT JOIN depot_inventory i USING (depot_id, item_id) "
            "WHERE o.farmer_id = %s AND (%s::text IS NULL OR lower(o.item_name) LIKE '%%' || lower(%s) || '%%') "
            "ORDER BY (o.status IN ('placed','packed','dispatched')) DESC, (o.delay_reason IS NOT NULL) DESC, "
            "o.ordered_on DESC",
            (fid, item, item))
        rows = cur.fetchall()
    if not rows:
        not_visible("orders")
    facts = []
    for r in rows:
        k = r["order_id"]
        facts += [fact("order_id", k, "orders.csv", k), fact("status", r["status"], "orders.csv", k),
                  fact("amount_rs", r["amount_rs"], "orders.csv", k, unit="Rs"),
                  fact("qty", r["qty"], "orders.csv", k, unit=r["unit"]),
                  fact("ordered_on", r["ordered_on"], "orders.csv", k)]
        if r["expected_delivery"]:
            facts.append(fact("expected_delivery", r["expected_delivery"], "orders.csv", k))
        if r["delivered_on"] and r["quality_flag"] != "delivery_date_in_future":
            facts.append(fact("delivered_on", r["delivered_on"], "orders.csv", k))
        if r["depot_restock"]:
            facts.append(fact("depot_restock_date", r["depot_restock"], "depot_inventory.csv",
                              f"{r['depot_id']}|{r['item_id']}"))
    return {"rows": [order_row(r) for r in rows], "facts": facts,
            "policy": "Delivery within 7 days if in stock; within 2 days of restock if not "
                      "(input_ordering_policy.docx, section 4)."}


@app.get("/farmers/{fid}/loan")
def loan(fid: str, user=Depends(need_login)):
    fid = resolve_farmer(fid, user)
    with as_user(user) as cur:
        cur.execute("SELECT * FROM loans WHERE farmer_id = %s", (fid,))
        r = cur.fetchone()
        if not r:
            cur.execute("SELECT 1 FROM farmers WHERE farmer_id = %s", (fid,))
            if cur.fetchone():
                return {"loan": None, "facts": [], "message": "No KCC loan found in the records."}
            not_visible("loan")
    k = r["loan_id"]
    days_overdue = max(0, (TODAY - r["next_due_date"]).days)   # worked out from the dates, not trusted blindly
    facts = [fact("loan_id", k, "loans.csv", k),
             fact("outstanding_rs", r["outstanding_rs"], "loans.csv", k, unit="Rs"),
             fact("sanctioned_limit_rs", r["sanctioned_limit_rs"], "loans.csv", k, unit="Rs"),
             fact("next_due_date", r["next_due_date"], "loans.csv", k),
             fact("next_due_amount_rs", r["next_due_amount_rs"], "loans.csv", k, unit="Rs"),
             fact("status", "overdue" if days_overdue else "regular", "loans.csv", k),
             fact("days_overdue", days_overdue, "loans.csv", k, unit="days"),
             fact("interest_rate_pct", r["interest_rate_pct"], "loans.csv", k, unit="%"),
             fact("prompt_repayment_rate_pct", r["prompt_repayment_rate_pct"], "loans.csv", k, unit="%")]
    return {"loan": row(r), "facts": facts}


@app.get("/farmers/{fid}/ledger")
def ledger(fid: str, limit: int = Query(10, le=50), user=Depends(need_login)):
    fid = resolve_farmer(fid, user)
    with as_user(user) as cur:
        cur.execute("SELECT * FROM ledger WHERE farmer_id = %s ORDER BY date DESC, txn_id DESC LIMIT %s", (fid, limit))
        rows = cur.fetchall()
    if not rows:
        not_visible("ledger")
    latest = rows[0]
    pending = [r for r in rows if r["pending"]]
    facts = [fact("balance_rs", latest["member_account_balance_rs"], "ledger.csv", latest["txn_id"], latest["date"], "Rs")]
    for p in pending:
        facts.append(fact("pending_rs", p["amount_rs"], "ledger.csv", p["txn_id"], p["date"], "Rs"))
    for r in rows[:5]:
        facts.append(fact("txn_amount_rs", r["amount_rs"], "ledger.csv", r["txn_id"], r["date"], "Rs"))
        if r["reference"]:
            facts.append(fact("txn_reference", r["reference"], "ledger.csv", r["txn_id"], r["date"]))
    return {"rows": [row(r) for r in rows], "facts": facts,
            "note": "Payments marked 'pending release' are counted in the balance but not yet sent "
                    "(member_payments_policy.pdf, section 2)." if pending else None}


@app.get("/farmers/{fid}/claims")
def claims(fid: str, user=Depends(need_login)):
    fid = resolve_farmer(fid, user)
    with as_user(user) as cur:
        cur.execute("SELECT * FROM insurance_claims WHERE farmer_id = %s ORDER BY loss_reported_on DESC", (fid,))
        rows = cur.fetchall()
    if not rows:
        not_visible("insurance claims")
    facts = []
    for r in rows:
        k = r["claim_id"]
        facts += [fact("claim_id", k, "insurance_claims.csv", k), fact("status", r["status"], "insurance_claims.csv", k)]
        for col, unit in (("approved_amount_rs", "Rs"), ("paid_on", None), ("sum_insured_rs", "Rs"),
                          ("assessed_loss_pct", "%"), ("loss_reported_on", None)):
            if r[col] is not None:
                facts.append(fact(col, r[col], "insurance_claims.csv", k, unit=unit))
    return {"rows": [row(r) for r in rows], "facts": facts}


@app.get("/farmers/{fid}/bookings")
def bookings(fid: str, user=Depends(need_login)):
    fid = resolve_farmer(fid, user)
    with as_user(user) as cur:
        cur.execute("SELECT * FROM storage_bookings WHERE farmer_id = %s", (fid,))
        rows = cur.fetchall()
    return {"rows": [row(r) for r in rows],
            "facts": [fact(c, r[c], "storage_bookings.csv", r["booking_id"]) for r in rows
                      for c in ("booking_id", "quantity_quintal", "to_date", "amount_due_rs", "status")]}


@app.get("/farmers/{fid}/applications")
def applications(fid: str, user=Depends(need_login)):
    fid = resolve_farmer(fid, user)
    with as_user(user) as cur:
        cur.execute("SELECT * FROM subsidy_applications WHERE farmer_id = %s", (fid,))
        rows = cur.fetchall()
    facts = []
    for r in rows:
        k = r["application_id"]
        for col in ("application_id", "status", "subsidy_rs", "area_acres", "note", "applied_on", "paid_on"):
            if r[col] is not None:
                facts.append(fact(col, r[col], "subsidy_applications.csv", k))
    return {"rows": [row(r) for r in rows], "facts": facts}


@app.get("/farmers/{fid}/drip-subsidy")
def drip_subsidy(fid: str, acres: float | None = Query(None, gt=0, le=100), user=Depends(need_login)):
    """The most drip subsidy this farmer can get, by the current circular.
    Category and land come from the farmer's own record, not from the question."""
    fid = resolve_farmer(fid, user)
    with as_user(user) as cur:
        cur.execute("SELECT category, land_acres FROM farmers WHERE farmer_id = %s", (fid,))
        farmer = cur.fetchone()
        if not farmer:
            not_visible("farmer")
        cur.execute("SELECT current_document FROM schemes WHERE scheme_id = 'SCH-DRIP'")
        doc = cur.fetchone()["current_document"]
        cur.execute("SELECT text FROM doc_chunks WHERE path = %s ORDER BY chunk_no", (doc,))
        text = "\n".join(r["text"] for r in cur.fetchall())
    try:
        rates = subsidy.read_rates(text)
    except subsidy.CantRead as e:
        raise HTTPException(503, f"the current drip circular can't be read: {e}")
    out = subsidy.work_out(rates, farmer["category"], float(farmer["land_acres"]), acres)
    circular = doc.rsplit("/", 1)[-1]
    facts = [fact("category", farmer["category"], "farmers.csv", fid),
             fact("land_acres", farmer["land_acres"], "farmers.csv", fid, unit="acres")]
    facts += [fact(k, out[k], circular, "SCH-DRIP", unit=u) for k, u in
              (("subsidy_pct", "%"), ("unit_cost_cap_per_acre", "Rs"), ("acres_counted", "acres"),
               ("max_subsidy_rs", "Rs"))]
    return {**out, "farmer_id": fid, "circular": circular,
            "rule": "This is the most the farmer can get, not a promise: it depends on the field inspection, "
                    "the documents and an approved supplier's quotation.",
            "facts": facts}


# ---------------------------------------------------------------------------
# reference tables (public; the safety service reads these)
# ---------------------------------------------------------------------------
@app.get("/reference/{name}")
def reference(name: str):
    allowed = {"chemicals", "dose_limits", "glossary", "schemes", "depots", "msp_procurement"}
    if name not in allowed:
        raise HTTPException(404, "unknown reference table")
    with as_user(None) as cur:
        cur.execute(f"SELECT * FROM {name}")   # name is checked against the list above
        return [row(r) for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# expert tickets
# ---------------------------------------------------------------------------
class NewTicket(BaseModel):
    question: str = ""               # the farmer's words; empty for a photo sent on its own
    details: str | None = None       # for the expert only, e.g. what the photo seemed to show
    language: str | None = None
    domain: str
    reason: str


@app.post("/tickets")
def create_ticket(t: NewTicket, user=Depends(need_login)):
    if user["role"] != "farmer":
        raise HTTPException(403, "only farmers raise tickets")
    with as_user(user) as cur:
        cur.execute("SELECT pick_expert(%s, %s) AS expert", (t.domain, t.language))
        expert = cur.fetchone()["expert"]
        cur.execute(
            "INSERT INTO tickets (ticket_id, farmer_id, question, details, language, domain, reason, assigned_expert) "
            "VALUES ('T-' || lpad(nextval('ticket_seq')::text, 4, '0'), %s, %s, %s, %s, %s, %s, %s) RETURNING ticket_id",
            (user["id"], t.question, t.details, t.language, t.domain, t.reason, expert))
        tid = cur.fetchone()["ticket_id"]
    return {"ticket_id": tid, "assigned_domain": t.domain}


@app.get("/tickets")
def list_tickets(user=Depends(need_login)):
    """The tickets this user may see (row-level security decides): a farmer's
    own, an officer's district, the ones assigned to an expert. Open first.
    The farmer's name and village come only while the farmer row is visible
    (for an expert, while the ticket is open); never the phone number."""
    with as_user(user) as cur:
        cur.execute(
            "SELECT t.ticket_id, t.farmer_id, t.question, t.details, t.language, t.domain, t.reason, t.status, "
            "       t.assigned_expert, t.answer, t.created_at, t.answered_at, "
            "       f.name AS farmer_name, f.village, f.district, f.crops, "
            "       EXISTS (SELECT 1 FROM ticket_photos p WHERE p.ticket_id = t.ticket_id) AS has_photo "
            "FROM tickets t LEFT JOIN farmers f ON f.farmer_id = t.farmer_id "
            "ORDER BY (t.status = 'open') DESC, t.created_at DESC")
        rows = [row(r) for r in cur.fetchall()]
    if user["role"] == "farmer":
        for r in rows:
            r.pop("details")      # the model's notes are for the expert
    return rows


MAX_PHOTO_BYTES = 2_000_000      # the speech service sends a 1024 px copy, well under this


@app.post("/tickets/{tid}/photo")
async def add_ticket_photo(tid: str, request: Request, user=Depends(need_login)):
    """The farmer's photo for a ticket they raised. Only a JPEG (the speech
    service's re-encoded copy); the database checks it's their ticket."""
    if user["role"] != "farmer":
        raise HTTPException(403, "only the farmer who raised the ticket can add its photo")
    data = await request.body()
    if not data.startswith(b"\xff\xd8") or len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(400, "expected a JPEG under 2 MB")
    with as_user(user) as cur:
        cur.execute("SELECT 1 FROM tickets WHERE ticket_id = %s", (tid,))
        if not cur.fetchone():
            raise HTTPException(404, "no such ticket")
        cur.execute("INSERT INTO ticket_photos (ticket_id, jpeg) VALUES (%s, %s) ON CONFLICT DO NOTHING", (tid, data))
    return {"ticket_id": tid, "photo": True}


@app.get("/tickets/{tid}/photo")
def ticket_photo(tid: str, user=Depends(need_login)):
    with as_user(user) as cur:
        cur.execute("SELECT jpeg FROM ticket_photos WHERE ticket_id = %s", (tid,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "no photo")
    return Response(bytes(r["jpeg"]), media_type="image/jpeg", headers={"cache-control": "private, max-age=3600"})


class Reply(BaseModel):
    answer: str


@app.post("/tickets/{tid}/answer")
def answer_ticket(tid: str, body: Reply, user=Depends(need_login)):
    """An expert answers a ticket assigned to them. Once only: an answered
    ticket can't be changed from here."""
    if user["role"] != "expert":
        raise HTTPException(403, "only the assigned expert can answer")
    text = body.answer.strip()
    if not text or len(text) > 2000:
        raise HTTPException(400, "the answer must be 1 to 2000 characters")
    with as_user(user) as cur:
        cur.execute("UPDATE tickets SET answer = %s, status = 'answered', answered_at = now() "
                    "WHERE ticket_id = %s AND status = 'open' RETURNING ticket_id, status, answered_at", (text, tid))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "no open ticket with that number is assigned to you")
    return row(r)


@app.get("/admin/data-issues")
def data_issues(user=Depends(need_login)):
    if user["role"] != "admin":
        raise HTTPException(403, "admin only")
    with as_user(user) as cur:
        cur.execute("SELECT * FROM admin_data_issues()")
        return [row(r) for r in cur.fetchall()]
