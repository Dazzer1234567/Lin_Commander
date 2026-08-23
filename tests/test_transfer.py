"""Copy / move / trash / extract, run synchronously on the main thread.

`_ask_about_conflict` calls the handler directly when it is already on the main
thread, so these drive the real `_execute` loop with a scripted resolver — no
GTK main loop, no widgets.
"""

import os
import subprocess
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gi.repository import GLib

from lin_commander.models import transfer
from lin_commander.models.transfer import (
    CANCEL, COPY, KEEP_BOTH, MOVE, OVERWRITE, SKIP, TransferController,
)


@pytest.fixture
def controller():
    return TransferController()


def resolver(*answers):
    """A conflict handler that replies with the given answers in order, then
    repeats the last one. Each answer is (decision, apply_to_all).
    """
    calls = []

    def handler(source, target, respond):
        index = min(len(calls), len(answers) - 1)
        calls.append((source, target))
        respond(*answers[index])

    handler.calls = calls
    return handler


def run(controller, kind, sources, destination):
    """Drives _execute directly: same code path the worker thread takes."""
    return controller._execute(kind, sources, destination)


# --- the happy paths ------------------------------------------------------

def test_copy_file(controller, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "f.txt").write_text("hello")

    outcome = run(controller, COPY, [str(src / "f.txt")], str(dst))

    assert outcome.errors == []
    assert outcome.created_copies == [str(dst / "f.txt")]
    assert (dst / "f.txt").read_text() == "hello"
    assert (src / "f.txt").exists()  # copy leaves the original


def test_move_file(controller, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "f.txt").write_text("hello")

    outcome = run(controller, MOVE, [str(src / "f.txt")], str(dst))

    assert outcome.errors == []
    assert [(p.source, p.target) for p in outcome.moved_pairs] == [
        (str(src / "f.txt"), str(dst / "f.txt"))
    ]
    assert not (src / "f.txt").exists()
    assert (dst / "f.txt").read_text() == "hello"


def test_copy_directory_recursively(controller, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    (src / "tree" / "deep").mkdir(parents=True)
    dst.mkdir()
    (src / "tree" / "one.txt").write_text("1")
    (src / "tree" / "deep" / "two.txt").write_text("2")

    outcome = run(controller, COPY, [str(src / "tree")], str(dst))

    assert outcome.errors == []
    assert (dst / "tree" / "one.txt").read_text() == "1"
    assert (dst / "tree" / "deep" / "two.txt").read_text() == "2"


def test_copy_preserves_symlinks_as_links(controller, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "real.txt").write_text("r")
    os.symlink("real.txt", src / "link.txt")

    run(controller, COPY, [str(src / "link.txt")], str(dst))

    assert os.path.islink(dst / "link.txt")
    assert os.readlink(dst / "link.txt") == "real.txt"


def test_copy_several_items_reports_each(controller, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    for name in ("one", "two", "three"):
        (src / name).write_text(name)

    outcome = run(controller, COPY, [str(src / n) for n in ("one", "two", "three")], str(dst))

    assert len(outcome.created_copies) == 3
    assert outcome.errors == []


def test_empty_source_list_is_a_no_op(controller, tmp_path):
    outcome = run(controller, COPY, [], str(tmp_path))
    assert outcome.created_copies == [] and outcome.errors == []


# --- conflicts (Transfer.swift:91-118) ------------------------------------

def test_conflict_skip_leaves_the_existing_file(controller, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "f.txt").write_text("new")
    (dst / "f.txt").write_text("old")

    controller.conflict_handler = resolver((SKIP, False))
    outcome = run(controller, COPY, [str(src / "f.txt")], str(dst))

    assert (dst / "f.txt").read_text() == "old"
    assert outcome.created_copies == []


def test_conflict_keep_both_makes_a_numbered_copy(controller, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "report.pdf").write_text("new")
    (dst / "report.pdf").write_text("old")

    controller.conflict_handler = resolver((KEEP_BOTH, False))
    outcome = run(controller, COPY, [str(src / "report.pdf")], str(dst))

    assert (dst / "report.pdf").read_text() == "old"
    assert (dst / "report 2.pdf").read_text() == "new"
    assert outcome.created_copies == [str(dst / "report 2.pdf")]


def test_conflict_overwrite_trashes_rather_than_deletes(controller, tmp_path, monkeypatch):
    """Replacing a file must stay recoverable (Transfer.swift:110-112)."""
    trashed = []
    monkeypatch.setattr(transfer, "trash", lambda path: trashed.append(path))

    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "f.txt").write_text("new")
    (dst / "f.txt").write_text("old")

    controller.conflict_handler = resolver((OVERWRITE, False))
    outcome = run(controller, COPY, [str(src / "f.txt")], str(dst))

    assert trashed == [str(dst / "f.txt")]
    assert outcome.errors == []


def test_conflict_overwrite_reports_a_failed_trash_and_skips(controller, tmp_path, monkeypatch):
    def failing_trash(path):
        raise GLib.Error("no trash on this filesystem")

    monkeypatch.setattr(transfer, "trash", failing_trash)

    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "f.txt").write_text("new")
    (dst / "f.txt").write_text("old")

    controller.conflict_handler = resolver((OVERWRITE, False))
    outcome = run(controller, COPY, [str(src / "f.txt")], str(dst))

    assert len(outcome.errors) == 1 and "f.txt" in outcome.errors[0]
    assert (dst / "f.txt").read_text() == "old"  # untouched
    assert outcome.created_copies == []


def test_conflict_cancel_stops_the_rest_of_the_run(controller, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    for name in ("one.txt", "two.txt", "three.txt"):
        (src / name).write_text("new")
    (dst / "one.txt").write_text("old")

    controller.conflict_handler = resolver((CANCEL, False))
    outcome = run(
        controller, COPY,
        [str(src / n) for n in ("one.txt", "two.txt", "three.txt")], str(dst),
    )

    assert outcome.created_copies == []
    assert not (dst / "two.txt").exists()
    assert not (dst / "three.txt").exists()


def test_apply_to_all_stops_asking(controller, tmp_path):
    """The blanket decision is taken once and reused (Transfer.swift:93-97)."""
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    for name in ("one.txt", "two.txt", "three.txt"):
        (src / name).write_text("new")
        (dst / name).write_text("old")

    handler = resolver((SKIP, True))
    controller.conflict_handler = handler
    outcome = run(
        controller, COPY,
        [str(src / n) for n in ("one.txt", "two.txt", "three.txt")], str(dst),
    )

    assert len(handler.calls) == 1  # asked once, applied three times
    assert outcome.created_copies == []
    assert all((dst / n).read_text() == "old" for n in ("one.txt", "two.txt", "three.txt"))


def test_without_apply_to_all_each_conflict_is_asked(controller, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    for name in ("one.txt", "two.txt"):
        (src / name).write_text("new")
        (dst / name).write_text("old")

    handler = resolver((SKIP, False))
    controller.conflict_handler = handler
    run(controller, COPY, [str(src / n) for n in ("one.txt", "two.txt")], str(dst))

    assert len(handler.calls) == 2


def test_no_handler_skips_rather_than_hanging(controller, tmp_path):
    """A conflict with nothing wired up must not park the worker forever."""
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "f.txt").write_text("new")
    (dst / "f.txt").write_text("old")

    outcome = run(controller, COPY, [str(src / "f.txt")], str(dst))
    assert outcome.created_copies == []
    assert (dst / "f.txt").read_text() == "old"


# --- copying into the same folder (Transfer.swift:87-90) ------------------

def test_copy_into_own_folder_makes_a_numbered_duplicate_without_asking(controller, tmp_path):
    (tmp_path / "report.pdf").write_text("x")
    handler = resolver((SKIP, False))
    controller.conflict_handler = handler

    outcome = run(controller, COPY, [str(tmp_path / "report.pdf")], str(tmp_path))

    assert handler.calls == []  # silent, no dialog
    assert (tmp_path / "report 2.pdf").read_text() == "x"
    assert outcome.created_copies == [str(tmp_path / "report 2.pdf")]


def test_move_into_own_folder_is_a_no_op(controller, tmp_path):
    (tmp_path / "report.pdf").write_text("x")
    outcome = run(controller, MOVE, [str(tmp_path / "report.pdf")], str(tmp_path))

    assert outcome.moved_pairs == [] and outcome.errors == []
    assert (tmp_path / "report.pdf").read_text() == "x"
    assert not (tmp_path / "report 2.pdf").exists()


# --- guards ---------------------------------------------------------------

@pytest.mark.parametrize("kind", [COPY, MOVE])
def test_folder_into_itself_is_refused(controller, tmp_path, kind):
    outer = tmp_path / "outer"
    inner = outer / "inner"
    inner.mkdir(parents=True)
    (outer / "f.txt").write_text("x")

    outcome = run(controller, kind, [str(outer)], str(inner))

    assert len(outcome.errors) == 1
    assert "into itself" in outcome.errors[0]
    assert not (inner / "outer").exists()


def test_missing_source_reports_an_error_and_continues(controller, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "real.txt").write_text("r")

    outcome = run(
        controller, COPY, [str(src / "gone.txt"), str(src / "real.txt")], str(dst)
    )

    assert len(outcome.errors) == 1 and "gone.txt" in outcome.errors[0]
    assert outcome.created_copies == [str(dst / "real.txt")]  # the run went on


# --- cancellation ---------------------------------------------------------

def test_cancel_before_the_run_copies_nothing(controller, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "f.txt").write_text("x")

    controller._cancelled.set()
    outcome = run(controller, COPY, [str(src / "f.txt")], str(dst))

    assert outcome.created_copies == []
    assert not (dst / "f.txt").exists()


def test_cancel_midway_leaves_no_half_written_file(controller, tmp_path):
    """The chunk loop checks between reads, so a big file aborts partway."""
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "big.bin").write_bytes(b"z" * (5 << 20))  # 5 MiB, several chunks

    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(transfer.Cancelled):
        transfer._copy_tree(str(src / "big.bin"), str(dst / "big.bin"), cancelled)

    transfer._discard(str(dst / "big.bin"))
    assert not (dst / "big.bin").exists()


def test_cancel_during_a_run_discards_the_partial_target(controller, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "big.bin").write_bytes(b"z" * (3 << 20))

    original = transfer._copy_tree

    def cancel_partway(source, target, cancelled):
        cancelled.set()  # as if Cancel were clicked the instant copying started
        return original(source, target, cancelled)

    transfer._copy_tree = cancel_partway
    try:
        outcome = run(controller, COPY, [str(src / "big.bin")], str(dst))
    finally:
        transfer._copy_tree = original

    assert outcome.created_copies == []
    assert not (dst / "big.bin").exists()


def test_cancel_releases_a_waiting_conflict_dialog(controller):
    """cancel() must resolve a pending dialog or the worker parks forever
    (Transfer.swift:53-56).

    Runs the real cross-thread path: the worker blocks on the event while a GLib
    main loop spins, which is exactly the arrangement in the running app.
    """
    loop = GLib.MainLoop()
    captured = {}

    def handler(source, target, respond):
        captured["asked"] = True
        # As if Cancel were clicked on the transfer bar instead of the dialog
        # being answered.
        GLib.timeout_add(10, lambda: (controller.cancel(), GLib.SOURCE_REMOVE)[1])

    controller.conflict_handler = handler

    def ask():
        captured["result"] = controller._ask_about_conflict("/a", "/b")
        GLib.idle_add(loop.quit)

    worker = threading.Thread(target=ask, daemon=True)
    worker.start()
    GLib.timeout_add_seconds(5, lambda: (loop.quit(), GLib.SOURCE_REMOVE)[1])
    loop.run()

    worker.join(timeout=2)
    assert captured.get("asked"), "the dialog was never posted to the main loop"
    assert not worker.is_alive(), "the worker never woke up"
    assert captured["result"] == (CANCEL, True)


def test_a_full_run_works_from_a_worker_thread(controller, tmp_path):
    """End-to-end through run(): worker thread, idle_add progress, a conflict
    answered from the main loop, and on_done marshalled back.
    """
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "one.txt").write_text("new")
    (src / "two.txt").write_text("new")
    (dst / "one.txt").write_text("old")

    loop = GLib.MainLoop()
    captured = {}

    def handler(source, target, respond):
        captured["asked_on_main"] = (
            threading.current_thread() is threading.main_thread()
        )
        respond(KEEP_BOTH, False)

    controller.conflict_handler = handler

    def done(outcome):
        captured["outcome"] = outcome
        captured["done_on_main"] = threading.current_thread() is threading.main_thread()
        loop.quit()

    controller.run(COPY, [str(src / "one.txt"), str(src / "two.txt")], str(dst), done)
    GLib.timeout_add_seconds(10, lambda: (loop.quit(), GLib.SOURCE_REMOVE)[1])
    loop.run()

    outcome = captured["outcome"]
    assert outcome.errors == []
    assert captured["asked_on_main"] is True, "the dialog must run on the main thread"
    assert captured["done_on_main"] is True
    assert (dst / "one.txt").read_text() == "old"
    assert (dst / "one 2.txt").read_text() == "new"
    assert (dst / "two.txt").read_text() == "new"
    assert controller.progress is None  # cleared when the run finished
    assert controller.is_running is False


# --- trash ----------------------------------------------------------------

@pytest.fixture
def home_tmp():
    """A scratch directory on the *home* filesystem.

    pytest's tmp_path lives on /tmp, which is tmpfs here, and GIO refuses to
    trash from system-internal mounts ("Trashing on system internal mounts is
    not supported"). Trash has to be tested where trash actually applies.
    """
    import shutil as _shutil
    import tempfile

    directory = tempfile.mkdtemp(prefix=".lin-commander-test-", dir=GLib.get_home_dir())
    try:
        yield directory
    finally:
        _shutil.rmtree(directory, ignore_errors=True)


def test_trash_moves_a_real_file_to_the_xdg_trash(home_tmp):
    """Gio.File.trash is the direct counterpart of FileManager.trashItem, and
    the whole delete design rests on it: nothing is ever unlinked.
    """
    victim = os.path.join(home_tmp, "delete-me-lin-commander-test.txt")
    with open(victim, "w") as handle:
        handle.write("bye")

    trash_root = os.path.join(GLib.get_user_data_dir(), "Trash")
    landed = os.path.join(trash_root, "files", os.path.basename(victim))
    info = os.path.join(trash_root, "info", os.path.basename(victim) + ".trashinfo")
    assert not os.path.exists(landed), "stale test file already in the trash"

    transfer.trash(victim)

    assert not os.path.exists(victim)
    assert os.path.exists(landed), "file did not reach the trash"
    # The .trashinfo record is what makes "Restore" work in the desktop's
    # trash browser, so its absence would be a silent half-delete.
    assert os.path.exists(info)
    with open(info) as handle:
        assert home_tmp in handle.read()

    os.unlink(landed)
    os.unlink(info)


def test_trash_on_tmpfs_reports_rather_than_unlinking(tmp_path):
    """GIO refuses to trash from system-internal mounts. The Mac original fails
    the same way on some volumes, and the contract is that the user is told —
    never that the file is quietly destroyed instead.
    """
    victim = tmp_path / "on-tmpfs.txt"
    victim.write_text("x")

    if os.statvfs(tmp_path).f_blocks and _same_device(str(tmp_path), GLib.get_home_dir()):
        pytest.skip("tmp_path is on the home filesystem here, so trashing works")

    with pytest.raises(GLib.Error):
        transfer.trash(str(victim))
    assert victim.exists(), "the file must survive a failed trash"


def _same_device(a: str, b: str) -> bool:
    return os.stat(a).st_dev == os.stat(b).st_dev


def test_trash_raises_for_a_missing_file(tmp_path):
    with pytest.raises(GLib.Error):
        transfer.trash(str(tmp_path / "never-existed"))


# --- extract --------------------------------------------------------------

@pytest.fixture
def zip_archive(tmp_path_factory):
    source = tmp_path_factory.mktemp("z")
    (source / "proj").mkdir()
    (source / "proj" / "main.py").write_text("code\n")
    out = tmp_path_factory.mktemp("out") / "bundle.zip"
    subprocess.run(["zip", "-qr", str(out), "proj"], cwd=source, check=True)
    return str(out)


def test_extract_puts_each_archive_in_its_own_folder(controller, zip_archive, tmp_path):
    outcome = controller._execute_extract([zip_archive], str(tmp_path))

    assert outcome.errors == []
    assert outcome.created_copies == [str(tmp_path / "bundle")]
    assert (tmp_path / "bundle" / "proj" / "main.py").read_text() == "code\n"


def test_extracting_twice_makes_a_numbered_folder(controller, zip_archive, tmp_path):
    """README does not mention it, but the code applies uniqueURL."""
    controller._execute_extract([zip_archive], str(tmp_path))
    outcome = controller._execute_extract([zip_archive], str(tmp_path))

    assert outcome.created_copies == [str(tmp_path / "bundle 2")]
    assert (tmp_path / "bundle 2" / "proj" / "main.py").exists()


def test_extract_reports_a_bad_archive_and_leaves_no_debris(controller, tmp_path):
    junk = tmp_path / "broken.zip"
    junk.write_text("not a zip")

    outcome = controller._execute_extract([str(junk)], str(tmp_path))

    assert len(outcome.errors) == 1 and "broken.zip" in outcome.errors[0]
    assert outcome.created_copies == []
    assert not (tmp_path / "broken").exists()


def test_copy_out_of_an_archive_goes_through_the_normal_copy_path(
    controller, zip_archive, tmp_path
):
    destination = tmp_path / "dest"
    destination.mkdir()

    outcome = controller._execute_copy_out(
        ["proj/main.py"], zip_archive, 1, str(destination)
    )

    assert outcome.errors == []
    assert (destination / "main.py").read_text() == "code\n"
    assert outcome.created_copies == [str(destination / "main.py")]


def test_copy_out_conflicts_like_any_other_copy(controller, zip_archive, tmp_path):
    destination = tmp_path / "dest"
    destination.mkdir()
    (destination / "main.py").write_text("mine\n")

    controller.conflict_handler = resolver((KEEP_BOTH, False))
    controller._execute_copy_out(["proj/main.py"], zip_archive, 1, str(destination))

    assert (destination / "main.py").read_text() == "mine\n"
    assert (destination / "main 2.py").read_text() == "code\n"


def test_copy_out_cleans_up_its_staging_folder(controller, zip_archive, tmp_path):
    from lin_commander.models import paths as path_helpers

    destination = tmp_path / "dest"
    destination.mkdir()
    controller._execute_copy_out(["proj/main.py"], zip_archive, 1, str(destination))

    cache = path_helpers.cache_dir()
    leftovers = [n for n in os.listdir(cache)] if os.path.isdir(cache) else []
    assert not any(n.startswith("staging-") for n in leftovers)


# --- progress -------------------------------------------------------------

def test_progress_counts_items(controller, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    for name in ("one", "two", "three", "four"):
        (src / name).write_text(name)

    seen = []
    original = controller._advance
    controller._advance = lambda completed, current: (
        seen.append(completed), original(completed, current)
    )

    run(controller, COPY, [str(src / n) for n in ("one", "two", "three", "four")], str(dst))

    assert seen == [0, 1, 2, 3, 4]
    assert controller.progress.title == "Copying 4 items…"
    assert controller.progress.fraction == 1.0


def test_progress_title_is_singular_for_one_item(controller, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "only").write_text("x")

    run(controller, MOVE, [str(src / "only")], str(dst))
    assert controller.progress.title == "Moving 1 item…"


def test_fraction_of_an_empty_transfer_is_zero():
    assert transfer.Progress("t", "", 0, 0).fraction == 0.0
