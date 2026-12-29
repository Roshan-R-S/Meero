import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

import app_launcher
import config
from backend.middleware import rate_limit
from core.release_manifest import build_manifest, verify_manifest, write_manifest


def test_quota_atomic_and_expires():
    now = [10]
    limiter = rate_limit.DesktopLimiter(lambda: now[0])

    def hit(i):
        try:
            limiter.check()
            return 200
        except HTTPException as exc:
            assert "Retry-After" in exc.headers
            return exc.status_code

    with ThreadPoolExecutor(16) as pool:
        results = list(pool.map(hit, range(100)))
    assert results.count(200) == 10 and results.count(429) == 90
    now[0] += 60
    assert hit(0) == 200


def test_auto_desktop_never_accesses_redis(monkeypatch):
    monkeypatch.setattr(config, "LOCAL_DESKTOP_MODE", True)
    monkeypatch.setattr(config, "WEB_SAFE_MODE", False)
    monkeypatch.setattr(config, "RATE_LIMIT_BACKEND", "auto")
    monkeypatch.setattr(rate_limit, "ready", False)
    monkeypatch.setattr(rate_limit, "local_limiter", None)
    redis = Mock()
    monkeypatch.setattr(rate_limit, "redis", redis)
    asyncio.run(rate_limit.initialize())
    asyncio.run(rate_limit.check(object()))
    redis.from_url.assert_not_called()
    monkeypatch.setattr(config, "WEB_SAFE_MODE", True)
    with pytest.raises(HTTPException) as error:
        asyncio.run(rate_limit.check(object()))
    assert error.value.status_code == 503


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"schema_version": 1, "artifacts": []},
        {"schema_version": 1, "artifacts": [None]},
        {"artifact_sha256": {"model": "ignored"}},
    ],
)
def test_incomplete_manifest_fails(tmp_path, data):
    path = write_manifest(data, tmp_path / "release.json")
    assert verify_manifest(path, tmp_path)


def test_incomplete_and_duplicate_coverage(tmp_path):
    path = tmp_path / "weights"
    path.write_bytes(b"model")
    manifest = build_manifest([path], application_version="test")
    target = write_manifest(manifest, tmp_path / "manifest.json")
    assert verify_manifest(target, tmp_path, required=[tmp_path / "tokenizer.json"])
    manifest["artifacts"] *= 2
    assert verify_manifest(write_manifest(manifest, target), tmp_path)


def test_legacy_pickle_refused(tmp_path):
    pytest.importorskip("tensorflow")
    from ai.model_metadata import load_metadata

    with pytest.raises(ValueError):
        load_metadata(tmp_path / "a.pkl", tmp_path / "b.pkl")


def test_ambiguous_close_never_terminates(monkeypatch):
    monkeypatch.setattr(config, "LOCAL_DESKTOP_MODE", True)
    monkeypatch.setattr(config, "APP_CLOSE_ALLOWLIST", ("vscode",))
    monkeypatch.setattr(app_launcher, "single_window_pid", lambda name: None)
    fake = Mock()
    monkeypatch.setattr(app_launcher.subprocess, "run", fake)
    assert app_launcher.close_app_by_name("vs code")[0] is False
    fake.assert_not_called()


def test_windows_holdout_is_disjoint():
    from scripts.evaluate import find_evaluation_overlaps

    path = Path("data/windows_intent_holdout.json")
    assert not find_evaluation_overlaps(path, "data/intents.json", "data/model_training_cases.json")
    cases = json.loads(path.read_text())["cases"]
    assert len({c["query"].casefold() for c in cases}) == 352
    assert sum(c["expected_intent"] == "__ood__" for c in cases) == 100
