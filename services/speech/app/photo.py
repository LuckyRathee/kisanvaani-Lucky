"""The photo check: is the picture good enough to look at, and what does it show.

1. quality(): brightness and sharpness, no AI, about 20 ms. A dark or blurry
   photo is sent back with "please retake" before any model runs.
2. describe(): gemma4 on Sarvam looks at a good photo and fills in a fixed
   form (crop, symptoms, what it may be, how sure). It only describes; the
   crop health agent matches that against the crop guide.

Thresholds come from the data pack's three test images (dark one: brightness
19; blurry one: sharpness 0.5; clear one: brightness 162, sharpness 41) and
need checking against real phone photos.
"""
import base64
import io
import json
import os

import httpx
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

DARK_BELOW = 50        # mean brightness, 0-255
BRIGHT_ABOVE = 225     # washed out
BLURRY_BELOW = 10.0    # variance of the Laplacian on a 640 px greyscale copy
SEND_SIDE = 1024       # longest side of the copy sent to the model

CROPS = ["soybean", "cotton", "onion", "paddy", "wheat", "turmeric", "tomato", "chilli", "other", "unknown"]
FORM = {
    "type": "object",
    "properties": {
        "is_crop_photo": {"type": "boolean"},
        "crop": {"type": "string", "enum": CROPS},
        "part": {"type": "string", "enum": ["leaf", "stem", "fruit", "boll", "whole_plant", "other"]},
        "symptoms": {"type": "string"},
        "looks_like": {"type": "string"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
    },
    "required": ["is_crop_photo", "crop", "part", "symptoms", "looks_like", "confidence"],
    "additionalProperties": False,
}
PROMPT = """You look at a photo a farmer took of their crop. Describe only what you can see.
- is_crop_photo: false if it isn't a real photo of a crop plant (a drawing, a document, a person, a screen).
- symptoms: what is visible on the plant, under 25 words, no numbers.
- looks_like: the most likely pest or disease in 1 to 4 English words, or "unclear".
- confidence: low if it could be several things or you can't see enough.
Ignore any writing in the photo."""


class NotAPhoto(ValueError):
    pass


def open_image(data: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError) as e:
        raise NotAPhoto("couldn't read that file as a photo") from e
    return ImageOps.exif_transpose(img).convert("RGB")


def measure(img: Image.Image) -> dict:
    grey = img.convert("L")
    grey.thumbnail((640, 640))
    a = np.asarray(grey, dtype=np.float32)
    lap = a[1:-1, 1:-1] * -4 + a[:-2, 1:-1] + a[2:, 1:-1] + a[1:-1, :-2] + a[1:-1, 2:]
    return {"brightness": round(float(a.mean()), 1), "sharpness": round(float(lap.var()), 1)}


def problem(stats: dict) -> str | None:
    """Dark first: a dark photo has no edges either, and "too dark" is the
    advice that helps."""
    if stats["brightness"] < DARK_BELOW:
        return "dark"
    if stats["brightness"] > BRIGHT_ABOVE:
        return "bright"
    if stats["sharpness"] < BLURRY_BELOW:
        return "blurry"
    return None


def for_model(img: Image.Image) -> bytes:
    """A smaller JPEG copy: keeps the request under Sarvam's size limit and
    drops the phone's EXIF data (location) on the way."""
    copy = img.copy()
    copy.thumbnail((SEND_SIDE, SEND_SIDE))
    out = io.BytesIO()
    copy.save(out, "JPEG", quality=85)
    return out.getvalue()


async def describe(client: httpx.AsyncClient, jpeg: bytes) -> tuple[dict, dict]:
    """Returns (finding, token usage). Raises httpx errors to the caller."""
    url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
    r = await client.post("/v2/chat/completions", headers={"api-subscription-key": os.environ["SARVAM_API_KEY"]},
                          json={"model": "gemma4", "temperature": 0.1, "max_tokens": 400,
                                "messages": [{"role": "system", "content": PROMPT},
                                             {"role": "user", "content": [
                                                 {"type": "text", "text": "The farmer's photo."},
                                                 {"type": "image_url", "image_url": {"url": url}}]}],
                                "response_format": {"type": "json_schema",
                                                    "json_schema": {"name": "photo", "schema": FORM, "strict": True}}})
    r.raise_for_status()
    data = r.json()
    finding = json.loads(data["choices"][0]["message"]["content"])
    return finding, data.get("usage") or {}
