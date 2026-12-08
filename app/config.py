"""
config.py - Application constants, data locations and persisted settings
for VU3INI CommMate.

Data location
-------------
* Installed mode (default): %APPDATA%\\VU3INI-CommMate  (settings, auth, reports, logs)
                            %LOCALAPPDATA%\\VU3INI-CommMate\\wa_session (browser profile)
* Portable mode: if a file named ``portable.flag`` sits next to the .exe, every
  file is kept in a ``data`` folder beside the executable instead.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

APP_NAME = "VU3INI CommMate"
APP_ID = "VU3INI-CommMate"
AUTHOR = "Sasanka Boruah"
AUTHOR_CALLSIGN = "VU3INI"
CONTACT_EMAIL = "hamvu3ini@gmail.com"
UPDATE_REPO = "hamvu3ini/VU3INI-CommMate"          # GitHub owner/repo used for update checks

# Version and build date are written into _version.py by build.py.
try:
    from _version import APP_VERSION, BUILD_DATE  # type: ignore
except ImportError:  # running from source
    APP_VERSION, BUILD_DATE = "1.0.0", ""
VERSION_LABEL = f"v{APP_VERSION}" + ("" if BUILD_DATE else " (dev)")

# Where Playwright finds its browser. Windows: the bundled Chromium is used directly and
# Playwright's own copy is only a fallback ("0" = inside the playwright package).
# macOS app bundle: the build copies Playwright's Chromium to
# "VU3INI CommMate.app/Contents/Resources/ms-playwright" (signatures kept intact).
if sys.platform == "darwin" and getattr(sys, "frozen", False):
    _mac_browsers = Path(sys.executable).resolve().parent.parent / "Resources" / "ms-playwright"
    if _mac_browsers.is_dir():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(_mac_browsers)
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "0")


def app_dir() -> Path:
    """Folder containing the executable (frozen) or this source file."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_path(relative: str) -> Path:
    """Path to a bundled read-only resource (works in dev and PyInstaller)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / relative


IS_PORTABLE = (app_dir() / "portable.flag").exists()
IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"


def bundled_chromium() -> Path | None:
    """chrome.exe shipped with the app (browser/chromium), if present."""
    if IS_MAC:
        exe = "Chromium.app/Contents/MacOS/Chromium"
    else:
        exe = "chrome.exe" if IS_WINDOWS else "chrome"
    for c in (resource_path(f"browser/chromium/{exe}"),
              app_dir() / "browser" / "chromium" / exe,
              Path(__file__).resolve().parent.parent / "browser" / "chromium" / exe):
        if c.is_file():
            return c
    return None


def _root(env_var: str) -> Path:
    if IS_PORTABLE:
        root = app_dir() / "data"
    elif IS_MAC:
        root = Path.home() / "Library" / "Application Support" / APP_ID
    elif IS_WINDOWS:
        root = Path(os.environ.get(env_var) or Path.home() / "AppData" / "Roaming") / APP_ID
    else:  # Linux (development and tests)
        root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / APP_ID
    root.mkdir(parents=True, exist_ok=True)
    return root


DATA_DIR = _root("APPDATA")
LOCAL_DIR = _root("LOCALAPPDATA")
SESSION_DIR = LOCAL_DIR / "wa_session"
PAIRED_FLAG = LOCAL_DIR / "paired.flag"
AUTH_FILE = DATA_DIR / "auth.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
ACCOUNTS_FILE = DATA_DIR / "email_account.json"
SELECTORS_FILE = DATA_DIR / "selectors.json"
LOG_DIR = DATA_DIR / "logs"
DEFAULT_REPORTS_DIR = DATA_DIR / "reports"
for _d in (LOG_DIR, DEFAULT_REPORTS_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def migrate_from_wamultisender() -> list[str]:
    """One-time import of data from the old 'WhatsApp Multi-Sender Utility'.
    Copies only when the new folders are still empty. Returns what was copied."""
    if IS_PORTABLE or os.name != "nt":
        return []
    copied: list[str] = []
    old_roam = Path(os.environ.get("APPDATA", "")) / "WAMultiSender"
    old_local = Path(os.environ.get("LOCALAPPDATA", "")) / "WAMultiSender"
    try:
        if old_roam.is_dir() and not AUTH_FILE.exists():
            for name in ("auth.json", "settings.json", "selectors.json"):
                src = old_roam / name
                if src.is_file():
                    shutil.copy2(src, DATA_DIR / name)
                    copied.append(name)
        if (old_local / "wa_session").is_dir() and not SESSION_DIR.exists():
            shutil.copytree(old_local / "wa_session", SESSION_DIR)
            copied.append("WhatsApp session")
            if (old_local / "paired.flag").is_file():
                shutil.copy2(old_local / "paired.flag", PAIRED_FLAG)
    except OSError:
        pass
    return copied


def atomic_write_text(path: Path, text: str) -> None:
    """Write a file atomically so a crash never leaves it half-written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


TIMESTAMP_FORMATS = {
    "%Y-%m-%d %H:%M:%S": "2026-12-08 14:05:09 (ISO style)",
    "%d-%m-%Y %H:%M:%S": "08-12-2026 14:05:09 (day first)",
    "%d/%m/%Y %I:%M:%S %p": "08/12/2026 02:05:09 PM (12-hour)",
    "%m/%d/%Y %I:%M:%S %p": "12/08/2026 02:05:09 PM (US)",
    "%d %b %Y, %H:%M": "08 Dec 2026, 14:05",
    "%Y-%m-%dT%H:%M:%S%z": "2026-12-08T14:05:09+0530 (ISO 8601 with zone)",
}

# Every user-changeable option, with its default. The Preferences window edits
# these; unknown keys in settings.json are ignored and missing ones fall back here.
DEFAULT_SETTINGS: dict = {
    # appearance
    "theme": "system",                 # system | light | dark
    "accent": "#00a884",
    "ui_font_family": "",              # "" = Windows default (Segoe UI)
    "ui_font_size": 10,
    "editor_font_family": "",
    "editor_font_size": 11,
    "show_info_icons": True,
    # behaviour
    "confirm_before_send": True,
    "sound_on_finish": True,
    "restore_last_tab": True,
    "last_tab": 0,
    "auto_lock_minutes": 0,            # 0 = never
    "show_credits_splash": True,
    # language & region
    "ui_language": "en",
    "default_region": "IN",
    "phone_display": "international",  # international | e164
    "timestamp_format": "%Y-%m-%d %H:%M:%S",
    # folders
    "reports_dir": "",                 # "" = default inside data folder
    "import_dir": "",
    "attachments_dir": "",
    "auto_save_report": True,
    "report_name_pattern": "{channel}_report_{date}_{time}",
    # whatsapp
    "delay_min": 8,
    "delay_max": 20,
    "batch_size": 25,
    "batch_break_min": 120,
    "batch_break_max": 300,
    "send_timeout": 90,
    "browser": "bundled",              # bundled | msedge
    "show_browser": False,
    "compute_device": "auto",          # auto (GPU, CPU fallback) | gpu | cpu
    "skip_duplicates": True,
    "auto_pause_failures": 3,
    # email
    "email_delay_min": 10,
    "email_delay_max": 30,
    "email_per_hour": 60,              # 0 = no cap
    "email_batch_size": 50,
    "email_batch_break_min": 120,
    "email_batch_break_max": 300,
    "email_timeout": 60,
    "email_plain_alternative": True,
    "email_optout_footer": False,
    "email_optout_text": "If you would rather not receive these emails, reply with STOP.",
    "email_list_unsubscribe": True,
    "email_save_to_sent": True,
    "email_max_attachment_mb": 20,
    # updates
    "check_updates_on_start": False,
    "last_update_check": "",
    # logging
    "log_level": "INFO",
}


def _same_kind(default, value) -> bool:
    """Accept a stored value only if it has the same kind as the default."""
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, type(default))


class Settings:
    """Thread-safe JSON-backed settings store."""

    def __init__(self, path: Path = SETTINGS_FILE):
        self._path = path
        self._lock = threading.RLock()
        self._data = dict(DEFAULT_SETTINGS)
        self.load()

    def load(self) -> None:
        with self._lock:
            try:
                stored = json.loads(self._path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return
            except (OSError, ValueError):
                return                    # corrupt file: keep defaults
            if isinstance(stored, dict):
                for k, v in stored.items():
                    if k in DEFAULT_SETTINGS and _same_kind(DEFAULT_SETTINGS[k], v):
                        self._data[k] = v

    def save(self) -> None:
        with self._lock:
            atomic_write_text(self._path, json.dumps(self._data, indent=2))

    def get(self, key: str):
        with self._lock:
            return self._data.get(key, DEFAULT_SETTINGS.get(key))

    def set(self, key: str, value, save: bool = True) -> None:
        if key not in DEFAULT_SETTINGS:
            raise KeyError(key)
        with self._lock:
            self._data[key] = value
            if save:
                self.save()

    def reset(self) -> None:
        with self._lock:
            self._data = dict(DEFAULT_SETTINGS)
            self.save()

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._data)

    # ---- folder helpers
    def folder(self, key: str) -> Path:
        """Resolved folder for reports_dir / import_dir / attachments_dir."""
        value = (self.get(key) or "").strip()
        if value:
            return Path(value)
        if key == "reports_dir":
            return DEFAULT_REPORTS_DIR
        return Path.home()

    def fmt_time(self, dt) -> str:
        fmt = self.get("timestamp_format")
        if fmt not in TIMESTAMP_FORMATS:
            fmt = DEFAULT_SETTINGS["timestamp_format"]
        return dt.astimezone().strftime(fmt) if "%z" in fmt else dt.strftime(fmt)
