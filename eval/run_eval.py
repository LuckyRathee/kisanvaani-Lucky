"""Asks every eval question through the running app, as the question's user.

    docker compose --profile eval run --rm eval            # all 54
    docker compose --profile eval run --rm eval Q026 Q041  # some

- text questions go to POST /ask, like typing on the farmer screen;
- voice questions are turned into speech first (the speech service's own
  text to speech), then sent as audio to POST /voice, the same route the mic
  uses, so speech to text is part of what's tested;
- photo questions send the image to POST /photo, like the camera button,
  with the words after the [photo: ...] tag. The tag itself is never sent: for
  Q036 it describes the photo ("rust pustules"), which would give the answer
  away. Q036 needs a real soybean rust photo saved as eval/photos/Q036.jpg;
  without one it's recorded as not built.

Each answer is written to eval/runs/<time>.jsonl as soon as it comes back,
graded by grade.py. The PIN and login tokens are never written. The question
audio is cached in eval/results/audio so a re-run doesn't pay for it again.
"""
import base64
import csv
import json
import os
import re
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
PHOTO_TAG = re.compile(r"^\[photo:\s*([^\]]+)\]\s*(.*)$", re.S)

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


def photo_for(row: dict) -> tuple[Path | None, str]:
    """(image path or None, the farmer's words without the tag)."""
    m = PHOTO_TAG.match(row["question"])
    tag, words = (m.group(1).strip(), m.group(2).strip()) if m else ("", row["question"])
    path = DATA / tag if tag.startswith("images/") else HERE / "photos" / f"{row['qid']}.jpg"
    return (path if path.exists() else None), words


def ask(row: dict) -> dict:
    headers = {"authorization": f"Bearer {token(row['asked_as'])}"}
    t0 = time.time()
    extra = {}
    if row["input_mode"] == "photo":
        path, words = photo_for(row)
        if path is None:
            return {"decision": "not_built", "text": "", "note": "no photo for this question yet"}
        r = http.post(f"{GATEWAY}/photo", headers=headers, data={"text": words, "speak": "false"},
                      files={"file": (path.name, path.read_bytes(), "image/jpeg")})
        extra = {"photo_file": path.name}
    elif row["input_mode"] == "voice":
        audio = question_audio(row)
        r = http.post(f"{GATEWAY}/voice", headers=headers, files={"file": (f"{row['qid']}.mp3", audio, "audio/mpeg")})
        extra = {"audio_seconds": audio_seconds(audio)}
    else:
        r = http.post(f"{GATEWAY}/ask", headers=headers, json={"text": row["question"], "speak": False})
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
