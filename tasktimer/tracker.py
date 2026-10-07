"""The timer state machine.

Deliberately free of any GTK import so it can be exercised headlessly. Callers subscribe
to `on_change` to refresh the UI.
"""

from . import clock, db

# What startup found in the database.
RECOVERY_NONE = "none"        # nothing was running
RECOVERY_RESUMED = "resumed"  # heartbeat was fresh; the timer simply keeps going
RECOVERY_STALE = "stale"      # heartbeat is old; the app likely crashed or the PC rebooted


class Tracker:
    def __init__(self, conn, config):
        self.conn = conn
        self.config = config
        self._listeners = []

    # --- observers ---

    def subscribe(self, callback):
        self._listeners.append(callback)

    def _notify(self):
        for callback in list(self._listeners):
            callback()

    # --- state ---

    @property
    def current(self):
        """The running entry row, or None."""
        return db.running_entry(self.conn)

    @property
    def is_running(self):
        return self.current is not None

    def elapsed(self):
        """Seconds on the running timer, or 0 when stopped."""
        entry = self.current
        return db.entry_duration(entry) if entry else 0

    def remaining(self):
        """Seconds left on the countdown, or None when no target is set."""
        entry = self.current
        if not entry or not entry["target_secs"]:
            return None
        return entry["target_secs"] - db.entry_duration(entry)

    # --- transitions ---

    def start(self, task_id, started_at=None, target_secs=None):
        """Start tracking a task, closing any timer already running.

        Switching tasks is a single logical operation: the previous entry is closed at
        exactly the moment the new one opens, so no time is double-counted or lost.
        """
        moment = started_at or clock.now()
        running = self.current
        if running:
            if running["task_id"] == task_id:
                return running["id"]
            db.close_entry(self.conn, running["id"], moment)
        entry_id = db.start_entry(self.conn, task_id, moment, target_secs)
        self._notify()
        return entry_id

    def start_since(self, task_id, since):
        """Start a task backdated to `since`, when untracked work began.

        The start never reaches back into the previous entry, so recovered time cannot
        overlap time already tracked. If a timer is running by now, this is a plain
        switch at the current moment — backdating would rewrite that timer's end.
        """
        if since is None or self.is_running:
            return self.start(task_id)
        last_end = db.last_ended_at(self.conn)
        if last_end is not None:
            since = max(since, last_end)
        return self.start(task_id, started_at=min(since, clock.now()))

    def stop(self, ended_at=None):
        """Stop the running timer. Returns the closed entry id, or None."""
        running = self.current
        if not running:
            return None
        moment = ended_at or clock.now()
        # Guard against a clock skew or a caller passing a time before the start.
        started = clock.from_iso(running["started_at"])
        if moment < started:
            moment = started
        db.close_entry(self.conn, running["id"], moment)
        self._notify()
        return running["id"]

    def toggle(self, fallback_task_id=None):
        """Stop if running; otherwise start the given (or most recent) task."""
        if self.is_running:
            self.stop()
            return
        task_id = fallback_task_id
        if task_id is None:
            recent = db.recent_tasks(self.conn, limit=1)
            task_id = recent[0]["id"] if recent else None
        if task_id is not None:
            self.start(task_id)

    def discard_idle(self, idle_started_at):
        """Close the running entry at the moment the user went idle.

        If idleness began before the entry did, the entry holds no real work at all and
        is deleted rather than left as a zero-length record.
        """
        running = self.current
        if not running:
            return None
        started = clock.from_iso(running["started_at"])
        if idle_started_at <= started:
            db.delete_entry(self.conn, running["id"])
            self._notify()
            return None
        db.close_entry(self.conn, running["id"], idle_started_at)
        self._notify()
        return running["id"]

    def skip_idle(self, idle_started_at, resumed_at=None):
        """Cut an idle gap out of the running entry while leaving the timer running.

        The entry is closed where idleness began and the same task reopens at
        `resumed_at` (default: now), so the gap is simply untracked. A countdown carries
        over with only what was left of it. Returns the new running entry id.
        """
        running = self.current
        if not running:
            return None
        now = clock.now()
        started = clock.from_iso(running["started_at"])
        resumed = min(max(resumed_at or now, idle_started_at, started), now)

        target = running["target_secs"]
        if idle_started_at <= started:
            db.delete_entry(self.conn, running["id"])
        else:
            db.close_entry(self.conn, running["id"], idle_started_at)
            if target:
                worked = int((idle_started_at - started).total_seconds())
                target = target - worked if target > worked else None

        entry_id = db.start_entry(self.conn, running["task_id"], resumed, target)
        self._notify()
        return entry_id

    def set_target(self, target_secs):
        """Attach or clear a countdown on the running entry."""
        running = self.current
        if not running:
            return
        db.set_entry_target(self.conn, running["id"], target_secs)
        self._notify()

    def extend_target(self, extra_secs):
        running = self.current
        if not running:
            return
        base = running["target_secs"] or db.entry_duration(running)
        db.set_entry_target(self.conn, running["id"], base + extra_secs)
        self._notify()

    # --- liveness ---

    def heartbeat(self):
        """Record that the app is alive, so a crash can be distinguished from a stop."""
        running = self.current
        if running:
            db.touch_entry(self.conn, running["id"], clock.now())

    def check_recovery(self):
        """Classify what startup found. Returns (status, entry, last_seen)."""
        running = self.current
        if not running:
            return RECOVERY_NONE, None, None
        last_seen = clock.from_iso(running["last_seen_at"]) or clock.from_iso(
            running["started_at"]
        )
        gap = (clock.now() - last_seen).total_seconds()
        if gap <= self.config.get("stale_heartbeat_secs"):
            return RECOVERY_RESUMED, running, last_seen
        return RECOVERY_STALE, running, last_seen

    def close_stale(self, entry_id, ended_at):
        """Resolve a crashed timer by closing it at its last known-alive moment."""
        entry = db.get_entry(self.conn, entry_id)
        if not entry or entry["ended_at"]:
            return
        started = clock.from_iso(entry["started_at"])
        db.close_entry(self.conn, entry_id, max(ended_at, started))
        self._notify()
