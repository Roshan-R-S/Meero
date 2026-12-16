"""Voice API request and response contracts."""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from backend.request_types import AudioMode


class SynthesisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=5000)


class SynthesisStreamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=5000)
    audio_mode: AudioMode = "chunked"
    fast_ack: bool = False


class TranscriptionResponse(BaseModel):
    transcript: str
    provider: str


class VoiceCommandResponse(BaseModel):
    transcript: str
    response: str
    action_status: str
    sentiment: str = "neutral"
    pending_command: Optional[str] = None
    command_id: Optional[str] = None
    approval_token: Optional[str] = None
    suggested_action: Optional[dict[str, str]] = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    audio_base64: Optional[str] = None
    audio_mime_type: Optional[str] = None
