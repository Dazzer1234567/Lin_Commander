"""Manages the set of workspaces: what there is, removing one, and adding another.

Ported from DAZ Commander's Dialogs/WorkspacesWindow. Like the shortcut
dialog, changes land as they are made and there is only a Close button.
"""

from __future__ import annotations

from gi.repository import Gtk, Pango

from ...models.settings import Workspace
from .. import ui
from .base import Dialog, confirm, warn


def _count(n: int, noun: str) -> str:
    return f"1 {noun}" if n == 1 else f"{n} {noun}s"


def _summary(workspace: Workspace) -> str:
    return f"{_count(len(workspace.buttons), 'shortcut')}, {_count(len(workspace.layouts), 'layout')}"


def _font_size(widget: Gtk.Label, size: float) -> None:
    """A font size other than the dialog's 12, kept relative to it so it
    follows the interface size."""
    attributes = Pango.AttrList()
    attributes.insert(Pango.attr_scale_new(size / 12.0))
    widget.set_attributes(attributes)


class WorkspacesWindow(Dialog):
    def __init__(self, owner, workspaces: list[Workspace], add, changed):
        super().__init__(owner, "Workspaces", width=480, height=420, resizable=True)
        self._workspaces = workspaces
        self._add = add
        self._changed = changed

        box = ui.vbox(0)
        ui.margins(box, 16, 16, 16, 16)
        # MinWidth 380 / MinHeight 300, less the margins
        ui.size(box, 348, 230)

        intro = ui.label("Each workspace keeps its own shortcuts and saved layouts.", css=("lc-dim",))
        ui.margins(intro, 0, 0, 0, 8)
        box.append(intro)

        self.list = Gtk.ListBox()
        self.list.add_css_class("lc-rows")
        self.list.set_selection_mode(Gtk.SelectionMode.NONE)
        scroller = ui.scrolled(self.list)
        scroller.add_css_class("lc-framed")
        box.append(scroller)

        add_button = ui.button("+  Add workspace", width=170, focusable=True, on_click=self._add_clicked)
        close = ui.button("Close", width=110, focusable=True, on_click=self.close)
        self.set_default_button(close)
        row = self.buttons_row(close, left=add_button)
        ui.margins(row, 0, 14, 0, 0)
        box.append(row)
        self.set_child(box)

        self.refresh()

    def refresh(self) -> None:
        ui.clear(self.list)
        for workspace in self._workspaces:
            line = ui.hbox(0)

            text = ui.vbox(0)
            text.set_hexpand(True)
            text.set_valign(Gtk.Align.CENTER)
            name = ui.label(workspace.name, ellipsize=True)
            _font_size(name, 13)
            text.append(name)
            summary = ui.label(_summary(workspace), css=("lc-small", "lc-dim"))
            ui.margins(summary, 0, 2, 0, 0)
            text.append(summary)
            line.append(text)

            delete = ui.button("Delete", width=86, css=("lc-danger",), focusable=True,
                               on_click=lambda w=workspace: self._delete(w))
            delete.set_valign(Gtk.Align.CENTER)
            line.append(delete)

            item = Gtk.ListBoxRow()
            item.set_activatable(False)
            item.set_child(line)
            self.list.append(item)

    def _add_clicked(self) -> None:
        if self._add() is None:
            return
        self.refresh()
        self._changed()

    def _delete(self, workspace: Workspace) -> None:
        if len(self._workspaces) == 1:
            warn(self, "This is the only workspace - there has to be at least one.", "Workspaces")
            return

        shortcuts = _count(len(workspace.buttons), "shortcut")
        if not confirm(self, f'Delete the workspace "{workspace.name}" and its {shortcuts}?',
                       "Delete workspace", "Delete"):
            return

        # By identity: the dataclasses compare by value.
        for index, candidate in enumerate(self._workspaces):
            if candidate is workspace:
                del self._workspaces[index]
                break
        self.refresh()
        self._changed()


def manage(owner, workspaces: list[Workspace], add, changed) -> None:
    """`add()` asks for a name and adds the workspace, or returns None if the
    user backed out; `changed()` is called after each change so the bar can
    redraw."""
    WorkspacesWindow(owner, workspaces, add, changed).run()
