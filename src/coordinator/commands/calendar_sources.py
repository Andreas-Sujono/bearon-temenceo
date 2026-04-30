"""Multi-source calendar aggregation.

Wraps Notion and ICS calendar clients behind a common interface so the
`/calendar` and `/calendar-week` commands can fan out to many feeds in
parallel and merge the results into a single sorted list.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
from typing import Awaitable, Callable, Protocol

from src.config import Config, IcsCalendarSourceConfig
from src.coordinator.commands.calendar_client import (
    CalendarAPIError,
    CalendarConfigError,
    CalendarEvent,
    calendar_enabled as notion_calendar_enabled,
    list_today_events as notion_list_today,
    list_upcoming_events as notion_list_upcoming,
)
from src.coordinator.commands.ics_calendar_client import (
    list_ics_today_events,
    list_ics_upcoming_events,
)

log = logging.getLogger(__name__)


class CalendarSource(Protocol):
    name: str

    async def fetch_today(self) -> list[CalendarEvent]: ...
    async def fetch_upcoming(self, days: int) -> list[CalendarEvent]: ...


def build_calendar_sources(config: Config) -> list[CalendarSource]:
    sources: list[CalendarSource] = []
    if config.calendar.include_notion and notion_calendar_enabled(config.mcp.notion):
        sources.append(_NotionSource(config))
    for ics in config.calendar.ics_sources:
        sources.append(_IcsSource(config, ics.name, ics.url))
    return sources


async def aggregate_today_events(
    sources: list[CalendarSource],
) -> list[CalendarEvent]:
    return await _aggregate(
        sources, lambda src: src.fetch_today()
    )


async def aggregate_upcoming_events(
    sources: list[CalendarSource], *, days: int
) -> list[CalendarEvent]:
    return await _aggregate(
        sources, lambda src: src.fetch_upcoming(days)
    )


async def _aggregate(
    sources: list[CalendarSource],
    fetcher: Callable[[CalendarSource], Awaitable[list[CalendarEvent]]],
) -> list[CalendarEvent]:
    if not sources:
        raise CalendarConfigError(
            "No calendar sources configured. Set NOTION_CALENDAR_DATABASE_ID "
            "or add at least one ICS feed under calendar.ics_sources."
        )

    results = await asyncio.gather(
        *(fetcher(src) for src in sources), return_exceptions=True
    )

    aggregated: list[CalendarEvent] = []
    errors: list[str] = []
    for src, result in zip(sources, results):
        if isinstance(result, BaseException):
            log.warning(
                "calendar source %r failed: %s", src.name, result, exc_info=result
            )
            errors.append(f"{src.name}: {result}")
            continue
        aggregated.extend(result)

    # Every source failed — surface the combined error.
    if not aggregated and errors:
        raise CalendarAPIError(
            "All calendar sources failed: " + "; ".join(errors)
        )

    return _sort_and_dedupe(aggregated)


def _sort_and_dedupe(events: list[CalendarEvent]) -> list[CalendarEvent]:
    seen: set[tuple[str, str, str]] = set()
    unique: list[CalendarEvent] = []
    for event in sorted(events, key=_sort_key):
        key = (
            event.uid or event.summary,
            event.starts_at.isoformat() if event.starts_at else "",
            event.source,
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(event)
    return unique


def _sort_key(event: CalendarEvent) -> tuple[int, str, str]:
    if event.starts_at is None:
        return (1, "", event.summary.casefold())
    return (0, event.starts_at.isoformat(), event.summary.casefold())


# ---------------------------------------------------------------------------
# Source adapters
# ---------------------------------------------------------------------------


class _NotionSource:
    name = "notion"

    def __init__(self, config: Config) -> None:
        self._notion = config.mcp.notion

    async def fetch_today(self) -> list[CalendarEvent]:
        events = await notion_list_today(self._notion)
        return [_label(event, self.name) for event in events]

    async def fetch_upcoming(self, days: int) -> list[CalendarEvent]:
        events = await notion_list_upcoming(self._notion, days=days)
        return [_label(event, self.name) for event in events]


class _IcsSource:
    def __init__(self, config: Config, name: str, url: str) -> None:
        self.name = name
        self._url = url
        self._timezone = config.calendar.timezone
        self._max_results = config.calendar.max_results

    async def fetch_today(self) -> list[CalendarEvent]:
        return await list_ics_today_events(
            IcsCalendarSourceConfig(name=self.name, url=self._url),
            timezone=self._timezone,
            max_results=self._max_results,
        )

    async def fetch_upcoming(self, days: int) -> list[CalendarEvent]:
        return await list_ics_upcoming_events(
            IcsCalendarSourceConfig(name=self.name, url=self._url),
            timezone=self._timezone,
            days=days,
            max_results=self._max_results,
        )


def _label(event: CalendarEvent, source: str) -> CalendarEvent:
    if event.source:
        return event
    return dataclasses.replace(event, source=source)
