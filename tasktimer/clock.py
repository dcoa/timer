"""Time helpers.

Everything is stored as UTC ISO-8601 and converted to local time only for display.
`now()` is indirected through a module-level hook so tests can freeze it.
"""

import datetime as _dt

_now_hook = None


def now():
    """Current time as an aware UTC datetime."""
    if _now_hook is not None:
        return _now_hook()
    return _dt.datetime.now(_dt.timezone.utc)


def set_now_hook(fn):
    """Install a callable returning an aware UTC datetime (tests only)."""
    global _now_hook
    _now_hook = fn


def to_iso(dt):
    """Serialize an aware datetime to a UTC ISO string."""
    if dt is None:
        return None
    return dt.astimezone(_dt.timezone.utc).isoformat(timespec="seconds")


def from_iso(text):
    """Parse a stored ISO string back to an aware UTC datetime."""
    if not text:
        return None
    dt = _dt.datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_dt.timezone.utc)
    return dt.astimezone(_dt.timezone.utc)


def to_local(dt):
    """Convert an aware UTC datetime to the machine's local timezone."""
    return None if dt is None else dt.astimezone()


def local_day_bounds(day=None, offset_days=0):
    """UTC bounds of a local calendar day, as (start, end) aware datetimes."""
    local_now = now().astimezone()
    day = day or local_now.date()
    day = day + _dt.timedelta(days=offset_days)
    tz = local_now.tzinfo
    start = _dt.datetime.combine(day, _dt.time.min, tzinfo=tz)
    return start.astimezone(_dt.timezone.utc), (start + _dt.timedelta(days=1)).astimezone(
        _dt.timezone.utc
    )


def local_week_bounds():
    """UTC bounds of the current local week, Monday through Sunday."""
    today = now().astimezone().date()
    monday = today - _dt.timedelta(days=today.weekday())
    start, _ = local_day_bounds(monday)
    _, end = local_day_bounds(monday + _dt.timedelta(days=6))
    return start, end


def local_month_bounds(offset_months=0):
    """UTC bounds of a local calendar month, offset from the current one."""
    today = now().astimezone().date()
    month_index = today.year * 12 + (today.month - 1) + offset_months
    year, month = divmod(month_index, 12)
    first = _dt.date(year, month + 1, 1)
    if month == 11:
        next_first = _dt.date(year + 1, 1, 1)
    else:
        next_first = _dt.date(year, month + 2, 1)
    start, _ = local_day_bounds(first)
    _, end = local_day_bounds(next_first - _dt.timedelta(days=1))
    return start, end


def local_span_bounds(first_day, last_day):
    """UTC bounds of an inclusive span of local calendar dates.

    The days are ordered for the caller, so a range picked back-to-front still works.
    """
    if last_day < first_day:
        first_day, last_day = last_day, first_day
    start, _ = local_day_bounds(first_day)
    _, end = local_day_bounds(last_day)
    return start, end


def format_duration(seconds, compact=False):
    """Render a duration. compact drops the hour when it is zero: 4:07 vs 0:04:07."""
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if compact and hours == 0:
        return f"{minutes}:{secs:02d}"
    return f"{hours}:{minutes:02d}:{secs:02d}"


def format_hours(seconds):
    """Render a duration as decimal-ish hours for reports: 2h 05m."""
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"
