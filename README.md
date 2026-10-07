# Task Timer

A small always-on-top time tracker for the Linux desktop. It parks in a corner of the
screen, stays visible while you work, tracks time against a **project** and **task**, and
nudges you when the tracking state looks wrong.

```
┌──────────────────────────────────────┐
│ ● Acme Redesign · Wireframes  0:42:17 ⏹ │
└──────────────────────────────────────┘
```

It exists because browser-tab trackers are out of sight (so you forget to start and stop
them) and full clock apps are too big to leave open (so you minimise them and forget
again). This one is 276×38 pixels, sits above other windows, follows you across
workspaces, and speaks up when you drift.

## Requirements

A Linux desktop. Everything runs on the system Python — there is nothing to `pip install`
and no virtualenv.

| Component | Why it is needed |
|---|---|
| GTK 3 via PyGObject | The widget, picker, reports and preferences windows |
| libnotify | The nudge notifications and their action buttons |
| SQLite | Storage (part of the standard library) |
| X11 screen saver extension (`libXss`) | Idle detection for the idle nudge |
| `canberra-gtk-play` or `paplay` | The countdown alarm sound (optional) |

If the screen saver extension is unavailable, the idle nudge simply never fires.

## Running it

```bash
./run.sh
```

To start it automatically at login:

```bash
./install-autostart.sh            # enable
./install-autostart.sh --remove   # disable
```

## Using it

| Action | Result |
|---|---|
| **Click** the widget | Opens the task picker |
| **Drag** the widget | Moves it; the position is remembered |
| **Click ⏵ / ⏹** | Starts the last task / stops the timer |
| **Right-click** | Menu: countdown, reports, preferences, quit |

In the picker, type to filter. If what you type does not exist yet, press Enter to create
it and start tracking in one step — you should never have to set up a project before you
can record your first minute.

## The four nudges

These are the point of the app. Each can be turned off or retuned in Preferences.

1. **Idle detection** — if a timer is running while your keyboard and mouse have been idle
   past the threshold (default 10 min), you get a notification offering **Keep time**,
   **Discard idle**, or **Discard & stop**. Discard idle cuts the away time out and keeps
   the same task running: the entry ends where you stopped working and a new one picks up
   from when you came back (not when you clicked), carrying over any countdown left.
   Discard & stop trims the entry back to when you went idle and stops the timer.

2. **Not-tracking reminder** — if you are at the desk with no timer running for longer
   than the threshold (default 15 min), you are asked what you are working on, with
   one-click buttons for your most recent task: **· count 20m** starts it back when the
   untracked work began, **· from now** discards that time. **Choose…** opens the picker
   with a *Count the last 20m* checkbox for the same choice on any task. Counted time
   never reaches back past the end of your last entry. It stays quiet when you are away.

3. **Countdown alarm** — set a target from the right-click menu. When it elapses you get a
   notification, a sound, and a flashing widget, with **Stop timer**, **+5 min**, and
   **Dismiss**. The timer keeps running unless you stop it, so an ignored alarm never
   silently loses time.

4. **End-of-day summary** — at a set hour (default 18:00) you get today's totals per
   project, plus a warning and a **Stop it** button if a timer is still running.

## Fixing mistakes

No nudge catches everything, so the record is editable. **Reports** (right-click → Reports)
groups your time by project and task for today, yesterday, this week, the last 7, 30 or 90
days, this or last calendar month — or any exact span you pick from two calendars with the
date-range button in the header.
You can correct an entry's start and end times, reassign it to another task, delete it, add
a session you forgot to track at all, and export the range to CSV.

If the app is killed or the machine reboots with a timer running, the next launch notices
and offers to close the entry at the last moment it was known to be alive, rather than
silently billing you for the downtime.

## Where your data lives

| What | Where |
|---|---|
| Database | `~/.local/share/tasktimer/tasktimer.db` |
| Settings | `~/.config/tasktimer/config.json` |

Plain SQLite — query it directly, back it up by copying it. Nothing leaves the machine;
there is no account and no network access.

## Development

```bash
/usr/bin/python3 -m unittest discover -s tests -v
```

52 tests. The storage, timer and nudge logic are covered headlessly, so nothing waits on
real time; the picker tests need a display and skip automatically without one.
