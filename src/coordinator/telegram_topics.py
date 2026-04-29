"""Helpers for Telegram forum-topic routing."""
from __future__ import annotations

from typing import Any

from telegram import Update

TELEGRAM_CONTEXT_KEY = "_telegram"
MESSAGE_THREAD_ID_KEY = "message_thread_id"


def update_message_thread_id(update: Update) -> int | None:
    """Return the forum topic/thread id for an incoming message, if present."""
    if update.message is None:
        return None
    return update.message.message_thread_id


def thread_kwargs(message_thread_id: int | None) -> dict[str, int]:
    """Keyword args for Bot API calls that should target a forum topic."""
    if message_thread_id is None:
        return {}
    return {"message_thread_id": message_thread_id}


def telegram_context(message_thread_id: int | None) -> dict[str, Any]:
    """Small session-context fragment that preserves the source topic."""
    if message_thread_id is None:
        return {}
    return {
        TELEGRAM_CONTEXT_KEY: {
            MESSAGE_THREAD_ID_KEY: message_thread_id,
        }
    }


def session_message_thread_id(session: Any) -> int | None:
    """Read a stored Telegram forum topic id from a session-like object."""
    context = getattr(session, "context", None) or {}
    telegram = context.get(TELEGRAM_CONTEXT_KEY)
    if not isinstance(telegram, dict):
        return None

    value = telegram.get(MESSAGE_THREAD_ID_KEY)
    return value if isinstance(value, int) else None
