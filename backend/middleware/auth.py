"""API-key and local-request authorization helpers."""

from __future__ import annotations

import hmac
import os
from typing import Optional

from fastapi import Header, HTTPException, Request

import config

from .session_auth import session_auth_store

LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def client_host(request: Request) -> str:
    return "unknown" if request.client is None else request.client.host


def is_local_request(request: Request) -> bool:
    host = client_host(request)
    return host in LOCAL_HOSTS or host.startswith("127.")


def require_api_key(
    request: Request,
    x_meero_api_key: Optional[str] = Header(default=None),
    *,
    force: bool = False,
) -> None:
    if str(getattr(config, "AUTH_MODE", "api_key")).lower() == "session":
        session_token = request.cookies.get("meero_session")
        csrf_token = request.headers.get("x-csrf-token")
        requires_csrf = request.method.upper() not in {"GET", "HEAD", "OPTIONS"}
        if not session_auth_store.validate(session_token):
            raise HTTPException(status_code=401, detail="Authentication required")
        if requires_csrf and (
            not csrf_token or not session_auth_store.validate(session_token, csrf_token)
        ):
            raise HTTPException(status_code=403, detail="Invalid CSRF token")
        return
    configured_key = getattr(config, "MEERO_API_KEY", "") or os.environ.get("MEERO_API_KEY", "")
    required = force or getattr(config, "REQUIRE_API_KEY", False) or bool(configured_key)
    if required and not configured_key:
        raise HTTPException(status_code=500, detail="API key is required but not configured")
    if required and (
        not x_meero_api_key or not hmac.compare_digest(str(x_meero_api_key), str(configured_key))
    ):
        raise HTTPException(status_code=401, detail="Invalid API key")
