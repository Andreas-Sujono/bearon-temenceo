"""Google Calendar Telegram command."""
from __future__ import annotations

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from src.config import Config
from src.coordinator.commands.calendar_client import (
    CalendarAPIError,
    CalendarConfigError,
    CalendarEvent,
    list_today_events,
)
from src.coordinator.formatter import h


async def cmd_calendar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """`/calendar` — show today's Google Calendar schedule."""
    if update.message is None:
        return

    config: Config = context.application.bot_data["config"]
    text = await render_calendar_command(config)
    await update.message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def render_calendar_command(config: Config) -> str:
    """Render the `/calendar` response for manual and scheduled sends."""
    try:
        events = await list_today_events(config.mcp.google_calendar)
    except CalendarConfigError as exc:
        return f"⚠️ Calendar is not configured: <code>{h(str(exc))}</code>"
    except CalendarAPIError as exc:
        return f"⚠️ Could not fetch Google Calendar: <code>{h(str(exc))}</code>"

    return _format_calendar_events(events, config)


def _format_calendar_events(events: list[CalendarEvent], config: Config) -> str:
    calendar = config.mcp.google_calendar
    lines = [
        f"<b>Today's Schedule</b>",
        f"<i>{h(calendar.timezone)} · {h(calendar.calendar_id)}</i>",
        "",
    ]
    if not events:
        lines.append("No events today.")
        return "\n".join(lines)

    for event in events:
        lines.append(_format_calendar_event(event))

    text = "\n".join(lines)
    max_len = max(500, config.limits.max_message_length)
    if len(text) <= max_len:
        return text
    return text[: max_len - 40].rstrip() + "\n\n<i>Schedule truncated.</i>"


def _format_calendar_event(event: CalendarEvent) -> str:
    time_label = _format_event_time(event)
    parts = [f"<b>{h(time_label)}</b>  {h(event.summary)}"]
    if event.location:
        parts.append(f"   📍 {h(event.location)}")
    if event.html_link:
        parts.append(f"   <a href=\"{h(event.html_link)}\">Open event</a>")
    return "\n".join(parts)


def _format_event_time(event: CalendarEvent) -> str:
    if event.all_day:
        return "All day"
    if event.starts_at is None:
        return "Time TBA"
    start = event.starts_at.strftime("%H:%M")
    if event.ends_at is None:
        return start
    end = event.ends_at.strftime("%H:%M")
    return f"{start}-{end}"
