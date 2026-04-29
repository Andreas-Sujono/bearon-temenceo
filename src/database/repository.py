"""DB query helpers used by the coordinator.

Thin layer over SQLAlchemy that returns plain ORM objects. Each function opens
its own session via `session_scope()` so callers don't have to manage
transactions for simple reads.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Sequence

from sqlalchemy import select, update

from src.database.engine import session_scope
from src.database.models import (
    Agent,
    MessageRole,
    Session,
    SessionMessage,
    SessionStatus,
    SessionStep,
    StepStatus,
    WorkflowTemplate,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Agents
# ---------------------------------------------------------------------------


async def list_agents() -> Sequence[Agent]:
    async with session_scope() as s:
        return (await s.execute(select(Agent).order_by(Agent.id))).scalars().all()


async def get_agent(agent_id: str) -> Agent | None:
    async with session_scope() as s:
        return await s.get(Agent, agent_id)


async def find_agent_by_tag(tag: str) -> Agent | None:
    """Match an @-mention against agent id or display name (case-insensitive)."""
    tag_lc = tag.lower().lstrip("@")
    async with session_scope() as s:
        agents = (await s.execute(select(Agent))).scalars().all()
    for a in agents:
        if a.id.lower() == tag_lc or a.name.lower() == tag_lc:
            return a
    return None


# ---------------------------------------------------------------------------
# Workflow templates
# ---------------------------------------------------------------------------


async def list_workflows() -> Sequence[WorkflowTemplate]:
    async with session_scope() as s:
        return (
            (await s.execute(select(WorkflowTemplate).order_by(WorkflowTemplate.id)))
            .scalars()
            .all()
        )


async def get_workflow(workflow_id: str) -> WorkflowTemplate | None:
    async with session_scope() as s:
        return await s.get(WorkflowTemplate, workflow_id)


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


async def list_sessions(
    *, status_filter: str | None = None, limit: int = 50
) -> Sequence[Session]:
    async with session_scope() as s:
        stmt = select(Session).order_by(Session.updated_at.desc()).limit(limit)
        if status_filter:
            stmt = stmt.where(Session.status == status_filter)
        return (await s.execute(stmt)).scalars().all()


async def get_session(session_id: str) -> Session | None:
    async with session_scope() as s:
        return await s.get(Session, session_id)


async def get_session_with_steps(
    session_id: str,
) -> tuple[Session | None, list[SessionStep]]:
    """Return the session plus its step records (oldest first)."""
    async with session_scope() as s:
        session = await s.get(Session, session_id)
        if session is None:
            return None, []
        steps = (
            (
                await s.execute(
                    select(SessionStep)
                    .where(SessionStep.session_id == session_id)
                    .order_by(SessionStep.id)
                )
            )
            .scalars()
            .all()
        )
        return session, list(steps)


async def count_active_sessions() -> int:
    async with session_scope() as s:
        result = await s.execute(
            select(Session).where(
                Session.status.in_(
                    [SessionStatus.ACTIVE, SessionStatus.AWAITING_APPROVAL]
                )
            )
        )
        return len(result.scalars().all())


async def pause_interrupted_active_sessions() -> int:
    """Pause sessions that were active when the coordinator last stopped.

    Background asyncio tasks do not survive process restarts. Keeping these
    rows as active would make them look alive even though no worker is running.
    """
    async with session_scope() as s:
        result = await s.execute(
            update(Session)
            .where(Session.status == SessionStatus.ACTIVE)
            .values(status=SessionStatus.PAUSED, updated_at=_utcnow())
        )
        return result.rowcount or 0


def _session_message_thread_id(session: Session) -> int | None:
    telegram = (session.context or {}).get("_telegram")
    if not isinstance(telegram, dict):
        return None
    value = telegram.get("message_thread_id")
    return value if isinstance(value, int) else None


async def get_awaiting_approval_for_user(
    user_id: str, message_thread_id: int | None = None
) -> Session | None:
    """The session this user owns that's awaiting approval in this topic, if any."""
    async with session_scope() as s:
        stmt = (
            select(Session)
            .where(
                Session.created_by == user_id,
                Session.status == SessionStatus.AWAITING_APPROVAL,
            )
            .order_by(Session.updated_at.desc())
            .limit(25)
        )
        sessions = list((await s.execute(stmt)).scalars().all())

        if message_thread_id is not None:
            for session in sessions:
                if _session_message_thread_id(session) == message_thread_id:
                    return session
            return sessions[0] if len(sessions) == 1 else None

        unthreaded = [
            session
            for session in sessions
            if _session_message_thread_id(session) is None
        ]
        if unthreaded:
            return unthreaded[0]
        return sessions[0] if len(sessions) == 1 else None


# ---------------------------------------------------------------------------
# Session mutations
# ---------------------------------------------------------------------------


async def create_session(
    *,
    session_id: str,
    workflow_id: str,
    title: str,
    created_by: str | None,
    context: dict[str, Any] | None = None,
) -> Session:
    async with session_scope() as s:
        session = Session(
            id=session_id,
            workflow_id=workflow_id,
            title=title,
            status=SessionStatus.ACTIVE,
            created_by=created_by,
            context=context or {},
        )
        s.add(session)
        await s.flush()
        # Detach so the returned object is usable after the session closes.
        await s.refresh(session)
        s.expunge(session)
        return session


async def update_session_status(session_id: str, status: str) -> None:
    async with session_scope() as s:
        await s.execute(
            update(Session)
            .where(Session.id == session_id)
            .values(status=status, updated_at=_utcnow())
        )


async def update_session_current_step(session_id: str, step_id: str) -> None:
    async with session_scope() as s:
        await s.execute(
            update(Session)
            .where(Session.id == session_id)
            .values(current_step_id=step_id, updated_at=_utcnow())
        )


async def update_session_context(
    session_id: str, context: dict[str, Any]
) -> None:
    async with session_scope() as s:
        await s.execute(
            update(Session)
            .where(Session.id == session_id)
            .values(context=context, updated_at=_utcnow())
        )


# ---------------------------------------------------------------------------
# Step mutations
# ---------------------------------------------------------------------------


async def get_or_create_step(
    *,
    session_id: str,
    step_id: str,
    agent_id: str,
) -> SessionStep:
    """Return the existing pending/in_progress step record, or create one."""
    async with session_scope() as s:
        stmt = (
            select(SessionStep)
            .where(
                SessionStep.session_id == session_id,
                SessionStep.step_id == step_id,
            )
            .order_by(SessionStep.id.desc())
            .limit(1)
        )
        existing = (await s.execute(stmt)).scalar_one_or_none()
        if existing is not None and existing.status not in (
            StepStatus.COMPLETED,
            StepStatus.SKIPPED,
        ):
            s.expunge(existing)
            return existing

        step = SessionStep(
            session_id=session_id,
            step_id=step_id,
            agent_id=agent_id,
            status=StepStatus.PENDING,
            attempt=1,
        )
        s.add(step)
        await s.flush()
        await s.refresh(step)
        s.expunge(step)
        return step


async def mark_step_in_progress(step_pk: int) -> None:
    async with session_scope() as s:
        await s.execute(
            update(SessionStep)
            .where(SessionStep.id == step_pk)
            .values(status=StepStatus.IN_PROGRESS, started_at=_utcnow())
        )


async def mark_step_completed(
    step_pk: int,
    *,
    output_response: str,
    output_artifacts: list[dict[str, Any]],
) -> None:
    async with session_scope() as s:
        await s.execute(
            update(SessionStep)
            .where(SessionStep.id == step_pk)
            .values(
                status=StepStatus.COMPLETED,
                output_response=output_response,
                output_artifacts=output_artifacts,
                completed_at=_utcnow(),
            )
        )


async def mark_step_failed(step_pk: int, error_message: str) -> None:
    async with session_scope() as s:
        await s.execute(
            update(SessionStep)
            .where(SessionStep.id == step_pk)
            .values(
                status=StepStatus.FAILED,
                error_message=error_message,
                completed_at=_utcnow(),
            )
        )


# ---------------------------------------------------------------------------
# Conversation log
# ---------------------------------------------------------------------------


async def insert_session_message(
    *,
    session_id: str,
    step_id: str | None,
    agent_id: str | None,
    role: str,
    content: str,
    telegram_message_id: int | None = None,
) -> None:
    async with session_scope() as s:
        s.add(
            SessionMessage(
                session_id=session_id,
                step_id=step_id,
                agent_id=agent_id,
                role=role,
                content=content,
                telegram_message_id=telegram_message_id,
            )
        )


async def get_completed_steps(session_id: str) -> list[SessionStep]:
    """Return completed steps for a session in execution order."""
    async with session_scope() as s:
        stmt = (
            select(SessionStep)
            .where(
                SessionStep.session_id == session_id,
                SessionStep.status == StepStatus.COMPLETED,
            )
            .order_by(SessionStep.id)
        )
        return list((await s.execute(stmt)).scalars().all())
