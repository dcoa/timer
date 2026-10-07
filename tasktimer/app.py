"""Application shell: wires the pieces together and owns the main loop."""

from .gtkinit import Gdk, GLib, Gtk

from . import clock, config, db, notify, paths, tracker
from .nudges import Nudges
from .picker import PickerWindow
from .prefs import PrefsWindow
from .reports import ReportsWindow
from .widget import TimerWidget

HEARTBEAT_SECONDS = 30


class TaskTimerApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=paths.APP_ID)
        self.conn = None
        self.config = None
        self.tracker = None
        self.widget = None
        self.nudges = None
        self._picker = None
        self._reports = None
        self._prefs = None
        self._menu = None

    # --- lifecycle ---

    def do_startup(self):
        Gtk.Application.do_startup(self)
        notify.init()

        self.config = config.Config()
        self.conn = db.connect()
        db.seed_if_empty(self.conn)
        self.tracker = tracker.Tracker(self.conn, self.config)

        self._load_css()

    def do_activate(self):
        if self.widget is not None:
            # A second launch just brings the existing widget forward.
            self.widget.present()
            self.widget.reassert_stacking()
            return

        self.widget = TimerWidget(self)
        self.add_window(self.widget)
        self.widget.show_all()
        self.widget.restore_position()

        self._handle_recovery()
        self.nudges = Nudges(self)
        GLib.timeout_add_seconds(HEARTBEAT_SECONDS, self._heartbeat)

    def do_shutdown(self):
        # A clean exit closes nothing: the running entry stays open on purpose so the
        # timer resumes on next launch. The heartbeat is what distinguishes this from
        # a crash.
        if self.tracker:
            self.tracker.heartbeat()
        if self.nudges:
            self.nudges.stop()
        notify.shutdown()
        if self.conn:
            self.conn.close()
        Gtk.Application.do_shutdown(self)

    def quit_app(self):
        self.quit()

    def _load_css(self):
        provider = Gtk.CssProvider()
        try:
            provider.load_from_path(str(paths.style_path()))
        except GLib.Error as exc:
            print(f"tasktimer: could not load stylesheet: {exc}")
            return
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def _heartbeat(self):
        self.tracker.heartbeat()
        # Second line of defence: some compositors drop the above-others state after a
        # fullscreen or workspace change, which would let the widget get buried.
        if self.widget:
            self.widget.reassert_stacking()
        return True

    # --- crash recovery ---

    def _handle_recovery(self):
        status, entry, last_seen = self.tracker.check_recovery()
        if status != tracker.RECOVERY_STALE:
            self.widget.refresh()
            return

        label = f"{entry['project_name']} · {entry['task_name']}"
        local_seen = clock.to_local(last_seen)
        gap = clock.format_hours((clock.now() - last_seen).total_seconds())
        would_be = clock.format_hours(db.entry_duration(entry))

        dialog = Gtk.MessageDialog(
            transient_for=self.widget,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            text="A timer was left running",
        )
        dialog.format_secondary_text(
            f"{label} was still running when Task Timer last closed.\n\n"
            f"Last seen alive at {local_seen:%H:%M on %a %d %b} — {gap} ago.\n"
            f"Keeping it running would record {would_be}."
        )
        dialog.add_buttons(
            f"Close it at {local_seen:%H:%M}", Gtk.ResponseType.OK,
            "Keep running", Gtk.ResponseType.CANCEL,
            "Discard", Gtk.ResponseType.REJECT,
        )
        dialog.set_default_response(Gtk.ResponseType.OK)

        response = dialog.run()
        dialog.destroy()

        if response == Gtk.ResponseType.OK:
            self.tracker.close_stale(entry["id"], last_seen)
        elif response == Gtk.ResponseType.REJECT:
            db.delete_entry(self.conn, entry["id"])
        self.widget.refresh()

    # --- UI entry points ---

    def show_picker(self, parent=None, started_at=None):
        if self._picker is None:
            self._picker = PickerWindow(self)
            self.add_window(self._picker)
        self._picker.open(anchor=parent or self.widget, started_at=started_at)

    def show_picker_from_nudge(self, started_at=None):
        """Opened from a notification button, so the widget must come forward first.

        `started_at` backdates whatever gets picked to when untracked work began.
        """
        if self.widget:
            self.widget.present()
            self.show_picker(self.widget, started_at)

    def start_last_or_pick(self, parent):
        """The play button starts the most recent task, or asks when there is none."""
        recent = db.recent_tasks(self.conn, limit=1)
        if recent:
            self.tracker.start(recent[0]["id"])
        else:
            self.show_picker(parent)

    def show_reports(self):
        if self._reports is None:
            self._reports = ReportsWindow(self)
            self.add_window(self._reports)
        self._reports.reload()
        self._reports.show_all()
        self._reports.present()

    def show_prefs(self):
        if self._prefs is None:
            self._prefs = PrefsWindow(self)
            self.add_window(self._prefs)
        self._prefs.show_all()
        self._prefs.present()

    def show_menu(self, parent, event):
        menu = Gtk.Menu()
        menu.set_reserve_toggle_size(False)

        def item(label, handler, sensitive=True):
            menu_item = Gtk.MenuItem(label=label)
            menu_item.set_sensitive(sensitive)
            menu_item.connect("activate", lambda *_: handler())
            menu.append(menu_item)
            return menu_item

        running = self.tracker.is_running

        if running:
            item("Stop timer", self.tracker.stop)
        item("Choose task…", lambda: self.show_picker(parent))

        menu.append(Gtk.SeparatorMenuItem())

        countdown = Gtk.MenuItem(label="Set countdown")
        submenu = Gtk.Menu()
        default_mins = int(self.config.get("pomodoro_default_mins") or 25)
        options = sorted({5, 15, 25, 45, 60, default_mins})
        for minutes in options:
            entry_item = Gtk.MenuItem(label=f"{minutes} minutes")
            entry_item.connect(
                "activate", lambda _w, m=minutes: self.tracker.set_target(m * 60)
            )
            entry_item.set_sensitive(running)
            submenu.append(entry_item)
        submenu.append(Gtk.SeparatorMenuItem())
        clear_item = Gtk.MenuItem(label="Clear countdown")
        clear_item.connect("activate", lambda *_: self.tracker.set_target(None))
        clear_item.set_sensitive(running)
        submenu.append(clear_item)
        countdown.set_submenu(submenu)
        countdown.set_sensitive(running)
        menu.append(countdown)

        menu.append(Gtk.SeparatorMenuItem())
        item("Reports…", self.show_reports)
        item("Preferences…", self.show_prefs)
        menu.append(Gtk.SeparatorMenuItem())
        item("Quit", self.quit_app)

        menu.show_all()
        menu.popup_at_pointer(event)


def main():
    # Sets WM_CLASS, which is how the shell matches the window to its .desktop file for
    # the icon and how notifications get attributed to this app rather than to "python3".
    GLib.set_prgname("tasktimer")
    GLib.set_application_name("Task Timer")
    app = TaskTimerApp()
    return app.run(None)
