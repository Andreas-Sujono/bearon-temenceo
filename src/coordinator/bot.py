"""Telegram Application setup — wires handlers and starts polling."""
from __future__ import annotations

from telegram import Update
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    filters,
)

from src.config import Config
from src.coordinator import commands as cmd_handlers
from src.coordinator.handlers import on_message
from src.utils.logger import get_logger

log = get_logger(__name__)


def build_application(config: Config) -> Application:
    """Construct the Telegram Application with all handlers registered."""
    app = (
        ApplicationBuilder()
        .token(config.telegram.bot_token)
        .build()
    )

    # Stash config on bot_data so handlers can reach it without imports.
    app.bot_data["config"] = config

    # --- Info commands ---
    app.add_handler(CommandHandler("help", cmd_handlers.cmd_help))
    app.add_handler(CommandHandler("agents", cmd_handlers.cmd_agents))
    app.add_handler(CommandHandler("workflows", cmd_handlers.cmd_workflows))
    app.add_handler(CommandHandler("list", cmd_handlers.cmd_list))

    # --- Workflow lifecycle (Milestone 3) ---
    app.add_handler(CommandHandler("start", cmd_handlers.cmd_start))
    app.add_handler(CommandHandler("status", cmd_handlers.cmd_status))
    app.add_handler(CommandHandler("cancel", cmd_handlers.cmd_cancel))

    # --- Stubs landing in Milestone 4 (resilience) ---
    for name in ("resume", "redo", "reset", "skip"):
        app.add_handler(CommandHandler(name, cmd_handlers.cmd_not_yet))

    # --- Catch-all for non-command messages ---
    # Restrict to text-only so we don't trip on photos/stickers/etc.
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, on_message)
    )

    log.info("application_built", handlers=len(app.handlers[0]))
    return app


def run(config: Config) -> None:
    """Run the bot via long polling. Blocks until interrupted."""
    app = build_application(config)
    log.info("bot_starting", group_chat_id=config.telegram.group_chat_id)
    app.run_polling(allowed_updates=Update.ALL_TYPES)
