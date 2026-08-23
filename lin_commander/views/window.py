"""The main window, ported from ContentView.swift.

Top to bottom: the quick/link bar, the split with the centre strip, the transfer
bar while something is running, and the F-key command strip.
"""

from __future__ import annotations

import os

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from ..models import paths
from ..models.pane import LEFT, RIGHT
from . import center_bar, dialogs, icons
from .center_bar import CenterBar
from .pane_view import PaneView

MIN_PANE_WIDTH = 220


class MainWindow(Adw.ApplicationWindow):
    __gtype_name__ = "LcMainWindow"

    def __init__(self, application, state):
        super().__init__(application=application)
        self.state = state
        self.set_title("Lin Commander")
        self.set_default_size(state.settings.width, state.settings.height)
        self.set_size_request(760, 420)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        header = Adw.HeaderBar()
        header.set_title_widget(Gtk.Label(label="Lin Commander"))
        header.pack_end(self._menu_button())
        root.append(header)

        root.append(self._build_quick_bar())
        root.append(Gtk.Separator())
        root.append(self._build_split())
        root.append(self._build_transfer_bar())
        root.append(Gtk.Separator())
        root.append(self._build_command_bar())

        self.set_content(root)

        # Wire the dialogs the state asks for.
        state.ask_new_folder = lambda folder, confirm: dialogs.show_new_folder(
            self, folder, confirm
        )
        state.ask_rename = lambda item, confirm: dialogs.show_rename(self, item, confirm)
        state.ask_trash = lambda items, confirm: dialogs.show_trash_confirm(
            self, items, confirm
        )
        state.ask_peek = lambda item: dialogs.show_peek(self, item)
        state.transfer.conflict_handler = self._on_conflict
        state.connect("errors", lambda _s, errors: dialogs.show_errors(self, errors))
        state.connect("fit-panes", lambda *_: self.fit_panes())
        state.transfer.connect("progress-changed", lambda *_: self._refresh_transfer_bar())
        state.connect("changed", lambda *_: self._refresh_commands())
        state.links.connect("changed", lambda *_: self._rebuild_links())

        self.connect("close-request", self._on_close)

        self._refresh_commands()
        GLib.idle_add(self._start_focus)

    def _start_focus(self):
        self.state.set_active_side(LEFT)
        self.focus_active_pane()
        return GLib.SOURCE_REMOVE

    def _on_close(self, *_args):
        width, height = self.get_default_size()
        self.state.settings.width = width
        self.state.settings.height = height
        self.state.settings.save()
        return False

    # --- menu -------------------------------------------------------------

    def _menu_button(self) -> Gtk.MenuButton:
        menu = Gio.Menu()

        file_section = Gio.Menu()
        file_section.append("New Folder…", "win.new-folder")
        file_section.append("Rename…", "win.rename")
        file_section.append("Move to Trash", "win.trash")
        menu.append_section("File", file_section)

        commands = Gio.Menu()
        commands.append("Copy to Other Pane", "win.copy")
        commands.append("Move to Other Pane", "win.move")
        commands.append("Look Inside Archive…", "win.peek")
        commands.append("Extract to Other Pane", "win.extract")
        menu.append_section("Commands", commands)

        marks = Gio.Menu()
        marks.append("Mark All", "win.mark-all")
        marks.append("Invert Marks", "win.invert-marks")
        marks.append("Unmark All", "win.unmark-all")
        marks.append("Select All", "win.select-all")
        marks.append("Invert Selection", "win.invert-selection")
        marks.append("Deselect All", "win.deselect-all")
        menu.append_section("Marks", marks)

        go = Gio.Menu()
        go.append("Enclosing Folder", "win.go-up")
        go.append("Back", "win.go-back")
        go.append("Forward", "win.go-forward")
        go.append("Home", "win.go-home")
        go.append("Swap Panes", "win.swap")
        go.append("Other Pane → This Folder", "win.sync")
        go.append("Equal Pane Widths", "win.fit")
        menu.append_section("Go", go)

        places = Gio.Menu()
        places.append("Bookmark This Folder", "win.add-bookmark-here")
        places.append("Manage Bookmarks…", "win.manage-bookmarks")
        places.append("Link This Folder to the Top Bar", "win.link")
        places.append("Remove All Links", "win.remove-all-links")
        menu.append_section("Places", places)

        view = Gio.Menu()
        view.append("Show Hidden Files", "win.toggle-hidden")
        view.append("Filter This Folder", "win.filter")
        view.append("Refresh", "win.refresh")
        menu.append_section("View", view)

        tools = Gio.Menu()
        tools.append("Show in File Manager", "win.reveal")
        tools.append("Open Terminal Here", "win.terminal")
        tools.append("Copy Name", "win.copy-name")
        tools.append("Copy Full Path", "win.copy-path")
        tools.append("Undo", "win.undo")
        menu.append_section("Tools", tools)

        menu.append_section(None, self._help_section())

        return Gtk.MenuButton(
            icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu"
        )

    def _help_section(self) -> Gio.Menu:
        section = Gio.Menu()
        section.append("Keyboard Shortcuts", "win.shortcuts")
        return section

    # --- quick bar --------------------------------------------------------

    def _build_quick_bar(self) -> Gtk.Widget:
        outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        outer.set_margin_start(8)
        outer.set_margin_end(8)
        outer.set_margin_top(5)
        outer.set_margin_bottom(5)

        # Zero-width spacers centre the row when it fits and collapse when it
        # does not, so a long list of links keeps the full width instead of
        # being pushed off the edge (ContentView.swift:95-97).
        outer.append(Gtk.Box(hexpand=True))

        self.link_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

        downloads = Gtk.Button(
            child=_icon_label("arrow.down.circle", "Downloads"),
        )
        downloads.set_can_focus(False)
        downloads.connect(
            "clicked", lambda *_: self.state.active.navigate(paths.downloads())
        )
        self.link_row.append(downloads)
        self.downloads_button = downloads

        self.link_separator = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        self.link_row.append(self.link_separator)

        outer.append(self.link_row)
        outer.append(Gtk.Box(hexpand=True))

        self._link_buttons: list[Gtk.Widget] = []
        self._rebuild_links()
        return outer

    def _rebuild_links(self):
        for button in self._link_buttons:
            self.link_row.remove(button)
        self._link_buttons.clear()

        links = self.state.links.items
        self.link_separator.set_visible(bool(links))

        for link in links:
            button = Gtk.Button(child=_icon_label("folder.fill", link.name))
            button.set_can_focus(False)
            button.connect("clicked", self._link_clicked, link)

            # Right-click a link to remove it (ContentView.swift:139-142).
            menu = Gio.Menu()
            remove = Gio.MenuItem.new("Remove Link", None)
            remove.set_action_and_target_value(
                "win.remove-link", GLib.Variant("s", link.id)
            )
            menu.append_item(remove)
            menu.append("Remove All Links", "win.remove-all-links")

            popover = Gtk.PopoverMenu.new_from_model(menu)
            popover.set_parent(button)
            gesture = Gtk.GestureClick(button=3)
            gesture.connect("pressed", lambda *_a, p=popover: p.popup())
            button.add_controller(gesture)

            self.link_row.append(button)
            self._link_buttons.append(button)

        self._refresh_link_tooltips()

    def _link_clicked(self, _button, link):
        """Like every shortcut in this bar it targets whichever pane is active,
        rather than a fixed side — clicking a shortcut never moves the focus, so
        the pane you were working in is the one that navigates.
        """
        self.state.active.navigate(link.path)

    def _refresh_link_tooltips(self):
        where = "left" if self.state.active_side == LEFT else "right"
        self.downloads_button.set_tooltip_text(f"Show Downloads in the {where} pane")
        for button, link in zip(self._link_buttons, self.state.links.items):
            button.set_tooltip_text(f"Show {link.path} in the {where} pane")

    # --- split ------------------------------------------------------------

    def _build_split(self) -> Gtk.Widget:
        self.left_pane = PaneView(self.state, LEFT, self)
        self.right_pane = PaneView(self.state, RIGHT, self)
        self.center_bar = CenterBar(self.state)

        self.left_pane.set_size_request(MIN_PANE_WIDTH, -1)
        self.right_pane.set_size_request(MIN_PANE_WIDTH, -1)

        # [left pane] | [centre strip + right pane]. Putting the strip in the
        # end child keeps the drag handle to its left, exactly as the hand-rolled
        # macOS layout had it (ContentView.swift:65-73).
        end = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        end.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        end.append(self.center_bar)
        end.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        end.append(self.right_pane)

        self.paned = Gtk.Paned(
            orientation=Gtk.Orientation.HORIZONTAL,
            wide_handle=True,
            resize_start_child=True,
            shrink_start_child=False,
            resize_end_child=True,
            shrink_end_child=False,
            vexpand=True,
        )
        self.paned.set_start_child(self.left_pane)
        self.paned.set_end_child(end)

        # An even split once the window knows how wide it is.
        GLib.idle_add(self.fit_panes)
        return self.paned

    def fit_panes(self):
        """Gives both panes the same width (AppState.swift:97).

        Derived from what the panes currently measure rather than from the
        geometry, because too much of that geometry is invisible from here:
        GTK4 exposes no handle-width getter, the centre strip's width depends on
        the theme, and a pane's allocation is its border narrower than the
        divider position. Moving the divider by d makes one pane d wider and the
        other d narrower, so half the current difference cancels it exactly, in
        one pass, whatever those hidden values happen to be.
        """
        width = self.paned.get_width()
        if width <= 0:
            return GLib.SOURCE_CONTINUE  # not laid out yet; try again next tick

        left_width = self.left_pane.get_width()
        right_width = self.right_pane.get_width()

        if left_width > 0 and right_width > 0:
            position = self.paned.get_position() + (right_width - left_width) // 2
        else:
            # Nothing has been laid out yet, so estimate and let the next call
            # correct it.
            position = (width - center_bar.WIDTH - 12) // 2

        self.paned.set_position(max(MIN_PANE_WIDTH, position))
        return GLib.SOURCE_REMOVE

    def focus_active_pane(self):
        pane_view = self.left_pane if self.state.active_side == LEFT else self.right_pane
        pane_view.focus_table()

    def pane_view(self, side: str) -> PaneView:
        return self.left_pane if side == LEFT else self.right_pane

    @property
    def active_pane_view(self) -> PaneView:
        return self.pane_view(self.state.active_side)

    # --- transfer bar -----------------------------------------------------

    def _build_transfer_bar(self) -> Gtk.Widget:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bar.set_margin_start(10)
        bar.set_margin_end(10)
        bar.set_margin_top(5)
        bar.set_margin_bottom(5)

        self.progress_bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER)
        self.progress_bar.set_size_request(160, -1)
        bar.append(self.progress_bar)

        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        self.transfer_title = Gtk.Label(xalign=0.0)
        self.transfer_title.add_css_class("lc-small")
        labels.append(self.transfer_title)
        self.transfer_current = Gtk.Label(
            xalign=0.0, ellipsize=Pango.EllipsizeMode.MIDDLE, single_line_mode=True
        )
        self.transfer_current.add_css_class("lc-tiny")
        self.transfer_current.add_css_class("dim-label")
        labels.append(self.transfer_current)
        bar.append(labels)

        self.transfer_count = Gtk.Label()
        self.transfer_count.add_css_class("lc-tiny")
        self.transfer_count.add_css_class("lc-numeric")
        self.transfer_count.add_css_class("dim-label")
        bar.append(self.transfer_count)

        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.state.transfer.cancel())
        bar.append(cancel)

        self.transfer_revealer = Gtk.Revealer(
            child=Gtk.Box(orientation=Gtk.Orientation.VERTICAL),
            transition_type=Gtk.RevealerTransitionType.SLIDE_UP,
        )
        holder = self.transfer_revealer.get_child()
        holder.append(Gtk.Separator())
        holder.append(bar)
        return self.transfer_revealer

    def _refresh_transfer_bar(self):
        progress = self.state.transfer.progress
        self.transfer_revealer.set_reveal_child(progress is not None)
        if progress is None:
            return
        self.progress_bar.set_fraction(progress.fraction)
        self.transfer_title.set_text(progress.title)
        self.transfer_current.set_text(progress.current)
        self.transfer_count.set_text(f"{progress.completed} / {progress.total}")

    def _on_conflict(self, source, target, respond):
        """Called on the main thread while a worker thread waits for the answer."""
        dialogs.show_conflict(self, source, target, respond)

    # --- command bar ------------------------------------------------------

    def _build_command_bar(self) -> Gtk.Widget:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bar.set_margin_start(8)
        bar.set_margin_end(8)
        bar.set_margin_top(5)
        bar.set_margin_bottom(5)

        def key(title, shortcut, action, alt=None):
            button = Gtk.Button(label=title)
            button.add_css_class("lc-small")
            button.set_can_focus(False)
            button.set_tooltip_text(
                f"{title} — {shortcut} or {alt}" if alt else f"{title} — {shortcut}"
            )
            button.connect("clicked", lambda *_: action())
            bar.append(button)
            return button

        key("Rename", "F2", self.state.request_rename, "Ctrl+Shift+E")
        key("Copy", "F5", self.state.copy_to_other_pane, "Ctrl+Shift+C")
        key("Move", "F6", self.state.move_to_other_pane, "Ctrl+Shift+M")
        key("New Folder", "F7", self.state.request_new_folder, "Ctrl+Shift+N")
        key("Delete", "F8", self.state.request_trash, "Ctrl+Delete")
        self.peek_button = key("Peek", "Ctrl+Y", self.state.peek_archive)
        key("Link", "Ctrl+L", self.state.link_active_directory)
        key("Path", "Ctrl+Alt+P", self.state.copy_selected_names)
        key("Full", "Ctrl+Alt+F", self.state.copy_selected_full_paths)

        bar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self.undo_button = key("Undo", "Ctrl+Z", self.state.undo_last)

        bar.append(Gtk.Box(hexpand=True))
        hint = Gtk.Label(label="Tab switches panes")
        hint.add_css_class("lc-tiny")
        hint.add_css_class("dim-label")
        bar.append(hint)
        return bar

    def _refresh_commands(self):
        peek = self.state.archive_to_peek
        self.peek_button.set_sensitive(peek is not None)
        self.peek_button.set_tooltip_text(
            f"Look inside {peek.name} — Ctrl+Y"
            if peek is not None
            else "Select one archive to look inside it"
        )

        can_undo = self.state.can_undo
        self.undo_button.set_sensitive(can_undo)
        self.undo_button.set_tooltip_text(
            f"Undo {self.state.undo_label} — Ctrl+Z" if can_undo else "Nothing to undo"
        )
        self._refresh_link_tooltips()


def _icon_label(symbol: str, text: str) -> Gtk.Widget:
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
    box.append(icons.image(symbol))
    label = Gtk.Label(label=text, single_line_mode=True)
    label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
    label.set_max_width_chars(22)
    box.append(label)
    return box
