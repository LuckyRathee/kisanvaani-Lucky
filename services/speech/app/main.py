"""speech: speech to text and text to speech, through Sarvam.

- POST /stt  (multipart: file)       -> {transcript, lang}
- POST /tts  {text, lang}            -> {audio_b64, format}
- POST /photo (multipart: file)      -> {ok, problem} or {ok, finding, usage, jpeg_b64}

Everything that turns what the farmer gives us (a recording, a photo) into
text, kept as its own service so the providers can be swapped without
touching the agents.
"""
import base64
import json
import logging
import os
import re

import httpx
from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel

from app import photo

BASE = "https://api.sarvam.ai"
log = logging.getLogger("speech")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
app = FastAPI(title="KisanVaani speech")
client = httpx.AsyncClient(base_url=BASE, timeout=60)

MAX_AUDIO_BYTES = 5_000_000          # about 30 seconds of browser audio; longer needs the batch API
MAX_PHOTO_BYTES = 12_000_000         # a full-size phone photo; it's shrunk before the model sees it

# Words the speech model should expect: mandis, crops, inputs, product names.
KEYTERMS = ["Indore", "Ujjain", "Lasalgaon", "Niphad", "Warangal", "Thanjavur", "Erode", "Sanwer", "Nashik",
            "soybean", "DAP", "urea", "KCC", "mandi", "Florimectin", "Quinathrin", "Tebucarb", "Imidrin",
            "Hexaprozole", "Endovane", "Paracloride", "Carbosulfex", "Dimetrafos", "drip", "cold storage"]

LANG_CODES = {"en": "en-IN", "hi": "hi-IN", "mr": "mr-IN", "te": "te-IN", "ta": "ta-IN"}
# bulbul:v4-flash voices, one per language
VOICES = {"en": "simran_en_customer", "hi": "ritu_hi_conversation", "mr": "ishita_mr_conversational",
          "te": "kavitha_te_conversation", "ta": "vijay_ta_narration"}


def headers():
    return {"api-subscription-key": os.environ["SARVAM_API_KEY"]}


@app.get("/health")
def health():
    return {"ok": bool(os.environ.get("SARVAM_API_KEY"))}


@app.post("/stt")
async def stt(file: UploadFile = File(...)):
    audio = await file.read()
    if not audio:
        raise HTTPException(400, "no audio")
    if len(audio) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "recording too long, please keep it under 30 seconds")
    content_type = (file.content_type or "audio/webm").split(";")[0]
    r = await client.post("/speech-to-text", headers=headers(),
                          files={"file": (file.filename or "question.webm", audio, content_type)},
                          data={"model": "saaras:v4", "mode": "transcribe", "language_code": "unknown",
                                "keyterms": json.dumps(KEYTERMS)})
    if r.status_code != 200:
        log.warning("stt failed %s: %s", r.status_code, r.text[:300])
        raise HTTPException(502, "speech to text failed")
    j = r.json()
    lang = (j.get("language_code") or "en-IN").split("-")[0]
    log.info("stt ok: %d bytes, %s", len(audio), lang)
    return {"transcript": j.get("transcript", ""), "lang": lang, "language_code": j.get("language_code")}


class Speak(BaseModel):
    text: str
    lang: str = "hi"


def for_speech(text: str) -> str:
    """Strip anything that shouldn't be read out (markdown, stray symbols)."""
    text = re.sub(r"[*_#`>|]", " ", text)
    return " ".join(text.split())[:2400]


@app.post("/tts")
async def tts(body: Speak):
    lang = body.lang if body.lang in LANG_CODES else "en"
    r = await client.post("/text-to-speech", headers=headers(), json={
        "text": for_speech(body.text), "language_code": LANG_CODES[lang], "model": "bulbul:v4-flash",
        "speaker": VOICES[lang], "enable_preprocessing": True, "output_audio_codec": "mp3"})
    if r.status_code != 200:
        log.warning("tts failed %s: %s", r.status_code, r.text[:300])
        raise HTTPException(502, "text to speech failed")
    return {"audio_b64": r.json()["audios"][0], "format": "mp3", "chars": len(body.text)}


@app.post("/photo")
async def check_photo(file: UploadFile = File(...)):
    data = await file.read()
    if not data:
        raise HTTPException(400, "no photo")
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(413, "photo too large")
    try:
        img = photo.open_image(data)
    except photo.NotAPhoto as e:
        raise HTTPException(400, str(e))
    stats = photo.measure(img)
    bad = photo.problem(stats)
    log.info("photo %dx%d %s -> %s", img.width, img.height, stats, bad or "ok")
    if bad:
        return {"ok": False, "problem": bad, "stats": stats}
    small = photo.for_model(img)
    try:
        finding, usage = await photo.describe(client, small)
    except (httpx.HTTPError, ValueError, KeyError) as e:
        # the model couldn't look at it: an expert will, so say we're not sure
        log.warning("photo model failed: %s", e)
        finding, usage = {"is_crop_photo": True, "crop": "unknown", "part": "other", "symptoms": "",
                          "looks_like": "unclear", "confidence": "low", "error": True}, {}
    log.info("photo finding: %s", finding)
    # the small copy goes back too, so an expert can see it if the question goes to one
    return {"ok": True, "finding": finding, "stats": stats, "usage": usage, "jpeg_b64": base64.b64encode(small).decode()}
