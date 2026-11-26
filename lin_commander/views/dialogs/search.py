"""Find files, after Total Commander's: masks, where to look, text within the
file, and the size and date limits on the Advanced tab. Results arrive as they
are found, and can be jumped to one at a time or fed into the pane as a flat
list.

Ported from DAZ Commander's Dialogs/SearchWindow. The search runs on a thread
of its own; its results come back to the window in batches through
GLib.idle_add. WPF's DatePicker becomes a button showing the date, whose
popover holds a calendar.
"""

from __future__ import annotations

import datetime
import os
import re
import threading
import time

from gi.repository import Gio, GLib, Gtk, Pango

from ...models import file_search
from ...models.file_item import FileItem
from ...models.file_search import SearchCriteria, SizeComparison
from .. import theme, ui
from .base import Dialog, warn
from .pickers import choose_folder

NOTHING = "nothing"
GOTO = "goto"
FEED = "feed"

_SIZE_RULES = ["at least", "at most", "exactly"]
_SIZE_UNITS = ["bytes", "KB", "MB", "GB"]
_UNIT_BYTES = [1, 1024, 1024 * 1024, 1024 * 1024 * 1024]

# The most often the status line is told which folder is being searched.
_STATUS_EVERY_S = 0.1
# Results are handed over in batches of this many, or after this long.
_BATCH = 200
_BATCH_EVERY_S = 0.25

# long.TryParse with its default style: an optional sign, digits, spaces around.
_WHOLE_NUMBER = re.compile(r"^\s*[+-]?\d+\s*$")

# the dialog reopens where it left off
_last = SearchCriteria()


class DatePicker(Gtk.MenuButton):
    """A date, shown dd.MM.yyyy, picked from a calendar that drops down. Blank
    (no date) until one is picked, as WPF's DatePicker is."""

    __gtype_name__ = "LcDatePicker"

    def __init__(self, width: float = 160):
        super().__init__()
        self.add_css_class("lc-combo")
        self.set_always_show_arrow(False)
        self.set_focus_on_click(False)
        self.date: datetime.date | None = None

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self._label = ui.label("Select a date", css=("lc-dim",), ellipsize=True)
        self._label.set_hexpand(True)
        content.append(self._label)
        arrow = ui.Glyph(ui.COMBO_ARROW, 8, 5)
        arrow.add_css_class("lc-combo-arrow")
        content.append(arrow)
        self.set_child(content)

        self._calendar = Gtk.Calendar()
        self._calendar.add_css_class("lc-calendar")
        self._calendar.connect("day-selected", self._picked)
        popover = Gtk.Popover()
        popover.add_css_class("lc-popover")
        popover.set_has_arrow(False)
        popover.set_position(Gtk.PositionType.BOTTOM)
        popover.set_child(self._calendar)
        self.set_popover(popover)
        ui.size(self, width, -1)

    def _picked(self, calendar):
        chosen = calendar.get_date()
        self.set_date(datetime.date(chosen.get_year(), chosen.get_month(), chosen.get_day_of_month()))
        self.popdown()

    def set_date(self, date: datetime.date | None) -> None:
        self.date = date
        if date is None:
            self._label.set_text("Select a date")
            self._label.add_css_class("lc-dim")
        else:
            self._label.set_text(date.strftime("%d.%m.%Y"))
            self._label.remove_css_class("lc-dim")


class SearchWindow(Dialog):
    def __init__(self, owner, start_in: str):
        super().__init__(owner, "Find files", width=900, height=700, resizable=True)
        # MinWidth. The C#'s MinHeight of 520 is left to GTK, which will not
        # make a window shorter than its contents need anyway.
        ui.size(self, 700, -1)

        self.outcome: str = NOTHING
        self.chosen: FileItem | None = None
        self._store = Gio.ListStore(item_type=FileItem)
        self._running: threading.Event | None = None
        self._closed = False

        root = ui.vbox(0)
        ui.margins(root, 12, 12, 12, 12)

        # ===== What to look for =====
        tabs = Gtk.Notebook()
        tabs.add_css_class("lc-tabs")
        tabs.append_page(self._general_tab(start_in), ui.label("General"))
        tabs.append_page(self._advanced_tab(), ui.label("Advanced"))
        root.append(tabs)

        # ===== Results =====
        root.append(self._results_list())

        self.status = ui.label("", css=("lc-dim",), ellipsize=True)
        ui.margins(self.status, 2, 8, 0, 0)
        root.append(self.status)

        # ===== Actions =====
        self.start_button = ui.button("Start search", width=130, focusable=True, on_click=self._start)
        self.stop_button = ui.button("Stop", width=90, focusable=True, on_click=self._stop)
        ui.margins(self.stop_button, 8, 0, 0, 0)
        self.stop_button.set_sensitive(False)
        self.feed_button = ui.button("Feed to listbox", width=140, focusable=True, on_click=self._feed,
                                     tooltip="Show every result in the active pane as one flat list")
        self.feed_button.set_sensitive(False)
        self.goto_button = ui.button("Go to file", width=110, focusable=True, on_click=self._go_to)
        self.goto_button.set_sensitive(False)
        close = ui.button("Close", width=100, focusable=True, on_click=self.close)
        self.set_default_button(self.start_button)

        left = ui.hbox(0, self.start_button, self.stop_button)
        row = ui.hbox(8, left, ui.hbox(0), self.feed_button, self.goto_button, close)
        row.get_first_child().get_next_sibling().set_hexpand(True)
        ui.margins(row, 0, 12, 0, 0)
        root.append(row)

        self.set_child(root)

        def focus(*_):
            self.mask_box.grab_focus()
            GLib.idle_add(lambda: (self.mask_box.select_region(0, -1), False)[1])

        self.connect("map", focus)
        self.connect("close-request", self._on_close)

        self._update_status("Ready.")

    # ================= Building =================

    def _general_tab(self, start_in: str) -> Gtk.Widget:
        grid = Gtk.Grid()
        ui.margins(grid, 0, 12, 0, 0)

        def dim(text, top=0):
            widget = ui.label(text, css=("lc-dim",))
            widget.set_valign(Gtk.Align.CENTER)
            ui.margins(widget, 0, top, 10, 0)
            return widget

        grid.attach(dim("Search for"), 0, 0, 1, 1)
        self.mask_box = ui.entry(_last.masks, mono=True, padded=True)
        self.mask_box.set_hexpand(True)
        grid.attach(self.mask_box, 1, 0, 1, 1)

        hint = ui.label("*.cs;*.xaml finds either.  A plain word finds names containing it.  "
                        "| excludes: *.* | *.bak", css=("lc-dim", "lc-small"), ellipsize=True)
        ui.margins(hint, 0, 4, 0, 0)
        grid.attach(hint, 1, 1, 1, 1)

        grid.attach(dim("Search in", top=12), 0, 2, 1, 1)
        self.where_box = ui.entry(_last.where if _last.where else start_in, mono=True, padded=True)
        self.where_box.set_hexpand(True)
        ui.margins(self.where_box, 0, 12, 0, 0)
        grid.attach(self.where_box, 1, 2, 1, 1)
        browse = ui.button("Browse...", width=100, focusable=True, on_click=self._browse)
        ui.margins(browse, 8, 12, 0, 0)
        grid.attach(browse, 2, 2, 1, 1)

        self.recursive_box = ui.check("Search subdirectories", _last.recursive)
        ui.margins(self.recursive_box, 0, 0, 20, 0)
        self.hidden_box = ui.check("Include hidden and system files", _last.include_hidden)
        boxes = ui.hbox(0, self.recursive_box, self.hidden_box)
        ui.margins(boxes, 0, 10, 0, 0)
        grid.attach(boxes, 1, 3, 1, 1)

        # Find text
        find = ui.vbox(0)
        ui.margins(find, 0, 16, 0, 0)
        self.find_text_box = ui.check("Find text in the file", on_toggle=self._find_text_changed)
        find.append(self.find_text_box)
        self.text_box = ui.entry(_last.text, mono=True, padded=True)
        self.text_box.set_sensitive(False)
        ui.margins(self.text_box, 0, 6, 0, 0)
        find.append(self.text_box)

        # WPF's WrapPanel: the boxes go onto a second line when the window is narrow.
        wrap = Gtk.FlowBox()
        wrap.set_selection_mode(Gtk.SelectionMode.NONE)
        wrap.set_homogeneous(False)
        wrap.set_min_children_per_line(2)
        wrap.set_max_children_per_line(4)
        wrap.set_column_spacing(0)
        wrap.set_row_spacing(0)
        ui.margins(wrap, 0, 8, 0, 0)
        self.case_box = ui.check("Case sensitive", _last.case_sensitive)
        self.whole_words_box = ui.check("Whole words only", _last.whole_words)
        self.regex_box = ui.check("Regular expression", _last.use_regex)
        self.not_containing_box = ui.check("Find files NOT containing the text", _last.not_containing)
        self._text_options = (self.case_box, self.whole_words_box, self.regex_box, self.not_containing_box)
        for index, widget in enumerate(self._text_options):
            widget.set_sensitive(False)
            last = index == len(self._text_options) - 1
            ui.margins(widget, 0, 0, 0 if last else 18, 0 if last else 4)
            child = Gtk.FlowBoxChild()
            child.set_focusable(False)
            child.set_child(widget)
            wrap.append(child)
        find.append(wrap)
        grid.attach(find, 1, 4, 1, 1)

        # Ticked in the constructor, as the C# does, so the boxes under it follow.
        self.find_text_box.set_active(len(_last.text) > 0)
        return grid

    def _advanced_tab(self) -> Gtk.Widget:
        box = ui.vbox(0)
        ui.margins(box, 0, 12, 0, 0)

        self.size_on_box = ui.check("File size is", on_toggle=self._size_changed)
        self.size_on_box.set_valign(Gtk.Align.CENTER)
        ui.size(self.size_on_box, 130, -1)
        self.size_rule_box = ui.dropdown(_SIZE_RULES, 0, width=130)
        self.size_rule_box.set_sensitive(False)
        self.size_box = ui.entry("0", padded=True)
        self.size_box.set_alignment(1.0)
        ui.size(self.size_box, 110, -1)
        ui.margins(self.size_box, 8, 0, 0, 0)
        self.size_box.set_sensitive(False)
        self.size_unit_box = ui.dropdown(_SIZE_UNITS, 1, width=90)
        ui.margins(self.size_unit_box, 8, 0, 0, 0)
        self.size_unit_box.set_sensitive(False)
        box.append(ui.hbox(0, self.size_on_box, self.size_rule_box, self.size_box, self.size_unit_box))

        self.after_on_box = ui.check("Changed after", on_toggle=self._dates_changed)
        self.after_on_box.set_valign(Gtk.Align.CENTER)
        ui.size(self.after_on_box, 130, -1)
        self.after_box = DatePicker(160)
        self.after_box.set_sensitive(False)
        after_row = ui.hbox(0, self.after_on_box, self.after_box)
        ui.margins(after_row, 0, 12, 0, 0)
        box.append(after_row)

        self.before_on_box = ui.check("Changed before", on_toggle=self._dates_changed)
        self.before_on_box.set_valign(Gtk.Align.CENTER)
        ui.size(self.before_on_box, 130, -1)
        self.before_box = DatePicker(160)
        self.before_box.set_sensitive(False)
        before_row = ui.hbox(0, self.before_on_box, self.before_box)
        ui.margins(before_row, 0, 8, 0, 0)
        box.append(before_row)

        note = ui.label("Dates are compared against the time the file was last written.",
                        css=("lc-dim", "lc-small"), wrap=True)
        ui.margins(note, 0, 16, 0, 0)
        box.append(note)
        return box

    def _results_list(self) -> Gtk.Widget:
        self._selection = Gtk.SingleSelection(model=self._store, autoselect=False, can_unselect=True)
        self._selection.connect(
            "notify::selected-item",
            lambda *_: self.goto_button.set_sensitive(self._selection.get_selected_item() is not None))

        self.results = Gtk.ColumnView(model=self._selection)
        self.results.add_css_class("lc-list")
        self.results.set_reorderable(False)
        self.results.connect("activate", lambda *_: self._go_to())

        self._columns: list[tuple[Gtk.ColumnViewColumn, float]] = []
        self._add_column("Name", 260, lambda item: item.file_name)
        self._add_column("Size", 100, lambda item: item.size_text, xalign=1.0)
        self._add_column("Date", 150, lambda item: item.date_text)
        self._add_column("Folder", 360, lambda item: item.full_path)
        ui.on_rescale(self._apply_column_widths)

        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        frame.add_css_class("lc-framed")
        frame.set_vexpand(True)
        ui.margins(frame, 0, 14, 0, 0)
        frame.append(ui.scrolled(self.results, horizontal=True))
        return frame

    def _add_column(self, title: str, width: float, text, xalign: float = 0.0):
        factory = Gtk.SignalListItemFactory()

        def setup(_factory, list_item):
            cell = Gtk.Label(xalign=xalign)
            cell.set_ellipsize(Pango.EllipsizeMode.END)
            if xalign > 0:
                cell.set_margin_end(theme.px(8))
            list_item.set_child(cell)

        def bind(_factory, list_item):
            list_item.get_child().set_text(text(list_item.get_item()))

        factory.connect("setup", setup)
        factory.connect("bind", bind)
        column = Gtk.ColumnViewColumn(title=title, factory=factory)
        column.set_resizable(True)
        column.set_fixed_width(theme.px(width))
        self.results.append_column(column)
        self._columns.append((column, width))

    def _apply_column_widths(self):
        for column, width in self._columns:
            column.set_fixed_width(theme.px(width))

    # ================= What it hands back =================

    @property
    def all(self) -> list[FileItem]:
        """Every result, when the dialog was closed with Feed to listbox."""
        return [self._store.get_item(i) for i in range(self._store.get_n_items())]

    # ================= Enabling =================

    def _find_text_changed(self):
        on = self.find_text_box.get_active()
        self.text_box.set_sensitive(on)
        for widget in self._text_options:
            widget.set_sensitive(on)
        if on:
            self.text_box.grab_focus()

    def _size_changed(self):
        on = self.size_on_box.get_active()
        self.size_rule_box.set_sensitive(on)
        self.size_box.set_sensitive(on)
        self.size_unit_box.set_sensitive(on)

    def _dates_changed(self):
        self.after_box.set_sensitive(self.after_on_box.get_active())
        self.before_box.set_sensitive(self.before_on_box.get_active())

    def _browse(self):
        first = next((part for part in self.where_box.get_text().split(";") if part), "")
        chosen = choose_folder(self, "Search in", first if os.path.isdir(first) else None)
        if chosen is not None:
            self.where_box.set_text(chosen)

    # ================= Running =================

    def gather(self) -> SearchCriteria:
        criteria = SearchCriteria(
            masks=self.mask_box.get_text().strip(),
            where=self.where_box.get_text().strip(),
            recursive=self.recursive_box.get_active(),
            include_hidden=self.hidden_box.get_active(),
            text=self.text_box.get_text() if self.find_text_box.get_active() else "",
            case_sensitive=self.case_box.get_active(),
            whole_words=self.whole_words_box.get_active(),
            use_regex=self.regex_box.get_active(),
            not_containing=self.not_containing_box.get_active(),
        )

        size_text = self.size_box.get_text()
        if self.size_on_box.get_active() and _WHOLE_NUMBER.match(size_text):
            criteria.size_rule = {1: SizeComparison.AT_MOST, 2: SizeComparison.EXACTLY}.get(
                self.size_rule_box.get_selected(), SizeComparison.AT_LEAST)
            unit = self.size_unit_box.get_selected()
            criteria.size_bytes = int(size_text) * (_UNIT_BYTES[unit] if 0 <= unit < 4 else 1)

        if self.after_on_box.get_active() and self.after_box.date is not None:
            criteria.modified_after = _midnight(self.after_box.date)

        # "before" means the whole of that day counts, not midnight at the start of it.
        if self.before_on_box.get_active() and self.before_box.date is not None:
            next_day = self.before_box.date + datetime.timedelta(days=1)
            criteria.modified_before = _midnight(next_day) - 1e-7  # one .NET tick

        return criteria

    def _start(self):
        if self._running is not None:
            return

        criteria = self.gather()
        if not criteria.roots:
            warn(self, "Say which folder to search in.", "Find files")
            return

        self._store.remove_all()
        self.feed_button.set_sensitive(False)
        self.goto_button.set_sensitive(False)
        self.start_button.set_sensitive(False)
        self.stop_button.set_sensitive(True)

        cancel = threading.Event()
        self._running = cancel
        started = time.monotonic()

        threading.Thread(target=self._search, args=(criteria, cancel, started),
                         daemon=True, name="lc-find-files").start()

    def _search(self, criteria: SearchCriteria, cancel: threading.Event, started: float):
        """On the search thread. Results are handed over in batches rather than
        one at a time: a search that matches thousands of files would otherwise
        spend longer handing over than searching."""
        pending: list[FileItem] = []
        state = {"found": 0, "last_flush": time.monotonic(), "last_status": 0.0}

        def flush():
            if not pending:
                return
            batch = pending[:]
            pending.clear()
            GLib.idle_add(self._add_batch, batch)

        def found(item: FileItem):
            state["found"] += 1
            pending.append(item)
            now = time.monotonic()
            if len(pending) >= _BATCH or now - state["last_flush"] > _BATCH_EVERY_S:
                flush()
                state["last_flush"] = now

        def scanning(folder: str):
            now = time.monotonic()
            if now - state["last_status"] < _STATUS_EVERY_S:
                return
            state["last_status"] = now
            GLib.idle_add(self._scanning, folder, cancel)

        error = None
        try:
            file_search.run(criteria, found, cancel, scanning)
            flush()
        except Exception as exc:  # shown to the user, as the C# does
            flush()
            error = str(exc) or type(exc).__name__

        GLib.idle_add(self._finished, criteria, cancel, started, state["found"], error)

    def _add_batch(self, batch: list[FileItem]) -> bool:
        if not self._closed:
            self._store.splice(self._store.get_n_items(), 0, batch)
        return False

    def _scanning(self, folder: str, cancel: threading.Event) -> bool:
        if not cancel.is_set() and not self._closed:
            self._update_status(f"Searching {folder}")
        return False

    def _finished(self, criteria, cancel, started, found, error) -> bool:
        global _last
        if error is not None and not self._closed:
            warn(self, error, "Find files")

        elapsed = time.monotonic() - started
        stopped = ", stopped" if cancel.is_set() else ""
        self._running = None
        _last = criteria

        if not self._closed:
            self.start_button.set_sensitive(True)
            self.stop_button.set_sensitive(False)
            self.feed_button.set_sensitive(self._store.get_n_items() > 0)
            self._update_status(f"{found:,} found in {elapsed:.1f}s{stopped}")
        return False

    def _stop(self):
        if self._running is not None:
            self._running.set()

    def _update_status(self, message: str):
        self.status.set_text(message)

    def _on_close(self, *_):
        self._closed = True
        if self._running is not None:
            self._running.set()
        return False

    # ================= Acting on a result =================

    def _go_to(self):
        item = self._selection.get_selected_item()
        if item is None:
            return
        self.chosen = item
        self.outcome = GOTO
        self.close()

    def _feed(self):
        if self._store.get_n_items() == 0:
            return
        self.outcome = FEED
        self.close()


def _midnight(date: datetime.date) -> float:
    """The start of a day in local time, as epoch seconds."""
    return datetime.datetime(date.year, date.month, date.day).timestamp()


def show(owner, start_in: str) -> SearchWindow:
    """Runs the dialog modally and hands it back: see outcome, chosen and all."""
    dialog = SearchWindow(owner, start_in)
    dialog.run()
    return dialog
