"""Client-facing agent branding helpers."""
from __future__ import annotations

from src.config import AgentConfig, Config
from src.database import repository as repo
from src.database.models import Agent


def public_mention(agent: AgentConfig) -> str:
    return f"@{agent.public_tag}"


def find_config_agent_by_id(
    config: Config, agent_id: str
) -> AgentConfig | None:
    for agent in config.agents:
        if agent.id == agent_id:
            return agent
    return None


def find_config_agent_by_tag(config: Config, tag: str) -> AgentConfig | None:
    tag_lc = tag.lower().lstrip("@")
    for agent in config.agents:
        public_matches = {
            agent.public_tag.lower(),
            agent.name.lower(),
        }
        if tag_lc in public_matches:
            return agent
        if config.branding.allow_internal_agent_tags and tag_lc == agent.id.lower():
            return agent
    return None


async def find_agent_by_public_tag(config: Config, tag: str) -> Agent | None:
    agent_cfg = find_config_agent_by_tag(config, tag)
    if agent_cfg is None:
        return None
    return await repo.get_agent(agent_cfg.id)
