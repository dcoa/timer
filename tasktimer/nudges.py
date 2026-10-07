"""The four nudges.

All four run off a single 15-second tick rather than four separate timers, so their
decisions are made against one consistent view of "now" and idleness.

  1. Idle while tracking    — catches "forgot to stop"
  2. Active but not tracking — catches "forgot to start"
  3. Countdown elapsed       — the pomodoro alarm
  4. End-of-day summary      — a last chance to fix the day's record
"""

import datetime as dt

from .gtkinit import GLib

from . import clock, db, idle, notify

TICK_SECONDS = 15


class Nudges:
    def __init__(self, app):
        self.app = app
        self.config = app.config
        self.tracker = app.tracker
        self.conn = app.conn

        self._idle_notified = False
        # The open idle episode: shared with that notification's buttons so a click
        # that comes after the user has returned knows when they actually came back.
        self._idle_episode = None
        self._reminder_last_sent = None
        self._not_tracking_since = None
        self._alarm_fired_for_entry = None
        self._eod_sent_for_date = None
        self._flash_source = None
        self._flash_state = False

        self._source = GLib.timeout_add_seconds(TICK_SECONDS, self._tick)

    def stop(self):
        for source in (self._source, self._flash_source):
            if source:
                GLib.source_remove(source)
        self._source = self._flash_source = None

    # --- main loop ---

    def _tick(self):
        try:
            idle_secs = idle.idle_seconds()
            now = clock.now()
            self._check_idle(idle_secs, now)
            self._check_not_tracking(idle_secs, now)
            self._check_countdown()
            self._check_end_of_day(now)
        except Exception as exc:  # never let a nudge kill the tick
            print(f"tasktimer: nudge tick failed: {exc}")
        return True

    # --- 1. idle while tracking ---

    def _check_idle(self, idle_secs, now):
        if not self.config.get("idle_enabled") or not idle.is_available():
            return

        running = self.tracker.current
        if not running:
            self._idle_notified = False
            self._idle_episode = None
            return

        threshold = self.config.get("idle_threshold_secs")
        if idle_secs < threshold:
            self._idle_notified = False   # user came back; re-arm for next time
            if self._idle_episode is not None:
                self._idle_episode["resumed_at"] = now - dt.timedelta(seconds=idle_secs)
                self._idle_episode = None
            return
        if self._idle_notified:
            return
        self._idle_notified = True

        idle_started = now - dt.timedelta(seconds=idle_secs)
        episode = self._idle_episode = {"resumed_at": None}
        entry_id = running["id"]
        label = f"{running['project_name']} · {running['task_name']}"
        idle_text = clock.format_hours(idle_secs)
        since = clock.to_local(idle_started).strftime("%H:%M")

        def keep():
            pass  # the timer simply keeps running

        def discard():
            # Only act if the same entry is still the running one — the user may have
            # switched tasks between the notification appearing and being clicked.
            current = self.tracker.current
            if current and current["id"] == entry_id:
                # Clicked while still away: the click itself is the return.
                self.tracker.skip_idle(idle_started, episode["resumed_at"])

        def discard_and_stop():
            current = self.tracker.current
            if current and current["id"] == entry_id:
                self.tracker.discard_idle(idle_started)

        notify.send(
            "Still tracking, but you have been away",
            f"<b>{GLib.markup_escape_text(label)}</b> has been running while idle for "
            f"{idle_text} (since {since}).",
            actions=(
                ("Keep time", keep),
                (f"Discard idle ({idle_text})", discard),
                ("Discard & stop", discard_and_stop),
            ),
            urgency="normal",
            icon="appointment-missed-symbolic",
            timeout=0,  # stays until answered; the answer is the whole point
        )

    # --- 2. active but not tracking ---

    def _check_not_tracking(self, idle_secs, now):
        if not self.config.get("reminder_enabled"):
            return

        if self.tracker.is_running:
            self._not_tracking_since = None
            return

        # Only nag someone who is actually at the desk.
        if idle.is_available() and idle_secs > self.config.get("active_idle_secs"):
            self._not_tracking_since = None
            return

        if self._not_tracking_since is None:
            self._not_tracking_since = now
            return

        untracked = (now - self._not_tracking_since).total_seconds()
        if untracked < self.config.get("reminder_after_secs"):
            return
        if self._reminder_last_sent is not None:
            since_last = (now - self._reminder_last_sent).total_seconds()
            if since_last < self.config.get("reminder_repeat_secs"):
                return
        self._reminder_last_sent = now

        # The most recent task gets a one-click choice between counting the untracked
        # stretch (starting back where the work began) and starting from now; anything
        # else goes through the picker, which offers the same choice as a checkbox.
        since = self._not_tracking_since
        untracked_text = clock.format_hours(untracked)
        actions = []
        recent = db.recent_tasks(self.conn, limit=1)
        if recent:
            task_id = recent[0]["id"]
            task = recent[0]
            label = f"{task['project_name']} · {task['name']}"
            actions.append(
                (f"{label} · count {untracked_text}",
                 lambda: self.tracker.start_since(task_id, since))
            )
            actions.append(
                (f"{label} · from now", lambda: self.tracker.start(task_id))
            )
        actions.append(("Choose…", lambda: self.app.show_picker_from_nudge(since)))

        started = clock.to_local(since).strftime("%H:%M")
        notify.send(
            "Not tracking anything",
            f"You have been working for {untracked_text} without a timer "
            f"(since {started}).",
            actions=tuple(actions),
            urgency="normal",
            icon="alarm-symbolic",
            timeout=0,
        )

    # --- 3. countdown elapsed ---

    def _check_countdown(self):
        if not self.config.get("pomodoro_enabled"):
            return

        running = self.tracker.current
        if not running or not running["target_secs"]:
            if self._alarm_fired_for_entry is not None:
                self._stop_flashing()
                self._alarm_fired_for_entry = None
            return

        entry_id = running["id"]
        remaining = self.tracker.remaining()
        if remaining is None or remaining > 0:
            # Target was extended past now, so re-arm the alarm for this entry.
            if self._alarm_fired_for_entry == entry_id:
                self._stop_flashing()
                self._alarm_fired_for_entry = None
            return

        if self._alarm_fired_for_entry == entry_id:
            return
        self._alarm_fired_for_entry = entry_id

        label = f"{running['project_name']} · {running['task_name']}"
        target_mins = int(running["target_secs"] // 60)

        def stop_timer():
            self._stop_flashing()
            current = self.tracker.current
            if current and current["id"] == entry_id:
                self.tracker.stop()

        def extend():
            self._stop_flashing()
            current = self.tracker.current
            if current and current["id"] == entry_id:
                self.tracker.extend_target(5 * 60)

        def dismiss():
            self._stop_flashing()
            current = self.tracker.current
            if current and current["id"] == entry_id:
                self.tracker.set_target(None)

        notify.send(
            f"{target_mins} minutes are up",
            f"<b>{GLib.markup_escape_text(label)}</b> — the timer is still running.",
            actions=(("Stop timer", stop_timer), ("+5 min", extend), ("Dismiss", dismiss)),
            urgency="critical",
            icon="alarm-symbolic",
            timeout=0,
        )
        notify.play_sound(self.config.get("alarm_sound"))
        self._start_flashing()

    def _start_flashing(self):
        if self._flash_source:
            return

        def blink():
            self._flash_state = not self._flash_state
            self.app.widget.flash(self._flash_state)
            return True

        self._flash_source = GLib.timeout_add(600, blink)

    def _stop_flashing(self):
        if self._flash_source:
            GLib.source_remove(self._flash_source)
            self._flash_source = None
        self._flash_state = False
        if self.app.widget:
            self.app.widget.flash(False)

    # --- 4. end-of-day summary ---

    def _check_end_of_day(self, now):
        if not self.config.get("eod_enabled"):
            return

        local = clock.to_local(now)
        today = local.date()
        if self._eod_sent_for_date == today:
            return

        target = local.replace(
            hour=int(self.config.get("eod_hour")),
            minute=int(self.config.get("eod_minute")),
            second=0,
            microsecond=0,
        )
        if local < target:
            return
        # Do not fire a summary for a moment long past — e.g. the app starting at 23:00.
        if (local - target).total_seconds() > 3600:
            self._eod_sent_for_date = today
            return
        self._eod_sent_for_date = today

        start, end = clock.local_day_bounds()
        totals = db.totals_by_project(self.conn, start, end)
        running = self.tracker.current

        tracked = sum(item["seconds"] for item in totals)
        if running:
            tracked += db.entry_duration(running)

        if not totals and not running:
            lines = ["No time tracked today."]
        else:
            lines = [
                f"{GLib.markup_escape_text(item['project'])} — "
                f"{clock.format_hours(item['seconds'])}"
                for item in totals
            ]
            lines.append(f"<b>Total {clock.format_hours(tracked)}</b>")

        actions = []
        if running:
            label = f"{running['project_name']} · {running['task_name']}"
            lines.append(
                f"\n⚠ <b>{GLib.markup_escape_text(label)}</b> is still running."
            )
            actions.append(("Stop it", lambda: self.tracker.stop()))
        actions.append(("Open reports", lambda: self.app.show_reports()))

        notify.send(
            f"Today: {clock.format_hours(tracked)}",
            "\n".join(lines),
            actions=tuple(actions),
            urgency="normal",
            icon="document-open-recent-symbolic",
            timeout=0,
        )
