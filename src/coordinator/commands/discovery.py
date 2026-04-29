"""Read-only discovery/account commands."""
from __future__ import annotations

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from src.config import Config
from src.coordinator.branding import find_config_agent_by_id, public_mention
from src.coordinator.formatter import h
from src.coordinator.openrouter import (
    OpenRouterCreditError,
    OpenRouterCredits,
    get_openrouter_credits,
)
from src.database.repository import list_agents, list_workflows


async def cmd_agents(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    config: Config = context.application.bot_data["config"]
    agents = await list_agents()
    if not agents:
        await update.message.reply_text("No agents configured.")
        return

    lines = ["<b>Configured agents:</b>", ""]
    for agent in agents:
        agent_cfg = find_config_agent_by_id(config, agent.id)
        mention = (
            public_mention(agent_cfg) if agent_cfg is not None else f"@{agent.name}"
        )
        lines.append(
            f"{agent.emoji} <b>{h(agent.name)}</b> — {h(agent.role)}  "
            f"<code>{h(mention)}</code>"
        )
        if not config.branding.show_internal_agent_details:
            continue
        if agent.mcp_access:
            mcp = f"<i>(mcp: {h(', '.join(agent.mcp_access))})</i>"
        else:
            mcp = "<i>(no mcp)</i>"
        lines.append(f"   id: <code>{h(agent.id)}</code>")
        lines.append(f"   model: <code>{h(agent.model)}</code>  {mcp}")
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
    for workflow in workflows:
        steps = workflow.steps or []
        chain = " → ".join(h(step.get("step_id", "?")) for step in steps)
        lines.append(
            f"• <code>{h(workflow.id)}</code> — <b>{h(workflow.name)}</b>"
        )
        if workflow.description:
            lines.append(f"   <i>{h(workflow.description)}</i>")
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
