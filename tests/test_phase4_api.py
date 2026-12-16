from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

import backend.app as server
from backend.perception.service import PerceptionService
from backend.perception.store import EvidenceStore


class _FakeImage:
    size = (32, 16)

    def save(self, path, format=None):
        Path(path).write_bytes(b"fake-png")


def test_screen_capture_requires_server_side_approval_and_returns_evidence_only(
    tmp_path, monkeypatch
):
    evidence_store = EvidenceStore(str(tmp_path / "perception.db"))
    dependencies = replace(
        server.default_dependencies(),
        evidence_store=evidence_store,
        perception_service=PerceptionService(evidence_store, capture_fn=_FakeImage),
    )
    monkeypatch.setattr("config.PERCEPTION_SCREENSHOT_DIR", str(tmp_path / "captures"))
    monkeypatch.setattr("config.PERCEPTION_ENABLED", True)
    monkeypatch.setattr("config.LOCAL_DESKTOP_MODE", True)
    monkeypatch.setattr("config.WEB_SAFE_MODE", False)
    monkeypatch.setattr("config.MEERO_API_KEY", "")
    monkeypatch.setattr("config.REQUIRE_API_KEY", False)

    client = TestClient(server.create_app(dependencies))
    approval = client.post("/perception/screen-captures/approval", json={"session_id": "phase4"})
    assert approval.status_code == 200
    capture = client.post(
        "/perception/screen-captures",
        json={"session_id": "phase4", "approval_token": approval.json()["approval_token"]},
    )

    assert capture.status_code == 200
    payload = capture.json()
    assert payload["kind"] == "screen_capture"
    assert "artifact_path" not in payload
    assert (
        client.post(
            "/perception/screen-captures",
            json={"session_id": "phase4", "approval_token": approval.json()["approval_token"]},
        ).status_code
        == 403
    )
