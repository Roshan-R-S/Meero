"""A deliberately narrow browser workflow: approved navigation only."""

from __future__ import annotations

import hashlib
import webbrowser
from typing import Callable
from urllib.parse import urlsplit, urlunsplit

import config
from backend.perception.store import Evidence, EvidenceStore


class BrowserWorkflowValidationError(ValueError):
    pass


class BrowserWorkflowService:
    """Open one allowlisted HTTPS URL after a matching server-side approval."""

    def __init__(
        self,
        store: EvidenceStore | None = None,
        *,
        opener: Callable[[str], bool] | None = None,
    ) -> None:
        self.store = store or EvidenceStore()
        self.opener = opener or (lambda url: bool(webbrowser.open(url, new=2)))

    @staticmethod
    def normalize_url(url: str) -> str:
        if not isinstance(url, str) or len(url) > 2_000:
            raise BrowserWorkflowValidationError("invalid_browser_url")
        parts = urlsplit(url.strip())
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
            raise BrowserWorkflowValidationError("browser_workflows_require_https")
        if parts.port not in (None, 443):
            raise BrowserWorkflowValidationError("browser_workflow_port_not_allowed")
        hostname = parts.hostname.lower()
        allowed: set[str] = set()
        for item in getattr(config, "BROWSER_WORKFLOW_ALLOWED_ORIGINS", ()):
            raw_item = str(item).strip()
            if not raw_item:
                continue
            parsed_item = urlsplit(raw_item)
            if parsed_item.scheme:
                if parsed_item.scheme != "https" or not parsed_item.hostname:
                    continue
                allowed.add(parsed_item.hostname.casefold())
            else:
                allowed.add(raw_item.casefold())
        if hostname not in allowed:
            raise BrowserWorkflowValidationError("browser_origin_not_allowlisted")
        path = parts.path or "/"
        return urlunsplit(("https", hostname, path, parts.query, ""))

    def open_approved_url(
        self,
        url: str,
        *,
        session_id: str,
        client_identity: str,
        task_id: str | None = None,
    ) -> Evidence:
        normalized = self.normalize_url(url)
        try:
            opened = self.opener(normalized)
        except Exception as exc:
            raise RuntimeError("browser_open_failed") from exc
        return self.store.record(
            kind="browser_navigation",
            session_id=session_id,
            task_id=task_id,
            client_identity=client_identity,
            status="opened" if opened else "failed",
            sha256=hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
            metadata={
                "host": urlsplit(normalized).hostname,
                "url_sha256": hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
            },
        )
