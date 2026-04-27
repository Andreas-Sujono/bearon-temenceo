"""Message classification + routing.

Decides what each non-command Telegram message should trigger:
    COMMAND          — starts with `/` (handled by command handlers, not here)
    WORKFLOW_TRIGGER — `@Agent <verb> <description>` where verb implies workflow
    SESSION_REPLY    — user replying to a session that's awaiting approval
    ADHOC_QA         — `@Agent ...` plain question, no session created
    IGNORE           — no agent mentioned, not a command
"""
from __future__ import annotations

import enum
import re
from dataclasses import dataclass

from src.database.models import Agent

# Verbs that, when paired with an agent tag, indicate the user wants to
# *kick off* a workflow rather than ask a one-off question.
WORKFLOW_VERBS = {
    "plan",
    "start",
    "begin",
    "kick",  # "kick off"
    "kickoff",
    "initiate",
    "launch",
    "run",
}

# @-mention pattern: @word, where word is alphanumeric/underscore.
_TAG_RE = re.compile(r"@([A-Za-z][A-Za-z0-9_]*)")

# Session reference like "re:#dark-mode-42" or "#dark-mode-42"
_SESSION_REF_RE = re.compile(
    r"(?:re\s*:?\s*)?#([a-z0-9][a-z0-9-]{0,80})", re.IGNORECASE
)


class MessageType(enum.Enum):
    COMMAND = "command"
    WORKFLOW_TRIGGER = "workflow_trigger"
    SESSION_REPLY = "session_reply"
    ADHOC_QA = "adhoc_qa"
    IGNORE = "ignore"


@dataclass
class Classification:
    type: MessageType
    agent: Agent | None = None
    raw_tag: str | None = None  # the literal token after @ that matched
    session_ref: str | None = None  # session id if `re:#xxx` was found
    workflow_verb: str | None = None  # which verb triggered WORKFLOW_TRIGGER


def extract_agent_tag(text: str) -> str | None:
    """Return the first @-mention token (without the @), if any."""
    m = _TAG_RE.search(text)
    return m.group(1) if m else None


def extract_session_ref(text: str) -> str | None:
    """Return the first `#session-id` reference in the text, if any."""
    m = _SESSION_REF_RE.search(text)
    return m.group(1) if m else None


def _detect_workflow_verb(text: str) -> str | None:
    """Return the workflow verb found in the text (lowercase), if any."""
    # Tokenise on word boundaries — matches whole words only.
    tokens = re.findall(r"[a-zA-Z]+", text.lower())
    for token in tokens:
        if token in WORKFLOW_VERBS:
            return token
    return None


async def classify(
    text: str,
    *,
    agent_lookup,  # async callable: (tag: str) -> Agent | None
    awaiting_approval: bool = False,
) -> Classification:
    """Classify a message. Pure routing logic — no side effects.

    Args:
        text: The raw message text.
        agent_lookup: Async function that resolves an @-tag to an Agent
            (typically `repository.find_agent_by_tag`). Injected so tests
            can stub the DB.
        awaiting_approval: True if the user has an active session awaiting
            their approval — promotes plain replies to SESSION_REPLY.
    """
    if not text:
        return Classification(MessageType.IGNORE)

    if text.startswith("/"):
        return Classification(MessageType.COMMAND)

    raw_tag = extract_agent_tag(text)
    if raw_tag is None:
        # No @-mention. If we're awaiting approval, plain text counts as a reply.
        if awaiting_approval:
            return Classification(MessageType.SESSION_REPLY)
        return Classification(MessageType.IGNORE)

    agent = await agent_lookup(raw_tag)
    if agent is None:
        # @-mention didn't match any known agent — ignore (could be a real
        # human's @-mention).
        return Classification(MessageType.IGNORE)

    session_ref = extract_session_ref(text)
    verb = _detect_workflow_verb(text)

    if verb is not None:
        return Classification(
            MessageType.WORKFLOW_TRIGGER,
            agent=agent,
            raw_tag=raw_tag,
            session_ref=session_ref,
            workflow_verb=verb,
        )

    if awaiting_approval:
        return Classification(
            MessageType.SESSION_REPLY,
            agent=agent,
            raw_tag=raw_tag,
            session_ref=session_ref,
        )

    return Classification(
        MessageType.ADHOC_QA,
        agent=agent,
        raw_tag=raw_tag,
        session_ref=session_ref,
    )
