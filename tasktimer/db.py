"""SQLite storage.

The running timer is the single row in `entries` with `ended_at IS NULL` — there is no
separate state file that could fall out of sync with the database.
"""

import sqlite3

from . import clock, paths

SCHEMA_VERSION = 1

PALETTE = [
    "#e2574c", "#e8a33d", "#3fb950", "#3d9be9",
    "#a371f7", "#e07bb0", "#2eb8a5", "#8b949e",
]


def connect():
    conn = sqlite3.connect(str(paths.db_path()), isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    _migrate(conn)
    return conn


def _migrate(conn):
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version >= SCHEMA_VERSION:
        return
    if version < 1:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id         INTEGER PRIMARY KEY,
                name       TEXT NOT NULL UNIQUE,
                color      TEXT NOT NULL DEFAULT '#3d9be9',
                archived   INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tasks (
                id         INTEGER PRIMARY KEY,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                name       TEXT NOT NULL,
                archived   INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                UNIQUE(project_id, name)
            );
            CREATE TABLE IF NOT EXISTS entries (
                id           INTEGER PRIMARY KEY,
                task_id      INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                started_at   TEXT NOT NULL,
                ended_at     TEXT,
                note         TEXT,
                last_seen_at TEXT,
                target_secs  INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_entries_started ON entries(started_at);
            -- Guarantees at most one running entry. Indexing the expression rather than
            -- `ended_at` itself is deliberate: SQLite treats NULLs as distinct, so a plain
            -- unique index on a NULL column would permit unlimited concurrent timers.
            CREATE UNIQUE INDEX IF NOT EXISTS idx_entries_running
                ON entries((ended_at IS NULL)) WHERE ended_at IS NULL;
            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def seed_if_empty(conn):
    """Give a first-run user something to click on rather than an empty picker."""
    if conn.execute("SELECT 1 FROM projects LIMIT 1").fetchone():
        return
    project_id = create_project(conn, "General", PALETTE[3])
    create_task(conn, project_id, "Focus work")
    create_task(conn, project_id, "Meetings")
    create_task(conn, project_id, "Email & admin")


# --- projects ---------------------------------------------------------------

def list_projects(conn, include_archived=False):
    where = "" if include_archived else "WHERE archived = 0"
    return conn.execute(f"SELECT * FROM projects {where} ORDER BY name COLLATE NOCASE").fetchall()


def get_project(conn, project_id):
    return conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()


def create_project(conn, name, color=None):
    if color is None:
        # Cycle the palette so consecutive projects are visually distinct.
        count = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        color = PALETTE[count % len(PALETTE)]
    cur = conn.execute(
        "INSERT INTO projects (name, color, created_at) VALUES (?, ?, ?)",
        (name.strip(), color, clock.to_iso(clock.now())),
    )
    return cur.lastrowid


def update_project(conn, project_id, name=None, color=None, archived=None):
    fields, values = [], []
    for column, value in (("name", name), ("color", color), ("archived", archived)):
        if value is not None:
            fields.append(f"{column} = ?")
            values.append(value.strip() if column == "name" else value)
    if not fields:
        return
    values.append(project_id)
    conn.execute(f"UPDATE projects SET {', '.join(fields)} WHERE id = ?", values)


def delete_project(conn, project_id):
    """Cascades to the project's tasks and their entries."""
    conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))


# --- tasks ------------------------------------------------------------------

def list_tasks(conn, project_id, include_archived=False):
    where = "" if include_archived else "AND archived = 0"
    return conn.execute(
        f"SELECT * FROM tasks WHERE project_id = ? {where} ORDER BY name COLLATE NOCASE",
        (project_id,),
    ).fetchall()


def get_task(conn, task_id):
    return conn.execute(
        """SELECT t.*, p.name AS project_name, p.color AS project_color
           FROM tasks t JOIN projects p ON p.id = t.project_id
           WHERE t.id = ?""",
        (task_id,),
    ).fetchone()


def create_task(conn, project_id, name):
    cur = conn.execute(
        "INSERT INTO tasks (project_id, name, created_at) VALUES (?, ?, ?)",
        (project_id, name.strip(), clock.to_iso(clock.now())),
    )
    return cur.lastrowid


def find_or_create_task(conn, project_id, name):
    row = conn.execute(
        "SELECT id FROM tasks WHERE project_id = ? AND name = ?", (project_id, name.strip())
    ).fetchone()
    return row["id"] if row else create_task(conn, project_id, name)


def update_task(conn, task_id, name=None, archived=None):
    fields, values = [], []
    if name is not None:
        fields.append("name = ?")
        values.append(name.strip())
    if archived is not None:
        fields.append("archived = ?")
        values.append(archived)
    if not fields:
        return
    values.append(task_id)
    conn.execute(f"UPDATE tasks SET {', '.join(fields)} WHERE id = ?", values)


def delete_task(conn, task_id):
    conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))


def recent_tasks(conn, limit=5):
    """Most recently tracked tasks, newest first — powers the not-tracking nudge buttons."""
    return conn.execute(
        """SELECT t.id, t.name, p.name AS project_name, p.color AS project_color,
                  MAX(e.started_at) AS last_used
           FROM entries e
           JOIN tasks t ON t.id = e.task_id
           JOIN projects p ON p.id = t.project_id
           WHERE t.archived = 0 AND p.archived = 0
           GROUP BY t.id
           ORDER BY last_used DESC
           LIMIT ?""",
        (limit,),
    ).fetchall()


# --- entries ----------------------------------------------------------------

ENTRY_SELECT = """
    SELECT e.*, t.name AS task_name, t.project_id,
           p.name AS project_name, p.color AS project_color
    FROM entries e
    JOIN tasks t ON t.id = e.task_id
    JOIN projects p ON p.id = t.project_id
"""


def running_entry(conn):
    return conn.execute(f"{ENTRY_SELECT} WHERE e.ended_at IS NULL").fetchone()


def get_entry(conn, entry_id):
    return conn.execute(f"{ENTRY_SELECT} WHERE e.id = ?", (entry_id,)).fetchone()


def start_entry(conn, task_id, started_at, target_secs=None):
    cur = conn.execute(
        """INSERT INTO entries (task_id, started_at, last_seen_at, target_secs)
           VALUES (?, ?, ?, ?)""",
        (task_id, clock.to_iso(started_at), clock.to_iso(started_at), target_secs),
    )
    return cur.lastrowid


def last_ended_at(conn):
    """When the most recent finished entry ended, or None if there is none."""
    row = conn.execute("SELECT MAX(ended_at) AS ended FROM entries").fetchone()
    return clock.from_iso(row["ended"])


def close_entry(conn, entry_id, ended_at):
    conn.execute(
        "UPDATE entries SET ended_at = ?, last_seen_at = ? WHERE id = ?",
        (clock.to_iso(ended_at), clock.to_iso(ended_at), entry_id),
    )


def touch_entry(conn, entry_id, seen_at):
    conn.execute(
        "UPDATE entries SET last_seen_at = ? WHERE id = ?", (clock.to_iso(seen_at), entry_id)
    )


def set_entry_target(conn, entry_id, target_secs):
    conn.execute("UPDATE entries SET target_secs = ? WHERE id = ?", (target_secs, entry_id))


def update_entry(conn, entry_id, task_id=None, started_at=None, ended_at=None, note=None):
    fields, values = [], []
    if task_id is not None:
        fields.append("task_id = ?")
        values.append(task_id)
    if started_at is not None:
        fields.append("started_at = ?")
        values.append(clock.to_iso(started_at))
    if ended_at is not None:
        fields.append("ended_at = ?")
        values.append(clock.to_iso(ended_at))
    if note is not None:
        fields.append("note = ?")
        values.append(note)
    if not fields:
        return
    values.append(entry_id)
    conn.execute(f"UPDATE entries SET {', '.join(fields)} WHERE id = ?", values)


def delete_entry(conn, entry_id):
    conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))


def entries_between(conn, start, end):
    """Finished entries overlapping [start, end), newest first."""
    return conn.execute(
        f"""{ENTRY_SELECT}
            WHERE e.ended_at IS NOT NULL AND e.started_at < ? AND e.ended_at > ?
            ORDER BY e.started_at DESC""",
        (clock.to_iso(end), clock.to_iso(start)),
    ).fetchall()


def totals_by_project(conn, start, end):
    """Seconds tracked per project in a window, largest first."""
    rows = entries_between(conn, start, end)
    totals = {}
    for row in rows:
        seconds = entry_duration(row)
        key = (row["project_name"], row["project_color"])
        totals[key] = totals.get(key, 0) + seconds
    return sorted(
        ({"project": name, "color": color, "seconds": secs}
         for (name, color), secs in totals.items()),
        key=lambda item: item["seconds"],
        reverse=True,
    )


def entry_duration(row, until=None):
    """Duration in seconds. An open entry is measured to `until` (default: now)."""
    started = clock.from_iso(row["started_at"])
    ended = clock.from_iso(row["ended_at"]) if row["ended_at"] else (until or clock.now())
    return max(0, int((ended - started).total_seconds()))


# --- settings ---------------------------------------------------------------

def get_setting(conn, key, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key, value):
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )
