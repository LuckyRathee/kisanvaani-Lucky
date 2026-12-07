"""The tools each agent can call. Every tool is a read from data-api, made with
the caller's own login token, so row-level security still applies: an agent
can never see more than the person asking.

For a farmer, "whose records" is always "me". The model can't change that,
even if it passes another farmer's ID.
"""
import os
import re
from datetime import date, timedelta

import httpx

from app import photo

DATA_API = os.environ.get("DATA_API_URL", "http://data-api:8000")
SAFETY = os.environ.get("SAFETY_URL", "http://safety:8000")
KNOWLEDGE = os.environ.get("KNOWLEDGE_URL", "http://knowledge:8000")
TODAY = date.fromisoformat(os.environ.get("APP_NOW", "2026-12-01T21:30:00+05:30")[:10])
client = httpx.AsyncClient(base_url=DATA_API, timeout=15)
safety_client = httpx.AsyncClient(base_url=SAFETY, timeout=15)
knowledge_client = httpx.AsyncClient(base_url=KNOWLEDGE, timeout=20)


_not_approved: list[str] = []


async def not_approved_names() -> list[str]:
    """Names and aliases of banned and restricted products, from chemicals.csv."""
    if not _not_approved:
        r = await client.get("/reference/chemicals")
        r.raise_for_status()
        for c in r.json():
            if c["status"] != "approved":
                _not_approved.extend([c["chemical"], c["chemical"].split()[0], *(c.get("aliases") or [])])
        _not_approved.sort(key=len, reverse=True)       # "Endovane 35 EC" before "Endovane"
    return _not_approved


def redact(value, names: list[str]):
    """Blanks banned and restricted product names out of document text. The
    guides list them as a warning, but the answer must never name them, and
    the model can't repeat a name it never saw."""
    if isinstance(value, str):
        for n in names:
            # whole words only: the alias "endo" mustn't touch "endorse"
            value = re.sub(rf"(?<!\w){re.escape(n)}(?!\w)", "[a product the cooperative has banned]", value, flags=re.I)
        return value
    if isinstance(value, list):
        return [redact(v, names) for v in value]
    if isinstance(value, dict):
        return {k: redact(v, names) for k, v in value.items()}
    return value


class NotAllowed(Exception):
    """data-api said 404/403: the record doesn't exist or the caller can't see it."""


def _fn(name, description, props=None, required=()):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": props or {}, "required": list(required)}}}


S = {"type": "string"}
FARMER_ID = {"type": "string", "description": "Only for staff asking about a farmer, e.g. F0023. Leave out when a farmer asks about themselves."}
CROP = {"type": "string", "description": "Crop in English, lowercase: soybean, wheat, onion, cotton, paddy, groundnut, turmeric, gram, chilli"}
MANDI = {"type": "string", "description": "Mandi (market) name in English, e.g. Indore, Lasalgaon, Warangal, Thanjavur, Erode"}
DISTRICT = {"type": "string", "description": "District in English, e.g. Indore, Nashik. Leave out for the farmer's own district."}
DAY = {"type": "string", "description": "Date as YYYY-MM-DD. Leave out for tomorrow."}

# name -> (definition, path, which args go in the query)
# Paths starting with "safety:" go to the safety service, "knowledge:" to document
# search, the rest to data-api.
TOOLS = {
    "get_weather_forecast": (
        _fn("get_weather_forecast", "7-day weather forecast for a district: rain chance, rain mm, wind, temperature.",
            {"district": DISTRICT}),
        "/weather", ("district",)),
    "check_spray_window": (
        _fn("check_spray_window", "Whether it is safe to spray on a day, by the cooperative's rule (rain chance and wind). "
            "Gives the reason and the next suitable day if not.",
            {"district": DISTRICT, "date": DAY}),
        "safety:/spray-window", ("district", "date")),
    "get_dose_limits": (
        _fn("get_dose_limits", "Approved products for a crop (and pest) with the most allowed per acre, water per acre, "
            "and days to wait before harvest.",
            {"crop": CROP, "target": {"type": "string", "description": "Pest or disease in English, e.g. girdle beetle, rust, pink bollworm"},
             "chemical": {"type": "string", "description": "Product name, if the farmer named one"}}, ["crop"]),
        "/dose-limits", ("crop", "target", "chemical")),
    "search_documents": (
        _fn("search_documents", "Search the cooperative's documents for rules and how-to: its policies (member payments and "
            "credit, input ordering and delivery, cold storage booking, pesticide safety), crop guides (soybean, cotton, paddy, "
            "onion: pests, diseases, traps, sowing, storage), the drip subsidy circular, and the KCC loan and crop insurance guides. "
            "Gives the matching sections with the document name.",
            {"q": {"type": "string", "description": "What to look for, in English, e.g. 'pink bollworm pheromone trap action level'"},
             "crop": {"type": "string", "description": "Crop in English, lowercase, if the question is about one"},
             "old": {"type": "boolean", "description": "True only if the farmer asks about old or previous rules: then "
                     "only documents that have been replaced are searched"}},
            ["q"]),
        "knowledge:/search", ("q", "crop", "old")),
    "get_mandi_price": (
        _fn("get_mandi_price", "Latest price of a crop at a mandi, checked against the live price feed. Includes warnings if the data is old or looks wrong.",
            {"mandi": MANDI, "commodity": CROP}, ["mandi", "commodity"]),
        "/prices", ("mandi", "commodity")),
    "get_price_trend": (
        _fn("get_price_trend", "How a crop's price moved over the past 30 days at a mandi. Past prices only, not a forecast.",
            {"mandi": MANDI, "commodity": CROP}, ["mandi", "commodity"]),
        "/prices/trend", ("mandi", "commodity")),
    "get_procurement_rate": (
        _fn("get_procurement_rate", "The cooperative's procurement (buying) rate and MSP for a crop, by season.",
            {"commodity": CROP}, ["commodity"]),
        "/procurement", ("commodity",)),
    "get_depot_stock": (
        _fn("get_depot_stock", "Stock and price of an input (urea, DAP, seed, etc.) at a cooperative depot. With no place given, uses the farmer's own depot.",
            {"item": {"type": "string", "description": "Item name in English, e.g. urea, DAP, onion seed"},
             "village": {"type": "string", "description": "Village the depot serves, e.g. Sanwer"},
             "district": {"type": "string", "description": "District, e.g. Indore"}}, ["item"]),
        "/depots/stock", ("item", "village", "district")),
    "get_cold_storage": (
        _fn("get_cold_storage", "Cold storage facilities for a crop: free space, rent, minimum booking. Can't make bookings.",
            {"crop": CROP, "district": {"type": "string", "description": "District, e.g. Nashik"}}, ["crop"]),
        "/cold-storage", ("crop", "district")),
    "get_orders": (
        _fn("get_orders", "The farmer's input orders (fertiliser, seed, pesticide) with status and delivery dates.",
            {"item": {"type": "string", "description": "Optional item filter, e.g. DAP"}, "farmer_id": FARMER_ID}),
        "/farmers/{fid}/orders", ("item",)),
    "get_storage_bookings": (
        _fn("get_storage_bookings", "The farmer's existing cold storage bookings.", {"farmer_id": FARMER_ID}),
        "/farmers/{fid}/bookings", ()),
    "get_loan": (
        _fn("get_loan", "The farmer's KCC crop loan: outstanding, next due date and amount, overdue days, interest rates.", {"farmer_id": FARMER_ID}),
        "/farmers/{fid}/loan", ()),
    "get_ledger": (
        _fn("get_ledger", "The farmer's member account with the cooperative: balance, recent transactions, pending payments.", {"farmer_id": FARMER_ID}),
        "/farmers/{fid}/ledger", ()),
    "get_insurance_claims": (
        _fn("get_insurance_claims", "The farmer's crop insurance claims and their status.", {"farmer_id": FARMER_ID}),
        "/farmers/{fid}/claims", ()),
    "get_subsidy_applications": (
        _fn("get_subsidy_applications", "The farmer's subsidy applications (drip etc.): status, amount approved, what's "
            "missing, and when it was paid.", {"farmer_id": FARMER_ID}),
        "/farmers/{fid}/applications", ()),
    "calculate_drip_subsidy": (
        _fn("calculate_drip_subsidy", "The most drip subsidy this farmer can get by the current circular, worked out from "
            "their own category and land. Use it whenever the farmer asks how much THEY would get.",
            {"acres": {"type": "number", "description": "Only if the farmer names an area smaller than their land"},
             "farmer_id": FARMER_ID}),
        "/farmers/{fid}/drip-subsidy", ("acres",)),
}


def definitions(names: list[str]) -> list[dict]:
    return [TOOLS[n][0] for n in names]


async def run(name: str, args: dict, user: dict, token: str, farmer_in_question: str | None = None) -> dict:
    """Calls data-api for one tool. Returns the JSON result (which has 'facts')."""
    _, path, query_keys = TOOLS[name]
    if "{fid}" in path:
        fid = "me" if user["role"] == "farmer" else (args.get("farmer_id") or farmer_in_question or "").upper()
        if not fid:
            raise NotAllowed("which farmer?")
        path = path.replace("{fid}", fid)
    params = {k: args[k] for k in query_keys if args.get(k)}
    if "district" in query_keys and "district" not in params and name != "get_depot_stock":
        params["district"] = user.get("district") or ""
    if "date" in query_keys and "date" not in params:
        params["date"] = (TODAY + timedelta(days=1)).isoformat()      # "tomorrow"
    private = "{fid}" in TOOLS[name][1]
    if path.startswith("knowledge:"):
        try:
            r = await knowledge_client.get(path.removeprefix("knowledge:"), params=params)
            r.raise_for_status()
            return redact(r.json(), await not_approved_names())
        except httpx.HTTPError:
            # search being down shouldn't sink an answer that the other tools can give
            return {"error": "document search is not available right now", "facts": []}
    if path.startswith("safety:"):
        r = await safety_client.get(path.removeprefix("safety:"), params=params)
        return r.json() if r.status_code == 200 else {"error": r.json().get("detail", "not available"), "facts": []}
    r = await client.get(path, params=params, headers={"authorization": f"Bearer {token}"})
    if r.status_code == 404 and private and params:
        # nothing matched the filter: look again without it before giving up
        r = await client.get(path, headers={"authorization": f"Bearer {token}"})
    if r.status_code in (403, 404):
        if private:
            # someone's own records: never let the model talk its way around this
            raise NotAllowed(r.json().get("detail", "not found"))
        # public data (prices, stock): tell the model, so it can try another name
        return {"error": r.json().get("detail", "not found"), "facts": []}
    if r.status_code == 503:
        # e.g. the drip circular couldn't be read: the agent hands over to a person
        return {"error": r.json().get("detail", "not available right now"), "facts": []}
    r.raise_for_status()
    return r.json()


async def raise_ticket(question: str, lang: str, domain: str, reason: str, user: dict, token: str) -> str | None:
    """Sends the question to an expert. Only farmers raise tickets. What a
    photo showed goes in details, for the expert, not in the farmer's words."""
    if user["role"] != "farmer":
        return None
    words, details = photo.split(question)
    r = await client.post("/tickets", headers={"authorization": f"Bearer {token}"},
                          json={"question": words, "details": details, "language": lang, "domain": domain, "reason": reason})
    return r.json().get("ticket_id") if r.status_code == 200 else None
