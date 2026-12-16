import sqlite3

from fastapi.testclient import TestClient

import backend.app as app_module
import backend.middleware.auth as auth_module
from backend.middleware.session_auth import SessionAuthStore


def _configure_session_auth(tmp_path, monkeypatch):
    store = SessionAuthStore(tmp_path / "sessions.db", ttl_seconds=3600)
    monkeypatch.setattr(app_module.config, "AUTH_MODE", "session")
    monkeypatch.setattr(app_module.config, "AUTH_PASSWORD_HASH", "$argon2id$test")
    monkeypatch.setattr(app_module.config, "AUTH_COOKIE_SECURE", True)
    monkeypatch.setattr(app_module, "session_auth_store", store)
    monkeypatch.setattr(auth_module, "session_auth_store", store)
    monkeypatch.setattr(
        app_module, "verify_argon2id", lambda password, _hash: password == "correct"
    )
    app_module._login_attempts.clear()
    return store


def test_session_login_csrf_logout_and_revocation(tmp_path, monkeypatch):
    _configure_session_auth(tmp_path, monkeypatch)
    client = TestClient(app_module.app, base_url="https://testserver")

    denied = client.post("/auth/login", json={"password": "wrong"})
    assert denied.status_code == 401
    assert denied.json()["detail"] == "Login failed"

    login = client.post("/auth/login", json={"password": "correct"})
    assert login.status_code == 200
    csrf = login.json()["csrf_token"]
    assert "HttpOnly" in login.headers["set-cookie"]
    assert "Secure" in login.headers["set-cookie"]
    assert "SameSite=strict" in login.headers["set-cookie"]

    assert client.get("/auth/session").status_code == 200
    assert client.post("/command", json={"command": "time"}).status_code == 403
    command = client.post(
        "/command",
        json={"command": "time"},
        headers={"x-csrf-token": csrf},
    )
    assert command.status_code == 200

    logout = client.post("/auth/logout", headers={"x-csrf-token": csrf})
    assert logout.status_code == 200
    assert client.get("/auth/session").status_code == 401


def test_expired_session_is_rejected(tmp_path, monkeypatch):
    store = _configure_session_auth(tmp_path, monkeypatch)
    session = store.create()
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("UPDATE auth_sessions SET expires_at = 0")

    client = TestClient(app_module.app, base_url="https://testserver")
    client.cookies.set("meero_session", session.token)
    assert client.get("/auth/session").status_code == 401
    expired_post = client.post(
        "/command",
        json={"command": "time"},
        headers={"x-csrf-token": session.csrf_token},
    )
    assert expired_post.status_code == 401


def test_login_rate_limit_uses_generic_failure(tmp_path, monkeypatch):
    _configure_session_auth(tmp_path, monkeypatch)
    client = TestClient(app_module.app, base_url="https://testserver")
    responses = [client.post("/auth/login", json={"password": "wrong"}) for _ in range(6)]

    assert [response.status_code for response in responses] == [401, 401, 401, 401, 401, 429]
    assert responses[-1].json()["detail"] == "Login failed"
