"""Extract `[ARTIFACT:type:url]` tags from agent responses.

Agent SOUL prompts instruct the model to emit artifact tags like:
    [ARTIFACT:notion:https://notion.so/...]
    [ARTIFACT:github_pr:https://github.com/.../pull/42]
    [ARTIFACT:gdocs:https://docs.google.com/...]

This module parses them out so the coordinator can render clickable links
and store the structured artifacts on the session step.
"""
from __future__ import annotations

import re
from typing import TypedDict

# Matches [ARTIFACT:<type>:<url>] where type is alphanum/underscore and url
# is non-greedy until the closing bracket.
_ARTIFACT_RE = re.compile(r"\[ARTIFACT:([a-z_][a-z0-9_]*):([^\]]+)\]", re.IGNORECASE)


class Artifact(TypedDict):
    type: str
    url: str


def parse_artifacts(text: str) -> list[Artifact]:
    """Return all [ARTIFACT:type:url] tags found in `text`."""
    return [
        {"type": m.group(1).lower(), "url": m.group(2).strip()}
        for m in _ARTIFACT_RE.finditer(text)
    ]


def strip_artifact_tags(text: str) -> str:
    """Remove the raw `[ARTIFACT:...]` markup from a body of text.

    Useful when posting the response to Telegram — the structured artifacts
    are rendered separately as clickable links.
    """
    return _ARTIFACT_RE.sub("", text).strip()
