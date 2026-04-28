"""Telegram message formatting (HTML parse mode).

We use Telegram's HTML parse mode rather than legacy Markdown because
arbitrary user-supplied strings (model names, agent ids like `google_docs`,
session slugs) routinely contain `_` and `*` which break Markdown's entity
parser ("Can't parse entities" → 400 BadRequest).

HTML mode only requires escaping `&`, `<`, `>` — handled by `h()`.
Tags supported by Telegram (subset we use):
    <b>, <i>, <code>, <pre>, <a href="...">, <s>, <u>
"""
from __future__ import annotations

import html

from src.agents.worker import AgentResponse
from src.database.models import Agent, Session, SessionStep

DIVIDER = "━━━━━━━━━━━━━━━━━━━━━━━"

ARTIFACT_LABELS = {
    "notion": "📝 Notion",
    "github_pr": "🔀 GitHub PR",
    "github": "🔀 GitHub",
    "gdocs": "📄 Google Doc",
    "google_docs": "📄 Google Doc",
}


def h(text: object) -> str:
    """Escape any user/config-supplied value for safe inclusion in HTML output."""
    return html.escape(str(text), quote=False)


def truncate(text: str, limit: int = 3500) -> str:
    """Trim long agent output to fit in a single Telegram message."""
    if len(text) <= limit:
        return text
    return text[:limit] + "\n\n... [truncated]"


def format_artifacts(response: AgentResponse) -> str:
    if not response.artifacts:
        return ""
    parts = []
    for a in response.artifacts:
        label = ARTIFACT_LABELS.get(a["type"], f"🔗 {a['type']}")
        # Artifact URLs are parsed through an HTTPS/domain allowlist first.
        parts.append(f'<a href="{h(a["url"])}">{h(label)}</a>')
    return " │ ".join(parts)


def format_adhoc_response(agent: Agent, response: AgentResponse) -> str:
    """Format a one-off Q&A reply (no session context).

    The agent's response body comes from the LLM and may contain `<` or `>`
    incidentally, so we escape it.
    """
    body = h(truncate(response.text))
    artifacts = format_artifacts(response)
    artifacts_line = f"\n{artifacts}\n" if artifacts else ""

    return (
        f"{agent.emoji} <b>{h(agent.name)}</b> ({h(agent.role)})\n"
        f"{DIVIDER}\n"
        f"{body}\n"
        f"{artifacts_line}"
        f"{DIVIDER}"
    )


def format_agent_thinking(agent: Agent, what: str) -> str:
    return f"{agent.emoji} {h(agent.name)} is working on '{h(what)}'..."


def format_agent_heartbeat(
    agent: Agent,
    what: str,
    elapsed_seconds: int,
    *,
    runtime_label: str = "agent",
) -> str:
    elapsed_minutes = max(1, elapsed_seconds // 60)
    return (
        f"⏳ {agent.emoji} {h(agent.name)} is still working on "
        f"'{h(what)}' ({elapsed_minutes} min elapsed). "
        f"The {h(runtime_label)} is still processing; I will post the result "
        "here when it finishes."
    )


def format_agent_error(agent: Agent, error: str) -> str:
    return (
        f"❌ {agent.emoji} {h(agent.name)} hit an error: "
        f"<code>{h(error)}</code>"
    )


# ---------------------------------------------------------------------------
# Workflow step / session formatters
# ---------------------------------------------------------------------------


def format_step_response(
    *,
    agent: Agent,
    session: Session,
    step_id: str,
    response: AgentResponse,
    next_step_id: str | None,
    next_agent: Agent | None,
) -> str:
    """The structured per-step message posted after an agent completes."""
    body = h(truncate(response.text))
    artifacts = format_artifacts(response)
    artifacts_line = f"\n{artifacts}\n" if artifacts else ""

    if next_step_id and next_agent is not None:
        footer = (
            f"📍 Next: {next_agent.emoji} {h(next_agent.name)} "
            f"(<code>{h(next_step_id)}</code>)"
        )
    elif next_step_id:
        footer = f"📍 Next step: <code>{h(next_step_id)}</code>"
    else:
        footer = "📍 Final step."

    return (
        f"{agent.emoji} <b>{h(agent.name)}</b> ({h(agent.role)}) — "
        f"Session <code>#{h(session.id)}</code>\n"
        f"Step: <code>{h(step_id)}</code>\n"
        f"{DIVIDER}\n"
        f"{body}\n"
        f"{artifacts_line}"
        f"{DIVIDER}\n"
        f"{footer}\n"
        f"<code>/status {h(session.id)}</code> │ "
        f"<code>/cancel {h(session.id)}</code>"
    )


def format_session_complete(session: Session) -> str:
    return (
        f"✅ Session <code>#{h(session.id)}</code> — "
        f"<b>{h(session.title)}</b> — complete.\n"
        f"Use <code>/status {h(session.id)}</code> to review."
    )


def format_waiting_approval(session: Session, next_step_id: str) -> str:
    return (
        f"⏸️ Awaiting your approval for the next step: "
        f"<code>{h(next_step_id)}</code>.\n"
        f"Reply <b>approve</b> to continue, or <b>reject</b> to cancel "
        f"session <code>#{h(session.id)}</code>."
    )


def format_session_status(
    session: Session, steps: list[SessionStep]
) -> str:
    """Multi-line `/status` output for a single session."""
    lines = [
        f"<b>Session <code>#{h(session.id)}</code></b> — {h(session.title)}",
        (
            f"  workflow: <code>{h(session.workflow_id or '—')}</code>  "
            f"status: <code>{h(session.status)}</code>"
        ),
        f"  current step: <code>{h(session.current_step_id or '—')}</code>",
    ]
    if not steps:
        lines.append("\n<i>no steps recorded yet</i>")
        return "\n".join(lines)

    lines.append("\n<b>Steps:</b>")
    for s in steps:
        marker = {
            "completed": "✅",
            "in_progress": "⏳",
            "pending": "·",
            "failed": "❌",
            "skipped": "⏭️",
            "redo": "🔄",
        }.get(s.status, "·")
        agent_id = s.agent_id or "?"
        lines.append(
            f"  {marker} <code>{h(s.step_id)}</code> "
            f"({h(agent_id)}) — {h(s.status)}"
        )
        if s.status == "failed" and s.error_message:
            lines.append(f"     ↳ <i>{h(s.error_message[:200])}</i>")
    return "\n".join(lines)
