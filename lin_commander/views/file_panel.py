"""One pane: drive bar, path box, file list (or scratchpad), selection summary.

Ported from DAZ Commander's Controls/FilePanel.xaml(.cs). The behaviour is the
Windows pane's; the plumbing is GTK's: a ColumnView over a filtered list
store, a key controller in the capture phase so Space, Enter and typed
letters reach the pane before the list's own handling, and a click gesture
that carries Total Commander's marking rules.
"""

from __future__ import annotations

import os
import time

from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Pango

from ..models import lister, network, plain_text, shell
from ..models import zip_folder
from ..models.file_item import Attr, FileItem, SortColumn, format_count
from . import icons, theme, ui
from .dialogs import base as dialogs

RENAME_CLICK_WINDOW_MS = 1000
RESYNC_DELAY_MS = 250
PER_FILE_ICON_LIMIT = 2000
ROW_ICON = 16


def _double_click_ms() -> int:
    settings = Gtk.Settings.get_default()
    try:
        return int(settings.get_property("gtk-double-click-time")) if settings else 400
    except TypeError:
        return 400


class FilePanel(Gtk.Box):
    __gtype_name__ = "LcFilePanel"

    __gsignals__ = {
        "activated": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "path-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "files-dropped": (GObject.SignalFlags.RUN_FIRST, None, (object, str, bool)),
    }

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.add_css_class("lc-pane")
        self.set_hexpand(True)
        self.set_vexpand(True)

        self.current_path = ""
        self.archive: zip_folder.ZipLocation | None = None
        self.show_hidden = False
        self._sort_column = SortColumn.NAME
        self._sort_descending = False
        self._is_active = False
        self._filter = ""
        self._showing_results = False
        self._computers: list = []
        self._monitor = None
        self._monitor_path = None
        self._resync_timer = 0
        self._last_clicked = None
        self._last_click_at = 0.0
        self._mark_on_release = None
        self._drag_armed = False
        self._fresh_caret = None
        self._fresh_length = 0
        self._editing_item = None
        self._suppress_sort_signal = False

        self._build_drive_bar()
        self._build_path_box()
        self._build_list()
        self._build_status()

        self._populate_drives()
        self._find_computers_in_background()

    # ================= Building =================

    def _build_drive_bar(self):
        self.drive_bar = Gtk.Box()
        self.drive_bar.add_css_class("lc-header-bg")

        self.drive_box = ui.ComboButton(width=160)
        ui.margins(self.drive_box, 3, 3, 3, 3)
        self.drive_box.on_open = self._drive_list_opened
        self.drive_box.connect("selected", self._drive_selected)
        self.drive_bar.append(self.drive_box)

        self.free_space = ui.label("", css=("lc-dim",), xalign=1.0)
        self.free_space.set_hexpand(True)
        ui.margins(self.free_space, 6, 0, 6, 0)
        self.drive_bar.append(self.free_space)

        up = ui.button("U", css=("lc-icon",), tooltip="Up one level (Backspace)", width=34, height=28,
                       on_click=self._up_clicked)
        ui.margins(up, 6, 3, 3, 3)
        self.drive_bar.append(up)
        self.append(self.drive_bar)

    def _build_path_box(self):
        self.path_box = ui.entry()
        ui.margins(self.path_box, 3, 0, 3, 3)
        self.path_box.connect("activate", self._path_entered)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._path_key)
        self.path_box.add_controller(keys)
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_: self.emit("activated"))
        self.path_box.add_controller(focus)
        self.append(self.path_box)

    def _build_list(self):
        self.store = Gio.ListStore(item_type=FileItem)
        self._custom_filter = Gtk.CustomFilter.new(self._passes_filter)
        self.filtered = Gtk.FilterListModel(model=self.store, filter=self._custom_filter)
        self.selection = Gtk.SingleSelection(model=self.filtered, autoselect=False, can_unselect=True)
        self.selection.connect("selection-changed", lambda *_: None)

        self.view = Gtk.ColumnView(model=self.selection)
        self.view.add_css_class("lc-pane-list")
        self.view.set_reorderable(False)
        self.view.set_show_row_separators(False)
        self.view.set_show_column_separators(False)
        self.view.set_single_click_activate(False)
        self.view.set_focusable(True)

        self._columns = {}
        self._add_column("Name", SortColumn.NAME, 300, self._setup_name, self._bind_name, self._unbind_name,
                         expand=True)
        self._add_column("Ext", SortColumn.EXTENSION, 60, self._setup_text, lambda li: self._bind_text(li, "extension"))
        self._add_column("Size", SortColumn.SIZE, 95, lambda li: self._setup_text(li, xalign=1.0, right=8),
                         lambda li: self._bind_text(li, "size_text"))
        self._add_column("Date", SortColumn.DATE, 135, self._setup_text, lambda li: self._bind_text(li, "date_text"))
        self._add_column("Attr", SortColumn.ATTRIBUTES, 55, lambda li: self._setup_text(li, mono=True),
                         lambda li: self._bind_text(li, "attr_text"))
        ui.on_rescale(self._apply_column_widths)

        sorter = self.view.get_sorter()
        if sorter is not None:
            sorter.connect("changed", self._sort_changed)

        # keyboard, captured before the list's own handling
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._list_key)
        self.view.add_controller(keys)

        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_: self.emit("activated"))
        self.view.add_controller(focus)

        click = Gtk.GestureClick(button=0)
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", self._list_pressed)
        click.connect("released", self._list_released)
        self.view.add_controller(click)

        drag = Gtk.DragSource()
        drag.set_actions(Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        drag.connect("prepare", self._drag_prepare)
        # The click gesture runs in the capture phase and claims every press,
        # which stops the press from ever reaching the bubble phase and denies
        # it to every ungrouped gesture on the widget. So the drag source has
        # to run in the same phase and share the click's claim, or no drag
        # ever starts from the list.
        drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.view.add_controller(drag)
        drag.group(click)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        drop.connect("motion", self._drop_motion)
        drop.connect("drop", self._drop)
        self.view.add_controller(drop)

        self.list_scroller = ui.scrolled(self.view, horizontal=False)

        # Plain-text scratchpad, shown in place of the listing
        self.scratchpad = Gtk.TextView()
        self.scratchpad.add_css_class("lc-text")
        self.scratchpad.add_css_class("lc-scratchpad")
        self.scratchpad.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.scratchpad.set_monospace(True)
        self.scratchpad.set_left_margin(theme.px(8))
        self.scratchpad.set_right_margin(theme.px(8))
        self.scratchpad.set_top_margin(theme.px(6))
        self.scratchpad.set_bottom_margin(theme.px(6))
        buffer = self.scratchpad.get_buffer()
        buffer.connect("insert-text", self._scratchpad_insert)
        buffer.connect("changed", lambda *_: self.scratchpad_visible and self._update_status())
        focus2 = Gtk.EventControllerFocus()
        focus2.connect("enter", lambda *_: self.emit("activated"))
        self.scratchpad.add_controller(focus2)
        self._inserting_clean = False
        self.scratch_scroller = ui.scrolled(self.scratchpad)
        self.scratch_scroller.set_visible(False)

        stack = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        stack.set_vexpand(True)
        stack.append(self.list_scroller)
        stack.append(self.scratch_scroller)

        overlay = Gtk.Overlay()
        overlay.set_child(stack)
        overlay.set_vexpand(True)

        self.search_badge = Gtk.Box()
        self.search_badge.add_css_class("lc-badge")
        self.search_badge.set_halign(Gtk.Align.START)
        self.search_badge.set_valign(Gtk.Align.END)
        self.search_badge.set_can_target(False)
        ui.margins(self.search_badge, 6, 6, 6, 6)
        self.search_text = ui.label("")
        self.search_badge.append(self.search_text)
        self.search_badge.set_visible(False)
        overlay.add_overlay(self.search_badge)
        self.append(overlay)

    def _build_status(self):
        bar = Gtk.Box()
        bar.add_css_class("lc-status")
        self.status = ui.label("", css=("lc-dim",), ellipsize=True)
        self.status.set_hexpand(True)
        bar.append(self.status)
        self.append(bar)

    # ---- columns ----

    def _add_column(self, title, sort_column, width, setup, bind, unbind=None, expand=False):
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", lambda _f, li: setup(li))
        factory.connect("bind", lambda _f, li: bind(li))
        factory.connect("unbind", lambda _f, li: (unbind or self._unbind_cell)(li))
        column = Gtk.ColumnViewColumn(title=title, factory=factory)
        column.set_resizable(True)
        column.set_expand(expand)
        # The column sorts nothing itself: clicking its header only tells the
        # pane which order to use, which keeps ".." first and folders above files.
        column.set_sorter(Gtk.CustomSorter.new(lambda *_: 0))
        column.lc_base_width = width
        column.lc_sort = sort_column
        self.view.append_column(column)
        self._columns[sort_column] = column
        if not expand:
            column.set_fixed_width(theme.px(width))
        else:
            column.set_fixed_width(-1)

    def _apply_column_widths(self):
        for column in self._columns.values():
            if not column.get_expand():
                column.set_fixed_width(theme.px(column.lc_base_width))

    def _setup_text(self, list_item, xalign=0.0, right=0, mono=False):
        widget = Gtk.Label(xalign=xalign)
        widget.add_css_class("lc-cell")
        widget.set_ellipsize(Pango.EllipsizeMode.END)
        widget.lc_handlers = []
        if mono:
            widget.add_css_class("lc-mono")
        if right:
            # padding, not a margin: a margin would leave a gap in a marked row's colour
            widget.add_css_class("lc-pad-right")
        list_item.set_child(widget)

    def _bind_text(self, list_item, attribute):
        item = list_item.get_item()
        widget = list_item.get_child()
        widget.lc_item = item
        widget.set_text(getattr(item, attribute))
        self._follow_marked(widget, item)

    def _follow_marked(self, widget, item):
        """Marked rows are coloured through their cells: GTK does not want its
        own row widgets restyled while it binds them."""
        self._show_marked(widget, item)
        widget.lc_handlers = [item.connect("notify::marked", lambda i, _p, w=widget: self._show_marked(w, i))]

    def _unbind_cell(self, list_item):
        widget = list_item.get_child()
        item = getattr(widget, "lc_item", None)
        if item is not None:
            for handler in getattr(widget, "lc_handlers", []):
                item.disconnect(handler)
        widget.lc_handlers = []
        widget.lc_item = None

    def _setup_name(self, list_item):
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        box.add_css_class("lc-cell")
        holder = Gtk.Box()
        holder.set_size_request(theme.px(16), theme.px(16))
        holder.set_valign(Gtk.Align.CENTER)
        ui.margins(holder, 2, 0, 5, 0)
        icon = Gtk.Image()
        icon.set_pixel_size(theme.px(ROW_ICON))
        up = ui.Glyph(ui.UP_ARROW, 16)
        up.add_css_class("lc-up-glyph")
        holder.append(icon)
        holder.append(up)
        box.append(holder)

        text = Gtk.Label(xalign=0.0)
        text.set_ellipsize(Pango.EllipsizeMode.END)
        text.set_hexpand(True)
        box.append(text)

        editor = ui.entry(css=("lc-rename",))
        editor.set_hexpand(True)
        editor.set_visible(False)
        editor.connect("activate", self._commit_rename)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._editor_key)
        editor.add_controller(keys)
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", self._editor_left)
        editor.add_controller(focus)
        box.append(editor)

        box.lc_icon = icon
        box.lc_up = up
        box.lc_text = text
        box.lc_editor = editor
        box.lc_handlers = []
        list_item.set_child(box)

    def _bind_name(self, list_item):
        item = list_item.get_item()
        box = list_item.get_child()
        box.lc_item = item
        box.lc_editor.lc_item = item
        box.lc_text.set_text(item.display_name)
        box.lc_up.set_visible(item.is_parent)
        box.lc_icon.set_visible(not item.is_parent)
        box.lc_icon.set_pixel_size(theme.px(ROW_ICON))
        if item.icon is not None:
            box.lc_icon.set_from_paintable(item.icon)
        else:
            box.lc_icon.clear()
        self._show_editing(box, item)
        self._show_marked(box, item)
        box.lc_handlers = [
            item.connect("notify::marked", lambda i, _p, b=box: self._show_marked(b, i)),
            item.connect("notify::editing", lambda i, _p, b=box: self._show_editing(b, i)),
        ]

    def _unbind_name(self, list_item):
        box = list_item.get_child()
        item = getattr(box, "lc_item", None)
        if item is not None:
            for handler in box.lc_handlers:
                item.disconnect(handler)
        box.lc_handlers = []
        box.lc_item = None

    @staticmethod
    def _show_marked(widget, item):
        if item.marked:
            widget.add_css_class("lc-marked")
        else:
            widget.remove_css_class("lc-marked")

    def _show_editing(self, box, item):
        editing = bool(item.editing)
        box.lc_text.set_visible(not editing)
        box.lc_editor.set_visible(editing)

    # ================= Public surface =================

    @property
    def in_archive(self) -> bool:
        return self.archive is not None

    @property
    def real_folder(self) -> str:
        """A folder that is really there: the pane's own, the one its zip file
        sits in, or the local mount of a share."""
        if self.archive is not None:
            return self.archive.folder
        return network.to_local(self.current_path)

    @property
    def in_share_list(self) -> bool:
        return network.is_server_only(self.current_path)

    @staticmethod
    def can_show(path: str | None) -> bool:
        if not path or not path.strip():
            return False
        path = network.normalize(path.strip())
        if network.is_network_path(path):
            server = network.server(path)
            if not network.answers(server):
                return False
            if network.is_server_only(path):
                return True
            return network.folder_exists(path)
        return os.path.isdir(path) or zip_folder.locate(path) is not None

    @property
    def cursor_item(self) -> FileItem | None:
        """None while the scratchpad shows: a command must not act on a file
        the pane is not showing."""
        if self.scratchpad_visible:
            return None
        return self.selection.get_selected_item()

    def visible_items(self) -> list[FileItem]:
        return [self.filtered.get_item(i) for i in range(self.filtered.get_n_items())]

    def get_action_items(self) -> list[FileItem]:
        """Marked entries, or the one under the cursor when nothing is marked.
        Only what the filter shows; never ".."."""
        if self.scratchpad_visible:
            return []
        marked = [i for i in self.visible_items() if i.marked and not i.is_parent]
        if marked:
            return marked
        cursor = self.cursor_item
        return [] if cursor is None or cursor.is_parent else [cursor]

    def set_active(self, active: bool) -> None:
        self._is_active = active
        if active:
            self.add_css_class("lc-active")
            self.view.add_css_class("lc-active-list")
            self.focus_list()
        else:
            self.remove_css_class("lc-active")
            self.view.remove_css_class("lc-active-list")

    def focus_list(self) -> None:
        if self.scratchpad_visible:
            self.scratchpad.grab_focus()
            return
        self.view.grab_focus()
        self._focus_cursor_row()

    def _focus_cursor_row(self):
        position = self.selection.get_selected()
        if position == Gtk.INVALID_LIST_POSITION or position >= self.filtered.get_n_items():
            return
        try:
            self.view.scroll_to(position, None, Gtk.ListScrollFlags.FOCUS, None)
        except (TypeError, AttributeError):
            pass

    def _select_item(self, item: FileItem | None, scroll: bool = True):
        if item is None:
            self.selection.set_selected(Gtk.INVALID_LIST_POSITION)
            return
        for index in range(self.filtered.get_n_items()):
            if self.filtered.get_item(index) is item:
                self.selection.set_selected(index)
                if scroll:
                    try:
                        self.view.scroll_to(index, None,
                                            Gtk.ListScrollFlags.FOCUS if self._is_active and self.view.has_focus()
                                            else Gtk.ListScrollFlags.NONE, None)
                    except (TypeError, AttributeError):
                        pass
                return

    # ================= Navigation =================

    def _owner(self):
        root = self.get_root()
        return root if isinstance(root, Gtk.Window) else None

    def navigate(self, path: str, focus_name: str | None = None) -> bool:
        """Shows a folder, a folder inside a zip file, or a computer's shares.
        False means it could not be shown and the pane stayed put."""
        path = self._normalize(path)

        if network.is_network_path(path) and not self._reach_network_path(path):
            return False

        share_list = network.is_server_only(path)
        is_folder = not share_list and network.folder_exists(path)
        archive = None if (share_list or is_folder) else zip_folder.locate(path)

        if not share_list and not is_folder and archive is None:
            dialogs.warn(self._owner(), f"Directory not found:\n{path}")
            return False

        try:
            if share_list:
                listed = self._list_shares(path)
            elif archive is None:
                display = path
                listed = lister.list_directory(network.to_local(path), self.show_hidden,
                                               parent_of=lambda _p, d=display: network.parent(d))
            else:
                listed = zip_folder.list_folder(archive, self.show_hidden)
        except Exception as error:
            if archive is None:
                dialogs.warn(self._owner(), f"Cannot read directory:\n{_message(error)}")
            else:
                dialogs.warn(self._owner(), f"Cannot read {os.path.basename(archive.archive)}:\n{_message(error)}")
            return False

        lister.sort_items(listed, self._sort_column, self._sort_descending)
        self._attach_icons(listed, on_disk=archive is None)

        self.archive = archive
        self.current_path = archive.path if archive is not None else path
        self.path_box.set_text(self.current_path)
        self._showing_results = False

        if archive is None and not share_list:
            self._watch_folder(network.to_local(path))
        else:
            self._stop_watching()

        self._filter = ""
        self.search_badge.set_visible(False)

        self._cancel_rename()
        self.store.splice(0, self.store.get_n_items(), listed)
        self._custom_filter.changed(Gtk.FilterChange.LESS_STRICT)

        self._select_by_name(focus_name)
        self._update_drive_selection()
        self._update_free_space()
        self._update_status()
        self.emit("path-changed")
        return True

    def _normalize(self, path: str) -> str:
        path = os.path.expandvars(os.path.expanduser(path.strip().strip('"')))
        path = network.normalize(path)
        if network.is_network_path(path):
            return network.tidy(path)
        if not os.path.isabs(path):
            base = self.real_folder if self.current_path else GLib.get_home_dir()
            path = os.path.join(base, path)
        normal = os.path.normpath(path)
        return "/" if normal == "//" else normal

    def show_results(self, results: list[FileItem], description: str) -> None:
        """Search results in place of a folder listing - Total Commander's
        "feed to listbox". No "..", no one path; refreshing puts it back."""
        self._attach_icons(results, on_disk=True)
        self._showing_results = True
        self._stop_watching()
        self._filter = ""
        self.search_badge.set_visible(False)
        for item in results:
            item.marked = False
        self.store.splice(0, self.store.get_n_items(), list(results))
        self._custom_filter.changed(Gtk.FilterChange.LESS_STRICT)
        self.path_box.set_text(description)
        if self.filtered.get_n_items():
            self.selection.set_selected(0)
        if self._is_active:
            self._focus_cursor_row()
        total = sum(i.size for i in results)
        self.status.set_text(f"{format_count(len(results))} search results  —  {lister.format_bytes(total)}")

    def refresh(self, focus_name: str | None = None) -> None:
        """Re-reads the folder, keeping the cursor on the same entry if it can."""
        if not self.current_path:
            return
        current = self.selection.get_selected_item()
        self.navigate(self.current_path, focus_name or (current.file_name if current else None))

    def enter_highlighted_directory(self) -> None:
        """The mouse forward button. Only ever goes into folders and zip files:
        a stray thumb click must never launch a program."""
        item = self.cursor_item
        if item is not None and (item.is_directory or zip_folder.is_zip(item.file_name)):
            self._activate(item)

    def go_up(self) -> None:
        parent = network.parent(self.current_path) if self.archive is None else os.path.dirname(self.current_path)
        if not parent:
            return
        name = network.last_name(self.current_path) if network.is_network_path(self.current_path) \
            else os.path.basename(self.current_path.rstrip("/"))
        self.navigate(parent, name)

    def _activate(self, item: FileItem) -> None:
        if item.is_parent:
            self.go_up()
            return
        if item.is_directory:
            self.navigate(item.full_path)
            return
        try:
            path = item.full_path
            # A file inside an archive is not on disk to be opened, so a copy is
            # put out for the purpose. Changes to that copy do not go back.
            if self.archive is not None:
                path = zip_folder.extract_to_temp(self.archive, item.file_name)
            if zip_folder.is_zip(path):
                self.navigate(path)
                return
            shell.open_default(path)
        except Exception as error:
            dialogs.warn(self._owner(), f"Cannot open file:\n{_message(error)}")

    def readable_cursor_file(self) -> str | None:
        """A path on disk for the file under the cursor: inside an archive, a
        temporary copy made now."""
        item = self.cursor_item
        if item is None or item.is_directory:
            return None
        if self.archive is None:
            return item.full_path
        try:
            return zip_folder.extract_to_temp(self.archive, item.file_name)
        except Exception as error:
            dialogs.warn(self._owner(), f"Cannot read {item.file_name}:\n{_message(error)}")
            return None

    def _select_by_name(self, name: str | None):
        target = None
        items = self.visible_items()
        if name:
            target = next((i for i in items if i.file_name == name), None)
        if target is None:
            target = next((i for i in items if not i.is_parent), None) or (items[0] if items else None)
        if target is None:
            return
        self._select_item(target)
        if self._is_active:
            GLib.idle_add(lambda: (self._focus_cursor_row() if self.view.has_focus() else None, False)[1])

    def _attach_icons(self, items: list[FileItem], on_disk: bool = True):
        folder = icons.folder_icon(ROW_ICON)
        cheap = len(items) > PER_FILE_ICON_LIMIT
        for item in items:
            if item.is_parent:
                continue
            if item.is_directory:
                item.icon = folder
            elif not on_disk or cheap or network.is_network_path(network.from_local(item.full_path)):
                item.icon = icons.type_icon(item.file_name, ROW_ICON)
            else:
                item.icon = icons.file_icon(item.full_path, ROW_ICON)

    # ================= Other computers =================

    def _computer_name(self, server: str) -> str:
        for computer in self._computers:
            if computer.address == server:
                return computer.name
        return server

    def _reach_network_path(self, path: str) -> bool:
        from .dialogs.login import log_in

        server = network.server(path)
        share_list = network.is_server_only(path)
        remote = path if share_list else network.share_root(path)

        if not network.answers(server):
            dialogs.warn(self._owner(),
                         f"Cannot open {self._computer_name(server)}:\n{network.describe(network.UNREACHABLE)}\n\n{path}")
            return False

        if not share_list and network.folder_exists(remote):
            return True

        error = network.mount(remote)
        if error is None:
            return True

        if network.needs_login(error):
            return log_in(self._owner(), remote, self._computer_name(server), error)

        dialogs.warn(self._owner(), f"Cannot open {self._computer_name(server)}:\n{network.describe(error)}\n\n{path}")
        return False

    def _list_shares(self, server_path: str) -> list[FileItem]:
        server = network.server(server_path)
        names, error = network.list_shares(server)
        if error:
            raise OSError(network.describe(error))
        return [
            FileItem(full_path=f"//{server}/{name}", file_name=name, display_name=name, extension="",
                     is_directory=True, attributes=Attr.DIRECTORY)
            for name in names
        ]

    # ================= Watching the folder =================

    def _watch_folder(self, path: str):
        if self._monitor is not None and self._monitor_path == path:
            return
        self._stop_watching()
        try:
            monitor = Gio.File.new_for_path(path).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
            monitor.connect("changed", lambda *_: self._schedule_resync())
            self._monitor = monitor
            self._monitor_path = path
        except GLib.Error:
            pass  # some places cannot be watched; coming back to the window catches them up

    def _stop_watching(self):
        if self._monitor is not None:
            self._monitor.cancel()
        self._monitor = None
        self._monitor_path = None

    def _schedule_resync(self):
        # Not restarted by every event, so a file still growing shows up while
        # it is written instead of only once it stops.
        if self._resync_timer == 0:
            self._resync_timer = GLib.timeout_add(RESYNC_DELAY_MS, self._resync_tick)

    def _resync_tick(self):
        self._resync_timer = 0
        self.resync()
        return GLib.SOURCE_REMOVE

    def resync(self) -> None:
        """Brings the listing up to date with the disk, changing only the rows
        that changed and keeping marks, the filter and the scroll position."""
        if self._showing_results or not self.current_path:
            return
        if any(i.editing for i in self._all_items()):
            self._schedule_resync()
            return

        if self.archive is not None:
            if not os.path.isfile(self.archive.archive):
                self.navigate(_nearest_folder(self.archive.folder))
            return

        if self.in_share_list:
            return

        if not network.folder_exists(self.current_path):
            up = network.parent(self.current_path)
            while up and not network.folder_exists(up):
                up = network.parent(up)
            if up:
                self.navigate(up)
            return

        try:
            listed = lister.list_directory(network.to_local(self.current_path), self.show_hidden,
                                           parent_of=lambda _p: network.parent(self.current_path))
        except OSError:
            return
        lister.sort_items(listed, self._sort_column, self._sort_descending)

        old = {self._row_key(i): i for i in self._all_items()}
        fresh, added = [], []
        for item in listed:
            was = old.get(self._row_key(item))
            if was is not None:
                if _same_entry(was, item):
                    fresh.append(was)
                    continue
                item.marked = was.marked
            fresh.append(item)
            added.append(item)

        current = self._all_items()
        if not added and len(fresh) == len(current) and all(a is b for a, b in zip(fresh, current)):
            return

        self._attach_icons(added)
        cursor = self.selection.get_selected_item()
        cursor_index = self.selection.get_selected()

        keep = {id(i) for i in fresh}
        for index in range(self.store.get_n_items() - 1, -1, -1):
            if id(self.store.get_item(index)) not in keep:
                self.store.remove(index)
        for index, item in enumerate(fresh):
            if index < self.store.get_n_items() and self.store.get_item(index) is item:
                continue
            found = -1
            for j in range(index + 1, self.store.get_n_items()):
                if self.store.get_item(j) is item:
                    found = j
                    break
            if found >= 0:
                self.store.remove(found)
            self.store.insert(index, item)

        if cursor is not None:
            if id(cursor) in keep:
                self._select_item(cursor, scroll=False)
            else:
                same = next((i for i in self.visible_items() if self._row_key(i) == self._row_key(cursor)), None)
                if same is not None:
                    self._select_item(same, scroll=False)
                elif self.filtered.get_n_items():
                    self.selection.set_selected(min(max(cursor_index, 0), self.filtered.get_n_items() - 1))

        self._update_free_space()
        self._update_status()

    def _all_items(self) -> list[FileItem]:
        return [self.store.get_item(i) for i in range(self.store.get_n_items())]

    @staticmethod
    def _row_key(item: FileItem) -> str:
        return "" if item.is_parent else item.file_name

    # ================= Drives =================

    def _drive_entries(self) -> list[tuple[str, str]]:
        entries = [("/", "/")]
        home = GLib.get_home_dir()
        entries.append((f"{home}  [Home]", home))
        seen = {"/", home}
        try:
            for mount in Gio.VolumeMonitor.get().get_mounts():
                root = mount.get_root()
                path = root.get_path() if root else None
                if not path or path in seen or "/gvfs/" in path:
                    continue
                seen.add(path)
                name = mount.get_name()
                entries.append((f"{path}  [{name}]" if name else path, path))
        except Exception:
            pass
        for base in ("/mnt", f"/media/{GLib.get_user_name()}", f"/run/media/{GLib.get_user_name()}"):
            try:
                for name in sorted(os.listdir(base)):
                    path = os.path.join(base, name)
                    if path not in seen and os.path.ismount(path):
                        seen.add(path)
                        entries.append((path, path))
            except OSError:
                pass
        for computer in self._computers:
            entries.append((f"{computer.name}  [Tailscale]", computer.root))
        return entries

    def _populate_drives(self):
        self.drive_box.set_items(self._drive_entries())

    def _find_computers_in_background(self):
        import threading

        def work():
            found = network.tailscale_computers()
            GLib.idle_add(lambda: (self._show_computers(found), False)[1])

        threading.Thread(target=work, daemon=True).start()

    def _show_computers(self, found):
        self._computers = list(found)
        self._populate_drives()
        self._update_drive_selection()

    def _drive_list_opened(self):
        # Drives come and go, and so do computers: the list is made afresh.
        self._show_computers(network.tailscale_computers(1500))

    def _update_drive_selection(self):
        if network.is_network_path(self.current_path):
            self.drive_box.select_data("//" + network.server(self.current_path))
            return
        path = self.real_folder or "/"
        best, best_len = "/", 0
        for _text, root in self._drive_entries_cached():
            if root.startswith("//"):
                continue
            if (path == root or path.startswith(root.rstrip("/") + "/")) and len(root) > best_len:
                best, best_len = root, len(root)
        self.drive_box.select_data(best)

    def _drive_entries_cached(self):
        return self.drive_box._items

    def _update_free_space(self):
        try:
            if not self.in_share_list:
                stats = os.statvfs(self.real_folder)
                free = stats.f_bavail * stats.f_frsize
                total = stats.f_blocks * stats.f_frsize
                if total > 0:
                    self.free_space.set_text(f"{lister.format_bytes(free)} free of {lister.format_bytes(total)}")
                    return
        except OSError:
            pass
        self.free_space.set_text("")

    def _drive_selected(self, _combo, _index):
        root = self.drive_box.selected_data
        if root is None:
            return
        self.emit("activated")
        if not self.navigate(root):
            self._update_drive_selection()
        self.focus_list()

    def open_drive_list(self) -> None:
        self.drive_box.open()

    def _up_clicked(self):
        self.emit("activated")
        self.go_up()
        self.focus_list()

    # ================= Rename in place =================

    @staticmethod
    def _stem_length(item: FileItem, name: str) -> int:
        """The part a rename aims at: everything before the extension."""
        if item.is_directory or not item.extension:
            return len(name)
        return max(0, len(name) - (len(item.extension) + 1))

    def _editor_for(self, item: FileItem):
        found = []

        def walk(widget):
            child = widget.get_first_child()
            while child is not None:
                if getattr(child, "lc_editor", None) is not None and getattr(child, "lc_item", None) is item:
                    found.append(child.lc_editor)
                    return
                walk(child)
                if found:
                    return
                child = child.get_next_sibling()

        walk(self.view)
        return found[0] if found else None

    def _begin_rename(self, item: FileItem, caret: int | None):
        for other in self._all_items():
            other.editing = False
        item.editing = True
        self._editing_item = item

        def start():
            editor = self._editor_for(item)
            if editor is None:
                return False
            self._end_fresh(editor)
            editor.set_text(item.file_name)
            editor.grab_focus()
            stem = self._stem_length(item, item.file_name)
            editor.select_region(0, stem)
            if caret is not None:
                # Typing adds at the click point while Delete clears the
                # selected name: the caret is hidden while both are wanted.
                self._fresh_caret = min(caret, len(item.file_name))
                self._fresh_length = stem
                editor.add_css_class("lc-fresh")
            return False

        GLib.idle_add(start)

    def begin_rename_from_keyboard(self) -> None:
        if self.in_archive or self.in_share_list or self._showing_results:
            return
        item = self.cursor_item
        if item is None or item.is_parent:
            return
        self._select_item(item)
        self._begin_rename(item, None)

    def _end_fresh(self, editor):
        self._fresh_caret = None
        editor.remove_css_class("lc-fresh")

    def _cancel_rename(self):
        for item in self._all_items():
            if item.editing:
                item.editing = False
        self._editing_item = None
        self._fresh_caret = None

    def _editor_key(self, controller, keyval, _code, state):
        editor = controller.get_widget()
        if keyval == Gdk.KEY_Escape:
            self._end_fresh(editor)
            item = getattr(editor, "lc_item", None)
            if item is not None:
                item.editing = False
            self.focus_list()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._end_fresh(editor)
            return False  # "activate" commits
        if self._fresh_caret is None:
            return False

        text = editor.get_text()
        at = min(self._fresh_caret, len(text))
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        ctrl = bool(state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK))

        if keyval == Gdk.KEY_Delete:
            length = min(self._fresh_length, len(text))
            self._end_fresh(editor)
            if length > 0:
                editor.set_text(text[length:])
            editor.set_position(0)
            return True
        if keyval == Gdk.KEY_BackSpace:
            self._end_fresh(editor)
            if at > 0:
                editor.set_text(text[: at - 1] + text[at:])
                at -= 1
            editor.set_position(at)
            return True
        if keyval in (Gdk.KEY_Left, Gdk.KEY_Right) and not shift:
            self._end_fresh(editor)
            editor.set_position(max(0, at - 1) if keyval == Gdk.KEY_Left else min(len(text), at + 1))
            return True
        char = Gdk.keyval_to_unicode(keyval)
        if char and not ctrl and chr(char).isprintable():
            typed = chr(char)
            self._end_fresh(editor)
            editor.set_text(text[:at] + typed + text[at:])
            editor.set_position(at + len(typed))
            return True
        self._end_fresh(editor)
        return False

    def _editor_left(self, controller):
        """Clicking away abandons the edit: only Enter renames, so a stray
        click can never apply a half-typed name."""
        editor = controller.get_widget()

        def later():
            focus = self._owner().get_focus() if self._owner() else None
            if focus is not None and (focus is editor or focus.is_ancestor(editor)):
                return False
            self._end_fresh(editor)
            item = getattr(editor, "lc_item", None)
            if item is not None and item.editing:
                item.editing = False
            return False

        GLib.idle_add(later)

    def _commit_rename(self, editor):
        item = getattr(editor, "lc_item", None)
        if item is None or not item.editing:
            return
        self._end_fresh(editor)
        item.editing = False
        new_name = editor.get_text().strip()
        if not new_name or new_name == item.file_name:
            self.focus_list()
            return
        from ..models import file_ops

        error = file_ops.rename(item.full_path, new_name)
        if error is not None:
            dialogs.warn(self._owner(), f"Cannot rename:\n{error}")
            self.refresh(item.file_name)
            self.focus_list()
            return
        self.refresh(new_name)
        self.focus_list()

    # ================= Scratchpad =================

    @property
    def scratchpad_visible(self) -> bool:
        return self.scratch_scroller.get_visible()

    def show_scratchpad(self, on: bool) -> None:
        """Swaps the listing for a plain-text editor, chrome and all."""
        self.scratch_scroller.set_visible(on)
        self.list_scroller.set_visible(not on)
        self.drive_bar.set_visible(not on)
        self.path_box.set_visible(not on)
        self.search_badge.set_visible(False if on else bool(self._filter))
        if on:
            self.scratchpad.grab_focus()
            buffer = self.scratchpad.get_buffer()
            buffer.place_cursor(buffer.get_end_iter())
        else:
            self.focus_list()
        self._update_status()

    def _scratchpad_insert(self, buffer, location, text, _length):
        """Typed or pasted, text is reduced to what ISO 8859-1 holds before it
        lands. A paste in GTK already asks the clipboard for plain text."""
        if self._inserting_clean or not text or plain_text.is_clean(text):
            return
        cleaned = plain_text.clean(text)
        GObject.signal_stop_emission_by_name(buffer, "insert-text")
        if cleaned:
            self._inserting_clean = True
            try:
                buffer.insert(location, cleaned)
            finally:
                self._inserting_clean = False

    # ================= Marking =================

    def mark_all(self, marked: bool) -> None:
        for item in self.visible_items():
            if not item.is_parent:
                item.marked = marked
        self._update_status()

    def mark_names(self, names) -> None:
        wanted = set(names)
        for item in self.visible_items():
            if not item.is_parent:
                item.marked = item.file_name in wanted
        self._update_status()

    def invert_marks(self) -> None:
        for item in self.visible_items():
            if not item.is_parent:
                item.marked = not item.marked
        self._update_status()

    def _toggle_mark(self, item: FileItem):
        if item.is_parent:
            return
        item.marked = not item.marked
        self._update_status()

    def _move_cursor_down(self):
        position = self.selection.get_selected()
        if position != Gtk.INVALID_LIST_POSITION and position < self.filtered.get_n_items() - 1:
            self.selection.set_selected(position + 1)
            self._focus_cursor_row()

    def mark_by_mask(self, mark: bool) -> None:
        """Numpad + / -: mark or unmark by wildcard, Total Commander style."""
        import fnmatch
        import re

        prompt = "Select files matching:" if mark else "Unselect files matching:"
        mask = dialogs.ask(self._owner(), "Select" if mark else "Unselect", prompt, "*.*")
        if not mask or not mask.strip():
            return
        parts = [p for p in re.split(r"[; ]+", mask.strip()) if p]
        patterns = [re.compile(fnmatch.translate(p), re.IGNORECASE) for p in parts]
        for item in self.visible_items():
            if item.is_parent or item.is_directory:
                continue
            name = item.file_name
            # "*.*" matches names without a dot too, as on Windows
            if any(p.match(name) for p in patterns) or ("*.*" in parts):
                item.marked = mark
        self._update_status()
        self.focus_list()

    def _update_status(self):
        if self.scratchpad_visible:
            buffer = self.scratchpad.get_buffer()
            characters = buffer.get_char_count()
            lines = buffer.get_line_count()
            self.status.set_text(
                f"Scratchpad  —  {characters:,} characters, {lines:,} lines  (plain text, ISO 8859-1)"
            )
            return
        if self._showing_results:
            return
        entries = [i for i in self.visible_items() if not i.is_parent]
        marked = [i for i in entries if i.marked]
        suffix = f'   (filtered by "{self._filter}")' if self._filter else ""
        self.status.set_text(
            lister.summarize(
                files=sum(1 for i in entries if not i.is_directory),
                dirs=sum(1 for i in entries if i.is_directory),
                total_bytes=sum(i.size for i in entries if not i.is_directory),
                marked_files=sum(1 for i in marked if not i.is_directory),
                marked_dirs=sum(1 for i in marked if i.is_directory),
                marked_bytes=sum(i.size for i in marked if not i.is_directory),
            )
            + suffix
        )

    # ================= Sorting =================

    def _sort_changed(self, sorter, _change):
        if self._suppress_sort_signal:
            return
        column = sorter.get_primary_sort_column()
        if column is None:
            return
        order = sorter.get_primary_sort_order()
        self._sort_column = column.lc_sort
        self._sort_descending = order == Gtk.SortType.DESCENDING
        self.refresh()

    # ================= Type to filter =================

    def _passes_filter(self, item) -> bool:
        if item.is_parent or not self._filter:
            return True
        return item.file_name.lower().startswith(self._filter.lower())

    def _apply_filter(self):
        self._custom_filter.changed(Gtk.FilterChange.DIFFERENT)
        self.search_text.set_text("showing " + self._filter + "*")
        self.search_badge.set_visible(bool(self._filter))
        items = self.visible_items()
        if self._filter:
            # The cursor goes to the most recently changed folder among them,
            # so Enter goes straight in; with no folder left, the newest file.
            folders = [i for i in items if i.is_directory and not i.is_parent]
            files = [i for i in items if not i.is_parent]
            target = (max(folders, key=lambda i: i.modified) if folders
                      else max(files, key=lambda i: i.modified) if files
                      else (items[0] if items else None))
            self._select_item(target)
        else:
            current = self.selection.get_selected_item()
            if current is None:
                target = next((i for i in items if not i.is_parent), None) or (items[0] if items else None)
                self._select_item(target)
        self._focus_cursor_row()
        self._update_status()

    def _clear_filter(self) -> bool:
        if not self._filter:
            return False
        self._filter = ""
        self._apply_filter()
        return True

    # ================= Keyboard =================

    def _focus_in_editor(self) -> bool:
        root = self._owner()
        focus = root.get_focus() if root else None
        while focus is not None and focus is not self.view:
            if isinstance(focus, (Gtk.Entry, Gtk.Text)):
                return True
            focus = focus.get_parent()
        return False

    def _list_key(self, _controller, keyval, _code, state):
        if self._focus_in_editor():
            return False
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        alt = bool(state & Gdk.ModifierType.ALT_MASK)

        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and not ctrl and not alt:
            item = self.cursor_item
            if item is not None:
                self._activate(item)
            return True
        if keyval == Gdk.KEY_BackSpace:
            if ctrl:
                self._clear_filter()
            elif self._filter:
                self._filter = self._filter[:-1]
                self._apply_filter()
            else:
                self.go_up()
            return True
        if keyval == Gdk.KEY_space and not ctrl and not alt:
            # Space marks in place, so what was marked stays in sight.
            item = self.cursor_item
            if item is not None:
                self._toggle_mark(item)
            return True
        if keyval in (Gdk.KEY_Insert, Gdk.KEY_KP_Insert) and not ctrl:
            item = self.cursor_item
            if item is not None:
                self._toggle_mark(item)
                self._move_cursor_down()
            return True
        if keyval in (Gdk.KEY_a, Gdk.KEY_A) and ctrl and not alt:
            self.mark_all(True)
            return True
        if keyval == Gdk.KEY_KP_Multiply:
            self.invert_marks()
            return True
        if keyval == Gdk.KEY_KP_Add and not ctrl:
            self.mark_by_mask(True)
            return True
        if keyval == Gdk.KEY_KP_Subtract and not ctrl:
            self.mark_by_mask(False)
            return True
        if keyval == Gdk.KEY_Escape:
            # first press drops the filter, a second clears the marks
            if not self._clear_filter():
                self.mark_all(False)
            return True

        if not ctrl and not alt:
            code = Gdk.keyval_to_unicode(keyval)
            if code and chr(code).isprintable() and keyval not in (Gdk.KEY_Tab,):
                self._filter += chr(code)
                self._apply_filter()
                return True
        return False

    # ================= Mouse =================

    def _item_at(self, x: float, y: float):
        widget = self.view.pick(x, y, Gtk.PickFlags.DEFAULT)
        while widget is not None and widget is not self.view:
            item = getattr(widget, "lc_item", None)
            if item is not None:
                return item, widget
            child = widget.get_first_child()
            # a row or cell picked on its padding: look at its children
            while child is not None:
                found = getattr(child, "lc_item", None)
                if found is not None:
                    return found, child
                grandchild = child.get_first_child()
                if grandchild is not None and getattr(grandchild, "lc_item", None) is not None:
                    return grandchild.lc_item, grandchild
                child = child.get_next_sibling()
            widget = widget.get_parent()
        return None, None

    def _in_editor(self, x, y) -> bool:
        widget = self.view.pick(x, y, Gtk.PickFlags.DEFAULT)
        while widget is not None and widget is not self.view:
            if isinstance(widget, Gtk.Entry):
                return True
            widget = widget.get_parent()
        return False

    def _list_pressed(self, gesture, n_press, x, y):
        button = gesture.get_current_button()
        state = gesture.get_current_event_state()
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)

        if button in (8, 9):
            return  # thumb buttons are the window's business

        hit, hit_widget = self._item_at(x, y)

        if button == 3:
            # Total Commander marks on right click rather than opening a menu.
            self.emit("activated")
            if hit is not None:
                self._select_item(hit, scroll=False)
                self._toggle_mark(hit)
                self.view.grab_focus()
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            return

        if button != 1:
            return

        if self._in_editor(x, y):
            self._drag_armed = False
            return

        anchor = self.selection.get_selected_item()
        was_cursor = hit is not None and anchor is hit

        # The cursor moves before the pane is activated, so activating cannot
        # scroll the rows out from under the pointer.
        if hit is not None:
            self._select_item(hit, scroll=False)
        self.emit("activated")
        self._cancel_rename()
        self.view.grab_focus()

        if hit is None:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            return

        if n_press == 2 and not ctrl and not shift:
            self._drag_armed = False
            self._mark_on_release = None
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            GLib.idle_add(lambda: (self._activate(hit), False)[1])
            return

        now = time.monotonic() * 1000
        since = now - self._last_click_at
        starts_rename = (
            self._last_clicked is hit
            and n_press == 1
            and since > _double_click_ms()
            and since < RENAME_CLICK_WINDOW_MS
            and not ctrl and not shift
            and not hit.is_parent
            and not self.in_archive and not self.in_share_list and not self._showing_results
            and was_cursor
        )
        self._last_clicked = hit
        self._last_click_at = now

        if starts_rename:
            self._drag_armed = False
            caret = self._caret_from_click(hit_widget, x, y)
            self._begin_rename(hit, caret)
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            return

        self._drag_armed = (not shift) and not self.in_archive and not self.in_share_list
        self._mark_on_release = None
        if ctrl:
            if self._drag_armed:
                self._mark_on_release = hit
            else:
                self._toggle_mark(hit)
        elif shift and anchor is not None:
            self._mark_range(anchor, hit)
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def _caret_from_click(self, widget, x, y) -> int | None:
        """Where the click landed in the name, worked out from the label the
        editor is about to replace."""
        box = widget
        while box is not None and getattr(box, "lc_text", None) is None:
            box = box.get_parent()
        if box is None:
            return None
        text = box.lc_text
        ok, lx, _ly = self.view.translate_coordinates(text, x, y)
        if not ok:
            return None
        layout = text.get_layout()
        offset_x, _offset_y = text.get_layout_offsets()
        inside, index, trailing = layout.xy_to_index(int((lx - offset_x) * Pango.SCALE), 0)
        name = text.get_text()
        byte_text = name.encode("utf-8")
        chars = len(byte_text[:index].decode("utf-8", errors="ignore")) + trailing
        if not inside and lx - offset_x > 0:
            return len(name)
        return chars

    def _list_released(self, gesture, _n, _x, _y):
        self._drag_armed = False
        if self._mark_on_release is not None:
            item = self._mark_on_release
            self._mark_on_release = None
            self._toggle_mark(item)

    def _mark_range(self, start: FileItem, end: FileItem):
        rows = self.visible_items()
        try:
            a, b = rows.index(start), rows.index(end)
        except ValueError:
            return
        if a > b:
            a, b = b, a
        for item in rows[a : b + 1]:
            if not item.is_parent:
                item.marked = True
        self._update_status()

    # ================= Drag and drop =================

    def _drag_prepare(self, source, x, y):
        if not self._drag_armed or self.in_archive or self.in_share_list:
            return None
        self._mark_on_release = None
        paths = [i.full_path for i in self.get_action_items()]
        if not paths:
            return None
        files = Gdk.FileList.new_from_list([Gio.File.new_for_path(p) for p in paths])
        return Gdk.ContentProvider.new_for_value(files)

    def _drop_folder(self, x, y, paths: list[str]) -> str | None:
        if self.in_archive or self.in_share_list or self._showing_results or not self.current_path:
            return None
        row, _widget = self._item_at(x, y)
        folder = row.full_path if row is not None and row.is_directory and not row.is_parent else self.real_folder
        for p in paths:
            if lister.same_folder(p, folder) or folder.startswith(p.rstrip("/") + "/"):
                return None
        if all(lister.same_folder(os.path.dirname(p.rstrip("/")), folder) for p in paths):
            return None
        return folder

    @staticmethod
    def _paths_of(value) -> list[str]:
        try:
            return [f.get_path() for f in value.get_files() if f.get_path()]
        except AttributeError:
            return []

    def _drop_motion(self, target, x, y):
        drop = target.get_current_drop()
        value = target.get_value()
        paths = self._paths_of(value) if value is not None else []
        if value is not None and not paths:
            return 0
        if paths and self._drop_folder(x, y, paths) is None:
            return 0
        state = target.get_current_event_state()
        return Gdk.DragAction.MOVE if state & Gdk.ModifierType.CONTROL_MASK else Gdk.DragAction.COPY

    def _drop(self, target, value, x, y):
        paths = self._paths_of(value)
        if not paths:
            return False
        folder = self._drop_folder(x, y, paths)
        if folder is None:
            return False
        state = target.get_current_event_state()
        move = bool(state & Gdk.ModifierType.CONTROL_MASK)
        self.emit("activated")
        # Not done here: the drag is not over until this returns, and a copy can take minutes.
        GLib.idle_add(lambda: (self.emit("files-dropped", paths, folder, move), False)[1])
        return True

    # ================= Path box =================

    def _path_entered(self, _entry):
        self.navigate(self.path_box.get_text())
        self.focus_list()

    def _path_key(self, _controller, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            self.path_box.set_text(self.current_path)
            self.focus_list()
            return True
        return False


def _same_entry(a: FileItem, b: FileItem) -> bool:
    return (
        a.is_parent == b.is_parent
        and a.is_directory == b.is_directory
        and a.size == b.size
        and a.modified == b.modified
        and a.attributes == b.attributes
        and a.full_path == b.full_path
    )


def _nearest_folder(path: str) -> str:
    up = path
    while up and up != "/" and not os.path.isdir(up):
        up = os.path.dirname(up)
    return up or "/"


def _message(error: Exception) -> str:
    if isinstance(error, OSError) and error.strerror:
        return error.strerror + (f": {error.filename}" if error.filename else "")
    return str(error)
