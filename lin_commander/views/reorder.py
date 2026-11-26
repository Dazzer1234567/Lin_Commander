"""Dragging buttons within a bar to put them in another order.

Ported from DAZ Commander's Controls/BarReorder.cs. The item being dragged is
held here rather than put in the drag data: it never leaves this window. The
drag carries only a marker string, which tells one bar's drag from another's
and from files dropped in from outside. The insertion line is drawn as an
inset shadow on the button it marks, so nothing in the bar moves mid-drag.
"""

from __future__ import annotations

from gi.repository import Gdk, GObject, Gtk


class BarReorder:
    def __init__(self, kind: str, horizontal: bool):
        self.kind = kind
        self.horizontal = horizontal
        self.enabled = False
        self.dragging = None
        self._marked: Gtk.Widget | None = None
        self.marker = f"lc-reorder:{kind}"

    # ---- the source side ----

    def make_draggable(self, widget: Gtk.Widget, item) -> None:
        source = Gtk.DragSource()
        source.set_actions(Gdk.DragAction.MOVE)
        source.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

        def prepare(_source, _x, _y):
            if not self.enabled:
                return None
            self.dragging = item
            return Gdk.ContentProvider.new_for_value(self.marker)

        def begin(src, _drag):
            paintable = Gtk.WidgetPaintable.new(widget)
            src.set_icon(paintable, widget.get_width() // 2, widget.get_height() // 2)

        source.connect("prepare", prepare)
        source.connect("drag-begin", begin)
        source.connect("drag-end", lambda *_: self.clear())
        widget.add_controller(source)

    # ---- the target side ----

    def accepts(self, value) -> bool:
        return self.enabled and self.dragging is not None and isinstance(value, str) and value == self.marker

    def is_after(self, widget: Gtk.Widget, x: float, y: float) -> bool:
        return x > widget.get_width() / 2 if self.horizontal else y > widget.get_height() / 2

    def over(self, widget: Gtk.Widget, x: float, y: float) -> None:
        """Marks where the button would land: a line down the near or far edge."""
        after = self.is_after(widget, x, y)
        if self._marked is not None and self._marked is not widget:
            self._unmark(self._marked)
        self._marked = widget
        if self.horizontal:
            widget.remove_css_class("lc-insert-after" if not after else "lc-insert-before")
            widget.add_css_class("lc-insert-after" if after else "lc-insert-before")
        else:
            widget.remove_css_class("lc-insert-below" if not after else "lc-insert-above")
            widget.add_css_class("lc-insert-below" if after else "lc-insert-above")

    def leave(self, widget: Gtk.Widget) -> None:
        self._unmark(widget)
        if self._marked is widget:
            self._marked = None

    @staticmethod
    def _unmark(widget: Gtk.Widget) -> None:
        for name in ("lc-insert-before", "lc-insert-after", "lc-insert-above", "lc-insert-below"):
            widget.remove_css_class(name)

    def drop(self, items: list, over, after: bool) -> bool:
        """Moves the dragged item. True when the order actually changed."""
        dragged = self.dragging
        self.clear()
        if dragged is None or over is dragged:
            return False
        items.remove(dragged)
        if over is None:
            index = len(items)
        else:
            try:
                index = items.index(over) + (1 if after else 0)
            except ValueError:
                index = len(items)
        items.insert(min(max(index, 0), len(items)), dragged)
        return True

    def clear(self) -> None:
        if self._marked is not None:
            self._unmark(self._marked)
        self._marked = None
        self.dragging = None


def drop_target(widget: Gtk.Widget, on_motion, on_leave, on_drop) -> Gtk.DropTarget:
    """A target taking either files or a reorder marker, which a single
    widget needs: GTK hands a drop to one target per widget."""
    target = Gtk.DropTarget.new(GObject.TYPE_NONE, Gdk.DragAction.COPY | Gdk.DragAction.MOVE | Gdk.DragAction.LINK)
    target.set_gtypes([Gdk.FileList, GObject.TYPE_STRING])
    target.set_preload(True)
    target.connect("motion", lambda t, x, y: on_motion(t, t.get_value(), x, y))
    target.connect("leave", lambda t: on_leave(t))
    target.connect("drop", lambda t, value, x, y: on_drop(t, value, x, y))
    widget.add_controller(target)
    return target


def file_paths(value) -> list[str]:
    if isinstance(value, Gdk.FileList):
        return [f.get_path() for f in value.get_files() if f.get_path()]
    return []
