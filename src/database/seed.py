"""Seed agents and workflow templates from config.yaml.

Run after migrations on every coordinator startup. Idempotent: existing rows
are updated (upsert by primary key) so config changes flow through on restart.
"""
from __future__ import annotations

import asyncio

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.config import Config, load_config
from src.database.engine import init_engine, session_scope
from src.database.models import Agent, WorkflowTemplate
from src.utils.logger import configure_logging, get_logger

log = get_logger(__name__)


async def seed_agents(config: Config) -> None:
    """Upsert agents from config.yaml into the agents table."""
    async with session_scope() as session:
        for agent_cfg in config.agents:
            stmt = pg_insert(Agent).values(
                id=agent_cfg.id,
                name=agent_cfg.name,
                emoji=agent_cfg.emoji,
                role=agent_cfg.role,
                model=agent_cfg.model,
                soul_prompt=agent_cfg.soul,
                mcp_access=agent_cfg.mcp_access,
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=[Agent.id],
                set_={
                    "name": stmt.excluded.name,
                    "emoji": stmt.excluded.emoji,
                    "role": stmt.excluded.role,
                    "model": stmt.excluded.model,
                    "soul_prompt": stmt.excluded.soul_prompt,
                    "mcp_access": stmt.excluded.mcp_access,
                },
            )
            await session.execute(stmt)
            log.info("seeded_agent", agent_id=agent_cfg.id)


async def seed_workflows(config: Config) -> None:
    """Upsert workflow templates from config.yaml."""
    async with session_scope() as session:
        for wf in config.workflows:
            steps_json = [step.model_dump() for step in wf.steps]
            stmt = pg_insert(WorkflowTemplate).values(
                id=wf.id,
                name=wf.name,
                description=wf.description,
                steps=steps_json,
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=[WorkflowTemplate.id],
                set_={
                    "name": stmt.excluded.name,
                    "description": stmt.excluded.description,
                    "steps": stmt.excluded.steps,
                },
            )
            await session.execute(stmt)
            log.info("seeded_workflow", workflow_id=wf.id)


async def seed_all(config: Config | None = None) -> None:
    if config is None:
        config = load_config()
    init_engine(config.database.url)
    await seed_agents(config)
    await seed_workflows(config)


async def _verify(config: Config) -> None:
    """Quick sanity check after seeding."""
    async with session_scope() as session:
        agents = (await session.execute(select(Agent))).scalars().all()
        wfs = (await session.execute(select(WorkflowTemplate))).scalars().all()
        log.info(
            "seed_complete",
            agents=len(agents),
            workflows=len(wfs),
            expected_agents=len(config.agents),
            expected_workflows=len(config.workflows),
        )


def main() -> None:
    configure_logging()
    config = load_config()
    asyncio.run(_run(config))


async def _run(config: Config) -> None:
    init_engine(config.database.url)
    await seed_agents(config)
    await seed_workflows(config)
    await _verify(config)


if __name__ == "__main__":
    main()
