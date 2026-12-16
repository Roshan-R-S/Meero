"""Local voice services. No provider performs external inference."""

from __future__ import annotations

__all__ = ["LocalVoicePipeline"]


def __getattr__(name: str):
    if name == "LocalVoicePipeline":
        from .voice_pipeline import LocalVoicePipeline

        return LocalVoicePipeline
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
