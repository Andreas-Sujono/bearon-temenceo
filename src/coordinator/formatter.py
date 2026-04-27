"""Telegram message formatting.

Centralises every multi-line block we send so the styling stays consistent
and we can later swap to MarkdownV2 / HTML modes from one place.
"""
from __future__ import annotations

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
        parts.append(f"[{label}]({a['url']})")
    return " │ ".join(parts)


def format_adhoc_response(agent: Agent, response: AgentResponse) -> str:
    """Format a one-off Q&A reply (no session context)."""
    body = truncate(response.text)
    artifacts = format_artifacts(response)
    artifacts_line = f"\n{artifacts}\n" if artifacts else ""

    return (
        f"{agent.emoji} *{agent.name}* ({agent.role})\n"
        f"{DIVIDER}\n"
        f"{body}\n"
        f"{artifacts_line}"
        f"{DIVIDER}"
    )


def format_agent_thinking(agent: Agent, what: str) -> str:
    return f"{agent.emoji} {agent.name} is working on '{what}'..."


def format_agent_error(agent: Agent, error: str) -> str:
    return f"❌ {agent.emoji} {agent.name} hit an error: `{error}`"


# ---------------------------------------------------------------------------
# Workflow step / session formatters (Milestone 3)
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
    """The structured per-step message posted after an agent completes.

    Mirrors the layout described in PRD section 4 / 15.
    """
    body = truncate(response.text)
    artifacts = format_artifacts(response)
    artifacts_line = f"\n{artifacts}\n" if artifacts else ""

    if next_step_id and next_agent is not None:
        footer = (
            f"📍 Next: {next_agent.emoji} {next_agent.name} "
            f"(`{next_step_id}`)"
        )
    elif next_step_id:
        footer = f"📍 Next step: `{next_step_id}`"
    else:
        footer = "📍 Final step."

    return (
        f"{agent.emoji} *{agent.name}* ({agent.role}) — Session `#{session.id}`\n"
        f"Step: `{step_id}`\n"
        f"{DIVIDER}\n"
        f"{body}\n"
        f"{artifacts_line}"
        f"{DIVIDER}\n"
        f"{footer}\n"
        f"`/status {session.id}` │ `/cancel {session.id}`"
    )


def format_session_complete(session: Session) -> str:
    return (
        f"✅ Session `#{session.id}` — *{session.title}* — complete.\n"
        f"Use `/status {session.id}` to review."
    )


def format_waiting_approval(session: Session, next_step_id: str) -> str:
    return (
        f"⏸️ Awaiting your approval for the next step: `{next_step_id}`.\n"
        f"Reply *approve* to continue, or *reject* to cancel session "
        f"`#{session.id}`."
    )


def format_session_status(
    session: Session, steps: list[SessionStep]
) -> str:
    """Multi-line `/status` output for a single session."""
    lines = [
        f"*Session `#{session.id}`* — {session.title}",
        f"  workflow: `{session.workflow_id or '—'}`  status: `{session.status}`",
        f"  current step: `{session.current_step_id or '—'}`",
    ]
    if not steps:
        lines.append("\n_no steps recorded yet_")
        return "\n".join(lines)

    lines.append("\n*Steps:*")
    for s in steps:
        marker = {
            "completed": "✅",
            "in_progress": "⏳",
            "pending": "·",
            "failed": "❌",
            "skipped": "⏭️",
            "redo": "🔄",
        }.get(s.status, "·")
        agent = s.agent_id or "?"
        lines.append(f"  {marker} `{s.step_id}` ({agent}) — {s.status}")
        if s.status == "failed" and s.error_message:
            lines.append(f"     ↳ _{s.error_message[:200]}_")
    return "\n".join(lines)
