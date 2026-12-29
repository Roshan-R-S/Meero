import datetime
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

import psutil
import pyjokes
import wikipedia

import app_launcher
import config

from . import media_control, reminder_service, window_manager
from .action_result import (
    ACTION_CANCELLED_RESULT,
    ACTION_TIMEOUT_RESULT,
    FALLBACK_RESULT,
    ActionCancelled,
    ActionResult,
    ActionStatus,
    CancellationToken,
)
from .actions_routing import (
    COMMAND_ROUTE_SPECS,
    CommandRouteSpec,
    RouteMatch,
    match_any_phrase,
    match_regex,
)

logger = logging.getLogger(__name__)

_CompiledRouteSpec = tuple[tuple[re.Pattern[str], ...] | None, CommandRouteSpec]

# Negative guards — queries containing these words are conceptual questions,
# not desktop commands.  Used by _match_time, _match_volume, _match_schedule.
_CONCEPT_EXCLUDE_RE = re.compile(
    r"\b(explain|complexity|concept|theory|about|define|meaning"
    r"|difference|compare|history|how does|why does|algorithm"
    r"|what is a|what are|describe|example of|tutorial"
    r"|in programming|in computer|in physics|in science)\b",
    re.IGNORECASE,
)


class _UnavailablePyAutoGUI:
    def __getattr__(self, name):
        def _missing(*_args, **_kwargs):
            raise RuntimeError("pyautogui is unavailable in this environment")

        return _missing


try:
    import pyautogui
except Exception:
    logger.info("pyautogui unavailable; GUI automation commands are disabled")
    pyautogui = _UnavailablePyAutoGUI()


def start_file(path):
    if not hasattr(os, "startfile"):
        raise RuntimeError("os.startfile is only available on Windows")
    os.startfile(path)


_CONFIRM_YES = ("yes", "y", "ok", "okay", "confirm", "proceed", "do it")
_GREETING_RE = re.compile(
    r"^(hi+|hey+|hello+|yo+|hiya|what'?s up|sup|good morning|good afternoon|good evening)(\s+meero)?[.!?]*$",
    re.IGNORECASE,
)

_WEBSITES = {
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "google drive": "https://drive.google.com",
    "google docs": "https://docs.google.com",
    "google maps": "https://maps.google.com",
    "google translate": "https://translate.google.com",
    "twitter": "https://twitter.com",
    "x": "https://x.com",
    "reddit": "https://www.reddit.com",
    "linkedin": "https://www.linkedin.com",
    "stackoverflow": "https://stackoverflow.com",
    "stack overflow": "https://stackoverflow.com",
    "amazon": "https://www.amazon.com",
    "netflix": "https://www.netflix.com",
    "twitch": "https://www.twitch.tv",
    "spotify": "https://open.spotify.com",
    "chatgpt": "https://chat.openai.com",
    "chat gpt": "https://chat.openai.com",
    "gemini": "https://gemini.google.com",
    "notion": "https://www.notion.so",
    "figma": "https://www.figma.com",
    "canva": "https://www.canva.com",
    "pinterest": "https://www.pinterest.com",
    "medium": "https://medium.com",
    "quora": "https://www.quora.com",
    "zoom": "https://zoom.us",
    "slack": "https://slack.com",
    "trello": "https://trello.com",
    "w3schools": "https://www.w3schools.com",
    "geeksforgeeks": "https://www.geeksforgeeks.org",
}

_KNOWN_APP_ALIASES = {
    "calculator",
    "chrome",
    "discord",
    "edge",
    "notepad",
    "paint",
    "settings",
    "spotify",
    "visual studio code",
    "vscode",
}

_APP_COMMAND_RE = re.compile(
    r"^(?:(?:please|can you|could you)\s+)?(?:open|launch|start|run)\s+(?:the\s+)?"
    r"(?P<target>[a-z0-9][a-z0-9 ._+\-]{0,127}?)"
    r"(?:\s+(?:application|app))?(?:\s+(?:for me|please))?[.!?]*$",
    re.IGNORECASE,
)
_CLOSE_APP_COMMAND_RE = re.compile(
    r"^(?:please\s+)?(?:close|kill|stop|quit)\s+(?:the\s+)?"
    r"(?P<target>[a-z0-9][a-z0-9 ._+\-]{0,127}?)(?:\s+please)?[.!?]*$",
    re.IGNORECASE,
)
_BROWSE_COMMAND_RE = re.compile(
    r"^(?:please\s+)?(?:search(?:\s+for)?|google|browse(?:\s+for)?)\s+"
    r"(?P<query>.+?)(?:\s+please)?[.!?]*$",
    re.IGNORECASE,
)


_COMPILED_ROUTE_PATTERNS = {
    spec.name: tuple(re.compile(pattern, re.IGNORECASE) for pattern in spec.patterns)
    for spec in COMMAND_ROUTE_SPECS
    if not spec.matcher
}


class Actions:
    _ROUTE_CACHE: list[_CompiledRouteSpec] | None = None
    _ROUTE_CACHE_LOCK = threading.Lock()

    def __init__(self, response_engine):
        self.speak = response_engine.speak
        self._cancellation_token: CancellationToken | None = None
        self._command_routes = self._build_command_routes()

    @classmethod
    def _compile_routes(cls) -> list[_CompiledRouteSpec]:
        compiled: list[_CompiledRouteSpec] = []
        for spec in COMMAND_ROUTE_SPECS:
            if spec.matcher:
                compiled.append((None, spec))
            else:
                patterns = _COMPILED_ROUTE_PATTERNS.get(spec.name) or tuple(
                    re.compile(pattern, re.IGNORECASE) for pattern in spec.patterns
                )
                compiled.append((patterns, spec))
        return compiled

    def _bind_cached_routes(self, cached_specs: list[_CompiledRouteSpec]):
        no_arg_handlers = {
            "greet": lambda q: self.greet(),
            "respond_how_are_you": lambda q: self.respond_how_are_you(),
            "respond_thanks": lambda q: self.respond_thanks(),
            "respond_compliment": lambda q: self.respond_compliment(),
            "respond_farewell": lambda q: self.respond_farewell(),
            "respond_identity": lambda q: self.respond_identity(),
            "schedule": lambda q: self.schedule(),
            "system_condition": lambda q: self.system_condition(),
            "take_screenshot": lambda q: self.take_screenshot(),
            "tell_joke": lambda q: self.tell_joke(),
        }
        query_handlers = {
            "play_youtube": lambda q: self.play_youtube(q),
            "tell_time": lambda q: self.tell_time(q),
            "volume_control": lambda q: self.volume_control(q),
            "scroll_navigate": lambda q: self.scroll_navigate(q),
            "tab_management": lambda q: self.tab_management(q),
            "open_website": lambda q: self.open_website(q),
            "open_app": lambda q: self.open_app(q),
            "close_app": lambda q: self.close_app(q),
            "get_weather": lambda q: self.get_weather(q),
            "search_wikipedia": lambda q: self.search_wikipedia(q),
            "handle_media_control": lambda q: self.handle_media_control(q),
            "handle_reminder": lambda q: self.handle_reminder(q),
            "handle_window_management": lambda q: self.handle_window_management(q),
            "handle_folder_shortcut": lambda q: self.handle_folder_shortcut(q),
            "handle_quick_system": lambda q: self.handle_quick_system(q),
        }

        routes = []
        for patterns, spec in cached_specs:
            if spec.matcher:
                matcher = getattr(self, spec.matcher)
            else:
                active_patterns = patterns or ()

                def matcher(query, _patterns=active_patterns):
                    return any(p.search(query) for p in _patterns)

            if spec.handler in no_arg_handlers:
                handler = no_arg_handlers[spec.handler]
            elif spec.handler in query_handlers:
                handler = query_handlers[spec.handler]
            else:
                handler = getattr(self, spec.handler)

            routes.append((spec, matcher, handler))
        return routes

    def _build_command_routes(self):
        if Actions._ROUTE_CACHE is not None:
            return self._bind_cached_routes(Actions._ROUTE_CACHE)

        with Actions._ROUTE_CACHE_LOCK:
            if Actions._ROUTE_CACHE is None:
                Actions._ROUTE_CACHE = self._compile_routes()
            return self._bind_cached_routes(Actions._ROUTE_CACHE)

    @staticmethod
    def _website_target(query: str) -> tuple[str, str] | None:
        for alias in sorted(_WEBSITES, key=len, reverse=True):
            pattern = (
                r"^(?:(?:please|can you|could you)\s+)?"
                r"(?:open|visit|go\s+to|navigate\s+to)\s+(?:the\s+)?"
                + re.escape(alias)
                + r"(?:\s+(?:website|site))?(?:\s+(?:for me|please))?[.!?]*$"
            )
            if re.fullmatch(pattern, query, re.IGNORECASE):
                return alias, _WEBSITES[alias]
        return None

    @staticmethod
    def _social_target(query: str) -> tuple[str, str] | None:
        for alias, url in sorted(config.SOCIAL_MEDIA_URLS.items(), key=lambda item: -len(item[0])):
            pattern = (
                r"^(?:(?:please|can you|could you)\s+)?"
                r"(?:open|visit|go\s+to|navigate\s+to)\s+(?:the\s+)?"
                + re.escape(alias)
                + r"(?:\s+(?:website|site))?(?:\s+(?:for me|please))?[.!?]*$"
            )
            if re.fullmatch(pattern, query, re.IGNORECASE):
                return alias, url
        return None

    @staticmethod
    def _known_app_target(query: str, *, closing: bool = False) -> str | None:
        match = (_CLOSE_APP_COMMAND_RE if closing else _APP_COMMAND_RE).fullmatch(query.strip())
        if not match or _CONCEPT_EXCLUDE_RE.search(query):
            return None
        target = app_launcher.canonical_app(match.group("target"))
        setting = "APP_CLOSE_ALLOWLIST" if closing else "APP_LAUNCH_ALLOWLIST"
        configured = {str(item).strip().lower() for item in getattr(config, setting, ()) if item}
        known = configured | _KNOWN_APP_ALIASES
        return target if target in known else None

    def _route_arguments(self, spec: CommandRouteSpec, query: str) -> dict[str, object]:
        if spec.name == "open_website":
            target = self._website_target(query)
            return {"site": target[0], "url": target[1]} if target else {}
        if spec.name == "social_media":
            target = self._social_target(query)
            return {"site": target[0], "url": target[1]} if target else {}
        if spec.name == "open_app":
            target = self._known_app_target(query)
            return {"target": target} if target else {}
        if spec.name == "close_app":
            target = self._known_app_target(query, closing=True)
            return {"target": target} if target else {}
        if spec.name == "browse":
            match = _BROWSE_COMMAND_RE.fullmatch(query.strip())
            return {"query": match.group("query").strip()} if match else {}
        if spec.name == "play_youtube":
            match = re.fullmatch(
                r"(?:please\s+)?play\s+(?P<query>.+?)\s+(?:on\s+)?youtube[.!?]*",
                query.strip(),
                re.IGNORECASE,
            )
            return {"query": match.group("query").strip()} if match else {}
        if spec.name == "new_tab_search":
            search_term = self._new_tab_search_term(query)
            return {"query": search_term} if search_term else {}
        return {}

    @staticmethod
    def _new_tab_search_term(query: str) -> str | None:
        normalized = query.replace("browser ", "")
        if not Actions._match_regex(normalized, r"\bnew\s+tab\b"):
            return None
        match = re.search(r"(?:search for|search|google)\s+(.+)$", normalized, re.IGNORECASE)
        if not match:
            return None
        term = match.group(1).strip()
        return term or None

    def match_route(self, query: str) -> RouteMatch | None:
        """Return the first deterministic match and its validated captures."""
        for spec, matcher, _handler in self._command_routes:
            if not matcher(query):
                continue
            arguments = self._route_arguments(spec, query)
            if (
                spec.name
                in {
                    "open_website",
                    "social_media",
                    "open_app",
                    "close_app",
                    "browse",
                    "play_youtube",
                    "new_tab_search",
                }
                and not arguments
            ):
                continue
            return RouteMatch(spec=spec, arguments=arguments)
        return None

    @staticmethod
    def suggested_browser_action(route_match: RouteMatch) -> dict[str, str] | None:
        if route_match.spec.name in {"open_website", "social_media"}:
            url = str(route_match.arguments.get("url", ""))
            label = str(route_match.arguments.get("site", "website")).title()
        elif route_match.spec.name in {"browse", "new_tab_search"}:
            query = str(route_match.arguments.get("query", "")).strip()
            url = f"https://www.google.com/search?q={urllib.parse.quote_plus(query)}"
            label = f"Search for {query}"
        elif route_match.spec.name == "play_youtube":
            query = str(route_match.arguments.get("query", "")).strip()
            url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}"
            label = f"Search YouTube for {query}"
        else:
            return None
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            return None
        return {"type": "open_url", "url": url, "label": label}

    def execute_route(
        self,
        route_match: RouteMatch,
        query: str,
        *,
        input_func=None,
        exit_func=None,
    ):
        handler = next(
            handler
            for spec, _matcher, handler in self._command_routes
            if spec.name == route_match.spec.name
        )
        if route_match.spec.name == "open_website":
            return self.open_website_target(
                str(route_match.arguments["site"]), str(route_match.arguments["url"])
            )
        if route_match.spec.name == "social_media":
            return self.open_website_target(
                str(route_match.arguments["site"]), str(route_match.arguments["url"])
            )
        if route_match.spec.name == "open_app":
            return self.open_app_target(str(route_match.arguments["target"]))
        if route_match.spec.name == "close_app":
            return self.close_app_target(str(route_match.arguments["target"]))
        if route_match.spec.name == "browse":
            return self.browse_target(str(route_match.arguments["query"]))
        if route_match.spec.name == "play_youtube":
            return self.play_youtube_target(str(route_match.arguments["query"]))
        return self._invoke_route(handler, query, input_func=input_func, exit_func=exit_func)

    @staticmethod
    def _match_any_phrase(q, phrases):
        return match_any_phrase(q, phrases)

    @staticmethod
    def _match_regex(q, pattern):
        return match_regex(q, pattern)

    @staticmethod
    def _match_social_media(q):
        return Actions._social_target(q) is not None

    @staticmethod
    def _match_greeting(q):
        return bool(_GREETING_RE.match(q.strip().lower()))

    @staticmethod
    def _match_daily_briefing(q):
        if _CONCEPT_EXCLUDE_RE.search(q):
            return False
        return Actions._match_any_phrase(
            q, ("daily briefing", "morning briefing", "catch me up", "briefing")
        )

    @staticmethod
    def _match_schedule(q):
        if _CONCEPT_EXCLUDE_RE.search(q):
            return False
        return Actions._match_any_phrase(q, ("university time table", "schedule"))

    @staticmethod
    def _match_time(q):
        if _CONCEPT_EXCLUDE_RE.search(q) or Actions._match_weather(q):
            return False
        return Actions._match_any_phrase(q, ("time", "date", "month"))

    @staticmethod
    def _match_volume(q):
        if _CONCEPT_EXCLUDE_RE.search(q):
            return False
        return Actions._match_any_phrase(q, ("volume", "mute", "sound"))

    @staticmethod
    def _match_open_website(q):
        return Actions._website_target(q) is not None

    @staticmethod
    def _match_open_app(q):
        return Actions._known_app_target(q) is not None

    @staticmethod
    def _match_close_app(q):
        return Actions._known_app_target(q, closing=True) is not None

    @staticmethod
    def _match_browse(q):
        return _BROWSE_COMMAND_RE.fullmatch(q.strip()) is not None

    @staticmethod
    def _match_system(q):
        return Actions._match_any_phrase(q, ("system condition", "condition of the system"))

    @staticmethod
    def _match_weather(q):
        return Actions._match_regex(
            q, r"\b(weather|temperature|forecast|climate|rain|raining|humidity|how hot|how cold)\b"
        )

    @staticmethod
    def _match_wikipedia(q):
        return Actions._match_any_phrase(q, ("wikipedia",))

    @staticmethod
    def _match_screenshot(q):
        return Actions._match_any_phrase(q, ("screenshot", "screen shot"))

    @staticmethod
    def _match_joke(q):
        return Actions._match_any_phrase(q, ("joke",))

    @staticmethod
    def _match_play_youtube(q):
        return bool(
            re.fullmatch(
                r"(?:please\s+)?play\s+.+?\s+(?:on\s+)?youtube[.!?]*",
                q.strip(),
                re.IGNORECASE,
            )
        )

    @staticmethod
    def _match_exit(q):
        stripped = q.strip()
        return stripped in ("exit", "quit", "exit meero", "quit meero", "goodbye", "bye")

    @staticmethod
    def _match_scroll(q):
        return Actions._match_any_phrase(
            q,
            (
                "scroll up",
                "scroll down",
                "page up",
                "page down",
                "go back",
                "go forward",
                "go to top",
                "go to bottom",
                "scroll to top",
                "scroll to bottom",
            ),
        )

    @staticmethod
    def _match_new_tab_search(q):
        return Actions._new_tab_search_term(q) is not None

    @staticmethod
    def _match_tab(q):
        return any(
            Actions._match_regex(q, pattern)
            for pattern in (
                r"\bnew(?: browser)? tab\b",
                r"\bclose(?: this)?(?: browser)? tab\b",
                r"\b(?:next|previous|switch)(?: browser)? tab\b",
            )
        )

    @staticmethod
    def _match_media_control(q):
        if "on youtube" in q or "in youtube" in q:
            return False
        return Actions._match_regex(
            q,
            r"\b(pause|resume|next track|next song|previous track|prev track|prev song|previous song|stop music|stop playback|play music|media play|media pause)\b",
        ) or Actions._match_regex(q, r"^(pause|resume|next|previous)$")

    @staticmethod
    def _match_reminder(q):
        return Actions._match_regex(
            q,
            r"\b(remind me|set (a )?reminder|set (a )?timer|timer for|cancel reminder|cancel timer)\b",
        )

    @staticmethod
    def _match_window_management(q):
        return Actions._match_any_phrase(
            q,
            (
                "minimize all",
                "show desktop",
                "maximize window",
                "minimize window",
                "snap window left",
                "snap left",
                "snap window right",
                "snap right",
                "switch window",
                "next window",
            ),
        )

    @staticmethod
    def _match_folder_shortcut(q):
        has_open = any(v in q for v in ("open", "show", "explore"))
        has_folder = any(
            f in q
            for f in (
                "downloads",
                "download",
                "documents",
                "document",
                "desktop folder",
                "pictures",
                "photos",
                "videos",
                "music folder",
            )
        )
        return has_open and has_folder and not any(site in q for site in _WEBSITES)

    @staticmethod
    def _match_empty_recycle_bin(q):
        return Actions._match_any_phrase(
            q,
            (
                "empty recycle bin",
                "empty the recycle bin",
                "clear recycle bin",
            ),
        )

    @staticmethod
    def _match_quick_system(q):
        return Actions._match_any_phrase(
            q,
            (
                "lock screen",
                "lock workstation",
                "lock computer",
                "lock pc",
            ),
        )

    def cal_day(self):
        return datetime.datetime.today().strftime("%A")

    def open_website(self, command):
        target = self._website_target(command)
        if target:
            return self.open_website_target(*target)
        self.speak("I couldn't identify that website.")
        return ActionResult(ActionStatus.UNSUPPORTED, "", detail="unknown_website")

    def open_website_target(self, site_name: str, url: str):
        self.speak(f"Opening {site_name.capitalize()}")
        webbrowser.open(url)
        return ActionResult(ActionStatus.SUCCEEDED, "", detail="browser_opened")

    def scroll_navigate(self, command):
        if "scroll down" in command or "page down" in command:
            pyautogui.scroll(-5)
            self.speak("Scrolling down")
        elif "scroll up" in command or "page up" in command:
            pyautogui.scroll(5)
            self.speak("Scrolling up")
        elif "go to top" in command or "scroll to top" in command:
            pyautogui.hotkey("ctrl", "Home")
            self.speak("Going to top")
        elif "go to bottom" in command or "scroll to bottom" in command:
            pyautogui.hotkey("ctrl", "End")
            self.speak("Going to bottom")
        elif "go back" in command:
            pyautogui.hotkey("alt", "Left")
            self.speak("Going back")
        elif "go forward" in command:
            pyautogui.hotkey("alt", "Right")
            self.speak("Going forward")

    def tab_management(self, command):
        normalized_command = command.replace("browser ", "")
        if "new tab" in normalized_command:
            # If the command includes a search request, open a search URL
            m = re.search(
                r"(?:search for|search|google)\s+(.+)$", normalized_command, re.IGNORECASE
            )
            if m:
                search_term = m.group(1).strip()
                if search_term:
                    self.speak(f"Searching for {search_term}")
                    url = f"https://www.google.com/search?q={urllib.parse.quote_plus(search_term)}"
                    try:
                        webbrowser.open(url, new=2)
                    except Exception:
                        logger.exception("Failed to open browser for search")
                    return
            pyautogui.hotkey("ctrl", "t")
            self.speak("Opening new tab")
        elif "close tab" in normalized_command or "close this tab" in normalized_command:
            pyautogui.hotkey("ctrl", "w")
            self.speak("Closing tab")
        elif "next tab" in normalized_command or "switch tab" in normalized_command:
            pyautogui.hotkey("ctrl", "Tab")
            self.speak("Switching to next tab")
        elif "previous tab" in normalized_command:
            pyautogui.hotkey("ctrl", "shift", "Tab")
            self.speak("Switching to previous tab")

    def wish_me(self):
        hour = int(datetime.datetime.now().hour)
        t = time.strftime("%I:%M %p")
        day = self.cal_day()
        greeting = "Good evening"
        if 0 <= hour <= 12:
            greeting = "Good morning"
        elif 12 < hour <= 16:
            greeting = "Good afternoon"
        self.speak(
            f"{greeting} Mr. {config.USER_NAME}. It is {day}, {t}. Systems are online and ready."
        )

    def open_social_media(self, command, **_kwargs):
        for platform, url in config.SOCIAL_MEDIA_URLS.items():
            if platform in command:
                self.speak(f"Accessing {platform.capitalize()}, sir.")
                webbrowser.open(url)
                return ActionResult(ActionStatus.SUCCEEDED, "", detail="browser_opened")

        self.speak("I could not identify that social media platform, sir.")
        return ActionResult(ActionStatus.UNSUPPORTED, "", detail="unknown_social_media")

    def daily_briefing(self, command=None):
        day = self.cal_day().lower()
        now_str = datetime.datetime.now().strftime("%I:%M %p").lstrip("0")
        schedule_text = config.SCHEDULE.get(day) or "No scheduled items for today."
        pending_reminders: list[str] = []
        try:
            reminders = self._reminder_service.list_reminders(include_triggered=False)
            for item in reminders[:3]:
                pending_reminders.append(item.text)
        except Exception:
            pass
        parts = [
            f"Daily briefing for {day.capitalize()} at {now_str}.",
            f"Schedule: {schedule_text}",
        ]
        if pending_reminders:
            parts.append("Pending reminders: " + "; ".join(pending_reminders) + ".")
        else:
            parts.append("No pending reminders.")
        self.speak(" ".join(parts))

    def schedule(self):
        day = self.cal_day().lower()
        self.speak(f"Boss, today is {day.capitalize()}. Here is your schedule.")
        if day in config.SCHEDULE:
            self.speak(config.SCHEDULE[day])
        else:
            self.speak("You have no schedule for today.")

    def open_app(self, command):
        match = _APP_COMMAND_RE.fullmatch(command.strip())
        app_name = match.group("target").strip() if match else ""
        return self.open_app_target(app_name)

    def open_app_target(self, app_name: str):
        app_name = app_launcher.canonical_app(app_name)

        if not app_name:
            message = "What application should I open?"
            self.speak(message)
            return ActionResult(ActionStatus.CLARIFY, message, detail="missing_app_name")

        hardcoded = {
            "calculator": config.CALCULATOR_PATH,
            "notepad": config.NOTEPAD_PATH,
            "paint": config.PAINT_PATH,
        }
        for name, path in hardcoded.items():
            if name == app_name:
                if not app_launcher.is_app_allowed(name):
                    message = f"Opening {name} is not allowed by APP_LAUNCH_ALLOWLIST."
                    self.speak(message)
                    return ActionResult(
                        ActionStatus.DENIED, message, detail="app_launch_not_allowed"
                    )
                try:
                    start_file(path)
                except Exception:
                    logger.exception("Failed to open an allowed application")
                    message = f"I could not open {name}."
                    self.speak(message)
                    return ActionResult(ActionStatus.FAILED, message, detail="app_launch_failed")
                message = f"Opening {name}."
                self.speak(message)
                return ActionResult(ActionStatus.SUCCEEDED, message, detail="app_launch_started")

        self.speak(f"Looking for {app_name}...")
        success, message = app_launcher.find_and_open_app(app_name)
        self.speak(message)
        if success:
            return ActionResult(ActionStatus.SUCCEEDED, message, detail="app_launch_started")
        if "not allowed" in message.lower():
            return ActionResult(ActionStatus.DENIED, message, detail="app_launch_not_allowed")
        return ActionResult(ActionStatus.FAILED, message, detail="app_launch_failed")

    def close_app(self, command):
        match = _CLOSE_APP_COMMAND_RE.fullmatch(command.strip())
        app_name = match.group("target").strip() if match else ""
        return self.close_app_target(app_name)

    def close_app_target(self, app_name: str):
        app_name = app_launcher.canonical_app(app_name)

        if not app_name:
            message = "What application should I close?"
            self.speak(message)
            return ActionResult(ActionStatus.CLARIFY, message, detail="missing_app_name")

        success, message = app_launcher.close_app_by_name(app_name)
        self.speak(message)
        if success:
            return ActionResult(ActionStatus.SUCCEEDED, message, detail="app_close_completed")
        if message == "Closing the application timed out.":
            return ACTION_TIMEOUT_RESULT
        if "not allowed" in message.lower() or "not in the known process list" in message.lower():
            return ActionResult(ActionStatus.DENIED, message, detail="app_close_not_allowed")
        return ActionResult(ActionStatus.FAILED, message, detail="app_close_failed")

    def browse(self, query, input_func):
        match = _BROWSE_COMMAND_RE.fullmatch(query.strip())
        search_term = match.group("query").strip() if match else ""
        if not search_term:
            self.speak("Boss, what should I search for?")
            search_term = input_func()
        if search_term != "None":
            return self.browse_target(search_term)
        return ActionResult(ActionStatus.CANCELLED, "", detail="search_cancelled")

    def browse_target(self, search_term: str):
        self.speak(f"Searching for {search_term}")
        webbrowser.open(f"https://www.google.com/search?q={urllib.parse.quote_plus(search_term)}")
        return ActionResult(ActionStatus.SUCCEEDED, "", detail="browser_opened")

    def _handle_browse(self, query, input_func=None, **_kwargs):
        self.browse(query, input_func)

    def volume_control(self, command):
        if "up" in command or "increase" in command:
            pyautogui.press("volumeup")
            self.speak("Volume increased")
        elif "down" in command or "decrease" in command:
            pyautogui.press("volumedown")
            self.speak("Volume decrease")
        elif "mute" in command:
            pyautogui.press("volumemute")
            self.speak("Volume muted")

    def system_condition(self):
        usage = str(psutil.cpu_percent())
        self.speak(f"CPU is at {usage} percentage")
        battery = psutil.sensors_battery()
        if battery:
            percentage = battery.percent
            self.speak(f"Boss our system has {percentage} percentage battery")
            if percentage >= 80:
                self.speak("We have enough charge.")
            elif 40 <= percentage < 80:
                self.speak("We should connect to a charger soon.")
            else:
                self.speak("Critical battery level, please connect charger.")
        else:
            self.speak("Battery information is not available for this system.")

    def search_wikipedia(self, query):
        self.speak("Searching Wikipedia...")
        query = re.sub(
            r"\b(?:search\s+wikipedia(?:\s+for)?|wikipedia(?:\s+for)?|who\s+is|tell\s+me\s+about)\b",
            "",
            query,
            flags=re.IGNORECASE,
        ).strip()
        try:
            results = wikipedia.summary(query, sentences=2)
            self.speak("According to Wikipedia")
            logger.info("Wikipedia search completed")
            self.speak(results)
        except Exception:
            self.speak("Found nothing on Wikipedia.")
            return ActionResult(ActionStatus.FAILED, "", detail="wikipedia_not_found")

    def take_screenshot(self):
        try:
            self.speak("Taking screenshot")
            img = pyautogui.screenshot()
            screenshot_dir = os.path.join(config.DATA_DIR, "screenshots")
            os.makedirs(screenshot_dir, exist_ok=True)
            filename = f"screenshot-{datetime.datetime.now().strftime('%Y-%m-%d-%H-%M-%S')}.png"
            filepath = os.path.join(screenshot_dir, filename)
            img.save(filepath)
            message = "Screenshot saved."
            self.speak(message)
            return ActionResult(
                ActionStatus.SUCCEEDED,
                message,
                detail="screenshot_saved",
                metadata={"screenshot_path": filepath},
            )
        except Exception:
            logger.exception("Failed to take screenshot")
            message = "I could not take a screenshot."
            self.speak(message)
            return ActionResult(ActionStatus.FAILED, message, detail="screenshot_failed")

    def tell_joke(self):
        joke = pyjokes.get_joke()
        logger.info("Joke selected")
        self.speak(joke)

    def greet(self):
        self.speak("I'm here to help. What can I assist you with today?")

    def respond_how_are_you(self):
        self.speak("I'm doing great, thank you for asking! How can I help you?")

    def respond_thanks(self):
        self.speak("You're welcome! Let me know if there's anything else.")

    def respond_compliment(self):
        self.speak("Thank you! I appreciate the kind words. What can I do for you?")

    def respond_farewell(self):
        self.speak("Take care! I'll be here whenever you need me.")

    def respond_identity(self):
        self.speak(
            "I'm Meero, your personal desktop assistant. I can help you with tasks, answer questions, and manage your computer."
        )

    def tell_time(self, query):
        now = datetime.datetime.now()
        parts = []
        if "time" in query:
            parts.append(f"The time is {now.strftime('%I:%M %p')}")
        if "date" in query:
            parts.append(f"Today's date is {now.strftime('%B %d, %Y')}")
        if "month" in query and "date" not in query:
            parts.append(f"It is {now.strftime('%B')}")
        self.speak(". ".join(parts) if parts else f"The time is {now.strftime('%I:%M %p')}")

    def play_youtube(self, query):
        match = re.fullmatch(
            r"(?:please\s+)?play\s+(?P<query>.+?)\s+(?:on\s+)?youtube[.!?]*",
            query.strip(),
            re.IGNORECASE,
        )
        song = match.group("query").strip() if match else ""
        return self.play_youtube_target(song)

    def play_youtube_target(self, song: str):
        self.speak(f"Playing {song} on YouTube")
        webbrowser.open(
            f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(song)}"
        )
        return ActionResult(ActionStatus.SUCCEEDED, "", detail="browser_opened")

    def _handle_exit(self, query, exit_func=None, **_kwargs):
        self.speak("Goodbye boss.")
        if exit_func:
            exit_func()
        else:
            os._exit(0)

    def handle_media_control(self, command):
        q = command.lower()
        if "next" in q:
            msg = media_control.next_track()
        elif "previous" in q or "prev" in q:
            msg = media_control.previous_track()
        elif "stop" in q:
            msg = media_control.stop_media()
        else:
            msg = media_control.play_pause_media()
        self.speak(msg)
        if "not supported" in msg.lower():
            return ActionResult(ActionStatus.UNSUPPORTED, msg, detail="media_control_unsupported")

    def handle_reminder(self, command):
        q = command.lower()
        if "cancel" in q:
            # Extract subject: "cancel my water reminder" → "water"
            subject = re.sub(r"\b(cancel|my|the|a|reminder|timer)\b", "", q).strip()
            service = reminder_service.get_reminder_service()
            if subject:
                cancelled = service.cancel_by_message(subject)
            else:
                cancelled = service.cancel_latest()
            if cancelled:
                self.speak(f"Cancelled reminder: {cancelled.message}")
            else:
                msg = "No pending reminders to cancel."
                self.speak(msg)
                return ActionResult(ActionStatus.FAILED, msg, detail="no_pending_reminders")
            return

        parsed = reminder_service.parse_reminder_query(command)
        if parsed:
            message, delay = parsed
            service = reminder_service.get_reminder_service()
            service.schedule(message, delay)
            if delay < 60:
                time_str = f"{int(delay)} seconds"
            elif delay < 3600:
                mins = int(delay // 60)
                time_str = f"{mins} minute{'s' if mins != 1 else ''}"
            else:
                hrs = delay / 3600
                time_str = f"{hrs:.1f} hours" if not hrs.is_integer() else f"{int(hrs)} hours"
            self.speak(f"I will remind you to {message} in {time_str}.")
        else:
            msg = "I couldn't understand the time for that reminder. Try saying 'remind me in 10 minutes to drink water'."
            self.speak(msg)
            return ActionResult(ActionStatus.CLARIFY, msg, detail="reminder_time_unclear")

    def handle_window_management(self, command):
        q = command.lower()
        if "minimize all" in q or "show desktop" in q:
            msg = window_manager.minimize_all_windows()
        elif "maximize" in q:
            msg = window_manager.maximize_window()
        elif "minimize" in q:
            msg = window_manager.minimize_window()
        elif "snap" in q and "left" in q:
            msg = window_manager.snap_window_left()
        elif "snap" in q and "right" in q:
            msg = window_manager.snap_window_right()
        elif "switch" in q or "next window" in q:
            msg = window_manager.switch_window()
        else:
            msg = "Window management command not recognized."
            self.speak(msg)
            return ActionResult(ActionStatus.UNSUPPORTED, msg, detail="unknown_window_command")
        self.speak(msg)
        if "unavailable" in msg.lower():
            return ActionResult(ActionStatus.FAILED, msg, detail="window_control_unavailable")

    def handle_folder_shortcut(self, command):
        success, msg = window_manager.open_folder_shortcut(command)
        self.speak(msg)
        if not success:
            return ActionResult(ActionStatus.FAILED, msg, detail="folder_open_failed")

    def handle_quick_system(self, command):
        q = command.lower()
        if "lock" in q:
            msg = window_manager.lock_screen()
        elif "recycle bin" in q:
            msg = window_manager.empty_recycle_bin()
        else:
            msg = "System action not recognized."
            self.speak(msg)
            return ActionResult(ActionStatus.UNSUPPORTED, msg, detail="unknown_system_command")
        self.speak(msg)
        if "could not" in msg.lower() or "only supported" in msg.lower():
            return ActionResult(ActionStatus.FAILED, msg, detail="quick_system_failed")

    def get_weather(self, query):
        """Fetch live weather from OpenWeatherMap."""
        api_key = getattr(config, "OPENWEATHERMAP_API_KEY", "") or os.environ.get(
            "OPENWEATHERMAP_API_KEY", ""
        )
        default_city = getattr(config, "OPENWEATHERMAP_DEFAULT_CITY", "Chennai") or os.environ.get(
            "OPENWEATHERMAP_DEFAULT_CITY", "Chennai"
        )
        units = getattr(config, "OPENWEATHERMAP_UNITS", "metric") or os.environ.get(
            "OPENWEATHERMAP_UNITS", "metric"
        )

        if not api_key:
            msg = "OpenWeatherMap API key is not configured. Please add your key to the .env file."
            self.speak(msg)
            return msg

        # Extract city from query
        q = query.strip().lower()
        m = re.search(
            r"(?:weather|temperature|forecast|climate|rain|raining|snow|humidity|conditions?)\s+(?:in|at|for|of)\s+([a-zA-Z\s,]+)",
            q,
        )
        city = None
        if m:
            city_candidate = m.group(1).strip().rstrip("?.!")
            city_candidate = re.sub(
                r"\b(today|tomorrow|now|right now|currently|please|meero)\b", "", city_candidate
            ).strip()
            if city_candidate:
                city = city_candidate

        if not city:
            city = default_city

        try:
            encoded_city = urllib.parse.quote(city)
            url = f"https://api.openweathermap.org/data/2.5/weather?q={encoded_city}&appid={api_key}&units={units}"
            req = urllib.request.Request(url, headers={"User-Agent": "Meero-AI/2.0"})

            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *args):
                    return None

            with urllib.request.build_opener(NoRedirect()).open(req, timeout=5) as response:
                payload = response.read(65537)
                if len(payload) > 65536:
                    raise ValueError("Weather response too large")
                data = json.loads(payload.decode("utf-8"))

            main = data.get("main", {})
            weather_list = data.get("weather", [{}])
            weather_desc = weather_list[0].get("description", "clear")
            temp = round(main.get("temp", 0))
            feels_like = round(main.get("feels_like", temp))
            humidity = main.get("humidity", 0)
            city_name = data.get("name", city.title())
            unit_str = "degrees Celsius" if units == "metric" else "degrees Fahrenheit"

            msg = f"The current weather in {city_name} is {temp} {unit_str} with {weather_desc}. It feels like {feels_like} {unit_str} with {humidity} percent humidity."
            self.speak(msg)
            return msg
        except urllib.error.HTTPError as err:
            if err.code == 404:
                msg = f"Sorry, I could not find weather information for {city}."
            elif err.code == 401:
                msg = "The OpenWeatherMap API key provided in the .env file is invalid."
            else:
                msg = f"Weather service returned an error with status code {err.code}."
            self.speak(msg)
            return msg
        except Exception:
            logger.warning("Weather provider failed")
            msg = f"I was unable to retrieve the weather for {city} right now."
            self.speak(msg)
            return msg

    def _requires_confirmation(self, query):
        q = query.lower().strip()
        destructive_pattern = (
            r"\b(?:delete|remove|format|wipe|reset|uninstall|shutdown|restart|registry)\b"
            r"|\bempty\s+(?:the\s+)?recycle\s+bin\b"
            r"|\bclear\s+recycle\s+bin\b"
        )
        is_destructive = bool(re.search(destructive_pattern, q))
        is_settings_change = bool(re.search(r"\bsettings\b", q))
        is_app_termination = self._match_close_app(q)
        return is_destructive or is_settings_change or is_app_termination

    def _confirm_sensitive_action(self, input_func):
        self.speak(
            "This action may delete data or change system settings. Should I continue? Say yes or no."
        )
        if not input_func:
            self.speak("I could not get your confirmation. Action cancelled.")
            return False

        answer = (input_func() or "").strip().lower()
        if answer in _CONFIRM_YES:
            return True

        self.speak("Action cancelled.")
        return False

    def process_command(
        self,
        query,
        input_func=None,
        exit_func=None,
        *,
        confirmation_prechecked: bool = False,
        cancellation_token: CancellationToken | None = None,
        route_match: RouteMatch | None = None,
    ):
        if not query or query == "None":
            return ActionResult(ActionStatus.UNSUPPORTED, "", detail="empty_command")

        self._cancellation_token = cancellation_token
        try:
            if cancellation_token:
                cancellation_token.check()
            if not confirmation_prechecked and self._requires_confirmation(query):
                if not self._confirm_sensitive_action(input_func):
                    return ACTION_CANCELLED_RESULT

            matched = route_match or self.match_route(query)
            if matched is not None:
                result = self.execute_route(
                    matched, query, input_func=input_func, exit_func=exit_func
                )
                if cancellation_token:
                    cancellation_token.check()
                if isinstance(result, ActionResult):
                    return result
                return ActionResult(
                    ActionStatus.SUCCEEDED, "", detail="deterministic_action_completed"
                )

            return FALLBACK_RESULT
        except ActionCancelled:
            return ACTION_CANCELLED_RESULT
        finally:
            self._cancellation_token = None

    @staticmethod
    def _invoke_route(handler, query, input_func=None, exit_func=None):
        try:
            return handler(query, input_func=input_func, exit_func=exit_func)
        except TypeError as exc:
            if "unexpected keyword argument" not in str(exc):
                raise
            return handler(query)
