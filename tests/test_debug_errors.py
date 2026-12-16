import pytest
from starlette.testclient import TestClient

import config


def test_debug_errors_hidden_in_production(monkeypatch):
    monkeypatch.setattr(config, "DEBUG_ERRORS", False)
    import backend.app as server

    # We will trigger a 500 error by mocking an internal function
    def failing_health():
        raise RuntimeError("Secret database connection failed!")

    client = TestClient(server.app, raise_server_exceptions=False)

    # We need an endpoint that isn't protected by API key or we can provide one.
    # We can patch a harmless endpoint like /health
    monkeypatch.setattr(server, "health", failing_health)

    # Add a mock route if needed, or override existing
    @server.app.get("/error_test_endpoint")
    def trigger_error():
        raise RuntimeError("Secret error details")

    response = client.get("/error_test_endpoint")
    assert response.status_code == 500

    data = response.json()
    assert data["error"] == "Internal server error"
    assert len(data["error_id"]) == 32
    assert response.headers["x-request-id"] == data["error_id"]
    assert "detail" not in data


def test_validation_error_has_request_id_without_echoing_input(monkeypatch):
    import backend.app as server

    monkeypatch.setattr(config, "REQUIRE_API_KEY", False)
    monkeypatch.setattr(config, "MEERO_API_KEY", "")
    client = TestClient(server.app, raise_server_exceptions=False)
    private_text = "do not echo this private command"
    response = client.post("/command", json={"command": private_text, "session_id": "../bad"})

    assert response.status_code == 422
    assert response.json()["error_id"] == response.headers["x-request-id"]
    assert private_text not in response.text


def test_debug_errors_exposed_in_development(monkeypatch):
    monkeypatch.setattr(config, "DEBUG_ERRORS", True)
    import backend.app as server

    client = TestClient(server.app, raise_server_exceptions=False)

    @server.app.get("/error_test_endpoint_debug")
    def trigger_error_debug():
        raise RuntimeError("Secret error details")

    response = client.get("/error_test_endpoint_debug")
    assert response.status_code == 500

    data = response.json()
    assert data["error"] == "Internal server error"
    assert data["detail"] == "Secret error details"
