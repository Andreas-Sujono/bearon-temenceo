"""Help command."""
from __future__ import annotations

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from src.config import Config
from src.coordinator.branding import find_config_agent_by_id, public_mention
from src.coordinator.formatter import h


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
  <code>/calendar</code> — today's Notion calendar schedule
  <code>/calendar-week</code> — next 7 days of Notion calendar events
  <code>/news_today</code> or <code>/news-today</code> — today's news digest
  <code>/help</code> — this message
"""


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    config: Config = context.application.bot_data["config"]
    await update.message.reply_text(_help_text(config), parse_mode=ParseMode.HTML)
