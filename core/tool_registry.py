"""Registry and execution dispatcher for local LLM tool calling."""

from __future__ import annotations

import dataclasses
import logging
from typing import Any

from nlu.intent_router import prepare_routing_text

from .action_capabilities import EffectClass, RetryPolicy, get_action_capability
from .action_policy import ActionAuthorizationPolicy
from .action_result import ActionCancelled, ActionResult, ActionStatus

logger = logging.getLogger(__name__)


@dataclasses.dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    operation: str = "pure_read"

    @property
    def retry_policy(self) -> RetryPolicy:
        return get_action_capability(self.operation).retry_policy


TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        name="open_app",
        description="Launch a desktop application by name (e.g. notepad, calculator, vscode, spotify).",
        parameters={
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "description": "The name of the application.",
                }
            },
            "required": ["name"],
        },
        operation="open_app",
    ),
    ToolSpec(
        name="close_app",
        description="Close or terminate a running application by name.",
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The name of the application to close."}
            },
            "required": ["name"],
        },
        operation="close_app",
    ),
    ToolSpec(
        name="open_website",
        description="Open a website in the default browser.",
        parameters={
            "type": "object",
            "properties": {
                "site": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 256,
                    "description": "Website name or domain (e.g. github, youtube, reddit).",
                }
            },
            "required": ["site"],
        },
        operation="browser_navigation",
    ),
    ToolSpec(
        name="set_volume",
        description="Adjust system volume level.",
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["up", "down", "mute"],
                    "description": "Volume action to perform.",
                }
            },
            "required": ["action"],
        },
        operation="set_volume",
    ),
    ToolSpec(
        name="media_control",
        description="Control background media playback (play, pause, next track, previous track, stop).",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["play_pause", "next", "previous", "stop"]}
            },
            "required": ["action"],
        },
        operation="media_control",
    ),
    ToolSpec(
        name="schedule_reminder",
        description="Schedule a reminder or timer for a specific duration in seconds.",
        parameters={
            "type": "object",
            "properties": {
                "message": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 500,
                    "description": "What to remind the user about.",
                },
                "delay_seconds": {
                    "type": "number",
                    "minimum": 1,
                    "maximum": 31536000,
                    "description": "Seconds from now when the reminder is due.",
                },
            },
            "required": ["message", "delay_seconds"],
        },
        operation="schedule_reminder",
    ),
    ToolSpec(
        name="window_action",
        description="Manage workspace window layouts and positioning.",
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "minimize_all",
                        "maximize",
                        "minimize",
                        "snap_left",
                        "snap_right",
                        "switch",
                    ],
                }
            },
            "required": ["action"],
        },
        operation="window_action",
    ),
    ToolSpec(
        name="take_screenshot",
        description="Capture and save a full screen screenshot.",
        parameters={"type": "object", "properties": {}},
        operation="take_screenshot",
    ),
    ToolSpec(
        name="lock_screen",
        description="Lock the computer screen workstation.",
        parameters={"type": "object", "properties": {}},
        operation="lock_screen",
    ),
    ToolSpec(
        name="tell_time",
        description="Get current time, date, or month.",
        parameters={
            "type": "object",
            "properties": {"query_type": {"type": "string", "enum": ["time", "date", "month"]}},
            "required": ["query_type"],
        },
    ),
    ToolSpec(
        name="tell_joke",
        description="Tell a programmer or general humor joke.",
        parameters={"type": "object", "properties": {}},
    ),
    ToolSpec(
        name="system_condition",
        description="Check current CPU usage and battery status.",
        parameters={"type": "object", "properties": {}},
    ),
    ToolSpec(
        name="search_wikipedia",
        description="Search Wikipedia for summary information on a topic.",
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 300,
                    "description": "Topic to search for.",
                }
            },
            "required": ["query"],
        },
        operation="network_read",
    ),
]


class ToolValidationError(ValueError):
    """Raised when an LLM tool call does not match its declared contract."""


_TOOL_BY_NAME = {tool.name: tool for tool in TOOL_SPECS}
_FIELD_LIMITS = {
    ("open_app", "name"): (1, 128),
    ("close_app", "name"): (1, 128),
    ("open_website", "site"): (1, 256),
    ("schedule_reminder", "message"): (1, 500),
    ("schedule_reminder", "delay_seconds"): (1, 31_536_000),
    ("search_wikipedia", "query"): (1, 300),
}


def get_tool_spec(tool_name: str) -> ToolSpec | None:
    return _TOOL_BY_NAME.get(tool_name)


def model_tool_matches_user_intent(
    tool_name: str, args: dict[str, Any], raw_text: str, actions: Any
) -> bool:
    """Keep model-selected effects bound to capability granted by current user text."""
    spec = get_tool_spec(tool_name)
    if spec is None:
        return False
    capability = get_action_capability(spec.operation)
    route_match = actions.match_route(prepare_routing_text(raw_text))
    if route_match is None or route_match.capability.operation != spec.operation:
        return False

    if capability.effect == EffectClass.PURE_LOCAL_READ:
        expected_route = {
            "tell_time": "time",
            "tell_joke": "joke",
            "system_condition": "system",
        }.get(tool_name)
        return expected_route is not None and route_match.spec.name == expected_route

    expected_by_tool = {
        "open_app": ("name", "target"),
        "close_app": ("name", "target"),
        "open_website": ("site", "site"),
    }
    names = expected_by_tool.get(tool_name)
    if names is None:
        return True
    arg_name, route_name = names
    requested = " ".join(str(args.get(arg_name, "")).lower().split())
    captured = " ".join(str(route_match.arguments.get(route_name, "")).lower().split())
    return bool(requested and requested == captured)


def allowed_model_tool_names(raw_text: str, actions: Any) -> tuple[str, ...]:
    """Expose only tools granted by the deterministic parse of this command."""
    route_match = actions.match_route(prepare_routing_text(raw_text))
    if route_match is None or not route_match.capability.model_exposed:
        return ()
    return tuple(
        tool.name for tool in TOOL_SPECS if tool.operation == route_match.capability.operation
    )


def validate_tool_call(tool_name: str, args: Any) -> dict[str, Any]:
    """Validate the supported JSON Schema subset before dispatching a tool."""
    spec = get_tool_spec(tool_name)
    if spec is None:
        raise ToolValidationError("unknown_tool")
    if not isinstance(args, dict):
        raise ToolValidationError("arguments_must_be_an_object")

    schema = spec.parameters
    properties = schema.get("properties", {})
    unknown = set(args) - set(properties)
    if unknown:
        raise ToolValidationError("unknown_argument")
    missing = [name for name in schema.get("required", ()) if name not in args]
    if missing:
        raise ToolValidationError("missing_required_argument")

    validated: dict[str, Any] = {}
    for name, value in args.items():
        field_schema = properties[name]
        expected_type = field_schema.get("type")
        if expected_type == "string":
            if not isinstance(value, str):
                raise ToolValidationError("invalid_argument_type")
            value = value.strip()
            lower, upper = _FIELD_LIMITS.get((tool_name, name), (0, 10_000))
            if not (lower <= len(value) <= upper):
                raise ToolValidationError("invalid_string_length")
        elif expected_type == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ToolValidationError("invalid_argument_type")
            lower, upper = _FIELD_LIMITS.get((tool_name, name), (None, None))
            if (lower is not None and value < lower) or (upper is not None and value > upper):
                raise ToolValidationError("numeric_argument_out_of_bounds")
        elif expected_type == "object" and not isinstance(value, dict):
            raise ToolValidationError("invalid_argument_type")

        allowed_values = field_schema.get("enum")
        if allowed_values is not None and value not in allowed_values:
            raise ToolValidationError("invalid_argument_value")
        validated[name] = value
    return validated


def format_tools_for_prompt(tool_names: tuple[str, ...] | list[str] | None = None) -> str:
    """Format available tool specifications for prompt inclusion."""
    allowed = set(tool_names) if tool_names is not None else None
    lines = ["Available tools:"]
    for tool in TOOL_SPECS:
        if allowed is not None and tool.name not in allowed:
            continue
        params_str = ", ".join(
            f"{k}: {v.get('type', 'any')}" for k, v in tool.parameters.get("properties", {}).items()
        )
        lines.append(f"- {tool.name}({params_str}): {tool.description}")
    return "\n".join(lines)


def _result_from_dispatch(result: Any, collector, tool_name: str) -> ActionResult:
    if isinstance(result, ActionResult):
        if collector.get_response():
            return ActionResult(
                result.status,
                collector.get_response(),
                detail=result.detail,
                metadata=result.metadata,
            )
        return result
    return ActionResult(
        ActionStatus.SUCCEEDED,
        collector.get_response() or f"Executed {tool_name}.",
        detail="tool_completed",
    )


def execute_tool(
    tool_name: str,
    args: dict[str, Any],
    actions: Any,
    *,
    client_is_local: bool = True,
    confirmed: bool = False,
    model_generated: bool = True,
    authorization_policy: ActionAuthorizationPolicy | None = None,
    execution_id: str | None = None,
) -> ActionResult:
    """Validate, authorize, and dispatch one typed local tool invocation."""
    try:
        validated_args = validate_tool_call(tool_name, args)
    except ToolValidationError as exc:
        return ActionResult(
            ActionStatus.UNSUPPORTED,
            "I could not run that tool request.",
            detail=str(exc),
        )

    spec = get_tool_spec(tool_name)
    policy = authorization_policy or ActionAuthorizationPolicy()
    decision = policy.authorize(
        spec.operation if spec is not None else tool_name,
        client_is_local=client_is_local,
        confirmed=confirmed,
        model_generated=model_generated,
    )
    if not decision.allowed:
        return ActionResult(
            decision.status or ActionStatus.DENIED,
            decision.response,
            detail=decision.reason or "tool_not_authorized",
        )

    from core.response_collector import ResponseCollector

    collector = ResponseCollector()
    original_speak = getattr(actions, "speak", None)
    actions.speak = collector.speak
    try:
        if tool_name == "open_app":
            result = actions.open_app(f"open {validated_args['name']}")
        elif tool_name == "close_app":
            result = actions.close_app(f"close {validated_args['name']}")
        elif tool_name == "open_website":
            result = actions.open_website(f"open {validated_args['site']}")
        elif tool_name == "set_volume":
            result = actions.volume_control(f"volume {validated_args['action']}")
        elif tool_name == "media_control":
            result = actions.handle_media_control(
                {"play_pause": "pause", "next": "next", "previous": "previous", "stop": "stop"}[
                    validated_args["action"]
                ]
            )
        elif tool_name == "schedule_reminder":
            from core.reminder_service import get_reminder_service

            delay = float(validated_args["delay_seconds"])
            get_reminder_service().schedule(
                validated_args["message"], delay, idempotency_key=execution_id
            )
            time_desc = f"{int(delay)} seconds" if delay < 60 else f"{int(delay // 60)} minutes"
            actions.speak(f"Scheduled reminder in {time_desc}.")
            result = None
        elif tool_name == "window_action":
            command = {
                "minimize_all": "minimize all",
                "maximize": "maximize",
                "minimize": "minimize",
                "snap_left": "snap left",
                "snap_right": "snap right",
                "switch": "switch window",
            }[validated_args["action"]]
            result = actions.handle_window_management(command)
        elif tool_name == "take_screenshot":
            result = actions.take_screenshot()
        elif tool_name == "lock_screen":
            result = actions.handle_quick_system("lock screen")
        elif tool_name == "tell_time":
            result = actions.tell_time(validated_args["query_type"])
        elif tool_name == "tell_joke":
            result = actions.tell_joke()
        elif tool_name == "system_condition":
            result = actions.system_condition()
        elif tool_name == "search_wikipedia":
            result = actions.search_wikipedia(validated_args["query"])
        else:  # Kept defensive if a registry entry is added without dispatch.
            return ActionResult(
                ActionStatus.UNSUPPORTED,
                "I could not run that tool request.",
                detail="missing_dispatch",
            )
        return _result_from_dispatch(result, collector, tool_name)
    except ActionCancelled:
        return ActionResult(ActionStatus.CANCELLED, "Action cancelled.", detail="user_cancelled")
    except Exception:
        logger.exception("Tool execution failed: %s", tool_name)
        return ActionResult(
            ActionStatus.FAILED, "I could not complete that action.", detail="tool_execution_failed"
        )
    finally:
        if original_speak is not None:
            actions.speak = original_speak
