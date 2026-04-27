"""Generate Nanobot agent config directories from config.yaml.

For each agent in config.yaml, creates:
    agents/<agent_id>/
        config.json   — Nanobot config (model, MCP servers, etc.)
        SOUL.md       — agent's persona/system prompt
        workspace/    — empty workspace dir for the agent

This script is idempotent — re-running overwrites config.json and SOUL.md so
config changes propagate on every restart. The workspace/ dir is preserved.

NOTE: The MCP server endpoint URLs in this script are placeholders from the
PRD. Milestone 5 replaces them with verified endpoints once we know the
real Notion/Google/GitHub MCP server addresses.
"""
from __future__ import annotations

import json
from pathlib import Path

from src.config import AgentConfig, Config, load_config
from src.utils.logger import configure_logging, get_logger

log = get_logger(__name__)

AGENTS_ROOT = Path("agents")


# ---------------------------------------------------------------------------
# MCP server templates (placeholders — verified in Milestone 5)
# ---------------------------------------------------------------------------


def _mcp_server_config(server_name: str, mcp_cfg) -> dict | None:
    """Return Nanobot MCP server config for a named integration.

    Returns None if the integration is not configured (missing token).
    """
    if server_name == "notion" and mcp_cfg.notion.api_key:
        return {
            "type": "sse",
            "url": "https://mcp.notion.so/v1/mcp",
            "headers": {"Authorization": f"Bearer {mcp_cfg.notion.api_key}"},
        }
    if server_name == "google_docs" and mcp_cfg.google_docs.oauth_token:
        return {
            "type": "sse",
            "url": "https://mcp.googleapis.com/docs/v1",
            "headers": {
                "Authorization": f"Bearer {mcp_cfg.google_docs.oauth_token}"
            },
        }
    if server_name == "github" and mcp_cfg.github.token:
        return {
            "type": "sse",
            "url": "https://api.github.com/mcp",
            "headers": {"Authorization": f"Bearer {mcp_cfg.github.token}"},
        }
    return None


# ---------------------------------------------------------------------------
# Per-agent file generation
# ---------------------------------------------------------------------------


def _agent_config_json(agent: AgentConfig, config: Config) -> dict:
    """Build the Nanobot config.json contents for one agent."""
    mcp_servers: dict[str, dict] = {}
    for server_name in agent.mcp_access:
        srv = _mcp_server_config(server_name, config.mcp)
        if srv is not None:
            mcp_servers[server_name] = srv
        else:
            log.warning(
                "mcp_server_unconfigured",
                agent_id=agent.id,
                server=server_name,
            )

    return {
        "agent": {
            "id": agent.id,
            "name": agent.name,
            "role": agent.role,
        },
        "model": {
            "name": agent.model,
            # Nanobot uses LiteLLM; OpenRouter is reached via its OpenAI-compatible API.
            "provider": "openrouter",
            "api_key": config.openrouter.api_key,
            "base_url": "https://openrouter.ai/api/v1",
        },
        "mcp": {"servers": mcp_servers} if mcp_servers else {},
        "soul_path": "SOUL.md",
        "limits": {
            "timeout_seconds": config.limits.agent_timeout_seconds,
        },
    }


def write_agent_dir(agent: AgentConfig, config: Config, root: Path = AGENTS_ROOT) -> None:
    agent_dir = root / agent.id
    workspace = agent_dir / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)

    # SOUL.md
    soul_path = agent_dir / "SOUL.md"
    soul_path.write_text(agent.soul, encoding="utf-8")

    # config.json
    cfg_path = agent_dir / "config.json"
    cfg_path.write_text(
        json.dumps(_agent_config_json(agent, config), indent=2),
        encoding="utf-8",
    )

    log.info("wrote_agent_dir", agent_id=agent.id, path=str(agent_dir))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    configure_logging()
    config = load_config()
    AGENTS_ROOT.mkdir(exist_ok=True)
    for agent in config.agents:
        write_agent_dir(agent, config)
    log.info("agent_setup_complete", count=len(config.agents))


if __name__ == "__main__":
    main()
