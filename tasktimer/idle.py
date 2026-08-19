"""X11 input-idle time via the XScreenSaver extension.

Uses ctypes rather than a binding package, so the app needs no third-party dependency.
Any failure (no X server, missing extension, Wayland) degrades to "never idle", which
simply disables the idle nudge instead of breaking the app.
"""

import ctypes
import ctypes.util


class _XScreenSaverInfo(ctypes.Structure):
    _fields_ = [
        ("window", ctypes.c_ulong),
        ("state", ctypes.c_int),
        ("kind", ctypes.c_int),
        ("since", ctypes.c_ulong),
        ("idle", ctypes.c_ulong),
        ("event_mask", ctypes.c_ulong),
    ]


class _IdleQuery:
    def __init__(self):
        self.available = False
        self._xlib = None
        self._xss = None
        self._display = None
        self._root = None
        self._info = None
        self._setup()

    def _setup(self):
        try:
            xlib_name = ctypes.util.find_library("X11")
            xss_name = ctypes.util.find_library("Xss")
            if not xlib_name or not xss_name:
                return
            self._xlib = ctypes.CDLL(xlib_name)
            self._xss = ctypes.CDLL(xss_name)

            # Pointers and XIDs are 64-bit; without explicit restypes ctypes assumes
            # c_int and silently truncates them, making every query fail.
            self._xlib.XOpenDisplay.restype = ctypes.c_void_p
            self._xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
            self._xlib.XDefaultRootWindow.restype = ctypes.c_ulong
            self._xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            self._xss.XScreenSaverAllocInfo.restype = ctypes.POINTER(_XScreenSaverInfo)
            self._xss.XScreenSaverQueryInfo.argtypes = [
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.POINTER(_XScreenSaverInfo),
            ]
            self._xss.XScreenSaverQueryExtension.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
            ]

            self._display = self._xlib.XOpenDisplay(None)
            if not self._display:
                return

            event_base, error_base = ctypes.c_int(), ctypes.c_int()
            if not self._xss.XScreenSaverQueryExtension(
                self._display, ctypes.byref(event_base), ctypes.byref(error_base)
            ):
                return

            self._root = self._xlib.XDefaultRootWindow(self._display)
            self._info = self._xss.XScreenSaverAllocInfo()
            self.available = bool(self._info)
        except (OSError, AttributeError):
            self.available = False

    def seconds(self):
        if not self.available:
            return 0.0
        try:
            if not self._xss.XScreenSaverQueryInfo(self._display, self._root, self._info):
                return 0.0
            return self._info.contents.idle / 1000.0
        except (OSError, ValueError):
            return 0.0


_query = None


def _get_query():
    global _query
    if _query is None:
        _query = _IdleQuery()
    return _query


def is_available():
    """Whether idle detection actually works on this session."""
    return _get_query().available


def idle_seconds():
    """Seconds since the last keyboard or mouse input; 0.0 if unavailable."""
    return _get_query().seconds()
