"""Telegram channel, over the Bot API with long polling (no public URL needed).

A channel is what the agent talks through. Another one (WhatsApp, Slack, ...) needs
the same three methods: run(on_message), send(chat_id, text) and typing(chat_id).
"""
import asyncio
import html
import logging
import re
from contextlib import asynccontextmanager

import httpx

log = logging.getLogger("temenceo.telegram")

MAX_CHARS = 3500  # Telegram allows 4096; the rest is room for formatting


class Telegram:
    def __init__(self, bot_token: str, allow_from: list):
        self.url = f"https://api.telegram.org/bot{bot_token}"
        self.allow_from = {str(user_id) for user_id in allow_from or []}
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(60, connect=15))
        self.turns: set[asyncio.Task] = set()  # asyncio needs a reference to running tasks

    async def run(self, on_message) -> None:
        me = await self.api("getMe")
        mention = f"@{me['username']}"
        log.info("listening as %s", mention)
        offset = 0
        while True:
            try:
                updates = await self.api("getUpdates", offset=offset, timeout=50, allowed_updates=["message"])
            except Exception as error:
                log.warning("polling failed: %s", error)
                await asyncio.sleep(5)
                continue

            for update in updates:
                offset = update["update_id"] + 1
                message = update.get("message") or {}
                sender = str((message.get("from") or {}).get("id"))
                if sender not in self.allow_from:
                    log.warning("ignored a message from user %s (not in telegram.allow_from)", sender)
                    continue

                chat_id = str(message["chat"]["id"])
                text = message.get("text") or message.get("caption") or ""
                if message["chat"]["type"] != "private":
                    # In a group, answer only an @mention or a reply to the bot.
                    replied_to = (message.get("reply_to_message") or {}).get("from") or {}
                    if mention.lower() not in text.lower() and replied_to.get("id") != me["id"]:
                        continue
                    text = re.sub(re.escape(mention), "", text, flags=re.IGNORECASE).strip()

                turn = on_message(chat_id, text) if text else self.send(chat_id, "I can only read text for now.")
                task = asyncio.create_task(turn)
                self.turns.add(task)
                task.add_done_callback(self.turns.discard)

    async def send(self, chat_id: str, text: str) -> None:
        while text:
            # Split a long reply at a paragraph, else a line, else anywhere.
            cut = len(text)
            if cut > MAX_CHARS:
                cut = max(text.rfind("\n\n", 1, MAX_CHARS), 0) or max(text.rfind("\n", 1, MAX_CHARS), 0) or MAX_CHARS
            part, text = text[:cut], text[cut:].lstrip("\n")
            if not part.strip():
                continue
            try:
                await self.api("sendMessage", chat_id=chat_id, text=markdown_to_html(part), parse_mode="HTML")
            except TelegramRejected as error:
                log.warning("sending as plain text: %s", error)
                await self.api("sendMessage", chat_id=chat_id, text=part)

    @asynccontextmanager
    async def typing(self, chat_id: str):
        async def keep_typing():
            while True:
                try:
                    await self.api("sendChatAction", chat_id=chat_id, action="typing")
                except Exception as error:
                    log.debug("typing failed: %s", error)
                await asyncio.sleep(4)  # Telegram clears it after 5 seconds

        task = asyncio.create_task(keep_typing())
        try:
            yield
        finally:
            task.cancel()

    async def api(self, method: str, **params):
        # Errors must never include the URL: it contains the bot token.
        for attempt in range(1, 4):
            try:
                response = await self.http.post(f"{self.url}/{method}", json=params)
                data = response.json()
            except httpx.ConnectError:
                if attempt == 3:
                    raise RuntimeError(f"Telegram {method}: no connection") from None
                await asyncio.sleep(2 * attempt)
                continue
            except (httpx.TransportError, ValueError) as error:
                raise RuntimeError(f"Telegram {method}: {type(error).__name__}") from None
            if data["ok"]:
                return data["result"]
            if data["error_code"] == 429 and attempt < 3:
                await asyncio.sleep(data["parameters"]["retry_after"])
                continue
            failure = TelegramRejected if data["error_code"] == 400 else RuntimeError
            raise failure(f"Telegram {method}: {data['description']}")


class TelegramRejected(RuntimeError):
    """Telegram refused the content of the request (400), for example its formatting."""


def markdown_to_html(text: str) -> str:
    """LLMs write markdown; Telegram shows a small set of HTML tags."""
    code: list[str] = []

    def keep_code(tag: str):
        def replace(match: re.Match) -> str:
            code.append(f"<{tag}>{html.escape(match[1])}</{tag}>")
            return f"\x00{len(code) - 1}\x00"

        return replace

    # Code is set aside first, so nothing inside it is formatted.
    text = re.sub(r"```[^\n`]*\n(.*?)```", keep_code("pre"), text, flags=re.DOTALL)
    text = re.sub(r"`([^`\n]+)`", keep_code("code"), text)
    text = html.escape(text)
    text = re.sub(r"^#{1,6} +(.+)$", lambda m: f"<b>{m[1].replace('**', '')}</b>", text, flags=re.MULTILINE)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"^(\s*)[-*] +", r"\1• ", text, flags=re.MULTILINE)
    text = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)", r'<a href="\2">\1</a>', text)
    return re.sub(r"\x00(\d+)\x00", lambda m: code[int(m[1])], text)
