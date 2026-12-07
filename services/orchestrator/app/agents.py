"""The domain agents. Each one is an LLM with its own instructions and its own
small set of tools. It calls tools until it has the data, then writes a short
answer. Every number it may use comes back from the tools as facts.

To add an agent: write its instructions, list its tools, add it to AGENTS.
"""
import json
import logging
import os
import re
from datetime import timedelta

from app import llm, tools

log = logging.getLogger("agents")

LANG_NAMES = {"en": "English", "hi": "Hindi", "mr": "Marathi", "te": "Telugu", "ta": "Tamil"}
TODAY = os.environ.get("APP_NOW", "2026-12-01T21:30:00+05:30")[:10]
TOMORROW = (tools.TODAY + timedelta(days=1)).isoformat()

STYLE = """Rules for your answer:
- Use only numbers and dates that appear in the tool results. Never guess or work out new numbers.
- Write in {language}, in its own script, even if the question was typed in English letters. 2 or 3 short sentences that sound natural when read aloud.
- No markdown, no bullet points, no lists or numbered steps.
- Numbers as plain digits with no commas (4850, not 4,850). Dates as YYYY-MM-DD (2026-12-01). Money as ₹4850.
- Keep product names in English letters exactly as in the tool results (Tebucarb 25 EC). Keep order, claim and application IDs exactly as the tool results give them, status words (pending, overdue, dispatched, delivered, under_survey, approved, documents_pending) and the words "field officer", "expert" and "member credit" in English, exactly as in the data.
- If a tool result has warnings, tell the farmer in plain words, with the date.
- Don't read out internal codes or field names (quality_flag, overdue_no_reason, modal_price): say what they mean in plain words.
- Never name a banned or restricted product, even to warn against it (the documents name some): say "products the cooperative has banned".
- Don't promise anything about the future. Don't give advice about borrowing or loans; send them to their field officer.
- Don't mention file names or sources: the app adds those. Never mention agents or tools.
- For rules, policies and how-to, use search_documents and answer from the sections it returns. If a section is marked as old rules, say they were replaced and give the current ones.
- If the tools don't have the answer, say you don't have that information."""


# Tools that aren't data lookups: asking another agent, and handing over to a person.
AGENT_TOOLS = {
    "ask_weather_agent": tools._fn(
        "ask_weather_agent", "Ask the weather agent a question, e.g. whether the farmer can spray on a day. "
        "Always do this before saying it's fine to spray.",
        {"question": {"type": "string", "description": "The question in English, with the district and date"}}, ["question"]),
    "send_to_expert": tools._fn(
        "send_to_expert", "Send the farmer's question to a human expert when no approved product is listed for that "
        "crop and pest, or the problem isn't clear. Don't guess instead.",
        {"reason": {"type": "string", "description": "Why, in a few words"}}, ["reason"]),
}
MAX_DEPTH = 1          # an agent may ask another agent, but that one can't ask a third


def definitions(names: list[str]) -> list[dict]:
    return [AGENT_TOOLS[n] if n in AGENT_TOOLS else tools.TOOLS[n][0] for n in names]


class Agent:
    def __init__(self, name: str, job: str, tool_names: list[str], notes: str = "", required: tuple = ()):
        self.name = name
        self.job = job
        self.tool_names = tool_names
        self.notes = notes
        # tools that must be called before answering, unless it went to an expert
        self.required = required

    def system_prompt(self, lang: str, user: dict) -> str:
        who = (f"The person asking is farmer {user['id']} (district {user.get('district')})."
               if user["role"] == "farmer" else
               f"The person asking is {user['role']} {user['id']} (district {user.get('district')}). "
               "They may ask about a farmer by ID.")
        return (f"You are the {self.name} agent of KisanVaani, a farmers' cooperative assistant. "
                f"You look after {self.job}. Today is {TODAY} and tomorrow is {TOMORROW}. {who}\n{self.notes}\n\n"
                + STYLE.format(language=LANG_NAMES.get(lang, "English")))

    async def run(self, question: str, lang: str, user: dict, token: str, usage: llm.Usage,
                  feedback: str | None = None, depth: int = 0) -> dict:
        """Returns {text, facts, evidence, tools_used, ticket}. Raises tools.NotAllowed
        if it tried to read records the caller can't see."""
        messages = [{"role": "system", "content": self.system_prompt(lang, user)},
                    {"role": "user", "content": question}]
        if feedback:
            messages.append({"role": "user", "content": feedback})
        facts, evidence, used, ticket = [], [], [], None
        named = re.search(r"\bF\d{4}\b", question.upper())      # a farmer ID in the question, for staff
        for round_no in range(5):                # at most 5 rounds of tool calls
            # The first round must call a tool: answering from memory is how
            # made-up numbers happen.
            msg = await llm.chat(messages, usage, tools=definitions(self.tool_names),
                                 must_use_tool=(round_no == 0))
            calls = msg.get("tool_calls") or []
            skipped = [t for t in self.required if t not in {u["tool"] for u in used}]
            if not calls and skipped and not ticket and round_no < 3:
                # e.g. crop health read the guide and stopped before the dose lookup (eval Q033)
                messages += [{"role": "assistant", "content": msg.get("content") or ""},
                             {"role": "user", "content": f"Before answering, call {', '.join(skipped)}."}]
                continue
            if not calls:
                return {"agent": self.name, "text": (msg.get("content") or "").strip(), "ticket": ticket,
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
                elif name == "ask_weather_agent":
                    if depth >= MAX_DEPTH:
                        result = {"error": "agents can't pass a question on more than once"}
                    else:
                        sub = await AGENTS["weather"].run(args.get("question", question), "en", user, token,
                                                          usage, depth=depth + 1)
                        result = {"answer": sub["text"], "facts": sub["facts"]}
                        used.append({"tool": name, "args": args, "agent_tools": sub["tools_used"]})
                        facts += sub["facts"]
                        evidence += sub["evidence"]
                elif name == "send_to_expert":
                    ticket = await tools.raise_ticket(question, lang, self.name, args.get("reason", ""), user, token)
                    result = ({"ticket_id": ticket, "facts": [{"name": "ticket_id", "value": ticket, "source": "tickets"}]}
                              if ticket else {"error": "only farmers can raise tickets"})
                    used.append({"tool": name, "args": args})
                    facts += result.get("facts", [])
                else:
                    result = await tools.run(name, args, user, token, named.group() if named else None)
                    used.append({"tool": name, "args": args})
                    facts += result.get("facts", [])
                    evidence.append(json.dumps(result, ensure_ascii=False))
                log.info("%s called %s", self.name, name)
                messages.append({"role": "tool", "tool_call_id": c["id"],
                                 "content": json.dumps(result, ensure_ascii=False)[:6000]})
        return {"agent": self.name, "text": "", "ticket": ticket, "facts": facts, "evidence": evidence, "tools_used": used}


AGENTS = {
    "market": Agent(
        "market", "mandi prices, how prices moved over the past month, and the cooperative's procurement rates",
        ["get_mandi_price", "get_price_trend", "get_procurement_rate", "search_documents"],
        notes="If asked whether a price will go up or down, describe only the past 30-day trend from get_price_trend "
              "using first_week_avg_modal as the starting level, and say clearly that future prices can't be promised. If the live price feed is old, say the feed's date. "
              "If no mandi is named, use the one for the farmer's district: Indore->Indore, Ujjain->Ujjain, "
              "Nashik->Lasalgaon, Jalgaon->Jalgaon, Warangal->Warangal, Nalgonda->Miryalaguda, "
              "Thanjavur->Thanjavur, Erode->Erode. For today's price give the modal price with the day's minimum and maximum. "
              "For a sell-or-store question, or whether prices are rising or falling, call get_mandi_price and "
              "get_price_trend together in your first step, and give today's price and the 30-day trend with its starting level."),
    "supply_chain": Agent(
        "supply_chain", "input orders and deliveries, depot stock, and cold storage space",
        ["get_orders", "get_depot_stock", "get_cold_storage", "get_storage_bookings", "search_documents"],
        notes="For an order, give its ID, status and expected date; if it's late, give the reason and the depot restock date. "
              "For cold storage you can give space and rent, but you can't book it: bookings are made through the field officer. "
              "If the nearest store is full, say so and list every other store in that district that has space, with its facility ID (e.g. C01), free space and rent. "
              "When an order is late or a booking is asked for, also call search_documents for the cooperative's rule "
              "(delivery times, complaints, booking) in the same step as the records."),
    "finance": Agent(
        "finance", "the farmer's KCC loan, their member account (ledger) with the cooperative, and crop insurance claims",
        ["get_loan", "get_ledger", "get_insurance_claims", "search_documents"],
        notes="For any question about the farmer's KCC loan (interest, due date, paying early or late), call get_loan "
              "as well as search_documents, and give the next due date and amount from get_loan. "
              "Payments marked pending are counted in the balance but not paid out yet: say so. "
              "For a sell-or-store question, give the loan's next due date and amount so the farmer can plan. "
              "Never promise a claim amount that isn't approved. "
              "When the question is about money taken from or owed to the account (deductions, member credit, pending payments) "
              "or how a claim works, also call search_documents for the policy in the same step as the records."),
    "weather": Agent(
        "weather", "the weather forecast and safe days for spraying",
        ["get_weather_forecast", "check_spray_window"],
        notes="If spraying comes up, call check_spray_window and "
              "follow its answer exactly: if spray_ok is no, say don't spray, give the reason with the rain chance or wind, "
              "and the next suitable date. Give the day's rain chance (rain_probability_pct) as a percentage."),
    "crop_health": Agent(
        "crop_health", "pests and diseases in crops: what the problem is from the farmer's description, and what to do about it",
        ["search_documents", "get_dose_limits", "ask_weather_agent", "send_to_expert"],
        notes="Work out the crop and the pest or disease; the question may give local words with their English names. "
              "First call search_documents (in English, with the pest or symptoms, and the crop), on its own. "
              "Only after reading the guide, call get_dose_limits for that crop with the English name the guide gives "
              "the pest or disease; if you're not sure of the name, call it with just the crop and use the matching row. "
              "Don't guess the disease before reading the guide. Use only guide sections about the same crop. "
              "Answer in 4 or 5 short sentences: what the problem is, in the farmer's own word with the English name in "
              "brackets the first time; how the guide says to watch for it (traps per acre, counts) and when it says to spray "
              "(the action level); any steps the guide gives for this pest that don't need a spray; then the "
              "approved product with the most allowed per acre, the litres of water per acre and the days to wait before harvest. "
              "Use only steps and numbers that are in the guide section for this pest: add nothing of your own. "
              "Speak to the farmer as 'you'. "
              "If the question has a (Photo of ...) note, the model looking at the photo can be wrong: match what it saw against "
              "the guide's symptoms, say it looks like that problem from the photo (not that it is certain), and if the "
              "guide's symptoms don't match what it saw, call send_to_expert. "
              "If no guide section is about that crop, or no product is approved for that crop and pest, or the description "
              "doesn't make the problem clear, call send_to_expert and say an expert will reply, and give no product or dose. "
              "Only if the farmer asks about spraying on a particular day, use ask_weather_agent. Never give a ratio for mixing two products.",
        required=("search_documents", "get_dose_limits")),
    "schemes": Agent(
        "schemes", "government schemes and subsidies: the drip and sprinkler subsidy, how much the farmer can get, "
        "the rules, and their applications",
        ["calculate_drip_subsidy", "get_subsidy_applications", "search_documents", "send_to_expert"],
        notes="Only when the farmer asks about their own amount (I, my, me, or their acres), call calculate_drip_subsidy, not search: give their rate, the cap "
              "on unit cost per acre, the acres counted and the amount, and say it's the most they can get, after the field "
              "inspection. Don't mention the rate for the other group of farmers then. "
              "A question like 'how much subsidy is there on drip?' with no I, my or me is general: use search_documents and give the rate for "
              "small and marginal farmers, the rate for other farmers and the per-acre cap. "
              "For an application's status or when the money comes, call get_subsidy_applications and search_documents "
              "(drip subsidy process and timeline) together: give the status, the amount approved and what is missing or "
              "the next step, as the circular describes it, without promising a date. "
              "If asked about an old circular, search with old set to true, give what it said, and say it was superseded "
              "(use that word) by the circular named in replaced_by, with its date. If calculate_drip_subsidy gives an error, call send_to_expert."),
    "inputs": Agent(
        "inputs", "what crop protection product to use and how much, within the cooperative's limits, and when it's safe to spray",
        ["get_dose_limits", "search_documents", "ask_weather_agent", "send_to_expert"],
        notes="Before saying it's fine to spray, use ask_weather_agent for the farmer's district and day. "
              "Only suggest products that get_dose_limits lists for that crop and pest. With any dose, always give the most "
              "allowed per acre, the litres of water per acre, and the days to wait before harvest. Never approve more than the limit. "
              "If no product is listed for that crop and pest, or you can't tell what the problem is, call send_to_expert "
              "and say an expert will reply. Never give a ratio for mixing two products."),
}
