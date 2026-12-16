"""Reusable validation contracts shared by JSON and multipart APIs."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import StringConstraints

SessionId = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$"
    ),
]
CommandId = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_-]+$"
    ),
]
ApprovalToken = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=16, max_length=256, pattern=r"^[A-Za-z0-9_-]+$"
    ),
]
AudioMode = Literal["chunked", "none"]
