"""Telegram command handlers.

Milestone 2 covers read-only/info commands: /help, /agents, /workflows, /list.
Workflow lifecycle commands (/start, /redo, /skip, etc.) come in Milestone 3.
"""
from __future__ import annotations

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from src.config import Config
from src.coordinator.formatter import format_session_status
from src.coordinator.sessions import SessionLimitError, start_workflow_session
from src.database import repository as repo
from src.database.models import SessionStatus
from src.database.repository import (
    list_agents,
    list_sessions,
    list_workflows,
)


HELP_TEXT = """\
*AgentDoggie* — multi-agent workflow orchestrator.

*Talk to an agent* (no session created)
  `@PM what's the status of dark mode?`
  `@Engineer estimate effort for SSO`
  `@PM re:#dark-mode-42 what were the metrics?`

*Start a workflow* (creates a session)
  `@PM plan a feature: dark mode for mobile`
  `/start feature_pipeline dark-mode`

*Inspect & control sessions*
  `/list` — all sessions
  `/list active` — only active
  `/status <session_id>` — details
  `/resume <session_id>` — resume paused/crashed
  `/redo <session_id> [step]` — redo step
  `/reset <session_id>` — restart from step 1
  `/skip <session_id>` — skip current step
  `/cancel <session_id>` — abort

*Discovery*
  `/agents` — list agents
  `/workflows` — list workflow templates
  `/help` — this message
"""


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    await update.message.reply_text(HELP_TEXT, parse_mode=ParseMode.MARKDOWN)


async def cmd_agents(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    agents = await list_agents()
    if not agents:
        await update.message.reply_text("No agents configured.")
        return

    lines = ["*Configured agents:*", ""]
    for a in agents:
        mcp = (
            f"_(mcp: {', '.join(a.mcp_access)})_"
            if a.mcp_access
            else "_(no mcp)_"
        )
        lines.append(f"{a.emoji} *{a.name}* — {a.role}  `{a.id}`")
        lines.append(f"   model: `{a.model}`  {mcp}")
    await update.message.reply_text(
        "\n".join(lines), parse_mode=ParseMode.MARKDOWN
    )


async def cmd_workflows(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    workflows = await list_workflows()
    if not workflows:
        await update.message.reply_text("No workflows configured.")
        return

    lines = ["*Available workflows:*", ""]
    for w in workflows:
        steps = w.steps or []
        chain = " → ".join(s.get("step_id", "?") for s in steps)
        lines.append(f"• `{w.id}` — *{w.name}*")
        if w.description:
            lines.append(f"   _{w.description}_")
        lines.append(f"   steps: {chain}")
    await update.message.reply_text(
        "\n".join(lines), parse_mode=ParseMode.MARKDOWN
    )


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
            f"Unknown status `{status_filter}`. Valid: {', '.join(sorted(valid))}",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    sessions = await list_sessions(status_filter=status_filter, limit=30)
    if not sessions:
        suffix = f" with status `{status_filter}`" if status_filter else ""
        await update.message.reply_text(
            f"No sessions{suffix}.", parse_mode=ParseMode.MARKDOWN
        )
        return

    header = (
        f"*Sessions* ({status_filter})"
        if status_filter
        else "*Sessions* (most recent)"
    )
    lines = [header, ""]
    for s in sessions:
        step = s.current_step_id or "—"
        lines.append(
            f"• `#{s.id}` — *{s.title}*\n"
            f"   status: `{s.status}`  step: `{step}`  workflow: `{s.workflow_id or '—'}`"
        )
    await update.message.reply_text(
        "\n".join(lines), parse_mode=ParseMode.MARKDOWN
    )


# ---------------------------------------------------------------------------
# Workflow lifecycle commands (Milestone 3)
# ---------------------------------------------------------------------------


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """`/start <workflow_id> <title...>` — kick off a new workflow session."""
    if update.message is None:
        return
    args = context.args or []
    if len(args) < 2:
        await update.message.reply_text(
            "Usage: `/start <workflow_id> <title>`\n"
            "Example: `/start feature_pipeline dark mode for mobile`\n"
            "See `/workflows` for available workflows.",
            parse_mode=ParseMode.MARKDOWN,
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
        )
    except KeyError:
        await update.message.reply_text(
            f"Unknown workflow `{workflow_id}`. See `/workflows`.",
            parse_mode=ParseMode.MARKDOWN,
        )
    except SessionLimitError as exc:
        await update.message.reply_text(
            f"⚠️ {exc}", parse_mode=ParseMode.MARKDOWN
        )


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """`/status <session_id>`"""
    if update.message is None:
        return
    args = context.args or []
    if not args:
        await update.message.reply_text(
            "Usage: `/status <session_id>`. Use `/list` to see sessions.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    session_id = args[0].lstrip("#")
    session, steps = await repo.get_session_with_steps(session_id)
    if session is None:
        await update.message.reply_text(
            f"No session `#{session_id}`.", parse_mode=ParseMode.MARKDOWN
        )
        return
    await update.message.reply_text(
        format_session_status(session, steps), parse_mode=ParseMode.MARKDOWN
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
            "Usage: `/cancel <session_id>`.", parse_mode=ParseMode.MARKDOWN
        )
        return

    session_id = args[0].lstrip("#")
    session = await repo.get_session(session_id)
    if session is None:
        await update.message.reply_text(
            f"No session `#{session_id}`.", parse_mode=ParseMode.MARKDOWN
        )
        return
    if session.status in (
        SessionStatus.COMPLETED,
        SessionStatus.CANCELLED,
        SessionStatus.FAILED,
    ):
        await update.message.reply_text(
            f"Session `#{session_id}` is already `{session.status}`.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    await repo.update_session_status(session_id, SessionStatus.CANCELLED)
    await update.message.reply_text(
        f"🛑 Cancelled session `#{session_id}`.",
        parse_mode=ParseMode.MARKDOWN,
    )


# ---------------------------------------------------------------------------
# Stubs for commands that arrive in Milestone 4.
# ---------------------------------------------------------------------------


async def cmd_not_yet(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    cmd = (
        update.message.text.split()[0]
        if update.message.text
        else "this command"
    )
    await update.message.reply_text(
        f"`{cmd}` is wired up in Milestone 4. "
        f"Use `/help` to see what's available now.",
        parse_mode=ParseMode.MARKDOWN,
    )
