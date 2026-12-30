"""Everything the agent keeps, as plain files:

  data/memory.md            long-term facts, one per line, shared by all chats
  data/chats/<chat_id>.<agent>.json  summary of the older conversation + the recent messages
  data/recent/<chat_id>.json         last few messages across all agents, for the router
"""
import json
from pathlib import Path


def _tool(name: str, description: str, fact: str) -> dict:
    parameters = {
        "type": "object",
        "properties": {"fact": {"type": "string", "description": fact}},
        "required": ["fact"],
    }
    return {"type": "function", "function": {"name": name, "description": description, "parameters": parameters}}


MEMORY_TOOLS = [
    _tool(
        "remember",
        "Save one lasting fact to long-term memory: a preference, a person, a decision. "
        "Use it without being asked. To correct a fact, forget the old one first. Never save passwords or keys.",
        "One short sentence that makes sense on its own.",
    ),
    _tool(
        "forget",
        "Remove one fact from long-term memory because it is wrong, outdated, or the user asked.",
        "The exact line from long-term memory.",
    ),
]


class Memory:
    def __init__(self, data_dir: Path):
        self.facts_path = data_dir / "memory.md"
        self.recent_dir = data_dir / "recent"
        self.recent_dir.mkdir(parents=True, exist_ok=True)
        self.chats_dir = data_dir / "chats"
        self.chats_dir.mkdir(parents=True, exist_ok=True)

    def facts(self) -> str:
        return self.facts_path.read_text(encoding="utf-8").strip() if self.facts_path.exists() else ""

    def remember(self, fact: str) -> str:
        line = "- " + " ".join(fact.split()).removeprefix("- ")
        lines = self.facts().splitlines()
        if line not in lines:
            self._write(self.facts_path, "\n".join([*lines, line]) + "\n")
        return "Saved."

    def forget(self, fact: str) -> str:
        line = "- " + " ".join(fact.split()).removeprefix("- ")
        lines = self.facts().splitlines()
        if line not in lines:
            return "Error: no such line in memory. Copy the line exactly."
        self._write(self.facts_path, "\n".join(l for l in lines if l != line) + "\n")
        return "Removed."

    def load_recent(self, chat_id: str) -> dict:
        path = self.recent_dir / f"{chat_id}.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"agent": None, "lines": []}

    def save_recent(self, chat_id: str, recent: dict) -> None:
        self._write(self.recent_dir / f"{chat_id}.json", json.dumps(recent, ensure_ascii=False, indent=1))

    def load_chat(self, session: str) -> dict:
        path = self.chats_dir / f"{session}.json"
        if not path.exists():
            return {"summary": "", "messages": []}
        return json.loads(path.read_text(encoding="utf-8"))

    def save_chat(self, session: str, chat: dict) -> None:
        self._write(self.chats_dir / f"{session}.json", json.dumps(chat, ensure_ascii=False, indent=1))

    def _write(self, path: Path, text: str) -> None:
        # Write then swap, so a crash never leaves half a file.
        temp = path.with_suffix(".tmp")
        temp.write_text(text, encoding="utf-8")
        temp.replace(path)
