"""The small floating box a long copy, move, delete, pack or unpack shows in
the bottom-right corner of the app - Total Commander's background transfer.

Ported from DAZ Commander's Dialogs/ProgressWindow. The Windows box was a
tool window placed by the app; Wayland lets no program place its own windows,
so here it floats inside the main window, over its content, in the same
corner. Everything else is as it was: it appears only after the operation has
run for 0.4 seconds, never takes the keyboard, several stack upwards, it can
be dragged by its title, and only a click on Cancel stops it.
"""

from __future__ import annotations

from gi.repository import GLib, Gtk

from ..models.lister import format_bytes  # noqa: F401  (kept for callers)
from ..models.progress import FileOpProgress
from . import theme, ui

SHOW_AFTER_MS = 400
GAP = 8
WIDTH = 380
HEIGHT = 118

_slots: list["ProgressBox | None"] = []
_mark = 0
_host: Gtk.Overlay | None = None


def set_host(overlay: Gtk.Overlay) -> None:
    global _host
    _host = overlay


def mark() -> int:
    """How many boxes have appeared so far. Taken before an operation."""
    return _mark


def appeared_since(value: int) -> bool:
    """Whether an operation started at `value` ran long enough for its box to
    show, so the user may have moved on and the cursor should stay put."""
    return _mark != value


class ProgressBox(FileOpProgress):
    def __init__(self, verb: str):
        self._verb = verb
        self._items_done = 0
        self._fraction = 0.0
        self._closed = False
        self._cancel = False
        self._shown = False
        self._slot = -1
        self._dragged = None
        self._build()
        self._timer = GLib.timeout_add(SHOW_AFTER_MS, self._appear_tick)

    # ---- building ----

    def _build(self):
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.widget.add_css_class("lc-progress-box")
        self.widget.set_halign(Gtk.Align.END)
        self.widget.set_valign(Gtk.Align.END)
        self.widget.set_can_focus(False)
        self.widget.set_focusable(False)
        ui.size(self.widget, WIDTH, HEIGHT)

        title_bar = Gtk.Box()
        title_bar.add_css_class("lc-progress-title")
        self._title = ui.label("", css=("lc-semibold",))
        title_bar.append(self._title)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        title_bar.add_controller(drag)
        self.widget.append(title_bar)

        body = ui.vbox(0)
        ui.margins(body, 10, 8, 10, 8)
        body.set_vexpand(True)
        self._item = ui.label("", ellipsize=True)
        ui.size(self._item, -1, 18)
        body.append(self._item)

        self._bar = Gtk.ProgressBar()
        self._bar.add_css_class("lc-progress")
        ui.margins(self._bar, 0, 4, 0, 0)
        body.append(self._bar)

        row = Gtk.Box()
        ui.margins(row, 0, 8, 0, 0)
        self._count = ui.label("", css=("lc-dim",))
        self._count.set_hexpand(True)
        row.append(self._count)
        # Not the Esc button: Esc belongs to the panes, which keep the keyboard
        # while this runs, and must never stop a copy by accident.
        self._cancel_button = ui.button("Cancel", width=80, on_click=self._cancel_clicked)
        row.append(self._cancel_button)
        body.append(row)
        self.widget.append(body)

        self._update_title()
        self._update_count()

    # ---- FileOpProgress: all of these arrive on the worker thread ----

    def started(self) -> None:
        pass

    def item_started(self, name: str) -> None:
        self._on_ui(lambda: (self._item.set_text(name), self._update_count()))

    def item_finished(self) -> None:
        def bump():
            self._items_done += 1
            self._update_count()

        self._on_ui(bump)

    def advanced(self, fraction: float) -> None:
        def move():
            self._fraction = min(max(fraction, 0.0), 1.0)
            self._bar.set_fraction(self._fraction)
            self._update_title()

        self._on_ui(move)

    def finished(self) -> None:
        self._on_ui(self.done)

    @property
    def cancel_requested(self) -> bool:
        return self._cancel

    # ---- showing and closing ----

    def done(self) -> None:
        """Closes the box, whether or not it ever got as far as being shown."""
        if self._closed:
            return
        self._closed = True
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if self._shown and _host is not None:
            _host.remove_overlay(self.widget)
        self._leave_slot()

    def _appear_tick(self):
        self._timer = 0
        if not self._closed:
            self._appear()
        return GLib.SOURCE_REMOVE

    def _appear(self):
        global _mark
        if _host is None:
            return
        try:
            slot = _slots.index(None)
            _slots[slot] = self
        except ValueError:
            slot = len(_slots)
            _slots.append(self)
        self._slot = slot
        self._place()
        ui.on_rescale(lambda: self._shown and not self._closed and self._place())
        _mark += 1
        self._shown = True
        _host.add_overlay(self.widget)

    def _place(self):
        if self._dragged is not None:
            right, bottom = self._dragged
        else:
            right = GAP
            bottom = GAP + (HEIGHT + GAP) * self._slot
        self.widget.set_margin_end(theme.px(right))
        self.widget.set_margin_bottom(theme.px(bottom))

    def _leave_slot(self):
        if self in _slots:
            _slots[_slots.index(self)] = None
        # trailing empty slots are given back, so the next box starts at the bottom again
        while _slots and _slots[-1] is None:
            _slots.pop()

    def _drag_begin(self, _gesture, _x, _y):
        scale = theme.scale()
        self._drag_origin = (self.widget.get_margin_end() / scale, self.widget.get_margin_bottom() / scale)

    def _drag_update(self, _gesture, dx, dy):
        scale = theme.scale()
        right = max(0.0, self._drag_origin[0] - dx / scale)
        bottom = max(0.0, self._drag_origin[1] - dy / scale)
        self._dragged = (right, bottom)
        self._place()

    # ---- text ----

    def _update_title(self):
        if self._cancel:
            self._title.set_text(f"{self._verb} - stopping...")
        else:
            self._title.set_text(f"{self._verb}  {self._fraction:.0%}")

    def _update_count(self):
        n = self._items_done
        self._count.set_text("1 item done" if n == 1 else f"{n:,} items done")

    def _cancel_clicked(self):
        self._cancel = True
        self._cancel_button.set_sensitive(False)
        self._update_title()

    def _on_ui(self, action):
        def run():
            if not self._closed:
                action()
            return GLib.SOURCE_REMOVE

        GLib.idle_add(run)


def run_in_background(work, on_done):
    """Runs `work()` on a worker thread and hands its result (or the exception
    it raised) to `on_done(result, error)` back on the main thread."""
    import threading

    def body():
        try:
            result, error = work(), None
        except Exception as exc:  # reported, never allowed to kill the app
            result, error = None, exc
        GLib.idle_add(lambda: (on_done(result, error), False)[1])

    threading.Thread(target=body, daemon=True).start()
