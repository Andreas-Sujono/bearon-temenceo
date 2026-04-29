"""News digest Telegram command."""
from __future__ import annotations

import html

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from src.config import Config
from src.coordinator.commands.news_client import (
    MarketPrice,
    NewsAPIError,
    NewsArticle,
    fetch_news_today,
)
from src.coordinator.formatter import h


async def cmd_news_today(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """`/news_today` or `/news-today` — show today's news digest."""
    if update.message is None:
        return

    config: Config = context.application.bot_data["config"]
    for text in await render_news_today_command(config):
        await update.message.reply_text(
            text,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )


async def render_news_today_command(config: Config) -> list[str]:
    """Render the news digest for manual and scheduled sends."""
    try:
        news = await fetch_news_today()
    except NewsAPIError as exc:
        return [f"⚠️ Could not fetch today's news: <code>{h(str(exc))}</code>"]

    lines = ["<b>Today's News Digest</b>", ""]
    if news.top5s:
        lines.append("<b>Top 5</b>")
        for index, article in enumerate(news.top5s, start=1):
            lines.extend(_format_article(article, index=index))
        lines.append("")

    if news.market_prices:
        lines.append("<b>Markets</b>")
        for market in news.market_prices[:12]:
            lines.append(_format_market_price(market))
        if len(news.market_prices) > 12:
            lines.append(f"<i>Showing 12 of {len(news.market_prices)} markets.</i>")
        lines.append("")

    if news.newsletter_url:
        lines.append(_html_link(news.newsletter_url, "Open full newsletter"))
        lines.append("")

    if news.all_articles:
        lines.append("<b>More Articles</b>")
        for index, article in enumerate(news.all_articles[:10], start=1):
            lines.extend(_format_article(article, index=index))
        if len(news.all_articles) > 10:
            lines.append(f"<i>Showing 10 of {len(news.all_articles)} articles.</i>")

    if len(lines) <= 2:
        lines.append("No news returned today.")

    return _split_telegram_messages(
        "\n".join(lines).strip(),
        max(500, config.limits.max_message_length),
    )


def _format_article(article: NewsArticle, *, index: int) -> list[str]:
    title_text = _short(article.title, 180)
    title = _html_link(article.link, title_text) if article.link else f"<b>{h(title_text)}</b>"
    lines = [f"{index}. {title}"]
    if article.description:
        lines.append(f"   {h(_short(article.description, 500))}")
    if article.image:
        lines.append(f"   {_html_link(article.image, 'image')}")
    return lines


def _format_market_price(market: MarketPrice) -> str:
    changed = _format_price_changed(market.price_changed)
    suffix = f" {changed}" if changed else ""
    return f"• <code>{h(market.symbol)}</code> {h(market.price)}{suffix}"


def _format_price_changed(value: str) -> str:
    if not value:
        return ""
    stripped = value.strip()
    if stripped.startswith("-"):
        return f"🔻 {h(stripped)}"
    if stripped.startswith("+"):
        return f"🔺 {h(stripped)}"
    try:
        number = float(stripped.replace("%", ""))
    except ValueError:
        return h(stripped)
    if number > 0:
        return f"🔺 {h(stripped)}"
    if number < 0:
        return f"🔻 {h(stripped)}"
    return h(stripped)


def _html_link(url: str, label: str) -> str:
    if not url.startswith(("http://", "https://")):
        return h(label)
    escaped_url = html.escape(url, quote=True)
    return f'<a href="{escaped_url}">{h(label)}</a>'


def _split_telegram_messages(text: str, max_length: int) -> list[str]:
    if len(text) <= max_length:
        return [text]

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in text.splitlines():
        line_len = len(line) + 1
        if current and current_len + line_len > max_length:
            chunks.append("\n".join(current).strip())
            current = []
            current_len = 0
        if line_len > max_length:
            chunks.append(line[: max_length - 30].rstrip() + "\n<i>Truncated.</i>")
            continue
        current.append(line)
        current_len += line_len

    if current:
        chunks.append("\n".join(current).strip())
    return chunks


def _short(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"
