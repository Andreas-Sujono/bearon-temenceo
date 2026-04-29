"""Direct news digest integration for the `/news_today` command."""
from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

NEWS_TODAY_URL = "https://api.bearon.studio/news"


class NewsAPIError(Exception):
    """Raised when the news endpoint cannot be fetched or parsed."""


@dataclass(frozen=True)
class NewsArticle:
    title: str
    description: str = ""
    link: str = ""
    image: str = ""


@dataclass(frozen=True)
class MarketPrice:
    symbol: str
    price: str
    price_changed: str = ""


@dataclass(frozen=True)
class NewsToday:
    top5s: list[NewsArticle]
    market_prices: list[MarketPrice]
    all_articles: list[NewsArticle]
    newsletter_url: str = ""


async def fetch_news_today() -> NewsToday:
    return await asyncio.to_thread(_fetch_news_today_sync)


def _fetch_news_today_sync() -> NewsToday:
    request = urllib.request.Request(
        NEWS_TODAY_URL,
        headers={"Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise NewsAPIError(
            f"news endpoint returned {exc.code}: {_error_message(body) or exc.reason}"
        ) from exc
    except urllib.error.URLError as exc:
        raise NewsAPIError(f"could not reach news endpoint: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise NewsAPIError("news endpoint returned invalid JSON") from exc

    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, dict):
        payload = data
    if not isinstance(payload, dict):
        raise NewsAPIError("news endpoint returned an unexpected payload")

    return NewsToday(
        top5s=[_parse_article(item) for item in _items(payload.get("top5s"))][:5],
        market_prices=[
            _parse_market_price(item) for item in _items(payload.get("marketPrices"))
        ],
        all_articles=[
            _parse_article(item) for item in _items(payload.get("allArticles"))
        ],
        newsletter_url=_as_str(payload.get("newsletterUrl")),
    )


def _items(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        if all(isinstance(item, dict) for item in value.values()):
            return list(value.values())
        return [value]
    return []


def _parse_article(value: Any) -> NewsArticle:
    item = value if isinstance(value, dict) else {}
    return NewsArticle(
        title=_as_str(item.get("title")) or "Untitled",
        description=_as_str(item.get("description")),
        link=_as_str(item.get("link")),
        image=_as_str(item.get("image")),
    )


def _parse_market_price(value: Any) -> MarketPrice:
    item = value if isinstance(value, dict) else {}
    return MarketPrice(
        symbol=_as_str(item.get("symbol")) or "?",
        price=_as_str(item.get("price")) or "-",
        price_changed=_as_str(item.get("priceChanged")),
    )


def _as_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _error_message(body: str) -> str | None:
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return None
    message = payload.get("message") if isinstance(payload, dict) else None
    return message if isinstance(message, str) else None
