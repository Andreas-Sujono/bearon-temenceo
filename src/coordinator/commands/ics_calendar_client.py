"""Google Calendar / generic iCalendar (ICS) feed client.

Fetches a `.ics` URL and expands its events (including recurrences) into
`CalendarEvent` records aligned with the Notion calendar shape so the
aggregator can merge events from any source.
"""
from __future__ import annotations

import asyncio
import ssl
import urllib.error
import urllib.request
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import recurring_ical_events
from icalendar import Calendar

from src.config import IcsCalendarSourceConfig
from src.coordinator.commands.calendar_client import (
    CalendarAPIError,
    CalendarConfigError,
    CalendarEvent,
)


async def list_ics_today_events(
    source: IcsCalendarSourceConfig,
    *,
    timezone: str,
    max_results: int,
) -> list[CalendarEvent]:
    return await asyncio.to_thread(
        _list_ics_events_sync, source, timezone, 1, max_results
    )


async def list_ics_upcoming_events(
    source: IcsCalendarSourceConfig,
    *,
    timezone: str,
    days: int,
    max_results: int,
) -> list[CalendarEvent]:
    limit = max(max_results, days * 20)
    return await asyncio.to_thread(
        _list_ics_events_sync, source, timezone, days, limit
    )


def _list_ics_events_sync(
    source: IcsCalendarSourceConfig,
    timezone: str,
    days: int,
    max_results: int,
) -> list[CalendarEvent]:
    if not source.enabled:
        raise CalendarConfigError(
            f"ICS calendar source {source.name!r} has no URL configured."
        )

    try:
        tz = ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise CalendarConfigError(
            f"Unknown calendar timezone {timezone!r}."
        ) from exc

    today = datetime.now(tz).date()
    start = datetime.combine(today, time.min, tzinfo=tz)
    end = start + timedelta(days=max(1, days))

    raw = _fetch_ics(source.url)
    try:
        cal = Calendar.from_ical(raw)
    except ValueError as exc:
        raise CalendarAPIError(
            f"ICS feed for {source.name!r} returned invalid calendar data."
        ) from exc

    occurrences = recurring_ical_events.of(cal).between(start, end)
    events: list[CalendarEvent] = []
    for occ in occurrences:
        event = _to_calendar_event(occ, source.name, tz)
        if event is not None:
            events.append(event)
        if len(events) >= max_results:
            break
    return events


def _fetch_ics(url: str) -> bytes:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "text/calendar, text/plain;q=0.9, */*;q=0.5",
            "User-Agent": "AgentDoggie/1.0 (+ics-calendar)",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(
            request, timeout=20, context=_ssl_context()
        ) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        raise CalendarAPIError(
            f"Could not fetch ICS feed: {exc.code} {exc.reason}"
        ) from exc
    except urllib.error.URLError as exc:
        raise CalendarAPIError(f"Could not reach ICS feed: {exc.reason}") from exc


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def _to_calendar_event(
    occ: Any, source_name: str, tz: ZoneInfo
) -> CalendarEvent | None:
    dtstart_prop = occ.get("DTSTART")
    if dtstart_prop is None:
        return None
    raw_start = dtstart_prop.dt
    raw_end = occ.get("DTEND").dt if occ.get("DTEND") is not None else None

    all_day = isinstance(raw_start, date) and not isinstance(raw_start, datetime)
    starts_at = _coerce_datetime(raw_start, tz)
    ends_at = _coerce_datetime(raw_end, tz) if raw_end is not None else None

    summary = _stringify(occ.get("SUMMARY")) or "Untitled"
    location = _stringify(occ.get("LOCATION"))
    url = _stringify(occ.get("URL"))
    uid = _stringify(occ.get("UID"))

    return CalendarEvent(
        summary=summary,
        starts_at=starts_at,
        ends_at=ends_at,
        all_day=all_day,
        location=location,
        html_link=url,
        source=source_name,
        uid=uid,
    )


def _coerce_datetime(value: Any, tz: ZoneInfo) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=tz)
        return value.astimezone(tz)
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=tz)
    return None


def _stringify(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return text
