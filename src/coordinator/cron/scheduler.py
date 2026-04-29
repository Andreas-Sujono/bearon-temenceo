"""In-process scheduler for automatic Telegram command triggers."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from telegram.constants import ParseMode
from telegram.ext import Application

from src.config import Config
from src.coordinator import commands
from src.coordinator.cron.config import CRON_COMMANDS, CronCommand
from src.coordinator.telegram_topics import thread_kwargs
from src.utils.logger import get_logger

log = get_logger(__name__)

CommandOutput = str | list[str]
CommandRenderer = Callable[[Config], Awaitable[CommandOutput]]

COMMAND_RENDERERS: dict[str, CommandRenderer] = {
    "calendar": commands.render_calendar_command,
    "calendar-week": commands.render_calendar_week_command,
    "news-today": commands.render_news_today_command,
    "news_today": commands.render_news_today_command,
}


def start_cron_scheduler(app: Application) -> asyncio.Task[None] | None:
    enabled = tuple(job for job in CRON_COMMANDS if job.enabled)
    if not enabled:
        log.info("cron_scheduler_disabled")
        return None

    task = asyncio.create_task(
        _scheduler_loop(app, enabled),
        name="telegram-cron-scheduler",
    )
    log.info("cron_scheduler_started", jobs=len(enabled))
    return task


async def stop_cron_scheduler(task: asyncio.Task[None] | None) -> None:
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


async def _scheduler_loop(
    app: Application,
    jobs: tuple[CronCommand, ...],
) -> None:
    while True:
        now_utc = datetime.now(ZoneInfo("UTC"))
        scheduled = tuple((job, _next_run_at(job, now_utc)) for job in jobs)
        next_run = min(run_at for _, run_at in scheduled)
        due_jobs = tuple(job for job, run_at in scheduled if run_at == next_run)
        await asyncio.sleep(max(0.0, (next_run - now_utc).total_seconds()))

        for job in due_jobs:
            asyncio.create_task(
                _run_job(app, job),
                name=f"telegram-cron:{job.name}",
            )


async def _run_job(app: Application, job: CronCommand) -> None:
    renderer = COMMAND_RENDERERS.get(job.command)
    if renderer is None:
        log.warning(
            "cron_unknown_command",
            job=job.name,
            command=job.command,
        )
        return

    config: Config = app.bot_data["config"]
    chat_id = job.chat_id if job.chat_id is not None else config.telegram.group_chat_id
    try:
        output = await renderer(config)
        messages = output if isinstance(output, list) else [output]
        for text in messages:
            await app.bot.send_message(
                chat_id=chat_id,
                **thread_kwargs(job.message_thread_id),
                text=text,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
        log.info(
            "cron_job_sent",
            job=job.name,
            command=job.command,
            chat_id=chat_id,
            message_thread_id=job.message_thread_id,
            messages=len(messages),
        )
    except Exception as exc:
        log.exception(
            "cron_job_failed",
            job=job.name,
            command=job.command,
            error=str(exc),
        )


def _next_run_at(job: CronCommand, now_utc: datetime) -> datetime:
    try:
        tz = ZoneInfo(job.timezone)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(
            f"cron job {job.name!r} has unknown timezone {job.timezone!r}"
        ) from exc

    now_local = now_utc.astimezone(tz)
    target_local = datetime.combine(
        now_local.date(),
        time(hour=job.hour, minute=job.minute),
        tzinfo=tz,
    )
    if target_local <= now_local:
        target_local += timedelta(days=1)
    return target_local.astimezone(ZoneInfo("UTC"))
