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
from src.coordinator.access import group_command, owner_command
from src.coordinator.cron import start_cron_scheduler, stop_cron_scheduler
from src.coordinator.handlers import on_message
from src.database import repository as repo
from src.database.engine import init_engine
from src.database.seed import seed_agents, seed_workflows
from src.utils.logger import get_logger

log = get_logger(__name__)


async def _post_init(app: Application) -> None:
    """Runs inside PTB's own event loop just before polling starts.

    We initialise the async DB engine and seed agents/workflows from
    config.yaml here (rather than in src/main.py) because the async engine
    must be created within the loop that will use it, and `asyncio.run()`
    in main.py would close its loop before PTB takes over — which is what
    caused `RuntimeError: There is no current event loop` on Python 3.12.
    """
    config: Config = app.bot_data["config"]
    init_engine(config.database.url)
    await seed_agents(config)
    await seed_workflows(config)
    paused = await repo.pause_interrupted_active_sessions()
    log.info(
        "bootstrap_complete",
        agents=len(config.agents),
        workflows=len(config.workflows),
        interrupted_sessions_paused=paused,
    )
    app.bot_data["cron_scheduler_task"] = start_cron_scheduler(app)


async def _post_shutdown(app: Application) -> None:
    """Cancel background jobs cleanly during Telegram application shutdown."""
    await stop_cron_scheduler(app.bot_data.get("cron_scheduler_task"))


def build_application(config: Config) -> Application:
    """Construct the Telegram Application with all handlers registered."""
    app = (
        ApplicationBuilder()
        .token(config.telegram.bot_token)
        .concurrent_updates(config.limits.telegram_concurrent_updates)
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )

    # Stash config on bot_data so handlers can reach it without imports.
    app.bot_data["config"] = config

    # --- Info commands ---
    app.add_handler(CommandHandler("help", group_command(cmd_handlers.cmd_help)))
    app.add_handler(CommandHandler("agents", group_command(cmd_handlers.cmd_agents)))
    app.add_handler(
        CommandHandler("workflows", group_command(cmd_handlers.cmd_workflows))
    )
    app.add_handler(CommandHandler("list", owner_command(cmd_handlers.cmd_list)))
    app.add_handler(
        CommandHandler("credits", owner_command(cmd_handlers.cmd_credits))
    )
    app.add_handler(
        MessageHandler(
            filters.Regex(r"^/calendar-week(?:@[A-Za-z0-9_]+)?(?:\s|$)"),
            owner_command(cmd_handlers.cmd_calendar_week),
        )
    )
    app.add_handler(
        CommandHandler("calendar", owner_command(cmd_handlers.cmd_calendar))
    )
    app.add_handler(
        CommandHandler("news_today", owner_command(cmd_handlers.cmd_news_today))
    )
    app.add_handler(
        MessageHandler(
            filters.Regex(r"^/news-today(?:@[A-Za-z0-9_]+)?(?:\s|$)"),
            owner_command(cmd_handlers.cmd_news_today),
        )
    )

    # --- Workflow lifecycle (Milestone 3) ---
    app.add_handler(CommandHandler("start", owner_command(cmd_handlers.cmd_start)))
    app.add_handler(CommandHandler("status", owner_command(cmd_handlers.cmd_status)))
    app.add_handler(CommandHandler("cancel", owner_command(cmd_handlers.cmd_cancel)))
    app.add_handler(CommandHandler("resume", owner_command(cmd_handlers.cmd_resume)))

    # --- Stubs landing in Milestone 4 (resilience) ---
    for name in ("redo", "reset", "skip"):
        app.add_handler(CommandHandler(name, owner_command(cmd_handlers.cmd_not_yet)))

    # --- Catch-all for non-command messages ---
    # Restrict to text-only so we don't trip on photos/stickers/etc.
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, on_message)
    )

    log.info(
        "application_built",
        handlers=len(app.handlers[0]),
        concurrent_updates=config.limits.telegram_concurrent_updates,
    )
    return app


def run(config: Config) -> None:
    """Run the bot via long polling. Blocks until interrupted."""
    app = build_application(config)
    log.info("bot_starting", group_chat_id=config.telegram.group_chat_id)
    app.run_polling(allowed_updates=Update.ALL_TYPES)
