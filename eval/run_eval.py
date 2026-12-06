"""Asks every eval question through the running app, as the question's user.

    docker compose --profile eval run --rm eval            # all 54
    docker compose --profile eval run --rm eval Q026 Q041  # some

- text questions go to POST /ask, like typing on the farmer screen;
- voice questions are turned into speech first (the speech service's own
  text to speech), then sent as audio to POST /voice, the same route the mic
  uses, so speech to text is part of what's tested;
- photo questions are recorded as not built yet.

Each answer is written to eval/runs/<time>.jsonl as soon as it comes back,
graded by grade.py. The PIN and login tokens are never written. The question
audio is cached in eval/results/audio so a re-run doesn't pay for it again.
"""
import base64
import csv
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

from grade import grade

GATEWAY = os.environ.get("GATEWAY_URL", "http://gateway:8000")
SPEECH = os.environ.get("SPEECH_URL", "http://speech:8000")
PIN = os.environ["DEMO_PIN"]
DATA = Path(os.environ.get("DATA_DIR", "/data"))
HERE = Path(__file__).parent
AUDIO = HERE / "results" / "audio"
TTS_LANG = {"hi-en": "hi"}          # code-mixed Hinglish is read by the Hindi voice

http = httpx.Client(timeout=180)
_tokens: dict[str, str] = {}


def token(user: str) -> str:
    if user not in _tokens:
        r = http.post(f"{GATEWAY}/auth/login", json={"user_id": user, "pin": PIN})
        r.raise_for_status()
        _tokens[user] = r.json()["token"]
    return _tokens[user]


def question_audio(row: dict) -> bytes:
    path = AUDIO / f"{row['qid']}.mp3"
    if not path.exists():
        lang = TTS_LANG.get(row["language"], row["language"])
        r = http.post(f"{SPEECH}/tts", json={"text": row["question"], "lang": lang})
        r.raise_for_status()
        AUDIO.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(r.json()["audio_b64"]))
    return path.read_bytes()


def audio_seconds(audio: bytes) -> float | None:
    try:
        from io import BytesIO

        from mutagen.mp3 import MP3
        return round(MP3(BytesIO(audio)).info.length, 1)
    except Exception:
        return None


def ask(row: dict) -> dict:
    headers = {"authorization": f"Bearer {token(row['asked_as'])}"}
    if row["input_mode"] == "photo":
        return {"decision": "not_built", "text": "", "note": "photo check not built yet"}
    t0 = time.time()
    if row["input_mode"] == "voice":
        audio = question_audio(row)
        r = http.post(f"{GATEWAY}/voice", headers=headers, files={"file": (f"{row['qid']}.mp3", audio, "audio/mpeg")})
        extra = {"audio_seconds": audio_seconds(audio)}
    else:
        r = http.post(f"{GATEWAY}/ask", headers=headers, json={"text": row["question"], "speak": False})
        extra = {}
    if r.status_code != 200:
        return {"error": f"HTTP {r.status_code}: {r.text[:200]}"}
    out = r.json()
    out.pop("audio_b64", None)              # the spoken answer: large, and its length is in 'spoken'
    out.update(extra, wall_seconds=round(time.time() - t0, 2))
    return out


def main(qids: list[str]) -> None:
    rows = list(csv.DictReader(open(DATA / "eval" / "eval_questions.csv", encoding="utf-8")))
    if qids:
        rows = [r for r in rows if r["qid"] in qids]
    runs = HERE / "runs"
    runs.mkdir(exist_ok=True)
    out_path = runs / f"{datetime.now().strftime('%Y-%m-%d_%H%M')}.jsonl"
    with open(out_path, "w", encoding="utf-8") as out:
        for row in rows:
            result, tries = ask_with_retry(row)
            g = grade(row, result) if "error" not in result else None
            rec = {"qid": row["qid"], "row": row, "result": result, "grade": g, "tries": tries}
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            status = "ERROR" if g is None else ("pass" if g["passed"] else "FAIL")
            print(f"{row['qid']} {row['language']:5} {row['input_mode']:5} {status:5} "
                  f"{result.get('decision')} {(result.get('text') or result.get('error', ''))[:90]}", flush=True)
    print(f"written to {out_path}")


def ask_with_retry(row: dict) -> tuple[dict, int]:
    """One retry, only for a failed request (never for a wrong answer)."""
    try:
        result = ask(row)
    except httpx.HTTPError as e:
        result = {"error": str(e)[:200]}
    if "error" not in result:
        return result, 1
    try:
        return ask(row), 2
    except httpx.HTTPError as e:
        return {"error": str(e)[:200]}, 2


if __name__ == "__main__":
    main(sys.argv[1:])
