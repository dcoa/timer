"""The always-on-top floating widget."""

from .gtkinit import Gdk, GLib, Gtk, Pango

from . import clock, db
from .swatch import ColorDot

WIDTH = 276
HEIGHT = 38
EDGE_MARGIN = 24
# Pointer travel, in pixels, that turns a click into a drag.
DRAG_THRESHOLD = 4


class TimerWidget(Gtk.Window):
    def __init__(self, app):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.app = app
        self.tracker = app.tracker
        self.config = app.config
        self._pressed = False
        self._dragging = False
        self._press_root = (0, 0)
        self._save_source = None

        self._configure_window()
        self._build_ui()

        self.tracker.subscribe(self.refresh)
        self.connect("window-state-event", self._on_window_state)
        self.connect("delete-event", lambda *_: self.app.quit_app() or True)
        # Mutter applies its own placement when a window is mapped, overriding any move()
        # made beforehand. Re-applying once on map is what actually pins the widget.
        self.connect("map-event", self._on_map)
        self.connect("configure-event", self._on_configure)

        # Ticks once a second purely for the elapsed display.
        GLib.timeout_add_seconds(1, self._tick)
        self.refresh()

    # --- window setup ---

    def _configure_window(self):
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_keep_above(True)
        self.stick()                    # follow the user across workspaces
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_accept_focus(True)
        # UTILITY keeps the window above others while remaining focusable. A DOCK hint
        # would also stay on top but cannot take keyboard focus, which would break
        # typing a new task name in the picker.
        self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.set_default_size(WIDTH, HEIGHT)
        self.set_size_request(WIDTH, HEIGHT)

        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None:
            self.set_visual(visual)     # required for rounded, translucent corners
            self.set_app_paintable(True)

        self.set_opacity(float(self.config.get("opacity") or 0.92))
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.ENTER_NOTIFY_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )

    def _build_ui(self):
        style = self.get_style_context()
        style.add_class("timer-widget")

        outer = Gtk.EventBox()
        outer.get_style_context().add_class("widget-body")
        outer.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        outer.connect("button-press-event", self._on_button_press)
        outer.connect("motion-notify-event", self._on_motion)
        outer.connect("button-release-event", self._on_button_release)
        self.add(outer)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_margin_start(10)
        row.set_margin_end(6)
        outer.add(row)

        self.dot = ColorDot(size=10)
        row.pack_start(self.dot, False, False, 0)

        self.label = Gtk.Label(label="Not tracking")
        self.label.set_ellipsize(Pango.EllipsizeMode.END)
        self.label.set_xalign(0.0)
        self.label.set_max_width_chars(1)   # let it shrink; ellipsize handles overflow
        self.label.get_style_context().add_class("task-label")
        row.pack_start(self.label, True, True, 0)

        self.time_label = Gtk.Label(label="0:00:00")
        self.time_label.get_style_context().add_class("time-label")
        row.pack_start(self.time_label, False, False, 0)

        self.toggle_button = Gtk.Button()
        self.toggle_button.set_relief(Gtk.ReliefStyle.NONE)
        self.toggle_button.set_focus_on_click(False)
        self.toggle_button.get_style_context().add_class("toggle-button")
        self.toggle_icon = Gtk.Image.new_from_icon_name(
            "media-playback-start-symbolic", Gtk.IconSize.SMALL_TOOLBAR
        )
        self.toggle_button.add(self.toggle_icon)
        self.toggle_button.connect("clicked", self._on_toggle)
        row.pack_start(self.toggle_button, False, False, 0)

        self.show_all()

    # --- placement ---

    def _on_map(self, *_args):
        self.restore_position()
        self.reassert_stacking()
        return False

    def target_position(self):
        """Where the widget should sit: the saved spot, or the bottom-right corner."""
        x = self.config.get("window_x")
        y = self.config.get("window_y")
        workarea = self._workarea_for(x, y)

        if x is None or y is None:
            return (
                workarea.x + workarea.width - WIDTH - EDGE_MARGIN,
                workarea.y + workarea.height - HEIGHT - EDGE_MARGIN,
            )

        # A monitor may have been unplugged since the position was saved; keep the
        # widget reachable rather than stranded offscreen.
        return (
            max(workarea.x, min(int(x), workarea.x + workarea.width - WIDTH)),
            max(workarea.y, min(int(y), workarea.y + workarea.height - HEIGHT)),
        )

    def restore_position(self):
        x, y = self.target_position()
        self.move(int(x), int(y))

    def _workarea_for(self, x, y):
        """The workarea of the monitor holding (x, y), or the primary monitor."""
        display = Gdk.Display.get_default()
        monitor = None
        if x is not None and y is not None:
            monitor = display.get_monitor_at_point(int(x), int(y))
        if monitor is None:
            monitor = display.get_primary_monitor() or display.get_monitor(0)
        return monitor.get_workarea()

    def save_position(self):
        x, y = self.get_position()
        self.config.set("window_x", x)
        self.config.set("window_y", y)
        self.config.save()

    # --- events ---

    def _on_button_press(self, _widget, event):
        if event.type != Gdk.EventType.BUTTON_PRESS:
            return False

        if event.button == 3:
            self.app.show_menu(self, event)
            return True

        if event.button == 1:
            # Left button means either "open the picker" or "move me", and which one is
            # only known once the pointer either moves or is released. Handing the
            # gesture to the window manager immediately would make every click a drag,
            # so the decision waits for motion.
            self._press_root = (event.x_root, event.y_root)
            self._pressed = True
            self._dragging = False
            return True

        return False

    def _on_motion(self, _widget, event):
        if not self._pressed or self._dragging:
            return False
        dx = abs(event.x_root - self._press_root[0])
        dy = abs(event.y_root - self._press_root[1])
        if dx < DRAG_THRESHOLD and dy < DRAG_THRESHOLD:
            return False

        # Past the threshold this is a move; the window manager takes it from here and
        # no button-release will reach us, so the position is persisted on configure.
        self._dragging = True
        self._pressed = False
        self.begin_move_drag(
            1, int(event.x_root), int(event.y_root), event.time
        )
        return True

    def _on_button_release(self, _widget, event):
        if event.button != 1 or not self._pressed:
            return False
        self._pressed = False
        if not self._dragging:
            self.app.show_picker(self)
        return True

    def _on_configure(self, _widget, _event):
        """The widget was moved or resized; remember where it ended up.

        Saving is debounced because a drag emits a configure event per motion step.
        """
        if self._save_source:
            GLib.source_remove(self._save_source)
        self._save_source = GLib.timeout_add(400, self._flush_position)
        return False

    def _flush_position(self):
        self._save_source = None
        self.save_position()
        return False

    def _on_toggle(self, _button):
        if self.tracker.is_running:
            self.tracker.stop()
        else:
            self.app.start_last_or_pick(self)

    def _on_window_state(self, _widget, _event):
        # Mutter occasionally drops the above-others state after a fullscreen or
        # workspace transition; re-assert it so the widget cannot get buried.
        self.set_keep_above(True)
        return False

    def reassert_stacking(self):
        """Called from the heartbeat as a second line of defence for keep-above."""
        self.set_keep_above(True)
        self.stick()

    # --- rendering ---

    def _tick(self):
        if self.tracker.is_running:
            self._update_time()
        return True

    def _update_time(self):
        entry = self.tracker.current
        compact = bool(self.config.get("compact_time"))

        if not entry:
            self.time_label.set_text(clock.format_duration(0, compact))
            return

        remaining = self.tracker.remaining()
        if remaining is not None:
            # A countdown is more useful than elapsed time while one is set.
            overdue = remaining < 0
            text = ("-" if overdue else "") + clock.format_duration(abs(remaining), compact)
            self._set_class(self.time_label, "overdue", overdue)
        else:
            text = clock.format_duration(db.entry_duration(entry), compact)
            self._set_class(self.time_label, "overdue", False)

        self.time_label.set_text(text)

    def refresh(self):
        """Repaint everything that depends on tracker state."""
        entry = self.tracker.current
        running = entry is not None

        if running:
            self.label.set_text(f"{entry['project_name']} · {entry['task_name']}")
            self.set_tooltip_text(
                f"{entry['project_name']} · {entry['task_name']}\n"
                f"Started {clock.to_local(clock.from_iso(entry['started_at'])):%H:%M}"
            )
            self.toggle_icon.set_from_icon_name(
                "media-playback-stop-symbolic", Gtk.IconSize.SMALL_TOOLBAR
            )
            self.toggle_button.set_tooltip_text("Stop timer")
        else:
            self.label.set_text("Not tracking")
            self.set_tooltip_text("Click to choose a task · right-click for menu")
            self.toggle_icon.set_from_icon_name(
                "media-playback-start-symbolic", Gtk.IconSize.SMALL_TOOLBAR
            )
            self.toggle_button.set_tooltip_text("Start timer")

        self._set_class(self, "running", running)
        self._set_class(self.label, "idle", not running)
        # Solid dot while running, hollow while stopped.
        self.dot.set_color(
            entry["project_color"] if running else "#8b949e", filled=running
        )
        self._update_time()

    def flash(self, on):
        """Highlight the widget when a countdown elapses."""
        self._set_class(self, "alarm", on)

    @staticmethod
    def _set_class(widget, name, enabled):
        style = widget.get_style_context()
        if enabled:
            style.add_class(name)
        else:
            style.remove_class(name)
