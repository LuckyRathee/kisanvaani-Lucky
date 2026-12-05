"""The domain agents. Each one is an LLM with its own instructions and its own
small set of tools. It calls tools until it has the data, then writes a short
answer. Every number it may use comes back from the tools as facts.

To add an agent: write its instructions, list its tools, add it to AGENTS.
"""
import json
import logging
import os
import re

from app import llm, tools

log = logging.getLogger("agents")

LANG_NAMES = {"en": "English", "hi": "Hindi", "mr": "Marathi", "te": "Telugu", "ta": "Tamil"}
TODAY = os.environ.get("APP_NOW", "2026-12-01T21:30:00+05:30")[:10]

STYLE = """Rules for your answer:
- Use only numbers and dates that appear in the tool results. Never guess or work out new numbers.
- Write in {language}, in its own script, even if the question was typed in English letters. 2 or 3 short sentences that sound natural when read aloud.
- No markdown, no bullet points, no lists.
- Numbers as plain digits with no commas (4850, not 4,850). Dates as YYYY-MM-DD (2026-12-01). Money as ₹4850.
- Keep IDs (O90001, CL0012), status words (pending, overdue, dispatched, delivered, under_survey) and the words "field officer" and "expert" in English, exactly as in the data.
- If a tool result has warnings, tell the farmer in plain words, with the date.
- Don't promise anything about the future. Don't give advice about borrowing or loans; send them to their field officer.
- Don't mention file names or sources: the app adds those.
- If the tools don't have the answer, say you don't have that information."""


class Agent:
    def __init__(self, name: str, job: str, tool_names: list[str], notes: str = ""):
        self.name = name
        self.job = job
        self.tool_names = tool_names
        self.notes = notes

    def system_prompt(self, lang: str, user: dict) -> str:
        who = (f"The person asking is farmer {user['id']} (district {user.get('district')})."
               if user["role"] == "farmer" else
               f"The person asking is {user['role']} {user['id']} (district {user.get('district')}). "
               "They may ask about a farmer by ID.")
        return (f"You are the {self.name} agent of KisanVaani, a farmers' cooperative assistant. "
                f"You look after {self.job}. Today is {TODAY}. {who}\n{self.notes}\n\n"
                + STYLE.format(language=LANG_NAMES.get(lang, "English")))

    async def run(self, question: str, lang: str, user: dict, token: str, usage: llm.Usage,
                  feedback: str | None = None) -> dict:
        """Returns {text, facts, evidence, tools_used}. Raises tools.NotAllowed
        if it tried to read records the caller can't see."""
        messages = [{"role": "system", "content": self.system_prompt(lang, user)},
                    {"role": "user", "content": question}]
        if feedback:
            messages.append({"role": "user", "content": feedback})
        facts, evidence, used = [], [], []
        named = re.search(r"\bF\d{4}\b", question.upper())      # a farmer ID in the question, for staff
        for round_no in range(4):                # at most 4 rounds of tool calls
            # The first round must call a tool: answering from memory is how
            # made-up numbers happen.
            msg = await llm.chat(messages, usage, tools=tools.definitions(self.tool_names),
                                 must_use_tool=(round_no == 0))
            calls = msg.get("tool_calls") or []
            if not calls:
                return {"agent": self.name, "text": (msg.get("content") or "").strip(),
                        "facts": facts, "evidence": evidence, "tools_used": used}
            messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
            for c in calls:
                name = c["function"]["name"]
                try:
                    args = json.loads(c["function"].get("arguments") or "{}")
                except ValueError:
                    args = {}
                if name not in self.tool_names:
                    result = {"error": f"unknown tool {name}"}
                else:
                    result = await tools.run(name, args, user, token, named.group() if named else None)
                    used.append({"tool": name, "args": args})
                    facts += result.get("facts", [])
                    evidence.append(json.dumps(result, ensure_ascii=False))
                log.info("%s called %s", self.name, name)
                messages.append({"role": "tool", "tool_call_id": c["id"],
                                 "content": json.dumps(result, ensure_ascii=False)[:6000]})
        return {"agent": self.name, "text": "", "facts": facts, "evidence": evidence, "tools_used": used}


AGENTS = {
    "market": Agent(
        "market", "mandi prices, how prices moved over the past month, and the cooperative's procurement rates",
        ["get_mandi_price", "get_price_trend", "get_procurement_rate"],
        notes="If asked whether a price will go up or down, describe only the past 30-day trend from get_price_trend "
              "using first_week_avg_modal as the starting level, and say clearly that future prices can't be promised. If the live price feed is old, say the feed's date. "
              "If no mandi is named, use the one for the farmer's district: Indore->Indore, Ujjain->Ujjain, "
              "Nashik->Lasalgaon, Jalgaon->Jalgaon, Warangal->Warangal, Nalgonda->Miryalaguda, "
              "Thanjavur->Thanjavur, Erode->Erode. For a sell-or-store question give today's price and the 30-day trend."),
    "supply_chain": Agent(
        "supply_chain", "input orders and deliveries, depot stock, and cold storage space",
        ["get_orders", "get_depot_stock", "get_cold_storage", "get_storage_bookings"],
        notes="For an order, give its ID, status and expected date; if it's late, give the reason and the depot restock date. "
              "For cold storage you can give space and rent, but you can't book it: bookings are made through the field officer. "
              "If the nearest store is full, say so and list every other store in that district that has space, with its facility ID (e.g. C01), free space and rent."),
    "finance": Agent(
        "finance", "the farmer's KCC loan, their member account (ledger) with the cooperative, and crop insurance claims",
        ["get_loan", "get_ledger", "get_insurance_claims"],
        notes="Payments marked pending are counted in the balance but not paid out yet: say so. "
              "For a sell-or-store question, give the loan's next due date and amount so the farmer can plan. "
              "Never promise a claim amount that isn't approved."),
}
