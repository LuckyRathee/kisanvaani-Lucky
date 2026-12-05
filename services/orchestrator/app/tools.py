"""The tools each agent can call. Every tool is a read from data-api, made with
the caller's own login token, so row-level security still applies: an agent
can never see more than the person asking.

For a farmer, "whose records" is always "me". The model can't change that,
even if it passes another farmer's ID.
"""
import os

import httpx

DATA_API = os.environ.get("DATA_API_URL", "http://data-api:8000")
client = httpx.AsyncClient(base_url=DATA_API, timeout=15)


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

# name -> (definition, data-api path, which args go in the query)
TOOLS = {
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
    private = "{fid}" in TOOLS[name][1]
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
    r.raise_for_status()
    return r.json()
