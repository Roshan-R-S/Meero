"""Local preview-only integration records; no provider is contacted."""

from .draft_store import IntegrationDraft, IntegrationDraftStore

__all__ = ["IntegrationDraft", "IntegrationDraftStore"]
