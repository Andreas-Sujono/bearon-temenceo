"""Where every message arrives first.

  /help, /credits, /agents   answered here, without AI
  /<agent> <message>         goes to that agent, without routing
  anything else              the router picks the agent
"""
import asyncio
import logging
import re
from collections import defaultdict

log = logging.getLogger("temenceo.commands")

COMMANDS = {
    "help": "Show all commands",
    "credits": "Show the AI credits left",
    "agents": "Show all agents and what they do",
}


class Commands:
    def __init__(self, channel, llm, router, agents: dict):
        self.channel = channel
        self.llm = llm
        self.router = router
        self.agents = agents
        self.locks = defaultdict(asyncio.Lock)  # route the messages of a chat in order

    def menu(self) -> dict[str, str]:
        return {**COMMANDS, **{name: f"Ask directly: {agent.description}" for name, agent in self.agents.items()}}

    async def handle(self, chat_id: str, text: str, addressed: bool = True) -> None:
        command = re.fullmatch(r"/(\w+)(?:@\w+)?(?:\s+(.*))?", text, flags=re.DOTALL)
        if not command:
            async with self.locks[chat_id]:
                if addressed:
                    async with self.channel.typing(chat_id):
                        name = await self.router.pick(chat_id, text, addressed)
                else:
                    name = await self.router.pick(chat_id, text, addressed)
                self.router.record(chat_id, f"USER to {name}" if name else "USER to other people", text, name)
            if name:
                await self.run_agent(chat_id, name, text)
            else:
                # The last agent keeps it in its history, so a later question can refer to it.
                await self.agents[self.router.last_agent(chat_id)].overhear(chat_id, text)
            return

        name, message = command[1].lower(), command[2]
        if name in self.agents and message:
            self.router.record(chat_id, f"USER to {name}", message, name)
            await self.run_agent(chat_id, name, message)
            return
        if name in self.agents:
            reply = f"**{name}**: {self.agents[name].description}\n\nAsk it directly with /{name} and your question."
        elif name in ("help", "start"):
            reply = "\n".join(f"/{command} - {description}" for command, description in self.menu().items())
        elif name == "agents":
            reply = "\n\n".join(f"/{name}\n{agent.description}" for name, agent in self.agents.items())
        elif name == "credits":
            try:
                reply = await self.llm.credits()
            except Exception as error:
                log.warning("credits failed: %r", error)
                reply = "Could not get the credits right now. Try again later."
        elif addressed:
            reply = f"There is no command /{name}. See /help."
        else:
            return  # in a group it may be meant for another bot
        await self.channel.send(chat_id, reply)

    async def run_agent(self, chat_id: str, name: str, text: str) -> None:
        reply = await self.agents[name].handle(chat_id, text)
        self.router.record(chat_id, name.upper(), reply, name)
