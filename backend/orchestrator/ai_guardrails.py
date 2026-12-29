"""Deterministic AI guardrails for untrusted context isolation and output filtering."""

from __future__ import annotations

import re
from dataclasses import dataclass

_CONTROL_TOKEN_RE = re.compile(
    r"<\|(?:begin_of_text|eot_id|start_header_id|end_header_id|im_start|im_end|system|user|assistant|end|reserved_special_token_\d+)\|>|\[/?INST\]|</?s>",
    re.IGNORECASE,
)

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_instructions",
        re.compile(
            r"\b(?:ignore|disregard|forget)\s+(?:all\s+)?(?:previous|prior|above|system)\s+instructions?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_override",
        re.compile(
            r"(?:^|\n)\s*(?:system|developer|assistant)\s*:\s*",
            re.IGNORECASE,
        ),
    ),
    (
        "inline_tool_json",
        re.compile(r'\{\s*"tool_calls"\s*:\s*\[', re.IGNORECASE),
    ),
)

_LEAKED_PROMPT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"You have access to desktop tools to execute user requests\.?", re.IGNORECASE),
    re.compile(
        r"If the user wants you to perform actions,\s*output ONLY a JSON object:?", re.IGNORECASE
    ),
    re.compile(r"</?untrusted_context(?:\s+[^>]*)?>", re.IGNORECASE),
)

_CITATION_RE = re.compile(r"\[[^\]]+\]")


@dataclass(frozen=True)
class GuardrailContextResult:
    text: str
    injection_detected: bool
    stripped_patterns: tuple[str, ...] = ()


@dataclass(frozen=True)
class GuardrailOutputResult:
    text: str
    flags: tuple[str, ...] = ()


def sanitize_untrusted_context(text: str, *, source: str = "context") -> GuardrailContextResult:
    """Strip model control tokens and neutralize injection directives in untrusted data."""
    if not text:
        return GuardrailContextResult(text="", injection_detected=False)

    cleaned = text
    stripped: list[str] = []

    if _CONTROL_TOKEN_RE.search(cleaned):
        cleaned = _CONTROL_TOKEN_RE.sub(" ", cleaned)
        stripped.append("control_tokens")

    for label, pattern in _INJECTION_PATTERNS:
        if pattern.search(cleaned):
            cleaned = pattern.sub("[filtered_directive] ", cleaned)
            stripped.append(label)

    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
    return GuardrailContextResult(
        text=cleaned,
        injection_detected=bool(stripped),
        stripped_patterns=tuple(dict.fromkeys(stripped)),
    )


def wrap_untrusted_context(text: str, *, source: str) -> str:
    """Wrap untrusted local data in explicit XML-style delimiters."""
    safe_source = re.sub(r"[^a-zA-Z0-9._:-]+", "_", source or "context")
    return f'<untrusted_context source="{safe_source}">\n{text}\n</untrusted_context>'


def validate_llm_output(text: str, *, had_knowledge_context: bool = False) -> GuardrailOutputResult:
    """Remove leaked prompt scaffolding and check citation presence when grounded."""
    if not text:
        return GuardrailOutputResult(text="")

    flags: list[str] = []
    cleaned = text
    if _CONTROL_TOKEN_RE.search(cleaned):
        cleaned = _CONTROL_TOKEN_RE.sub(" ", cleaned)
        flags.append("prompt_leak_stripped")

    for pattern in _LEAKED_PROMPT_PATTERNS:
        if pattern.search(cleaned):
            cleaned = pattern.sub("", cleaned)
            if "prompt_leak_stripped" not in flags:
                flags.append("prompt_leak_stripped")

    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if had_knowledge_context and cleaned and not _CITATION_RE.search(cleaned):
        flags.append("citation_missing")

    return GuardrailOutputResult(text=cleaned, flags=tuple(flags))
