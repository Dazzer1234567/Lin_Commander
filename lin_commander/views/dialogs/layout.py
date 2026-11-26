"""Names a saved pane pair and sets how wide its button should be.

Ported from DAZ Commander's Dialogs/LayoutWindow. Used both when creating one
from the current panes and when editing an existing one.
"""

from __future__ import annotations

from gi.repository import GLib, Gtk

from ...models.settings import LAYOUT_MAX_WIDTH, LAYOUT_MIN_WIDTH, PaneLayout
from .. import ui
from .base import Dialog, warn

CANCELLED = "cancelled"
SAVED = "saved"
DELETED = "deleted"

_TICK = 10.0


def _try_float(text: str) -> float | None:
    """double.TryParse with the invariant culture."""
    try:
        value = float(text.strip())
    except ValueError:
        return None
    return value if value == value and value not in (float("inf"), float("-inf")) else None


def _round_half_even(value: float) -> float:
    """Math.Round: banker's rounding, as Python's round()."""
    return float(round(value))


class LayoutWindow(Dialog):
    def __init__(self, owner, layout: PaneLayout, is_new: bool, preview=None):
        super().__init__(owner, "Save pane layout" if is_new else f"Pane layout - {layout.name}",
                         width=640, resizable=False)
        self._layout = layout
        self._preview = preview
        self.result = CANCELLED
        self._syncing = False
        self._built = False

        box = ui.vbox(0)
        ui.margins(box, 16, 16, 16, 16)

        box.append(self._caption("Name", 0))
        self.name_box = ui.entry(layout.name, padded=True)
        self.name_box.connect("changed", lambda *_: self._raise_preview())
        box.append(self.name_box)

        box.append(self._caption("Button width", 16))
        width_row = ui.hbox(0)
        self.width_slider = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, LAYOUT_MIN_WIDTH, LAYOUT_MAX_WIDTH, _TICK
        )
        self.width_slider.add_css_class("lc-slider")
        self.width_slider.set_draw_value(False)
        self.width_slider.set_hexpand(True)
        self.width_slider.set_valign(Gtk.Align.CENTER)
        self.width_slider.set_increments(_TICK, _TICK)
        self.width_slider.connect("change-value", self._slider_moved)
        self.width_slider.connect("value-changed", self._width_changed)
        width_row.append(self.width_slider)

        self.width_box = ui.entry(mono=True, padded=True)
        self.width_box.set_alignment(1.0)
        ui.size(self.width_box, 80)
        self.width_box.set_width_chars(1)
        self.width_box.set_max_width_chars(1)
        self.width_box.set_valign(Gtk.Align.CENTER)
        ui.margins(self.width_box, 12, 0, 0, 0)
        self.width_box.connect("activate", lambda *_: self._commit_width_box())
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_: self._commit_width_box())
        self.width_box.add_controller(focus)
        width_row.append(self.width_box)
        box.append(width_row)

        box.append(self._caption("Left pane", 16))
        box.append(self._read_only(layout.left_path))
        box.append(self._caption("Right pane", 12))
        box.append(self._read_only(layout.right_path))

        ok = ui.button("OK", width=100, focusable=True, on_click=self._ok)
        cancel = ui.button("Cancel", width=100, focusable=True, on_click=self.close)
        self.set_default_button(ok)
        delete = None
        if not is_new:
            delete = ui.button(
                "Delete layout", width=140, css=("lc-danger",), focusable=True,
                tooltip="Removes the button. The folders themselves are left alone.",
                on_click=lambda: self.finish(DELETED),
            )
        row = self.buttons_row(ok, cancel, left=delete)
        ui.margins(row, 0, 20, 0, 0)
        box.append(row)
        self.set_child(box)

        self._built = True
        self._set_width(layout.width)

        def focus_name(*_):
            self.name_box.grab_focus()
            GLib.idle_add(lambda: (self.name_box.select_region(0, -1), False)[1])

        self.connect("map", focus_name)

    @staticmethod
    def _caption(text: str, top: float) -> Gtk.Label:
        caption = ui.label(text, css=("lc-dim",))
        ui.margins(caption, 0, top, 0, 4)
        return caption

    @staticmethod
    def _read_only(text: str) -> Gtk.Entry:
        box = ui.entry(text, mono=True, padded=True)
        box.set_editable(False)
        return box

    # The slider and the box are two views of one number, so each updates the
    # other without bouncing back.
    def _set_width(self, value: float) -> None:
        if not self._built:
            return
        self._syncing = True
        clamped = min(max(_round_half_even(value), LAYOUT_MIN_WIDTH), LAYOUT_MAX_WIDTH)
        self.width_slider.set_value(clamped)
        self.width_box.set_text(f"{clamped:g}")
        self._syncing = False
        self._raise_preview()

    def _raise_preview(self) -> None:
        if not self._built or self._preview is None:
            return
        self._preview(self.name_box.get_text().strip(), self.width_slider.get_value())

    def _slider_moved(self, scale, _scroll, value):
        # IsSnapToTickEnabled: a drag or a key press lands on a multiple of 10
        # from the minimum; a width typed in the box is kept as typed.
        snapped = LAYOUT_MIN_WIDTH + round((value - LAYOUT_MIN_WIDTH) / _TICK) * _TICK
        scale.set_value(min(max(snapped, LAYOUT_MIN_WIDTH), LAYOUT_MAX_WIDTH))
        return True

    def _width_changed(self, scale):
        if self._syncing or not self._built:
            return
        self._set_width(scale.get_value())

    def _commit_width_box(self) -> None:
        if self._syncing:
            return
        typed = _try_float(self.width_box.get_text())
        self._set_width(typed if typed is not None else self.width_slider.get_value())

    def on_enter(self) -> bool:
        # Enter in the width box only commits the number, as the Windows box did.
        focus = self.get_focus()
        if focus is not None and (focus is self.width_box or focus.is_ancestor(self.width_box)):
            self._commit_width_box()
            return True
        return super().on_enter()

    def _ok(self) -> None:
        name = self.name_box.get_text().strip()
        if not name:
            warn(self, "Give the layout a name.", "Pane layout")
            self.name_box.grab_focus()
            return

        self._commit_width_box()
        self._layout.name = name
        self._layout.width = self.width_slider.get_value()
        self.finish(SAVED)


def show(owner, layout: PaneLayout, is_new: bool, preview=None) -> str:
    """"cancelled", "saved" or "deleted". `preview(name, width)` is called on
    every edit so the bar behind the dialog can redraw the button as it will
    look; the modal loop keeps the app drawing meanwhile."""
    return LayoutWindow(owner, layout, is_new, preview).run()
