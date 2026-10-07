"""Headless tests for the storage and timer logic. No GTK, no display needed.

Run with:  /usr/bin/python3 -m unittest discover -s tests -v
"""

import datetime as dt
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

UTC = dt.timezone.utc


class TrackerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["TASKTIMER_DB"] = str(Path(self.tmp.name) / "test.db")
        os.environ["TASKTIMER_CONFIG"] = str(Path(self.tmp.name) / "config.json")

        # Import only after the env overrides are in place.
        from tasktimer import clock, config, db, tracker

        self.clock, self.db, self.tracker_mod = clock, db, tracker

        self.fake_now = dt.datetime(2026, 8, 7, 9, 0, 0, tzinfo=UTC)
        clock.set_now_hook(lambda: self.fake_now)

        self.conn = db.connect()
        self.cfg = config.Config()
        self.tracker = tracker.Tracker(self.conn, self.cfg)

        self.project_id = db.create_project(self.conn, "Acme")
        self.task_a = db.create_task(self.conn, self.project_id, "Write specs")
        self.task_b = db.create_task(self.conn, self.project_id, "Review PRs")

    def tearDown(self):
        self.clock.set_now_hook(None)
        self.conn.close()
        self.tmp.cleanup()
        os.environ.pop("TASKTIMER_DB", None)
        os.environ.pop("TASKTIMER_CONFIG", None)

    def advance(self, **kwargs):
        self.fake_now = self.fake_now + dt.timedelta(**kwargs)

    # --- basics ---

    def test_start_then_stop_records_the_elapsed_time(self):
        self.tracker.start(self.task_a)
        self.advance(minutes=42, seconds=17)
        self.assertEqual(self.tracker.elapsed(), 42 * 60 + 17)

        entry_id = self.tracker.stop()
        self.assertFalse(self.tracker.is_running)
        entry = self.db.get_entry(self.conn, entry_id)
        self.assertEqual(self.db.entry_duration(entry), 42 * 60 + 17)

    def test_stop_without_a_running_timer_is_a_no_op(self):
        self.assertIsNone(self.tracker.stop())

    def test_switching_tasks_loses_no_time_and_double_counts_none(self):
        self.tracker.start(self.task_a)
        self.advance(minutes=10)
        self.tracker.start(self.task_b)  # switch
        self.advance(minutes=5)
        self.tracker.stop()

        start, end = self.clock.local_day_bounds()
        entries = self.db.entries_between(self.conn, start, end)
        self.assertEqual(len(entries), 2)
        by_task = {row["task_name"]: self.db.entry_duration(row) for row in entries}
        self.assertEqual(by_task["Write specs"], 600)
        self.assertEqual(by_task["Review PRs"], 300)
        # The boundary is shared: the first entry ends exactly where the second begins.
        older, newer = sorted(entries, key=lambda r: r["started_at"])
        self.assertEqual(older["ended_at"], newer["started_at"])

    def test_restarting_the_same_task_does_not_split_the_entry(self):
        first = self.tracker.start(self.task_a)
        self.advance(minutes=3)
        second = self.tracker.start(self.task_a)
        self.assertEqual(first, second)
        self.assertEqual(self.tracker.elapsed(), 180)

    def test_database_refuses_two_concurrent_running_entries(self):
        import sqlite3

        self.db.start_entry(self.conn, self.task_a, self.clock.now())
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.start_entry(self.conn, self.task_b, self.clock.now())

    # --- idle handling ---

    def test_discard_idle_truncates_the_entry_to_when_idling_began(self):
        self.tracker.start(self.task_a)
        self.advance(minutes=30)  # 5 min of work, then 25 idle
        idle_started = self.fake_now - dt.timedelta(minutes=25)

        entry_id = self.tracker.discard_idle(idle_started)
        entry = self.db.get_entry(self.conn, entry_id)
        self.assertEqual(self.db.entry_duration(entry), 5 * 60)
        self.assertFalse(self.tracker.is_running)

    def test_discard_idle_deletes_an_entry_that_contains_only_idle_time(self):
        # Idling had already begun before the timer was started, so nothing was worked.
        idle_started = self.fake_now - dt.timedelta(minutes=5)
        self.tracker.start(self.task_a)
        self.advance(minutes=2)

        self.assertIsNone(self.tracker.discard_idle(idle_started))
        start, end = self.clock.local_day_bounds()
        self.assertEqual(self.db.entries_between(self.conn, start, end), [])

    def test_skip_idle_cuts_the_gap_but_keeps_the_task_running(self):
        self.tracker.start(self.task_a)
        self.advance(minutes=30)  # 5 min of work, 20 idle, 5 since coming back
        idle_started = self.fake_now - dt.timedelta(minutes=25)
        resumed_at = self.fake_now - dt.timedelta(minutes=5)

        self.tracker.skip_idle(idle_started, resumed_at)
        current = self.tracker.current
        self.assertEqual(current["task_id"], self.task_a)
        self.assertEqual(self.tracker.elapsed(), 5 * 60)
        start, end = self.clock.local_day_bounds()
        closed = self.db.entries_between(self.conn, start, end)[0]
        self.assertEqual(self.db.entry_duration(closed), 5 * 60)

    def test_skip_idle_carries_over_what_is_left_of_the_countdown(self):
        self.tracker.start(self.task_a, target_secs=25 * 60)
        self.advance(minutes=30)  # 10 min of work, then 20 idle
        self.tracker.skip_idle(self.fake_now - dt.timedelta(minutes=20))
        self.assertEqual(self.tracker.remaining(), 15 * 60)

    def test_skip_idle_replaces_an_entry_that_contains_only_idle_time(self):
        idle_started = self.fake_now - dt.timedelta(minutes=5)
        self.tracker.start(self.task_a)
        self.advance(minutes=2)

        self.tracker.skip_idle(idle_started)
        self.assertEqual(self.tracker.current["task_id"], self.task_a)
        self.assertEqual(self.tracker.elapsed(), 0)
        start, end = self.clock.local_day_bounds()
        self.assertEqual(self.db.entries_between(self.conn, start, end), [])

    # --- crash recovery ---

    def test_a_fresh_heartbeat_resumes_the_timer_silently(self):
        self.tracker.start(self.task_a)
        self.advance(seconds=30)
        self.tracker.heartbeat()
        self.advance(seconds=20)

        status, entry, _ = self.tracker.check_recovery()
        self.assertEqual(status, self.tracker_mod.RECOVERY_RESUMED)
        self.assertIsNotNone(entry)

    def test_a_stale_heartbeat_is_reported_with_the_last_alive_moment(self):
        self.tracker.start(self.task_a)
        self.advance(minutes=5)
        self.tracker.heartbeat()
        last_alive = self.fake_now
        self.advance(hours=14)  # laptop slept / app was killed

        status, entry, last_seen = self.tracker.check_recovery()
        self.assertEqual(status, self.tracker_mod.RECOVERY_STALE)
        self.assertEqual(last_seen, last_alive)

        self.tracker.close_stale(entry["id"], last_seen)
        closed = self.db.get_entry(self.conn, entry["id"])
        self.assertEqual(self.db.entry_duration(closed), 5 * 60)
        self.assertFalse(self.tracker.is_running)

    def test_recovery_reports_nothing_when_no_timer_was_running(self):
        status, entry, _ = self.tracker.check_recovery()
        self.assertEqual(status, self.tracker_mod.RECOVERY_NONE)
        self.assertIsNone(entry)

    # --- countdown ---

    def test_remaining_counts_down_and_goes_negative_once_overdue(self):
        self.tracker.start(self.task_a, target_secs=25 * 60)
        self.advance(minutes=10)
        self.assertEqual(self.tracker.remaining(), 15 * 60)
        self.advance(minutes=20)
        self.assertEqual(self.tracker.remaining(), -5 * 60)

    def test_remaining_is_none_without_a_target(self):
        self.tracker.start(self.task_a)
        self.assertIsNone(self.tracker.remaining())

    def test_extending_an_elapsed_target_keeps_the_timer_running(self):
        self.tracker.start(self.task_a, target_secs=60)
        self.advance(minutes=1)
        self.tracker.extend_target(5 * 60)
        self.assertEqual(self.tracker.remaining(), 5 * 60)
        self.assertTrue(self.tracker.is_running)

    # --- reporting ---

    def test_totals_group_by_project_across_entries(self):
        other_project = self.db.create_project(self.conn, "Beta")
        other_task = self.db.create_task(self.conn, other_project, "Support")

        self.tracker.start(self.task_a)
        self.advance(minutes=20)
        self.tracker.start(self.task_b)
        self.advance(minutes=10)
        self.tracker.start(other_task)
        self.advance(minutes=15)
        self.tracker.stop()

        start, end = self.clock.local_day_bounds()
        totals = self.db.totals_by_project(self.conn, start, end)
        self.assertEqual(
            [(t["project"], t["seconds"]) for t in totals],
            [("Acme", 30 * 60), ("Beta", 15 * 60)],  # sorted by size
        )

    def test_recent_tasks_are_ordered_by_most_recently_started(self):
        self.tracker.start(self.task_a)
        self.advance(minutes=5)
        self.tracker.start(self.task_b)
        self.advance(minutes=5)
        self.tracker.stop()

        recent = self.db.recent_tasks(self.conn, limit=2)
        self.assertEqual([r["name"] for r in recent], ["Review PRs", "Write specs"])

    def test_reports_exclude_entries_outside_the_window(self):
        self.tracker.start(self.task_a)
        self.advance(minutes=30)
        self.tracker.stop()

        tomorrow_start, tomorrow_end = self.clock.local_day_bounds(offset_days=1)
        self.assertEqual(self.db.entries_between(self.conn, tomorrow_start, tomorrow_end), [])

    def test_deleting_a_project_removes_its_tasks_and_entries(self):
        self.tracker.start(self.task_a)
        self.advance(minutes=5)
        self.tracker.stop()

        self.db.delete_project(self.conn, self.project_id)
        start, end = self.clock.local_day_bounds()
        self.assertEqual(self.db.entries_between(self.conn, start, end), [])
        self.assertEqual(self.db.list_tasks(self.conn, self.project_id), [])

    # --- manual repair ---

    def test_an_entry_can_be_corrected_after_the_fact(self):
        self.tracker.start(self.task_a)
        self.advance(hours=9)  # forgot to stop before lunch
        entry_id = self.tracker.stop()

        corrected_end = self.clock.from_iso(
            self.db.get_entry(self.conn, entry_id)["started_at"]
        ) + dt.timedelta(hours=1)
        self.db.update_entry(self.conn, entry_id, ended_at=corrected_end)
        self.assertEqual(
            self.db.entry_duration(self.db.get_entry(self.conn, entry_id)), 3600
        )


if __name__ == "__main__":
    unittest.main()
