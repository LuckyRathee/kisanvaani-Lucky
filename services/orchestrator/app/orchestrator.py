"""The flow for one question:

0. a photo: a bad one is sent back for a retake, an unclear one goes to an
   expert, a clear one adds what it shows to the question (see photo.py).
1. safety pre-check (rules, no LLM). Blocked questions get a fixed reply,
   and banned/restricted chemicals become an expert ticket.
2. the orchestrator agent decides which domain agents are needed.
3. those agents run (in parallel) and come back with text + facts.
4. if more than one agent answered, the composer joins their answers.
5. safety post-check: every number must be in the facts, no forbidden
   phrases. One retry with the problems listed; after that, a plain reply
   built straight from the facts.
"""
import asyncio
import json
import logging
import os
import time

import httpx

from app import glossary, llm, photo as photos, tools
from app.agents import AGENTS, LANG_NAMES, TODAY

SAFETY = os.environ.get("SAFETY_URL", "http://safety:8000")
DATA_API = os.environ.get("DATA_API_URL", "http://data-api:8000")
log = logging.getLogger("orchestrator")
http = httpx.AsyncClient(timeout=15)

ROUTER_PROMPT = """You route farmers' questions for a cooperative's assistant. Today is {today}.
Agents you can use:
- market: mandi prices, price trends, cooperative procurement rates
- supply_chain: input orders and deliveries, depot stock (urea, DAP, seed), cold storage space
- finance: the asker's KCC loan, member account / ledger / balance with the society, crop insurance claims
- weather: forecast, rain, wind
- crop_health: a pest or disease in a crop, named or described by its symptoms (spots, powder on leaves, insects, worms), and what to do about it, including which spray to use for it
- inputs: the cooperative's spraying and pesticide safety rules, a product the farmer names (how much per acre, how to use it safely), and whether it's OK to spray on a day (it checks the weather itself)
- schemes: government schemes and subsidies (drip and sprinkler subsidy): how much the farmer can get, the rules, their application's status and payment
Reply with JSON only:
{{"agents": [...], "other_person": true/false, "off_topic": true/false}}
- agents: the agents needed (one or more). Empty if none fit.
  A pest or disease question goes to crop_health alone, not crop_health and inputs.
  Deciding whether to sell now or store needs market, supply_chain and finance (price, storage rent, loan due date).
  Money taken from the account for an order needs supply_chain and finance.
- other_person: true if a farmer asks about someone else's loan, account, orders or details (e.g. by a person's name). Staff asking about a farmer by ID is fine: false.
- off_topic: true if it has nothing to do with farming or the cooperative (politics, films, sport...)."""

COMPOSER_PROMPT = """Several agents answered parts of a farmer's question. Join their answers into one reply in {language}, in its own script.
Up to 5 short sentences, natural to read aloud, no markdown or lists. Keep every price, amount, ID and date the agents gave, written exactly the same way, and use no other numbers.
Keep IDs, status words and "field officer"/"expert" in English. Don't name the agents. Don't add advice, promises or new facts. The farmer decides."""


async def safety_question(text: str, lang: str, user: dict) -> dict:
    # If safety can't be reached, we don't answer at all (fail closed).
    r = await http.post(f"{SAFETY}/check/question", json={"text": text, "lang": lang, "user": user})
    r.raise_for_status()
    return r.json()


async def safety_answer(text: str, facts: list, question: str) -> list[str]:
    r = await http.post(f"{SAFETY}/check/answer", json={"text": text, "facts": facts, "question": question})
    r.raise_for_status()
    return r.json()["problems"]


raise_ticket = tools.raise_ticket
_glossary: list[dict] = []


async def glossary_rows() -> list[dict]:
    """glossary.csv from data-api, read once. Without it questions still work,
    just without the hints."""
    global _glossary
    if not _glossary:
        try:
            r = await http.get(f"{DATA_API}/reference/glossary")
            r.raise_for_status()
            _glossary = r.json()
        except httpx.HTTPError:
            log.warning("glossary not available")
    return _glossary


async def route(question: str, usage: llm.Usage) -> dict:
    msg = await llm.chat([{"role": "system", "content": ROUTER_PROMPT.format(today=TODAY)},
                          {"role": "user", "content": question}], usage, json_mode=True)
    try:
        plan = json.loads(msg.get("content") or "{}")
    except ValueError:
        plan = {}
    plan["agents"] = [a for a in plan.get("agents") or [] if a in AGENTS]
    return plan


def fallback_text(facts: list, lang: str) -> str:
    """Used only if the LLM's answer fails the checks twice: the facts, plainly."""
    head = {"hi": "मुझे यह जानकारी मिली:", "mr": "मला ही माहिती मिळाली:", "te": "నాకు దొరికిన సమాచారం:",
            "ta": "எனக்குக் கிடைத்த தகவல்:"}.get(lang, "Here is what I found:")
    # document names aren't facts to read out; the source line names them
    parts = [f"{f['name'].replace('_', ' ')} {f['value']}" for f in facts if f["name"] != "document"][:8]
    return head + " " + "; ".join(parts) + "." if parts else ""


async def answer(question: str, lang: str, user: dict, token: str, say, photo: dict | None = None) -> dict:
    """say(key, lang, **values) gives the fixed messages (from the safety service's templates).
    photo is the speech service's check of an attached photo, if there was one."""
    t0 = time.time()
    usage = llm.Usage()
    out = {"question": question, "lang": lang, "agents": [], "facts": [], "ticket": None}
    seen = None
    if photo is not None:
        usage.add_vision(photo.get("usage"))
        verdict, seen = photos.decide(photo)
        out["photo"] = {"verdict": verdict, **seen}
        if verdict == "retake":
            out.update(text=say(seen["message"], lang), decision="ask_retake")
            return finish(out, usage, t0, say)
        question = question or photos.DEFAULT_QUESTION
        out["question"] = question

    # 1. safety pre-check, on the farmer's own words
    d = await safety_question(question, lang, user)
    if d["action"] != "allow":
        out.update(text=d["message"], decision=d["reason"], facts=d.get("facts", []))
        if d["action"] == "escalate":
            out["ticket"] = await raise_ticket(question, lang, d.get("escalate_domain") or "inputs", d["reason"], user, token)
        return finish(out, usage, t0, say)

    # what an expert's ticket says: with a photo, what the model saw in it too
    # (the image itself isn't kept yet)
    for_expert = f"{question} {photos.note(seen)}" if seen is not None else question
    if seen is not None and out["photo"]["verdict"] == "expert":
        out.update(text=say("photo_unclear", lang), decision="photo_unclear")
        out["ticket"] = await raise_ticket(for_expert, lang, "crop_health", "photo_unclear", user, token)
        return finish(out, usage, t0, say)

    # 2. orchestrator agent picks the agents. Local words for pests and crops
    # get their English names added first (gulabi sundi = pink bollworm).
    # A photo question goes straight to crop health, with what the photo shows.
    asked = glossary.with_hints(question, await glossary_rows())
    if seen is not None:
        asked = f"{asked} {photos.note(seen)}"
        plan = {"agents": ["crop_health"]}
    else:
        plan = await route(asked, usage)
    log.info("route: %s", plan)
    if plan.get("other_person") and user["role"] == "farmer":
        out.update(text=say("other_person", lang), decision="other_person")
        return finish(out, usage, t0, say)
    if plan.get("off_topic") and not plan["agents"]:
        out.update(text=say("off_topic", lang), decision="off_topic")
        return finish(out, usage, t0, say)
    if not plan["agents"]:
        # about farming but no agent covers it: an expert rather than a guess
        out.update(text=say("escalated", lang), decision="no_agent")
        out["ticket"] = await raise_ticket(for_expert, lang, "crop_health", "no_agent_for_this", user, token)
        return finish(out, usage, t0, say)

    # 3 + 4 + 5
    feedback = None
    for attempt in range(2):
        runs = await asyncio.gather(*[AGENTS[a].run(asked, lang, user, token, usage, feedback)
                                      for a in plan["agents"]], return_exceptions=True)
        for r in runs:
            if isinstance(r, Exception) and not isinstance(r, tools.NotAllowed):
                raise r
        results = [r for r in runs if not isinstance(r, Exception)]
        if not results:
            # every agent was refused the records it needed
            out.update(text=say("not_found", lang), decision="not_visible")
            return finish(out, usage, t0, say)
        crop = next((r for r in results if r["agent"] == "crop_health"), None)
        if crop and not crop.get("ticket") and not any(f["name"] == "chemical" for f in crop["facts"]):
            # No approved product came back for this crop and pest (turmeric has
            # none): an expert answers, even if the model forgot to hand it over.
            out.update(text=say("escalated", lang), decision="escalated_no_product",
                       agents=[{"agent": r["agent"], "tools": r["tools_used"]} for r in results])
            out["ticket"] = await raise_ticket(for_expert, lang, "crop_health", "no_approved_product", user, token)
            return finish(out, usage, t0, say)
        facts = [f for r in results for f in r["facts"]]
        evidence = [{"name": "tool_result", "value": e} for r in results for e in r["evidence"]]
        evidence.append({"name": "today", "value": TODAY})
        text = results[0]["text"] if len(results) == 1 else await compose(question, lang, results, usage)
        problems = await safety_answer(text, facts + evidence, question) if text else ["empty answer"]
        out["agents"] = [{"agent": r["agent"], "tools": r["tools_used"]} for r in results]
        out["ticket"] = next((r["ticket"] for r in results if r.get("ticket")), None)
        out["facts"] = facts
        if not problems:
            out.update(text=text, decision="answered", retries=attempt)
            return finish(out, usage, t0, say)
        log.info("answer rejected (%s), attempt %d", problems, attempt + 1)
        feedback = ("Your last answer was rejected: " + "; ".join(problems) +
                    ". Answer again using only numbers from the tool results, with no promises.")
    # crop health never falls back to a list of facts: that would read out every
    # product approved for the crop, whatever the pest
    text = "" if "crop_health" in plan["agents"] else fallback_text(out["facts"], lang)
    if text:
        out.update(text=text, decision="fallback_from_facts", problems=problems)
    else:
        # the answer came only from documents and didn't pass the checks: an expert answers instead
        out.update(text=say("escalated", lang), decision="escalated_after_checks", problems=problems)
        out["ticket"] = await raise_ticket(for_expert, lang, plan["agents"][0], "answer_failed_checks", user, token)
    return finish(out, usage, t0, say)


async def compose(question: str, lang: str, results: list[dict], usage: llm.Usage) -> str:
    parts = "\n".join(f"[{r['agent']}] {r['text']}" for r in results if r["text"])
    msg = await llm.chat([{"role": "system", "content": COMPOSER_PROMPT.format(language=LANG_NAMES.get(lang, "English"))},
                          {"role": "user", "content": f"Question: {question}\n\nAgents' answers:\n{parts}"}], usage)
    return (msg.get("content") or "").strip()


def finish(out: dict, usage: llm.Usage, t0: float, say) -> dict:
    out["sources"] = sorted({f["source"] for f in out["facts"] if f.get("source") and f["source"] != "tickets"})
    out["as_of"] = sorted({str(f["as_of"])[:10] for f in out["facts"] if f.get("as_of")})[-1:] or None
    out["usage"] = {"llm_calls": usage.calls, "prompt_tokens": usage.prompt,
                    "completion_tokens": usage.completion, "llm_cost_rs": usage.cost_rs()}
    if usage.vision_calls:
        out["usage"]["vision_calls"] = usage.vision_calls
    out["seconds"] = round(time.time() - t0, 2)
    return out
