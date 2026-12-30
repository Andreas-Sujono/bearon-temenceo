"""AI chat: messages in, one assistant message out, in the OpenAI chat format.

Works with any OpenAI-compatible endpoint (CommandCode, OpenRouter, ...). For a
different API, write another class with the same chat() method.
"""
import asyncio
import logging
import re
import time
from datetime import datetime, timezone

import httpx

log = logging.getLogger("temenceo.llm")

ATTEMPTS = 3


class LLM:
    def __init__(self, provider: dict, temperature: float | None, max_tokens: int):
        self.model = provider["model"]
        self.options = {"max_tokens": max_tokens}
        if temperature is not None:
            self.options["temperature"] = temperature
        if provider.get("reasoning_effort"):
            self.options["reasoning_effort"] = provider["reasoning_effort"]
        self.url = provider["api_base"].rstrip("/") + "/chat/completions"
        self.credits_url = provider.get("credits_url")
        self.http = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {provider['api_key']}"},
            timeout=httpx.Timeout(300, connect=15),
        )

    async def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        body = {"model": self.model, "messages": messages, **self.options}
        if tools:
            body["tools"] = tools

        start = time.monotonic()
        for attempt in range(1, ATTEMPTS + 1):
            try:
                response = await self.http.post(self.url, json=body)
                if response.status_code == 200:
                    break
                error = f"LLM returned {response.status_code}: {response.text[:300]}"
                retry = response.status_code == 429 or response.status_code >= 500
            except httpx.TransportError as e:
                error, retry = f"LLM not reachable: {e!r}", True
            if not retry or attempt == ATTEMPTS:
                raise RuntimeError(error)
            log.warning("%s (attempt %d)", error, attempt)
            await asyncio.sleep(2**attempt)

        data = response.json()
        if not data.get("choices"):
            raise RuntimeError(f"LLM returned no answer: {str(data)[:300]}")
        usage = data.get("usage") or {}
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
        log.info(
            "%s: %.1fs, %s tokens in (%s cached), %s out",
            self.model, time.monotonic() - start, usage.get("prompt_tokens"), cached, usage.get("completion_tokens"),
        )
        raw = data["choices"][0]["message"]

        # Some models put their reasoning inside the text; it is not part of the answer.
        content = re.sub(r"<think>.*?</think>", "", raw.get("content") or "", flags=re.DOTALL).strip()
        message = {"role": "assistant", "content": content}
        if raw.get("tool_calls"):
            message["tool_calls"] = raw["tool_calls"]
            # Thinking models (Kimi, DeepSeek) want their reasoning back next to a tool call.
            if raw.get("reasoning_content"):
                message["reasoning_content"] = raw["reasoning_content"]
        return message

    async def credits(self) -> str:
        """The credits left, as text. The response format is CommandCode's."""
        if not self.credits_url:
            return "The active LLM provider has no credits_url in config.yaml."
        response = await self.http.get(self.credits_url, timeout=20)
        response.raise_for_status()
        data = response.json()
        credits = data["credits"]
        lines = [f"**AI credits left: ${sum(credits[k] for k in ('monthlyCredits', 'purchasedCredits', 'freeCredits')):.2f}**"]
        for key, label in (("fiveHour", "5-hour limit"), ("weekly", "Weekly limit")):
            window = (data.get("windowLimits") or {}).get(key)
            if window:
                left = datetime.fromtimestamp(window["resetAt"] / 1000, timezone.utc) - datetime.now(timezone.utc)
                hours = max(0, round(left.total_seconds() / 3600))
                resets = f"{hours // 24}d {hours % 24}h" if hours >= 24 else f"{hours}h"
                lines.append(f"{label}: ${window['used']:.2f} of ${window['cap']:.2f} used, resets in about {resets}")
        return "\n".join(lines)
