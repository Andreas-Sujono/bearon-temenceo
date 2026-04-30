"""Notion calendar Telegram command."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from src.config import Config
from src.coordinator.commands.calendar_client import (
    CalendarAPIError,
    CalendarConfigError,
    CalendarEvent,
)
from src.coordinator.commands.calendar_sources import (
    aggregate_today_events,
    aggregate_upcoming_events,
    build_calendar_sources,
)
from src.coordinator.formatter import h


async def cmd_calendar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """`/calendar` — show today's Notion calendar schedule."""
    if update.message is None:
        return

    config: Config = context.application.bot_data["config"]
    text = await render_calendar_command(config)
    await update.message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def cmd_calendar_week(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """`/calendar-week` — show the next 7 days of Notion calendar events."""
    if update.message is None:
        return

    config: Config = context.application.bot_data["config"]
    text = await render_calendar_week_command(config)
    await update.message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def render_calendar_command(config: Config) -> str:
    """Render the `/calendar` response for manual and scheduled sends."""
    sources = build_calendar_sources(config)
    try:
        events = await aggregate_today_events(sources)
    except CalendarConfigError as exc:
        return f"⚠️ Calendar is not configured: <code>{h(str(exc))}</code>"
    except CalendarAPIError as exc:
        return f"⚠️ Could not fetch calendar: <code>{h(str(exc))}</code>"

    return _format_calendar_events(events, config)


async def render_calendar_week_command(config: Config) -> str:
    """Render the `/calendar-week` response."""
    sources = build_calendar_sources(config)
    try:
        events = await aggregate_upcoming_events(sources, days=7)
    except CalendarConfigError as exc:
        return f"⚠️ Calendar is not configured: <code>{h(str(exc))}</code>"
    except CalendarAPIError as exc:
        return f"⚠️ Could not fetch calendar: <code>{h(str(exc))}</code>"

    return _format_calendar_week_events(events, config)


def _format_calendar_events(events: list[CalendarEvent], config: Config) -> str:
    tz_label = config.calendar.timezone
    lines = [
        f"<b>Today's Schedule</b>",
        f"<i>{h(tz_label)} · {h(_sources_label(events))}</i>",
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


def _format_calendar_week_events(
    events: list[CalendarEvent],
    config: Config,
) -> str:
    tz = ZoneInfo(config.calendar.timezone)
    today = datetime.now(tz).date()
    days = [today + timedelta(days=offset) for offset in range(7)]
    events_by_day = {day: _events_for_day(events, day, tz) for day in days}

    lines = [
        "<b>Next 7 Days</b>",
        f"<i>{h(config.calendar.timezone)} · {h(_sources_label(events))}</i>",
        "",
    ]
    if not any(events_by_day.values()):
        lines.append("No events in the next 7 days.")
        return "\n".join(lines)

    for day in days:
        day_events = events_by_day[day]
        day_label = f"{day.strftime('%a, %b')} {day.day}"
        lines.append(f"<b>{h(day_label)}</b>")
        if not day_events:
            lines.append("No events.")
        else:
            for event in day_events[:5]:
                lines.append(_format_calendar_event(event))
            if len(day_events) > 5:
                remaining = len(day_events) - 5
                suffix = "s" if remaining != 1 else ""
                lines.append(f"<i>+{remaining} more event{suffix}</i>")
        lines.append("")

    text = "\n".join(lines).rstrip()
    max_len = max(500, config.limits.max_message_length)
    if len(text) <= max_len:
        return text
    return text[: max_len - 40].rstrip() + "\n\n<i>Schedule truncated.</i>"


def _format_calendar_event(event: CalendarEvent) -> str:
    time_label = _format_event_time(event)
    title = h(event.summary)
    if event.source:
        title = f"{title} <i>· {h(event.source)}</i>"
    parts = [f"<b>{h(time_label)}</b>  {title}"]
    if event.location:
        parts.append(f"   📍 {h(event.location)}")
    if event.html_link:
        parts.append(f"   <a href=\"{h(event.html_link)}\">Open event</a>")
    return "\n".join(parts)


def _sources_label(events: list[CalendarEvent]) -> str:
    names: list[str] = []
    for event in events:
        if event.source and event.source not in names:
            names.append(event.source)
    if not names:
        return "calendar"
    return ", ".join(names)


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


def _events_for_day(
    events: list[CalendarEvent],
    day: date,
    tz: ZoneInfo,
) -> list[CalendarEvent]:
    start = datetime.combine(day, datetime.min.time(), tzinfo=tz)
    end = start + timedelta(days=1)
    return [
        event
        for event in events
        if event.starts_at is not None
        and event.starts_at < end
        and (event.ends_at or event.starts_at) >= start
    ]
