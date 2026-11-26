"""The centre strip: one ordered list of the app's own commands and whatever
folders or programs were dropped onto it, plus the edit mode that rearranges
them. Ported from DAZ Commander's CenterStrip.cs.

The strip is also the splitter: dragging it anywhere that is not a button
rebalances the two panes.
"""

from __future__ import annotations

import os

from gi.repository import Gdk, GLib, Gtk, Pango

from ..models import settings as settings_model
from ..models.settings import CenterItem, Shortcut
from . import icons, theme, ui
from .reorder import drop_target, file_paths

LARGEST_CENTER_ICON = 42.0
STRIP_TOP = 83


def _letters(text: str, size: float) -> Gtk.Label:
    widget = Gtk.Label(label=text)
    attributes = Pango.AttrList()
    attributes.insert(Pango.attr_size_new_absolute(int(theme.px(size) * Pango.SCALE)))
    attributes.insert(Pango.attr_weight_new(Pango.Weight.BOLD))
    widget.set_attributes(attributes)
    return widget


def short_label(shortcut: Shortcut) -> str:
    """Two characters at most: the strip is only one button wide."""
    name = shortcut.label.strip() or os.path.basename(shortcut.target.rstrip("/"))
    return name.upper() if len(name) <= 2 else name[:2].upper()


class CenterStripMixin:
    # ================= Building =================

    def build_center_strip(self) -> Gtk.Widget:
        self.strip = Gtk.Box()
        self.strip.add_css_class("lc-strip")
        ui.size(self.strip, 52, -1)

        overlay = Gtk.Overlay()
        overlay.set_child(self.strip)
        # buttons that do not fit are cut off at the panes, as in a WPF grid cell
        overlay.set_overflow(Gtk.Overflow.HIDDEN)

        self.center_bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.center_bar.set_halign(Gtk.Align.CENTER)
        self.center_bar.set_valign(Gtk.Align.START)
        ui.margins(self.center_bar, 0, STRIP_TOP, 0, 0)
        overlay.add_overlay(self.center_bar)

        foot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        foot.set_halign(Gtk.Align.CENTER)
        foot.set_valign(Gtk.Align.END)
        ui.margins(foot, 0, 0, 0, 6)
        self.edit_center_button = ui.button(
            child=ui.Glyph(ui.PENCIL, 26), width=46, height=46,
            tooltip="Rearrange this strip - drag the buttons into the order you want",
            on_click=self._toggle_center_edit)
        self.edit_center_button.add_css_class("lc-icon")
        ui.margins(self.edit_center_button, 3, 3, 3, 3)
        foot.append(self.edit_center_button)
        overlay.add_overlay(foot)

        # dragging the strip moves the split
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._strip_drag_begin)
        drag.connect("drag-update", self._strip_drag_update)
        drag.connect("drag-end", lambda *_: self.schedule_save())
        overlay.add_controller(drag)
        overlay.set_cursor(Gdk.Cursor.new_from_name("col-resize"))

        def motion(_t, value, _x, _y):
            if self._center_order.accepts(value):
                return Gdk.DragAction.MOVE
            accepted = not self._center_order.enabled and (value is None or bool(file_paths(value)))
            if accepted:
                self.strip.add_css_class("lc-drop-target")
                return Gdk.DragAction.LINK if value is None else Gdk.DragAction.COPY
            self.strip.remove_css_class("lc-drop-target")
            return 0

        def leave(_t):
            self.strip.remove_css_class("lc-drop-target")

        def drop(_t, value, _x, _y):
            self.strip.remove_css_class("lc-drop-target")
            return self._center_strip_drop(value)

        drop_target(overlay, motion, leave, drop)
        return overlay

    def _strip_drag_begin(self, _gesture, _x, _y):
        self._drag_left_start = self.left.get_width()

    def _strip_drag_update(self, _gesture, dx, _dy):
        total = self.left.get_width() + self.right.get_width()
        if total <= 0:
            return
        self.split.set_ratio((self._drag_left_start + dx) / total)

    def build_center_bar(self):
        self.schedule_save()
        ui.clear(self.center_bar)
        self._scratchpad_button = None
        for item in self.settings.center_bar:
            self.center_bar.append(self._create_center_button(item))
        self.show_toggles()

    def _create_center_button(self, item: CenterItem) -> Gtk.Button:
        button = ui.button(child=self._center_content(item), width=46, height=46,
                           tooltip=self._center_tip(item))
        button.add_css_class("lc-icon")
        ui.margins(button, 3, 3, 3, 3)
        button.lc_center = item
        button.connect("clicked", lambda *_: self._center_clicked(item))
        self._center_order.make_draggable(button, item)
        drop_target(
            button,
            lambda t, value, x, y, b=button: self._center_button_motion(b, item, value, x, y),
            lambda t, b=button: self._center_order.leave(b),
            lambda t, value, x, y, b=button: self._center_button_drop(b, item, value, x, y),
        )
        if item.command == settings_model.SCRATCHPAD:
            self._scratchpad_button = button
        return button

    def _is_toggled_on(self, item: CenterItem) -> bool:
        """Only the scratchpad is a switch; folder buttons are links."""
        return item.command == settings_model.SCRATCHPAD and self.active.scratchpad_visible

    def _center_content(self, item: CenterItem) -> Gtk.Widget:
        look = item.look
        size = look.icon_size_within(LARGEST_CENTER_ICON)
        scale = size / settings_model.USUAL_ICON_SIZE

        # A chosen icon wins, then a label asked to be shown, then the button's own drawing.
        if look.icon_source:
            chosen = icons.shortcut_icon(look, 48)
            if chosen is not None:
                return icons.image(chosen, size)
        if look.show_label and look.label.strip():
            return _letters(short_label(look), 15 * scale)
        if not item.is_built_in:
            icon = icons.shortcut_icon(look, 48)
            if icon is not None:
                return icons.image(icon, size)
            return _letters(short_label(look), 15 * scale)

        command = item.command
        if command == settings_model.VOLUME:
            return _letters("V", 26 * scale)
        if command == settings_model.SCRATCHPAD:
            return _letters("T", 26 * scale)
        if command == settings_model.COPY_NAME:
            return _letters("P", 26 * scale)
        if command == settings_model.COPY_PATH:
            return _letters("FP", 25 * scale)
        if command == settings_model.SEARCH:
            return ui.Glyph(ui.STRIP_SEARCH, 30 * scale)
        if command == settings_model.MATCH:
            return ui.Glyph(ui.STRIP_MATCH, 30 * scale)
        if command == settings_model.QUICK_FOLDER:
            return ui.Glyph(ui.STRIP_QUICK, 32 * scale)
        return _letters("?", 20 * scale)

    def _center_tip(self, item: CenterItem) -> str:
        if item.shortcut is not None and not item.is_built_in:
            shortcut = item.shortcut
            tip = f"{shortcut.label}\n{shortcut.target}"
            if self.opens_in_pane(shortcut):
                tip += "\nClick to open it in the active pane"
            return tip + "\nCtrl+click for its properties"

        command = item.command
        quick = self.settings.quick_folder
        volume = self.settings.volume_folder
        return {
            settings_model.VOLUME: (f"Go to {volume} in the active pane\nCtrl+click to change it" if volume
                                    else "Ctrl+click to choose the folder the V button goes to"),
            settings_model.MATCH: "Match - show the active pane's folder in the other pane",
            settings_model.QUICK_FOLDER: (f"Go to {quick} in the active pane\nCtrl+click to change it" if quick
                                          else "Ctrl+click to choose the folder this button jumps to"),
            settings_model.SCRATCHPAD: "Toggle the active pane into a plain-text scratchpad",
            settings_model.COPY_NAME: "Copy the name to the clipboard",
            settings_model.COPY_PATH: "Copy the full path to the clipboard",
            settings_model.SEARCH: "Find files (Alt+F7)",
        }.get(command, "")

    def show_toggles(self):
        """Lights the scratchpad button when the active pane is showing one."""
        if not hasattr(self, "center_bar"):
            return
        child = self.center_bar.get_first_child()
        while child is not None:
            item = getattr(child, "lc_center", None)
            if item is not None:
                if self._is_toggled_on(item):
                    child.add_css_class("lc-toggled")
                else:
                    child.remove_css_class("lc-toggled")
            child = child.get_next_sibling()

    # ================= Using =================

    def _center_clicked(self, item: CenterItem):
        if self._center_order.enabled:
            return  # in edit mode the buttons are only there to be moved
        # Every button has properties, built-ins included: that is where its icon is chosen.
        if self._ctrl_held():
            self._edit_center_item(item)
            return
        if item.shortcut is not None and not item.is_built_in:
            self.run_shortcut(item.shortcut)
            return
        command = item.command
        if command == settings_model.VOLUME:
            self._go_to_chosen(self.settings.volume_folder, "the V button")
        elif command == settings_model.MATCH:
            self.match_panes()
        elif command == settings_model.QUICK_FOLDER:
            self._go_to_chosen(self.settings.quick_folder, "the arrow")
        elif command == settings_model.SCRATCHPAD:
            self.active.show_scratchpad(not self.active.scratchpad_visible)
            self.show_toggles()
        elif command == settings_model.COPY_NAME:
            self.copy_to_clipboard(False)
        elif command == settings_model.COPY_PATH:
            self.copy_to_clipboard(True)
        elif command == settings_model.SEARCH:
            self.do_search()

    def _go_to_chosen(self, folder: str, what: str):
        # Nothing chosen yet: say where to choose it rather than opening a browser uninvited.
        if not folder:
            self.flash_toolbar_message(f"Ctrl+click {what} to choose its folder")
            return
        if not os.path.isdir(folder):
            self.warn(f"That folder is no longer there:\n{folder}\n\nCtrl+click the button to pick another.")
            return
        self.open_folder(folder)

    def _pick_folder(self, current: str, title: str) -> str | None:
        from .dialogs.pickers import choose_folder

        start = current if os.path.isdir(current) else self.active.real_folder
        return choose_folder(self, title, start)

    def _edit_center_item(self, item: CenterItem):
        from .dialogs import shortcut as shortcut_dialog

        look = item.look
        command = item.command
        # The two buttons with a folder of their own get the folder browser.
        is_quick = command == settings_model.QUICK_FOLDER
        is_volume = command == settings_model.VOLUME
        if is_quick:
            look.target = self.settings.quick_folder
        elif is_volume:
            look.target = self.settings.volume_folder

        note = settings_model.DEFAULT_LABELS.get(command, command) if item.is_built_in and not (is_quick or is_volume) \
            else None

        def changed():
            if is_quick:
                self.settings.quick_folder = look.target
            elif is_volume:
                self.settings.volume_folder = look.target
            self.build_center_bar()

        browse = None
        if is_quick:
            browse = lambda: self._pick_folder(self.settings.quick_folder, "Choose the folder this button jumps to")
        elif is_volume:
            browse = lambda: self._pick_folder(self.settings.volume_folder, "Choose the folder the V button goes to")

        result = shortcut_dialog.edit(self, look, changed=changed, path_note=note, browse=browse,
                                      largest_icon=LARGEST_CENTER_ICON)
        if result == "deleted" and item in self.settings.center_bar:
            self.settings.center_bar.remove(item)
        self.build_center_bar()

    # ================= Edit mode =================

    def _toggle_center_edit(self):
        self._center_order.enabled = not self._center_order.enabled
        self._center_order.clear()
        self._refresh_toolbar_toggles()
        self.build_center_bar()
        if self._center_order.enabled:
            self.flash_toolbar_message("Drag the centre buttons into the order you want")

    def _center_button_motion(self, button, item, value, x, y):
        if self._center_order.accepts(value):
            self._center_order.over(button, x, y)
            return Gdk.DragAction.MOVE
        if self._center_order.enabled:
            return 0
        shortcut = item.shortcut if not item.is_built_in else None
        if shortcut is not None and Shortcut.accepts_files(shortcut.target) and (value is None or file_paths(value)):
            return Gdk.DragAction.COPY
        # otherwise the drop falls to the strip and becomes a new button
        return Gdk.DragAction.LINK if value is None or file_paths(value) else 0

    def _center_button_drop(self, button, item, value, x, y) -> bool:
        if self._center_order.accepts(value):
            after = self._center_order.is_after(button, x, y)
            if self._center_order.drop(self.settings.center_bar, item, after):
                self.build_center_bar()
            return True
        if self._center_order.enabled:
            return False
        paths = file_paths(value)
        shortcut = item.shortcut if not item.is_built_in else None
        if shortcut is not None and Shortcut.accepts_files(shortcut.target) and paths:
            GLib.idle_add(lambda: (self.open_with(shortcut, paths), False)[1])
            return True
        return self._center_strip_drop(value)

    # ================= Dropping something new onto the strip =================

    def _center_strip_drop(self, value) -> bool:
        if self._center_order.accepts(value):
            # a reorder that lands on the strip rather than on a button goes to the end
            if self._center_order.drop(self.settings.center_bar, None, False):
                self.build_center_bar()
            return True
        if self._center_order.enabled:
            return False
        paths = file_paths(value)
        if not paths:
            return False
        GLib.idle_add(lambda: (self._add_center_items(paths), False)[1])
        return True

    def _add_center_items(self, paths: list[str]):
        from .window import shortcut_label_for

        added = duplicates = 0
        for path in paths:
            if any(i.shortcut is not None and not i.is_built_in and i.shortcut.target == path
                   for i in self.settings.center_bar):
                duplicates += 1
                continue
            self.settings.center_bar.append(CenterItem.for_shortcut(
                # the strip is one button wide: icons only
                Shortcut(label=shortcut_label_for(path), target=path, show_label=False)))
            added += 1
        if added:
            self.build_center_bar()
        if not added and duplicates:
            self.flash_toolbar_message("That is already on the strip" if duplicates == 1
                                       else f"All {duplicates} are already on the strip")
