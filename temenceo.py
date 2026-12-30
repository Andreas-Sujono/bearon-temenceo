"""Temenceo: a personal AI agent you chat with on Telegram.

    Telegram message -> command, or router -> Agent -> LLM <-> tools (MCP servers + memory) -> Telegram reply

  telegram.py    channel: receives messages, sends replies
  commands.py    /help, /credits, /agents and asking an agent directly
  router.py      picks the agent for each message
  agent.py       the loop: ask the LLM, run the tools it wants, repeat until it answers
  llm.py         AI chat: messages in, one assistant message out
  mcp_client.py  tools from the MCP servers listed in config.yaml
  memory.py      long-term facts + per-chat history, plain files under data/

All configuration is in config.yaml; its ${NAME} values come from .env. Run: python temenceo.py
"""
import asyncio
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from agent import Agent
from commands import COMMANDS, Commands
from llm import LLM
from mcp_client import MCPTools
from memory import Memory
from router import Router
from telegram import Telegram

ROOT = Path(__file__).resolve().parent
log = logging.getLogger("temenceo")


def load_config() -> dict:
    """Read config.yaml and replace each ${NAME} with its value from .env."""
    env = {}
    env_path = ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            name, separator, value = line.partition("=")
            if separator and not line.lstrip().startswith("#"):
                env[name.strip()] = value.strip().strip("\"'")
    env.update(os.environ)  # in Docker, compose passes .env as real environment variables

    def fill(value):
        if isinstance(value, dict):
            return {key: fill(item) for key, item in value.items()}
        if isinstance(value, list):
            return [fill(item) for item in value]
        if isinstance(value, str):
            for name in re.findall(r"\$\{(\w+)\}", value):
                if not env.get(name):
                    log.warning("%s is not set in .env", name)
            return re.sub(r"\$\{(\w+)\}", lambda match: env.get(match[1], ""), value)
        return value

    return fill(yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")))


async def run_schedules(schedules: list[dict], timezone: ZoneInfo, commands: Commands) -> None:
    """Run each daily task once when its `at` time has come, also if the machine slept through it."""
    start = datetime.now(timezone)
    # Tasks whose time had already passed at startup wait for tomorrow.
    last_run = {s["name"]: start.date().isoformat() for s in schedules if s["at"] <= start.strftime("%H:%M")}
    running: set[asyncio.Task] = set()
    while True:
        now = datetime.now(timezone)
        today = now.date().isoformat()
        for schedule in schedules:
            name = schedule["name"]
            if now.strftime("%H:%M") >= schedule["at"] and last_run.get(name) != today:
                last_run[name] = today
                log.info("running schedule %s", name)
                prompt = f"[Scheduled task: {name}] {schedule['prompt']}"
                agent = schedule.get("agent") or next(iter(commands.agents))
                task = asyncio.create_task(commands.run_agent(str(schedule["chat_id"]), agent, prompt))
                running.add(task)
                task.add_done_callback(running.discard)
        await asyncio.sleep(20)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # httpx logs full URLs, and Telegram URLs contain the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    config = load_config()
    active = config["llm"]["active"]
    provider = config["llm"]["providers"].get(active)
    if not provider:
        raise SystemExit(f"llm.active is {active!r}, but it is not under llm.providers")
    if not provider["api_key"]:
        raise SystemExit(f"llm.providers.{active}.api_key is empty. Set it in .env")
    if not config["telegram"]["bot_token"]:
        raise SystemExit("telegram.bot_token is empty. Set it in .env")

    schedules = config.get("schedules") or []
    for schedule in schedules:
        try:
            schedule["at"] = datetime.strptime(schedule["at"], "%H:%M").strftime("%H:%M")
        except (KeyError, TypeError, ValueError):
            raise SystemExit(f'schedule {schedule.get("name")!r} needs a quoted time, like at: "08:00"')

    for name in config["agents"]:
        if not re.fullmatch(r"[a-z0-9_]{1,32}", name) or name in COMMANDS or name == "start":
            raise SystemExit(f"agent name {name!r} is not allowed: use a-z, 0-9 and _, and not a command name")
    for schedule in schedules:
        if schedule.get("agent") and schedule["agent"] not in config["agents"]:
            raise SystemExit(f"schedule {schedule['name']!r} uses an unknown agent: {schedule['agent']!r}")

    group_reply = config["telegram"].get("group_reply", "mention")
    if group_reply not in ("auto", "mention"):
        raise SystemExit('telegram.group_reply must be "auto" or "mention"')

    timezone = ZoneInfo(config["timezone"])
    telegram = Telegram(config["telegram"]["bot_token"], config["telegram"]["allow_from"], group_reply)
    llm = LLM(provider, config["llm"].get("temperature"), config["llm"]["max_tokens"])
    tools = MCPTools(config.get("mcp_servers") or {})
    memory = Memory(ROOT / config["data_dir"])
    shared_prompt = (ROOT / config["system_prompt_file"]).read_text(encoding="utf-8")
    agents = {
        name: Agent(
            name=name,
            description=preset["description"],
            channel=telegram,
            llm=llm,
            tools=tools,
            memory=memory,
            system_prompt=f"{shared_prompt}\n# Your role\n\n{preset['instructions']}",
            timezone=timezone,
            max_steps=config["limits"]["max_steps"],
            compact_after_tokens=config["limits"]["compact_after_tokens"],
        )
        for name, preset in config["agents"].items()
    }
    router_provider = {**provider, "model": provider.get("router_model") or provider["model"]}
    router_llm = LLM(router_provider, config["llm"].get("temperature"), config["llm"]["max_tokens"])
    commands = Commands(telegram, llm, Router(router_llm, memory, agents, timezone), agents)

    log.info("started: llm=%s (%s), schedules=%d", active, provider["model"], len(schedules))
    await asyncio.gather(
        telegram.run(commands.handle, commands.menu()),
        run_schedules(schedules, timezone, commands),
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
