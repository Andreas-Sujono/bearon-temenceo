"""AgentDoggie entry point.

Loads config, configures logging, initialises the DB engine, seeds agents/
workflows from config.yaml (idempotent), then starts the Telegram bot.

Run via:
    python -m src.main         # local
    docker compose up          # production-style
"""
from __future__ import annotations

import asyncio

from src.config import load_config
from src.coordinator.bot import run as run_bot
from src.database.engine import init_engine
from src.database.seed import seed_agents, seed_workflows
from src.utils.logger import configure_logging, get_logger

log = get_logger(__name__)


async def _bootstrap() -> None:
    """Async startup: init engine + seed config-driven tables."""
    config = load_config()
    init_engine(config.database.url)
    await seed_agents(config)
    await seed_workflows(config)
    log.info(
        "bootstrap_complete",
        agents=len(config.agents),
        workflows=len(config.workflows),
    )


def main() -> None:
    configure_logging()
    log.info("agentdoggie_starting")

    # Run async bootstrap to completion before handing off to PTB's own loop.
    asyncio.run(_bootstrap())

    # python-telegram-bot manages its own event loop in run_polling.
    config = load_config()
    run_bot(config)


if __name__ == "__main__":
    main()
