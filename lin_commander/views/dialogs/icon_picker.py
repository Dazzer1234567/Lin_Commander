"""Gallery of the icons bundled with the app (buttons/).

Ported from DAZ Commander's Dialogs/IconPickerWindow.
"""

from __future__ import annotations

import time

from gi.repository import Gio, GLib, GObject, Gtk

from .. import icons, theme, ui
from .base import Dialog

_IMAGE_SIZE = 48


class Entry(GObject.Object):
    __gtype_name__ = "LcIconPickerEntry"

    def __init__(self, icon: icons.BuiltInIcon, image):
        super().__init__()
        self.icon = icon
        self.image = image


def _decode(icon: icons.BuiltInIcon):
    """Decoded at the gallery's size (icons.load_image_file caches them per
    palette); the shortcut re-decodes at its own size."""
    try:
        return icons.load_image_file(icon.path, _IMAGE_SIZE)
    except Exception as error:  # one unreadable icon must not cost the gallery
        print(f"icon picker: {icon.relative}: {error!r}")
        return None


class IconPickerWindow(Dialog):
    def __init__(self, owner, current: str | None):
        super().__init__(owner, "Choose an icon", width=900, height=680, resizable=True)
        self.result = None
        self._filter_text = ""

        box = ui.vbox(0)
        ui.margins(box, 12, 12, 12, 12)
        # MinWidth 560 / MinHeight 420, less the margins
        ui.size(box, 536, 360)

        top = ui.hbox(0)
        ui.margins(top, 0, 0, 0, 10)
        self.filter_box = ui.entry(padded=True)
        self.filter_box.set_hexpand(True)
        self.filter_box.connect("changed", lambda *_: self._apply(self.filter_box.get_text().strip()))
        top.append(self.filter_box)
        self.count_text = ui.label("", css=("lc-dim",))
        self.count_text.set_valign(Gtk.Align.CENTER)
        ui.margins(self.count_text, 12, 0, 0, 0)
        top.append(self.count_text)
        box.append(top)

        # Filled in from idle time a few at a time, so the window opens at
        # once; the decoded pictures are cached, so reopening is immediate.
        self._all: list[Entry] = []
        self._pending = list(icons.library())
        self._current = current
        self._open = True
        self.store = Gio.ListStore(item_type=Entry)
        self._filter = Gtk.CustomFilter.new(self._passes)
        self.filtered = Gtk.FilterListModel(model=self.store, filter=self._filter)
        self.selection = Gtk.SingleSelection(model=self.filtered, autoselect=False, can_unselect=True)
        self.selection.set_selected(Gtk.INVALID_LIST_POSITION)
        self.selection.connect("notify::selected-item", lambda *_: self._selection_changed())

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup)
        factory.connect("bind", self._bind)
        self.gallery = Gtk.GridView(model=self.selection, factory=factory)
        self.gallery.add_css_class("lc-gallery")
        self.gallery.set_max_columns(1000)
        self.gallery.set_min_columns(1)
        self.gallery.set_single_click_activate(False)
        # Double-click (or Enter on the list) accepts.
        self.gallery.connect("activate", lambda *_: self._accept())
        scroller = ui.scrolled(self.gallery)
        scroller.add_css_class("lc-framed")
        box.append(scroller)

        self.selected_text = ui.label("", css=("lc-dim",), ellipsize=True)
        self.selected_text.set_valign(Gtk.Align.CENTER)
        self.selected_text.set_hexpand(True)
        self.ok_button = ui.button("Use this icon", width=140, focusable=True, on_click=self._accept)
        self.ok_button.set_sensitive(False)
        cancel = ui.button("Cancel", width=100, focusable=True, on_click=self.close)
        self.set_default_button(self.ok_button)
        row = self.buttons_row(self.ok_button, cancel, left=self.selected_text)
        ui.margins(row, 0, 12, 0, 0)
        box.append(row)
        self.set_child(box)

        self._load_some(budget=0.06)
        self._apply("")
        if self._pending:
            GLib.idle_add(self._load_some)

        self.connect("map", lambda *_: self.filter_box.grab_focus())
        self.connect("close-request", self._stop_loading)
        self.connect("destroy", self._stop_loading)

    def _stop_loading(self, *_):
        self._open = False
        return False

    def _load_some(self, budget: float = 0.03):
        if not self._open:
            return False
        started = time.monotonic()
        batch = []
        while self._pending and time.monotonic() - started < budget:
            icon = self._pending.pop(0)
            image = _decode(icon)
            # Icons that cannot be read are left out, as the Windows gallery
            # left them out.
            if image is not None:
                batch.append(Entry(icon, image))
        if batch:
            self._all.extend(batch)
            self.store.splice(self.store.get_n_items(), 0, batch)
            self._show_count()
            self._select_current(batch)
        return bool(self._pending)

    def _select_current(self, batch: list[Entry]) -> None:
        """Start on whatever the shortcut already uses, so reopening shows the
        current choice."""
        wanted = self._current
        if wanted is None or not any(e.icon.reference == wanted for e in batch):
            return
        self._current = None
        if self.selection.get_selected_item() is not None:
            return  # the user has already picked something
        for index in range(self.filtered.get_n_items()):
            if self.filtered.get_item(index).icon.reference == wanted:
                self.selection.set_selected(index)
                GLib.idle_add(self._scroll_to, index)
                break

    def _scroll_to(self, index: int):
        if self._open and index < self.filtered.get_n_items():
            self.gallery.scroll_to(index, Gtk.ListScrollFlags.NONE, None)
        return False

    # ---- cells ----

    def _setup(self, _factory, list_item):
        cell = ui.vbox(0)
        cell.set_valign(Gtk.Align.CENTER)
        # The 104-unit cell, less its 3-unit margin, border and 4-unit padding.
        ui.size(cell, 88, 88)
        picture = Gtk.Image()
        picture.set_halign(Gtk.Align.CENTER)
        ui.size(picture, _IMAGE_SIZE, _IMAGE_SIZE)
        cell.append(picture)
        name = ui.label("", css=("lc-tiny",), xalign=0.5, ellipsize=True)
        name.set_max_width_chars(1)
        ui.margins(name, 0, 6, 0, 0)
        cell.append(name)
        cell.lc_picture = picture
        cell.lc_name = name
        list_item.set_child(cell)

    def _bind(self, _factory, list_item):
        entry: Entry = list_item.get_item()
        cell = list_item.get_child()
        cell.lc_picture.set_from_paintable(entry.image)
        cell.lc_picture.set_pixel_size(theme.px(_IMAGE_SIZE))
        cell.lc_name.set_text(entry.icon.display_name)
        cell.lc_name.set_tooltip_text(entry.icon.display_name)

    # ---- filtering and choosing ----

    def _passes(self, entry: Entry) -> bool:
        text = self._filter_text
        if not text:
            return True
        return text in entry.icon.display_name.casefold() or text in entry.icon.group.casefold()

    def _apply(self, text: str) -> None:
        self._filter_text = text.casefold()
        self._filter.changed(Gtk.FilterChange.DIFFERENT)
        self._show_count()

    def _show_count(self) -> None:
        shown = self.filtered.get_n_items()
        total = len(self._all)
        self.count_text.set_text(f"{total} icons" if shown == total else f"{shown} of {total}")

    def _selected_entry(self) -> Entry | None:
        return self.selection.get_selected_item()

    def _selection_changed(self) -> None:
        entry = self._selected_entry()
        self.ok_button.set_sensitive(entry is not None)
        if entry is None:
            self.selected_text.set_text("")
        elif not entry.icon.group:
            self.selected_text.set_text(entry.icon.display_name)
        else:
            self.selected_text.set_text(f"{entry.icon.group} / {entry.icon.display_name}")

    def _accept(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
        self.finish(entry.icon.reference)


def choose(owner, current: str | None) -> str | None:
    """A "builtin:" reference, or None if the dialog was cancelled."""
    return IconPickerWindow(owner, current).run()
