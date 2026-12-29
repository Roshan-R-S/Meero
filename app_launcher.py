"""
Dynamic App Launcher for Windows.
Finds and opens any installed application by name using multiple strategies:
1. shutil.which() — finds executables on PATH
2. Windows Start Menu shortcuts (.lnk files)
3. Common install locations
"""

import glob
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import config

logger = logging.getLogger(__name__)

# Cache Start Menu shortcuts with TTL-based invalidation
_start_menu_cache = None
_start_menu_cache_time = 0.0
_START_MENU_CACHE_TTL = 3600  # 1 hour


def canonical_app(name):
    name = " ".join(name.casefold().split())
    return {
        "visual studio code": "vscode",
        "vs code": "vscode",
        "code": "vscode",
        "vlc media player": "vlc",
        "calc": "calculator",
        "microsoft paint": "paint",
    }.get(name, name)


def resolve_windows_app(name):
    name = canonical_app(name)
    system = {
        "notepad": config.NOTEPAD_PATH,
        "calculator": config.CALCULATOR_PATH,
        "paint": config.PAINT_PATH,
    }
    if name in system:
        path = Path(system[name])
        return path if path.is_file() else None
    layouts = {
        "vscode": [
            ("LOCALAPPDATA", "Programs/Microsoft VS Code/Code.exe"),
            ("ProgramFiles", "Microsoft VS Code/Code.exe"),
        ],
        "spotify": [
            ("APPDATA", "Spotify/Spotify.exe"),
            ("LOCALAPPDATA", "Microsoft/WindowsApps/Spotify.exe"),
        ],
        "vlc": [
            ("ProgramFiles", "VideoLAN/VLC/vlc.exe"),
            ("ProgramFiles(x86)", "VideoLAN/VLC/vlc.exe"),
        ],
    }
    for env, relative in layouts.get(name, ()):
        if not os.environ.get(env):
            continue
        root = Path(os.environ[env]).resolve()
        candidate = root / relative
        if candidate.is_file() and candidate.resolve().is_relative_to(root):
            return candidate
    if name == "vscode":
        # A registered Code installation can reside on a secondary drive.
        import winreg

        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(
                    hive, r"Software\Microsoft\Windows\CurrentVersion\App Paths\Code.exe"
                ) as key:
                    exe = Path(winreg.QueryValue(key, None).strip('"'))
                    if exe.is_absolute() and exe.name.lower() == "code.exe" and exe.is_file():
                        return exe
            except OSError:
                continue
    return None


def _normalized_allowlist(config_name):
    return {
        item.strip().lower() for item in getattr(config, config_name, ()) if item and item.strip()
    }


def is_app_allowed(app_name):
    """Return whether app launch is allowed by the launch allowlist."""
    allowed = _normalized_allowlist("APP_LAUNCH_ALLOWLIST")
    if getattr(config, "LOCAL_DESKTOP_MODE", False) and not allowed:
        return False
    if not allowed:
        return True
    return app_name.lower().strip() in allowed


def is_app_close_allowed(app_name):
    """Return whether app close is allowed by the close allowlist."""
    allowed = _normalized_allowlist("APP_CLOSE_ALLOWLIST")
    if getattr(config, "LOCAL_DESKTOP_MODE", False) and not allowed:
        return False
    if not allowed:
        return True
    return app_name.lower().strip() in allowed


def _blocked_message(app_name, action, config_name):
    return (
        False,
        f"{action.capitalize()} {app_name} is not allowed by {config_name}.",
    )


def _build_start_menu_cache():
    """Scan Start Menu folders for .lnk shortcut files."""
    global _start_menu_cache, _start_menu_cache_time
    if (
        _start_menu_cache is not None
        and (time.time() - _start_menu_cache_time) < _START_MENU_CACHE_TTL
    ):
        return _start_menu_cache

    _start_menu_cache = {}
    search_dirs = [
        os.path.join(
            os.environ.get("PROGRAMDATA", "C:\\ProgramData"),
            "Microsoft",
            "Windows",
            "Start Menu",
            "Programs",
        ),
        os.path.join(
            os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs"
        ),
    ]

    for search_dir in search_dirs:
        if not os.path.exists(search_dir):
            continue
        for lnk_file in glob.glob(os.path.join(search_dir, "**", "*.lnk"), recursive=True):
            # Use the shortcut filename (minus .lnk) as the app name
            name = os.path.splitext(os.path.basename(lnk_file))[0].lower()
            _start_menu_cache[name] = lnk_file

    logger.info("Start Menu cache built: %d shortcuts found", len(_start_menu_cache))
    _start_menu_cache_time = time.time()
    return _start_menu_cache


def _find_in_start_menu(app_name):
    """Find the best matching .lnk shortcut for the given app name."""
    cache = _build_start_menu_cache()
    app_lower = canonical_app(app_name)
    if not re.fullmatch(r"[a-z0-9][a-z0-9 _+.-]{0,127}", app_lower):
        return False, "Invalid application name."

    # 1. Exact match
    if app_lower in cache:
        return cache[app_lower]

    # 2. Partial match — app name is contained in shortcut name
    matches = [(name, path) for name, path in cache.items() if app_lower in name]
    if matches:
        # Prefer shortest name (most specific match)
        matches.sort(key=lambda x: len(x[0]))
        return matches[0][1]

    return None


def find_and_open_app(app_name):
    """
    Try to open an application by name. Returns (success, message).

    Strategy:
    1. Check PATH using shutil.which()
    2. Search Windows Start Menu shortcuts
    3. Try direct os.startfile() as last resort
    """
    app_lower = canonical_app(app_name)
    if not re.fullmatch(r"[a-z0-9][a-z0-9 _+.-]{0,127}", app_lower):
        return False, "Invalid application name."

    if not app_lower:
        return False, "I didn't catch the application name."

    if not is_app_allowed(app_lower):
        return _blocked_message(app_name, "opening", "APP_LAUNCH_ALLOWLIST")

    if (
        config.LOCAL_DESKTOP_MODE
        and os.name == "nt"
        and app_lower in {"vscode", "spotify", "vlc", "paint", "calculator", "notepad"}
    ):
        executable = resolve_windows_app(app_lower)
        if executable is None:
            return False, f"I couldn't locate a trusted installation of {app_lower}."
        try:
            subprocess.Popen(
                [str(executable)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            return True, f"Opening {app_lower}."
        except OSError:
            return False, f"I couldn't start {app_lower}."

    # Strategy 1: Check PATH (works for CLI tools, browsers, etc.)
    exe_path = shutil.which(app_lower)
    if exe_path:
        logger.info("Found '%s' on PATH: %s", app_name, exe_path)
        try:
            subprocess.Popen([exe_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, f"Opening {app_name}."
        except OSError:
            logger.exception("Failed to launch '%s' from PATH", app_name)

    # Strategy 2: Search Start Menu shortcuts
    lnk_path = _find_in_start_menu(app_lower)
    if lnk_path:
        logger.info("Found '%s' in Start Menu: %s", app_name, lnk_path)
        try:
            os.startfile(lnk_path)
            return True, f"Opening {app_name}."
        except OSError:
            logger.exception("Failed to open Start Menu shortcut for '%s'", app_name)

    # Strategy 3: Try common variations
    common_exes = {
        "chrome": "chrome.exe",
        "google chrome": "chrome.exe",
        "firefox": "firefox.exe",
        "edge": "msedge.exe",
        "word": "WINWORD.EXE",
        "excel": "EXCEL.EXE",
        "powerpoint": "POWERPNT.EXE",
        "outlook": "OUTLOOK.EXE",
        "teams": "ms-teams.exe",
        "spotify": "Spotify.exe",
        "discord": "Discord.exe",
        "vlc": "vlc.exe",
        "obs": "obs64.exe",
        "terminal": "wt.exe",
        "cmd": "cmd.exe",
        "powershell": "powershell.exe",
        "file explorer": "explorer.exe",
        "explorer": "explorer.exe",
        "task manager": "taskmgr.exe",
        "settings": "ms-settings:",
        "store": "ms-windows-store:",
        "snipping tool": "SnippingTool.exe",
    }

    if app_lower in common_exes:
        target = common_exes[app_lower]
        logger.info("Using common exe mapping: '%s' -> '%s'", app_name, target)
        try:
            if target.endswith(":"):
                # URI scheme (ms-settings:, etc.)
                os.startfile(target)
            else:
                exe = shutil.which(target)
                if exe:
                    subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                elif hasattr(os, "startfile"):
                    os.startfile(target)
                else:
                    return False, f"I couldn't find an application called {app_name}."
            return True, f"Opening {app_name}."
        except Exception:
            logger.exception("Failed to open '%s' via common mapping", app_name)

    return False, f"I couldn't find an application called {app_name}."


def single_window_pid(process_name):
    """Select a single visible main window. Refuse ambiguous multi-window apps."""
    import ctypes
    from ctypes import wintypes

    import psutil

    windows = []
    user32 = ctypes.windll.user32
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @callback
    def visit(hwnd, _):
        handle = wintypes.HWND(hwnd)
        if user32.IsWindowVisible(handle) and user32.GetWindowTextLengthW(handle):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
            try:
                process = psutil.Process(pid.value)
                if (
                    process.name().casefold() == process_name.casefold()
                    and process.username() == psutil.Process().username()
                ):
                    windows.append(process.pid)
            except psutil.Error:
                pass
        return True

    if not user32.EnumWindows(visit, 0) or len(windows) != 1:
        return None
    return windows[0]


def close_app_by_name(app_name):
    """
    Try to close an application by name using taskkill.
    Returns (success, message).
    """
    app_lower = canonical_app(app_name)
    if not re.fullmatch(r"[a-z0-9][a-z0-9 _+.-]{0,127}", app_lower):
        return False, "Invalid application name."

    if not app_lower:
        return False, "I didn't catch the application name."

    if not is_app_close_allowed(app_lower):
        return _blocked_message(app_name, "closing", "APP_CLOSE_ALLOWLIST")

    # Map common names to process names
    process_map = {
        "chrome": "chrome.exe",
        "google chrome": "chrome.exe",
        "firefox": "firefox.exe",
        "edge": "msedge.exe",
        "word": "WINWORD.EXE",
        "excel": "EXCEL.EXE",
        "powerpoint": "POWERPNT.EXE",
        "outlook": "OUTLOOK.EXE",
        "spotify": "Spotify.exe",
        "discord": "Discord.exe",
        "vlc": "vlc.exe",
        "obs": "obs64.exe",
        "notepad": "notepad.exe",
        "calculator": "CalculatorApp.exe",
        "paint": "mspaint.exe",
        "teams": "ms-teams.exe",
        "terminal": "WindowsTerminal.exe",
        "vscode": "Code.exe",
        "code": "Code.exe",
        "visual studio code": "Code.exe",
    }

    process_name = process_map.get(app_lower)

    if not process_name:
        # In LOCAL_DESKTOP_MODE, block arbitrary process names from voice input
        # UNLESS the app is explicitly present in APP_CLOSE_ALLOWLIST.
        explicitly_allowlisted = app_lower in _normalized_allowlist("APP_CLOSE_ALLOWLIST")
        if getattr(config, "LOCAL_DESKTOP_MODE", False) and not explicitly_allowlisted:
            return False, f"Closing {app_name} is not in the known process list."
        # Fall back to constructing the process name (either allowlisted or non-desktop mode)
        process_name = app_lower if app_lower.endswith(".exe") else f"{app_lower}.exe"
        if not explicitly_allowlisted:
            logger.warning("Using unverified process name '%s' from user input", process_name)

    force_close = app_lower in _normalized_allowlist("APP_FORCE_CLOSE_ALLOWLIST")

    pid = single_window_pid(process_name)
    if not pid:
        return False, "I could not identify a single application window to close."
    executable = os.path.join(
        os.environ.get("SystemRoot", "C:\\Windows"), "System32", "taskkill.exe"
    )
    taskkill_args = [executable, "/pid", str(pid)]
    if force_close:
        taskkill_args.insert(1, "/f")

    try:
        result = subprocess.run(
            taskkill_args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=getattr(config, "DESKTOP_SUBPROCESS_TIMEOUT_SECONDS", 5),
        )
    except FileNotFoundError:
        logger.warning("taskkill command not found on this platform")
        return False, "Process termination utility not found on this system."
    except subprocess.TimeoutExpired:
        logger.warning("taskkill timed out for an allowed application")
        return False, "Closing the application timed out."

    if result.returncode == 0:
        return True, f"Requested closing {app_name}. Check for any save prompts."
    else:
        logger.warning("taskkill failed for '%s': %s", process_name, result.stderr.strip())
        return False, f"I couldn't close {app_name}. It may not be running."
