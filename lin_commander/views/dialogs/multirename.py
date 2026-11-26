"""Batch rename with a live preview, in the style of Total Commander's
multi-rename tool.

Ported from DAZ Commander's Dialogs/MultiRenameWindow. The naming rules live
in models/rename_engine; this is only the dialog around them.
"""

from __future__ import annotations

import weakref

from gi.repository import Gio, GObject, Gtk, Pango

from ...models import rename_engine
from ...models.rename_engine import LetterCase, RenameOptions, RenamePlan, RenameStatus
from .. import theme, ui
from .base import Dialog, warn

CASES = ["Leave as is", "lower case", "UPPER CASE", "First letter upper", "Title Case"]

_STATUS_TEXT = {
    RenameStatus.OK: "rename",
    RenameStatus.UNCHANGED: "unchanged",
    RenameStatus.DUPLICATE: "name clash",
    RenameStatus.EXISTS: "already exists",
    RenameStatus.INVALID: "invalid name",
}

_STATUS_CLASSES = ("lc-good-text", "lc-dim", "lc-marked-text")


def _status_class(status: RenameStatus) -> str:
    if status == RenameStatus.OK:
        return "lc-good-text"
    if status == RenameStatus.UNCHANGED:
        return "lc-dim"
    return "lc-marked-text"


_STATUS_PALETTE = {"lc-good-text": "good", "lc-dim": "text_dim", "lc-marked-text": "marked"}


def _colour_attributes(key: str) -> Pango.AttrList:
    colour = theme.rgba(key)
    attributes = Pango.AttrList()
    attributes.insert(Pango.attr_foreground_new(
        int(colour.red * 65535), int(colour.green * 65535), int(colour.blue * 65535)
    ))
    return attributes


def _folder(path: str) -> str:
    return rename_engine._directory_name(path) or ""


class Row(GObject.Object):
    __gtype_name__ = "LcMultiRenameRow"

    def __init__(self, plan: RenamePlan):
        super().__init__()
        self.plan = plan
        self.old_name = plan.old_name
        self.new_name = plan.new_name
        self.folder = _folder(plan.full_path)
        self.status_text = _STATUS_TEXT.get(plan.status, "")
        self.status_class = _status_class(plan.status)


def _read_number(box: Gtk.Entry, fallback: int) -> int:
    value = rename_engine._try_int(box.get_text())
    return fallback if value is None else value


class MultiRenameWindow(Dialog):
    def __init__(self, owner, paths: list[str]):
        super().__init__(owner, "Multi-rename tool", width=1180, height=820, resizable=True)
        self._paths = list(paths)
        self._last_batch: list[tuple[str, str]] = []
        self._loaded = False
        self.anything_renamed = False
        self._mask_target: Gtk.Entry | None = None

        root = ui.vbox(0)
        ui.margins(root, 12, 12, 12, 12)
        # MinWidth 900 / MinHeight 620, less the margins
        ui.size(root, 876, 560)

        # ===== Preview =====
        self.store = Gio.ListStore(item_type=Row)
        self.selection = Gtk.MultiSelection(model=self.store)
        self.preview = Gtk.ColumnView(model=self.selection)
        self.preview.add_css_class("lc-list")
        self.preview.set_reorderable(False)
        self.preview.set_show_row_separators(False)
        self.preview.set_show_column_separators(False)
        self._columns: list[tuple[Gtk.ColumnViewColumn, float]] = []
        self._add_column("Old name", 330, "old_name")
        self._add_column("New name", 330, "new_name")
        self._add_column("Status", 120, "status_text", status=True)
        self._add_column("Path", 330, "folder")
        me = weakref.ref(self)
        ui.on_rescale(lambda: me() is not None and me()._apply_column_widths())
        # Status colours come from the palette, so a theme change redraws them.
        theme.on_change(lambda: me() is not None and me()._rebind())
        scroller = ui.scrolled(self.preview, horizontal=True)
        scroller.add_css_class("lc-framed")
        root.append(scroller)

        # ===== Controls =====
        controls = ui.hbox(0)
        ui.margins(controls, 0, 12, 0, 0)

        # masks and replace
        left = ui.vbox(0)
        left.set_hexpand(True)
        ui.margins(left, 0, 0, 16, 0)
        left.append(self._caption("Rename mask: file name", 0))
        self.name_mask_box = self._box(mono=True)
        self._track_mask(self.name_mask_box)
        left.append(self.name_mask_box)

        inserts = ui.hbox(0)
        ui.margins(inserts, 0, 6, 0, 0)
        tokens = [
            ("[N] name", 86, "[N]"), ("[E] ext", 80, "[E]"), ("[C] count", 90, "[C]"),
            ("[d] date", 82, "[d]"), ("[t] time", 82, "[t]"), ("[P] folder", 92, "[P]"),
        ]
        for index, (caption, width, token) in enumerate(tokens):
            # Not focusable, so the mask box keeps its caret while clicking.
            insert = ui.button(caption, width=width, on_click=lambda t=token: self._insert(t))
            if index < len(tokens) - 1:
                ui.margins(insert, 0, 0, 5, 0)
            inserts.append(insert)
        left.append(inserts)

        left.append(self._caption("Rename mask: extension", 14))
        self.ext_mask_box = self._box(mono=True)
        self._track_mask(self.ext_mask_box)
        left.append(self.ext_mask_box)

        left.append(self._caption("Search and replace", 14))
        replace_row = ui.hbox(0)
        replace_row.set_homogeneous(True)
        self.search_box = self._box(mono=True)
        ui.margins(self.search_box, 0, 0, 6, 0)
        replace_row.append(self.search_box)
        self.replace_box = self._box(mono=True)
        replace_row.append(self.replace_box)
        left.append(replace_row)

        checks = ui.hbox(0)
        ui.margins(checks, 0, 8, 0, 0)
        self.case_sensitive_box = ui.check("Case sensitive", on_toggle=self._options_changed)
        ui.margins(self.case_sensitive_box, 0, 0, 20, 0)
        checks.append(self.case_sensitive_box)
        self.regex_box = ui.check("Regular expression", on_toggle=self._options_changed)
        checks.append(self.regex_box)
        left.append(checks)
        controls.append(left)

        # counter and case
        right = ui.vbox(0)
        ui.size(right, 330)
        right.set_hexpand(False)
        right.append(self._caption("Counter", 0))
        counter = ui.hbox(0)
        counter.set_homogeneous(True)
        self.counter_start_box = self._counter_box(counter, "Start at", 6)
        self.counter_step_box = self._counter_box(counter, "Step by", 6)
        self.counter_digits_box = self._counter_box(counter, "Digits", 0)
        right.append(counter)

        right.append(self._caption("Convert case", 14))
        self.case_box = ui.dropdown(CASES, 0, on_change=self._options_changed)
        right.append(self.case_box)

        self.summary = ui.label("", css=("lc-dim",), wrap=True)
        ui.margins(self.summary, 0, 18, 0, 0)
        right.append(self.summary)
        controls.append(right)
        root.append(controls)

        # ===== Actions =====
        reset = ui.button("Reset masks", width=120, focusable=True, on_click=self._reset_clicked)
        self.undo_button = ui.button("Undo rename", width=130, focusable=True, on_click=self._undo_clicked)
        self.undo_button.set_sensitive(False)
        ui.margins(self.undo_button, 8, 0, 0, 0)
        actions_left = ui.hbox(0, reset, self.undo_button)
        self.start_button = ui.button("Start!", width=120, focusable=True, on_click=self._start_clicked)
        close = ui.button("Close", width=110, focusable=True, on_click=self.close)
        self.set_default_button(self.start_button)
        actions = self.buttons_row(self.start_button, close, left=actions_left)
        ui.margins(actions, 0, 14, 0, 0)
        root.append(actions)

        self.set_child(root)

        self._reset_controls()
        self._loaded = True
        self.refresh()

        self.connect("map", lambda *_: self.name_mask_box.grab_focus_without_selecting())

    # ---- building ----

    @staticmethod
    def _caption(text: str, top: float) -> Gtk.Label:
        caption = ui.label(text, css=("lc-dim",))
        ui.margins(caption, 0, top, 0, 4)
        return caption

    def _box(self, mono: bool = False, right: bool = False) -> Gtk.Entry:
        box = ui.entry(mono=mono, padded=True)
        box.set_width_chars(1)
        box.set_max_width_chars(1)
        if right:
            box.set_alignment(1.0)
        box.connect("changed", lambda *_: self._options_changed())
        return box

    def _counter_box(self, row: Gtk.Box, caption: str, gap: float) -> Gtk.Entry:
        column = ui.vbox(0)
        ui.margins(column, 0, 0, gap, 0)
        column.append(ui.label(caption, css=("lc-small", "lc-dim")))
        box = self._box(mono=True, right=True)
        column.append(box)
        row.append(column)
        return box

    def _track_mask(self, box: Gtk.Entry) -> None:
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_: setattr(self, "_mask_target", box))
        box.add_controller(focus)

    def _add_column(self, title: str, width: float, attribute: str, status: bool = False) -> None:
        factory = Gtk.SignalListItemFactory()

        def setup(_factory, list_item):
            cell = Gtk.Label(xalign=0.0)
            cell.set_ellipsize(Pango.EllipsizeMode.END)
            list_item.set_child(cell)

        def bind(_factory, list_item):
            row: Row = list_item.get_item()
            cell: Gtk.Label = list_item.get_child()
            cell.set_text(getattr(row, attribute))
            if status:
                for name in _STATUS_CLASSES:
                    cell.remove_css_class(name)
                cell.add_css_class(row.status_class)
                # The list's own "label { color: inherit }" outranks a class,
                # so the colour is also set on the text itself.
                cell.set_attributes(_colour_attributes(_STATUS_PALETTE[row.status_class]))

        factory.connect("setup", setup)
        factory.connect("bind", bind)
        column = Gtk.ColumnViewColumn(title=title, factory=factory)
        column.set_resizable(True)
        column.set_fixed_width(theme.px(width))
        self.preview.append_column(column)
        self._columns.append((column, width))

    def _apply_column_widths(self) -> None:
        for column, width in self._columns:
            column.set_fixed_width(theme.px(width))

    # ---- options ----

    def _reset_controls(self) -> None:
        loaded, self._loaded = self._loaded, False
        self.name_mask_box.set_text("[N]")
        self.ext_mask_box.set_text("[E]")
        self.search_box.set_text("")
        self.replace_box.set_text("")
        self.case_sensitive_box.set_active(False)
        self.regex_box.set_active(False)
        self.counter_start_box.set_text("1")
        self.counter_step_box.set_text("1")
        self.counter_digits_box.set_text("1")
        self.case_box.set_selected(0)
        self._loaded = loaded

    def current_options(self) -> RenameOptions:
        selected = self.case_box.get_selected()
        case_index = selected if 0 <= selected < len(CASES) else 0
        return RenameOptions(
            name_mask=self.name_mask_box.get_text(),
            extension_mask=self.ext_mask_box.get_text(),
            search_for=self.search_box.get_text(),
            replace_with=self.replace_box.get_text(),
            case_sensitive=self.case_sensitive_box.get_active(),
            use_regex=self.regex_box.get_active(),
            case=LetterCase(case_index),
            counter_start=_read_number(self.counter_start_box, 1),
            counter_step=_read_number(self.counter_step_box, 1),
            counter_digits=min(max(_read_number(self.counter_digits_box, 1), 1), 10),
        )

    def refresh(self) -> None:
        if not self._loaded:
            return

        plans = rename_engine.build_plan(self._paths, self.current_options())
        self.store.splice(0, self.store.get_n_items(), [Row(plan) for plan in plans])

        ready = sum(1 for p in plans if p.will_rename)
        blocked = sum(
            1 for p in plans
            if p.status in (RenameStatus.DUPLICATE, RenameStatus.EXISTS, RenameStatus.INVALID)
        )
        self.summary.set_text(
            f"{ready} to rename, {blocked} blocked. Blocked rows are skipped."
            if blocked > 0
            else f"{ready} of {len(plans)} will be renamed."
        )
        self.start_button.set_sensitive(ready > 0)

    def _rebind(self) -> None:
        rows = [self.store.get_item(i) for i in range(self.store.get_n_items())]
        self.store.splice(0, len(rows), rows)

    def _options_changed(self) -> None:
        self.refresh()

    def _insert(self, token: str) -> None:
        # Drop the placeholder wherever the caret is in the mask field last
        # worked in.
        target = self.ext_mask_box if self._mask_target is self.ext_mask_box else self.name_mask_box
        at = target.get_position()
        text = target.get_text()
        at = min(max(at, 0), len(text))
        target.set_text(text[:at] + token + text[at:])
        target.grab_focus_without_selecting()
        target.set_position(at + len(token))

    # ---- actions ----

    def _reset_clicked(self) -> None:
        self._reset_controls()
        self.refresh()

    def _start_clicked(self) -> None:
        plans = rename_engine.build_plan(self._paths, self.current_options())
        if not any(p.will_rename for p in plans):
            return

        result = rename_engine.apply(plans)

        if result.renamed > 0:
            self.anything_renamed = True
            self._last_batch = result.undo
            self.undo_button.set_sensitive(True)
            # Carry on from the new names, so a second pass builds on the first.
            self._paths = [source for source, _target in result.undo]

        self._report_errors(result, "renamed")
        self._reset_controls()
        self.refresh()

    def _undo_clicked(self) -> None:
        if not self._last_batch:
            return

        result = rename_engine.revert(self._last_batch)

        if result.renamed > 0:
            self.anything_renamed = True
            self._paths = [target for _source, target in self._last_batch]

        self._last_batch = []
        self.undo_button.set_sensitive(False)

        self._report_errors(result, "put back")
        self.refresh()

    def _report_errors(self, result: rename_engine.RenameOutcome, verb: str) -> None:
        if not result.errors:
            return
        detail = "\n".join(result.errors[:12])
        if len(result.errors) > 12:
            detail += f"\n... and {len(result.errors) - 12} more"
        warn(self, f"{result.renamed} {verb}, {len(result.errors)} failed:\n\n{detail}", "Multi-rename")
