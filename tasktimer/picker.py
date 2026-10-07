"""Project / task picker.

A single search entry drives everything: type to filter, or type a name that does not
exist yet and press Enter to create it. This keeps starting a timer to one click and,
at most, a few keystrokes — the point is that tracking must be faster than forgetting.

This is a top-level window rather than a Gtk.Popover on purpose. A GTK3 popover is a
GDK_WINDOW_CHILD of its toplevel, so X11 clips it to that toplevel's bounds — and this
app's toplevel is a 276x38 widget. A 300x330 popover anchored to it reports itself
visible and mapped while being entirely clipped away, so nothing appears on screen and
no task can be chosen.
"""

from .gtkinit import Gdk, GLib, Gtk, Pango

from . import clock, db
from .swatch import ColorDot

WIDTH = 320
GAP = 8


class PickerWindow(Gtk.Window):
    def __init__(self, app):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.app = app
        self.conn = app.conn
        self.tracker = app.tracker
        self._rows = []
        self._anchor_to = None
        # Set only when opened from the not-tracking reminder; cleared on close.
        self._started_at = None

        self.set_decorated(False)
        self.set_resizable(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.stick()
        # DIALOG rather than POPUP_MENU: the search entry needs keyboard focus, which
        # menu-type windows do not accept.
        self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        self.set_default_size(WIDTH, -1)
        self.set_size_request(WIDTH, -1)
        self.get_style_context().add_class("picker-window")

        self.connect("key-press-event", self._on_window_key)
        self.connect("focus-out-event", self._on_focus_out)
        self.connect("delete-event", lambda *_: self.close_picker() or True)
        self.connect("map-event", lambda *_: self._place())
        # The final height is only known after the list is laid out, so re-place then;
        # positioning once on show would leave a gap the size of the layout error.
        self.connect("size-allocate", lambda *_: self._place())

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(10)
        box.set_margin_bottom(10)
        box.set_margin_start(10)
        box.set_margin_end(10)
        self.add(box)

        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Search, or type a new task…")
        self.search.connect("search-changed", lambda *_: self._populate())
        self.search.connect("activate", self._on_activate)
        self.search.connect("key-press-event", self._on_key)
        box.pack_start(self.search, False, False, 0)

        # Shown only when opened from the not-tracking reminder: whether the chosen task
        # should count the untracked stretch or start from now.
        self.count_check = Gtk.CheckButton()
        self.count_check.set_active(True)
        self.count_check.set_no_show_all(True)
        box.pack_start(self.count_check, False, False, 0)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(220)
        scroller.set_max_content_height(340)
        box.pack_start(scroller, True, True, 0)

        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.listbox.connect("row-activated", self._on_row_activated)
        scroller.add(self.listbox)

        hint = Gtk.Label()
        hint.set_markup(
            "<small>Enter starts · type a new name to create it</small>"
        )
        hint.get_style_context().add_class("picker-hint")
        hint.set_xalign(0.0)
        box.pack_start(hint, False, False, 0)

        self.stop_button = Gtk.Button(label="Stop tracking")
        self.stop_button.connect("clicked", self._on_stop)
        box.pack_start(self.stop_button, False, False, 0)

        box.show_all()

    # --- showing and placing ---

    def open(self, anchor=None, started_at=None):
        """Show the picker just above the widget, focused and ready for typing.

        With `started_at`, the chosen task starts backdated to that moment.
        """
        if anchor is not None:
            self._anchor_to = anchor
        self._started_at = started_at
        if started_at is not None:
            untracked = clock.format_hours((clock.now() - started_at).total_seconds())
            since = clock.to_local(started_at).strftime("%H:%M")
            self.count_check.set_label(f"Count the last {untracked} (since {since})")
            self.count_check.set_active(True)
        self.count_check.set_visible(started_at is not None)
        self.search.set_text("")
        self._populate()

        self.show_all()
        self.stop_button.set_visible(self.tracker.is_running)
        self._place()
        self.present_with_time(Gtk.get_current_event_time())
        self.search.grab_focus()

    def _place(self):
        """Sit directly above the widget, right edges aligned, clamped on screen."""
        anchor = self._anchor_to
        if anchor is None or anchor.get_window() is None or not self.get_visible():
            return False

        ax, ay = anchor.get_position()
        aw = anchor.get_allocated_width()
        gdk_window = self.get_window()
        if gdk_window is not None:
            width, height = gdk_window.get_width(), gdk_window.get_height()
        else:
            width, height = self.get_size()
        workarea = self._workarea(ax, ay)

        x = ax + aw - width
        y = ay - height - GAP
        if y < workarea.y:
            # Not enough headroom, so drop below the widget instead.
            y = ay + anchor.get_allocated_height() + GAP

        x = max(workarea.x, min(x, workarea.x + workarea.width - width))
        y = max(workarea.y, min(y, workarea.y + workarea.height - height))

        # Moving on every size-allocate would loop; only act on a real change.
        if (int(x), int(y)) != self.get_position():
            self.move(int(x), int(y))
        return False

    @staticmethod
    def _workarea(x, y):
        display = Gdk.Display.get_default()
        monitor = display.get_monitor_at_point(int(x), int(y))
        if monitor is None:
            monitor = display.get_primary_monitor() or display.get_monitor(0)
        return monitor.get_workarea()

    def close_picker(self):
        self._started_at = None
        self.hide()

    # Kept so callers read naturally next to open().
    popdown = close_picker

    def _on_focus_out(self, *_args):
        # Behaves like a menu: clicking anywhere else dismisses it.
        self.close_picker()
        return False

    def _on_window_key(self, _widget, event):
        if event.keyval == Gdk.KEY_Escape:
            self.close_picker()
            return True
        return False

    # --- list building ---

    def _populate(self):
        for child in self.listbox.get_children():
            self.listbox.remove(child)
        self._rows = []

        typed = self.search.get_text().strip()
        query = typed.lower()
        projects = db.list_projects(self.conn)

        if not projects:
            # Nothing set up yet: offer to create whatever was typed.
            if typed:
                self._add_new_project_row(typed)
            self._finish_populate()
            return

        if not query:
            for project in projects:
                self._add_header(project)
                for task in db.list_tasks(self.conn, project["id"]):
                    self._add_task_row(project, task)
            self._finish_populate()
            return

        matched_any = False
        for project in projects:
            tasks = db.list_tasks(self.conn, project["id"])
            project_matches = query in project["name"].lower()
            visible = [
                task for task in tasks
                if project_matches or query in task["name"].lower()
            ]
            if not project_matches and not visible:
                continue
            matched_any = True

            self._add_header(project)
            for task in visible:
                self._add_task_row(project, task)
            # Offer creation unless a task by exactly this name already exists.
            if not any(task["name"].lower() == query for task in tasks):
                self._add_create_row(project, typed)

        if not matched_any:
            # The query matches nothing, so it is almost certainly a new task name.
            # Every project gets a create row, most recently used first, so there is
            # always a way forward instead of an empty list.
            for project in self._projects_by_recency(projects):
                self._add_header(project)
                self._add_create_row(project, typed)

        self._finish_populate()

    def _finish_populate(self):
        self.listbox.show_all()
        first = next(
            (row for row in self.listbox.get_children() if row.get_selectable()), None
        )
        if first:
            self.listbox.select_row(first)

    def _projects_by_recency(self, projects):
        """Projects ordered by most recently tracked, so the likely one comes first."""
        recent = db.recent_tasks(self.conn, limit=50)
        order = {}
        for position, task in enumerate(recent):
            order.setdefault(task["project_name"], position)
        return sorted(projects, key=lambda p: order.get(p["name"], len(order) + 1))

    def _add_header(self, project):
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(False)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.set_margin_top(6)
        box.pack_start(ColorDot(size=8, color=project["color"]), False, False, 0)

        label = Gtk.Label(label=project["name"].upper())
        label.set_xalign(0.0)
        label.get_style_context().add_class("picker-heading")
        box.pack_start(label, True, True, 0)

        row.add(box)
        self.listbox.add(row)

    def _add_task_row(self, project, task):
        row = Gtk.ListBoxRow()
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.set_margin_start(16)
        box.set_margin_top(3)
        box.set_margin_bottom(3)

        label = Gtk.Label(label=task["name"])
        label.set_xalign(0.0)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        box.pack_start(label, True, True, 0)

        current = self.tracker.current
        if current and current["task_id"] == task["id"]:
            running = Gtk.Image.new_from_icon_name(
                "media-playback-start-symbolic", Gtk.IconSize.MENU
            )
            box.pack_start(running, False, False, 0)

        row.add(box)
        self.listbox.add(row)
        self._rows.append(("start", task["id"], None))

    def _add_create_row(self, project, name):
        row = Gtk.ListBoxRow()
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.set_margin_start(16)
        box.set_margin_top(3)
        box.set_margin_bottom(3)

        icon = Gtk.Image.new_from_icon_name("list-add-symbolic", Gtk.IconSize.MENU)
        box.pack_start(icon, False, False, 0)

        label = Gtk.Label()
        label.set_markup(f"<i>Create “{GLib.markup_escape_text(name)}”</i>")
        label.set_xalign(0.0)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        box.pack_start(label, True, True, 0)

        row.add(box)
        self.listbox.add(row)
        self._rows.append(("create", project["id"], name))

    def _add_new_project_row(self, name):
        row = Gtk.ListBoxRow()
        label = Gtk.Label()
        label.set_markup(f"<i>Create project “{GLib.markup_escape_text(name)}”</i>")
        label.set_xalign(0.0)
        label.set_margin_start(8)
        row.add(label)
        self.listbox.add(row)
        self._rows.append(("new_project", None, name))

    # --- actions ---

    def _row_action(self, row):
        """Map a selected ListBoxRow back to its action, skipping headers."""
        index = 0
        for child in self.listbox.get_children():
            if not child.get_selectable():
                continue
            if child is row:
                return self._rows[index] if index < len(self._rows) else None
            index += 1
        return None

    def _on_row_activated(self, _listbox, row):
        self._perform(self._row_action(row))

    def _on_activate(self, _entry):
        row = self.listbox.get_selected_row()
        if row is not None:
            self._perform(self._row_action(row))
            return
        text = self.search.get_text().strip()
        if text:
            self._create_in_default_project(text)

    def _on_key(self, _widget, event):
        # Let Up/Down drive the list while the cursor stays in the search entry.
        if event.keyval in (Gdk.KEY_Down, Gdk.KEY_Up):
            rows = [c for c in self.listbox.get_children() if c.get_selectable()]
            if not rows:
                return False
            selected = self.listbox.get_selected_row()
            index = rows.index(selected) if selected in rows else -1
            step = 1 if event.keyval == Gdk.KEY_Down else -1
            index = max(0, min(len(rows) - 1, index + step))
            self.listbox.select_row(rows[index])
            return True
        if event.keyval == Gdk.KEY_Escape:
            self.popdown()
            return True
        return False

    def _start(self, task_id):
        if self._started_at is not None and self.count_check.get_active():
            self.tracker.start_since(task_id, self._started_at)
        else:
            self.tracker.start(task_id)

    def _perform(self, action):
        if not action:
            return
        kind, identifier, name = action
        if kind == "start":
            self._start(identifier)
        elif kind == "create":
            task_id = db.find_or_create_task(self.conn, identifier, name)
            self._start(task_id)
        elif kind == "new_project":
            self._create_in_default_project(name)
        self.popdown()

    def _create_in_default_project(self, name):
        """Fallback when no project exists yet — never make the user set up a project
        before they can track their first minute."""
        projects = db.list_projects(self.conn)
        project_id = projects[0]["id"] if projects else db.create_project(self.conn, "General")
        task_id = db.find_or_create_task(self.conn, project_id, name)
        self._start(task_id)
        self.popdown()

    def _on_stop(self, _button):
        self.tracker.stop()
        self.popdown()
