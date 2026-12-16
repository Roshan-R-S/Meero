"""Application service container used by API routes and tests."""

from dataclasses import dataclass
from typing import Any

from core.document_retrieval import LocalDocumentRetriever
from core.fact_store import FactStore

from .integrations import IntegrationDraftStore
from .perception import EvidenceStore, PerceptionService
from .tasks import TaskRuntime
from .voice import LocalVoicePipeline
from .workflows import BrowserWorkflowService


@dataclass(frozen=True)
class AppDependencies:
    """Application-owned services available through ``request.app.state``."""

    task_runtime: TaskRuntime
    fact_store: FactStore
    document_retriever: LocalDocumentRetriever
    evidence_store: EvidenceStore
    perception_service: PerceptionService
    browser_workflows: BrowserWorkflowService
    integration_drafts: IntegrationDraftStore
    voice_pipeline: LocalVoicePipeline
    extras: dict[str, Any] | None = None
