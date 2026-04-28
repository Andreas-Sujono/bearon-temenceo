"""Telegram access checks shared by command and message handlers."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Any

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from src.config import Config
from src.utils.logger import get_logger

log = get_logger(__name__)

Handler = Callable[[Update, ContextTypes.DEFAULT_TYPE], Awaitable[Any]]


def _user_id(update: Update) -> str | None:
    return str(update.effective_user.id) if update.effective_user else None


def is_configured_chat(update: Update, config: Config) -> bool:
    """Return True when the update came from the configured Telegram group."""
    if update.effective_chat is None:
        return False
    return str(update.effective_chat.id) == str(config.telegram.group_chat_id)


def is_owner(update: Update, config: Config) -> bool:
    """Return True when the Telegram user is configured as an owner.

    An empty owner list is treated as "no owner gate" to keep local/dev
    deployments from locking themselves out while they are still being set up.
    """
    owner_ids = {str(user_id) for user_id in config.telegram.owner_user_ids}
    if not owner_ids:
        return True
    user_id = _user_id(update)
    return user_id is not None and user_id in owner_ids


async def ensure_update_allowed(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    require_owner: bool,
    reply_on_owner_failure: bool = True,
) -> bool:
    """Validate group and optional owner access for an incoming Telegram update."""
    config: Config = context.application.bot_data["config"]

    if not is_configured_chat(update, config):
        log.debug(
            "ignoring_update_outside_group",
            chat_id=update.effective_chat.id if update.effective_chat else None,
            expected=config.telegram.group_chat_id,
            user_id=_user_id(update),
        )
        return False

    if require_owner and not is_owner(update, config):
        log.warning(
            "rejecting_non_owner_update",
            chat_id=update.effective_chat.id if update.effective_chat else None,
            user_id=_user_id(update),
        )
        if reply_on_owner_failure and update.message is not None:
            await update.message.reply_text(
                "Only configured owner users can use this coordinator action. "
                f"Ask an owner listed in <code>telegram.owner_user_ids</code>.",
                parse_mode=ParseMode.HTML,
            )
        return False

    return True


def owner_command(handler: Handler) -> Handler:
    """Wrap a command so only configured owners in the configured group can use it."""
    return guarded_command(handler, require_owner=True)


def group_command(handler: Handler) -> Handler:
    """Wrap a command so it only responds in the configured group."""
    return guarded_command(handler, require_owner=False)


def guarded_command(handler: Handler, *, require_owner: bool) -> Handler:
    @wraps(handler)
    async def wrapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Any:
        if not await ensure_update_allowed(
            update,
            context,
            require_owner=require_owner,
            reply_on_owner_failure=True,
        ):
            return None
        return await handler(update, context)

    return wrapped
