"""Every command as a Gio.SimpleAction plus its accelerators.

Ports the whole of App.swift's menu tree. ⌘ becomes Ctrl throughout; F-keys are
unchanged; the Mac's "If Function Keys Are Taken" twins are kept as second
bindings, and a few Linux conventions are added alongside (Ctrl+H for hidden
files, Alt+Left/Right for history).

Space, Backspace, Tab and Return are deliberately NOT here. An application
accelerator fires even while a text field has focus, so a plain-Space accel
would stop you typing a space into the filter or a rename — the same reasoning
as the comment at App.swift:102-104. Those four live in the pane's own
CAPTURE-phase key controller instead.
"""

from __future__ import annotations

from gi.repository import Gio, GLib

from ..models import paths
from ..models.pane import LEFT, RIGHT
from . import dialogs

# action name -> accelerators. Order matters only for what the tooltip says.
ACCELS: dict[str, list[str]] = {
    "win.new-folder": ["F7", "<Control><Shift>n"],
    "win.rename": ["F2", "<Control><Shift>e"],
    "win.trash": ["F8", "<Control>Delete"],
    "win.copy": ["F5", "<Control><Shift>c"],
    "win.move": ["F6", "<Control><Shift>m"],
    "win.open": ["<Control>Down"],
    "win.reveal": ["<Control><Shift>r"],
    "win.terminal": ["<Control><Shift>t"],
    "win.peek": ["<Control>y"],
    "win.extract": ["<Control>e"],
    "win.copy-name": ["<Control><Alt>p"],
    "win.copy-path": ["<Control><Alt>f"],
    "win.undo": ["<Control>z"],
    "win.mark-all": ["<Control><Alt>a"],
    "win.invert-marks": ["<Control><Alt>i"],
    "win.unmark-all": ["<Control><Alt>u"],
    "win.select-all": ["<Control>a"],
    "win.invert-selection": ["<Control><Shift>a"],
    "win.deselect-all": ["<Control><Shift>d"],
    "win.filter": ["<Control>f"],
    "win.go-up": ["<Control>Up", "<Alt>Up"],
    "win.go-back": ["<Control>bracketleft", "<Alt>Left"],
    "win.go-forward": ["<Control>bracketright", "<Alt>Right"],
    "win.switch-pane": ["<Control>backslash"],
    "win.swap": ["<Control>u"],
    "win.sync": ["<Control><Shift>equal", "<Control><Shift>plus"],
    "win.fit": ["<Control><Alt>equal"],
    "win.go-home": ["<Control><Shift>h"],
    "win.add-bookmark-here": ["<Control>d"],
    "win.link": ["<Control>l"],
    # Ctrl+Shift+period is the Mac binding; Ctrl+H is what every other Linux
    # file manager uses, so both work.
    "win.toggle-hidden": ["<Control><Shift>period", "<Control>h"],
    "win.refresh": ["<Control>r"],
    "win.shortcuts": ["<Control>question", "F1"],
    "app.quit": ["<Control>q"],
}


def install(application, window, state) -> None:
    """Adds every action to the window and registers its accelerators."""

    def add(name: str, callback, parameter_type: str | None = None):
        action = Gio.SimpleAction.new(
            name, GLib.VariantType.new(parameter_type) if parameter_type else None
        )
        action.connect("activate", lambda _a, parameter: callback(parameter))
        window.add_action(action)
        return action

    # --- file ---------------------------------------------------------
    add("new-folder", lambda _p: state.request_new_folder())
    add("rename", lambda _p: state.request_rename())
    add("trash", lambda _p: state.request_trash())
    add("open", lambda _p: state.active.open(state.active.selection))
    add("reveal", lambda _p: state.reveal_in_file_manager())
    add("terminal", lambda _p: state.open_terminal_here())

    # --- commands -----------------------------------------------------
    add("copy", lambda _p: state.copy_to_other_pane())
    add("move", lambda _p: state.move_to_other_pane())
    add("peek", lambda _p: state.peek_archive())
    add("extract", lambda _p: state.extract_to_other_pane())
    add("copy-name", lambda _p: state.copy_selected_names())
    add("copy-path", lambda _p: state.copy_selected_full_paths())
    add("undo", lambda _p: state.undo_last())

    # --- marks and selection ------------------------------------------
    add("mark-all", lambda _p: state.active.mark_all())
    add("invert-marks", lambda _p: state.active.invert_marks())
    add("unmark-all", lambda _p: state.active.unmark_all())
    add("select-all", lambda _p: state.active.select_all())
    add("invert-selection", lambda _p: state.active.invert_selection())
    add("deselect-all", lambda _p: state.active.deselect_all())
    add("filter", lambda _p: window.active_pane_view.open_filter())

    # --- navigation ---------------------------------------------------
    add("go-up", lambda _p: state.active.go_up())
    add("go-back", lambda _p: state.active.go_back())
    add("go-forward", lambda _p: state.active.go_forward())
    add("go-home", lambda _p: state.active.navigate(paths.home()))
    add("switch-pane", lambda _p: _switch_pane(window, state))
    add("swap", lambda _p: state.swap_panes())
    add("sync", lambda _p: state.sync_other_pane_to_active())
    add("fit", lambda _p: state.fit_panes())
    add("refresh", lambda _p: state.refresh_both())
    add("toggle-hidden", lambda _p: state.toggle_hidden())

    # --- bookmarks and links ------------------------------------------
    add("add-bookmark-here", lambda _p: state.bookmark_active_directory())
    add("add-bookmark", lambda p: state.bookmarks.add(p.get_string()), "s")
    add("manage-bookmarks", lambda _p: dialogs.show_bookmarks(window, state.bookmarks))
    add("link", lambda _p: state.link_active_directory())
    add("remove-all-links", lambda _p: state.links.remove_all())
    add("remove-link", lambda p: _remove_link(state, p.get_string()), "s")
    add("goto-bookmark", lambda p: _goto_bookmark(state, p), "(sy)")

    # --- pane context menu --------------------------------------------
    add("paste-path", lambda _p: window.active_pane_view.paste_path_from_clipboard())
    add("shortcuts", lambda _p: show_shortcuts(window))

    quit_action = Gio.SimpleAction.new("quit", None)
    quit_action.connect("activate", lambda *_: application.quit())
    application.add_action(quit_action)

    for name, accels in ACCELS.items():
        application.set_accels_for_action(name, accels)

    # Enabled/disabled follows the same conditions the Swift `.disabled(…)`
    # modifiers used.
    def refresh(*_args):
        has_operands = bool(state.operands)
        has_selection = bool(state.active.selection)
        window.lookup_action("rename").set_enabled(has_operands)
        window.lookup_action("trash").set_enabled(has_operands)
        window.lookup_action("open").set_enabled(has_selection)
        window.lookup_action("copy").set_enabled(has_operands)
        window.lookup_action("move").set_enabled(has_operands)
        window.lookup_action("peek").set_enabled(state.archive_to_peek is not None)
        window.lookup_action("extract").set_enabled(state.can_extract)
        window.lookup_action("undo").set_enabled(state.can_undo)
        window.lookup_action("unmark-all").set_enabled(bool(state.active.marked))
        window.lookup_action("go-up").set_enabled(state.active.can_go_up)
        window.lookup_action("go-back").set_enabled(state.active.can_go_back)
        window.lookup_action("go-forward").set_enabled(state.active.can_go_forward)
        window.lookup_action("remove-all-links").set_enabled(bool(state.links.items))

    state.connect("changed", refresh)
    state.connect("active-side-changed", refresh)
    refresh()


def _switch_pane(window, state):
    state.toggle_active_side()
    window.focus_active_pane()


def _remove_link(state, link_id: str):
    for link in state.links.items:
        if link.id == link_id:
            state.links.remove(link)
            return


def _goto_bookmark(state, parameter):
    path, side_code = parameter.unpack()
    side = LEFT if chr(side_code) == "l" else RIGHT
    state.pane(side).navigate(path)


SHORTCUTS = [
    ("Panes", [
        ("Switch pane", "Tab  ·  Ctrl+\\"),
        ("Swap panes", "Ctrl+U"),
        ("Point other pane here", "Ctrl+Shift+="),
        ("Equal pane widths", "Ctrl+Alt+="),
    ]),
    ("Getting around", [
        ("Enter folder / open file", "Return  ·  Ctrl+Down"),
        ("Enclosing folder", "Backspace  ·  Ctrl+Up  ·  Alt+Up"),
        ("Back / Forward", "Ctrl+[ / Ctrl+]  ·  Alt+← / Alt+→"),
        ("Home", "Ctrl+Shift+H"),
        ("Refresh both panes", "Ctrl+R"),
    ]),
    ("Marking", [
        ("Mark / unmark", "Space"),
        ("Mark all / invert / none", "Ctrl+Alt+A · Ctrl+Alt+I · Ctrl+Alt+U"),
        ("Select all / invert / none", "Ctrl+A · Ctrl+Shift+A · Ctrl+Shift+D"),
        ("Mark a range", "Shift+click"),
    ]),
    ("Doing things", [
        ("Rename", "F2  ·  Ctrl+Shift+E"),
        ("Copy to other pane", "F5  ·  Ctrl+Shift+C"),
        ("Move to other pane", "F6  ·  Ctrl+Shift+M"),
        ("New folder", "F7  ·  Ctrl+Shift+N"),
        ("Move to Trash", "F8  ·  Ctrl+Delete"),
        ("Undo", "Ctrl+Z"),
    ]),
    ("Archives", [
        ("Look inside an archive", "Ctrl+Y"),
        ("Extract to other pane", "Ctrl+E"),
        ("Browse in place", "Return on an archive"),
    ]),
    ("Finding and sharing", [
        ("Filter this folder", "Ctrl+F"),
        ("Show hidden files", "Ctrl+Shift+.  ·  Ctrl+H"),
        ("Bookmark this folder", "Ctrl+D"),
        ("Link folder to the top bar", "Ctrl+L"),
        ("Copy name / full path", "Ctrl+Alt+P  ·  Ctrl+Alt+F"),
        ("Show in file manager", "Ctrl+Shift+R"),
        ("Open terminal here", "Ctrl+Shift+T"),
    ]),
]


def show_shortcuts(window) -> None:
    from gi.repository import Adw, Gtk

    dialog = Adw.Dialog(title="Keyboard Shortcuts", content_width=560, content_height=620)
    toolbar = Adw.ToolbarView()
    toolbar.add_top_bar(Adw.HeaderBar())

    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    content.set_margin_start(18)
    content.set_margin_end(18)
    content.set_margin_top(12)
    content.set_margin_bottom(18)

    for heading, rows in SHORTCUTS:
        group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        title = Gtk.Label(label=heading, xalign=0.0)
        title.add_css_class("heading")
        group.append(title)

        listing = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        listing.add_css_class("boxed-list")
        for label, keys in rows:
            row = Adw.ActionRow(title=label)
            value = Gtk.Label(label=keys)
            value.add_css_class("dim-label")
            value.add_css_class("lc-small")
            row.add_suffix(value)
            listing.append(row)
        group.append(listing)
        content.append(group)

    toolbar.set_content(
        Gtk.ScrolledWindow(child=content, propagate_natural_height=True)
    )
    dialog.set_child(toolbar)
    dialog.present(window)
