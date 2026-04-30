"""Direct Notion calendar integration for the `/calendar` command."""
from __future__ import annotations

import asyncio
import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.config import NotionConfig

NOTION_API_BASE_URL = "https://api.notion.com/v1"
NOTION_API_VERSION = "2022-06-28"
LOCATION_PROPERTY_NAMES = ("location", "place", "where", "venue")


class CalendarConfigError(Exception):
    """Raised when Notion calendar integration is not configured."""


class CalendarAPIError(Exception):
    """Raised when Notion returns an error."""


@dataclass(frozen=True)
class CalendarEvent:
    summary: str
    starts_at: datetime | None
    ends_at: datetime | None
    all_day: bool
    location: str = ""
    html_link: str = ""
    source: str = ""
    uid: str = ""


def calendar_enabled(config: NotionConfig) -> bool:
    return bool(config.api_key.strip() and config.calendar_db_id)


async def list_today_events(config: NotionConfig) -> list[CalendarEvent]:
    """Fetch today's Notion calendar events without invoking an agent runtime."""
    return await asyncio.to_thread(
        _list_events_sync,
        config,
        1,
        config.max_results,
    )


async def list_upcoming_events(
    config: NotionConfig,
    *,
    days: int,
) -> list[CalendarEvent]:
    """Fetch Notion calendar events for the next `days` local dates."""
    limit = max(config.max_results, days * 20)
    return await asyncio.to_thread(_list_events_sync, config, days, limit)


def _list_events_sync(
    config: NotionConfig,
    days: int,
    max_results: int,
) -> list[CalendarEvent]:
    if not calendar_enabled(config):
        raise CalendarConfigError(
            "Notion calendar is not configured. Set NOTION_API_KEY and "
            "NOTION_CALENDAR_DATABASE_ID, or use NOTION_DATABASE_ID as the "
            "calendar database."
        )

    try:
        tz = ZoneInfo(config.timezone)
    except ZoneInfoNotFoundError as exc:
        raise CalendarConfigError(
            f"Unknown Notion calendar timezone {config.timezone!r}."
        ) from exc

    today = datetime.now(tz).date()
    start = datetime.combine(today, time.min, tzinfo=tz)
    end = start + timedelta(days=max(1, days))

    database = _request_database(config)
    date_property = _find_date_property(database)
    payload = _query_database(config, date_property, start, end, max_results)
    events = [
        _parse_page_event(page, date_property, tz)
        for page in payload.get("results", [])
        if isinstance(page, dict)
    ]
    return [event for event in events if _event_overlaps_day(event, start, end)]


def _request_database(config: NotionConfig) -> dict[str, Any]:
    db_id = urllib.parse.quote(config.calendar_db_id, safe="")
    request = _notion_request(config, f"/databases/{db_id}", method="GET")
    return _json_request(request, "fetch Notion database metadata")


def _find_date_property(database: dict[str, Any]) -> str:
    properties = database.get("properties")
    if not isinstance(properties, dict):
        raise CalendarAPIError("Notion database metadata did not include properties.")

    date_properties = [
        name
        for name, prop in properties.items()
        if isinstance(name, str)
        and isinstance(prop, dict)
        and prop.get("type") == "date"
    ]
    if not date_properties:
        raise CalendarConfigError("Notion calendar database has no date property.")

    preferred_names = ("date", "when", "time", "start", "event date", "calendar")
    for preferred in preferred_names:
        for name in date_properties:
            if name.casefold() == preferred:
                return name
    return date_properties[0]


def _query_database(
    config: NotionConfig,
    date_property: str,
    start: datetime,
    end: datetime,
    max_results: int,
) -> dict[str, Any]:
    db_id = urllib.parse.quote(config.calendar_db_id, safe="")
    results: list[dict[str, Any]] = []
    next_cursor = None
    limit = max(1, max_results)

    while len(results) < limit:
        body: dict[str, Any] = {
            "filter": {
                "and": [
                    {
                        "property": date_property,
                        "date": {"on_or_after": start.date().isoformat()},
                    },
                    {
                        "property": date_property,
                        "date": {"before": end.date().isoformat()},
                    },
                ],
            },
            "sorts": [{"property": date_property, "direction": "ascending"}],
            "page_size": min(100, limit - len(results)),
        }
        if next_cursor is not None:
            body["start_cursor"] = next_cursor

        request = _notion_request(config, f"/databases/{db_id}/query", body=body)
        payload = _json_request(request, "query Notion calendar")
        page_results = payload.get("results")
        if isinstance(page_results, list):
            results.extend(item for item in page_results if isinstance(item, dict))
        if not payload.get("has_more"):
            break
        next_cursor = payload.get("next_cursor")
        if not isinstance(next_cursor, str):
            break

    return {"results": results[:limit]}


def _notion_request(
    config: NotionConfig,
    path: str,
    *,
    method: str = "POST",
    body: dict[str, Any] | None = None,
) -> urllib.request.Request:
    data = None if body is None else json.dumps(body).encode("utf-8")
    return urllib.request.Request(
        f"{NOTION_API_BASE_URL}{path}",
        data=data,
        headers={
            "Authorization": f"Bearer {config.api_key.strip()}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Notion-Version": NOTION_API_VERSION,
        },
        method=method,
    )


def _json_request(request: urllib.request.Request, action: str) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(
            request,
            timeout=20,
            context=_ssl_context(),
        ) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        message = _notion_error_message(body) or exc.reason
        raise CalendarAPIError(f"Could not {action}: {exc.code} {message}") from exc
    except urllib.error.URLError as exc:
        raise CalendarAPIError(f"Could not reach Notion: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise CalendarAPIError("Notion returned invalid JSON.") from exc


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def _notion_error_message(body: str) -> str | None:
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return None
    message = payload.get("message")
    return message if isinstance(message, str) else None


def _parse_page_event(
    page: dict[str, Any],
    date_property: str,
    tz: ZoneInfo,
) -> CalendarEvent:
    properties = page.get("properties")
    if not isinstance(properties, dict):
        properties = {}

    date_value = _property_value(properties.get(date_property), "date")
    all_day = _is_all_day_date(date_value)
    starts_at = _parse_event_time(date_value.get("start"), tz)
    ends_at = _parse_event_time(date_value.get("end"), tz)

    url = page.get("url")
    return CalendarEvent(
        summary=_page_title(properties),
        starts_at=starts_at,
        ends_at=ends_at,
        all_day=all_day,
        location=_page_location(properties),
        html_link=url if isinstance(url, str) else "",
    )


def _property_value(prop: Any, expected_type: str) -> dict[str, Any]:
    if not isinstance(prop, dict) or prop.get("type") != expected_type:
        return {}
    value = prop.get(expected_type)
    return value if isinstance(value, dict) else {}


def _page_title(properties: dict[str, Any]) -> str:
    for prop in properties.values():
        if not isinstance(prop, dict) or prop.get("type") != "title":
            continue
        title = _plain_text_list(prop.get("title"))
        if title:
            return title
    return "Untitled"


def _page_location(properties: dict[str, Any]) -> str:
    lowered = {name.casefold(): prop for name, prop in properties.items()}
    for name in LOCATION_PROPERTY_NAMES:
        value = _plain_property_text(lowered.get(name))
        if value:
            return value
    return ""


def _plain_property_text(prop: Any) -> str:
    if not isinstance(prop, dict):
        return ""
    prop_type = prop.get("type")
    if prop_type in {"rich_text", "title"}:
        return _plain_text_list(prop.get(prop_type))
    if prop_type in {"url", "email", "phone_number"}:
        value = prop.get(prop_type)
        return value if isinstance(value, str) else ""
    if prop_type in {"select", "status"}:
        value = prop.get(prop_type)
        name = value.get("name") if isinstance(value, dict) else None
        return name if isinstance(name, str) else ""
    if prop_type == "multi_select":
        values = prop.get("multi_select")
        if not isinstance(values, list):
            return ""
        names = [
            value.get("name")
            for value in values
            if isinstance(value, dict) and isinstance(value.get("name"), str)
        ]
        return ", ".join(names)
    return ""


def _plain_text_list(items: Any) -> str:
    if not isinstance(items, list):
        return ""
    return "".join(
        item.get("plain_text", "")
        for item in items
        if isinstance(item, dict) and isinstance(item.get("plain_text"), str)
    ).strip()


def _is_all_day_date(date_value: dict[str, Any]) -> bool:
    raw = date_value.get("start")
    return isinstance(raw, str) and "T" not in raw


def _parse_event_time(raw: Any, tz: ZoneInfo) -> datetime | None:
    if not isinstance(raw, str):
        return None
    if "T" not in raw:
        return datetime.combine(date.fromisoformat(raw), time.min, tzinfo=tz)
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(tz)


def _event_overlaps_day(
    event: CalendarEvent,
    start: datetime,
    end: datetime,
) -> bool:
    if event.starts_at is None:
        return False
    event_end = event.ends_at or event.starts_at
    return event.starts_at < end and event_end >= start
