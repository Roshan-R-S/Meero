from core.capability_check import collect_capabilities, strict_failures
from core.release_manifest import build_manifest, verify_manifest, write_manifest
from core.runtime_data import backup_runtime_state, migrate_runtime_state


def test_runtime_upgrade_backup_and_migration_never_overwrite_existing_state(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "conversation.db").write_bytes(b"conversation")
    (source / "settings.json").write_text('{"theme": "meero"}', encoding="utf-8")
    backup = backup_runtime_state(source, tmp_path / "backups")
    destination = tmp_path / "destination"
    destination.mkdir()
    (destination / "settings.json").write_text('{"theme": "existing"}', encoding="utf-8")

    copied = migrate_runtime_state(source, destination)

    assert (backup / "conversation.db").read_bytes() == b"conversation"
    assert copied == [destination / "conversation.db"]
    assert (destination / "settings.json").read_text(encoding="utf-8") == '{"theme": "existing"}'


def test_release_manifest_detects_model_artifact_tampering(tmp_path):
    model = tmp_path / "model.gguf"
    model.write_bytes(b"trusted-model")
    manifest_path = write_manifest(
        build_manifest([model], application_version="1.0.0"), tmp_path / "manifest.json"
    )

    assert verify_manifest(manifest_path, tmp_path) == []
    model.write_bytes(b"changed-model")
    assert verify_manifest(manifest_path, tmp_path) == ["checksum_mismatch:model.gguf"]


def test_capability_report_checks_writable_state_private_logging_and_manifest(
    tmp_path, monkeypatch
):
    model = tmp_path / "model.gguf"
    model.write_bytes(b"model")
    manifest_path = write_manifest(
        build_manifest([model], application_version="1.0.0"), tmp_path / "manifest.json"
    )
    frontend = tmp_path / "frontend-dist"
    frontend.mkdir()
    monkeypatch.setattr("config.DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("config.LLM_MODEL_PATH", str(model))
    monkeypatch.setattr("config.MODEL_RELEASE_MANIFEST_PATH", str(manifest_path))
    monkeypatch.setattr("config.FRONTEND_DIST_DIR", str(frontend))
    monkeypatch.setattr("config.AUDIT_LOG_COMMAND_TEXT", False)

    report = collect_capabilities()

    assert report["runtime_state"]["directory_writable"] is True
    assert report["local_models"]["release_manifest_errors"] == []
    assert report["frontend"]["built"] is True
    assert strict_failures(report) == []
