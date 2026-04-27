"""Generate Nanobot agent config files from config.yaml.

For each agent in config.yaml, creates:
    agents/<agent_id>/
        config.json   — Nanobot config (providers, agents, tools.mcpServers)
        SOUL.md       — readable copy of the agent's instructions (reference only;
                        the live source of truth is `agents.<id>.instructions`
                        inside config.json)
        workspace/    — empty workspace dir (created lazily by nanobot)

Idempotent — re-running overwrites config.json + SOUL.md so config.yaml
changes propagate on every coordinator restart. The workspace/ dir is preserved.

Schema reference:
    https://github.com/HKUDS/nanobot/blob/main/docs/configuration.md
    nanobot/cli/commands.py — `nanobot agent -c <file> -m "..."`

NOTE: MCP server URLs are still placeholders from the original PRD — Milestone
5 replaces them with verified Notion / Google / GitHub MCP endpoints.
"""
from __future__ import annotations

import json
from pathlib import Path

from src.config import AgentConfig, Config, load_config
from src.utils.logger import configure_logging, get_logger

log = get_logger(__name__)

AGENTS_ROOT = Path("agents")

# Nanobot routes models through providers. Everything we use goes through
# OpenRouter, so all agents share that provider name.
OPENROUTER_PROVIDER = "openrouter"


# ---------------------------------------------------------------------------
# MCP server templates (placeholders — verified in Milestone 5)
# ---------------------------------------------------------------------------


def _mcp_server_config(server_name: str, mcp_cfg) -> dict | None:
    """Return Nanobot MCP server config for a named integration.

    Nanobot supports two transport modes:
      - stdio:  {"command": "npx", "args": [...]}
      - http:   {"url": "...", "headers": {...}, "toolTimeout": 120}

    We use the http form here for parity with the PRD. M5 will swap to whichever
    transport each official MCP server actually publishes.

    Returns None if the integration isn't configured (missing token).
    """
    if server_name == "notion" and mcp_cfg.notion.api_key:
        return {
            "url": "https://mcp.notion.so/v1/mcp",
            "headers": {"Authorization": f"Bearer {mcp_cfg.notion.api_key}"},
            "toolTimeout": 120,
        }
    if server_name == "google_docs" and mcp_cfg.google_docs.oauth_token:
        return {
            "url": "https://mcp.googleapis.com/docs/v1",
            "headers": {
                "Authorization": f"Bearer {mcp_cfg.google_docs.oauth_token}"
            },
            "toolTimeout": 120,
        }
    if server_name == "github" and mcp_cfg.github.token:
        return {
            "url": "https://api.github.com/mcp",
            "headers": {"Authorization": f"Bearer {mcp_cfg.github.token}"},
            "toolTimeout": 120,
        }
    return None


# ---------------------------------------------------------------------------
# Per-agent file generation
# ---------------------------------------------------------------------------


def _build_nanobot_config(agent: AgentConfig, config: Config) -> dict:
    """Return the JSON dict to dump into `agents/<id>/config.json`.

    Shape follows HKUDS/nanobot configuration.md:

        {
          "providers": {"openrouter": {"apiKey": "..."}},
          "agents": {
            "<id>": {
              "instructions": "...",
              "model": "anthropic/claude-...",
              "provider": "openrouter"
            }
          },
          "tools": {
            "mcpServers": {
              "<server_name>": { ... }
            }
          }
        }
    """
    cfg: dict = {
        "providers": {
            OPENROUTER_PROVIDER: {
                "apiKey": config.openrouter.api_key,
            },
        },
        "agents": {
            agent.id: {
                "instructions": agent.soul,
                "model": agent.model,
                "provider": OPENROUTER_PROVIDER,
            },
        },
    }

    # Only include the tools section if this agent actually has MCP access
    # AND at least one of its requested servers has a configured token.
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
                hint="set the matching token in .env to enable this server",
            )
    if mcp_servers:
        cfg["tools"] = {"mcpServers": mcp_servers}

    return cfg


def write_agent_dir(
    agent: AgentConfig, config: Config, root: Path = AGENTS_ROOT
) -> None:
    agent_dir = root / agent.id
    workspace = agent_dir / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)

    # Readable copy of the soul prompt for humans inspecting the dir.
    (agent_dir / "SOUL.md").write_text(agent.soul, encoding="utf-8")

    # The actual file nanobot reads.
    (agent_dir / "config.json").write_text(
        json.dumps(_build_nanobot_config(agent, config), indent=2),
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
