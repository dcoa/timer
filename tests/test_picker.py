"""Functional tests for the picker's filtering and actions.

Needs a display (they run against a real GTK widget tree) and are skipped without one.
Run with:  /usr/bin/python3 -m unittest discover -s tests -v
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HAS_DISPLAY = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@unittest.skipUnless(HAS_DISPLAY, "needs an X display")
class PickerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["TASKTIMER_DB"] = str(Path(self.tmp.name) / "t.db")
        os.environ["TASKTIMER_CONFIG"] = str(Path(self.tmp.name) / "c.json")

        from tasktimer.gtkinit import Gtk
        from tasktimer import config, db, tracker
        from tasktimer.picker import PickerWindow

        self.Gtk = Gtk
        self.db = db
        self.conn = db.connect()
        self.cfg = config.Config()
        self.tracker = tracker.Tracker(self.conn, self.cfg)

        self.acme = db.create_project(self.conn, "Acme")
        db.create_task(self.conn, self.acme, "Wireframes")
        db.create_task(self.conn, self.acme, "Client call")
        self.internal = db.create_project(self.conn, "Internal")
        db.create_task(self.conn, self.internal, "Standup")

        # A minimal stand-in for the application object the popover talks to.
        outer = self

        class FakeApp:
            conn = self.conn
            tracker = self.tracker

        self.picker = PickerWindow(FakeApp())

    def tearDown(self):
        self.picker.destroy()
        self.conn.close()
        self.tmp.cleanup()
        os.environ.pop("TASKTIMER_DB", None)
        os.environ.pop("TASKTIMER_CONFIG", None)

    def actions(self):
        """The action tuples currently offered, in list order."""
        return list(self.picker._rows)

    def test_every_task_is_listed_when_the_search_is_empty(self):
        self.picker.search.set_text("")
        self.picker._populate()
        starts = [a for a in self.actions() if a[0] == "start"]
        self.assertEqual(len(starts), 3)

    def test_searching_narrows_to_matching_tasks(self):
        self.picker.search.set_text("wire")
        self.picker._populate()
        starts = [a for a in self.actions() if a[0] == "start"]
        self.assertEqual(len(starts), 1)
        task = self.db.get_task(self.conn, starts[0][1])
        self.assertEqual(task["name"], "Wireframes")

    def test_searching_a_project_name_lists_all_of_its_tasks(self):
        self.picker.search.set_text("acme")
        self.picker._populate()
        names = {
            self.db.get_task(self.conn, a[1])["name"]
            for a in self.actions() if a[0] == "start"
        }
        self.assertEqual(names, {"Wireframes", "Client call"})

    def test_an_unknown_name_offers_to_create_it(self):
        self.picker.search.set_text("Retro notes")
        self.picker._populate()
        creates = [a for a in self.actions() if a[0] == "create"]
        self.assertTrue(creates)
        self.assertEqual(creates[0][2], "Retro notes")

    def test_choosing_a_task_starts_tracking_it(self):
        self.picker.search.set_text("standup")
        self.picker._populate()
        start = next(a for a in self.actions() if a[0] == "start")
        self.picker._perform(start)

        current = self.tracker.current
        self.assertIsNotNone(current)
        self.assertEqual(current["task_name"], "Standup")

    def _open_from_reminder(self, untracked_mins):
        import datetime as dt
        from tasktimer import clock
        since = clock.now() - dt.timedelta(minutes=untracked_mins)
        self.picker.open(started_at=since)
        self.picker.search.set_text("standup")
        self.picker._populate()
        return next(a for a in self.actions() if a[0] == "start")

    def test_the_count_checkbox_is_hidden_when_opened_normally(self):
        self.picker.open()
        self.assertFalse(self.picker.count_check.get_visible())

    def test_opened_from_the_reminder_it_counts_the_untracked_time_by_default(self):
        start = self._open_from_reminder(20)
        self.assertTrue(self.picker.count_check.get_visible())
        self.assertIn("20m", self.picker.count_check.get_label())
        self.picker._perform(start)
        self.assertGreaterEqual(self.tracker.elapsed(), 20 * 60)

    def test_unticking_the_checkbox_starts_from_now(self):
        start = self._open_from_reminder(20)
        self.picker.count_check.set_active(False)
        self.picker._perform(start)
        self.assertLess(self.tracker.elapsed(), 60)

    def test_creating_from_the_search_makes_the_task_and_starts_it(self):
        self.picker.search.set_text("Retro notes")
        self.picker._populate()
        create = next(a for a in self.actions() if a[0] == "create")
        self.picker._perform(create)

        current = self.tracker.current
        self.assertEqual(current["task_name"], "Retro notes")
        # And it is a real task, reusable next time rather than a duplicate.
        names = [t["name"] for t in self.db.list_tasks(self.conn, create[1])]
        self.assertIn("Retro notes", names)

    def test_picking_the_same_name_twice_reuses_the_task(self):
        """The second time round the name already exists, so the picker offers to start
        it rather than to create a duplicate."""
        self.picker.search.set_text("Retro notes")
        self.picker._populate()
        first = next(a for a in self.actions() if a[0] == "create")
        self.picker._perform(first)
        self.tracker.stop()

        self.picker.search.set_text("Retro notes")
        self.picker._populate()
        offered = self.actions()
        self.assertTrue(any(a[0] == "start" for a in offered))
        self.picker._perform(next(a for a in offered if a[0] == "start"))
        self.tracker.stop()

        tasks = [t for t in self.db.list_tasks(self.conn, self.acme)
                 if t["name"] == "Retro notes"]
        self.assertEqual(len(tasks), 1)

    def test_the_picker_is_a_toplevel_window_not_a_clipped_child(self):
        """Regression guard.

        As a Gtk.Popover the picker was a GDK_WINDOW_CHILD of the 276x38 widget, so X11
        clipped its ~320x300 body away entirely: it reported itself visible and mapped
        while nothing was drawn, and no task could be chosen. It must stay a toplevel.
        """
        from tasktimer.gtkinit import Gdk, Gtk

        self.assertIsInstance(self.picker, Gtk.Window)

        self.picker.open()
        try:
            gdk_window = self.picker.get_window()
            self.assertIsNotNone(gdk_window, "picker never realised a window")
            self.assertEqual(gdk_window.get_window_type(), Gdk.WindowType.TOPLEVEL)
            # Big enough to actually show the list, and not constrained by the widget.
            self.assertGreater(gdk_window.get_width(), 200)
            self.assertGreater(gdk_window.get_height(), 100)
        finally:
            self.picker.close_picker()

    def test_a_running_task_is_not_offered_as_a_duplicate_create(self):
        self.picker.search.set_text("Wireframes")
        self.picker._populate()
        creates = [a for a in self.actions()
                   if a[0] == "create" and a[1] == self.acme]
        self.assertEqual(creates, [])


if __name__ == "__main__":
    unittest.main()
