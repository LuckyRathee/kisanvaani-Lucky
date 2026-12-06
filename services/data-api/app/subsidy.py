"""Drip subsidy: how much a farmer can get, worked out from the current circular.

The rates aren't copied into the code. They're read from the text of the
circular that schemes.csv names as current (today the 2026 one), so when a new
circular replaces it the answer follows. If the text can't be read, we say so
and the agent sends the question to a person instead of guessing.

Circular 2026/DRIP/11, section 1:
    Small and marginal (up to 5 acres) 55%
    Other farmers 45%
    The unit cost used to calculate subsidy is capped at Rs 60,000 per acre.
Section 2: Subsidy is given for up to 5 acres per farmer.
"""
import re

SMALL = re.compile(r"small and marginal[^\n%]*?(\d+(?:\.\d+)?)\s*%", re.I)
OTHER = re.compile(r"other farmers[^\n%]*?(\d+(?:\.\d+)?)\s*%", re.I)
CAP = re.compile(r"capped at\s*(?:rs\.?|₹)\s*([\d,]+)\s*per acre", re.I)
AREA = re.compile(r"up to\s*(\d+(?:\.\d+)?)\s*acres per farmer", re.I)


class CantRead(Exception):
    pass


def number(s: str) -> float:
    n = float(s.replace(",", ""))
    return int(n) if n == int(n) else n


def read_rates(text: str) -> dict:
    """The rates from the circular's text. Raises CantRead if any is missing."""
    found = {}
    for key, pattern in (("small_marginal_pct", SMALL), ("other_pct", OTHER),
                         ("unit_cost_cap_per_acre", CAP), ("max_acres", AREA)):
        m = pattern.search(text)
        if not m:
            raise CantRead(f"couldn't find {key} in the circular")
        found[key] = number(m.group(1))
    return found


def work_out(rates: dict, category: str, land_acres: float, acres: float | None = None) -> dict:
    """The most a farmer can get. Small and marginal farmers get the higher
    rate. The area counted is what they asked about, but never more than the
    land they hold or the circular's limit."""
    small = (category or "").lower() in ("small", "marginal")
    pct = rates["small_marginal_pct"] if small else rates["other_pct"]
    counted = min(x for x in (acres, land_acres, rates["max_acres"]) if x)
    amount = round(pct / 100 * rates["unit_cost_cap_per_acre"] * counted)
    return {"rate_group": "small_and_marginal" if small else "other", "subsidy_pct": pct,
            "unit_cost_cap_per_acre": rates["unit_cost_cap_per_acre"], "acres_counted": number(str(counted)),
            "max_subsidy_rs": amount}
