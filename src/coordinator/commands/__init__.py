"""Telegram command handler facade.

Individual command implementations live in sibling modules to keep each
integration small and easy to reason about.
"""
from __future__ import annotations

from src.coordinator.commands.calendar import (
    cmd_calendar,
    cmd_calendar_week,
    render_calendar_command,
    render_calendar_week_command,
)
from src.coordinator.commands.discovery import (
    cmd_agents,
    cmd_credits,
    cmd_workflows,
)
from src.coordinator.commands.help import cmd_help
from src.coordinator.commands.news_today import (
    cmd_news_today,
    render_news_today_command,
)
from src.coordinator.commands.sessions import (
    cmd_cancel,
    cmd_list,
    cmd_not_yet,
    cmd_resume,
    cmd_start,
    cmd_status,
)

__all__ = [
    "cmd_agents",
    "cmd_calendar",
    "cmd_calendar_week",
    "cmd_cancel",
    "cmd_credits",
    "cmd_help",
    "cmd_list",
    "cmd_news_today",
    "cmd_not_yet",
    "cmd_resume",
    "cmd_start",
    "cmd_status",
    "cmd_workflows",
    "render_calendar_command",
    "render_calendar_week_command",
    "render_news_today_command",
]
