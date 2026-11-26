"""Tests for lin_commander.models.file_ops (ported from DAZ Commander's tests)."""

import errno
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lin_commander.models import file_ops
from lin_commander.models.file_ops import (
    create_directory, delete, plan_transfer, rename, run_transfer)
from lin_commander.models.progress import FileOpProgress


class Spy(FileOpProgress):
    def __init__(self, cancel_after_items=None, cancel_after_advances=None):
        self.calls = []
        self.fractions = []
        self._cancel_after_items = cancel_after_items
        self._cancel_after_advances = cancel_after_advances

    def started(self):
        self.calls.append(("started",))

    def item_started(self, name):
        self.calls.append(("item_started", name))

    def item_finished(self):
        self.calls.append(("item_finished",))

    def advanced(self, fraction):
        self.fractions.append(fraction)

    def finished(self):
        self.calls.append(("finished",))

    @property
    def cancel_requested(self):
        if self._cancel_after_items is not None:
            done = sum(1 for c in self.calls if c[0] == "item_finished")
            if done >= self._cancel_after_items:
                return True
        if self._cancel_after_advances is not None:
            return len(self.fractions) >= self._cancel_after_advances
        return False


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.src = self.root / "src"
        self.dst = self.root / "dst"
        self.src.mkdir()
        self.dst.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def copy(self, sources, target, move=False, overwrite=False, progress=None):
        plan = plan_transfer([str(s) for s in sources], str(target), move=move)
        return plan, run_transfer(plan, move=move, overwrite=overwrite, progress=progress)


class CopyTests(Base):
    def test_copy_moves_bytes_to_target(self):
        (self.src / "one.txt").write_text("first")
        (self.src / "two.txt").write_text("second")
        plan, out = self.copy([self.src / "one.txt", self.src / "two.txt"], self.dst)
        self.assertTrue(out.succeeded, out.failures)
        self.assertEqual(out.done, 2)
        self.assertEqual((self.dst / "two.txt").read_text(), "second")
        self.assertTrue((self.dst / "one.txt").exists())
        self.assertTrue((self.src / "one.txt").exists())
        self.assertEqual(sorted(out.made), sorted([str(self.dst / "one.txt"), str(self.dst / "two.txt")]))

    def test_copy_preserves_mtime_and_mode(self):
        f = self.src / "x.sh"
        f.write_text("#!/bin/sh\n")
        os.chmod(f, 0o751)
        os.utime(f, (1_000_000_000, 1_000_000_000))
        self.copy([f], self.dst)
        st = os.stat(self.dst / "x.sh")
        self.assertEqual(int(st.st_mtime), 1_000_000_000)
        self.assertEqual(st.st_mode & 0o777, 0o751)

    def test_copy_to_a_full_path_renames_on_the_way(self):
        source = self.src / "original.txt"
        source.write_text("payload")
        target = self.dst / "renamed.txt"
        _plan, out = self.copy([source], target)
        self.assertTrue(out.succeeded, out.failures)
        self.assertEqual(target.read_text(), "payload")
        self.assertFalse((self.dst / "original.txt").exists())
        self.assertTrue(source.exists())

    def test_several_sources_to_a_new_folder(self):
        (self.src / "a.txt").write_text("a")
        (self.src / "sub").mkdir()
        (self.src / "sub" / "b.txt").write_text("b")
        (self.src / "empty").mkdir()
        target = self.dst / "new" / "deeper"
        plan, out = self.copy([self.src / "a.txt", self.src / "sub", self.src / "empty"], target)
        self.assertTrue(out.succeeded, out.failures)
        self.assertEqual((target / "a.txt").read_text(), "a")
        self.assertEqual((target / "sub" / "b.txt").read_text(), "b")
        self.assertTrue((target / "empty").is_dir())
        self.assertIn(str(target), plan.folders)

    def test_copy_onto_itself_makes_a_copy(self):
        f = self.src / "name.txt"
        f.write_text("x")
        plan = plan_transfer([str(f)], str(self.src))
        self.assertEqual(plan.clashes(), [])
        run_transfer(plan, move=False, overwrite=False)
        self.assertEqual((self.src / "name - Copy.txt").read_text(), "x")
        run_transfer(plan_transfer([str(f)], str(self.src)), move=False, overwrite=False)
        self.assertTrue((self.src / "name - Copy (2).txt").exists())
        d = self.src / "folder"
        (d / "in").mkdir(parents=True)
        run_transfer(plan_transfer([str(d)], str(self.src)), move=False, overwrite=False)
        self.assertTrue((self.src / "folder - Copy" / "in").is_dir())

    def test_moving_onto_itself_is_refused(self):
        f = self.src / "a.txt"
        f.write_text("x")
        plan = plan_transfer([str(f)], str(self.src), move=True)
        self.assertEqual(plan.files, [])
        self.assertEqual(len(plan.refused), 1)

    def test_a_folder_cannot_go_into_itself(self):
        d = self.src / "tree"
        d.mkdir()
        plan = plan_transfer([str(d)], str(d / "inner"))
        self.assertEqual(plan.files, [])
        self.assertIn("a folder cannot be copied into itself", plan.refused[0])

    def test_folder_in_the_way_is_refused(self):
        (self.src / "a").write_text("x")
        (self.dst / "a").mkdir()
        plan = plan_transfer([str(self.src / "a")], str(self.dst))
        self.assertEqual(plan.files, [])
        self.assertIn("a folder of that name is in the way", plan.refused[0])

    def test_symlinks_are_copied_as_symlinks(self):
        (self.src / "real").mkdir()
        (self.src / "real" / "f").write_text("f")
        tree = self.src / "tree"
        tree.mkdir()
        os.symlink("../real", tree / "link")
        _plan, out = self.copy([tree], self.dst)
        self.assertTrue(out.succeeded, out.failures)
        link = self.dst / "tree" / "link"
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), "../real")

    def test_overwrite_false_skips_existing(self):
        (self.src / "a.txt").write_text("new")
        (self.src / "b.txt").write_text("b")
        (self.dst / "a.txt").write_text("old")
        plan = plan_transfer([str(self.src / "a.txt"), str(self.src / "b.txt")], str(self.dst))
        self.assertEqual(plan.clashes(), [str(self.dst / "a.txt")])
        out = run_transfer(plan, move=False, overwrite=False)
        self.assertEqual((out.done, out.skipped), (1, 1))
        self.assertEqual((self.dst / "a.txt").read_text(), "old")
        out = run_transfer(plan, move=False, overwrite=True)
        self.assertEqual((self.dst / "a.txt").read_text(), "new")

    def test_cancel_mid_file_leaves_no_half_file(self):
        big = self.src / "big.bin"
        big.write_bytes(os.urandom(3 * file_ops.CHUNK + 5))
        (self.src / "after.txt").write_text("x")
        spy = Spy(cancel_after_advances=2)
        plan = plan_transfer([str(big), str(self.src / "after.txt")], str(self.dst))
        out = run_transfer(plan, move=False, overwrite=False, progress=spy)
        self.assertTrue(out.cancelled)
        self.assertEqual(os.listdir(self.dst), [])
        self.assertEqual(spy.calls[-1], ("finished",))

    def test_cancel_between_files(self):
        for n in "abc":
            (self.src / n).write_text(n)
        spy = Spy(cancel_after_items=1)
        _plan, out = self.copy([self.src / n for n in "abc"], self.dst, progress=spy)
        self.assertTrue(out.cancelled)
        self.assertEqual(out.done, 1)
        self.assertEqual(sorted(os.listdir(self.dst)), ["a"])

    def test_copy_reports_its_progress(self):
        names = ["one.txt", "two.txt", "three.txt"]
        for n in names:
            (self.src / n).write_bytes(bytes(64 * 1024))
        spy = Spy()
        _plan, out = self.copy([self.src / n for n in names], self.dst, progress=spy)
        self.assertTrue(out.succeeded)
        expected = [("started",)]
        for n in names:
            expected += [("item_started", n), ("item_finished",)]
        expected.append(("finished",))
        self.assertEqual(spy.calls, expected)
        self.assertGreater(spy.fractions[-1], 0.99)
        self.assertEqual(spy.fractions, sorted(spy.fractions))


class MoveTests(Base):
    def make_tree(self):
        nested = self.src / "tree"
        (nested / "inner").mkdir(parents=True)
        (nested / "deep.txt").write_text("deep")
        (nested / "inner" / "deeper.txt").write_text("deeper")
        return nested

    def test_move_same_filesystem(self):
        nested = self.make_tree()
        with mock.patch("lin_commander.models.file_ops.os.rename", wraps=os.rename) as ren:
            _plan, out = self.copy([nested], self.dst, move=True)
        self.assertTrue(ren.called)
        self.assertTrue(out.succeeded, out.failures)
        self.assertEqual(out.done, 2)
        self.assertEqual((self.dst / "tree" / "inner" / "deeper.txt").read_text(), "deeper")
        self.assertFalse(nested.exists())
        self.assertEqual(out.made, [str(self.dst / "tree")])

    def test_move_across_filesystems_falls_back_to_copy(self):
        nested = self.make_tree()

        def exdev(*_a, **_k):
            raise OSError(errno.EXDEV, "Invalid cross-device link")

        with mock.patch("lin_commander.models.file_ops.os.rename", side_effect=exdev):
            _plan, out = self.copy([nested], self.dst, move=True)
        self.assertTrue(out.succeeded, out.failures)
        self.assertEqual(out.done, 2)
        self.assertEqual((self.dst / "tree" / "deep.txt").read_text(), "deep")
        self.assertTrue((self.dst / "tree" / "inner" / "deeper.txt").exists())
        self.assertFalse(nested.exists())

    def test_move_keeps_sources_that_were_skipped(self):
        nested = self.make_tree()
        (self.dst / "tree").mkdir()
        (self.dst / "tree" / "deep.txt").write_text("old")
        _plan, out = self.copy([nested], self.dst, move=True, overwrite=False)
        self.assertEqual((out.done, out.skipped), (1, 1))
        self.assertTrue((nested / "deep.txt").exists())
        self.assertFalse((nested / "inner").exists())
        self.assertEqual((self.dst / "tree" / "deep.txt").read_text(), "old")


class DeleteTests(Base):
    def test_delete_permanent(self):
        victim = self.src / "doomed.txt"
        victim.write_text("x")
        tree = self.src / "tree"
        (tree / "x").mkdir(parents=True)
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "keep").write_text("k")
        os.symlink(str(outside), self.src / "dirlink")
        spy = Spy()
        out = delete([str(victim), str(tree), str(self.src / "dirlink")], to_trash=False, progress=spy)
        self.assertTrue(out.succeeded, out.failures)
        self.assertEqual(out.done, 3)
        self.assertFalse(victim.exists() or tree.exists() or os.path.lexists(self.src / "dirlink"))
        self.assertTrue((outside / "keep").exists())
        self.assertEqual(spy.calls[0], ("started",))
        self.assertEqual(spy.calls[-1], ("finished",))

    def test_trash_round_trip(self):
        base = Path.home() / ".cache" / "lin-commander-test"
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            victim = Path(tmp) / "trash-me.txt"
            victim.write_text("x")
            out = delete([str(victim)], to_trash=True)
            if out.failures:
                self.assertTrue(victim.exists(), "a failed trash must not delete")
                self.skipTest(f"no trash here: {out.failures[0]}")
            self.assertEqual(out.done, 1)
            self.assertFalse(victim.exists())
            _empty_from_trash(str(victim))

    def test_trash_failure_does_not_unlink(self):
        victim = self.src / "keep.txt"
        victim.write_text("x")
        with mock.patch("lin_commander.models.file_ops._trash", return_value="No trash here"):
            out = delete([str(victim)], to_trash=True)
        self.assertEqual(out.failures, ["keep.txt: No trash here"])
        self.assertTrue(victim.exists())


def _empty_from_trash(original: str) -> None:
    """Removes what the trash test put in the trash, so it leaves nothing behind."""
    from gi.repository import Gio, GLib
    try:
        trash = Gio.File.new_for_uri("trash:///")
        children = trash.enumerate_children("standard::name,trash::orig-path",
                                            Gio.FileQueryInfoFlags.NONE, None)
        for info in children:
            if info.get_attribute_byte_string("trash::orig-path") == original:
                children.get_child(info).delete(None)
    except GLib.Error:
        pass


class RenameAndMkdirTests(Base):
    def test_rename_changes_the_name_on_disk(self):
        original = self.src / "before.txt"
        original.write_text("keep")
        self.assertIsNone(rename(str(original), "after.txt"))
        self.assertEqual((self.src / "after.txt").read_text(), "keep")
        self.assertFalse(original.exists())

    def test_rename_refuses_existing_target(self):
        (self.src / "a").write_text("a")
        (self.src / "b").write_text("b")
        self.assertEqual(rename(str(self.src / "a"), "b"),
                         "A file or folder with that name already exists.")
        self.assertEqual((self.src / "b").read_text(), "b")

    def test_rename_refusals(self):
        self.assertEqual(rename("/", "x"), "Cannot rename the root folder.")
        (self.src / "a").write_text("a")
        self.assertIsNotNone(rename(str(self.src / "a"), "x/y"))
        self.assertIsNone(rename(str(self.src / "a"), "a"))

    def test_create_directory_makes_nested_levels(self):
        self.assertIsNone(create_directory(str(self.src), "outer/inner"))
        self.assertTrue((self.src / "outer" / "inner").is_dir())
        (self.src / "file").write_text("")
        self.assertIsNotNone(create_directory(str(self.src), "file"))


if __name__ == "__main__":
    unittest.main()
