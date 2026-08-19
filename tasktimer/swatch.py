"""A small coloured dot.

Drawn with CSS rather than a cairo `draw` handler on purpose: PyGObject can only hand a
cairo.Context to Python when python3-gi-cairo is installed, and it is not part of a
default Ubuntu desktop. Styling a plain box keeps the app installable with no extra
packages, which is the whole point of the GTK3 choice.
"""

from .gtkinit import Gtk

_FALLBACK = "#8b949e"


class ColorDot(Gtk.Box):
    def __init__(self, size=10, color=_FALLBACK, filled=True):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL)
        self._size = size
        self._provider = Gtk.CssProvider()
        self.set_size_request(size, size)
        self.set_valign(Gtk.Align.CENTER)
        self.set_halign(Gtk.Align.CENTER)
        self.get_style_context().add_provider(
            self._provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self.set_color(color, filled)

    def set_color(self, color, filled=True):
        color = _sanitize(color)
        radius = self._size / 2.0
        if filled:
            body = f"background-color: {color}; border: none;"
        else:
            body = f"background-color: transparent; border: 2px solid {color};"
        css = f"""
        box {{
            {body}
            border-radius: {radius}px;
            min-width: {self._size}px;
            min-height: {self._size}px;
        }}
        """
        self._provider.load_from_data(css.encode("utf-8"))


def _sanitize(color):
    """Accept only a simple #rgb / #rrggbb literal — the value is interpolated into
    CSS, so anything else could inject arbitrary style rules."""
    if not isinstance(color, str):
        return _FALLBACK
    text = color.strip()
    if len(text) not in (4, 7) or not text.startswith("#"):
        return _FALLBACK
    if not all(ch in "0123456789abcdefABCDEF" for ch in text[1:]):
        return _FALLBACK
    return text
