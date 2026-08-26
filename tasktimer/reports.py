"""Reports window: see the day, and repair it.

Editing matters as much as viewing here. A tracker that catches mistakes but offers no
way to correct them just produces a log the user stops trusting.
"""

import datetime as dt

from .gtkinit import GLib, Gtk

from . import clock, db

(COL_LABEL, COL_DURATION, COL_RANGE, COL_ENTRY_ID, COL_COLOR, COL_COLOR_SET,
 COL_WEIGHT) = range(7)

RANGE_CHOICES = (
    ("today", "Today"),
    ("yesterday", "Yesterday"),
    ("week", "This week"),
    ("last7", "Last 7 days"),
    ("month", "This month"),
    ("lastmonth", "Last month"),
    ("last30", "Last 30 days"),
    ("last90", "Last 90 days"),
    ("custom", "Custom range…"),
)

# Rolling windows ending today, keyed by the number of days they span.
LAST_N_DAYS = {"last7": 7, "last30": 30, "last90": 90}

WEIGHT_BOLD = 700
WEIGHT_NORMAL = 400


class ReportsWindow(Gtk.Window):
    def __init__(self, app):
        super().__init__(title="Task Timer — Reports")
        self.app = app
        self.conn = app.conn
        self.tracker = app.tracker

        self.set_default_size(660, 480)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.connect("delete-event", self._on_delete)

        self.range_mode = "today"
        self._custom_start = None
        self._custom_end = None

        self._build_ui()
        self.reload()

    def _build_ui(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(outer)

        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.set_title("Reports")
        self.set_titlebar(header)

        self.range_combo = Gtk.ComboBoxText()
        for key, label in RANGE_CHOICES:
            self.range_combo.append(key, label)
        self.range_combo.set_active_id(self.range_mode)
        self._range_handler = self.range_combo.connect("changed", self._on_range_changed)
        header.pack_start(self.range_combo)

        # Re-selecting the active combo row emits nothing, so picking new custom dates
        # needs its own button once "Custom range…" is already showing.
        pick_dates = Gtk.Button.new_from_icon_name(
            "x-office-calendar-symbolic", Gtk.IconSize.BUTTON
        )
        pick_dates.set_tooltip_text("Pick an exact date range")
        pick_dates.connect("clicked", lambda *_: self._choose_custom_range())
        header.pack_start(pick_dates)

        refresh = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        refresh.set_tooltip_text("Refresh")
        refresh.connect("clicked", lambda *_: self.reload())
        header.pack_end(refresh)

        export = Gtk.Button.new_from_icon_name("document-save-symbolic", Gtk.IconSize.BUTTON)
        export.set_tooltip_text("Export this range to CSV")
        export.connect("clicked", self._on_export)
        header.pack_end(export)

        self.total_label = Gtk.Label()
        self.total_label.get_style_context().add_class("report-total")
        self.total_label.set_margin_top(10)
        self.total_label.set_margin_bottom(6)
        outer.pack_start(self.total_label, False, False, 0)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        outer.pack_start(scroller, True, True, 0)

        # label, duration, range, entry_id, colour, colour-applies, font weight
        self.store = Gtk.TreeStore(str, str, str, int, str, bool, int)
        self.tree = Gtk.TreeView(model=self.store)
        self.tree.set_enable_tree_lines(True)
        self.tree.connect("row-activated", lambda *_: self._edit_selected())
        scroller.add(self.tree)

        text = Gtk.CellRendererText()
        column = Gtk.TreeViewColumn("Project / Task", text, text=COL_LABEL)
        # "foreground-set" is what keeps the project colour on the project row only.
        # Binding "foreground" alone leaves child rows inheriting the last colour set.
        column.add_attribute(text, "foreground", COL_COLOR)
        column.add_attribute(text, "foreground-set", COL_COLOR_SET)
        column.add_attribute(text, "weight", COL_WEIGHT)
        column.set_expand(True)
        self.tree.append_column(column)

        duration_cell = Gtk.CellRendererText()
        duration_cell.set_property("xalign", 1.0)
        self.tree.append_column(
            Gtk.TreeViewColumn("Duration", duration_cell, text=COL_DURATION)
        )
        self.tree.append_column(
            Gtk.TreeViewColumn("When", Gtk.CellRendererText(), text=COL_RANGE)
        )

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        toolbar.set_margin_top(8)
        toolbar.set_margin_bottom(10)
        toolbar.set_margin_start(10)
        toolbar.set_margin_end(10)
        outer.pack_start(toolbar, False, False, 0)

        add_button = Gtk.Button(label="Add entry")
        add_button.connect("clicked", lambda *_: self._add_entry())
        toolbar.pack_start(add_button, False, False, 0)

        edit_button = Gtk.Button(label="Edit")
        edit_button.connect("clicked", lambda *_: self._edit_selected())
        toolbar.pack_start(edit_button, False, False, 0)

        delete_button = Gtk.Button(label="Delete")
        delete_button.get_style_context().add_class("destructive-action")
        delete_button.connect("clicked", lambda *_: self._delete_selected())
        toolbar.pack_start(delete_button, False, False, 0)

        hint = Gtk.Label(label="Double-click an entry to correct its times")
        hint.get_style_context().add_class("report-subtle")
        toolbar.pack_end(hint, False, False, 0)

        outer.show_all()

    # --- data ---

    def _bounds(self):
        if self.range_mode == "custom" and self._custom_start and self._custom_end:
            return clock.local_span_bounds(self._custom_start, self._custom_end)
        if self.range_mode == "yesterday":
            return clock.local_day_bounds(offset_days=-1)
        if self.range_mode == "week":
            return clock.local_week_bounds()
        if self.range_mode == "month":
            return clock.local_month_bounds()
        if self.range_mode == "lastmonth":
            return clock.local_month_bounds(offset_months=-1)
        if self.range_mode in LAST_N_DAYS:
            start, _ = clock.local_day_bounds(offset_days=-(LAST_N_DAYS[self.range_mode] - 1))
            _, end = clock.local_day_bounds()
            return start, end
        return clock.local_day_bounds()

    def _range_days(self):
        """The first and last local calendar dates covered by the active range."""
        start, end = self._bounds()
        first = clock.to_local(start).date()
        last = clock.to_local(end - dt.timedelta(seconds=1)).date()
        return first, last

    def _range_description(self):
        first, last = self._range_days()
        if first == last:
            return f"{first:%a %d %b %Y}"
        if first.year == last.year:
            return f"{first:%d %b} – {last:%d %b %Y}"
        return f"{first:%d %b %Y} – {last:%d %b %Y}"

    def reload(self):
        self.store.clear()
        start, end = self._bounds()
        entries = db.entries_between(self.conn, start, end)

        grouped = {}
        for entry in entries:
            grouped.setdefault(
                (entry["project_name"], entry["project_color"]), {}
            ).setdefault(entry["task_name"], []).append(entry)

        grand_total = 0
        for (project_name, color), tasks in sorted(
            grouped.items(), key=lambda item: -sum(
                db.entry_duration(e) for rows in item[1].values() for e in rows
            )
        ):
            project_total = sum(
                db.entry_duration(e) for rows in tasks.values() for e in rows
            )
            grand_total += project_total
            project_iter = self.store.append(
                None,
                [project_name, clock.format_hours(project_total), "", 0,
                 color, True, WEIGHT_BOLD],
            )

            for task_name, rows in sorted(
                tasks.items(), key=lambda item: -sum(db.entry_duration(e) for e in item[1])
            ):
                task_total = sum(db.entry_duration(e) for e in rows)
                plural = "entry" if len(rows) == 1 else "entries"
                task_iter = self.store.append(
                    project_iter,
                    [task_name, clock.format_hours(task_total), f"{len(rows)} {plural}",
                     0, None, False, WEIGHT_NORMAL],
                )
                for entry in sorted(rows, key=lambda e: e["started_at"]):
                    started = clock.to_local(clock.from_iso(entry["started_at"]))
                    ended = clock.to_local(clock.from_iso(entry["ended_at"]))
                    self.store.append(
                        task_iter,
                        [
                            entry["note"] or "",
                            clock.format_hours(db.entry_duration(entry)),
                            f"{started:%a %d %b  %H:%M} – {ended:%H:%M}",
                            entry["id"],
                            None,
                            False,
                            WEIGHT_NORMAL,
                        ],
                    )

        running = self.tracker.current
        suffix = ""
        if running:
            overlap = min(clock.now(), end) - max(clock.from_iso(running["started_at"]), start)
            seconds = int(overlap.total_seconds())
            if seconds > 0:
                grand_total += seconds
                suffix = "  (timer running)"

        self.total_label.set_markup(
            f"<b>{clock.format_hours(grand_total)}</b>"
            f"<span size='small'>{GLib.markup_escape_text(suffix)}</span>"
        )
        self.get_titlebar().set_subtitle(self._range_description())
        self.tree.expand_all()

    def _on_range_changed(self, combo):
        mode = combo.get_active_id()
        if mode == "custom":
            self._choose_custom_range()
            return
        self.range_mode = mode
        self.reload()

    def _choose_custom_range(self):
        """Ask for two dates. Cancelling leaves the previous range untouched."""
        first, last = self._range_days()
        chosen = DateRangeDialog(self, first, last).run_and_get()
        if chosen is None:
            self._set_combo_mode(self.range_mode)
            return
        self._custom_start, self._custom_end = chosen
        self.range_mode = "custom"
        self._set_combo_mode("custom")
        self.reload()

    def _set_combo_mode(self, mode):
        """Move the combo without re-entering the changed handler."""
        self.range_combo.handler_block(self._range_handler)
        self.range_combo.set_active_id(mode)
        self.range_combo.handler_unblock(self._range_handler)

    # --- editing ---

    def _selected_entry_id(self):
        model, tree_iter = self.tree.get_selection().get_selected()
        if not tree_iter:
            return None
        entry_id = model.get_value(tree_iter, COL_ENTRY_ID)
        return entry_id or None

    def _edit_selected(self):
        entry_id = self._selected_entry_id()
        if entry_id is None:
            return
        entry = db.get_entry(self.conn, entry_id)
        if entry and EntryDialog(self, self.conn, entry).run_and_apply():
            self.reload()

    def _add_entry(self):
        if EntryDialog(self, self.conn, None).run_and_apply():
            self.reload()

    def _delete_selected(self):
        entry_id = self._selected_entry_id()
        if entry_id is None:
            return
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.OK_CANCEL,
            text="Delete this entry?",
        )
        dialog.format_secondary_text("This cannot be undone.")
        response = dialog.run()
        dialog.destroy()
        if response == Gtk.ResponseType.OK:
            db.delete_entry(self.conn, entry_id)
            self.reload()

    # --- export ---

    def _on_export(self, _button):
        chooser = Gtk.FileChooserDialog(
            title="Export CSV",
            transient_for=self,
            action=Gtk.FileChooserAction.SAVE,
        )
        chooser.add_buttons(
            "Cancel", Gtk.ResponseType.CANCEL, "Save", Gtk.ResponseType.ACCEPT
        )
        chooser.set_current_name(f"tasktimer-{self._export_slug()}.csv")
        chooser.set_do_overwrite_confirmation(True)

        if chooser.run() == Gtk.ResponseType.ACCEPT:
            self._write_csv(chooser.get_filename())
        chooser.destroy()

    def _export_slug(self):
        if self.range_mode == "custom":
            first, last = self._range_days()
            return f"{first:%Y%m%d}-{last:%Y%m%d}"
        return self.range_mode

    def _write_csv(self, path):
        import csv

        start, end = self._bounds()
        try:
            with open(path, "w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(
                    ["project", "task", "started", "ended", "seconds", "hours", "note"]
                )
                for entry in reversed(db.entries_between(self.conn, start, end)):
                    seconds = db.entry_duration(entry)
                    writer.writerow([
                        entry["project_name"],
                        entry["task_name"],
                        clock.to_local(clock.from_iso(entry["started_at"])).isoformat(),
                        clock.to_local(clock.from_iso(entry["ended_at"])).isoformat(),
                        seconds,
                        round(seconds / 3600.0, 4),
                        entry["note"] or "",
                    ])
        except OSError as exc:
            self._error(f"Could not write the file:\n{exc}")

    def _error(self, message):
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.OK,
            text="Export failed",
        )
        dialog.format_secondary_text(message)
        dialog.run()
        dialog.destroy()

    def _on_delete(self, *_args):
        self.hide()
        return True   # keep the instance alive for the next open


class EntryDialog(Gtk.Dialog):
    """Create or correct a single entry."""

    def __init__(self, parent, conn, entry):
        super().__init__(
            title="Edit entry" if entry else "Add entry", transient_for=parent, modal=True
        )
        self.conn = conn
        self.entry = entry
        self.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Save", Gtk.ResponseType.OK)
        self.set_default_size(380, -1)

        grid = Gtk.Grid(row_spacing=8, column_spacing=10)
        grid.set_margin_top(12)
        grid.set_margin_bottom(12)
        grid.set_margin_start(14)
        grid.set_margin_end(14)
        self.get_content_area().add(grid)

        self.task_combo = Gtk.ComboBoxText()
        for project in db.list_projects(conn):
            for task in db.list_tasks(conn, project["id"]):
                self.task_combo.append(
                    str(task["id"]), f"{project['name']} · {task['name']}"
                )
        grid.attach(_label("Task"), 0, 0, 1, 1)
        grid.attach(self.task_combo, 1, 0, 1, 1)

        now_local = clock.to_local(clock.now())
        started = (
            clock.to_local(clock.from_iso(entry["started_at"]))
            if entry else now_local - dt.timedelta(hours=1)
        )
        ended = (
            clock.to_local(clock.from_iso(entry["ended_at"]))
            if entry and entry["ended_at"] else now_local
        )

        self.start_entry = Gtk.Entry(text=started.strftime("%Y-%m-%d %H:%M"))
        self.end_entry = Gtk.Entry(text=ended.strftime("%Y-%m-%d %H:%M"))
        grid.attach(_label("Start"), 0, 1, 1, 1)
        grid.attach(self.start_entry, 1, 1, 1, 1)
        grid.attach(_label("End"), 0, 2, 1, 1)
        grid.attach(self.end_entry, 1, 2, 1, 1)

        self.note_entry = Gtk.Entry(text=(entry["note"] if entry else "") or "")
        self.note_entry.set_placeholder_text("Optional note")
        grid.attach(_label("Note"), 0, 3, 1, 1)
        grid.attach(self.note_entry, 1, 3, 1, 1)

        self.error_label = Gtk.Label()
        self.error_label.get_style_context().add_class("report-subtle")
        self.error_label.set_xalign(0.0)
        grid.attach(self.error_label, 0, 4, 2, 1)

        if entry:
            self.task_combo.set_active_id(str(entry["task_id"]))
        elif self.task_combo.get_model().iter_n_children(None):
            self.task_combo.set_active(0)

        self.show_all()

    def run_and_apply(self):
        """Loop until the input parses or the user cancels. Returns True if saved."""
        while True:
            if self.run() != Gtk.ResponseType.OK:
                self.destroy()
                return False

            task_id = self.task_combo.get_active_id()
            if not task_id:
                self.error_label.set_markup(
                    "<span foreground='#e2574c'>Choose a task first.</span>"
                )
                continue

            started = _parse_local(self.start_entry.get_text())
            ended = _parse_local(self.end_entry.get_text())
            if started is None or ended is None:
                self.error_label.set_markup(
                    "<span foreground='#e2574c'>Use the format YYYY-MM-DD HH:MM.</span>"
                )
                continue
            if ended <= started:
                self.error_label.set_markup(
                    "<span foreground='#e2574c'>The end must come after the start.</span>"
                )
                continue

            note = self.note_entry.get_text().strip() or None
            if self.entry:
                db.update_entry(
                    self.conn, self.entry["id"], task_id=int(task_id),
                    started_at=started, ended_at=ended, note=note,
                )
            else:
                entry_id = db.start_entry(self.conn, int(task_id), started)
                db.close_entry(self.conn, entry_id, ended)
                if note:
                    db.update_entry(self.conn, entry_id, note=note)

            self.destroy()
            return True


class DateRangeDialog(Gtk.Dialog):
    """Pick an inclusive first/last day for a custom report range."""

    def __init__(self, parent, first_day, last_day):
        super().__init__(title="Custom range", transient_for=parent, modal=True)
        self.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Show", Gtk.ResponseType.OK)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(14)
        box.set_margin_end(14)
        self.get_content_area().add(box)

        self.from_calendar = _calendar("From", first_day, box)
        self.to_calendar = _calendar("To", last_day, box)

        self.show_all()

    def run_and_get(self):
        """Returns (first_day, last_day) as dates, or None if cancelled."""
        response = self.run()
        result = None
        if response == Gtk.ResponseType.OK:
            first = _calendar_date(self.from_calendar)
            last = _calendar_date(self.to_calendar)
            result = (first, last) if first <= last else (last, first)
        self.destroy()
        return result


def _calendar(title, day, box):
    column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    label = Gtk.Label(label=title)
    label.set_xalign(0.0)
    column.pack_start(label, False, False, 0)

    calendar = Gtk.Calendar()
    # Gtk.Calendar counts months from zero.
    calendar.select_month(day.month - 1, day.year)
    calendar.select_day(day.day)
    column.pack_start(calendar, True, True, 0)

    box.pack_start(column, True, True, 0)
    return calendar


def _calendar_date(calendar):
    year, month, day = calendar.get_date()
    return dt.date(year, month + 1, day)


def _label(text):
    label = Gtk.Label(label=text)
    label.set_xalign(1.0)
    return label


def _parse_local(text):
    """Parse 'YYYY-MM-DD HH:MM' in local time, returning an aware UTC datetime."""
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            naive = dt.datetime.strptime(text.strip(), fmt)
        except ValueError:
            continue
        local_tz = clock.now().astimezone().tzinfo
        return naive.replace(tzinfo=local_tz).astimezone(dt.timezone.utc)
    return None
