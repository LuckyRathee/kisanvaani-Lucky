"""orchestrator: turns a question (text) into a checked answer with sources.

POST /ask  {text, lang?, photo?}  with the caller's login token.
Returns the answer text, the line to speak, facts, sources, ticket, cost.
"""
import logging
import os
import re

import httpx
import jwt
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from app import orchestrator

JWT_SECRET = os.environ["JWT_SECRET"]
SAFETY = os.environ.get("SAFETY_URL", "http://safety:8000")
log = logging.getLogger("orchestrator")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

app = FastAPI(title="KisanVaani orchestrator")
MESSAGES: dict = {}

# What the source files are called when the answer is read out.
SOURCE_NAMES = {
    "mandi_prices.csv": {"en": "mandi price table", "hi": "मंडी भाव तालिका", "mr": "बाजारभाव तक्ता"},
    "feeds/prices_latest.json": {"en": "live price feed", "hi": "लाइव भाव फ़ीड", "mr": "थेट भाव फीड"},
    "msp_procurement.csv": {"en": "procurement rate table", "hi": "खरीद दर तालिका", "mr": "खरेदी दर तक्ता"},
    "depot_inventory.csv": {"en": "depot stock records", "hi": "डिपो स्टॉक रिकॉर्ड", "mr": "डेपो साठा नोंदी"},
    "cold_storage.csv": {"en": "cold storage records", "hi": "कोल्ड स्टोरेज रिकॉर्ड", "mr": "शीतगृह नोंदी"},
    "orders.csv": {"en": "your order records", "hi": "आपके ऑर्डर रिकॉर्ड", "mr": "तुमच्या ऑर्डर नोंदी"},
    "loans.csv": {"en": "your loan records", "hi": "आपके लोन रिकॉर्ड", "mr": "तुमच्या कर्ज नोंदी"},
    "ledger.csv": {"en": "your society account", "hi": "आपका सोसाइटी खाता", "mr": "तुमचे सोसायटी खाते"},
    "insurance_claims.csv": {"en": "your insurance claim records", "hi": "आपके बीमा दावे के रिकॉर्ड", "mr": "तुमच्या विमा दाव्याच्या नोंदी"},
    "farmers.csv": {"en": "your member record", "hi": "आपका सदस्य रिकॉर्ड", "mr": "तुमची सभासद नोंद"},
    "subsidy_applications.csv": {"en": "your subsidy application", "hi": "आपका सब्सिडी आवेदन", "mr": "तुमचा अनुदान अर्ज"},
    "dose_limits.csv": {"en": "dose limit table", "hi": "दवा मात्रा सीमा तालिका", "mr": "मात्रा मर्यादा तक्ता"},
    "feeds/weather": {"en": "weather forecast", "hi": "मौसम पूर्वानुमान", "mr": "हवामान अंदाज"},
    "pesticide_safety_policy.md": {"en": "crop protection safety policy", "hi": "दवा सुरक्षा नियम", "mr": "औषध सुरक्षा नियम"},
    # knowledge documents
    "cold_storage_booking_policy.md": {"en": "cold storage booking policy", "hi": "कोल्ड स्टोरेज बुकिंग नियम", "mr": "शीतगृह बुकिंग धोरण"},
    "input_ordering_policy.docx": {"en": "input ordering policy", "hi": "खाद-बीज ऑर्डर नियम", "mr": "निविष्ठा मागणी धोरण"},
    "member_payments_policy.pdf": {"en": "member payments policy", "hi": "सदस्य भुगतान नियम", "mr": "सभासद देयक धोरण"},
    "cotton_pest_guide_en.docx": {"en": "cotton pest guide", "hi": "कपास कीट मार्गदर्शिका", "mr": "कापूस कीड मार्गदर्शक"},
    "onion_storage_guide_mr.pdf": {"en": "onion storage guide", "hi": "प्याज़ भंडारण मार्गदर्शिका", "mr": "कांदा साठवण मार्गदर्शक"},
    "paddy_guide_en.pdf": {"en": "paddy crop guide", "hi": "धान फसल मार्गदर्शिका", "mr": "भात पीक मार्गदर्शक"},
    "soybean_guide_hi.pdf": {"en": "soybean crop guide", "hi": "सोयाबीन फसल मार्गदर्शिका", "mr": "सोयाबीन पीक मार्गदर्शक"},
    "crop_insurance_claims_guide.docx": {"en": "crop insurance claims guide", "hi": "फसल बीमा दावा मार्गदर्शिका", "mr": "पीक विमा दावा मार्गदर्शक"},
    "drip_subsidy_circular_2025_scanned.pdf": {"en": "2025 drip subsidy circular (replaced)", "hi": "2025 ड्रिप सब्सिडी परिपत्र (पुराना)", "mr": "2025 ठिबक अनुदान परिपत्रक (जुने)"},
    "drip_subsidy_circular_2026.pdf": {"en": "2026 drip subsidy circular", "hi": "2026 ड्रिप सब्सिडी परिपत्र", "mr": "2026 ठिबक अनुदान परिपत्रक"},
    "kcc_loan_guide.md": {"en": "KCC loan guide", "hi": "केसीसी लोन मार्गदर्शिका", "mr": "केसीसी कर्ज मार्गदर्शक"},
}
PAGE_WORD = {"en": "page", "hi": "पेज", "mr": "पान", "te": "పేజీ", "ta": "பக்கம்"}
SOURCE_WORD = {"en": "Source", "hi": "स्रोत", "mr": "स्रोत", "te": "మూలం", "ta": "ஆதாரம்"}


@app.on_event("startup")
async def _load_messages():
    async with httpx.AsyncClient(timeout=10) as c:
        MESSAGES.update((await c.get(f"{SAFETY}/messages")).json())


def say(key: str, lang: str, **values) -> str:
    texts = MESSAGES[key]
    return texts.get(lang, texts["en"]).format(**values)


def user_from(authorization: str | None) -> tuple[dict, str]:
    if not authorization:
        raise HTTPException(401, "login required")
    token = authorization.removeprefix("Bearer ").strip()
    try:
        c = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401, "invalid or expired token")
    return {"id": c["sub"], "role": c["role"], "district": c.get("district"), "lang": c.get("lang")}, token


def pick_language(text: str, given: str | None, profile_lang: str | None) -> str:
    """The language to answer in: what speech-to-text detected if we have it,
    else the script the question is written in, else English."""
    if given:
        code = given.split("-")[0].lower()
        if code in ("en", "hi", "mr", "te", "ta"):
            return code
    if re.search(r"[ఀ-౿]", text):
        return "te"
    if re.search(r"[஀-௿]", text):
        return "ta"
    if re.search(r"[ऀ-ॿ]", text):
        return "mr" if profile_lang == "mr" else "hi"
    return "en"


def source_line(sources: list[str], as_of: list | None, lang: str) -> str:
    if not sources:
        return ""
    def name(s):
        s, _, page = s.partition("#page=")          # documents: soybean_guide_hi.pdf#page=2
        known = SOURCE_NAMES.get(s) or SOURCE_NAMES.get(s.rsplit("/", 1)[0]) or {}
        text = known.get(lang) or known.get("en") or s
        return f"{text} {PAGE_WORD.get(lang, 'page')} {page}" if page else text
    names = list(dict.fromkeys(name(s) for s in sources))
    line = f"{SOURCE_WORD.get(lang, 'Source')}: {', '.join(names)}"
    return line + (f", {as_of[0]}." if as_of else ".")


class Ask(BaseModel):
    text: str = ""
    lang: str | None = None
    photo: dict | None = None      # the speech service's check of an attached photo


@app.get("/health")
def health():
    return {"ok": bool(MESSAGES)}


@app.post("/ask")
async def ask(body: Ask, authorization: str | None = Header(default=None)):
    user, token = user_from(authorization)
    text = body.text.strip()[:1000]
    if not text and body.photo is None:
        raise HTTPException(400, "empty question")
    # a photo with no words: answer in the language of the farmer's profile
    lang = pick_language(text, body.lang or (None if text else user.get("lang")), user.get("lang"))
    try:
        out = await orchestrator.answer(text, lang, user, token, say, photo=body.photo)
    except httpx.HTTPError as e:
        # a service or the LLM is down: say so plainly, never guess
        log.warning("failed: %s", e)
        return {"question": text, "lang": lang, "text": say("unavailable", lang), "decision": "unavailable",
                "facts": [], "sources": [], "spoken": say("unavailable", lang)}
    if out.get("ticket") and out["ticket"] not in out["text"]:
        out["text"] += " " + say("ticket", lang, ticket=out["ticket"])
    out["source_line"] = source_line(out["sources"], out.get("as_of"), lang)
    out["spoken"] = (out["text"] + " " + out["source_line"]).strip()
    log.info("%s asked (%s): %s via %s in %ss, Rs %s", user["id"], lang, out["decision"],
             [a["agent"] for a in out["agents"]], out["seconds"], out["usage"]["llm_cost_rs"])
    return out
