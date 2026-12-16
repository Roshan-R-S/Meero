from unittest.mock import patch

import config
from backend.orchestrator.ai_orchestrator import AIOrchestrator
from core.actions import Actions
from core.response_collector import ResponseCollector


def test_conceptual_action_words_do_not_match_deterministic_effects(monkeypatch):
    monkeypatch.setattr(config, "APP_LAUNCH_ALLOWLIST", ("notepad",))
    monkeypatch.setattr(config, "APP_CLOSE_ALLOWLIST", ("notepad",))
    actions = Actions(ResponseCollector())

    queries = (
        "how do i run a python script",
        "explain how to open a file in python",
        "what happens when i close a database connection",
        "why does the program stop running",
        "how to start a business",
        "can you explain open source software",
    )

    for query in queries:
        match = actions.match_route(query)
        assert match is None or match.capability.operation not in {
            "open_app",
            "close_app",
            "browser_navigation",
        }


def test_web_safe_website_returns_user_click_link_without_host_open(monkeypatch):
    monkeypatch.setattr(config, "LOCAL_DESKTOP_MODE", False)
    monkeypatch.setattr(config, "WEB_SAFE_MODE", True)

    with patch("core.actions.webbrowser.open") as browser_open:
        outcome = AIOrchestrator().execute("Visit GitHub", client_is_local=False)

    assert outcome.action_status == "succeeded"
    assert outcome.suggested_action == {
        "type": "open_url",
        "url": "https://github.com",
        "label": "Github",
    }
    browser_open.assert_not_called()


def test_trusted_desktop_website_opens_known_destination(monkeypatch):
    monkeypatch.setattr(config, "LOCAL_DESKTOP_MODE", True)
    monkeypatch.setattr(config, "WEB_SAFE_MODE", False)

    with patch("core.actions.webbrowser.open") as browser_open:
        outcome = AIOrchestrator().execute("Visit GitHub", client_is_local=True)

    assert outcome.action_status == "succeeded"
    assert outcome.suggested_action is None
    browser_open.assert_called_once_with("https://github.com")


def test_remote_request_cannot_open_trusted_desktop_browser(monkeypatch):
    monkeypatch.setattr(config, "LOCAL_DESKTOP_MODE", True)
    monkeypatch.setattr(config, "WEB_SAFE_MODE", False)

    with patch("core.actions.webbrowser.open") as browser_open:
        outcome = AIOrchestrator().execute("Visit GitHub", client_is_local=False)

    assert outcome.action_status == "denied"
    assert outcome.metadata["fallback_reason"] == "local_request_required"
    browser_open.assert_not_called()
