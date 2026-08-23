"""PaneModel: the model chain, marks-vs-cursor, navigation and archives.

All headless — the chain is Gio/Gtk list models, which are plain GObjects and
need no display.
"""

import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import lin_commander  # noqa: F401  — pins the Gtk/Adw versions before first use

from gi.repository import GLib, Gtk

from lin_commander.models.pane import PaneLocation, PaneModel


@pytest.fixture
def tree(tmp_path):
    """A folder with a mix of everything the sort and filter rules care about."""
    (tmp_path / "zebra").mkdir()
    (tmp_path / "alpha").mkdir()
    (tmp_path / "file10.txt").write_text("x" * 10)
    (tmp_path / "file2.txt").write_text("x" * 200)
    (tmp_path / "Beta.md").write_text("x" * 3)
    (tmp_path / ".hidden").write_text("h")
    return tmp_path


@pytest.fixture
def pane(tree):
    return PaneModel(str(tree))


def names(pane):
    return [item.name for item in pane.items]


# --- the model chain ------------------------------------------------------

def test_folders_always_sort_above_files(pane):
    """Whatever the column sort, folders come first (PaneModel.swift:120-121)."""
    listed = names(pane)
    folders = [n for n in listed if n in ("alpha", "zebra")]
    assert listed[: len(folders)] == folders


def test_names_sort_naturally_not_lexically(pane):
    """file2 before file10 — utf8_collate_key_for_filename, not plain string."""
    listed = names(pane)
    assert listed.index("file2.txt") < listed.index("file10.txt")


def test_name_sort_is_case_insensitive_enough_to_be_stable(pane):
    listed = names(pane)
    assert listed.index("Beta.md") < listed.index("file2.txt")


def test_hidden_files_are_out_until_asked_for(pane):
    assert ".hidden" not in names(pane)
    pane.show_hidden = True
    pane.refilter()
    assert ".hidden" in names(pane)


def test_filter_matches_case_insensitively_on_the_whole_name(pane):
    pane.filter_text = "FILE"
    pane.refilter()
    assert sorted(names(pane)) == ["file10.txt", "file2.txt"]

    pane.filter_text = "  beta  "  # trimmed, like the Swift
    pane.refilter()
    assert names(pane) == ["Beta.md"]

    pane.filter_text = ""
    pane.refilter()
    assert len(names(pane)) == 5


def test_filter_and_hidden_compose(pane):
    pane.filter_text = "hidden"
    pane.refilter()
    assert names(pane) == []
    pane.show_hidden = True
    pane.refilter()
    assert names(pane) == [".hidden"]


def test_a_column_sorter_reorders_within_the_folder_group(pane):
    """The view attaches column_view.get_sorter() into the middle slot; folders
    must stay on top regardless of what it says.
    """
    def by_size_descending(a, b, _):
        if a.size == b.size:
            return Gtk.Ordering.EQUAL
        return Gtk.Ordering.SMALLER if a.size > b.size else Gtk.Ordering.LARGER

    pane.attach_column_sorter(Gtk.CustomSorter.new(by_size_descending, None))

    listed = names(pane)
    assert set(listed[:2]) == {"alpha", "zebra"}  # folders still first
    files = listed[2:]
    assert files[0] == "file2.txt"  # 200 bytes, the largest file


# --- cursor vs marks (the Total Commander rule) ---------------------------

def test_operation_targets_fall_back_to_the_cursor(pane):
    pane.select_paths({item.path for item in pane.items if item.name == "Beta.md"})
    assert [i.name for i in pane.operation_targets] == ["Beta.md"]


def test_operation_targets_prefer_marks_over_the_cursor(pane):
    by_name = {i.name: i for i in pane.items}
    pane.select_paths({by_name["Beta.md"].path})
    pane.marked = {by_name["file2.txt"].path}
    pane._marks_updated()

    assert [i.name for i in pane.operation_targets] == ["file2.txt"]


def test_toggle_mark_is_all_or_nothing_so_it_reverses(pane):
    by_name = {i.name: i for i in pane.items}
    two = {by_name["file2.txt"].path, by_name["file10.txt"].path}
    pane.select_paths(two)

    pane.toggle_mark()
    assert pane.marked == two

    pane.toggle_mark()  # the same press must undo it
    assert pane.marked == set()


def test_toggle_mark_adds_when_the_cursor_is_only_partly_marked(pane):
    by_name = {i.name: i for i in pane.items}
    a, b = by_name["file2.txt"].path, by_name["file10.txt"].path
    pane.marked = {a}
    pane.select_paths({a, b})

    pane.toggle_mark()  # not a subset, so it marks rather than unmarks
    assert pane.marked == {a, b}


def test_toggle_mark_with_no_cursor_does_nothing(pane):
    pane.deselect_all()
    pane.toggle_mark()
    assert pane.marked == set()


def test_marks_are_mirrored_onto_the_rows_for_painting(pane):
    by_name = {i.name: i for i in pane.items}
    pane.select_paths({by_name["Beta.md"].path})
    pane.toggle_mark()

    assert by_name["Beta.md"].marked is True
    assert by_name["file2.txt"].marked is False

    pane.unmark_all()
    assert by_name["Beta.md"].marked is False


def test_mark_range_spans_from_the_cursor_and_moves_it(pane):
    rows = pane.items
    pane.select_paths({rows[0].path})

    pane.mark_range(3)

    assert pane.marked == {r.path for r in rows[:4]}
    assert pane.selection == {rows[3].path}  # cursor left on the clicked row


def test_mark_range_extends_from_the_last_shift_click(pane):
    rows = pane.items
    pane.select_paths({rows[0].path})
    pane.mark_range(2)
    pane.mark_range(4)  # anchors at row 2, where the cursor now sits

    assert pane.marked == {r.path for r in rows[:5]}


def test_mark_range_upwards(pane):
    rows = pane.items
    pane.select_paths({rows[4].path})
    pane.mark_range(1)
    assert pane.marked == {r.path for r in rows[1:5]}


def test_mark_range_out_of_bounds_is_ignored(pane):
    pane.mark_range(99)
    assert pane.marked == set()


def test_mark_all_and_invert(pane):
    pane.mark_all()
    assert len(pane.marked) == len(pane.items)

    pane.invert_marks()
    assert pane.marked == set()

    rows = pane.items
    pane.marked = {rows[0].path}
    pane.invert_marks()
    assert pane.marked == {r.path for r in rows[1:]}


def test_marks_only_cover_visible_rows(pane):
    """Mark All while a filter is on marks what you can see, not the folder."""
    pane.filter_text = "file"
    pane.refilter()
    pane.mark_all()
    assert len(pane.marked) == 2


def test_select_all_and_invert_selection(pane):
    pane.select_all()
    assert len(pane.selection) == len(pane.items)

    pane.invert_selection()
    assert pane.selection == set()

    rows = pane.items
    pane.select_paths({rows[0].path})
    pane.invert_selection()
    assert pane.selection == {r.path for r in rows[1:]}


def test_selected_and_marked_sizes_ignore_folders(pane):
    by_name = {i.name: i for i in pane.items}
    pane.select_paths({by_name["file2.txt"].path, by_name["alpha"].path})
    assert pane.selected_size == 200  # the folder contributes nothing

    pane.marked = {by_name["file10.txt"].path}
    pane._marks_updated()
    assert pane.marked_size == 10


# --- reload ---------------------------------------------------------------

def test_reload_picks_up_new_files(pane, tree):
    (tree / "new.txt").write_text("n")
    pane.reload()
    assert "new.txt" in names(pane)


def test_reload_drops_marks_and_cursor_for_vanished_files(pane, tree):
    by_name = {i.name: i for i in pane.items}
    pane.select_paths({by_name["file2.txt"].path, by_name["Beta.md"].path})
    pane.marked = {by_name["file2.txt"].path}
    pane._marks_updated()

    os.unlink(tree / "file2.txt")
    pane.reload()

    assert pane.marked == set()
    assert {i.name for i in pane.selected_items} == {"Beta.md"}  # survivor kept


def test_unreadable_folder_reports_rather_than_crashing(tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "secret.txt").write_text("s")
    os.chmod(locked, 0o000)
    try:
        pane = PaneModel(str(locked))
        assert pane.load_error is not None
        assert pane.items == []
    finally:
        os.chmod(locked, 0o755)


# --- navigation -----------------------------------------------------------

def test_navigate_into_a_folder_and_back_up(pane, tree):
    pane.navigate(str(tree / "alpha"))
    assert pane.location == PaneLocation.for_folder(str(tree / "alpha"))

    pane.go_up()
    assert pane.location == PaneLocation.for_folder(str(tree))
    # Going up leaves the cursor on the folder you came out of.
    assert {i.name for i in pane.selected_items} == {"alpha"}


def test_navigate_refuses_a_file_or_a_missing_path(pane, tree):
    before = pane.location
    pane.navigate(str(tree / "file2.txt"))
    assert pane.location == before
    pane.navigate(str(tree / "nowhere"))
    assert pane.location == before


def test_navigation_clears_the_filter_and_marks(pane, tree):
    pane.filter_text = "file"
    pane.refilter()
    pane.mark_all()

    pane.navigate(str(tree / "alpha"))

    assert pane.filter_text == ""
    assert pane.marked == set()


def test_back_and_forward(pane, tree):
    start = pane.location
    pane.navigate(str(tree / "alpha"))
    assert pane.can_go_back and not pane.can_go_forward

    pane.go_back()
    assert pane.location == start
    assert pane.can_go_forward

    pane.go_forward()
    assert pane.location == PaneLocation.for_folder(str(tree / "alpha"))


def test_a_new_journey_clears_the_forward_stack(pane, tree):
    pane.navigate(str(tree / "alpha"))
    pane.go_back()
    assert pane.can_go_forward

    pane.navigate(str(tree / "zebra"))
    assert not pane.can_go_forward


def test_cannot_go_up_from_root():
    root = PaneModel("/")
    assert root.can_go_up is False
    root.go_up()
    assert root.location == PaneLocation.for_folder("/")


def test_crumbs_trace_the_path_from_the_root(pane, tree):
    labels = [c.label for c in pane.crumbs]
    assert labels[0] == "Filesystem"
    assert labels[-1] == os.path.basename(str(tree))
    assert all(c.is_archive is False for c in pane.crumbs)
    assert pane.crumbs[0].target == PaneLocation.for_folder("/")


# --- archives -------------------------------------------------------------

@pytest.fixture
def with_archive(tmp_path):
    source = tmp_path / "src"
    (source / "proj" / "src").mkdir(parents=True)
    (source / "proj" / "src" / "main.py").write_text("code\n")
    (source / "proj" / "notes.txt").write_text("notes\n")
    holder = tmp_path / "holder"
    holder.mkdir()
    subprocess.run(
        ["zip", "-qr", str(holder / "bundle.zip"), "proj"], cwd=source, check=True
    )
    (holder / "plain.txt").write_text("p")
    return holder


def test_entering_an_archive_lists_its_root(with_archive):
    pane = PaneModel(str(with_archive))
    archive = str(with_archive / "bundle.zip")

    pane.open({archive})

    assert pane.location == PaneLocation.for_archive(archive, "")
    assert pane.is_inside_archive is True
    assert pane.writable_directory is None  # read-only, and every write checks
    assert names(pane) == ["proj"]


def test_navigating_inside_an_archive(with_archive):
    pane = PaneModel(str(with_archive))
    archive = str(with_archive / "bundle.zip")
    pane.enter_archive(archive)

    pane.open({item.path for item in pane.items if item.name == "proj"})
    assert pane.location == PaneLocation.for_archive(archive, "proj")
    assert sorted(names(pane)) == ["notes.txt", "src"]

    pane.open({item.path for item in pane.items if item.name == "src"})
    assert names(pane) == ["main.py"]
    assert pane.items[0].is_virtual is True
    assert pane.items[0].archive_path == "proj/src/main.py"


def test_going_up_out_of_an_archive_lands_on_it_in_its_folder(with_archive):
    pane = PaneModel(str(with_archive))
    archive = str(with_archive / "bundle.zip")
    pane.go(PaneLocation.for_archive(archive, "proj/src"))

    pane.go_up()
    assert pane.location == PaneLocation.for_archive(archive, "proj")

    pane.go_up()
    assert pane.location == PaneLocation.for_archive(archive, "")

    pane.go_up()
    assert pane.location == PaneLocation.for_folder(str(with_archive))
    assert {i.name for i in pane.selected_items} == {"bundle.zip"}


def test_archive_crumbs_run_through_the_archive(with_archive):
    pane = PaneModel(str(with_archive))
    archive = str(with_archive / "bundle.zip")
    pane.go(PaneLocation.for_archive(archive, "proj/src"))

    crumbs = pane.crumbs
    labels = [c.label for c in crumbs]
    assert labels[0] == "Filesystem"
    assert labels[-3:] == ["bundle.zip", "proj", "src"]
    assert [c.is_archive for c in crumbs] == [False] * (len(crumbs) - 3) + [
        True, False, False,
    ]


def test_filtering_and_marking_work_inside_an_archive(with_archive):
    pane = PaneModel(str(with_archive))
    pane.go(PaneLocation.for_archive(str(with_archive / "bundle.zip"), "proj"))

    pane.filter_text = "notes"
    pane.refilter()
    assert names(pane) == ["notes.txt"]

    pane.mark_all()
    assert len(pane.marked) == 1
    assert [i.name for i in pane.operation_targets] == ["notes.txt"]


def test_folders_sort_first_inside_an_archive_too(with_archive):
    pane = PaneModel(str(with_archive))
    pane.go(PaneLocation.for_archive(str(with_archive / "bundle.zip"), "proj"))
    assert names(pane) == ["src", "notes.txt"]


def test_a_broken_archive_reports_an_error(tmp_path):
    (tmp_path / "broken.zip").write_text("not a zip")
    pane = PaneModel(str(tmp_path))
    pane.enter_archive(str(tmp_path / "broken.zip"))

    assert pane.load_error is not None
    assert pane.items == []


def test_location_title_and_enclosing_folder(with_archive):
    archive = str(with_archive / "bundle.zip")

    folder = PaneLocation.for_folder(str(with_archive))
    assert folder.title == "holder"
    assert folder.enclosing_folder == str(with_archive)

    root = PaneLocation.for_archive(archive, "")
    assert root.title == "bundle.zip"
    assert root.enclosing_folder == str(with_archive)

    inner = PaneLocation.for_archive(archive, "proj/src")
    assert inner.title == "src"
    assert inner.enclosing_folder == str(with_archive)


# --- the directory watcher ------------------------------------------------

def test_watcher_coalesces_a_burst_into_one_reload(tmp_path):
    pane = PaneModel(str(tmp_path))
    reloads = []
    original = pane.reload
    pane.reload = lambda: (reloads.append(1), original())[1]
    pane._start_watching()  # rebind the watcher to the patched reload

    loop = GLib.MainLoop()
    for index in range(8):
        (tmp_path / f"burst{index}.txt").write_text("x")

    GLib.timeout_add(700, lambda: (loop.quit(), GLib.SOURCE_REMOVE)[1])
    loop.run()

    assert len(reloads) == 1, f"expected one coalesced reload, got {len(reloads)}"
    assert len([n for n in names(pane) if n.startswith("burst")]) == 8


def test_watcher_is_not_attached_inside_an_archive(with_archive):
    pane = PaneModel(str(with_archive))
    pane.enter_archive(str(with_archive / "bundle.zip"))
    assert pane._watcher is None
