"""Heartbeat helper for long-running Telegram-visible work."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import TypeVar

from src.utils.logger import get_logger

log = get_logger(__name__)

T = TypeVar("T")


async def run_with_heartbeat(
    work: Awaitable[T],
    *,
    interval_seconds: int,
    on_tick: Callable[[int], Awaitable[None]],
) -> T:
    """Await `work` while periodically calling `on_tick(elapsed_seconds)`."""
    if interval_seconds <= 0:
        return await work

    work_task = asyncio.ensure_future(work)
    heartbeat_task = asyncio.create_task(
        _heartbeat_loop(
            work_task,
            interval_seconds=interval_seconds,
            on_tick=on_tick,
        ),
        name="telegram-heartbeat",
    )
    try:
        return await work_task
    finally:
        heartbeat_task.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat_task


async def _heartbeat_loop(
    work_task: asyncio.Future[T],
    *,
    interval_seconds: int,
    on_tick: Callable[[int], Awaitable[None]],
) -> None:
    loop = asyncio.get_running_loop()
    started_at = loop.time()

    while True:
        await asyncio.sleep(interval_seconds)
        if work_task.done():
            return

        elapsed_seconds = int(loop.time() - started_at)
        try:
            await on_tick(elapsed_seconds)
        except Exception as exc:
            log.warning("heartbeat_tick_failed", error=str(exc))
