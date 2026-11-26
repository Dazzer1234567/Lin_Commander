"""The main window: Settings menu, workspace toolbar and its extra rows, the
saved-layout bar, the two panes with the centre strip between them, the
command line and the function key bar.

Ported from DAZ Commander's MainWindow.xaml(.cs). The file commands live in
commands.py and the centre strip in center.py, as mixins of this class, the
way the Windows code split them across partial-class files.
"""

from __future__ import annotations

import os

from gi.repository import Gdk, Gio, GLib, GObject, Gtk

from ..models import settings as settings_model
from ..models.settings import AppSettings, PaneLayout, Shortcut, Workspace
from ..models import zip_folder
from . import icons, progress, theme, ui
from .center import CenterStripMixin
from .commands import CommandsMixin
from .dialogs import base as dialogs
from .file_panel import FilePanel
from .reorder import BarReorder, drop_target, file_paths

LARGEST_SHORTCUT_ICON = 36.0
APP_NAME = "Lin Commander"


class SplitLayout(Gtk.Widget):
    """Left pane, centre strip, right pane. The strip is the splitter: it is
    dragged anywhere that is not a button to rebalance the panes."""

    __gtype_name__ = "LcSplitLayout"

    def __init__(self, left: Gtk.Widget, strip: Gtk.Widget, right: Gtk.Widget, ratio: float):
        super().__init__()
        self.left, self.strip, self.right = left, strip, right
        self.ratio = ratio
        for child in (left, strip, right):
            child.set_parent(self)
        self.set_hexpand(True)
        self.set_vexpand(True)

    def do_dispose(self):
        for child in (self.left, self.strip, self.right):
            if child.get_parent() is self:
                child.unparent()

    def do_measure(self, orientation, for_size):
        minimum = natural = 0
        for child in (self.left, self.strip, self.right):
            cmin, cnat, _b1, _b2 = child.measure(orientation, -1)
            if orientation == Gtk.Orientation.HORIZONTAL:
                minimum += cmin
                natural += cnat
            else:
                minimum = max(minimum, cmin)
                natural = max(natural, cnat)
        return minimum, natural, -1, -1

    def do_size_allocate(self, width, height, baseline):
        strip_w = self.strip.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
        rest = max(0, width - strip_w)
        left_min = self.left.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        right_min = self.right.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        left_w = int(round(rest * self.ratio))
        left_w = min(max(left_w, left_min), max(left_min, rest - right_min))
        right_w = max(0, rest - left_w)
        self._alloc(self.left, 0, left_w, height)
        self._alloc(self.strip, left_w, strip_w, height)
        self._alloc(self.right, left_w + strip_w, right_w, height)

    @staticmethod
    def _alloc(child, x, width, height):
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), 0, int(width), int(height)
        child.size_allocate(rect, -1)

    def set_ratio(self, ratio: float):
        self.ratio = min(max(ratio, 0.15), 0.85)
        self.queue_allocate()

    def actual_ratio(self) -> float:
        left = self.left.get_width()
        right = self.right.get_width()
        return left / (left + right) if left + right > 0 else self.ratio


class MainWindow(CommandsMixin, CenterStripMixin, Gtk.ApplicationWindow):
    def __init__(self, app, left_start=None, right_start=None):
        super().__init__(application=app)
        self.add_css_class("lc-window")
        self.settings = AppSettings.load()
        self._ready = False
        self._save_timer = 0
        self._message_timer = 0
        self._suppress_workspace = False
        self._shortcut_order = BarReorder("shortcut", horizontal=True)
        self._center_order = BarReorder("center", horizontal=False)
        self._scratchpad_button = None

        theme.apply(self.settings.theme, self.settings.ui_scale)

        self.left = FilePanel()
        self.right = FilePanel()
        self._active = None

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.add_css_class("lc-root")
        root.append(self._build_menu())
        root.append(self._build_toolbar())
        root.append(self._build_layout_bar())
        root.append(self._build_panes())
        root.append(self._build_command_line())
        root.append(self._build_function_keys())

        overlay = Gtk.Overlay()
        overlay.set_child(root)
        progress.set_host(overlay)
        self.set_child(overlay)

        for pane in (self.left, self.right):
            pane.connect("activated", lambda p: self.set_active(p))
            pane.connect("path-changed", lambda _p: self._update_chrome())
            pane.connect("files-dropped", lambda _p, paths, folder, move: self.transfer_dropped(paths, folder, move))

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._key_pressed)
        self.add_controller(keys)

        thumbs = Gtk.GestureClick(button=0)
        thumbs.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        thumbs.connect("pressed", self._mouse_pressed)
        self.add_controller(thumbs)

        # The panes watch their folders, but some places cannot be watched -
        # coming back to the window catches those up.
        self.connect("notify::is-active", lambda *_: self.is_active() and self._catch_up_quietly())
        self.connect("close-request", self._on_close)
        theme.on_change(self._theme_changed)

        self._load(left_start, right_start)

    # ================= Lifecycle =================

    def _load(self, left_start, right_start):
        s = self.settings
        self.set_default_size(int(s.window_width), int(s.window_height))
        if s.maximized:
            self.maximize()

        self.left.show_hidden = self.right.show_hidden = s.show_hidden
        zip_folder.clear_old_temp()

        self._start_in(self.left, left_start or s.left_path)
        self._start_in(self.right, right_start or s.right_path)

        self._init_workspaces()
        self.build_center_bar()
        self._sync_menu_state()
        self.set_active(self.left)
        self._ready = True

    @staticmethod
    def _start_in(pane: FilePanel, path: str):
        """A pane is never left empty: if the place has gone it starts at home."""
        if path and FilePanel.can_show(path) and pane.navigate(path):
            return
        pane.navigate(GLib.get_home_dir())

    def _on_close(self, *_):
        if self._save_timer:
            GLib.source_remove(self._save_timer)
            self._save_timer = 0
        self._save_settings()
        return False

    def schedule_save(self):
        """Writes a moment after something changes, not only on the way out:
        the process can end without its window ever closing."""
        if not self._ready:
            return
        if self._save_timer:
            GLib.source_remove(self._save_timer)
        self._save_timer = GLib.timeout_add(500, self._save_tick)

    def _save_tick(self):
        self._save_timer = 0
        self._save_settings()
        return GLib.SOURCE_REMOVE

    def _save_settings(self):
        s = self.settings
        s.left_path = self.left.current_path
        s.right_path = self.right.current_path
        s.maximized = self.is_maximized()
        if not s.maximized:
            width, height = self.get_width(), self.get_height()
            if width > 0 and height > 0:
                s.window_width, s.window_height = width, height
        s.split_ratio = self.split.actual_ratio()
        s.show_hidden = self.left.show_hidden
        workspace = self.current_workspace
        s.active_workspace = workspace.name if workspace else ""
        s.save()

    # ================= Active pane =================

    @property
    def active(self) -> FilePanel:
        return self._active or self.left

    @property
    def other(self) -> FilePanel:
        return self.right if self.active is self.left else self.left

    def set_active(self, pane: FilePanel):
        if self._active is pane:
            return
        self._active = pane
        pane.set_active(True)
        self.other.set_active(False)
        self._update_chrome()
        self.show_toggles()

    def _update_chrome(self):
        self.set_title(f"{APP_NAME} — {self.active.current_path}")
        self.prompt_label.set_text(self.active.current_path + ">")

    def warn(self, message: str):
        dialogs.warn(self, message)

    # ================= Menu =================

    def _build_menu(self) -> Gtk.Widget:
        group = Gio.SimpleActionGroup()

        def action(name, callback, parameter=None, state=None):
            if state is not None:
                act = Gio.SimpleAction.new_stateful(name, parameter, state)
            else:
                act = Gio.SimpleAction.new(name, parameter)
            act.connect("activate", callback)
            group.add_action(act)
            return act

        action("multirename", lambda *_: self.do_multi_rename())
        self._theme_action = action(
            "theme", lambda a, v: self.apply_theme(v.get_string()), GLib.VariantType.new("s"),
            GLib.Variant("s", self.settings.theme),
        )
        self._scale_action = action(
            "scale", lambda a, v: self.apply_ui_scale(float(v.get_string())), GLib.VariantType.new("s"),
            GLib.Variant("s", _scale_key(self.settings.ui_scale)),
        )
        action("bigger", lambda *_: self.step_ui_scale(+1))
        action("smaller", lambda *_: self.step_ui_scale(-1))
        self._hidden_action = action("hidden", lambda *_: self.toggle_hidden(), state=GLib.Variant("b", False))
        self.insert_action_group("lc", group)

        def item(text, act, accel=None, target=None):
            entry = Gio.MenuItem.new(text, None)
            if target is not None:
                entry.set_action_and_target_value(act, target)
            else:
                entry.set_detailed_action(act)
            if accel:
                entry.set_attribute_value("accel", GLib.Variant("s", accel))
            return entry

        settings_menu = Gio.Menu()
        first = Gio.Menu()
        first.append_item(item("_Multi-rename tool...", "lc.multirename", "<Control>m"))
        settings_menu.append_section(None, first)

        second = Gio.Menu()
        colours = Gio.Menu()
        colours.append_item(item("_Dark", "lc.theme", target=GLib.Variant("s", "dark")))
        colours.append_item(item("_Light", "lc.theme", target=GLib.Variant("s", "light")))
        second.append_submenu("_Colours", colours)

        sizes = Gio.Menu()
        rungs = Gio.Menu()
        for step in settings_model.SCALE_LADDER:
            rungs.append_item(item(f"{step * 100:.0f}%", "lc.scale",
                                   "<Control>0" if abs(step - 1.0) < 0.001 else None,
                                   GLib.Variant("s", _scale_key(step))))
        sizes.append_section(None, rungs)
        steps = Gio.Menu()
        steps.append_item(item("_Bigger", "lc.bigger", "<Control>plus"))
        steps.append_item(item("_Smaller", "lc.smaller", "<Control>minus"))
        sizes.append_section(None, steps)
        second.append_submenu("_Interface size", sizes)
        settings_menu.append_section(None, second)

        third = Gio.Menu()
        third.append_item(item("Show _hidden files", "lc.hidden", "<Control>h"))
        settings_menu.append_section(None, third)

        model = Gio.Menu()
        model.append_submenu("_Settings", settings_menu)
        bar = Gtk.PopoverMenuBar.new_from_model(model)
        bar.add_css_class("lc-menubar")
        return bar

    def _sync_menu_state(self):
        self._theme_action.set_state(GLib.Variant("s", self.settings.theme))
        self._scale_action.set_state(GLib.Variant("s", _scale_key(self.settings.ui_scale)))
        self._hidden_action.set_state(GLib.Variant("b", self.left.show_hidden))

    # ================= Colours and size =================

    def apply_theme(self, name: str):
        self.settings.theme = "light" if name == "light" else "dark"
        icons.clear_caches()
        theme.apply(self.settings.theme, None)
        self._sync_menu_state()
        self.schedule_save()

    def _theme_changed(self):
        # Glyph SVG icons are drawn in the text colour: draw the bars again.
        if self._ready:
            self.build_shortcut_bar()
            self.build_center_bar()
            self._refresh_toolbar_toggles()

    def apply_ui_scale(self, value: float):
        value = settings_model.nearest_scale(value)
        self.settings.ui_scale = value
        theme.apply(None, value)
        ui.rescale()
        self._sync_menu_state()
        if self._ready:
            self.build_shortcut_bar()
            self.build_layout_bar()
            self.build_center_bar()
        self.schedule_save()

    def step_ui_scale(self, direction: int):
        ladder = settings_model.SCALE_LADDER
        index = ladder.index(settings_model.nearest_scale(self.settings.ui_scale))
        self.apply_ui_scale(ladder[min(max(index + direction, 0), len(ladder) - 1)])

    # ================= Workspace toolbar =================

    def _toolbar_button(self, svg: str, glyph: float, tooltip: str, on_click) -> Gtk.Button:
        button = ui.button(child=ui.Glyph(svg, glyph), css=("lc-icon",), tooltip=tooltip,
                           width=44, height=40, on_click=on_click)
        ui.margins(button, 0, 1, 6, 1)
        return button

    def _build_toolbar(self) -> Gtk.Widget:
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        self.toolbar = Gtk.Box()
        self.toolbar.add_css_class("lc-bar")
        ui.margins(self.toolbar, 3, 3, 3, 0)
        inner = Gtk.Box()
        ui.margins(inner, 2, 1, 2, 1)
        inner.set_hexpand(True)
        self.toolbar.append(inner)

        self.workspace_box = ui.ComboButton(width=190, height=34)
        self.workspace_box.set_valign(Gtk.Align.CENTER)
        self.workspace_box.set_tooltip_text("Workspace - each one keeps its own set of shortcuts")
        self.workspace_box.connect("selected", lambda *_: self._workspace_selected())
        ui.context_menu(self.workspace_box, [
            ("Rename workspace...", self._rename_workspace),
            ("Delete workspace", self._delete_workspace),
        ])
        inner.append(self.workspace_box)

        middle = Gtk.Overlay()
        middle.set_hexpand(True)
        ui.margins(middle, 10, 0, 10, 0)
        self.shortcut_bar = Gtk.Box()
        self.shortcut_bar.set_valign(Gtk.Align.CENTER)
        middle.set_child(self.shortcut_bar)
        self.shortcut_hint = ui.label("No shortcuts yet - drag a folder, program or file onto this bar",
                                      css=("lc-dim",))
        self.shortcut_hint.set_valign(Gtk.Align.CENTER)
        self.shortcut_hint.set_halign(Gtk.Align.START)
        self.shortcut_hint.set_can_target(False)
        middle.add_overlay(self.shortcut_hint)
        self.toolbar_message = ui.label("", css=("lc-toolbar-message",))
        self.toolbar_message.set_halign(Gtk.Align.END)
        self.toolbar_message.set_valign(Gtk.Align.CENTER)
        self.toolbar_message.set_can_target(False)
        self.toolbar_message.set_visible(False)
        middle.add_overlay(self.toolbar_message)
        inner.append(middle)

        tools = Gtk.Box()
        tools.append(self._toolbar_button(ui.PLUS, 14, "Add another row of shortcuts below this one",
                                          self._add_shortcut_row))
        tools.append(self._toolbar_button(ui.ZIP, 17, "Pack files into a zip file (Alt+F5)", self.do_pack))
        tools.append(self._toolbar_button(ui.UNZIP, 17, "Unpack zip files (Alt+F9)", self.do_unpack))
        tools.append(self._toolbar_button(ui.MAGNIFIER, 16.4, "Find files (Alt+F7)", self.do_search))
        self.edit_shortcuts_button = self._toolbar_button(
            ui.PENCIL, 22, "Rearrange this bar - drag the buttons into the order you want", self._toggle_shortcut_edit)
        tools.append(self.edit_shortcuts_button)
        gear = self._toolbar_button(ui.GEAR, 20, "Workspaces - add or remove", self._manage_workspaces)
        ui.margins(gear, 0, 1, 0, 1)
        tools.append(gear)
        inner.append(tools)

        self.toolbar.lc_row = 0
        self._make_bar_droppable(self.toolbar, 0)
        column.append(self.toolbar)

        self.extra_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        column.append(self.extra_rows)
        return column

    @property
    def current_workspace(self) -> Workspace | None:
        return self.workspace_box.selected_data

    def _init_workspaces(self):
        active = next((w for w in self.settings.workspaces if w.name == self.settings.active_workspace), None)
        self._bind_workspaces(active or self.settings.workspaces[0])

    def _bind_workspaces(self, select: Workspace | None):
        self.schedule_save()
        self.workspace_box.set_items([(w.name, w) for w in self.settings.workspaces],
                                     select or (self.settings.workspaces[0] if self.settings.workspaces else None),
                                     keep=False)
        workspace = self.current_workspace
        self.settings.active_workspace = workspace.name if workspace else ""
        self.build_shortcut_bar()
        self.build_layout_bar()

    def _workspace_selected(self):
        workspace = self.current_workspace
        self.settings.active_workspace = workspace.name if workspace else ""
        self.build_shortcut_bar()
        self.build_layout_bar()
        self.schedule_save()
        self.active.focus_list()

    def build_shortcut_bar(self):
        self.schedule_save()
        ui.clear(self.shortcut_bar)
        ui.clear(self.extra_rows)
        workspace = self.current_workspace
        buttons = workspace.buttons if workspace else []
        if workspace is not None:
            # A row number left over from a row since removed would hide the button for good.
            workspace.shortcut_rows = max(1, workspace.shortcut_rows)
            for shortcut in buttons:
                shortcut.row = min(max(shortcut.row, 0), workspace.shortcut_rows - 1)
            for shortcut in workspace.buttons_on_row(0):
                self.shortcut_bar.append(self._create_shortcut_button(shortcut))
            for row in range(1, workspace.shortcut_rows):
                self.extra_rows.append(self._create_shortcut_row(workspace, row))
        self.shortcut_hint.set_visible(len(buttons) == 0)

    def _create_shortcut_row(self, workspace: Workspace, row: int) -> Gtk.Widget:
        bar = Gtk.Box()
        bar.add_css_class("lc-bar")
        bar.lc_row = row
        ui.margins(bar, 3, 3, 3, 0)

        layout = Gtk.Box()
        ui.margins(layout, 2, 1, 2, 1)
        layout.set_hexpand(True)
        bar.append(layout)

        area = Gtk.Overlay()
        area.set_hexpand(True)
        ui.margins(area, 4, 0, 10, 0)
        ui.size(area, -1, 42)
        buttons = Gtk.Box()
        buttons.set_valign(Gtk.Align.CENTER)
        on_row = workspace.buttons_on_row(row)
        for shortcut in on_row:
            buttons.append(self._create_shortcut_button(shortcut))
        area.set_child(buttons)
        if not on_row:
            hint = ui.label("Empty row - drag a folder, program or file onto it", css=("lc-dim",))
            hint.set_halign(Gtk.Align.START)
            hint.set_valign(Gtk.Align.CENTER)
            hint.set_can_target(False)
            area.add_overlay(hint)
        layout.append(area)

        remove = ui.button(child=ui.Glyph(ui.MINUS, 14), css=("lc-icon",), width=44, height=40,
                           tooltip="Remove this row" if not on_row
                           else "Remove this row - its shortcuts move up to the row above",
                           on_click=lambda r=row: self._remove_shortcut_row(r))
        ui.margins(remove, 0, 1, 0, 1)
        layout.append(remove)

        self._make_bar_droppable(bar, row)
        return bar

    def _add_shortcut_row(self):
        workspace = self.current_workspace
        if workspace is None:
            return
        workspace.shortcut_rows = max(1, workspace.shortcut_rows) + 1
        self.build_shortcut_bar()

    def _remove_shortcut_row(self, row: int):
        """Nothing on it is lost: its shortcuts go on the end of the row above."""
        workspace = self.current_workspace
        if workspace is None or row < 1:
            return
        moving = [b for b in workspace.buttons if b.row == row]
        for shortcut in moving:
            workspace.buttons.remove(shortcut)
            shortcut.row = row - 1
            workspace.buttons.append(shortcut)
        for shortcut in workspace.buttons:
            if shortcut.row > row:
                shortcut.row -= 1
        workspace.shortcut_rows = max(1, workspace.shortcut_rows - 1)
        self.build_shortcut_bar()

    def _create_shortcut_button(self, shortcut: Shortcut) -> Gtk.Button:
        layout = Gtk.Box()
        layout.set_valign(Gtk.Align.CENTER)
        has_label = shortcut.show_label and bool(shortcut.label.strip())
        icon = icons.shortcut_icon(shortcut, 48)
        if icon is not None:
            size = shortcut.icon_size_within(LARGEST_SHORTCUT_ICON)
            image = icons.image(icon, size)
            if has_label:
                ui.margins(image, 0, 0, 8, 0)
            layout.append(image)
        if has_label or icon is None:
            text = shortcut.label if has_label else os.path.basename(shortcut.target.rstrip("/"))
            layout.append(ui.label(text))

        button = ui.button(child=layout, css=("lc-shortcut",), tooltip=self._shortcut_tip(shortcut, has_label),
                           height=40)
        if not has_label and icon is not None:
            button.add_css_class("lc-icon-only")
        ui.margins(button, 0, 1, 4, 1)
        button.lc_shortcut = shortcut
        button.connect("clicked", lambda b: self._shortcut_clicked(b, shortcut))
        self._shortcut_order.make_draggable(button, shortcut)

        drop_target(
            button,
            lambda t, value, x, y, b=button: self._shortcut_button_motion(b, shortcut, value, x, y),
            lambda t, b=button: self._shortcut_order.leave(b),
            lambda t, value, x, y, b=button: self._shortcut_button_drop(b, shortcut, value, x, y),
        )
        ui.context_menu(button, [
            ("Properties...", lambda: self.edit_shortcut(shortcut)),
            ("Remove shortcut", lambda: self.remove_shortcut(shortcut)),
        ])
        return button

    def _shortcut_tip(self, shortcut: Shortcut, has_label: bool) -> str:
        tip = shortcut.target if has_label or not shortcut.label else f"{shortcut.label}\n{shortcut.target}"
        if self.opens_in_pane(shortcut):
            tip += "\nClick to open it in the active pane"
        return tip

    @staticmethod
    def opens_in_pane(shortcut: Shortcut) -> bool:
        target = shortcut.target
        return os.path.isdir(target) or (zip_folder.is_zip(target) and os.path.isfile(target))

    def _shortcut_clicked(self, button, shortcut: Shortcut):
        if self._shortcut_order.enabled:
            return  # rearranging: the buttons are only to be moved
        if self._ctrl_held():
            self.edit_shortcut(shortcut)
            return
        self.run_shortcut(shortcut)

    def _ctrl_held(self) -> bool:
        display = self.get_display()
        seat = display.get_default_seat() if display else None
        keyboard = seat.get_keyboard() if seat else None
        return bool(keyboard and keyboard.get_modifier_state() & Gdk.ModifierType.CONTROL_MASK)

    def edit_shortcut(self, shortcut: Shortcut):
        from .dialogs import shortcut as shortcut_dialog

        result = shortcut_dialog.edit(self, shortcut, changed=self.build_shortcut_bar,
                                      largest_icon=LARGEST_SHORTCUT_ICON)
        if result == "deleted":
            self.remove_shortcut(shortcut)
        else:
            self.build_shortcut_bar()

    def remove_shortcut(self, shortcut: Shortcut):
        workspace = self.current_workspace
        if workspace is not None and shortcut in workspace.buttons:
            workspace.buttons.remove(shortcut)
        self.build_shortcut_bar()

    # ---- dropping onto the toolbar ----

    def _make_bar_droppable(self, bar: Gtk.Widget, row: int):
        def motion(_t, value, _x, _y):
            if self._shortcut_order.accepts(value):
                return Gdk.DragAction.MOVE
            accepted = not self._shortcut_order.enabled and (value is None or bool(file_paths(value)))
            if accepted:
                bar.add_css_class("lc-drop-target")
                return Gdk.DragAction.LINK if value is None else Gdk.DragAction.COPY
            bar.remove_css_class("lc-drop-target")
            return 0

        def leave(_t):
            bar.remove_css_class("lc-drop-target")

        def drop(_t, value, _x, _y):
            bar.remove_css_class("lc-drop-target")
            return self._toolbar_drop(row, value)

        drop_target(bar, motion, leave, drop)

    def _toolbar_drop(self, row: int, value) -> bool:
        workspace = self.current_workspace
        if workspace is None:
            return False
        if self._shortcut_order.accepts(value):
            dragged = self._shortcut_order.dragging
            if self._shortcut_order.drop(workspace.buttons, None, False):
                if dragged is not None:
                    dragged.row = row
                self.build_shortcut_bar()
            return True
        if self._shortcut_order.enabled:
            return False
        paths = file_paths(value)
        if not paths:
            return False
        GLib.idle_add(lambda: (self._add_shortcuts(workspace, row, paths), False)[1])
        return True

    def _add_shortcuts(self, workspace: Workspace, row: int, paths: list[str]):
        added = moved = duplicates = 0
        for path in paths:
            existing = next((b for b in workspace.buttons if b.target == path), None)
            if existing is not None:
                # Already on another row: dropping it here means "put it on this row".
                if existing.row != row:
                    workspace.buttons.remove(existing)
                    existing.row = row
                    workspace.buttons.append(existing)
                    moved += 1
                else:
                    duplicates += 1
                continue
            workspace.buttons.append(Shortcut(label=shortcut_label_for(path), target=path,
                                              show_label=not Shortcut.is_application(path), row=row))
            added += 1
        if added + moved > 0:
            self.build_shortcut_bar()
        # Silently ignoring a duplicate looks exactly like drag and drop being broken.
        if added + moved == 0 and duplicates > 0:
            self.flash_toolbar_message(
                f'Already in "{workspace.name}"' if duplicates == 1
                else f'All {duplicates} already in "{workspace.name}"'
            )

    def _shortcut_button_motion(self, button, shortcut, value, x, y):
        if self._shortcut_order.accepts(value):
            self._shortcut_order.over(button, x, y)
            return Gdk.DragAction.MOVE
        if self._shortcut_order.enabled:
            return 0
        if value is None or file_paths(value):
            return Gdk.DragAction.COPY
        return 0

    def _shortcut_button_drop(self, button, shortcut, value, x, y) -> bool:
        workspace = self.current_workspace
        if self._shortcut_order.accepts(value):
            after = self._shortcut_order.is_after(button, x, y)
            dragged = self._shortcut_order.dragging
            if workspace is not None and self._shortcut_order.drop(workspace.buttons, shortcut, after):
                if dragged is not None:
                    dragged.row = shortcut.row
                self.build_shortcut_bar()
            return True
        if self._shortcut_order.enabled:
            return False
        paths = file_paths(value)
        if not paths:
            return False
        if Shortcut.accepts_files(shortcut.target):
            GLib.idle_add(lambda: (self.open_with(shortcut, paths), False)[1])
        elif workspace is not None:
            # Not a program that takes files: the drop becomes a new shortcut.
            GLib.idle_add(lambda: (self._add_shortcuts(workspace, shortcut.row, paths), False)[1])
        return True

    def _toggle_shortcut_edit(self):
        self._shortcut_order.enabled = not self._shortcut_order.enabled
        self._shortcut_order.clear()
        self._refresh_toolbar_toggles()
        if self._shortcut_order.enabled:
            self.flash_toolbar_message("Drag the buttons into the order you want")

    def _refresh_toolbar_toggles(self):
        for button, on in ((self.edit_shortcuts_button, self._shortcut_order.enabled),
                           (self.edit_center_button, self._center_order.enabled)):
            if on:
                button.add_css_class("lc-toggled-fg")
            else:
                button.remove_css_class("lc-toggled-fg")

    def flash_toolbar_message(self, text: str):
        self.toolbar_message.set_text(text)
        self.toolbar_message.set_visible(True)
        if self._message_timer:
            GLib.source_remove(self._message_timer)
        self._message_timer = GLib.timeout_add(2500, self._hide_message)

    def _hide_message(self):
        self._message_timer = 0
        self.toolbar_message.set_visible(False)
        return GLib.SOURCE_REMOVE

    # ---- workspaces ----

    def _manage_workspaces(self):
        from .dialogs import workspaces as workspaces_dialog

        def changed():
            current = self.current_workspace
            self._bind_workspaces(current if current in self.settings.workspaces
                                  else (self.settings.workspaces[0] if self.settings.workspaces else None))

        workspaces_dialog.manage(self, self.settings.workspaces, self._add_workspace, changed)

    def _add_workspace(self) -> Workspace | None:
        name = self._ask_workspace_name("New workspace", "Name the new workspace:", "")
        if name is None:
            return None
        workspace = Workspace(name=name)
        self.settings.workspaces.append(workspace)
        return workspace

    def _rename_workspace(self):
        workspace = self.current_workspace
        if workspace is None:
            return
        name = self._ask_workspace_name("Rename workspace", "New name:", workspace.name, workspace)
        if name is None:
            return
        workspace.name = name
        self._bind_workspaces(workspace)

    def _delete_workspace(self):
        workspace = self.current_workspace
        if workspace is None:
            return
        if len(self.settings.workspaces) == 1:
            self.warn("This is the only workspace - there has to be at least one.")
            return
        count = len(workspace.buttons)
        shortcuts = "1 shortcut" if count == 1 else f"{count} shortcuts"
        if not dialogs.confirm(self, f'Delete the workspace "{workspace.name}" and its {shortcuts}?',
                               "Delete workspace", "Delete"):
            return
        self.settings.workspaces.remove(workspace)
        self._bind_workspaces(self.settings.workspaces[0])

    def _ask_workspace_name(self, title, prompt, initial, allow=None) -> str | None:
        while True:
            name = dialogs.ask(self, title, prompt, initial)
            name = name.strip() if name else ""
            if not name:
                return None
            clash = next((w for w in self.settings.workspaces
                          if w is not allow and w.name.lower() == name.lower()), None)
            if clash is None:
                return name
            self.warn(f'A workspace called "{clash.name}" already exists.')
            initial = name

    # ================= Saved pane layouts =================

    def _build_layout_bar(self) -> Gtk.Widget:
        bar = Gtk.Box()
        bar.add_css_class("lc-bar")
        ui.margins(bar, 3, 3, 3, 0)
        inner = Gtk.Box()
        inner.set_hexpand(True)
        ui.margins(inner, 3, 2, 3, 2)
        bar.append(inner)

        area = Gtk.Overlay()
        area.set_hexpand(True)
        ui.margins(area, 0, 0, 10, 0)
        self.layout_buttons = Gtk.Box()
        self.layout_buttons.set_valign(Gtk.Align.CENTER)
        area.set_child(self.layout_buttons)
        self.layout_hint = ui.label("No saved layouts - the plus button saves both panes as they are now",
                                    css=("lc-dim",))
        self.layout_hint.set_halign(Gtk.Align.START)
        self.layout_hint.set_valign(Gtk.Align.CENTER)
        self.layout_hint.set_can_target(False)
        ui.margins(self.layout_hint, 7, 0, 0, 0)
        area.add_overlay(self.layout_hint)
        inner.append(area)

        add = ui.button("+", css=("lc-icon",), width=34, height=56,
                        tooltip="Save the current left and right folders as a layout",
                        on_click=self._add_layout)
        ui.margins(add, 3, 2, 3, 2)
        inner.append(add)
        return bar

    def build_layout_bar(self):
        self.schedule_save()
        ui.clear(self.layout_buttons)
        workspace = self.current_workspace
        layouts = workspace.layouts if workspace else []
        for layout in layouts:
            self.layout_buttons.append(self._create_layout_button(layout))
        self.layout_hint.set_visible(len(layouts) == 0)

    def _create_layout_button(self, layout: PaneLayout) -> Gtk.Button:
        stack = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        stack.set_valign(Gtk.Align.CENTER)
        title = ui.label(layout.name, css=("lc-semibold",), ellipsize=True)
        stack.append(title)
        summary = ui.label(layout.summary, css=("lc-small", "lc-dim"), ellipsize=True)
        ui.margins(summary, 0, 2, 0, 0)
        stack.append(summary)

        width = min(max(layout.width, settings_model.LAYOUT_MIN_WIDTH), settings_model.LAYOUT_MAX_WIDTH)
        button = ui.button(child=stack, css=("lc-layout",), tooltip=f"{layout.left_path}\n{layout.right_path}",
                           width=width, height=56)
        ui.margins(button, 0, 2, 5, 2)
        button.lc_layout = layout
        button.lc_title = title
        button.connect("clicked", lambda *_: self._layout_clicked(layout))
        ui.context_menu(button, [
            ("Properties...", lambda: self._edit_layout(layout)),
            ("Update to current panes", lambda: self._update_layout(layout)),
            ("Remove layout", lambda: self._remove_layout(layout)),
        ])
        return button

    def _layout_clicked(self, layout: PaneLayout):
        if self._ctrl_held():
            self._edit_layout(layout)
            return
        self.show_listing(self.left)
        self.show_listing(self.right)
        if FilePanel.can_show(layout.left_path):
            self.left.navigate(layout.left_path)
        if FilePanel.can_show(layout.right_path):
            self.right.navigate(layout.right_path)
        self.active.focus_list()

    def _add_layout(self):
        from .dialogs import layout as layout_dialog

        workspace = self.current_workspace
        if workspace is None:
            return
        layout = PaneLayout(name=self._suggest_layout_name(), left_path=self.left.current_path,
                            right_path=self.right.current_path)
        # On the bar before the dialog opens, so width changes have something to resize.
        workspace.layouts.append(layout)
        self.build_layout_bar()
        if layout_dialog.show(self, layout, True, self._preview_layout(layout)) == "saved":
            self.build_layout_bar()
            return
        workspace.layouts.remove(layout)
        self.build_layout_bar()

    def _preview_layout(self, layout: PaneLayout):
        def preview(name: str, width: float):
            child = self.layout_buttons.get_first_child()
            while child is not None:
                if getattr(child, "lc_layout", None) is layout:
                    ui.size(child, min(max(width, settings_model.LAYOUT_MIN_WIDTH),
                                       settings_model.LAYOUT_MAX_WIDTH), 56)
                    child.lc_title.set_text(name)
                    return
                child = child.get_next_sibling()

        return preview

    def _suggest_layout_name(self) -> str:
        def leaf(path: str) -> str:
            name = os.path.basename(path.rstrip("/"))
            return name or path.rstrip("/") or "/"

        return f"{leaf(self.left.current_path)} / {leaf(self.right.current_path)}"

    def _edit_layout(self, layout: PaneLayout):
        from .dialogs import layout as layout_dialog

        if layout_dialog.show(self, layout, False, self._preview_layout(layout)) == "deleted":
            self._remove_layout(layout)
        else:
            self.build_layout_bar()

    def _update_layout(self, layout: PaneLayout):
        layout.left_path = self.left.current_path
        layout.right_path = self.right.current_path
        self.build_layout_bar()

    def _remove_layout(self, layout: PaneLayout):
        workspace = self.current_workspace
        if workspace is not None and layout in workspace.layouts:
            workspace.layouts.remove(layout)
        self.build_layout_bar()

    # ================= Panes, command line, function keys =================

    def _build_panes(self) -> Gtk.Widget:
        strip = self.build_center_strip()
        self.split = SplitLayout(self.left, strip, self.right, self.settings.split_ratio)
        ui.margins(self.split, 3, 3, 3, 3)
        return self.split

    def _build_command_line(self) -> Gtk.Widget:
        row = Gtk.Box()
        ui.margins(row, 3, 0, 3, 3)
        self.prompt_label = ui.label("", css=("lc-mono", "lc-dim"))
        self.prompt_label.set_valign(Gtk.Align.CENTER)
        ui.margins(self.prompt_label, 2, 0, 6, 0)
        row.append(self.prompt_label)
        self.command_line = ui.entry(mono=True)
        self.command_line.set_hexpand(True)
        self.command_line.connect("activate", self._command_entered)
        row.append(self.command_line)
        return row

    def _build_function_keys(self) -> Gtk.Widget:
        row = Gtk.Box(homogeneous=True)
        ui.margins(row, 3, 0, 3, 3)
        for text, handler in (
            ("F3 View", self.do_view),
            ("F4 Edit", self.do_edit),
            ("F5 Copy", lambda: self.do_transfer(False)),
            ("F6 Move", lambda: self.do_transfer(True)),
            ("F7 NewDir", self.do_new_folder),
            ("F8 Delete", lambda: self.do_delete(True)),
            ("Alt+F4 Exit", self.close),
        ):
            button = ui.button(text, css=("lc-fn",), on_click=handler)
            ui.margins(button, 0, 0, 2, 0)
            row.append(button)
        return row

    # ================= Keyboard and mouse =================

    def _list_has_focus(self) -> bool:
        focus = self.get_focus()
        # A row the list has just replaced keeps the focus while detached.
        if focus is not None and focus.get_root() is None and "ColumnView" in type(focus).__name__:
            return not self.active.scratchpad_visible
        while focus is not None:
            if isinstance(focus, (Gtk.Entry, Gtk.Text, Gtk.TextView)):
                return False
            if isinstance(focus, Gtk.ColumnView) and focus in (self.left.view, self.right.view):
                return True
            focus = focus.get_parent()
        return False

    def _key_pressed(self, _controller, keyval, _code, state):
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        alt = bool(state & Gdk.ModifierType.ALT_MASK)
        k = keyval
        lower = Gdk.keyval_to_lower(k)

        # Tab swaps panes, but only from a file list so other fields keep normal tabbing.
        if k in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab) and not ctrl and not alt and self._list_has_focus():
            self.set_active(self.other)
            return True

        if k == Gdk.KEY_F3:
            self.do_view()
        elif k == Gdk.KEY_F4 and alt:
            self.close()
        elif k == Gdk.KEY_F4:
            self.do_edit()
        elif k == Gdk.KEY_F5 and alt:
            self.do_pack()
        elif k == Gdk.KEY_F5:
            self.do_transfer(False)
        elif k == Gdk.KEY_F6 and shift:
            self.active.begin_rename_from_keyboard()
        elif k == Gdk.KEY_F6:
            self.do_transfer(True)
        elif k == Gdk.KEY_F7 and alt:
            self.do_search()
        elif k == Gdk.KEY_F9 and alt:
            self.do_unpack()
        elif k == Gdk.KEY_F7:
            self.do_new_folder()
        elif k in (Gdk.KEY_F8, Gdk.KEY_Delete, Gdk.KEY_KP_Delete) and self._list_has_focus():
            self.do_delete(not shift)
        elif k == Gdk.KEY_F1 and alt:
            self.left.open_drive_list()
        elif k == Gdk.KEY_F2 and alt:
            self.right.open_drive_list()
        elif k == Gdk.KEY_F2:
            self.active.begin_rename_from_keyboard()
        elif k in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and alt:
            self.do_properties()
        elif lower == Gdk.KEY_r and ctrl and not shift:
            self.refresh_both()
        elif lower == Gdk.KEY_u and ctrl and not shift:
            self.swap_panels()
        elif lower == Gdk.KEY_h and ctrl and not shift:
            self.toggle_hidden()
        elif lower == Gdk.KEY_m and ctrl and not shift:
            self.do_multi_rename()
        elif ctrl and k in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
            self.step_ui_scale(+1)
        elif ctrl and k in (Gdk.KEY_minus, Gdk.KEY_underscore, Gdk.KEY_KP_Subtract):
            self.step_ui_scale(-1)
        elif ctrl and k in (Gdk.KEY_0, Gdk.KEY_KP_0, Gdk.KEY_KP_Insert) and not shift:
            self.apply_ui_scale(1.0)
        elif lower == Gdk.KEY_c and ctrl and shift:
            self.open_console()
        elif lower == Gdk.KEY_e and ctrl and shift:
            self.open_file_manager()
        elif k in (Gdk.KEY_Left, Gdk.KEY_Right) and ctrl and self._list_has_focus():
            # Only from a file list: where text is typed these move a word at a time.
            self.target_equals_source()
        else:
            return False
        return True

    def _mouse_pressed(self, gesture, _n, x, y):
        """Thumb buttons: back goes up a level, forward goes into the highlighted
        folder, in whichever pane is pointed at."""
        button = gesture.get_current_button()
        if button not in (8, 9):
            return
        target = None
        picked = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        while picked is not None:
            if picked in (self.left, self.right):
                target = picked
                break
            picked = picked.get_parent()
        target = target or self.active
        self.set_active(target)
        if button == 8:
            target.go_up()
        else:
            target.enter_highlighted_directory()
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    # ================= Command line =================

    def _command_entered(self, entry):
        command = entry.get_text().strip()
        if not command:
            return
        self.run_command(command)
        entry.set_text("")


def shortcut_label_for(path: str) -> str:
    """Folders keep their name; files drop the extension, which reads better
    on a button."""
    trimmed = path.rstrip("/") or "/"
    if os.path.isdir(trimmed):
        return os.path.basename(trimmed) or trimmed
    if trimmed.lower().endswith(".desktop"):
        try:
            app = Gio.DesktopAppInfo.new_from_filename(trimmed)
            if app is not None and app.get_name():
                return app.get_name()
        except (TypeError, GLib.Error):
            pass
    stem = os.path.splitext(os.path.basename(trimmed))[0]
    return stem or os.path.basename(trimmed)


def _scale_key(value: float) -> str:
    return f"{settings_model.nearest_scale(value):.2f}"
