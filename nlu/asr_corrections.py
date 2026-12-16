"""Small, explicit ASR correction table for deterministic routes."""

from __future__ import annotations

import re

ASR_CORRECTIONS = {
    "visual studio coat": "visual studio code",
    "cal cue later": "calculator",
    "note pad": "notepad",
    "spot if eye": "spotify",
    "screen shot": "screenshot",
}

_ASR_PATTERNS = tuple(
    (re.compile(r"(?<!\w)" + re.escape(heard) + r"(?!\w)"), intended)
    for heard, intended in ASR_CORRECTIONS.items()
)


def apply_asr_corrections(text: str) -> str:
    corrected = text
    for pattern, intended in _ASR_PATTERNS:
        corrected = pattern.sub(intended, corrected)
    return corrected
