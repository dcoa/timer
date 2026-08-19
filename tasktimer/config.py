"""User preferences, persisted as JSON.

Unknown keys in the file are preserved, and missing keys fall back to DEFAULTS, so an
older config keeps working after an upgrade adds a setting.
"""

import json

from . import paths

DEFAULTS = {
    # Widget placement; None means "bottom-right corner on first run".
    "window_x": None,
    "window_y": None,
    "opacity": 0.92,
    "compact_time": False,

    # Nudge 1 — idle while a timer runs.
    "idle_enabled": True,
    "idle_threshold_secs": 600,

    # Nudge 2 — active but not tracking.
    "reminder_enabled": True,
    "reminder_after_secs": 900,
    "reminder_repeat_secs": 900,

    # Nudge 3 — countdown alarm.
    "pomodoro_enabled": True,
    "pomodoro_default_mins": 25,
    "alarm_sound": "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga",

    # Nudge 4 — end-of-day summary.
    "eod_enabled": True,
    "eod_hour": 18,
    "eod_minute": 0,

    # Treat the user as "at the desk" below this idle level.
    "active_idle_secs": 60,
    # A running entry whose heartbeat is older than this is treated as a crash.
    "stale_heartbeat_secs": 120,
}


class Config:
    def __init__(self, path=None):
        self.path = path or paths.config_path()
        self._data = dict(DEFAULTS)
        self.load()

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                stored = json.load(fh)
            if isinstance(stored, dict):
                self._data.update(stored)
        except FileNotFoundError:
            pass
        except (json.JSONDecodeError, OSError) as exc:
            # A corrupt config must never stop the app from starting.
            print(f"tasktimer: ignoring unreadable config {self.path}: {exc}")

    def save(self):
        tmp = self.path.with_suffix(".json.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._data, fh, indent=2, sort_keys=True)
            tmp.replace(self.path)
        except OSError as exc:
            print(f"tasktimer: could not save config: {exc}")

    def get(self, key, default=None):
        return self._data.get(key, DEFAULTS.get(key, default))

    def set(self, key, value):
        self._data[key] = value

    def update(self, values):
        self._data.update(values)

    def __getitem__(self, key):
        return self.get(key)

    def __setitem__(self, key, value):
        self.set(key, value)
