"""Small deterministic context budgets for local inference prompts."""

from __future__ import annotations

import re


def trim_to_token_budget(text: str | None, max_tokens: int, *, keep_head: bool = False) -> str:
    """Keep at most a conservative whitespace-token budget without new deps."""
    if not text or max_tokens <= 0:
        return ""
    tokens = re.findall(r"\S+", text)
    if len(tokens) <= max_tokens:
        return text.strip()
    return " ".join(tokens[:max_tokens] if keep_head else tokens[-max_tokens:])
