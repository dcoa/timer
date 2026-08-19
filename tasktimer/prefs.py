"""Preferences: nudge thresholds, appearance, and project management."""

from .gtkinit import Gtk

from . import db


class PrefsWindow(Gtk.Window):
    def __init__(self, app):
        super().__init__(title="Task Timer — Preferences")
        self.app = app
        self.config = app.config
        self.conn = app.conn

        self.set_default_size(520, 520)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.connect("delete-event", self._on_delete)

        notebook = Gtk.Notebook()
        notebook.set_margin_top(10)
        notebook.set_margin_bottom(10)
        notebook.set_margin_start(10)
        notebook.set_margin_end(10)
        self.add(notebook)

        notebook.append_page(self._nudges_page(), Gtk.Label(label="Nudges"))
        notebook.append_page(self._appearance_page(), Gtk.Label(label="Appearance"))
        notebook.append_page(self._projects_page(), Gtk.Label(label="Projects"))

        self.show_all()

    # --- pages ---

    def _nudges_page(self):
        grid = _page_grid()
        row = 0

        row = self._section(grid, row, "Idle detection",
                            "Catches a timer left running after you walk away.")
        self.idle_switch = self._switch(grid, row, "Enabled", "idle_enabled")
        row += 1
        self.idle_threshold = self._spin(
            grid, row, "Ask after", "idle_threshold_secs", 1, 120, unit="min", scale=60
        )
        row += 1

        row = self._section(grid, row, "Not-tracking reminder",
                            "Catches work done with no timer running.")
        self.reminder_switch = self._switch(grid, row, "Enabled", "reminder_enabled")
        row += 1
        self.reminder_after = self._spin(
            grid, row, "Remind after", "reminder_after_secs", 1, 120, unit="min", scale=60
        )
        row += 1
        self.reminder_repeat = self._spin(
            grid, row, "Repeat every", "reminder_repeat_secs", 1, 240, unit="min", scale=60
        )
        row += 1

        row = self._section(grid, row, "Countdown alarm", "")
        self.pomodoro_switch = self._switch(grid, row, "Enabled", "pomodoro_enabled")
        row += 1
        self.pomodoro_default = self._spin(
            grid, row, "Default length", "pomodoro_default_mins", 1, 240, unit="min"
        )
        row += 1

        row = self._section(grid, row, "End-of-day summary", "")
        self.eod_switch = self._switch(grid, row, "Enabled", "eod_enabled")
        row += 1
        self.eod_hour = self._spin(grid, row, "Hour", "eod_hour", 0, 23, unit="h")
        row += 1
        self.eod_minute = self._spin(grid, row, "Minute", "eod_minute", 0, 59, unit="min")
        row += 1

        return _scrolled(grid)

    def _appearance_page(self):
        grid = _page_grid()
        row = self._section(grid, 0, "Widget", "")

        self.opacity = self._spin(
            grid, row, "Opacity", "opacity", 40, 100, unit="%", scale=0.01, is_float=True
        )
        row += 1

        self.compact = self._switch(grid, row, "Compact time (hide hours under 1h)",
                                    "compact_time")
        row += 1

        reset = Gtk.Button(label="Reset widget to bottom-right corner")
        reset.connect("clicked", self._on_reset_position)
        grid.attach(reset, 0, row, 2, 1)
        row += 1

        note = Gtk.Label()
        note.set_markup(
            "<small>Drag the widget with the left mouse button to move it.\n"
            "A single click without moving opens the task picker.</small>"
        )
        note.set_xalign(0.0)
        note.set_margin_top(8)
        grid.attach(note, 0, row, 2, 1)

        return _scrolled(grid)

    def _projects_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(10)
        box.set_margin_bottom(10)
        box.set_margin_start(10)
        box.set_margin_end(10)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box.pack_start(scroller, True, True, 0)

        self.project_store = Gtk.TreeStore(str, int, bool)  # label, id, is_project
        self.project_tree = Gtk.TreeView(model=self.project_store)
        self.project_tree.append_column(
            Gtk.TreeViewColumn("Project / Task", Gtk.CellRendererText(), text=0)
        )
        scroller.add(self.project_tree)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.pack_start(toolbar, False, False, 0)

        for label, handler in (
            ("New project", self._on_new_project),
            ("New task", self._on_new_task),
            ("Rename", self._on_rename),
            ("Delete", self._on_delete_item),
        ):
            button = Gtk.Button(label=label)
            button.connect("clicked", handler)
            if label == "Delete":
                button.get_style_context().add_class("destructive-action")
            toolbar.pack_start(button, False, False, 0)

        self._reload_projects()
        return box

    # --- widget builders ---

    def _section(self, grid, row, title, subtitle):
        label = Gtk.Label()
        label.set_markup(f"<b>{title}</b>")
        label.set_xalign(0.0)
        label.set_margin_top(14 if row else 0)
        grid.attach(label, 0, row, 2, 1)
        row += 1
        if subtitle:
            sub = Gtk.Label()
            sub.set_markup(f"<small>{subtitle}</small>")
            sub.set_xalign(0.0)
            grid.attach(sub, 0, row, 2, 1)
            row += 1
        return row

    def _switch(self, grid, row, label_text, key):
        label = Gtk.Label(label=label_text)
        label.set_xalign(0.0)
        grid.attach(label, 0, row, 1, 1)

        switch = Gtk.Switch()
        switch.set_halign(Gtk.Align.END)
        switch.set_active(bool(self.config.get(key)))
        switch.connect("notify::active", lambda s, _p: self._set(key, s.get_active()))
        grid.attach(switch, 1, row, 1, 1)
        return switch

    def _spin(self, grid, row, label_text, key, minimum, maximum, unit="",
              scale=1, is_float=False):
        label = Gtk.Label(label=f"{label_text} ({unit})" if unit else label_text)
        label.set_xalign(0.0)
        grid.attach(label, 0, row, 1, 1)

        stored = self.config.get(key) or 0
        displayed = stored / scale if scale != 1 else stored
        adjustment = Gtk.Adjustment(
            value=float(displayed), lower=minimum, upper=maximum,
            step_increment=1, page_increment=5,
        )
        spin = Gtk.SpinButton(adjustment=adjustment, climb_rate=1, digits=0)
        spin.set_halign(Gtk.Align.END)
        spin.set_numeric(True)

        def changed(button):
            value = button.get_value()
            self._set(key, float(value * scale) if is_float else int(round(value * scale)))

        spin.connect("value-changed", changed)
        grid.attach(spin, 1, row, 1, 1)
        return spin

    def _set(self, key, value):
        self.config.set(key, value)
        self.config.save()
        if key == "opacity" and self.app.widget:
            self.app.widget.set_opacity(float(value))
        if key == "compact_time" and self.app.widget:
            self.app.widget.refresh()

    def _on_reset_position(self, _button):
        self.config.set("window_x", None)
        self.config.set("window_y", None)
        self.config.save()
        if self.app.widget:
            self.app.widget.restore_position()

    # --- project management ---

    def _reload_projects(self):
        self.project_store.clear()
        for project in db.list_projects(self.conn):
            parent = self.project_store.append(None, [project["name"], project["id"], True])
            for task in db.list_tasks(self.conn, project["id"]):
                self.project_store.append(parent, [task["name"], task["id"], False])
        self.project_tree.expand_all()

    def _selected(self):
        model, tree_iter = self.project_tree.get_selection().get_selected()
        if not tree_iter:
            return None, None
        return model.get_value(tree_iter, 1), model.get_value(tree_iter, 2)

    def _on_new_project(self, _button):
        name = _ask(self, "New project", "Project name")
        if name:
            db.create_project(self.conn, name)
            self._reload_projects()

    def _on_new_task(self, _button):
        identifier, is_project = self._selected()
        if identifier is None:
            return
        project_id = identifier
        if not is_project:
            task = db.get_task(self.conn, identifier)
            project_id = task["project_id"]
        name = _ask(self, "New task", "Task name")
        if name:
            db.create_task(self.conn, project_id, name)
            self._reload_projects()

    def _on_rename(self, _button):
        identifier, is_project = self._selected()
        if identifier is None:
            return
        current = (
            db.get_project(self.conn, identifier)["name"] if is_project
            else db.get_task(self.conn, identifier)["name"]
        )
        name = _ask(self, "Rename", "New name", current)
        if not name:
            return
        if is_project:
            db.update_project(self.conn, identifier, name=name)
        else:
            db.update_task(self.conn, identifier, name=name)
        self._reload_projects()
        if self.app.widget:
            self.app.widget.refresh()

    def _on_delete_item(self, _button):
        identifier, is_project = self._selected()
        if identifier is None:
            return

        kind = "project" if is_project else "task"
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.OK_CANCEL,
            text=f"Delete this {kind}?",
        )
        dialog.format_secondary_text(
            f"All time entries recorded against this {kind} will be deleted too. "
            "This cannot be undone."
        )
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return

        # Deleting whatever is being tracked would orphan the running entry, so stop first.
        running = self.app.tracker.current
        if running:
            if (is_project and running["project_id"] == identifier) or (
                not is_project and running["task_id"] == identifier
            ):
                self.app.tracker.stop()

        if is_project:
            db.delete_project(self.conn, identifier)
        else:
            db.delete_task(self.conn, identifier)
        self._reload_projects()

    def _on_delete(self, *_args):
        self.hide()
        return True


def _page_grid():
    grid = Gtk.Grid(row_spacing=8, column_spacing=16)
    grid.set_margin_top(12)
    grid.set_margin_bottom(12)
    grid.set_margin_start(14)
    grid.set_margin_end(14)
    grid.set_column_homogeneous(False)
    return grid


def _scrolled(child):
    scroller = Gtk.ScrolledWindow()
    scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroller.add(child)
    return scroller


def _ask(parent, title, prompt, initial=""):
    dialog = Gtk.Dialog(title=title, transient_for=parent, modal=True)
    dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "OK", Gtk.ResponseType.OK)
    dialog.set_default_response(Gtk.ResponseType.OK)

    box = dialog.get_content_area()
    box.set_spacing(8)
    box.set_margin_top(12)
    box.set_margin_bottom(12)
    box.set_margin_start(14)
    box.set_margin_end(14)

    label = Gtk.Label(label=prompt)
    label.set_xalign(0.0)
    box.add(label)

    entry = Gtk.Entry(text=initial)
    entry.set_activates_default(True)
    box.add(entry)
    dialog.show_all()

    response = dialog.run()
    value = entry.get_text().strip()
    dialog.destroy()
    return value if response == Gtk.ResponseType.OK and value else None
