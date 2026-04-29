"""Direct Google Calendar integration for the `/calendar` command."""
from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.config import GoogleCalendarConfig

CALENDAR_EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
CALENDAR_READONLY_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"


class CalendarConfigError(Exception):
    """Raised when Google Calendar integration is not configured."""


class CalendarAPIError(Exception):
    """Raised when Google Calendar returns an error."""


@dataclass(frozen=True)
class CalendarEvent:
    summary: str
    starts_at: datetime | None
    ends_at: datetime | None
    all_day: bool
    location: str = ""
    html_link: str = ""


def calendar_enabled(config: GoogleCalendarConfig) -> bool:
    return any(
        (
            config.oauth_token.strip(),
            _has_refresh_credentials(config),
            config.service_account_file.strip(),
        )
    )


async def list_today_events(config: GoogleCalendarConfig) -> list[CalendarEvent]:
    """Fetch today's calendar events without involving any LLM/agent runtime."""
    return await asyncio.to_thread(_list_today_events_sync, config)


def _list_today_events_sync(config: GoogleCalendarConfig) -> list[CalendarEvent]:
    if not calendar_enabled(config):
        raise CalendarConfigError(
            "Google Calendar is not configured. Set refresh-token OAuth "
            "credentials, GOOGLE_CALENDAR_OAUTH_TOKEN, or a service account."
        )

    try:
        tz = ZoneInfo(config.timezone)
    except ZoneInfoNotFoundError as exc:
        raise CalendarConfigError(
            f"Unknown Google Calendar timezone {config.timezone!r}."
        ) from exc

    today = datetime.now(tz).date()
    start = datetime.combine(today, time.min, tzinfo=tz)
    end = start + timedelta(days=1)

    token = _access_token(config)
    payload = _request_events(config, token, start, end)
    return [_parse_event(item, tz) for item in payload.get("items", [])]


def _access_token(config: GoogleCalendarConfig) -> str:
    if _has_refresh_credentials(config):
        return _refresh_access_token(config)
    if config.oauth_token.strip():
        return config.oauth_token.strip()
    if config.service_account_file.strip():
        return _service_account_access_token(config)
    raise CalendarConfigError("No Google Calendar credential was configured.")


def _has_refresh_credentials(config: GoogleCalendarConfig) -> bool:
    return all(
        (
            config.refresh_token.strip(),
            config.client_id.strip(),
            config.client_secret.strip(),
        )
    )


def _refresh_access_token(config: GoogleCalendarConfig) -> str:
    data = urllib.parse.urlencode(
        {
            "client_id": config.client_id,
            "client_secret": config.client_secret,
            "refresh_token": config.refresh_token,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        GOOGLE_TOKEN_URL,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    payload = _json_request(request)
    token = payload.get("access_token")
    if not isinstance(token, str) or not token:
        raise CalendarAPIError("Google OAuth response did not include access_token.")
    return token


def _service_account_access_token(config: GoogleCalendarConfig) -> str:
    try:
        from google.auth.transport.requests import Request
        from google.oauth2 import service_account
    except ImportError as exc:
        raise CalendarConfigError(
            "Service-account calendar auth requires google-auth. "
            "Run `pip install -r requirements.txt`."
        ) from exc

    credentials = service_account.Credentials.from_service_account_file(
        config.service_account_file,
        scopes=[CALENDAR_READONLY_SCOPE],
    )
    if config.delegated_user.strip():
        credentials = credentials.with_subject(config.delegated_user.strip())
    credentials.refresh(Request())
    if not credentials.token:
        raise CalendarAPIError("Google service account did not return a token.")
    return credentials.token


def _request_events(
    config: GoogleCalendarConfig,
    token: str,
    start: datetime,
    end: datetime,
) -> dict[str, Any]:
    calendar_id = urllib.parse.quote(config.calendar_id or "primary", safe="")
    params = urllib.parse.urlencode(
        {
            "timeMin": start.isoformat(),
            "timeMax": end.isoformat(),
            "singleEvents": "true",
            "orderBy": "startTime",
            "showDeleted": "false",
            "maxResults": str(config.max_results),
            "timeZone": config.timezone,
        }
    )
    request = urllib.request.Request(
        f"{CALENDAR_EVENTS_URL}/{calendar_id}/events?{params}",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
    )
    return _json_request(request)


def _json_request(request: urllib.request.Request) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        message = _google_error_message(body) or exc.reason
        raise CalendarAPIError(f"Google Calendar returned {exc.code}: {message}") from exc
    except urllib.error.URLError as exc:
        raise CalendarAPIError(f"Could not reach Google Calendar: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise CalendarAPIError("Google Calendar returned invalid JSON.") from exc


def _google_error_message(body: str) -> str | None:
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return None
    error = payload.get("error")
    if isinstance(error, dict):
        message = error.get("message")
        return message if isinstance(message, str) else None
    return None


def _parse_event(item: dict[str, Any], tz: ZoneInfo) -> CalendarEvent:
    start = item.get("start") if isinstance(item.get("start"), dict) else {}
    end = item.get("end") if isinstance(item.get("end"), dict) else {}
    all_day = "date" in start
    starts_at = _parse_event_time(start, tz)
    ends_at = _parse_event_time(end, tz)
    summary = item.get("summary")
    location = item.get("location")
    html_link = item.get("htmlLink")
    return CalendarEvent(
        summary=summary if isinstance(summary, str) and summary else "Untitled",
        starts_at=starts_at,
        ends_at=ends_at,
        all_day=all_day,
        location=location if isinstance(location, str) else "",
        html_link=html_link if isinstance(html_link, str) else "",
    )


def _parse_event_time(value: dict[str, Any], tz: ZoneInfo) -> datetime | None:
    raw = value.get("dateTime") or value.get("date")
    if not isinstance(raw, str):
        return None
    if "T" not in raw:
        return datetime.combine(date.fromisoformat(raw), time.min, tzinfo=tz)
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(tz)
