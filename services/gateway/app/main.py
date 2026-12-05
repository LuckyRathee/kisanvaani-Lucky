"""gateway: the only service the browser talks to.

- POST /auth/login   farmer or staff ID + demo PIN -> signed token
- GET  /api/...      forwarded to data-api with the caller's token
- GET  /             the web page
Internal routes on other services are never forwarded.
"""
import logging
import os
import re
import time
from pathlib import Path

import httpx
import jwt
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

DATA_API = os.environ.get("DATA_API_URL", "http://data-api:8000")
JWT_SECRET = os.environ["JWT_SECRET"]
DEMO_PIN = os.environ.get("DEMO_PIN", "1234")
TOKEN_HOURS = 12
STATIC = Path(__file__).parent / "static"

log = logging.getLogger("gateway")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

app = FastAPI(title="KisanVaani gateway")
client = httpx.AsyncClient(base_url=DATA_API, timeout=10)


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
    return JSONResponse(r.json(), status_code=r.status_code)


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
