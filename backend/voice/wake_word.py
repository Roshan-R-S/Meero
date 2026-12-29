"""Local wake-word detection built on the installed local STT provider."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

import config

from .stt_service import STTService


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", text.lower())).strip()


@dataclass(frozen=True)
class WakeDetection:
    detected: bool
    provider: str


class LocalWakeWordDetector:
    """Detect configured phrases without sending microphone data off-device."""

    def __init__(self, stt: STTService | None = None, phrases: Iterable[str] | None = None):
        self.stt = stt or STTService()
        configured = phrases or getattr(config, "LOCAL_WAKE_PHRASES", ("hey meero",))
        self.phrases = tuple(_normalise(phrase) for phrase in configured if _normalise(phrase))

    def status(self) -> dict:
        stt_status = self.stt.status()
        return {
            "available": bool(
                getattr(config, "LOCAL_WAKE_WORD_ENABLED", True) and stt_status.get("available")
            ),
            "provider": stt_status.get("provider", "unknown"),
        }

    def detect(self, audio: bytes) -> WakeDetection:
        # Vosk can use its grammar mode; other installed local providers still
        # remain local and fall back to a short regular transcription.
        if not getattr(config, "LOCAL_WAKE_WORD_ENABLED", True) or not self.phrases:
            return WakeDetection(False, getattr(self.stt, "provider", "unknown"))
        transcribe_keywords = getattr(self.stt, "transcribe_keywords", None)
        if callable(transcribe_keywords):
            transcript = transcribe_keywords(audio, self.phrases)
        else:
            transcript = self.stt.transcribe(audio)
        normalized = _normalise(transcript)
        detected = any(
            re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", normalized)
            for phrase in self.phrases
        )
        return WakeDetection(detected=detected, provider=getattr(self.stt, "provider", "unknown"))
