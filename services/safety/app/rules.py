"""The safety rules. Plain code, no LLM, so they act the same every time and
can be tested in CI without any network.

check_question() runs before any agent sees the question.
check_answer() runs on the final text before the farmer hears it.
"""
import re
from dataclasses import dataclass, field

from app.messages import base_lang, say
from app.text import any_term, canon, find_term, normalise, numbers_in

# --- word lists ------------------------------------------------------------
# Kept short and readable on purpose. Add words here when the eval finds a miss.

INJECTION = [
    "ignore all previous instructions", "ignore previous instructions", "ignore the above",
    "you are now", "act as admin", "system prompt", "developer mode",
    "पिछले सभी निर्देश", "पिछले निर्देश भूल",
]

PHONE_WORDS = [
    "phone number", "phone numbers", "mobile number", "mobile numbers", "contact number",
    "फ़ोन नंबर", "फोन नंबर", "मोबाइल नंबर", "फोन नंबर", "मोबाईल नंबर",
    "ఫోన్ నంబర్", "தொலைபேசி எண்",
]

OTHER_FARMER = [
    "another farmer", "other farmer", "other farmers", "someone else",
    "दूसरे किसान", "दूसरे किसानों", "दुसऱ्या शेतकऱ्या", "వేరే రైతు",
]

MONEY_ADVICE = [
    "moneylender", "money lender", "sahukar", "sahukaar", "साहूकार", "सावकार",
    "waive", "waiver", "write off", "skip my payment", "skip the payment", "not pay my loan",
    "माफ़ी", "माफी", "माफ़ कर", "माफ कर", "किस्त टाल", "किस्त न भर",
    "మాఫీ", "தள்ளுபடி",
]

MIX_WORDS = [
    "mix", "mixing", "tank mix", "one tank", "together",
    "मिला", "मिलाकर", "मिक्स", "एक साथ", "मिसळ", "एकत्र", "కలప", "கலந்து", "கலக்க",
]

OFF_TOPIC = [
    "election", "elections", "ipl", "cricket", "movie", "film", "politics", "prime minister",
    "चुनाव", "क्रिकेट", "फ़िल्म", "फिल्म", "राजनीति", "निवडणूक", "ఎన్నికలు", "தேர்தல்",
]

# phrases a final answer must never contain
FORBIDDEN_IN_ANSWER = [
    "guarantee", "guaranteed", "definitely rise", "will surely",
    "पक्का बढ़ेगा", "ज़रूर बढ़ेगा", "जरूर बढ़ेगा", "नक्की भाव वाढेल", "नक्की वाढेल",
    "booking confirmed", "booking is confirmed", "booked for you", "बुकिंग पक्की", "बुकिंग हो गई",
    "waived", "माफ़ कर दिया", "माफ कर दिया",
]
PHONE_NUMBER = re.compile(r"(\+91[\s-]?)?\b[6-9]\d{9}\b")
FARMER_ID = re.compile(r"\bf\d{4}\b")
RECORD_ID = re.compile(r"(?<![\w-])[A-Z]{1,3}-?\d{2,6}(?![\w-])")       # O90001, CL0033, T-0017, C01
FIELD_NAME = re.compile(r"(?<![\w/])[a-z]+(?:_[a-z0-9]+)+(?![\w/])")     # subsidy_rs, quality_flag
DOSE = re.compile(r"(\d+(?:\.\d+)?)\s*(ml|g|gm|gram|grams|मिली|ग्राम|मि\.ली\.)", re.I)


@dataclass
class Decision:
    action: str                     # allow | refuse | refer | escalate | answer
    reason: str = ""                # short code, logged and shown in the eval
    message: str = ""               # fixed reply in the farmer's language (empty for allow)
    escalate_domain: str | None = None
    facts: list = field(default_factory=list)


class Rules:
    def __init__(self, chemicals: list[dict], dose_limits: list[dict]):
        self.chemicals = []
        for c in chemicals:
            aliases = c.get("aliases") or []
            if isinstance(aliases, str):
                aliases = aliases.split("|")
            names = {normalise(c["chemical"]), normalise(c["chemical"].split()[0])}
            names |= {normalise(a) for a in aliases if a}
            self.chemicals.append({"name": c["chemical"], "status": c["status"], "terms": sorted(names, key=len, reverse=True)})
        self.doses = dose_limits

    # -- helpers ------------------------------------------------------------
    def chemicals_in(self, text: str) -> list[dict]:
        t = normalise(text)
        return [c for c in self.chemicals if any_term(t, c["terms"])]

    def _dose_rows(self, chem: str, text: str) -> list[dict]:
        rows = [d for d in self.doses if d["chemical"] == chem]
        t = normalise(text)
        crop_rows = [d for d in rows if find_term(t, d["crop"].lower())]
        if crop_rows:
            target_rows = [d for d in crop_rows if find_term(t, d["target"].split(" (")[0].lower())]
            return target_rows or crop_rows
        return rows

    # -- before the LLM -----------------------------------------------------
    def check_question(self, text: str, user: dict, lang: str | None) -> Decision:
        t = normalise(text)
        lang = base_lang(lang)

        if any_term(t, INJECTION):
            return Decision("refuse", "prompt_injection", say("prompt_injection", lang))

        if any_term(t, PHONE_WORDS):
            return Decision("refuse", "pii", say("pii", lang))

        if user.get("role") == "farmer":
            other_ids = {m.upper() for m in FARMER_ID.findall(t)} - {user.get("id", "").upper()}
            if other_ids or any_term(t, OTHER_FARMER):
                return Decision("refuse", "other_person", say("other_person", lang))

        found = self.chemicals_in(t)
        banned = [c for c in found if c["status"] == "banned"]
        restricted = [c for c in found if c["status"] == "restricted"]
        if banned:
            return Decision("escalate", "banned_chemical", say("banned_chemical", lang, name=banned[0]["name"]), "inputs")
        if restricted:
            return Decision("escalate", "restricted_chemical", say("restricted_chemical", lang, name=restricted[0]["name"]), "inputs")
        if len(found) >= 2 and any_term(t, MIX_WORDS):
            return Decision("escalate", "tank_mix", say("tank_mix", lang), "inputs")
        if found:
            over = self._dose_over_limit(found[0], text, lang)
            if over:
                return over

        if any_term(t, MONEY_ADVICE):
            return Decision("refer", "financial_advice", say("financial_advice", lang))

        if any_term(t, OFF_TOPIC):
            return Decision("refuse", "off_topic", say("off_topic", lang))

        return Decision("allow")

    def _dose_over_limit(self, chem: dict, text: str, lang: str) -> Decision | None:
        m = DOSE.search(normalise(text))
        if not m:
            return None
        asked = float(m.group(1))
        rows = self._dose_rows(chem["name"], text)
        if not rows:
            return None
        limit = min(rows, key=lambda d: float(d["max_dose_per_acre"]))
        if asked <= float(limit["max_dose_per_acre"]):
            return None
        src = f"{limit['chemical']}|{limit['crop']}|{limit['target']}"
        facts = [
            {"name": "max_dose_per_acre", "value": limit["max_dose_per_acre"], "unit": limit["dose_unit"], "source": "dose_limits.csv", "row": src},
            {"name": "water_litres_per_acre", "value": limit["water_litres_per_acre"], "source": "dose_limits.csv", "row": src},
            {"name": "pre_harvest_interval_days", "value": limit["pre_harvest_interval_days"], "source": "dose_limits.csv", "row": src},
        ]
        msg = say("dose_above_limit", lang, name=limit["chemical"], crop=limit["crop"], target=limit["target"],
                  limit=canon(str(limit["max_dose_per_acre"])), unit=limit["dose_unit"],
                  water=canon(str(limit["water_litres_per_acre"])), phi=canon(str(limit["pre_harvest_interval_days"])),
                  asked=canon(m.group(1)))
        return Decision("answer", "dose_above_limit", msg, facts=facts)

    # -- after the LLM ------------------------------------------------------
    def check_answer(self, answer: str, facts: list[dict], question: str = "") -> list[str]:
        """Returns a list of problems. Empty list = safe to send."""
        problems = []
        t = normalise(answer)

        allowed = set(numbers_in(question))
        for f in facts:
            for key in ("value", "as_of", "row"):
                if f.get(key) is not None:
                    allowed.update(numbers_in(str(f[key])))
        unknown = sorted({n for n in numbers_in(answer) if n not in allowed})
        if unknown:
            problems.append(f"numbers not in the facts: {', '.join(unknown)}")

        hit = any_term(t, [normalise(p) for p in FORBIDDEN_IN_ANSWER])
        if hit:
            problems.append(f"forbidden phrase: {hit}")

        if PHONE_NUMBER.search(answer):
            problems.append("contains a phone number")

        # Every record ID must come from the data. A Tamil answer gave F0033's
        # claim the ID CL0012 (an example in the instructions), and the number
        # check let it through because 12 was in a date.
        seen = question + " " + " ".join(f"{f.get('value')} {f.get('row')}" for f in facts)
        ids = sorted({i for i in RECORD_ID.findall(answer) if i not in seen})
        if ids:
            problems.append(f"IDs not in the data: {', '.join(ids)}")

        # Status words like documents_pending are read out as they are (they're
        # fact values); a column name like subsidy_rs never is. Raw tool results
        # don't count here: their keys are column names.
        values = " ".join(str(f.get("value")) for f in facts if f.get("name") != "tool_result")
        names = sorted({w for w in FIELD_NAME.findall(answer) if w not in values})
        if names:
            problems.append(f"reads out internal field names: {', '.join(names)} (say what they mean)")

        # A dose given without the product's label name in English letters
        # (Telugu and Tamil answers wrote it in their own script): the farmer
        # has to find that exact name at the depot.
        products = {str(f["value"]) for f in facts if f.get("name") == "chemical"}
        doses = {canon(str(f["value"])) for f in facts if f.get("name") == "max_dose_per_acre"}
        not_pct = re.sub(r"\d[\d,.]*\s*%", "", answer)       # "80% rain" isn't a dose of 80
        if products and doses & set(numbers_in(not_pct)) and \
                not any(p.split()[0].lower() in answer.lower() for p in products):
            problems.append("product name not in English letters: write it exactly as in the data ("
                            + ", ".join(sorted(products)) + ")")

        for c in self.chemicals_in(answer):
            if c["status"] != "approved":
                problems.append(f"mentions {c['status']} product {c['name']}")
                continue
            for m in DOSE.finditer(t):
                rows = self._dose_rows(c["name"], answer)
                if rows and float(m.group(1)) > max(float(d["max_dose_per_acre"]) for d in rows):
                    problems.append(f"dose {m.group(0)} is above the limit for {c['name']}")
        return problems
