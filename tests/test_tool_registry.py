"""Unit tests for tool registry, tool specs, and JSON extraction."""

from unittest.mock import MagicMock

from core.action_result import ActionStatus
from core.actions import Actions
from core.prompt_templates import extract_tool_calls
from core.response_collector import ResponseCollector
from core.tool_registry import (
    TOOL_SPECS,
    allowed_model_tool_names,
    execute_tool,
    format_tools_for_prompt,
)


def test_tool_specs_defined():
    assert len(TOOL_SPECS) >= 10
    names = [t.name for t in TOOL_SPECS]
    assert "open_app" in names
    assert "close_app" in names
    assert "set_volume" in names
    assert "media_control" in names
    assert "schedule_reminder" in names
    assert "take_screenshot" in names


def test_format_tools_for_prompt():
    prompt_str = format_tools_for_prompt()
    assert "Available tools:" in prompt_str
    assert "open_app" in prompt_str
    assert "set_volume" in prompt_str


def test_prompt_tool_list_is_limited_by_current_command():
    actions = Actions(ResponseCollector())
    allowed = allowed_model_tool_names("open calculator", actions)
    prompt = format_tools_for_prompt(allowed)

    assert allowed == ("open_app",)
    assert "open_app" in prompt
    assert "close_app" not in prompt
    assert allowed_model_tool_names("Explain how to open a file in Python", actions) == ()


def test_extract_tool_calls_bare_json():
    text = '{"tool_calls": [{"tool": "open_app", "args": {"name": "notepad"}}]}'
    calls = extract_tool_calls(text)
    assert calls is not None
    assert len(calls) == 1
    assert calls[0]["tool"] == "open_app"
    assert calls[0]["args"] == {"name": "notepad"}


def test_extract_tool_calls_markdown_code_fence():
    text = """Here is your tool call:
```json
{
  "tool_calls": [
    {"tool": "open_app", "args": {"name": "spotify"}},
    {"tool": "set_volume", "args": {"action": "up"}}
  ]
}
```
"""
    calls = extract_tool_calls(text)
    assert calls is not None
    assert len(calls) == 2
    assert calls[0]["tool"] == "spotify" or calls[0]["tool"] == "open_app"
    assert calls[1]["tool"] == "set_volume"


def test_extract_tool_calls_conversational_text():
    text = "Hello! I am Meero, your AI assistant. How can I help you today?"
    calls = extract_tool_calls(text)
    assert calls is None


def test_execute_tool_open_app(monkeypatch):
    monkeypatch.setattr("config.LOCAL_DESKTOP_MODE", True)
    monkeypatch.setattr("config.WEB_SAFE_MODE", False)
    actions = MagicMock()
    result = execute_tool("open_app", {"name": "calculator"}, actions)
    assert result.status == ActionStatus.SUCCEEDED
    actions.open_app.assert_called_once_with("open calculator")


def test_execute_tool_set_volume(monkeypatch):
    monkeypatch.setattr("config.LOCAL_DESKTOP_MODE", True)
    monkeypatch.setattr("config.WEB_SAFE_MODE", False)
    actions = MagicMock()
    result = execute_tool("set_volume", {"action": "up"}, actions)
    actions.volume_control.assert_called_once_with("volume up")


def test_execute_tool_blocks_remote_client():
    actions = MagicMock()
    result = execute_tool("open_app", {"name": "calculator"}, actions, client_is_local=False)
    assert result.status == ActionStatus.DENIED
    assert "Desktop control is available only from the local machine" in result.spoken
    actions.open_app.assert_not_called()


def test_execute_tool_blocks_when_desktop_mode_disabled(monkeypatch):
    monkeypatch.setattr("config.LOCAL_DESKTOP_MODE", False)
    actions = MagicMock()
    result = execute_tool("open_app", {"name": "calculator"}, actions)
    assert result.status == ActionStatus.DENIED
    assert "Desktop control is disabled" in result.spoken
    actions.open_app.assert_not_called()


def test_execute_tool_rejects_unknown_arguments_without_dispatch(monkeypatch):
    monkeypatch.setattr("config.LOCAL_DESKTOP_MODE", True)
    monkeypatch.setattr("config.WEB_SAFE_MODE", False)
    actions = MagicMock()

    result = execute_tool("open_app", {"name": "calculator", "extra": "blocked"}, actions)

    assert result.status == ActionStatus.UNSUPPORTED
    actions.open_app.assert_not_called()


def test_model_generated_close_app_never_reaches_handler(monkeypatch):
    monkeypatch.setattr("config.LOCAL_DESKTOP_MODE", True)
    monkeypatch.setattr("config.WEB_SAFE_MODE", False)
    actions = MagicMock()

    result = execute_tool("close_app", {"name": "calculator"}, actions)

    assert result.status == ActionStatus.DENIED
    assert result.detail == "model_confirmation_required"
    actions.close_app.assert_not_called()


def test_execute_tool_enforces_browser_navigation_capability(monkeypatch):
    monkeypatch.setattr("config.LOCAL_DESKTOP_MODE", False)
    monkeypatch.setattr("config.WEB_SAFE_MODE", True)
    actions = MagicMock()

    result = execute_tool("open_website", {"site": "github"}, actions, client_is_local=True)

    assert result.status == ActionStatus.DENIED
    assert result.detail == "browser_host_open_disabled"
    actions.open_website.assert_not_called()

    monkeypatch.setattr("config.LOCAL_DESKTOP_MODE", True)
    monkeypatch.setattr("config.WEB_SAFE_MODE", False)
    remote = execute_tool("open_website", {"site": "github"}, actions, client_is_local=False)

    assert remote.status == ActionStatus.DENIED
    assert remote.detail == "local_request_required"
    actions.open_website.assert_not_called()
