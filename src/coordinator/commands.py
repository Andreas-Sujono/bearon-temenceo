"""Telegram command handlers.

Milestone 2 covers read-only/info commands: /help, /agents, /workflows, /list.
Workflow lifecycle commands (/start, /redo, /skip, etc.) come in Milestone 3.

All replies use Telegram HTML parse mode — see formatter.py for rationale.
User/config-supplied strings are escaped via `h()` to keep `<`, `>`, `&`
inert.
"""
from __future__ import annotations

import asyncio

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from src.config import Config
from src.coordinator.branding import (
    find_config_agent_by_id,
    public_mention,
)
from src.coordinator.formatter import format_session_status, h
from src.coordinator.openrouter import (
    OpenRouterCreditError,
    OpenRouterCredits,
    get_openrouter_credits,
)
from src.coordinator.sessions import SessionLimitError, start_workflow_session
from src.coordinator.workflow_engine import run_session_from
from src.database import repository as repo
from src.database.models import SessionStatus
from src.database.repository import (
    list_agents,
    list_sessions,
    list_workflows,
)


def _mention(config: Config, agent_id: str, fallback: str) -> str:
    agent = find_config_agent_by_id(config, agent_id)
    return public_mention(agent) if agent is not None else fallback


def _help_text(config: Config) -> str:
    pm = h(_mention(config, "pm", "@Atlas"))
    engineer = h(_mention(config, "engineer", "@Forge"))
    return f"""\
<b>AgentDoggie</b> — multi-agent workflow orchestrator.

<b>Talk to an agent</b> (no session created)
  <code>{pm} what's the status of dark mode?</code>
  <code>{engineer} estimate effort for SSO</code>
  <code>{pm} re:#dark-mode-42 what were the metrics?</code>

<b>Start a workflow</b> (creates a session)
  <code>{pm} plan a feature: dark mode for mobile</code>
  <code>/start feature_pipeline dark-mode</code>

<b>Inspect &amp; control sessions</b>
  <code>/list</code> — all sessions
  <code>/list active</code> — only active
  <code>/status &lt;session_id&gt;</code> — details
  <code>/resume &lt;session_id&gt;</code> — resume paused/crashed
  <code>/redo &lt;session_id&gt; [step]</code> — redo step
  <code>/reset &lt;session_id&gt;</code> — restart from step 1
  <code>/skip &lt;session_id&gt;</code> — skip current step
  <code>/cancel &lt;session_id&gt;</code> — abort

<b>Discovery</b>
  <code>/agents</code> — list agents
  <code>/workflows</code> — list workflow templates
  <code>/credits</code> — OpenRouter credit balance
  <code>/help</code> — this message
"""


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    config: Config = context.application.bot_data["config"]
    await update.message.reply_text(_help_text(config), parse_mode=ParseMode.HTML)


async def cmd_agents(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    config: Config = context.application.bot_data["config"]
    agents = await list_agents()
    if not agents:
        await update.message.reply_text("No agents configured.")
        return

    lines = ["<b>Configured agents:</b>", ""]
    for a in agents:
        agent_cfg = find_config_agent_by_id(config, a.id)
        mention = public_mention(agent_cfg) if agent_cfg is not None else f"@{a.name}"
        lines.append(
            f"{a.emoji} <b>{h(a.name)}</b> — {h(a.role)}  "
            f"<code>{h(mention)}</code>"
        )
        if not config.branding.show_internal_agent_details:
            continue
        if a.mcp_access:
            mcp = f"<i>(mcp: {h(', '.join(a.mcp_access))})</i>"
        else:
            mcp = "<i>(no mcp)</i>"
        lines.append(f"   id: <code>{h(a.id)}</code>")
        lines.append(f"   model: <code>{h(a.model)}</code>  {mcp}")
    await update.message.reply_text(
        "\n".join(lines), parse_mode=ParseMode.HTML
    )


async def cmd_workflows(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    workflows = await list_workflows()
    if not workflows:
        await update.message.reply_text("No workflows configured.")
        return

    lines = ["<b>Available workflows:</b>", ""]
    for w in workflows:
        steps = w.steps or []
        chain = " → ".join(h(s.get("step_id", "?")) for s in steps)
        lines.append(
            f"• <code>{h(w.id)}</code> — <b>{h(w.name)}</b>"
        )
        if w.description:
            lines.append(f"   <i>{h(w.description)}</i>")
        lines.append(f"   steps: {chain}")
    await update.message.reply_text(
        "\n".join(lines), parse_mode=ParseMode.HTML
    )


async def cmd_credits(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """`/credits` — show remaining OpenRouter credits."""
    if update.message is None:
        return

    config: Config = context.application.bot_data["config"]
    api_key = config.openrouter.management_key or config.openrouter.api_key
    try:
        credits = await get_openrouter_credits(api_key)
    except OpenRouterCreditError as exc:
        await update.message.reply_text(
            f"⚠️ Could not fetch OpenRouter credits: <code>{h(exc)}</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    await update.message.reply_text(
        _format_openrouter_credits(credits),
        parse_mode=ParseMode.HTML,
    )


def _format_openrouter_credits(credits: OpenRouterCredits) -> str:
    return (
        "<b>OpenRouter Credits</b>\n"
        f"Remaining: <code>{credits.remaining:.2f}</code>\n"
        f"Purchased: <code>{credits.total_credits:.2f}</code>\n"
        f"Used: <code>{credits.total_usage:.2f}</code>"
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
    for s in sessions:
        step = s.current_step_id or "—"
        lines.append(
            f"• <code>#{h(s.id)}</code> — <b>{h(s.title)}</b>\n"
            f"   status: <code>{h(s.status)}</code>  "
            f"step: <code>{h(step)}</code>  "
            f"workflow: <code>{h(s.workflow_id or '—')}</code>"
        )
    await update.message.reply_text(
        "\n".join(lines), parse_mode=ParseMode.HTML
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
        f"<code>{h(cmd)}</code> is wired up in Milestone 4. "
        f"Use <code>/help</code> to see what's available now.",
        parse_mode=ParseMode.HTML,
    )
