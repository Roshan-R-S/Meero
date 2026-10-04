import datetime
import json
import logging
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

import app_launcher
import config
import pyjokes
import psutil
import wikipedia
from . import media_control
from . import reminder_service
from . import window_manager
from .action_result import (
    ACTION_CANCELLED_RESULT,
    ACTION_TIMEOUT_RESULT,
    ActionCancelled,
    ActionResult,
    ActionStatus,
    CancellationToken,
    FALLBACK_RESULT,
)
from .actions_routing import COMMAND_ROUTE_SPECS, match_any_phrase, match_regex

logger = logging.getLogger(__name__)

_CompiledRouteSpec = tuple[tuple[re.Pattern[str], ...] | None, str, str | None]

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


_OPEN_VERBS = ("open", "launch", "start", "run")
_CLOSE_VERBS = ("close", "kill", "stop", "quit", "exit")
_OPEN_VERBS_RE = re.compile(r'\b(open|launch|start|run)\b', re.IGNORECASE)
_CLOSE_VERBS_RE = re.compile(r'\b(close|kill|stop)\b', re.IGNORECASE)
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


_COMPILED_ROUTE_PATTERNS = {
    spec.handler: tuple(re.compile(pattern, re.IGNORECASE) for pattern in spec.patterns)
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
                compiled.append((None, spec.handler, spec.matcher))
            else:
                patterns = _COMPILED_ROUTE_PATTERNS.get(spec.handler) or tuple(
                    re.compile(pattern, re.IGNORECASE) for pattern in spec.patterns
                )
                compiled.append((patterns, spec.handler, None))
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
        for patterns, handler_name, matcher_name in cached_specs:
            if matcher_name:
                matcher = getattr(self, matcher_name)
            else:
                active_patterns = patterns or ()

                def matcher(query, _patterns=active_patterns):
                    return any(p.search(query) for p in _patterns)

            if handler_name in no_arg_handlers:
                handler = no_arg_handlers[handler_name]
            elif handler_name in query_handlers:
                handler = query_handlers[handler_name]
            else:
                handler = getattr(self, handler_name)

            routes.append((matcher, handler))
        return routes

    def _build_command_routes(self):
        if Actions._ROUTE_CACHE is not None:
            return self._bind_cached_routes(Actions._ROUTE_CACHE)

        with Actions._ROUTE_CACHE_LOCK:
            if Actions._ROUTE_CACHE is None:
                Actions._ROUTE_CACHE = self._compile_routes()
            return self._bind_cached_routes(Actions._ROUTE_CACHE)

    @staticmethod
    def _match_any_phrase(q, phrases):
        return match_any_phrase(q, phrases)

    @staticmethod
    def _match_regex(q, pattern):
        return match_regex(q, pattern)

    @staticmethod
    def _match_social_media(q):
        return Actions._match_any_phrase(q, ('facebook', 'discord', 'whatsapp', 'instagram', 'youtube'))

    @staticmethod
    def _match_greeting(q):
        return bool(_GREETING_RE.match(q.strip().lower()))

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
        has_verb = any(v in q for v in ("open", "go to", "visit", "navigate to"))
        has_site = any(site in q for site in _WEBSITES)
        return has_verb and has_site

    @staticmethod
    def _match_open_app(q):
        return bool(_OPEN_VERBS_RE.search(q)) and not any(s in q for s in ('google', 'youtube', 'facebook', 'whatsapp', 'discord', 'instagram'))

    @staticmethod
    def _match_close_app(q):
        words = q.split()
        has_close_verb = bool(_CLOSE_VERBS_RE.search(q))
        has_target = len(words) >= 2
        return has_close_verb and has_target

    @staticmethod
    def _match_browse(q):
        return Actions._match_any_phrase(q, ("google", "edge", "search"))

    @staticmethod
    def _match_system(q):
        return Actions._match_any_phrase(q, ("system condition", "condition of the system"))

    @staticmethod
    def _match_weather(q):
        return Actions._match_regex(q, r"\b(weather|temperature|forecast|climate|rain|raining|humidity|how hot|how cold)\b")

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
        return Actions._match_regex(q, r"\bplay\b.*\byoutube\b")

    @staticmethod
    def _match_exit(q):
        stripped = q.strip()
        return stripped in ("exit", "quit", "exit meero", "quit meero", "goodbye", "bye")

    @staticmethod
    def _match_scroll(q):
        return Actions._match_any_phrase(q, (
            "scroll up", "scroll down", "page up", "page down",
            "go back", "go forward", "go to top", "go to bottom",
            "scroll to top", "scroll to bottom"
        ))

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
        return (
            Actions._match_regex(q, r"\b(pause|resume|next track|next song|previous track|prev track|prev song|previous song|stop music|stop playback|play music|media play|media pause)\b")
            or Actions._match_regex(q, r"^(pause|resume|next|previous)$")
        )

    @staticmethod
    def _match_reminder(q):
        return Actions._match_regex(q, r"\b(remind me|set (a )?reminder|set (a )?timer|timer for|cancel reminder|cancel timer)\b")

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
        has_folder = any(f in q for f in ("downloads", "download", "documents", "document", "desktop folder", "pictures", "photos", "videos", "music folder"))
        return has_open and has_folder and not any(site in q for site in _WEBSITES)

    @staticmethod
    def _match_quick_system(q):
        return Actions._match_any_phrase(
            q,
            ("lock screen", "lock workstation", "lock computer", "lock pc", "empty recycle bin", "empty the recycle bin", "clear recycle bin"),
        )

    def cal_day(self):
        return datetime.datetime.today().strftime("%A")

    def open_website(self, command):
        for site_name in sorted(_WEBSITES, key=len, reverse=True):
            if site_name in command:
                url = _WEBSITES[site_name]
                self.speak(f"Opening {site_name.capitalize()}")
                webbrowser.open(url)
                return
        self.speak("I couldn't identify that website.")

    def scroll_navigate(self, command):
        if "scroll down" in command or "page down" in command:
            pyautogui.scroll(-5)
            self.speak("Scrolling down")
        elif "scroll up" in command or "page up" in command:
            pyautogui.scroll(5)
            self.speak("Scrolling up")
        elif "go to top" in command or "scroll to top" in command:
            pyautogui.hotkey('ctrl', 'Home')
            self.speak("Going to top")
        elif "go to bottom" in command or "scroll to bottom" in command:
            pyautogui.hotkey('ctrl', 'End')
            self.speak("Going to bottom")
        elif "go back" in command:
            pyautogui.hotkey('alt', 'Left')
            self.speak("Going back")
        elif "go forward" in command:
            pyautogui.hotkey('alt', 'Right')
            self.speak("Going forward")

    def tab_management(self, command):
        normalized_command = command.replace("browser ", "")
        if "new tab" in normalized_command:
            # If the command includes a search request, open a search URL
            m = re.search(r"(?:search for|search|google)\s+(.+)$", normalized_command, re.IGNORECASE)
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
            pyautogui.hotkey('ctrl', 't')
            self.speak("Opening new tab")
        elif "close tab" in normalized_command or "close this tab" in normalized_command:
            pyautogui.hotkey('ctrl', 'w')
            self.speak("Closing tab")
        elif "next tab" in normalized_command or "switch tab" in normalized_command:
            pyautogui.hotkey('ctrl', 'Tab')
            self.speak("Switching to next tab")
        elif "previous tab" in normalized_command:
            pyautogui.hotkey('ctrl', 'shift', 'Tab')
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
        self.speak(f"{greeting} Mr. {config.USER_NAME}. It is {day}, {t}. Systems are online and ready.")

    def open_social_media(self, command, **_kwargs):
        if "close" in command:
            self.speak("Closing current tab immediately, sir.")
            pyautogui.hotkey('ctrl', 'w')
            return

        for platform, url in config.SOCIAL_MEDIA_URLS.items():
            if platform in command:
                self.speak(f"Accessing {platform.capitalize()}, sir.")
                webbrowser.open(url)
                return

        self.speak("I could not identify that social media platform, sir.")

    def schedule(self):
        day = self.cal_day().lower()
        self.speak(f"Boss, today is {day.capitalize()}. Here is your schedule.")
        if day in config.SCHEDULE:
            self.speak(config.SCHEDULE[day])
        else:
            self.speak("You have no schedule for today.")

    def open_app(self, command):
        app_name = command
        for phrase in ("open", "launch", "start", "run", "please", "can you", "could you"):
            app_name = app_name.replace(phrase, "")
        app_name = app_name.strip()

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
            if name in app_name:
                if not app_launcher.is_app_allowed(name):
                    message = f"Opening {name} is not allowed by APP_LAUNCH_ALLOWLIST."
                    self.speak(message)
                    return ActionResult(ActionStatus.DENIED, message, detail="app_launch_not_allowed")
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

        if "vscode" in app_name or "visual studio code" in app_name:
            if not app_launcher.is_app_allowed("vscode"):
                message = "Opening vscode is not allowed by APP_LAUNCH_ALLOWLIST."
                self.speak(message)
                return ActionResult(ActionStatus.DENIED, message, detail="app_launch_not_allowed")
            try:
                subprocess.Popen([config.VSCODE_PATH], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                logger.exception("Failed to open allowed Visual Studio Code")
                message = "I could not open Visual Studio Code."
                self.speak(message)
                return ActionResult(ActionStatus.FAILED, message, detail="app_launch_failed")
            message = "Opening Visual Studio Code."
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
        app_name = command
        for phrase in ("close", "kill", "stop", "quit", "exit", "please", "can you", "could you", "the"):
            app_name = app_name.replace(phrase, "")
        app_name = app_name.strip()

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
        search_term = query.replace("open google", "").replace("google search", "").replace("google", "").replace("search for", "").replace("search", "").replace("browse", "").strip()
        if not search_term:
            self.speak("Boss, what should I search for?")
            search_term = input_func()
        if search_term != "None":
            self.speak(f"Searching for {search_term}")
            if 'edge' in query:
                webbrowser.open(f"https://www.bing.com/search?q={urllib.parse.quote_plus(search_term)}")
            else:
                webbrowser.open(f"https://www.google.com/search?q={urllib.parse.quote_plus(search_term)}")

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
            elif 40 <= percentage <= 75:
                self.speak("We should connect to a charger soon.")
            else:
                self.speak("Critical battery level, please connect charger.")
        else:
            self.speak("Battery information is not available for this system.")

    def search_wikipedia(self, query):
        self.speak("Searching Wikipedia...")
        query = query.replace("wikipedia", "").replace("search wikipedia", "").replace("who is", "").replace("tell me about", "")
        try:
            results = wikipedia.summary(query, sentences=2)
            self.speak("According to Wikipedia")
            logger.info("Wikipedia search completed")
            self.speak(results)
        except Exception:
            self.speak("Found nothing on Wikipedia.")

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
        self.speak("I'm Meero, your personal desktop assistant. I can help you with tasks, answer questions, and manage your computer.")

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
        song = query.replace("play", "").replace("on youtube", "").strip()
        self.speak(f"Playing {song} on YouTube")
        webbrowser.open(f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(song)}")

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

    def handle_reminder(self, command):
        q = command.lower()
        if "cancel" in q:
            # Extract subject: "cancel my water reminder" → "water"
            subject = re.sub(r'\b(cancel|my|the|a|reminder|timer)\b', '', q).strip()
            service = reminder_service.get_reminder_service()
            if subject:
                cancelled = service.cancel_by_message(subject)
            else:
                cancelled = service.cancel_latest()
            if cancelled:
                self.speak(f"Cancelled reminder: {cancelled.message}")
            else:
                self.speak("No pending reminders to cancel.")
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
            self.speak("I couldn't understand the time for that reminder. Try saying 'remind me in 10 minutes to drink water'.")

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

    def handle_folder_shortcut(self, command):
        success, msg = window_manager.open_folder_shortcut(command)
        self.speak(msg)

    def handle_quick_system(self, command):
        q = command.lower()
        if "lock" in q:
            msg = window_manager.lock_screen()
        elif "recycle bin" in q:
            msg = window_manager.empty_recycle_bin()
        else:
            msg = "System action not recognized."
        self.speak(msg)

    def get_weather(self, query):
        """Fetch live weather from OpenWeatherMap."""
        api_key = getattr(config, "OPENWEATHERMAP_API_KEY", "") or os.environ.get("OPENWEATHERMAP_API_KEY", "")
        default_city = getattr(config, "OPENWEATHERMAP_DEFAULT_CITY", "Chennai") or os.environ.get("OPENWEATHERMAP_DEFAULT_CITY", "Chennai")
        units = getattr(config, "OPENWEATHERMAP_UNITS", "metric") or os.environ.get("OPENWEATHERMAP_UNITS", "metric")

        if not api_key:
            msg = "OpenWeatherMap API key is not configured. Please add your key to the .env file."
            self.speak(msg)
            return msg

        # Extract city from query
        q = query.strip().lower()
        m = re.search(r"(?:weather|temperature|forecast|climate|rain|raining|snow|humidity|conditions?)\s+(?:in|at|for|of)\s+([a-zA-Z\s,]+)", q)
        city = None
        if m:
            city_candidate = m.group(1).strip().rstrip("?.!")
            city_candidate = re.sub(r"\b(today|tomorrow|now|right now|currently|please|meero)\b", "", city_candidate).strip()
            if city_candidate:
                city = city_candidate

        if not city:
            city = default_city

        try:
            encoded_city = urllib.parse.quote(city)
            url = f"https://api.openweathermap.org/data/2.5/weather?q={encoded_city}&appid={api_key}&units={units}"
            req = urllib.request.Request(url, headers={"User-Agent": "Meero-AI/2.0"})
            with urllib.request.urlopen(req, timeout=5) as response:
                data = json.loads(response.read().decode("utf-8"))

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
            logger.exception("Failed fetching weather from OpenWeatherMap")
            msg = f"I was unable to retrieve the weather for {city} right now."
            self.speak(msg)
            return msg

    def _requires_confirmation(self, query):
        q = query.lower().strip()
        destructive_keywords = (
            "delete", "remove", "format", "wipe", "reset",
            "uninstall", "shutdown", "restart", "registry",
            "empty recycle bin", "empty the recycle bin", "clear recycle bin"
        )
        is_destructive = any(k in q for k in destructive_keywords)
        is_settings_change = "settings" in q
        is_app_termination = self._match_close_app(q)
        return is_destructive or is_settings_change or is_app_termination

    def _confirm_sensitive_action(self, input_func):
        self.speak("This action may delete data or change system settings. Should I continue? Say yes or no.")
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

            for matcher, handler in self._command_routes:
                if matcher(query):
                    result = self._invoke_route(handler, query, input_func=input_func, exit_func=exit_func)
                    if cancellation_token:
                        cancellation_token.check()
                    if isinstance(result, ActionResult):
                        return result
                    return ActionResult(ActionStatus.SUCCEEDED, "", detail="deterministic_action_completed")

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
