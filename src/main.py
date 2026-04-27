"""AgentDoggie entry point.

Loads config, configures logging, then hands off to the Telegram bot.
DB engine init and seeding happen inside PTB's own event loop via the
`post_init` hook (see `src/coordinator/bot.py`).

Run via:
    python -m src.main         # local
    docker compose up          # production-style
"""
from __future__ import annotations

from src.config import load_config
from src.coordinator.bot import run as run_bot
from src.utils.logger import configure_logging, get_logger

log = get_logger(__name__)


def main() -> None:
    configure_logging()
    log.info("agentdoggie_starting")

    config = load_config()
    # run_bot blocks; bootstrap (engine init + seed) runs inside PTB's loop
    # via the post_init hook registered in build_application.
    run_bot(config)


if __name__ == "__main__":
    main()
