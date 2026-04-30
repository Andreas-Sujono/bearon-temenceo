"""Configuration loader for AgentDoggie.

Reads `config.yaml`, expands `${ENV_VAR}` placeholders, validates with Pydantic,
and exposes a typed `Config` object.

The config file is the single source of truth for agent definitions, workflow
templates, and runtime limits. Secrets live in environment variables and are
injected via `${VAR}` syntax.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

_ENV_VAR_PATTERN = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)(?::-([^}]*))?\}")


# ---------------------------------------------------------------------------
# Pydantic schema
# ---------------------------------------------------------------------------


class TelegramConfig(BaseModel):
    bot_token: str
    group_chat_id: str
    owner_user_ids: list[str] = Field(default_factory=list)


class BrandingConfig(BaseModel):
    runtime_label: str = "AI agent"
    allow_internal_agent_tags: bool = False
    show_internal_agent_details: bool = False


class DatabaseConfig(BaseModel):
    url: str


class RedisConfig(BaseModel):
    url: str


class OpenRouterConfig(BaseModel):
    api_key: str
    management_key: str = ""


class NotionConfig(BaseModel):
    api_key: str = ""
    default_database_id: str = ""
    calendar_database_id: str = ""
    timezone: str = "Asia/Singapore"
    max_results: int = 20

    @property
    def calendar_db_id(self) -> str:
        return self.calendar_database_id.strip() or self.default_database_id.strip()


class GitHubRepoConfig(BaseModel):
    alias: str
    repo: str = ""
    description: str = ""
    default_branch: str = "main"
    branch_prefix: str = "agentdoggie/"
    allowed_agents: list[str] = Field(default_factory=lambda: ["engineer"])
    tags: list[str] = Field(default_factory=list)

    @field_validator("alias")
    @classmethod
    def _alias_safe(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", v):
            raise ValueError(
                f"github repo alias {v!r} must be lowercase alphanumeric, "
                "dash, or underscore"
            )
        return v


class GitHubConfig(BaseModel):
    token: str = ""
    default_repo: str = ""
    repos: list[GitHubRepoConfig] = Field(default_factory=list)

    @field_validator("repos")
    @classmethod
    def _drop_unconfigured_repos(
        cls, repos: list[GitHubRepoConfig]
    ) -> list[GitHubRepoConfig]:
        return [repo for repo in repos if repo.repo.strip()]


class MCPConfig(BaseModel):
    notion: NotionConfig = Field(default_factory=NotionConfig)
    github: GitHubConfig = Field(default_factory=GitHubConfig)


class IcsCalendarSourceConfig(BaseModel):
    name: str
    url: str = ""

    @property
    def enabled(self) -> bool:
        return bool(self.url.strip())


class CalendarConfig(BaseModel):
    timezone: str = "Asia/Singapore"
    max_results: int = 50
    include_notion: bool = True
    ics_sources: list[IcsCalendarSourceConfig] = Field(default_factory=list)

    @field_validator("ics_sources")
    @classmethod
    def _drop_empty_sources(
        cls, sources: list[IcsCalendarSourceConfig]
    ) -> list[IcsCalendarSourceConfig]:
        return [s for s in sources if s.enabled]


class AgentConfig(BaseModel):
    id: str
    name: str
    telegram_tag: str | None = None
    emoji: str
    role: str
    model: str
    mcp_access: list[str] = Field(default_factory=list)
    soul: str

    @field_validator("id")
    @classmethod
    def _id_lowercase(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z0-9_]+", v):
            raise ValueError(
                f"agent id {v!r} must be lowercase alphanumeric/underscore"
            )
        return v

    @field_validator("telegram_tag")
    @classmethod
    def _telegram_tag_safe(cls, v: str | None) -> str | None:
        if v is None:
            return v
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", v):
            raise ValueError(
                f"telegram tag {v!r} must start with a letter and contain only "
                "letters, numbers, or underscores"
            )
        return v

    @property
    def public_tag(self) -> str:
        return self.telegram_tag or self.name.replace(" ", "_")


class WorkflowStep(BaseModel):
    step_id: str
    agent_id: str
    action: str
    description: str = ""
    requires_human_approval: bool = False
    next: str | None = None


class WorkflowConfig(BaseModel):
    id: str
    name: str
    description: str = ""
    steps: list[WorkflowStep]

    @field_validator("steps")
    @classmethod
    def _steps_form_chain(cls, steps: list[WorkflowStep]) -> list[WorkflowStep]:
        if not steps:
            raise ValueError("workflow must have at least one step")
        ids = {s.step_id for s in steps}
        if len(ids) != len(steps):
            raise ValueError("workflow step_ids must be unique")
        for s in steps:
            if s.next is not None and s.next not in ids:
                raise ValueError(
                    f"step {s.step_id!r} points to unknown next step {s.next!r}"
                )
        return steps


class Limits(BaseModel):
    max_attempts_per_step: int = 3
    agent_timeout_seconds: int = 1800
    agent_heartbeat_seconds: int = 60
    telegram_concurrent_updates: int = 8
    max_active_sessions: int = 10
    max_message_length: int = 4000
    session_ttl_days: int = 30
    max_agent_handoffs_before_owner_review: int = 3


class Config(BaseModel):
    telegram: TelegramConfig
    branding: BrandingConfig = Field(default_factory=BrandingConfig)
    database: DatabaseConfig
    redis: RedisConfig
    openrouter: OpenRouterConfig
    mcp: MCPConfig = Field(default_factory=MCPConfig)
    calendar: CalendarConfig = Field(default_factory=CalendarConfig)
    agents: list[AgentConfig]
    workflows: list[WorkflowConfig]
    limits: Limits = Field(default_factory=Limits)

    @field_validator("agents")
    @classmethod
    def _agent_ids_unique(cls, agents: list[AgentConfig]) -> list[AgentConfig]:
        ids = [a.id for a in agents]
        if len(set(ids)) != len(ids):
            raise ValueError("agent ids must be unique")
        return agents

    def model_post_init(self, __context: Any) -> None:
        # Cross-validate: every workflow step references a real agent.
        agent_ids = {a.id for a in self.agents}
        public_tags = [a.public_tag.lower() for a in self.agents]
        if len(set(public_tags)) != len(public_tags):
            raise ValueError("agent telegram tags must be unique")
        for agent in self.agents:
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", agent.public_tag):
                raise ValueError(
                    f"agent {agent.id!r} public tag {agent.public_tag!r} "
                    "must start with a letter and contain only letters, "
                    "numbers, or underscores"
                )
        for wf in self.workflows:
            for step in wf.steps:
                if step.agent_id not in agent_ids:
                    raise ValueError(
                        f"workflow {wf.id!r} step {step.step_id!r} "
                        f"references unknown agent {step.agent_id!r}"
                    )
        repo_aliases = [repo.alias for repo in self.mcp.github.repos]
        if len(set(repo_aliases)) != len(repo_aliases):
            raise ValueError("github repo aliases must be unique")
        for repo in self.mcp.github.repos:
            unknown = set(repo.allowed_agents) - agent_ids
            if unknown:
                raise ValueError(
                    f"github repo {repo.alias!r} allows unknown agents: "
                    f"{', '.join(sorted(unknown))}"
                )

    # Convenience lookups
    def agent(self, agent_id: str) -> AgentConfig:
        for a in self.agents:
            if a.id == agent_id:
                return a
        raise KeyError(f"unknown agent {agent_id!r}")

    def workflow(self, workflow_id: str) -> WorkflowConfig:
        for w in self.workflows:
            if w.id == workflow_id:
                return w
        raise KeyError(f"unknown workflow {workflow_id!r}")


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def _expand_env(value: Any, *, strict: bool = True) -> Any:
    """Recursively replace `${VAR}` placeholders in strings using os.environ."""
    if isinstance(value, str):
        def repl(match: re.Match[str]) -> str:
            var = match.group(1)
            default = match.group(2)
            env_val = os.environ.get(var)
            if env_val is None:
                if default is not None:
                    return default
                if strict:
                    raise KeyError(
                        f"environment variable {var!r} referenced in config "
                        f"is not set"
                    )
                return ""
            return env_val
        return _ENV_VAR_PATTERN.sub(repl, value)
    if isinstance(value, list):
        return [_expand_env(v, strict=strict) for v in value]
    if isinstance(value, dict):
        return {k: _expand_env(v, strict=strict) for k, v in value.items()}
    return value


def load_config(
    path: str | Path = "config.yaml",
    *,
    strict_env: bool = True,
    load_dotenv_file: bool = True,
) -> Config:
    """Load and validate config.yaml.

    Args:
        path: Path to the YAML config.
        strict_env: If True, raise KeyError when ${VAR} is unset. If False,
            substitute empty string (useful for tests).
        load_dotenv_file: If True, load `.env` from CWD before expanding vars.
    """
    if load_dotenv_file:
        load_dotenv()

    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"config file not found: {path}")

    with path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    expanded = _expand_env(raw, strict=strict_env)
    return Config.model_validate(expanded)
