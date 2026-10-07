"""Tests for the four nudges.

The idle source and the notification transport are both replaced with fakes, so each
nudge's decision — and the effect of clicking its buttons — is verified without a
desktop, a notification daemon, or any waiting.
"""

import datetime as dt
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

UTC = dt.timezone.utc


class FakeNotification:
    """Captures one posted notification and exposes its buttons by label."""

    def __init__(self, summary, body, actions):
        self.summary = summary
        self.body = body
        self.actions = list(actions)

    def labels(self):
        return [label for label, _ in self.actions]

    def click(self, fragment):
        for label, callback in self.actions:
            if fragment.lower() in label.lower():
                callback()
                return True
        raise AssertionError(f"no button matching {fragment!r} in {self.labels()}")


class NudgeTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["TASKTIMER_DB"] = str(Path(self.tmp.name) / "t.db")
        os.environ["TASKTIMER_CONFIG"] = str(Path(self.tmp.name) / "c.json")

        from tasktimer import clock, config, db, idle, notify, tracker
        from tasktimer.nudges import Nudges

        self.clock, self.db, self.notify_mod, self.idle_mod = clock, db, notify, idle

        self.fake_now = dt.datetime(2026, 8, 7, 9, 0, 0, tzinfo=UTC)
        clock.set_now_hook(lambda: self.fake_now)

        self.conn = db.connect()
        self.cfg = config.Config()
        self.tracker = tracker.Tracker(self.conn, self.cfg)

        self.project = db.create_project(self.conn, "Acme")
        self.task_a = db.create_task(self.conn, self.project, "Wireframes")
        self.task_b = db.create_task(self.conn, self.project, "Client call")

        # --- fakes ---
        self.posted = []
        self.sounds = []
        self.idle_value = 0.0

        notify.send = lambda summary, body="", actions=(), **kw: self.posted.append(
            FakeNotification(summary, body, actions)
        )
        notify.play_sound = lambda path: self.sounds.append(path)
        idle.idle_seconds = lambda: self.idle_value
        idle.is_available = lambda: True

        outer = self

        class FakeWidget:
            flashes = []

            def flash(self, on):
                outer.flashes = getattr(outer, "flashes", [])
                outer.flashes.append(on)

        class FakeApp:
            config = self.cfg
            tracker = self.tracker
            conn = self.conn
            widget = FakeWidget()

            def show_picker_from_nudge(self, started_at=None):
                outer.picker_opened = True
                outer.picker_started_at = started_at

            def show_reports(self):
                outer.reports_opened = True

        self.picker_opened = False
        self.reports_opened = False
        self.app = FakeApp()
        self.nudges = Nudges(self.app)

        # Every nudge is off by default and each test switches on only the one it
        # exercises. Otherwise results depend on the machine's timezone: a fixed UTC
        # instant lands after the end-of-day hour in some zones and before it in others,
        # so that summary would leak into unrelated assertions.
        for key in ("idle_enabled", "reminder_enabled", "pomodoro_enabled", "eod_enabled"):
            self.cfg.set(key, False)

    def tearDown(self):
        self.nudges.stop()
        self.clock.set_now_hook(None)
        self.conn.close()
        self.tmp.cleanup()
        for key in ("TASKTIMER_DB", "TASKTIMER_CONFIG"):
            os.environ.pop(key, None)

    def advance(self, **kwargs):
        self.fake_now = self.fake_now + dt.timedelta(**kwargs)

    def tick(self):
        self.nudges._tick()

    def only(self):
        self.assertEqual(len(self.posted), 1, f"expected 1 notification, got {self.posted}")
        return self.posted[0]

    # --- 1. idle while tracking ---

    def test_idle_nudge_fires_once_after_the_threshold(self):
        self.cfg.set("idle_enabled", True)
        self.tracker.start(self.task_a)
        self.advance(minutes=5)

        self.idle_value = 60          # below the 600s threshold
        self.tick()
        self.assertEqual(self.posted, [])

        self.advance(minutes=15)
        self.idle_value = 15 * 60     # over the threshold
        self.tick()
        note = self.only()
        self.assertIn("away", note.summary.lower())

        # Ticking again must not spam a second notification.
        self.tick()
        self.assertEqual(len(self.posted), 1)

    def test_idle_nudge_rearms_after_the_user_returns(self):
        self.cfg.set("idle_enabled", True)
        self.tracker.start(self.task_a)
        self.advance(minutes=20)
        self.idle_value = 15 * 60
        self.tick()
        self.assertEqual(len(self.posted), 1)

        self.idle_value = 5           # came back
        self.tick()
        self.advance(minutes=20)
        self.idle_value = 15 * 60     # went away again
        self.tick()
        self.assertEqual(len(self.posted), 2)

    def test_discarding_idle_cuts_the_gap_and_keeps_the_timer_running(self):
        self.cfg.set("idle_enabled", True)
        self.tracker.start(self.task_a)
        self.advance(minutes=35)      # 10 min of work, then 25 idle
        self.idle_value = 25 * 60
        self.tick()

        self.only().click("discard idle")
        current = self.tracker.current
        self.assertEqual(current["task_name"], "Wireframes")
        self.assertEqual(self.tracker.elapsed(), 0)
        start, end = self.clock.local_day_bounds()
        entry = self.db.entries_between(self.conn, start, end)[0]
        self.assertEqual(self.db.entry_duration(entry), 10 * 60)

    def test_discarding_idle_after_returning_keeps_the_work_since_the_return(self):
        self.cfg.set("idle_enabled", True)
        self.tracker.start(self.task_a)
        self.advance(minutes=35)      # 10 min of work, then 25 idle
        self.idle_value = 25 * 60
        self.tick()

        self.advance(minutes=1)
        self.idle_value = 30          # came back 30s ago
        self.tick()
        self.advance(minutes=7)       # worked a while before noticing the notification
        self.idle_value = 0
        self.tick()

        self.only().click("discard idle")
        self.assertEqual(self.tracker.elapsed(), 7 * 60 + 30)
        start, end = self.clock.local_day_bounds()
        older = self.db.entries_between(self.conn, start, end)[0]
        self.assertEqual(self.db.entry_duration(older), 10 * 60)

    def test_discard_and_stop_truncates_the_entry_to_when_idling_began(self):
        self.cfg.set("idle_enabled", True)
        self.tracker.start(self.task_a)
        self.advance(minutes=35)      # 10 min of work, then 25 idle
        self.idle_value = 25 * 60
        self.tick()

        self.only().click("discard & stop")
        self.assertFalse(self.tracker.is_running)
        start, end = self.clock.local_day_bounds()
        entry = self.db.entries_between(self.conn, start, end)[0]
        self.assertEqual(self.db.entry_duration(entry), 10 * 60)

    def test_keeping_idle_time_leaves_the_timer_running(self):
        self.cfg.set("idle_enabled", True)
        self.tracker.start(self.task_a)
        self.advance(minutes=35)
        self.idle_value = 25 * 60
        self.tick()

        self.only().click("keep")
        self.assertTrue(self.tracker.is_running)
        self.assertEqual(self.tracker.elapsed(), 35 * 60)

    def test_idle_buttons_do_nothing_once_the_user_switched_tasks(self):
        """The notification may be clicked long after it appeared; by then it must not
        truncate whatever is running now."""
        self.cfg.set("idle_enabled", True)
        self.tracker.start(self.task_a)
        self.advance(minutes=35)
        self.idle_value = 25 * 60
        self.tick()

        self.tracker.start(self.task_b)   # user came back and switched
        self.advance(minutes=5)
        for label in ("discard idle", "discard & stop"):
            self.only().click(label)

        current = self.tracker.current
        self.assertIsNotNone(current)
        self.assertEqual(current["task_name"], "Client call")
        self.assertEqual(self.tracker.elapsed(), 5 * 60)

    def test_no_idle_nudge_when_nothing_is_being_tracked(self):
        self.cfg.set("idle_enabled", True)
        self.idle_value = 60 * 60
        self.tick()
        self.assertEqual([n for n in self.posted if "away" in n.summary.lower()], [])

    def test_idle_nudge_can_be_disabled(self):
        self.tracker.start(self.task_a)
        self.advance(minutes=35)
        self.idle_value = 25 * 60
        self.tick()
        self.assertEqual(self.posted, [])

    # --- 2. active but not tracking ---

    def test_reminder_fires_when_active_without_a_timer(self):
        self.cfg.set("reminder_enabled", True)
        self.idle_value = 5           # at the desk
        self.tick()                   # starts the untracked clock
        self.advance(minutes=20)
        self.tick()

        note = self.only()
        self.assertIn("not tracking", note.summary.lower())

    def test_reminder_does_not_fire_while_the_desk_is_empty(self):
        self.cfg.set("reminder_enabled", True)
        self.idle_value = 5
        self.tick()
        self.advance(minutes=20)
        self.idle_value = 10 * 60     # walked away, so nothing to nag about
        self.tick()
        self.assertEqual(self.posted, [])

    def test_reminder_offers_the_last_task_counted_or_from_now(self):
        self.cfg.set("reminder_enabled", True)
        self.tracker.start(self.task_a)
        self.advance(minutes=1)
        self.tracker.stop()
        self.tracker.start(self.task_b)   # most recent
        self.advance(minutes=5)
        self.tracker.stop()

        self.idle_value = 5
        self.tick()
        self.advance(minutes=20)
        self.tick()

        self.assertEqual(self.only().labels(), [
            "Acme · Client call · count 20m",
            "Acme · Client call · from now",
            "Choose…",
        ])

    def test_reminder_from_now_discards_the_untracked_time(self):
        self.cfg.set("reminder_enabled", True)
        self.tracker.start(self.task_b)
        self.advance(minutes=5)
        self.tracker.stop()

        self.idle_value = 5
        self.tick()
        self.advance(minutes=20)
        self.tick()

        self.only().click("from now")
        self.assertEqual(self.tracker.current["task_name"], "Client call")
        self.assertEqual(self.tracker.elapsed(), 0)

    def test_reminder_choose_button_opens_the_picker(self):
        self.cfg.set("reminder_enabled", True)
        self.idle_value = 5
        self.tick()
        self.advance(minutes=20)
        self.tick()

        self.only().click("choose")
        self.assertTrue(self.picker_opened)

    def test_reminder_counts_the_untracked_time_from_when_work_began(self):
        self.cfg.set("reminder_enabled", True)
        self.tracker.start(self.task_b)
        self.advance(minutes=5)
        self.tracker.stop()

        self.idle_value = 5
        self.tick()                   # untracked work starts being counted here
        working_since = self.fake_now
        self.advance(minutes=20)
        self.tick()

        note = self.only()
        self.advance(minutes=3)       # clicked a little later
        note.click("count")
        self.assertEqual(self.tracker.elapsed(), 23 * 60)

        note.click("choose")
        self.assertEqual(self.picker_started_at, working_since)

    def test_reminder_never_backdates_over_already_tracked_time(self):
        self.cfg.set("reminder_enabled", True)
        self.tracker.start(self.task_a)   # history, so the task is offered as a button
        self.advance(minutes=1)
        self.tracker.stop()
        self.idle_value = 5
        self.tick()
        self.advance(minutes=20)
        self.tick()
        note = self.only()

        # Tracked something by hand before getting round to the notification.
        self.tracker.start(self.task_a)
        self.advance(minutes=10)
        self.tracker.stop()
        self.advance(minutes=2)

        note.click("count")
        self.assertEqual(self.tracker.elapsed(), 2 * 60)

    def test_reminder_button_switches_at_the_click_if_a_timer_is_running(self):
        self.cfg.set("reminder_enabled", True)
        self.tracker.start(self.task_b)
        self.advance(minutes=1)
        self.tracker.stop()
        self.idle_value = 5
        self.tick()
        self.advance(minutes=20)
        self.tick()
        note = self.only()

        self.tracker.start(self.task_a)
        self.advance(minutes=4)
        note.click("count")
        self.assertEqual(self.tracker.current["task_name"], "Client call")
        self.assertEqual(self.tracker.elapsed(), 0)
        start, end = self.clock.local_day_bounds()
        by_task = {row["task_name"]: self.db.entry_duration(row)
                   for row in self.db.entries_between(self.conn, start, end)
                   if row["task_name"] == "Wireframes"}
        self.assertEqual(by_task["Wireframes"], 4 * 60)

    def test_reminder_stops_once_a_timer_is_running(self):
        self.cfg.set("reminder_enabled", True)
        self.idle_value = 5
        self.tick()
        self.advance(minutes=20)
        self.tracker.start(self.task_a)
        self.tick()
        self.assertEqual(self.posted, [])

    def test_reminder_waits_the_repeat_interval_before_nagging_again(self):
        self.cfg.set("reminder_enabled", True)
        self.idle_value = 5
        self.tick()
        self.advance(minutes=20)
        self.tick()
        self.assertEqual(len(self.posted), 1)

        self.advance(minutes=5)       # under the 15 min repeat window
        self.tick()
        self.assertEqual(len(self.posted), 1)

        self.advance(minutes=15)
        self.tick()
        self.assertEqual(len(self.posted), 2)

    # --- 3. countdown ---

    def test_countdown_alarm_fires_with_sound_when_the_target_elapses(self):
        self.cfg.set("pomodoro_enabled", True)
        self.tracker.start(self.task_a, target_secs=25 * 60)
        self.advance(minutes=24)
        self.tick()
        self.assertEqual(self.posted, [])

        self.advance(minutes=2)
        self.tick()
        note = self.only()
        self.assertIn("25 minutes are up", note.summary)
        self.assertEqual(len(self.sounds), 1)

    def test_countdown_keeps_running_until_stop_is_chosen(self):
        self.cfg.set("pomodoro_enabled", True)
        self.tracker.start(self.task_a, target_secs=60)
        self.advance(minutes=2)
        self.tick()

        self.assertTrue(self.tracker.is_running)   # elapsing alone never loses time
        self.only().click("stop")
        self.assertFalse(self.tracker.is_running)

    def test_extending_the_countdown_rearms_the_alarm(self):
        self.cfg.set("pomodoro_enabled", True)
        self.tracker.start(self.task_a, target_secs=60)
        self.advance(minutes=2)
        self.tick()
        self.assertEqual(len(self.posted), 1)

        self.posted[0].click("+5")
        self.assertTrue(self.tracker.is_running)
        self.tick()
        self.assertEqual(len(self.posted), 1)      # not yet due again

        self.advance(minutes=6)
        self.tick()
        self.assertEqual(len(self.posted), 2)      # fires again once overdue

    def test_dismissing_the_countdown_clears_the_target(self):
        self.cfg.set("pomodoro_enabled", True)
        self.tracker.start(self.task_a, target_secs=60)
        self.advance(minutes=2)
        self.tick()

        self.only().click("dismiss")
        self.assertIsNone(self.tracker.remaining())
        self.assertTrue(self.tracker.is_running)
        self.advance(minutes=30)
        self.tick()
        self.assertEqual(len(self.posted), 1)      # stays quiet with no target

    def test_no_alarm_without_a_target(self):
        self.cfg.set("pomodoro_enabled", True)
        self.tracker.start(self.task_a)
        self.advance(hours=3)
        self.tick()
        self.assertEqual(self.posted, [])

    # --- 4. end-of-day summary ---

    def _at_local(self, hour, minute=0):
        """Move the fake clock to a local wall-clock time today."""
        local = self.fake_now.astimezone()
        target = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        self.fake_now = target.astimezone(UTC)

    def test_end_of_day_summary_reports_totals_per_project(self):
        self.cfg.set("eod_enabled", True)
        other = self.db.create_project(self.conn, "Internal")
        other_task = self.db.create_task(self.conn, other, "Standup")

        self.tracker.start(self.task_a)
        self.advance(minutes=90)
        self.tracker.start(other_task)
        self.advance(minutes=30)
        self.tracker.stop()

        self._at_local(int(self.cfg.get("eod_hour")), 0)
        self.tick()

        note = self.only()
        self.assertIn("2h 00m", note.summary)
        self.assertIn("Acme", note.body)
        self.assertIn("1h 30m", note.body)
        self.assertIn("Internal", note.body)

    def test_end_of_day_summary_warns_about_a_still_running_timer(self):
        self.cfg.set("eod_enabled", True)
        self.tracker.start(self.task_a)
        self.advance(minutes=45)

        self._at_local(int(self.cfg.get("eod_hour")), 0)
        self.tick()

        note = self.only()
        self.assertIn("still running", note.body)
        note.click("stop it")
        self.assertFalse(self.tracker.is_running)

    def test_end_of_day_summary_fires_only_once_a_day(self):
        self.cfg.set("eod_enabled", True)
        self._at_local(int(self.cfg.get("eod_hour")), 0)
        self.tick()
        self.assertEqual(len(self.posted), 1)

        self.advance(minutes=20)
        self.tick()
        self.assertEqual(len(self.posted), 1)

    def test_end_of_day_summary_is_skipped_when_the_hour_is_long_past(self):
        """Starting the app late at night should not replay the evening summary."""
        self.cfg.set("eod_enabled", True)
        self._at_local(23, 30)
        self.tick()
        self.assertEqual(self.posted, [])

    def test_end_of_day_summary_does_not_fire_before_its_hour(self):
        self.cfg.set("eod_enabled", True)
        self._at_local(int(self.cfg.get("eod_hour")) - 2, 0)
        self.tick()
        self.assertEqual(self.posted, [])

    # --- robustness ---

    def test_a_failing_nudge_never_breaks_the_tick(self):
        def explode():
            raise RuntimeError("boom")

        self.idle_mod.idle_seconds = explode
        self.nudges._tick()   # must not propagate


if __name__ == "__main__":
    unittest.main()
