"""AppState: commands, refusals inside archives, undo. Headless.

Transfers are driven through a real GLib main loop, because `run()` puts the
work on a worker thread and marshals the completion back with idle_add — the
same path the app takes.
"""

import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import lin_commander  # noqa: F401  — pins the Gtk/Adw versions before first use

from gi.repository import GLib

from lin_commander.models import bookmarks as bookmark_stores
from lin_commander.models import paths, transfer
from lin_commander.models.pane import LEFT, RIGHT, PaneLocation
from lin_commander.models.state import (
    ARCHIVE_DESTINATION, ARCHIVE_NO_DELETE, ARCHIVE_NO_LINK, ARCHIVE_NO_NEW_FOLDER,
    ARCHIVE_NO_RENAME, ARCHIVE_SOURCE_MOVE, AppState, UndoableAction,
)


@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    """Never touch the real ~/.config while testing."""
    monkeypatch.setattr(
        paths, "config_dir", lambda: str(tmp_path / "config-under-test")
    )
    monkeypatch.setattr(
        bookmark_stores.paths, "config_dir", lambda: str(tmp_path / "config-under-test")
    )


@pytest.fixture
def no_real_trash(monkeypatch):
    """Trash is verified for real in test_transfer; here it just gets recorded,
    so these tests neither fill the desktop trash nor depend on the filesystem.
    """
    trashed = []

    def fake_trash(path):
        trashed.append(path)
        if os.path.isdir(path) and not os.path.islink(path):
            import shutil
            shutil.rmtree(path)
        else:
            os.unlink(path)

    monkeypatch.setattr(transfer, "trash", fake_trash)
    return trashed


@pytest.fixture
def workspace(tmp_path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    (left / "one.txt").write_text("one")
    (left / "two.txt").write_text("two")
    (left / "folder").mkdir()
    (left / "folder" / "nested.txt").write_text("nested")
    return left, right


@pytest.fixture
def state(workspace):
    left, right = workspace
    return AppState(str(left), str(right))


def pump(state, timeout_ms=10000):
    """Runs the main loop until the transfer finishes."""
    loop = GLib.MainLoop()
    finished = {"done": False}

    def check():
        if not state.transfer.is_running and finished["done"]:
            loop.quit()
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    # A transfer is asynchronous; give it a tick to start before watching.
    GLib.timeout_add(20, lambda: (finished.update(done=True), GLib.SOURCE_REMOVE)[1])
    GLib.timeout_add(20, check)
    GLib.timeout_add(timeout_ms, lambda: (loop.quit(), GLib.SOURCE_REMOVE)[1])
    loop.run()


def collect_errors(state):
    seen = []
    state.connect("errors", lambda _s, errors: seen.extend(errors))
    return seen


def names(pane):
    return {item.name for item in pane.items}


# --- panes ----------------------------------------------------------------

def test_starts_on_the_left(state):
    assert state.active_side == LEFT
    assert state.active is state.left
    assert state.inactive is state.right


def test_toggle_active_side(state):
    state.toggle_active_side()
    assert state.active_side == RIGHT
    assert state.active is state.right


def test_swap_panes_carries_the_whole_location(state, workspace):
    left, right = workspace
    state.swap_panes()
    assert state.left.location == PaneLocation.for_folder(str(right))
    assert state.right.location == PaneLocation.for_folder(str(left))


def test_swap_panes_keeps_an_archive_open(state, tmp_path, workspace):
    left, _ = workspace
    subprocess.run(["zip", "-qr", str(left / "b.zip"), "one.txt"], cwd=left, check=True)
    state.left.enter_archive(str(left / "b.zip"))

    state.swap_panes()

    assert state.right.is_inside_archive is True
    assert state.right.location.archive == str(left / "b.zip")


def test_sync_other_pane_to_active(state, workspace):
    left, _ = workspace
    state.sync_other_pane_to_active()
    assert state.right.location == PaneLocation.for_folder(str(left))


# --- operands: the marks-over-cursor rule ---------------------------------

def test_operands_follow_the_active_pane(state):
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})
    assert [i.name for i in state.operands] == ["one.txt"]

    state.toggle_active_side()
    assert state.operands == []  # nothing selected in the right pane


def test_operands_prefer_marks(state):
    by_name = {i.name: i for i in state.left.items}
    state.left.select_paths({by_name["one.txt"].path})
    state.left.marked = {by_name["two.txt"].path}
    state.left._marks_updated()

    assert [i.name for i in state.operands] == ["two.txt"]


# --- copy / move ----------------------------------------------------------

def test_copy_to_other_pane(state, workspace):
    left, right = workspace
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})

    state.copy_to_other_pane()
    pump(state)

    assert (right / "one.txt").read_text() == "one"
    assert (left / "one.txt").exists()
    assert state.can_undo and state.undo_label == "Copy"


def test_move_to_other_pane(state, workspace):
    left, right = workspace
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})

    state.move_to_other_pane()
    pump(state)

    assert (right / "one.txt").read_text() == "one"
    assert not (left / "one.txt").exists()
    assert state.undo_label == "Move"


def test_copy_acts_on_marks_when_there_are_any(state, workspace):
    left, right = workspace
    by_name = {i.name: i for i in state.left.items}
    state.left.select_paths({by_name["one.txt"].path})
    state.left.marked = {by_name["two.txt"].path, by_name["folder"].path}
    state.left._marks_updated()

    state.copy_to_other_pane()
    pump(state)

    assert (right / "two.txt").exists()
    assert (right / "folder" / "nested.txt").exists()
    assert not (right / "one.txt").exists()  # the cursor was ignored
    assert state.undo_label == "Copy of 2 Items"


def test_copy_with_nothing_selected_does_nothing(state, workspace):
    _, right = workspace
    state.copy_to_other_pane()
    pump(state)
    assert list(right.iterdir()) == []


def test_both_panes_reload_after_a_transfer(state, workspace):
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})
    state.move_to_other_pane()
    pump(state)

    assert "one.txt" not in names(state.left)
    assert "one.txt" in names(state.right)


# --- archive refusals -----------------------------------------------------

@pytest.fixture
def archived(state, workspace):
    left, _ = workspace
    subprocess.run(
        ["zip", "-qr", str(left / "bundle.zip"), "one.txt", "folder"],
        cwd=left, check=True,
    )
    state.left.reload()
    state.left.enter_archive(str(left / "bundle.zip"))
    return state


def test_moving_out_of_an_archive_is_refused(archived):
    errors = collect_errors(archived)
    archived.left.mark_all()

    archived.move_to_other_pane()

    assert errors == [ARCHIVE_SOURCE_MOVE]


def test_copying_into_an_archive_is_refused(state, workspace):
    left, _ = workspace
    subprocess.run(["zip", "-qr", str(left / "b.zip"), "one.txt"], cwd=left, check=True)
    state.right.reload()
    # Put the *destination* pane inside an archive.
    state.right.navigate(str(left))
    state.right.enter_archive(str(left / "b.zip"))
    errors = collect_errors(state)

    state.left.select_paths({i.path for i in state.left.items if i.name == "two.txt"})
    state.copy_to_other_pane()

    assert errors == [ARCHIVE_DESTINATION]


def test_deleting_inside_an_archive_is_refused(archived):
    errors = collect_errors(archived)
    archived.left.mark_all()
    archived.request_trash()
    assert errors == [ARCHIVE_NO_DELETE]


def test_renaming_inside_an_archive_is_refused(archived):
    errors = collect_errors(archived)
    archived.left.select_all()
    archived.request_rename()
    assert errors == [ARCHIVE_NO_RENAME]


def test_new_folder_inside_an_archive_is_refused(archived):
    errors = collect_errors(archived)
    archived.request_new_folder()
    assert errors == [ARCHIVE_NO_NEW_FOLDER]


def test_linking_a_folder_inside_an_archive_is_refused(archived):
    errors = collect_errors(archived)
    archived.link_active_directory()
    assert errors == [ARCHIVE_NO_LINK]
    assert archived.links.items == []


def test_copying_out_of_an_archive_is_allowed(archived, workspace):
    _, right = workspace
    archived.left.mark_all()

    archived.copy_to_other_pane()
    pump(archived)

    assert (right / "one.txt").read_text() == "one"
    assert (right / "folder" / "nested.txt").read_text() == "nested"


def test_copying_out_from_a_subfolder_strips_the_path(archived, workspace):
    """Copying "folder/nested.txt" while inside "folder" lands it bare."""
    _, right = workspace
    archived.left.go(
        PaneLocation.for_archive(archived.left.location.archive, "folder")
    )
    archived.left.mark_all()

    archived.copy_to_other_pane()
    pump(archived)

    assert (right / "nested.txt").read_text() == "nested"
    assert not (right / "folder").exists()


# --- extract --------------------------------------------------------------

def test_extract_to_other_pane(state, workspace):
    left, right = workspace
    subprocess.run(
        ["zip", "-qr", str(left / "bundle.zip"), "one.txt"], cwd=left, check=True
    )
    state.left.reload()
    state.left.select_paths(
        {i.path for i in state.left.items if i.name == "bundle.zip"}
    )
    assert state.can_extract is True

    state.extract_to_other_pane()
    pump(state)

    assert (right / "bundle" / "one.txt").read_text() == "one"
    assert state.undo_label == "Copy"  # undo removes what extraction created


def test_can_extract_is_false_without_an_archive(state):
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})
    assert state.can_extract is False
    assert state.archive_to_peek is None


def test_archive_to_peek_needs_exactly_one(state, workspace):
    left, _ = workspace
    for name in ("a.zip", "b.zip"):
        subprocess.run(["zip", "-qr", str(left / name), "one.txt"], cwd=left, check=True)
    state.left.reload()

    state.left.select_paths({i.path for i in state.left.items if i.name == "a.zip"})
    assert state.archive_to_peek is not None

    state.left.mark_all()
    assert state.archive_to_peek is None  # two archives marked, so no peek
    assert state.can_extract is True


# --- trash / rename / new folder ------------------------------------------

def test_trash_goes_through_the_confirmation(state, workspace, no_real_trash):
    left, _ = workspace
    asked = {}
    state.ask_trash = lambda items, confirm: (
        asked.update(items=[i.name for i in items]), confirm(items)
    )
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})

    state.request_trash()

    assert asked["items"] == ["one.txt"]
    assert no_real_trash == [str(left / "one.txt")]
    assert not (left / "one.txt").exists()


def test_trash_declined_leaves_everything(state, workspace, no_real_trash):
    left, _ = workspace
    state.ask_trash = lambda items, confirm: None  # user hit Cancel
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})

    state.request_trash()

    assert no_real_trash == []
    assert (left / "one.txt").exists()


def test_rename(state, workspace):
    left, _ = workspace
    state.ask_rename = lambda item, confirm: confirm(item, "renamed.txt")
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})

    state.request_rename()

    assert (left / "renamed.txt").read_text() == "one"
    assert not (left / "one.txt").exists()
    assert state.undo_label == "Rename"
    assert {i.name for i in state.left.selected_items} == {"renamed.txt"}


@pytest.mark.parametrize("bad", ["", "   ", "with/slash", "one.txt"])
def test_rename_rejects_bad_names(state, workspace, bad):
    left, _ = workspace
    state.ask_rename = lambda item, confirm: confirm(item, bad)
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})

    state.request_rename()

    assert (left / "one.txt").exists()
    assert state.can_undo is False


def test_rename_onto_an_existing_name_reports(state, workspace):
    errors = collect_errors(state)
    state.ask_rename = lambda item, confirm: confirm(item, "two.txt")
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})

    state.request_rename()

    assert len(errors) == 1 and "Rename failed" in errors[0]


def test_new_folder(state, workspace):
    left, _ = workspace
    state.ask_new_folder = lambda where, confirm: confirm("Fresh Folder")

    state.request_new_folder()

    assert (left / "Fresh Folder").is_dir()
    assert {i.name for i in state.left.selected_items} == {"Fresh Folder"}


def test_new_folder_that_already_exists_reports(state, workspace):
    errors = collect_errors(state)
    state.ask_new_folder = lambda where, confirm: confirm("folder")

    state.request_new_folder()

    assert len(errors) == 1 and "Could not create folder" in errors[0]


# --- drag and drop --------------------------------------------------------

def test_drop_moves_into_the_receiving_pane(state, workspace):
    left, right = workspace
    assert state.handle_drop([str(left / "one.txt")], RIGHT) is True
    pump(state)

    assert (right / "one.txt").exists()
    assert not (left / "one.txt").exists()


def test_dropping_a_file_already_there_is_a_no_op(state, workspace):
    left, _ = workspace
    assert state.handle_drop([str(left / "one.txt")], LEFT) is False


def test_dragging_one_row_of_a_selection_drags_them_all(state, workspace):
    left, right = workspace
    by_name = {i.name: i for i in state.left.items}
    state.left.select_paths({by_name["one.txt"].path, by_name["two.txt"].path})

    state.handle_drop([str(left / "one.txt")], RIGHT)
    pump(state)

    assert (right / "one.txt").exists()
    assert (right / "two.txt").exists()


# --- undo -----------------------------------------------------------------

def test_undo_a_move_puts_it_back(state, workspace):
    left, right = workspace
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})
    state.move_to_other_pane()
    pump(state)

    state.undo_last()

    assert (left / "one.txt").read_text() == "one"
    assert not (right / "one.txt").exists()
    assert state.can_undo is False


def test_undo_a_copy_trashes_what_it_made(state, workspace, no_real_trash):
    left, right = workspace
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})
    state.copy_to_other_pane()
    pump(state)

    state.undo_last()

    assert no_real_trash == [str(right / "one.txt")]
    assert (left / "one.txt").exists()  # the original is untouched


def test_undo_a_rename(state, workspace):
    left, _ = workspace
    state.ask_rename = lambda item, confirm: confirm(item, "renamed.txt")
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})
    state.request_rename()

    state.undo_last()

    assert (left / "one.txt").read_text() == "one"
    assert not (left / "renamed.txt").exists()


def test_undo_an_extract_removes_the_folder(state, workspace, no_real_trash):
    left, right = workspace
    subprocess.run(
        ["zip", "-qr", str(left / "bundle.zip"), "one.txt"], cwd=left, check=True
    )
    state.left.reload()
    state.left.select_paths(
        {i.path for i in state.left.items if i.name == "bundle.zip"}
    )
    state.extract_to_other_pane()
    pump(state)

    state.undo_last()

    assert no_real_trash == [str(right / "bundle")]
    assert not (right / "bundle").exists()


def test_undo_refuses_to_clobber_something_new(state, workspace):
    left, right = workspace
    errors = collect_errors(state)
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})
    state.move_to_other_pane()
    pump(state)

    (left / "one.txt").write_text("something else entirely")
    state.undo_last()

    assert errors == ["one.txt: something else is already at the original location"]
    assert (left / "one.txt").read_text() == "something else entirely"
    assert (right / "one.txt").exists()  # left where it was


def test_undo_reports_a_file_that_moved_on(state, workspace):
    left, right = workspace
    errors = collect_errors(state)
    state.left.select_paths({i.path for i in state.left.items if i.name == "one.txt"})
    state.move_to_other_pane()
    pump(state)

    os.unlink(right / "one.txt")
    state.undo_last()

    assert errors == ["one.txt: not where it was left, so it was not put back"]


def test_undo_stack_is_capped_at_twenty(state):
    for index in range(25):
        state._push(UndoableAction(UndoableAction.COPY, created=[f"/x/{index}"]))
    assert len(state.undo_stack) == 20
    # The oldest fell off the bottom, the newest is on top.
    assert state.undo_stack[0].created == ["/x/5"]
    assert state.undo_stack[-1].created == ["/x/24"]


def test_undo_with_an_empty_stack_is_harmless(state):
    state.undo_last()
    assert state.can_undo is False


def test_undo_labels():
    assert UndoableAction(UndoableAction.MOVE, pairs=[1]).label == "Move"
    assert UndoableAction(UndoableAction.MOVE, pairs=[1, 2]).label == "Move of 2 Items"
    assert UndoableAction(UndoableAction.COPY, created=["a"]).label == "Copy"
    assert UndoableAction(UndoableAction.COPY, created=["a", "b"]).label == "Copy of 2 Items"
    assert UndoableAction(UndoableAction.RENAME).label == "Rename"


# --- bookmarks, links, hidden files ---------------------------------------

def test_bookmark_and_link_the_active_folder(state, workspace):
    left, _ = workspace
    state.bookmark_active_directory()
    state.link_active_directory()

    assert any(b.path == str(left) for b in state.bookmarks.items)
    assert [b.path for b in state.links.items] == [str(left)]


def test_toggle_hidden_applies_to_both_panes(state, workspace):
    left, right = workspace
    (left / ".secret").write_text("s")
    (right / ".secret").write_text("s")
    state.refresh_both()

    assert ".secret" not in names(state.left)

    state.toggle_hidden()
    assert ".secret" in names(state.left)
    assert ".secret" in names(state.right)
    assert state.right.show_hidden is True

    state.toggle_hidden()
    assert ".secret" not in names(state.right)


# --- clipboard ------------------------------------------------------------

def test_copy_names_and_paths(state, workspace, monkeypatch):
    left, _ = workspace
    from lin_commander.models import shell

    captured = []
    monkeypatch.setattr(shell, "set_clipboard", captured.append)

    by_name = {i.name: i for i in state.left.items}
    state.left.select_paths({by_name["one.txt"].path, by_name["two.txt"].path})

    state.copy_selected_names()
    assert sorted(captured[-1].split("\n")) == ["one.txt", "two.txt"]

    state.copy_selected_full_paths()
    assert sorted(captured[-1].split("\n")) == [
        str(left / "one.txt"), str(left / "two.txt")
    ]


def test_copy_falls_back_to_the_folder_when_nothing_is_selected(state, workspace, monkeypatch):
    left, _ = workspace
    from lin_commander.models import shell

    captured = []
    monkeypatch.setattr(shell, "set_clipboard", captured.append)

    state.copy_selected_names()
    assert captured[-1] == "left"

    state.copy_selected_full_paths()
    assert captured[-1] == str(left)
