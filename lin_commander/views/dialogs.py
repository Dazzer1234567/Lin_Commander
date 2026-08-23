"""Every dialog, ported from Sheets.swift.

SwiftUI routed these through `sheet: SheetKind?`; GTK dialogs are imperative, so
each is a function taking the parent window, what it needs, and a callback.
That is also what lets AppState stay widget-free.
"""

from __future__ import annotations

import os
import threading

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from ..models import archive as archive_service
from ..models import paths
from ..models import transfer as transfer_module
from . import icons


def _entry_row(initial: str) -> Gtk.Entry:
    entry = Gtk.Entry(text=initial, activates_default=True)
    entry.set_margin_top(6)
    return entry


def show_name(
    parent,
    title: str,
    prompt: str,
    initial_text: str,
    confirm_label: str,
    on_confirm,
) -> None:
    """Shared dialog for "New Folder" and "Rename" (Sheets.swift:4-49)."""
    dialog = Adw.AlertDialog(heading=title, body=prompt)
    dialog.set_body_use_markup(False)

    entry = _entry_row(initial_text)
    dialog.set_extra_child(entry)

    dialog.add_response("cancel", "Cancel")
    dialog.add_response("confirm", confirm_label)
    dialog.set_response_appearance("confirm", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("confirm")
    dialog.set_close_response("cancel")

    # force_close() below makes the dialog emit its close response as well, so
    # the first answer wins and the second is ignored. libadwaita 1.7 has no
    # close_and_respond(), which would otherwise do this in one call.
    answered = {"done": False}

    def settle(response):
        if answered["done"]:
            return
        answered["done"] = True
        if response == "confirm" and entry.get_text().strip():
            on_confirm(entry.get_text())

    dialog.connect("response", lambda _d, response: settle(response))

    def entry_activated(*_args):
        if not entry.get_text().strip():
            return
        settle("confirm")
        dialog.force_close()

    # Return in the entry is the same as clicking the confirm button.
    entry.connect("activate", entry_activated)

    dialog.present(parent)
    # Select the stem, not the extension, so typing replaces the useful part
    # while ".txt" stays put.
    entry.grab_focus()
    stem = paths.base_name(initial_text)
    entry.select_region(0, len(stem) if stem else -1)


def show_new_folder(parent, folder: str, on_confirm) -> None:
    show_name(
        parent,
        "New Folder",
        f"Create in {os.path.basename(folder) or folder}",
        "untitled folder",
        "Create",
        on_confirm,
    )


def show_rename(parent, item, on_confirm) -> None:
    show_name(
        parent,
        "Rename",
        item.name,
        item.name,
        "Rename",
        lambda name: on_confirm(item, name),
    )


def show_trash_confirm(parent, items: list, on_confirm) -> None:
    """Sheets.swift:51-106."""
    count = len(items)
    heading = (
        f"Move “{items[0].name}” to the Trash?"
        if count == 1
        else f"Move {count} items to the Trash?"
    )
    dialog = Adw.AlertDialog(
        heading=heading,
        body="They go to the Trash, so you can still get them back.",
    )

    if count > 1:
        listing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for item in items[:12]:
            label = Gtk.Label(
                label=item.name, xalign=0.0,
                ellipsize=Pango.EllipsizeMode.MIDDLE, single_line_mode=True,
            )
            label.add_css_class("lc-small")
            listing.append(label)
        if count > 12:
            more = Gtk.Label(label=f"and {count - 12} more…", xalign=0.0)
            more.add_css_class("lc-small")
            more.add_css_class("dim-label")
            listing.append(more)
        scroller = Gtk.ScrolledWindow(
            child=listing,
            max_content_height=130,
            propagate_natural_height=True,
            hscrollbar_policy=Gtk.PolicyType.NEVER,
        )
        dialog.set_extra_child(scroller)

    dialog.add_response("cancel", "Cancel")
    dialog.add_response("trash", "Move to Trash")
    dialog.set_response_appearance("trash", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response("trash")
    dialog.set_close_response("cancel")
    dialog.connect(
        "response", lambda _d, response: on_confirm(items) if response == "trash" else None
    )
    dialog.present(parent)


def show_conflict(parent, source: str, target: str, respond) -> None:
    """Sheets.swift:108-162.

    `respond(decision, apply_to_all)` releases the worker thread that is parked
    waiting for this answer, so every path out of the dialog must call it —
    including the close button.
    """
    dialog = Adw.AlertDialog(
        heading=f"“{os.path.basename(target)}” already exists",
        body=f"in {os.path.dirname(target)}",
    )

    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    # Not homogeneous: that would hand the separator a third of the width and
    # draw it as a grey block instead of a hairline.
    comparison = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
    existing = _file_summary("Existing", target)
    existing.set_hexpand(True)
    comparison.append(existing)
    comparison.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
    incoming = _file_summary("New", source)
    incoming.set_hexpand(True)
    comparison.append(incoming)
    content.append(comparison)

    apply_all = Gtk.CheckButton(label="Apply to all remaining conflicts")
    apply_all.add_css_class("lc-small")
    content.append(apply_all)
    dialog.set_extra_child(content)

    dialog.add_response("cancel", "Cancel")
    dialog.add_response("skip", "Skip")
    dialog.add_response("keep-both", "Keep Both")
    dialog.add_response("overwrite", "Replace")
    dialog.set_response_appearance("overwrite", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("overwrite")
    # Dismissing without choosing would leave the transfer parked, so treat the
    # close button as Cancel (.interactiveDismissDisabled(), Sheets.swift:147).
    dialog.set_close_response("cancel")

    answered = {"done": False}

    def on_response(_dialog, response):
        if answered["done"]:
            return
        answered["done"] = True
        if response not in ("skip", "keep-both", "overwrite"):
            response = transfer_module.CANCEL
        respond(response, apply_all.get_active())

    dialog.connect("response", on_response)
    dialog.present(parent)


def _file_summary(label: str, path: str) -> Gtk.Widget:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)

    caption = Gtk.Label(label=label, xalign=0.0)
    caption.add_css_class("lc-tiny")
    caption.add_css_class("dim-label")
    box.append(caption)

    try:
        info = Gio.File.new_for_path(path).query_info(
            "standard::size,time::modified", Gio.FileQueryInfoFlags.NONE, None
        )
        size_text = GLib.format_size(info.get_size())
        modified = info.get_modification_date_time()
        date_text = modified.format("%e %b %Y, %H:%M").strip() if modified else "—"
    except GLib.Error:
        size_text, date_text = "—", "—"

    size_label = Gtk.Label(label=size_text, xalign=0.0)
    size_label.add_css_class("lc-small")
    box.append(size_label)

    date_label = Gtk.Label(label=date_text, xalign=0.0)
    date_label.add_css_class("lc-small")
    date_label.add_css_class("dim-label")
    box.append(date_label)
    return box


def show_errors(parent, errors: list) -> None:
    """ContentView.swift:38-48 — the first ten, one per line."""
    dialog = Adw.AlertDialog(
        heading="Some items could not be handled",
        body="\n".join(errors[:10]),
    )
    dialog.add_response("ok", "OK")
    dialog.set_default_response("ok")
    dialog.set_close_response("ok")
    dialog.present(parent)


def show_bookmarks(parent, store) -> None:
    """Sheets.swift:164-224.

    SwiftUI's List gave drag-to-reorder for free; here explicit Up/Down buttons
    do the same job with far less machinery and no ambiguity about what a drag
    inside a dialog means.
    """
    dialog = Adw.Dialog(title="Bookmarks", content_width=460, content_height=420)

    toolbar = Adw.ToolbarView()
    header = Adw.HeaderBar()
    toolbar.add_top_bar(header)

    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    content.set_margin_start(18)
    content.set_margin_end(18)
    content.set_margin_top(12)
    content.set_margin_bottom(18)

    listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
    listbox.add_css_class("boxed-list")
    scroller = Gtk.ScrolledWindow(child=listbox, vexpand=True)
    content.append(scroller)

    def rebuild():
        child = listbox.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            listbox.remove(child)
            child = following
        for bookmark in store.items:
            row = Adw.ActionRow(title=bookmark.name, subtitle=bookmark.path)
            row.set_subtitle_lines(1)
            listbox.append(row)
        refresh_buttons()

    def selected_index() -> int | None:
        row = listbox.get_selected_row()
        return row.get_index() if row is not None else None

    buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

    add_button = Gtk.Button(label="Add Folder…")
    remove_button = Gtk.Button(label="Remove")
    up_button = Gtk.Button(icon_name="go-up-symbolic", tooltip_text="Move up")
    down_button = Gtk.Button(icon_name="go-down-symbolic", tooltip_text="Move down")
    reset_button = Gtk.Button(label="Reset")

    for button in (add_button, remove_button, up_button, down_button, reset_button):
        buttons.append(button)
    buttons.append(Gtk.Box(hexpand=True))

    done_button = Gtk.Button(label="Done")
    done_button.add_css_class("suggested-action")
    done_button.connect("clicked", lambda *_: dialog.close())
    buttons.append(done_button)
    content.append(buttons)

    note = Gtk.Label(
        label=(
            "Bookmarks appear in each pane’s bookmark menu and in the Go menu."
        ),
        xalign=0.0, wrap=True,
    )
    note.add_css_class("lc-tiny")
    note.add_css_class("dim-label")
    content.append(note)

    def refresh_buttons(*_args):
        index = selected_index()
        remove_button.set_sensitive(index is not None)
        up_button.set_sensitive(index is not None and index > 0)
        down_button.set_sensitive(
            index is not None and index < len(store.items) - 1
        )

    def on_add(_button):
        chooser = Gtk.FileDialog(title="Add a bookmark")
        chooser.select_folder(parent, None, folder_chosen)

    def folder_chosen(source, result):
        try:
            folder = source.select_folder_finish(result)
        except GLib.Error:
            return
        if folder is not None and folder.get_path():
            store.add(folder.get_path())
            rebuild()

    def on_remove(_button):
        index = selected_index()
        if index is not None and index < len(store.items):
            store.remove(store.items[index])
            rebuild()

    def move_by(offset):
        index = selected_index()
        if index is None:
            return
        store.move(index, index + offset)
        rebuild()
        row = listbox.get_row_at_index(index + offset)
        if row is not None:
            listbox.select_row(row)

    add_button.connect("clicked", on_add)
    remove_button.connect("clicked", on_remove)
    up_button.connect("clicked", lambda *_: move_by(-1))
    down_button.connect("clicked", lambda *_: move_by(1))
    reset_button.connect("clicked", lambda *_: (store.reset_to_defaults(), rebuild()))
    listbox.connect("row-selected", refresh_buttons)

    rebuild()
    toolbar.set_content(content)
    dialog.set_child(toolbar)
    dialog.present(parent)


def show_peek(parent, item) -> None:
    """Shows the top level of an archive without extracting it or navigating
    into it. Anything nested is summarised as a child count rather than
    expanded (Sheets.swift:226-306).
    """
    dialog = Adw.Dialog(title=item.name, content_width=500, content_height=440)

    toolbar = Adw.ToolbarView()
    toolbar.add_top_bar(Adw.HeaderBar())

    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    content.set_margin_start(18)
    content.set_margin_end(18)
    content.set_margin_top(12)
    content.set_margin_bottom(18)

    heading = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    glyph = Gtk.Image()
    glyph.set_pixel_size(32)
    if item.icon is not None:
        glyph.set_from_gicon(item.icon)
    heading.append(glyph)

    titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
    name_label = Gtk.Label(
        label=item.name, xalign=0.0, ellipsize=Pango.EllipsizeMode.MIDDLE
    )
    name_label.add_css_class("heading")
    titles.append(name_label)
    subtitle = Gtk.Label(label=item.display_size, xalign=0.0)
    subtitle.add_css_class("lc-small")
    subtitle.add_css_class("dim-label")
    titles.append(subtitle)
    heading.append(titles)
    content.append(heading)

    stack = Gtk.Stack(vexpand=True)
    spinner_box = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL, spacing=8,
        valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER,
    )
    spinner = Gtk.Spinner()
    spinner.start()
    spinner_box.append(spinner)
    spinner_box.append(Gtk.Label(label="Reading…"))
    stack.add_named(spinner_box, "loading")

    listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    listbox.add_css_class("boxed-list")
    stack.add_named(Gtk.ScrolledWindow(child=listbox, vexpand=True), "listing")

    message = Gtk.Label(wrap=True, valign=Gtk.Align.CENTER, justify=Gtk.Justification.CENTER)
    message.add_css_class("dim-label")
    stack.add_named(message, "message")

    stack.set_visible_child_name("loading")
    content.append(stack)

    footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    note = Gtk.Label(
        label="Top level only — nothing inside the folders is listed.", xalign=0.0
    )
    note.add_css_class("lc-tiny")
    note.add_css_class("dim-label")
    footer.append(note)
    footer.append(Gtk.Box(hexpand=True))
    done = Gtk.Button(label="Done")
    done.add_css_class("suggested-action")
    done.connect("clicked", lambda *_: dialog.close())
    footer.append(done)
    content.append(footer)

    toolbar.set_content(content)
    dialog.set_child(toolbar)
    dialog.present(parent)

    # Reading the table of contents shells out to bsdtar, so it goes on a worker
    # thread — a big archive would otherwise freeze the window.
    def read():
        try:
            listing = archive_service.list_top_level(item.path)
            GLib.idle_add(landed, listing, None)
        except (archive_service.ArchiveError, OSError) as error:
            GLib.idle_add(landed, None, str(error))

    def landed(listing, error):
        spinner.stop()
        if error is not None:
            message.set_text(f"Can’t read this archive\n\n{error}")
            stack.set_visible_child_name("message")
            return GLib.SOURCE_REMOVE
        if not listing.top_level:
            message.set_text("Empty archive")
            stack.set_visible_child_name("message")
            return GLib.SOURCE_REMOVE

        for entry in listing.top_level:
            row = Adw.ActionRow(title=GLib.markup_escape_text(entry.name))
            row.add_prefix(
                Gtk.Image.new_from_icon_name(
                    icons.name("folder") if entry.is_directory else icons.name("doc")
                )
            )
            if entry.is_directory:
                count = entry.child_count
                suffix = Gtk.Label(label=f"{count} item" + ("" if count == 1 else "s"))
                suffix.add_css_class("dim-label")
                row.add_suffix(suffix)
            listbox.append(row)

        subtitle.set_text(
            f"{item.display_size} · {len(listing.top_level)} at the top level "
            f"· {listing.total_entries} in total"
        )
        stack.set_visible_child_name("listing")
        return GLib.SOURCE_REMOVE

    threading.Thread(target=read, daemon=True).start()
