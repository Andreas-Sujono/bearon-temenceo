"""Cron-style schedule configuration for automatic Telegram commands.

Edit this file to add/remove scheduled command triggers. Times are interpreted
in each job's `timezone`.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CronCommand:
    name: str
    command: str
    hour: int
    minute: int
    timezone: str = "UTC"
    enabled: bool = True
    chat_id: str | int | None = None
    message_thread_id: int | None = None


CRON_COMMANDS: tuple[CronCommand, ...] = (
    CronCommand(
        name="daily_calendar_utc_1am",
        command="calendar",
        hour=1,
        minute=0,
        timezone="UTC",
    ),
    CronCommand(
        name="daily_news_today_utc_2am",
        command="news-today",
        hour=2,
        minute=0,
        timezone="UTC",
    ),
)
