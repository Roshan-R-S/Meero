from pathlib import Path

import pytest

from backend.integrations.draft_store import IntegrationDraftStore
from backend.perception.approvals import ScopedApprovalStore
from backend.perception.service import PerceptionService
from backend.perception.store import EvidenceStore
from backend.workflows.browser import BrowserWorkflowService, BrowserWorkflowValidationError
from core.action_policy import ActionAuthorizationPolicy
from core.action_result import ActionStatus


class _FakeImage:
    size = (64, 32)

    def save(self, path, format=None):
        Path(path).write_bytes(b"fake-png")


def test_scoped_approval_is_bound_to_subject_session_client_and_single_use():
    store = ScopedApprovalStore(ttl_seconds=60)
    mismatched = store.issue(
        scope="screen_capture",
        subject="full_screen",
        session_id="session-a",
        client_identity="127.0.0.1",
        task_id="task-123",
    )
    assert (
        store.consume(
            mismatched.token,
            scope="screen_capture",
            subject="foreground_window",
            session_id="session-a",
            client_identity="127.0.0.1",
            task_id="task-123",
        )
        is None
    )

    approval = store.issue(
        scope="screen_capture",
        subject="full_screen",
        session_id="session-a",
        client_identity="127.0.0.1",
        task_id="task-123",
    )
    assert (
        store.consume(
            approval.token,
            scope="screen_capture",
            subject="full_screen",
            session_id="session-a",
            client_identity="127.0.0.1",
            task_id="task-123",
        )
        is not None
    )
    assert (
        store.consume(
            approval.token,
            scope="screen_capture",
            subject="full_screen",
            session_id="session-a",
            client_identity="127.0.0.1",
            task_id="task-123",
        )
        is None
    )


def test_perception_records_capture_evidence_without_persisting_ocr_text(tmp_path, monkeypatch):
    monkeypatch.setattr("config.PERCEPTION_SCREENSHOT_DIR", str(tmp_path / "captures"))
    store = EvidenceStore(str(tmp_path / "perception.db"))
    service = PerceptionService(
        store, capture_fn=_FakeImage, ocr_fn=lambda _path: "private OCR text"
    )

    evidence = service.capture_screen(
        session_id="session-a", client_identity="127.0.0.1", task_id="task-123"
    )

    assert evidence.kind == "screen_capture"
    assert evidence.metadata == {"bytes": 8, "width": 64, "height": 32}
    assert Path(evidence.artifact_path).is_file()
    assert service.extract_ocr(evidence) == "private OCR text"
    stored = store.get(evidence.evidence_id, session_id="session-a")
    assert "private OCR text" not in repr(stored.metadata)


def test_accessibility_evidence_contains_only_hash_and_size_not_node_text(tmp_path):
    store = EvidenceStore(str(tmp_path / "perception.db"))
    service = PerceptionService(
        store,
        accessibility_fn=lambda _limit: {
            "nodes": [{"name": "private window text", "type": "Button"}],
            "truncated": False,
        },
    )

    evidence, snapshot = service.accessibility_snapshot(
        session_id="session-a", client_identity="127.0.0.1"
    )

    assert snapshot["nodes"][0]["name"] == "private window text"
    assert set(evidence.metadata) == {"bytes", "node_count"}
    assert "private window text" not in repr(evidence.metadata)


def test_browser_workflow_requires_exact_allowlisted_https_origin_and_records_evidence(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("config.BROWSER_WORKFLOW_ALLOWED_ORIGINS", ("docs.example.test",))
    opened = []
    service = BrowserWorkflowService(
        EvidenceStore(str(tmp_path / "perception.db")),
        opener=lambda url: opened.append(url) is None or True,
    )

    evidence = service.open_approved_url(
        "https://docs.example.test/reference?topic=private",
        session_id="session-a",
        client_identity="127.0.0.1",
    )

    assert opened == ["https://docs.example.test/reference?topic=private"]
    assert evidence.status == "opened"
    assert evidence.metadata["host"] == "docs.example.test"
    assert "private" not in repr(evidence.metadata)
    with pytest.raises(BrowserWorkflowValidationError):
        service.normalize_url("http://docs.example.test/reference")
    with pytest.raises(BrowserWorkflowValidationError):
        service.normalize_url("https://untrusted.example.test/")


def test_calendar_and_mail_are_local_preview_drafts_only(tmp_path):
    store = IntegrationDraftStore(str(tmp_path / "drafts.db"))
    calendar = store.create(
        kind="calendar_preview",
        session_id="session-a",
        client_identity="127.0.0.1",
        payload={
            "title": "Review",
            "starts_at": "2026-10-04T10:00:00",
            "ends_at": "2026-10-04T10:30:00",
        },
    )
    mail = store.create(
        kind="mail_draft",
        session_id="session-a",
        client_identity="127.0.0.1",
        payload={"recipient": "owner@example.test", "subject": "Review", "body": "Draft only"},
    )

    assert [draft.status for draft in store.list(session_id="session-a")] == ["draft", "draft"]
    assert store.delete(calendar.draft_id, session_id="session-a") is True
    assert store.delete(mail.draft_id, session_id="session-a") is True


def test_screenshot_requires_explicit_confirmation_in_shared_policy(monkeypatch):
    monkeypatch.setattr("config.LOCAL_DESKTOP_MODE", True)
    monkeypatch.setattr("config.WEB_SAFE_MODE", False)

    decision = ActionAuthorizationPolicy().authorize("take_screenshot", client_is_local=True)

    assert decision.allowed is False
    assert decision.status == ActionStatus.CLARIFY
    assert decision.confirmation_required is True
