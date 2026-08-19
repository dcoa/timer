"""Desktop notifications with action buttons, plus the alarm sound.

libnotify invokes action callbacks asynchronously, so a Notification that goes out of
scope takes its callbacks with it and the buttons silently do nothing. Every notification
with pending actions is therefore held in `_live` until it closes.
"""

import os
import shutil
import subprocess

from .gtkinit import GLib, Notify

APP_NAME = "Task Timer"

URGENCY = {
    "low": Notify.Urgency.LOW,
    "normal": Notify.Urgency.NORMAL,
    "critical": Notify.Urgency.CRITICAL,
}

_live = {}
_initialised = False
_counter = 0


def init():
    global _initialised
    if not _initialised:
        Notify.init(APP_NAME)
        _initialised = True


def shutdown():
    for notification in list(_live.values()):
        try:
            notification.close()
        except GLib.Error:
            pass
    _live.clear()
    if _initialised:
        Notify.uninit()


def send(summary, body="", actions=(), urgency="normal", icon="alarm-symbolic",
         timeout=None):
    """Show a notification.

    `actions` is a sequence of (label, callback) pairs; each callback takes no arguments.
    Returns the Notify.Notification, or None if the daemon is unreachable.
    """
    global _counter
    init()

    notification = Notify.Notification.new(summary, body, icon)
    notification.set_urgency(URGENCY.get(urgency, Notify.Urgency.NORMAL))
    if timeout is not None:
        notification.set_timeout(timeout)
    # Lets the shell replace an earlier notification of the same kind rather than stacking.
    notification.set_hint("desktop-entry", GLib.Variant("s", "tasktimer"))

    _counter += 1
    key = _counter

    for index, (label, callback) in enumerate(actions):
        action_id = f"action-{index}"

        def invoke(_notification, _action, _data=None, _callback=callback):
            try:
                _callback()
            finally:
                _drop(key)

        notification.add_action(action_id, label, invoke, None)

    def closed(_notification):
        _drop(key)

    notification.connect("closed", closed)

    try:
        notification.show()
    except GLib.Error as exc:
        print(f"tasktimer: notification failed: {exc}")
        return None

    if actions:
        _live[key] = notification
    return notification


def _drop(key):
    _live.pop(key, None)


def play_sound(path):
    """Play an alarm sound, preferring canberra and falling back to paplay."""
    if not path or not os.path.exists(path):
        return
    for command in (["canberra-gtk-play", "-f", path], ["paplay", path]):
        if shutil.which(command[0]):
            try:
                subprocess.Popen(
                    command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
                return
            except OSError:
                continue
