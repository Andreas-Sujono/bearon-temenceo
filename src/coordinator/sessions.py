"""Session creation helper used by both `/start` and workflow-trigger flows.

Pulled out so command handlers and message handlers don't duplicate the
"create row, generate id, kick off background task" boilerplate.
"""
from __future__ import annotations

import asyncio

from telegram import Bot
from telegram.constants import ParseMode

from src.config import Config
from src.coordinator.formatter import h
from src.coordinator.telegram_topics import telegram_context, thread_kwargs
from src.coordinator.workflow_engine import run_session_from
from src.database import repository as repo
from src.database.models import Session
from src.utils.logger import get_logger
from src.utils.slug import make_session_id

log = get_logger(__name__)


class SessionLimitError(Exception):
    """Raised when too many sessions are already active."""


async def start_workflow_session(
    *,
    workflow_id: str,
    title: str,
    created_by: str | None,
    bot: Bot,
    chat_id: int | str,
    config: Config,
    message_thread_id: int | None = None,
) -> Session:
    """Create a session row and kick off step execution in a background task.

    Returns the persisted Session immediately; the workflow runs asynchronously
    and posts updates to `chat_id`.
    """
    # Validate workflow exists.
    workflow = await repo.get_workflow(workflow_id)
    if workflow is None:
        raise KeyError(f"unknown workflow {workflow_id!r}")

    # Soft cap — fail loudly if we're already overloaded.
    active = await repo.count_active_sessions()
    if active >= config.limits.max_active_sessions:
        raise SessionLimitError(
            f"already {active} active sessions (limit "
            f"{config.limits.max_active_sessions})"
        )

    session_id = make_session_id(title)
    session = await repo.create_session(
        session_id=session_id,
        workflow_id=workflow_id,
        title=title,
        created_by=created_by,
        context=telegram_context(message_thread_id),
    )

    first_step_id = workflow.steps[0].get("step_id") if workflow.steps else None
    if first_step_id is None:
        raise ValueError(f"workflow {workflow_id!r} has no steps")

    await bot.send_message(
        chat_id=chat_id,
        **thread_kwargs(message_thread_id),
        text=(
            f"🚀 Started session <code>#{h(session.id)}</code> — "
            f"<b>{h(title)}</b>\n"
            f"workflow: <code>{h(workflow_id)}</code>"
        ),
        parse_mode=ParseMode.HTML,
    )

    # Fire-and-forget the run loop. Errors inside are caught by run_session_from.
    asyncio.create_task(
        run_session_from(
            session.id,
            first_step_id,
            bot=bot,
            chat_id=chat_id,
            message_thread_id=message_thread_id,
            config=config,
        ),
        name=f"workflow:{session.id}",
    )

    return session


def find_workflow_for_agent(config: Config, agent_id: str) -> str | None:
    """Pick a workflow whose first step uses the given agent.

    Used when a user does `@Atlas plan a feature ...` — we infer the workflow
    from the agent they tagged. Returns the first match, or None.
    """
    for wf in config.workflows:
        if wf.steps and wf.steps[0].agent_id == agent_id:
            return wf.id
    return None
