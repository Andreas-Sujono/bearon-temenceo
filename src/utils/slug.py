"""Generate human-readable session IDs like 'dark-mode-42'."""
from __future__ import annotations

import random

from slugify import slugify


def make_session_id(title: str, *, suffix_digits: int = 2) -> str:
    """Turn a title into a session slug with a random numeric suffix.

    Examples:
        >>> make_session_id("Dark mode for mobile")  # doctest: +SKIP
        'dark-mode-for-mobile-42'
    """
    base = slugify(title, max_length=40, word_boundary=True, save_order=True)
    if not base:
        base = "session"
    suffix = random.randint(10 ** (suffix_digits - 1), 10**suffix_digits - 1)
    return f"{base}-{suffix}"
