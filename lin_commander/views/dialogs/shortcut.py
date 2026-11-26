"""Properties of one toolbar shortcut: its text, whether that text is shown
at all, the full path it points at, which file its icon comes from, and how
large that icon is drawn.

Ported from DAZ Commander's Dialogs/ShortcutWindow. Every edit is applied to
the shortcut and redrawn on the bar as it is made, so the dialog only has a
Close button.
"""

from __future__ import annotations

import os
import weakref

from gi.repository import GLib, Gtk

from ...models.settings import SMALLEST_ICON_SIZE, USUAL_ICON_SIZE, Shortcut
from .. import icons, theme, ui
from . import icon_picker
from .base import Dialog, warn
from .pickers import choose_file

CANCELLED = "cancelled"
SAVED = "saved"
DELETED = "deleted"

# What the bar draws large; the preview is shown at the slider's size.
_DECODE_SIZE = 48

ICON_FILTERS = [
    ("Icons and images", ["*.ico", "*.svg", "*.png", "*.jpg", "*.jpeg", "*.bmp", "*.gif"]),
    ("Launchers", ["*.desktop"]),
    ("All files", ["*"]),
]


def _safe_directory_of(path: str) -> str:
    try:
        folder = path if os.path.isdir(path) else os.path.dirname(path)
        return folder if folder and os.path.isdir(folder) else ""
    except (OSError, ValueError, TypeError):
        return ""


def _icon_or_none(load):
    """A file that cannot be decoded counts as no icon rather than an error."""
    try:
        return load()
    except Exception as error:
        print(f"shortcut icon: {error!r}")
        return None


class ShortcutWindow(Dialog):
    def __init__(self, owner, shortcut: Shortcut, changed=None, path_note: str | None = None,
                 browse=None, largest_icon: float = USUAL_ICON_SIZE):
        super().__init__(owner, f"Shortcut - {shortcut.label}", width=640, resizable=False)
        self._shortcut = shortcut
        self._changed = changed
        self._browse = browse
        self._icon_source = shortcut.icon_source
        self._icon_size = shortcut.icon_size
        self.result = CANCELLED
        # Suppresses the handlers while the constructor fills the controls in.
        self._loading = True

        grid = Gtk.Grid()
        ui.margins(grid, 16, 16, 16, 16)

        # ---- icon preview, drawn at the size the slider below sets ----
        frame = Gtk.Box()
        frame.add_css_class("lc-framed")
        ui.size(frame, 64, 64)
        frame.set_halign(Gtk.Align.START)
        frame.set_valign(Gtk.Align.START)
        ui.margins(frame, 0, 0, 16, 0)
        self.preview = Gtk.Image()
        self.preview.set_hexpand(True)
        self.preview.set_vexpand(True)
        self.preview.set_halign(Gtk.Align.CENTER)
        self.preview.set_valign(Gtk.Align.CENTER)
        frame.append(self.preview)
        grid.attach(frame, 0, 0, 1, 1)

        # ---- icon size: under the icon it sizes, down the rest of the dialog ----
        size_column = ui.vbox(0)
        ui.size(size_column, 64)
        size_column.set_halign(Gtk.Align.START)
        ui.margins(size_column, 0, 12, 16, 0)
        largest = max(float(largest_icon), SMALLEST_ICON_SIZE)
        self.size_slider = Gtk.Scale.new_with_range(Gtk.Orientation.VERTICAL, SMALLEST_ICON_SIZE,
                                                    largest, 1)
        self.size_slider.add_css_class("lc-slider")
        self.size_slider.set_inverted(True)  # up for larger
        self.size_slider.set_draw_value(False)
        self.size_slider.set_increments(1, 2)
        self.size_slider.set_vexpand(True)
        self.size_slider.set_halign(Gtk.Align.CENTER)
        ui.size(self.size_slider, -1, 90)
        self.size_slider.set_tooltip_text(
            "Icon size: up for larger. Double-click to go back to the usual size."
        )
        self.size_slider.set_value(shortcut.icon_size_within(largest))
        self.size_slider.connect("change-value", self._slider_moved)
        self.size_slider.connect("value-changed", lambda *_: self._size_changed())
        reset = Gtk.GestureClick()
        reset.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        reset.connect("pressed", self._slider_pressed)
        self.size_slider.add_controller(reset)
        size_column.append(self.size_slider)
        self.size_text = ui.label("", css=("lc-small", "lc-dim"), xalign=0.5)
        self.size_text.set_halign(Gtk.Align.CENTER)
        ui.margins(self.size_text, 0, 6, 0, 0)
        size_column.append(self.size_text)
        grid.attach(size_column, 0, 1, 1, 5)
        self._show_size()

        # ---- text ----
        text = ui.vbox(0)
        text.set_valign(Gtk.Align.CENTER)
        text.set_hexpand(True)
        text.append(self._caption("Button text", 0))
        self.label_box = ui.entry(shortcut.label, padded=True)
        self.label_box.connect("changed", lambda *_: self._apply())
        text.append(self.label_box)
        self.show_label_box = ui.check("Show the text on the bar", shortcut.show_label,
                                       on_toggle=self._apply)
        ui.margins(self.show_label_box, 0, 8, 0, 0)
        text.append(self.show_label_box)
        note = ui.label("Clear the text to leave just the icon.", css=("lc-small", "lc-dim"))
        ui.margins(note, 0, 6, 0, 0)
        text.append(note)
        grid.attach(text, 1, 0, 1, 1)

        # ---- full path ----
        # A built-in button has no path of its own, so the row says what the
        # button does instead of sitting there empty.
        self.path_label = self._caption("Button" if path_note is not None else "Full path", 16)
        grid.attach(self.path_label, 1, 1, 1, 1)
        path_row = ui.hbox(0)
        self.path_box = self._read_only(path_note if path_note is not None else shortcut.target)
        path_row.append(self.path_box)
        # Only shown for a button whose target is meant to be changed here.
        self.browse_button = ui.button("Browse...", width=100, focusable=True, on_click=self._browse_clicked)
        self.browse_button.set_valign(Gtk.Align.CENTER)
        ui.margins(self.browse_button, 8, 0, 0, 0)
        self.browse_button.set_visible(browse is not None)
        path_row.append(self.browse_button)
        grid.attach(path_row, 1, 2, 1, 1)

        # ---- icon source ----
        grid.attach(self._caption("Icon", 16), 1, 3, 1, 1)
        icon_row = ui.hbox(0)
        self.icon_box = self._read_only("")
        self.icon_box.set_valign(Gtk.Align.CENTER)
        icon_row.append(self.icon_box)
        for caption, width, tooltip, handler in (
            ("Library...", 100, "Pick from the icons bundled with Lin Commander", self._library_clicked),
            ("File...", 90, "Borrow an icon from any file on disk", self._file_clicked),
            ("Default", 90, None, self._default_clicked),
        ):
            button = ui.button(caption, width=width, tooltip=tooltip, focusable=True, on_click=handler)
            ui.margins(button, 8, 0, 0, 0)
            icon_row.append(button)
        grid.attach(icon_row, 1, 4, 1, 1)

        # ---- actions ----
        delete = ui.button(
            "Delete shortcut", width=140, css=("lc-danger",), focusable=True,
            tooltip="Removes the button from the bar. The item it points at is left alone.",
            on_click=lambda: self.finish(DELETED),
        )
        # Every change is applied to the bar as it is made, so there is nothing
        # for an OK button to confirm.
        close = ui.button("Close", width=100, focusable=True, on_click=self.close)
        self.set_default_button(close)
        row = self.buttons_row(close, left=delete)
        ui.margins(row, 0, 20, 0, 0)
        grid.attach(row, 1, 5, 1, 1)

        self.set_child(grid)
        self._refresh_icon()
        self._loading = False
        me = weakref.ref(self)
        ui.on_rescale(lambda: me() is not None and me()._show_size())

        def focus_label(*_):
            self.label_box.grab_focus()
            GLib.idle_add(lambda: (self.label_box.select_region(0, -1), False)[1])

        self.connect("map", focus_label)

    @staticmethod
    def _caption(text: str, top: float) -> Gtk.Label:
        caption = ui.label(text, css=("lc-dim",))
        ui.margins(caption, 0, top, 0, 4)
        return caption

    @staticmethod
    def _read_only(text: str) -> Gtk.Entry:
        box = ui.entry(text, mono=True, padded=True)
        box.set_editable(False)
        box.set_hexpand(True)
        return box

    # ---- applying ----

    def _browse_clicked(self) -> None:
        chosen = self._browse() if self._browse is not None else None
        if not chosen:
            return
        self._shortcut.target = chosen
        self.path_box.set_text(chosen)
        self._refresh_icon()
        self._apply()

    def _apply(self) -> None:
        """Writes the current state onto the shortcut and redraws the bar. An
        empty label is allowed and means an icon with no text beside it."""
        if self._loading:
            return
        self._shortcut.label = self.label_box.get_text().strip()
        self._shortcut.show_label = self.show_label_box.get_active()
        self._shortcut.icon_source = self._icon_source
        self._shortcut.icon_size = self._icon_size

        self.set_title(f"Shortcut - {self._shortcut.label}" if self._shortcut.label else "Shortcut")
        self.result = SAVED
        if self._changed is not None:
            self._changed()

    def _refresh_icon(self) -> None:
        source = self._icon_source
        if not source:
            self.icon_box.set_text("(the item's own icon)")
        elif icons.is_built_in(source):
            self.icon_box.set_text("library: " + os.path.splitext(os.path.basename(source))[0])
        else:
            self.icon_box.set_text(source)

        # preview what the bar will actually show
        preview = Shortcut(target=self._shortcut.target, icon_source=source)
        self.preview.set_from_paintable(_icon_or_none(lambda: icons.shortcut_icon(preview, _DECODE_SIZE)))
        self._show_size()

    # ---- icon size ----

    def _slider_moved(self, scale, _scroll, value):
        # IsSnapToTickEnabled with a tick every 1
        low, high = SMALLEST_ICON_SIZE, scale.get_adjustment().get_upper()
        scale.set_value(min(max(float(round(value)), low), high))
        return True

    def _slider_pressed(self, _gesture, n_press, _x, _y):
        if n_press == 2:
            self.size_slider.set_value(USUAL_ICON_SIZE)

    def _size_changed(self) -> None:
        """Every step of the slider goes straight onto the bar, so the size is
        judged on the button itself, next to its neighbours."""
        if self._loading:
            return
        # The usual size is kept as no size at all, so a button nobody has
        # resized follows the usual size wherever that goes.
        size = float(round(self.size_slider.get_value()))
        self._icon_size = None if size == USUAL_ICON_SIZE else size
        self._show_size()
        self._apply()

    def _show_size(self) -> None:
        """The preview is drawn at the size the bar draws at, so the two agree."""
        size = round(self.size_slider.get_value())
        self.preview.set_pixel_size(theme.px(size))
        self.size_text.set_text(f"{size} (usual)" if size == USUAL_ICON_SIZE else f"{size}")

    # ---- icon source ----

    def _library_clicked(self) -> None:
        chosen = icon_picker.choose(self, self._icon_source)
        if chosen is None:
            return
        self._icon_source = chosen
        self._refresh_icon()
        self._apply()

    def _file_clicked(self) -> None:
        start = self._icon_source or self._shortcut.target
        chosen = choose_file(self, "Choose an icon", _safe_directory_of(start or ""), ICON_FILTERS)
        if not chosen:
            return
        if _icon_or_none(lambda: icons.load_image_file(chosen, _DECODE_SIZE)) is None:
            warn(self, "No icon could be read from that file.", "Shortcut")
            return
        self._icon_source = chosen
        self._refresh_icon()
        self._apply()

    def _default_clicked(self) -> None:
        self._icon_source = None
        self._refresh_icon()
        self._apply()


def edit(owner, shortcut: Shortcut, changed=None, path_note: str | None = None, browse=None,
         largest_icon: float = 30) -> str:
    """"cancelled", "saved" or "deleted". Every edit lands on `shortcut` as it
    is made and `changed()` is called so the bar can redraw. `path_note` is
    shown in place of the path for one of the app's own buttons; `browse()`,
    when given, puts a Browse button beside the path and returns the new
    target or None. `largest_icon` is the top of the size slider."""
    return ShortcutWindow(owner, shortcut, changed, path_note, browse, largest_icon).run()
