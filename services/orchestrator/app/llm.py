"""Talks to Sarvam's chat API (sarvam-105b). OpenAI-style messages and tools."""
import os

import httpx

URL = "https://api.sarvam.ai/v1/chat/completions"
MODEL = os.environ.get("LLM_MODEL", "sarvam-105b")

# Rs per million tokens, from Sarvam's price list. Used for the cost per question.
PRICE_IN, PRICE_OUT = 10, 25
VISION_IN, VISION_OUT = 35, 90      # gemma4, which looks at photos (in the speech service)

client = httpx.AsyncClient(timeout=60)


class Usage:
    def __init__(self):
        self.prompt = 0
        self.completion = 0
        self.calls = 0
        self.vision_calls = 0
        self.vision_rs = 0.0

    def add_vision(self, u: dict | None):
        """The photo model's tokens, at its own price. Counted in the LLM cost."""
        if u:
            self.vision_calls += 1
            self.vision_rs += ((u.get("prompt_tokens") or 0) * VISION_IN + (u.get("completion_tokens") or 0) * VISION_OUT) / 1_000_000

    def add(self, u: dict | None):
        self.calls += 1
        if u:
            self.prompt += u.get("prompt_tokens") or 0
            self.completion += u.get("completion_tokens") or 0

    def cost_rs(self) -> float:
        return round((self.prompt * PRICE_IN + self.completion * PRICE_OUT) / 1_000_000 + self.vision_rs, 4)


async def chat(messages: list[dict], usage: Usage, tools: list[dict] | None = None, json_mode: bool = False,
               must_use_tool: bool = False) -> dict:
    """One call to the model. Returns the assistant message.

    reasoning_effort=None turns off the model's hidden reasoning: it's much
    faster, and the hidden reasoning tokens otherwise eat the token budget."""
    body = {"model": MODEL, "messages": messages, "reasoning_effort": None, "temperature": 0.2}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "required" if must_use_tool else "auto"
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    r = await client.post(URL, json=body, headers={"api-subscription-key": os.environ["SARVAM_API_KEY"]})
    r.raise_for_status()
    data = r.json()
    usage.add(data.get("usage"))
    return data["choices"][0]["message"]
