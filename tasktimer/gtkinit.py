"""Single place where GObject-Introspection versions are pinned.

`gi.require_version("Gtk", "3.0")` does **not** pin Gtk's dependencies. Importing Gdk
without its own require_version resolves to the newest installed version — Gdk 4.0 on
this machine — which then conflicts with Gtk 3.0 and raises at import time. Every module
that touches GTK imports its symbols from here so the pinning happens exactly once and
cannot be forgotten.
"""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Pango", "1.0")
gi.require_version("Notify", "0.7")

from gi.repository import Gdk, GdkPixbuf, GLib, GObject, Gtk, Notify, Pango  # noqa: E402,F401

__all__ = ["Gdk", "GdkPixbuf", "GLib", "GObject", "Gtk", "Notify", "Pango"]
