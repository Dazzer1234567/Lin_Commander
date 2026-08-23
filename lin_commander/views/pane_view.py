"""One pane: header, filter bar, four-column table, footer.

Ports PaneView.swift, and replaces PaneClickWatcher.swift outright. That file's
233 lines existed only to work around three AppKit problems — clicking an
inactive pane took two clicks, SwiftUI would not recolour a Table's highlight,
and Space/Backspace were swallowed by the table or stolen by menu equivalents.
GTK4 has none of those: rows select on click regardless of focus, the cursor
tint is one CSS rule, and a CAPTURE-phase key controller sees the keys first.
"""

from __future__ import annotations

import os

from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from ..models import archive as archive_service
from ..models import shell
from ..models.pane import LEFT, PaneLocation
from . import icons

ROW_ICON_SIZE = 16


class PaneView(Gtk.Box):
    __gtype_name__ = "LcPaneView"

    def __init__(self, state, side: str, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.state = state
        self.side = side
        self.window = window
        self.pane = state.pane(side)

        self.add_css_class("lc-pane")
        self.set_hexpand(True)
        self.set_vexpand(True)

        self._build_header()
        self.append(Gtk.Separator())
        self._build_filter_bar()
        self._build_table()
        self.append(Gtk.Separator())
        self._build_footer()

        self.pane.connect("location-changed", lambda *_: self._refresh_chrome())
        self.pane.connect("marks-changed", lambda *_: self._refresh_footer())
        self.pane.connect("contents-changed", lambda *_: self._refresh_chrome())
        self.pane.selection_model.connect(
            "selection-changed", lambda *_: self._refresh_footer()
        )
        self.state.connect("active-side-changed", lambda *_: self._refresh_active())
        self.state.connect("changed", lambda *_: self._refresh_footer())

        self._refresh_chrome()
        self._refresh_active()

    # --- header -----------------------------------------------------------

    def _build_header(self):
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        header.add_css_class("lc-pane-header")
        header.set_margin_start(8)
        header.set_margin_end(8)
        header.set_margin_top(4)
        header.set_margin_bottom(4)

        self.forward_button = Gtk.Button(
            child=icons.image("chevron.right", 19),
            tooltip_text="Forward",
            has_frame=False,
        )
        self.forward_button.connect("clicked", lambda *_: self.pane.go_forward())
        header.append(self.forward_button)

        self.bookmark_button = Gtk.MenuButton(
            child=icons.image("bookmark"),
            tooltip_text="Bookmarks",
            has_frame=False,
        )
        self.bookmark_button.set_create_popup_func(self._fill_bookmark_menu)
        header.append(self.bookmark_button)

        # The trail scrolls horizontally and sticks to its right-hand end, so a
        # deep path shows where you are rather than where you started.
        self.crumb_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.crumb_scroller = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.EXTERNAL,
            vscrollbar_policy=Gtk.PolicyType.NEVER,
            hexpand=True,
            child=self.crumb_box,
        )
        header.append(self.crumb_scroller)

        self.filter_button = Gtk.Button(
            child=icons.image("line.3.horizontal.decrease.circle"),
            tooltip_text="Filter this folder",
            has_frame=False,
        )
        self.filter_button.connect("clicked", lambda *_: self.toggle_filter())
        header.append(self.filter_button)

        # The one back control, and deliberately the loudest thing in the
        # header. It always climbs exactly one level and goes inert at the root
        # — no history involved, so it can never bounce between two folders.
        up_icon = icons.image("arrowshape.left.fill", 26)
        self.up_button = Gtk.Button(child=up_icon, has_frame=False)
        self.up_button.add_css_class("lc-up-arrow")
        self.up_button.set_size_request(40, 30)
        self.up_button.connect("clicked", lambda *_: self.pane.go_up())
        header.append(self.up_button)

        # Clicking anywhere in the header activates this pane.
        click = Gtk.GestureClick()
        click.connect("pressed", lambda *_: self.activate_pane())
        header.add_controller(click)

        self.append(header)

    def _fill_bookmark_menu(self, button):
        menu = Gio.Menu()
        places = Gio.Menu()
        for index, bookmark in enumerate(self.state.bookmarks.items):
            item = Gio.MenuItem.new(bookmark.name, None)
            item.set_action_and_target_value(
                "win.goto-bookmark", GLib.Variant("(sy)", (bookmark.path, ord(self.side[0])))
            )
            places.append_item(item)
        menu.append_section(None, places)

        manage = Gio.Menu()
        folder = os.path.basename(self.pane.directory) or "/"
        add = Gio.MenuItem.new(f"Add “{folder}”", None)
        add.set_action_and_target_value("win.add-bookmark", GLib.Variant("s", self.pane.directory))
        manage.append_item(add)
        manage.append("Manage Bookmarks…", "win.manage-bookmarks")
        menu.append_section(None, manage)

        button.set_menu_model(menu)

    # --- filter bar -------------------------------------------------------

    def _build_filter_bar(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bar.set_margin_start(8)
        bar.set_margin_end(8)
        bar.set_margin_top(3)
        bar.set_margin_bottom(3)
        bar.append(icons.image("magnifyingglass"))

        self.filter_entry = Gtk.Entry(
            placeholder_text="Filter", hexpand=True, has_frame=False
        )
        self.filter_entry.connect("changed", self._filter_typed)
        self.filter_entry.connect("activate", lambda *_: self.focus_table())
        bar.append(self.filter_entry)

        clear = Gtk.Button(
            child=icons.image("xmark.circle.fill"), has_frame=False,
            tooltip_text="Clear the filter",
        )
        clear.connect("clicked", lambda *_: self.filter_entry.set_text(""))
        bar.append(clear)

        done = Gtk.Button(label="Done", has_frame=False)
        done.add_css_class("lc-small")
        done.connect("clicked", lambda *_: self.close_filter())
        bar.append(done)

        # Escape closes the filter, as .onExitCommand did (PaneView.swift:198).
        escape = Gtk.EventControllerKey()
        escape.connect("key-pressed", self._filter_key)
        self.filter_entry.add_controller(escape)

        self.filter_revealer = Gtk.Revealer(
            child=Gtk.Box(orientation=Gtk.Orientation.VERTICAL),
            transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
        )
        holder = self.filter_revealer.get_child()
        holder.append(bar)
        holder.append(Gtk.Separator())
        self.append(self.filter_revealer)

    def _filter_typed(self, entry):
        self.pane.filter_text = entry.get_text()
        self.pane.refilter()
        self._refresh_filter_button()

    def _filter_key(self, _controller, keyval, _keycode, _modifiers):
        if keyval == Gdk.KEY_Escape:
            self.close_filter()
            return Gdk.EVENT_STOP
        return Gdk.EVENT_PROPAGATE

    def toggle_filter(self):
        if self.pane.filter_visible:
            self.close_filter()
        else:
            self.open_filter()

    def open_filter(self):
        self.pane.filter_visible = True
        self.filter_revealer.set_reveal_child(True)
        self.filter_entry.grab_focus()
        self._refresh_filter_button()

    def close_filter(self):
        self.pane.filter_visible = False
        self.filter_revealer.set_reveal_child(False)
        self.filter_entry.set_text("")  # also clears pane.filter_text
        self.focus_table()
        self._refresh_filter_button()

    def _refresh_filter_button(self):
        # A filled glyph would be better, but the symbolic set has only one, so
        # the active state is carried by the button's own styling.
        active = bool(self.pane.filter_text)
        if active:
            self.filter_button.add_css_class("accent")
        else:
            self.filter_button.remove_css_class("accent")

    # --- table ------------------------------------------------------------

    def _build_table(self):
        self.column_view = Gtk.ColumnView(
            model=self.pane.selection_model,
            hexpand=True,
            vexpand=True,
            show_row_separators=False,
            show_column_separators=False,
            reorderable=False,
        )
        self.column_view.add_css_class("lc-table")
        # A drag source and GTK's rubber-band selection compete for the same
        # press-and-move gesture. Marking with Space is this app's idiom, so
        # drag-to-move wins.
        self.column_view.set_enable_rubberband(False)

        name_column = self._make_column(
            "Name", self._setup_name, self._bind_name, expand=True, fixed_width=240
        )
        ext_column = self._make_column(
            "Ext", self._setup_text, self._bind_ext, fixed_width=52
        )
        size_column = self._make_column(
            "Size", self._setup_number, self._bind_size, fixed_width=90
        )
        modified_column = self._make_column(
            "Modified", self._setup_number, self._bind_modified, fixed_width=150
        )

        name_column.set_sorter(_custom_sorter(lambda item: item.collation_key))
        ext_column.set_sorter(_custom_sorter(lambda item: item.ext.lower()))
        size_column.set_sorter(_custom_sorter(lambda item: item.size))
        modified_column.set_sorter(_custom_sorter(lambda item: item.modified))

        for column in (name_column, ext_column, size_column, modified_column):
            self.column_view.append_column(column)

        # The pane owns folders-first and the tie-break; this slots the clicked
        # header in between them.
        self.pane.attach_column_sorter(self.column_view.get_sorter())
        self.column_view.sort_by_column(name_column, Gtk.SortType.ASCENDING)

        self.column_view.connect("activate", self._row_activated)

        # Space / Backspace / Tab / Return, in CAPTURE so they arrive before the
        # list's own bindings (which would use Space to toggle selection).
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._table_key)
        self.column_view.add_controller(keys)

        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_: self.activate_pane())
        self.column_view.add_controller(focus)

        press = Gtk.GestureClick()
        press.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        press.connect("pressed", self._table_pressed)
        self.column_view.add_controller(press)

        self.scroller = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            child=self.column_view,
            hexpand=True,
            vexpand=True,
        )

        self.status_overlay = Gtk.Overlay(child=self.scroller)
        self.empty_label = Gtk.Label(justify=Gtk.Justification.CENTER)
        self.empty_label.add_css_class("dim-label")
        self.empty_label.set_can_target(False)
        self.empty_label.set_valign(Gtk.Align.CENTER)
        self.empty_label.set_wrap(True)
        self.empty_label.set_max_width_chars(40)
        self.status_overlay.add_overlay(self.empty_label)

        self._install_drop_target()
        self._install_drag_source()

        self.append(self.status_overlay)

    def _make_column(self, title, setup, bind, expand=False, fixed_width=None):
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", setup)
        factory.connect("bind", bind)
        factory.connect("unbind", self._unbind)
        column = Gtk.ColumnViewColumn(title=title, factory=factory)
        column.set_resizable(True)
        column.set_expand(expand)
        if fixed_width:
            column.set_fixed_width(fixed_width)
        return column

    # Cell factories. Every one that connects a signal in bind MUST disconnect
    # in unbind: Gtk.ColumnView recycles cell widgets aggressively, and a leaked
    # handler repaints the wrong row after scrolling.

    def _setup_name(self, _factory, list_item):
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        image = Gtk.Image()
        image.set_pixel_size(ROW_ICON_SIZE)
        label = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.MIDDLE,
            single_line_mode=True,
            hexpand=True,
        )
        box.append(image)
        box.append(label)
        list_item.set_child(box)

    def _setup_text(self, _factory, list_item):
        list_item.set_child(
            Gtk.Label(xalign=0.0, ellipsize=Pango.EllipsizeMode.END, single_line_mode=True)
        )

    def _setup_number(self, _factory, list_item):
        label = Gtk.Label(xalign=1.0, single_line_mode=True)
        label.add_css_class("lc-numeric")
        list_item.set_child(label)

    def _bind_name(self, _factory, list_item):
        item = list_item.get_item()
        box = list_item.get_child()
        image, label = box.get_first_child(), box.get_last_child()
        if item.icon is not None:
            image.set_from_gicon(item.icon)
        else:
            image.set_from_icon_name("text-x-generic-symbolic")
        label.set_text(item.base_name)
        label.set_tooltip_text(item.name)
        _apply_classes(label, item, dim=item.is_hidden)
        list_item._handler = item.connect(
            "notify::marked", lambda i, _p: _apply_classes(label, i, dim=i.is_hidden)
        )

    def _bind_ext(self, _factory, list_item):
        self._bind_simple(list_item, lambda item: item.ext)

    def _bind_size(self, _factory, list_item):
        self._bind_simple(list_item, lambda item: item.display_size)

    def _bind_modified(self, _factory, list_item):
        self._bind_simple(list_item, lambda item: item.display_date)

    def _bind_simple(self, list_item, text_of):
        item = list_item.get_item()
        label = list_item.get_child()
        label.set_text(text_of(item))
        _apply_classes(label, item, dim=True)
        list_item._handler = item.connect(
            "notify::marked", lambda i, _p: _apply_classes(label, i, dim=True)
        )

    def _unbind(self, _factory, list_item):
        handler = getattr(list_item, "_handler", None)
        if handler is not None:
            item = list_item.get_item()
            if item is not None:
                item.disconnect(handler)
            list_item._handler = None

    # --- table input ------------------------------------------------------

    def _table_key(self, _controller, keyval, _keycode, modifiers):
        # A modifier means this belongs to an application accelerator, not here
        # (PaneClickWatcher.swift:116).
        if modifiers & (
            Gdk.ModifierType.CONTROL_MASK
            | Gdk.ModifierType.ALT_MASK
            | Gdk.ModifierType.SUPER_MASK
        ):
            return Gdk.EVENT_PROPAGATE
        # Never steal keys from a text field: no plain-Space accelerator exists
        # for exactly this reason (App.swift:102-104).
        if isinstance(self.window.get_focus(), Gtk.Editable):
            return Gdk.EVENT_PROPAGATE

        if keyval == Gdk.KEY_space and not (modifiers & Gdk.ModifierType.SHIFT_MASK):
            self.pane.toggle_mark()
            return Gdk.EVENT_STOP
        if keyval == Gdk.KEY_BackSpace:
            self.pane.go_up()
            return Gdk.EVENT_STOP
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.pane.open(self.pane.selection)
            return Gdk.EVENT_STOP
        if keyval == Gdk.KEY_Tab:
            self.state.toggle_active_side()
            self.window.focus_active_pane()
            return Gdk.EVENT_STOP
        return Gdk.EVENT_PROPAGATE

    def _table_pressed(self, gesture, n_press, x, y):
        self.activate_pane()

        row = self._row_at(y)
        if row is None:
            return

        modifiers = gesture.get_current_event_state()
        shift = bool(modifiers & Gdk.ModifierType.SHIFT_MASK)
        ctrl = bool(modifiers & Gdk.ModifierType.CONTROL_MASK)

        # Shift-click marks a range. This is the only case that swallows the
        # event, so the list cannot also draw its own multi-row selection
        # (PaneClickWatcher.swift:84-106).
        if shift and not ctrl:
            self.pane.mark_range(row)
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def _row_at(self, y: float) -> int | None:
        """Which row index sits under a y coordinate in the ColumnView."""
        total = self.pane.sort_model.get_n_items()
        if total == 0:
            return None
        listview = _find_listview(self.column_view)
        if listview is None:
            return None
        child = listview.get_first_child()
        index = 0
        while child is not None:
            if child.get_mapped():
                ok, rect = child.compute_bounds(self.column_view)
                if ok and rect.origin.y <= y < rect.origin.y + rect.size.height:
                    position = getattr(child, "get_position", None)
                    if position is not None:
                        found = child.get_position()
                        if found != Gtk.INVALID_LIST_POSITION:
                            return found
                    return index
                index += 1
            child = child.get_next_sibling()
        return None

    def _row_activated(self, _view, position):
        self.activate_pane()
        if position < self.pane.sort_model.get_n_items():
            self.pane.open({self.pane.sort_model[position].path})

    # --- drag and drop ----------------------------------------------------

    def _install_drop_target(self):
        target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.MOVE)
        target.connect("drop", self._on_drop)
        target.connect("enter", self._drag_enter)
        target.connect("leave", self._drag_leave)
        self.column_view.add_controller(target)

    def _drag_enter(self, *_args):
        self.status_overlay.add_css_class("lc-drop-target")
        return Gdk.DragAction.MOVE

    def _drag_leave(self, *_args):
        self.status_overlay.remove_css_class("lc-drop-target")

    def _on_drop(self, _target, value, _x, _y):
        self._drag_leave()
        if not isinstance(value, Gdk.FileList):
            return False
        paths = [f.get_path() for f in value.get_files() if f.get_path()]
        if not paths:
            return False
        return self.state.handle_drop(paths, self.side)

    def _install_drag_source(self):
        """Dragging out of a pane, which the Mac version never managed: on
        AppKit a .draggable row broke click and double-click (README, known
        gaps). GTK keeps the gestures separate, so it works here.
        """
        source = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        source.connect("prepare", self._drag_prepare)
        self.column_view.add_controller(source)

    def _drag_prepare(self, _source, _x, _y):
        items = self.pane.operation_targets
        if not items or self.pane.is_inside_archive:
            return None
        files = [Gio.File.new_for_path(i.path) for i in items]
        return Gdk.ContentProvider.new_for_value(Gdk.FileList.new_from_list(files))

    # --- footer -----------------------------------------------------------

    def _build_footer(self):
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        footer.add_css_class("lc-footer")
        footer.set_margin_start(8)
        footer.set_margin_end(8)
        footer.set_margin_top(3)
        footer.set_margin_bottom(3)

        self.count_label = Gtk.Label(xalign=0.0)
        self.count_label.add_css_class("dim-label")
        footer.append(self.count_label)

        self.marked_label = Gtk.Label(xalign=0.0)
        footer.append(self.marked_label)

        footer.append(Gtk.Box(hexpand=True))

        self.readonly_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
        self.readonly_box.append(icons.image("archivebox"))
        readonly_label = Gtk.Label(label="read-only")
        readonly_label.add_css_class("dim-label")
        self.readonly_box.append(readonly_label)
        self.readonly_box.set_tooltip_text(
            "You are inside an archive. Items here can be copied out, but not changed."
        )
        self.readonly_box.set_visible(False)
        footer.append(self.readonly_box)

        self.hidden_icon = icons.image("eye")
        self.hidden_icon.set_tooltip_text("Hidden files are shown")
        self.hidden_icon.set_visible(False)
        footer.append(self.hidden_icon)

        self.append(footer)

    # --- refresh ----------------------------------------------------------

    def _refresh_chrome(self):
        self._rebuild_crumbs()
        self.forward_button.set_sensitive(self.pane.can_go_forward)
        self.up_button.set_sensitive(self.pane.can_go_up)
        self.up_button.set_tooltip_text(
            "Up one level" if self.pane.can_go_up else "Already at the top level"
        )
        if self.pane.filter_text != self.filter_entry.get_text():
            self.filter_entry.set_text(self.pane.filter_text)
        self._refresh_footer()

    def _rebuild_crumbs(self):
        child = self.crumb_box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.crumb_box.remove(child)
            child = following

        crumbs = self.pane.crumbs
        for index, crumb in enumerate(crumbs):
            is_last = index == len(crumbs) - 1
            if crumb.is_archive:
                glyph = icons.image("archivebox.fill")
                glyph.add_css_class("accent")
                self.crumb_box.append(glyph)

            button = Gtk.Button(label=crumb.label, has_frame=False)
            button.add_css_class("lc-crumb")
            button.add_css_class("flat")
            if is_last:
                button.add_css_class("lc-crumb-current")
            else:
                button.add_css_class("dim-label")
            button.connect("clicked", self._crumb_clicked, crumb.target)
            self.crumb_box.append(button)

            if not is_last:
                separator = icons.image("chevron.compact.right")
                separator.add_css_class("lc-crumb-sep")
                self.crumb_box.append(separator)

        # Stick to the right-hand end, so the deepest folder stays visible.
        GLib.idle_add(self._scroll_crumbs_to_end)

    def _scroll_crumbs_to_end(self):
        adjustment = self.crumb_scroller.get_hadjustment()
        adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
        return GLib.SOURCE_REMOVE

    def _crumb_clicked(self, _button, target: PaneLocation):
        self.activate_pane()
        self.pane.go(target)

    def _refresh_footer(self):
        count = self.pane.sort_model.get_n_items()
        self.count_label.set_text(f"{count} item" + ("" if count == 1 else "s"))

        marked = self.pane.marked
        if marked:
            size = self.pane.marked_size
            text = f"· {len(marked)} marked"
            if size > 0:
                text += f" ({GLib.format_size(size)})"
            self.marked_label.set_text(text)
            self.marked_label.set_css_classes(["lc-marked-count"])
            self.marked_label.set_visible(True)
        else:
            selected = len(self.pane.selected_indices())
            if selected:
                self.marked_label.set_text(f"· {selected} under cursor")
                self.marked_label.set_css_classes(["lc-cursor-count"])
                self.marked_label.set_visible(True)
            else:
                self.marked_label.set_visible(False)

        self.readonly_box.set_visible(self.pane.is_inside_archive)
        self.hidden_icon.set_visible(self.pane.show_hidden)

        error = self.pane.load_error
        if error:
            self.empty_label.set_text(f"Can’t read this folder\n{error}")
            self.empty_label.set_visible(True)
        elif count == 0:
            self.empty_label.set_text(
                "Empty folder" if not self.pane.filter_text else "No matches"
            )
            self.empty_label.set_visible(True)
        else:
            self.empty_label.set_visible(False)

    def _refresh_active(self):
        active = self.state.active_side == self.side
        if active:
            self.add_css_class("lc-active")
        else:
            self.remove_css_class("lc-active")

    # --- helpers used by the window ---------------------------------------

    def activate_pane(self):
        self.state.set_active_side(self.side)

    def focus_table(self):
        self.column_view.grab_focus()

    def paste_path_from_clipboard(self):
        def landed(text):
            if not text:
                return
            path = os.path.expanduser(text.strip().split("\n")[0])
            if os.path.isdir(path):
                self.pane.navigate(path)
            elif os.path.isfile(path):
                self.pane.navigate(os.path.dirname(path), select=path)

        shell.read_clipboard(landed)


def _apply_classes(label: Gtk.Label, item, dim: bool) -> None:
    classes = []
    if item.marked:
        classes.append("lc-marked")
    elif dim:
        classes.append("lc-dim")
    if item.is_symlink:
        classes.append("lc-symlink")
    label.set_css_classes(classes)


def _custom_sorter(key_of) -> Gtk.CustomSorter:
    def compare(a, b, _data):
        left, right = key_of(a), key_of(b)
        if left == right:
            return Gtk.Ordering.EQUAL
        return Gtk.Ordering.SMALLER if left < right else Gtk.Ordering.LARGER

    return Gtk.CustomSorter.new(compare, None)


def _find_listview(widget: Gtk.Widget) -> Gtk.Widget | None:
    """The ColumnView keeps its rows in an internal ListView child."""
    if isinstance(widget, Gtk.ListView):
        return widget
    child = widget.get_first_child()
    while child is not None:
        found = _find_listview(child)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


def is_archive_row(item) -> bool:
    return not item.is_virtual and archive_service.is_archive(item.path)
