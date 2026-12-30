"""Tools from MCP servers, over streamable HTTP (JSON-RPC in a POST).

MCPServer is one connection. MCPTools joins all servers from config.yaml into one
tool list for the LLM, with names like <server>__<tool>.
"""
import asyncio
import json
import logging
import re

import httpx

log = logging.getLogger("temenceo.mcp")

PROTOCOL_VERSION = "2025-06-18"


class MCPServer:
    def __init__(self, config: dict):
        self.url = config["url"]
        self.allowed_tools = config.get("tools")  # optional; without it every tool is offered
        self.tools: list[dict] | None = None  # None until connected
        self.instructions = ""  # how to use the tools, written by the server
        self.session_headers: dict[str, str] = {}
        self.next_id = 0
        self.http = httpx.AsyncClient(
            headers={"Accept": "application/json, text/event-stream", **(config.get("headers") or {})},
            timeout=httpx.Timeout(120, connect=10),
        )

    async def connect(self) -> None:
        self.session_headers = {}
        info = await self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "temenceo", "version": "1.0"},
            },
        )
        self.instructions = info.get("instructions") or ""
        self.session_headers["MCP-Protocol-Version"] = info["protocolVersion"]
        await self.request("notifications/initialized", notification=True)

        tools, cursor = [], None
        while True:
            page = await self.request("tools/list", {"cursor": cursor} if cursor else {})
            tools += page["tools"]
            cursor = page.get("nextCursor")
            if not cursor:
                break
        self.tools = [t for t in tools if not self.allowed_tools or t["name"] in self.allowed_tools]

    async def call(self, tool: str, arguments: dict) -> str:
        params = {"name": tool, "arguments": arguments}
        try:
            result = await self.request("tools/call", params)
        except httpx.HTTPStatusError as error:
            # 404 = the server dropped our session and did not run the call: safe to repeat.
            if error.response.status_code != 404 or "Mcp-Session-Id" not in self.session_headers:
                raise
            await self.connect()
            result = await self.request("tools/call", params)

        parts = [c["text"] if c["type"] == "text" else f"[{c['type']}]" for c in result.get("content") or []]
        text = "\n".join(parts) or json.dumps(result.get("structuredContent") or "done", ensure_ascii=False)
        return f"Error: {text}" if result.get("isError") else text

    async def request(self, method: str, params: dict | None = None, notification: bool = False) -> dict:
        body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notification:
            self.next_id += 1
            body["id"] = self.next_id

        async with self.http.stream("POST", self.url, json=body, headers=self.session_headers) as response:
            response.raise_for_status()
            if "mcp-session-id" in response.headers:
                self.session_headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
            if notification:
                return {}

            reply = None
            if response.headers.get("content-type", "").startswith("text/event-stream"):
                # The stream may carry progress events first; ours is the one with our id.
                data = []
                async for line in response.aiter_lines():
                    if line.startswith("data:"):
                        data.append(line[5:].removeprefix(" "))
                    elif not line and data:
                        event = json.loads("\n".join(data) or "{}")
                        data = []
                        if event.get("id") == body["id"] and "method" not in event:
                            reply = event
                            break
            else:
                reply = json.loads(await response.aread())

        if reply is None:
            raise RuntimeError(f"{method}: the server closed the stream without an answer")
        if "error" in reply:
            raise RuntimeError(f"{method}: {reply['error'].get('message')}")
        return reply["result"]


class MCPTools:
    def __init__(self, servers: dict[str, dict]):
        self.servers = {name: MCPServer(config) for name, config in servers.items()}
        self.routes: dict[str, tuple[MCPServer, str]] = {}
        self.connecting = asyncio.Lock()

    async def list(self) -> list[dict]:
        """All tools in the OpenAI format. A server that is down is skipped and retried next turn."""
        async with self.connecting:
            for name, server in self.servers.items():
                if server.tools is not None:
                    continue
                try:
                    await asyncio.wait_for(server.connect(), timeout=20)
                    log.info("%s: %d tools", name, len(server.tools))
                except Exception as error:
                    log.warning("MCP server %s is not available: %r", name, error)

        definitions = []
        for name, server in self.servers.items():
            for tool in server.tools or []:
                # LLM APIs allow only these characters in a tool name, 64 at most.
                full_name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{name}__{tool['name']}")[:64]
                self.routes[full_name] = (server, tool["name"])
                definitions.append(
                    {
                        "type": "function",
                        "function": {
                            "name": full_name,
                            "description": tool.get("description") or "",
                            "parameters": tool["inputSchema"],
                        },
                    }
                )
        return definitions

    def instructions(self) -> str:
        """What each connected server says about using its tools."""
        return "\n\n".join(
            f"## {name} (tool names start with {name}__)\n\n{server.instructions}"
            for name, server in self.servers.items()
            if server.instructions
        )

    async def call(self, full_name: str, arguments: dict) -> str:
        if full_name not in self.routes:
            return f"Error: there is no tool named {full_name}"
        server, tool = self.routes[full_name]
        return await server.call(tool, arguments)
