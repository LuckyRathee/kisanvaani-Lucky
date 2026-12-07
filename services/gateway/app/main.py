"""gateway: the only service the browser talks to.

- POST /auth/login   farmer or staff ID + demo PIN -> signed token
- POST /ask          typed question -> answer (and audio if speak=true)
- POST /voice        recorded question -> transcript, answer, audio
- POST /photo        crop photo (+ optional words) -> answer, or "please retake"
- GET  /api/...      forwarded to data-api with the caller's token
- POST /api/tickets/{id}/answer   an expert's reply, forwarded to data-api
- GET  /             the web page
Internal routes on other services are never forwarded.
"""
import base64
import logging
import os
import re
import time
from pathlib import Path

import httpx
import jwt
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

DATA_API = os.environ.get("DATA_API_URL", "http://data-api:8000")
ORCHESTRATOR = os.environ.get("ORCHESTRATOR_URL", "http://orchestrator:8000")
SPEECH = os.environ.get("SPEECH_URL", "http://speech:8000")
JWT_SECRET = os.environ["JWT_SECRET"]
DEMO_PIN = os.environ.get("DEMO_PIN", "1234")
TOKEN_HOURS = 12
STATIC = Path(__file__).parent / "static"

log = logging.getLogger("gateway")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

app = FastAPI(title="KisanVaani gateway")
client = httpx.AsyncClient(base_url=DATA_API, timeout=10)
slow = httpx.AsyncClient(timeout=90)      # LLM + speech calls take longer


def mask(text: str) -> str:
    """Hide phone numbers in anything we log."""
    return re.sub(r"(\+91\s?\d{2})\d{5}(\d{3})", r"\1XXXXX\2", text)


class Login(BaseModel):
    user_id: str
    pin: str


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/auth/login")
async def login(body: Login):
    uid = body.user_id.strip().upper()
    r = await client.get(f"/internal/users/{uid}")
    # Same answer for a wrong ID and a wrong PIN, so IDs can't be guessed.
    if r.status_code != 200 or body.pin != DEMO_PIN:
        log.info("login failed for %s", uid)
        raise HTTPException(401, "wrong ID or PIN")
    user = r.json()
    claims = {
        "sub": user["user_id"],
        "role": user["role"],
        "district": user.get("district"),
        "lang": (user.get("languages") or ["en"])[0],
        "exp": int(time.time()) + TOKEN_HOURS * 3600,
    }
    token = jwt.encode(claims, JWT_SECRET, algorithm="HS256")
    log.info("login ok %s (%s)", uid, user["role"])
    return {"token": token, "user": {k: claims[k] for k in ("sub", "role", "district", "lang")}}


@app.get("/api/{path:path}")
async def forward(path: str, request: Request):
    if path.startswith("internal"):
        raise HTTPException(404)
    headers = {}
    if auth := request.headers.get("authorization"):
        headers["authorization"] = auth
    r = await client.get(f"/{path}", params=request.query_params, headers=headers)
    log.info(mask(f"GET /{path} -> {r.status_code}"))
    if r.headers.get("content-type", "").startswith("image/"):          # a ticket's photo
        return Response(r.content, media_type=r.headers["content-type"], status_code=r.status_code,
                        headers={"cache-control": "private, max-age=3600"})
    return JSONResponse(r.json(), status_code=r.status_code)


class Reply(BaseModel):
    answer: str


@app.post("/api/tickets/{tid}/answer")
async def answer_ticket(tid: str, body: Reply, request: Request):
    r = await client.post(f"/tickets/{tid}/answer", json=body.model_dump(), headers=auth_header(request))
    log.info("answer %s -> %s", tid, r.status_code)
    return JSONResponse(r.json(), status_code=r.status_code)


class Question(BaseModel):
    text: str
    lang: str | None = None
    speak: bool = False


def auth_header(request: Request) -> dict:
    auth = request.headers.get("authorization")
    if not auth:
        raise HTTPException(401, "login required")
    return {"authorization": auth}


async def ask_orchestrator(text: str, lang: str | None, headers: dict, photo: dict | None = None) -> dict:
    r = await slow.post(f"{ORCHESTRATOR}/ask", json={"text": text, "lang": lang, "photo": photo}, headers=headers)
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.json().get("detail", "could not answer"))
    return r.json()


async def speak(answer: dict) -> None:
    """Adds audio to the answer. If speech fails, the text is still shown."""
    try:
        r = await slow.post(f"{SPEECH}/tts", json={"text": answer["spoken"], "lang": answer["lang"]})
        r.raise_for_status()
        answer["audio_b64"], answer["audio_format"] = r.json()["audio_b64"], r.json()["format"]
    except httpx.HTTPError as e:
        log.warning("tts failed: %s", e)
        answer["audio_b64"] = None


@app.post("/ask")
async def ask(q: Question, request: Request):
    answer = await ask_orchestrator(q.text, q.lang, auth_header(request))
    if q.speak:
        await speak(answer)
    return answer


@app.post("/voice")
async def voice(request: Request, file: UploadFile = File(...), lang: str | None = Form(None)):
    headers = auth_header(request)
    audio = await file.read()
    r = await slow.post(f"{SPEECH}/stt", files={"file": (file.filename or "q.webm", audio, file.content_type or "audio/webm")})
    if r.status_code != 200:
        raise HTTPException(502, "couldn't understand the recording, please try again or type")
    heard = r.json()
    if not heard["transcript"].strip():
        raise HTTPException(422, "didn't catch that, please try again")
    answer = await ask_orchestrator(heard["transcript"], lang or heard["lang"], headers)
    answer["transcript"] = heard["transcript"]
    await speak(answer)
    return answer


@app.post("/photo")
async def photo(request: Request, file: UploadFile = File(...), text: str = Form(""), lang: str | None = Form(None),
                speak_answer: bool = Form(True, alias="speak")):
    headers = auth_header(request)
    data = await file.read()
    r = await slow.post(f"{SPEECH}/photo", files={"file": (file.filename or "photo.jpg", data, file.content_type or "image/jpeg")})
    if r.status_code in (400, 413):
        raise HTTPException(r.status_code, r.json().get("detail", "couldn't read that photo"))
    if r.status_code != 200:
        raise HTTPException(502, "couldn't check the photo, please try again")
    check = r.json()
    small = check.pop("jpeg_b64", None)
    answer = await ask_orchestrator(text, lang, headers, photo=check)
    if answer.get("ticket") and small:
        # the expert should see what the farmer saw; the answer stands even if this fails
        try:
            (await client.post(f"/tickets/{answer['ticket']}/photo", content=base64.b64decode(small),
                               headers={**headers, "content-type": "image/jpeg"})).raise_for_status()
        except httpx.HTTPError as e:
            log.warning("couldn't keep the photo for %s: %s", answer["ticket"], e)
    if speak_answer:
        await speak(answer)
    return answer


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
