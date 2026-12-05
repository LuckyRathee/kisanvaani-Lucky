"""safety: rule checks before and after the LLM. No LLM in here.

- POST /check/question  {text, lang, user}            -> decision
- POST /check/answer    {text, facts, question}       -> {ok, problems}
- GET  /messages                                       -> the fixed replies
- GET  /spray-window?district=&date=                   -> safe to spray that day?

The chemicals and dose tables are read from data-api at startup.
"""
import logging
import os
import time
from dataclasses import asdict

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from app.messages import MESSAGES
from app.rules import Rules
from app.spray import spray_window

DATA_API = os.environ.get("DATA_API_URL", "http://data-api:8000")
log = logging.getLogger("safety")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

app = FastAPI(title="KisanVaani safety")
rules: Rules | None = None


def load_rules() -> Rules:
    for attempt in range(30):
        try:
            chems = httpx.get(f"{DATA_API}/reference/chemicals", timeout=5).raise_for_status().json()
            doses = httpx.get(f"{DATA_API}/reference/dose_limits", timeout=5).raise_for_status().json()
            log.info("loaded %d chemicals and %d dose limits", len(chems), len(doses))
            return Rules(chems, doses)
        except httpx.HTTPError as e:
            log.info("data-api not ready (%s), retrying", e)
            time.sleep(2)
    raise RuntimeError("could not load reference tables from data-api")


@app.on_event("startup")
def _startup():
    global rules
    rules = load_rules()


class Question(BaseModel):
    text: str
    lang: str | None = None
    user: dict = {}


class Answer(BaseModel):
    text: str
    facts: list[dict] = []
    question: str = ""


@app.get("/health")
def health():
    return {"ok": rules is not None}


@app.get("/messages")
def messages():
    """The fixed replies, so other services use the same checked wording."""
    return MESSAGES


@app.get("/spray-window")
def spray(district: str, date: str):
    r = httpx.get(f"{DATA_API}/weather", params={"district": district}, timeout=10)
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.json().get("detail", "no forecast"))
    w = r.json()
    source = f"feeds/weather/{w['district'].lower()}.json"
    out = spray_window(w["forecast"], date, w["district"], source)
    out["warnings"] = w.get("warnings", [])
    return out


@app.post("/check/question")
def check_question(q: Question):
    d = rules.check_question(q.text, q.user, q.lang)
    log.info("question check: %s %s", d.action, d.reason)
    return asdict(d)


@app.post("/check/answer")
def check_answer(a: Answer):
    problems = rules.check_answer(a.text, a.facts, a.question)
    if problems:
        log.info("answer check failed: %s", problems)
    return {"ok": not problems, "problems": problems}
