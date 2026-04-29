"""Session lifecycle Telegram commands."""
from __future__ import annotations

import asyncio

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from src.config import Config
from src.coordinator.formatter import format_session_status, h
from src.coordinator.sessions import SessionLimitError, start_workflow_session
from src.coordinator.telegram_topics import (
    session_message_thread_id,
    update_message_thread_id,
)
from src.coordinator.workflow_engine import run_session_from
from src.database import repository as repo
from src.database.models import SessionStatus
from src.database.repository import list_sessions


async def cmd_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """`/list` or `/list active|paused|completed|...`"""
    if update.message is None:
        return

    args = context.args or []
    status_filter = args[0].lower() if args else None
    valid = {
        SessionStatus.ACTIVE,
        SessionStatus.PAUSED,
        SessionStatus.AWAITING_APPROVAL,
        SessionStatus.COMPLETED,
        SessionStatus.CANCELLED,
        SessionStatus.FAILED,
    }
    if status_filter and status_filter not in valid:
        await update.message.reply_text(
            f"Unknown status <code>{h(status_filter)}</code>. "
            f"Valid: {h(', '.join(sorted(valid)))}",
            parse_mode=ParseMode.HTML,
        )
        return

    sessions = await list_sessions(status_filter=status_filter, limit=30)
    if not sessions:
        suffix = (
            f" with status <code>{h(status_filter)}</code>"
            if status_filter
            else ""
        )
        await update.message.reply_text(
            f"No sessions{suffix}.", parse_mode=ParseMode.HTML
        )
        return

    header = (
        f"<b>Sessions</b> ({h(status_filter)})"
        if status_filter
        else "<b>Sessions</b> (most recent)"
    )
    lines = [header, ""]
    for session in sessions:
        step = session.current_step_id or "—"
        lines.append(
            f"• <code>#{h(session.id)}</code> — <b>{h(session.title)}</b>\n"
            f"   status: <code>{h(session.status)}</code>  "
            f"step: <code>{h(step)}</code>  "
            f"workflow: <code>{h(session.workflow_id or '—')}</code>"
        )
    await update.message.reply_text(
        "\n".join(lines), parse_mode=ParseMode.HTML
    )


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """`/start <workflow_id> <title...>` — kick off a new workflow session."""
    if update.message is None:
        return
    args = context.args or []
    if len(args) < 2:
        await update.message.reply_text(
            "Usage: <code>/start &lt;workflow_id&gt; &lt;title&gt;</code>\n"
            "Example: <code>/start feature_pipeline dark mode for mobile</code>\n"
            "See <code>/workflows</code> for available workflows.",
            parse_mode=ParseMode.HTML,
        )
        return

    workflow_id = args[0]
    title = " ".join(args[1:])
    config: Config = context.application.bot_data["config"]

    user_id = (
        str(update.effective_user.id) if update.effective_user else None
    )

    try:
        await start_workflow_session(
            workflow_id=workflow_id,
            title=title,
            created_by=user_id,
            bot=context.bot,
            chat_id=update.effective_chat.id,
            config=config,
            message_thread_id=update_message_thread_id(update),
        )
    except KeyError:
        await update.message.reply_text(
            f"Unknown workflow <code>{h(workflow_id)}</code>. "
            f"See <code>/workflows</code>.",
            parse_mode=ParseMode.HTML,
        )
    except SessionLimitError as exc:
        await update.message.reply_text(
            f"⚠️ {h(str(exc))}", parse_mode=ParseMode.HTML
        )


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """`/status <session_id>`"""
    if update.message is None:
        return
    args = context.args or []
    if not args:
        await update.message.reply_text(
            "Usage: <code>/status &lt;session_id&gt;</code>. "
            "Use <code>/list</code> to see sessions.",
            parse_mode=ParseMode.HTML,
        )
        return

    session_id = args[0].lstrip("#")
    session, steps = await repo.get_session_with_steps(session_id)
    if session is None:
        await update.message.reply_text(
            f"No session <code>#{h(session_id)}</code>.",
            parse_mode=ParseMode.HTML,
        )
        return
    await update.message.reply_text(
        format_session_status(session, steps), parse_mode=ParseMode.HTML
    )


async def cmd_resume(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """`/resume <session_id>` — restart a paused/interrupted workflow."""
    if update.message is None:
        return
    args = context.args or []
    if not args:
        await update.message.reply_text(
            "Usage: <code>/resume &lt;session_id&gt;</code>. "
            "Use <code>/list paused</code> to see resumable sessions.",
            parse_mode=ParseMode.HTML,
        )
        return

    session_id = args[0].lstrip("#")
    session = await repo.get_session(session_id)
    if session is None:
        await update.message.reply_text(
            f"No session <code>#{h(session_id)}</code>.",
            parse_mode=ParseMode.HTML,
        )
        return
    if session.status != SessionStatus.PAUSED:
        await update.message.reply_text(
            f"Session <code>#{h(session_id)}</code> is "
            f"<code>{h(session.status)}</code>, so there is nothing to resume.",
            parse_mode=ParseMode.HTML,
        )
        return
    if not session.current_step_id:
        await update.message.reply_text(
            f"Session <code>#{h(session_id)}</code> has no current step. "
            "Use <code>/status</code> to inspect it.",
            parse_mode=ParseMode.HTML,
        )
        return

    config: Config = context.application.bot_data["config"]
    await repo.update_session_status(session_id, SessionStatus.ACTIVE)
    await update.message.reply_text(
        f"▶️ Resuming session <code>#{h(session_id)}</code> at step "
        f"<code>{h(session.current_step_id)}</code>.",
        parse_mode=ParseMode.HTML,
    )
    asyncio.create_task(
        run_session_from(
            session.id,
            session.current_step_id,
            bot=context.bot,
            chat_id=update.effective_chat.id,
            config=config,
            message_thread_id=(
                session_message_thread_id(session) or update_message_thread_id(update)
            ),
        ),
        name=f"workflow:{session.id}",
    )


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """`/cancel <session_id>` — mark a session as cancelled.

    Note: any in-flight `asyncio.create_task` for the workflow keeps running
    until its current Nanobot subprocess returns; we just won't advance after.
    Hard-kill comes with the Redis lock work in Milestone 4.
    """
    if update.message is None:
        return
    args = context.args or []
    if not args:
        await update.message.reply_text(
            "Usage: <code>/cancel &lt;session_id&gt;</code>.",
            parse_mode=ParseMode.HTML,
        )
        return

    session_id = args[0].lstrip("#")
    session = await repo.get_session(session_id)
    if session is None:
        await update.message.reply_text(
            f"No session <code>#{h(session_id)}</code>.",
            parse_mode=ParseMode.HTML,
        )
        return
    if session.status in (
        SessionStatus.COMPLETED,
        SessionStatus.CANCELLED,
        SessionStatus.FAILED,
    ):
        await update.message.reply_text(
            f"Session <code>#{h(session_id)}</code> is already "
            f"<code>{h(session.status)}</code>.",
            parse_mode=ParseMode.HTML,
        )
        return

    await repo.update_session_status(session_id, SessionStatus.CANCELLED)
    await update.message.reply_text(
        f"🛑 Cancelled session <code>#{h(session_id)}</code>.",
        parse_mode=ParseMode.HTML,
    )


async def cmd_not_yet(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    cmd = (
        update.message.text.split()[0]
        if update.message.text
        else "this command"
    )
    await update.message.reply_text(
        f"<code>{h(cmd)}</code> is wired up in Milestone 4. "
        f"Use <code>/help</code> to see what's available now.",
        parse_mode=ParseMode.HTML,
    )
