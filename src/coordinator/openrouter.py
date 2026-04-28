"""OpenRouter account helpers used by coordinator commands."""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


OPENROUTER_CREDITS_URL = "https://openrouter.ai/api/v1/credits"


class OpenRouterCreditError(RuntimeError):
    """Raised when OpenRouter credit lookup fails."""


@dataclass(frozen=True)
class OpenRouterCredits:
    total_credits: float
    total_usage: float

    @property
    def remaining(self) -> float:
        return self.total_credits - self.total_usage


async def get_openrouter_credits(
    api_key: str,
    *,
    timeout_seconds: float = 10,
) -> OpenRouterCredits:
    """Fetch total purchased/used credits for the authenticated OpenRouter user."""
    if not api_key.strip():
        raise OpenRouterCreditError("OpenRouter API key is not configured.")
    return await asyncio.to_thread(
        _get_openrouter_credits_sync,
        api_key,
        timeout_seconds,
    )


def _get_openrouter_credits_sync(
    api_key: str,
    timeout_seconds: float,
) -> OpenRouterCredits:
    request = Request(
        OPENROUTER_CREDITS_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        },
        method="GET",
    )

    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise OpenRouterCreditError(_format_http_error(exc)) from exc
    except URLError as exc:
        raise OpenRouterCreditError(
            f"Could not reach OpenRouter: {exc.reason}"
        ) from exc
    except TimeoutError as exc:
        raise OpenRouterCreditError("OpenRouter credit lookup timed out.") from exc
    except json.JSONDecodeError as exc:
        raise OpenRouterCreditError(
            "OpenRouter returned an invalid JSON response."
        ) from exc

    try:
        data: dict[str, Any] = payload["data"]
        return OpenRouterCredits(
            total_credits=float(data["total_credits"]),
            total_usage=float(data["total_usage"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise OpenRouterCreditError(
            "OpenRouter returned an unexpected credits response."
        ) from exc


def _format_http_error(exc: HTTPError) -> str:
    if exc.code in (401, 403):
        return (
            "OpenRouter rejected the credit lookup. "
            "Use an OpenRouter management key for this endpoint."
        )
    return f"OpenRouter credit lookup failed with HTTP {exc.code}."
