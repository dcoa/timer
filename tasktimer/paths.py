"""Filesystem locations, following the XDG base directory spec."""

import os
from pathlib import Path

APP_ID = "dev.local.tasktimer"
APP_NAME = "tasktimer"


def _is_snap_confined(path):
    """Whether a path lives inside a snap's private per-revision directory.

    Snap-confined terminals (VS Code, for one) export XDG_DATA_HOME and XDG_CONFIG_HOME
    pointing at ~/snap/<app>/<revision>/. Honouring those would put the database
    somewhere the app cannot find when it is started any other way — and a revision bump
    would silently orphan it. The result would be several databases holding different
    slices of the user's history, so these values are ignored rather than trusted.
    """
    try:
        resolved = Path(path).expanduser().resolve()
    except (OSError, RuntimeError):
        return False
    parts = resolved.parts
    if "snap" not in parts:
        return False
    return resolved.is_relative_to(Path.home() / "snap") or str(resolved).startswith("/snap/")


def _xdg(env_var, default):
    value = os.environ.get(env_var)
    if value and not _is_snap_confined(value):
        base = Path(value)
    else:
        base = Path.home() / default
    return base / APP_NAME


def data_dir():
    d = _xdg("XDG_DATA_HOME", ".local/share")
    d.mkdir(parents=True, exist_ok=True)
    return d


def config_dir():
    d = _xdg("XDG_CONFIG_HOME", ".config")
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path():
    # Overridable so tests can point at a temp file.
    override = os.environ.get("TASKTIMER_DB")
    return Path(override) if override else data_dir() / "tasktimer.db"


def config_path():
    override = os.environ.get("TASKTIMER_CONFIG")
    return Path(override) if override else config_dir() / "config.json"


def style_path():
    return Path(__file__).with_name("style.css")
