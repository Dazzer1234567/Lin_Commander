"""Ported from DAZ Commander's tests: PackTargetIsReadFromWhatWasTyped .. PackSaysWhatIsSafeToTakeAway."""

from __future__ import annotations

import dataclasses
import os
import stat
import time
import unittest
import zipfile

from lin_commander.models import zip_folder, zip_packer
from lin_commander.models.zip_packer import CompressionLevel, PackOptions

from tests.test_zip_folder import ProgressSpy, TempCase, make_zip, read, write

FAST = CompressionLevel.FASTEST


def sample_to_pack(case: TempCase, name: str) -> str:
    """A folder to pack: two files at the top, and folders under them, one empty."""
    d = case.fresh(name)
    write(os.path.join(d, "readme.txt"), "read me")
    write(os.path.join(d, "notes.md"), "notes")
    write(os.path.join(d, "docs", "guide.txt"), "the guide")
    write(os.path.join(d, "docs", "img", "deep", "note.txt"), "deep")
    os.makedirs(os.path.join(d, "docs", "empty"))
    return d


def entries_of(z: str) -> list[str]:
    with zipfile.ZipFile(z) as zf:
        return sorted(i.filename for i in zf.infolist())


def text_in(z: str, entry: str) -> str:
    with zipfile.ZipFile(z) as zf:
        return zf.read(entry).decode()


class PackTargetIsReadFromWhatWasTyped(TempCase):
    def test_resolve(self):
        folder = self.fresh("pack_target")
        os.makedirs(os.path.join(folder, "sub"))
        os.makedirs(os.path.join(folder, "looks.zip"))

        def target(typed):
            return zip_packer.resolve(typed, folder, "offered")[0]

        j = os.path.join
        self.assertEqual(target("stuff"), j(folder, "stuff.zip"), "a name alone goes in the folder on offer")
        self.assertEqual(target("stuff.zip"), j(folder, "stuff.zip"))
        self.assertEqual(target("STUFF.ZIP"), j(folder, "STUFF.ZIP"), "not a second .zip, whatever its case")
        self.assertEqual(target("report.v2"), j(folder, "report.v2.zip"))
        self.assertEqual(target(j(folder, "sub")), j(folder, "sub", "offered.zip"))
        self.assertEqual(target(j(folder, "new") + "/"), j(folder, "new", "offered.zip"))
        self.assertEqual(target(j(folder, "looks.zip")), j(folder, "looks.zip", "offered.zip"),
                         "a folder named like a zip file is a folder to put it in")
        self.assertEqual(target("sub/inner"), j(folder, "sub", "inner.zip"))
        self.assertEqual(target('"sub/inner.zip"'), j(folder, "sub", "inner.zip"), "quotes are taken as read")
        self.assertEqual(target(" zip: stuff "), j(folder, "stuff.zip"), "zip: in front is taken as read")
        self.assertEqual(target("ZIP:stuff"), j(folder, "stuff.zip"))
        self.assertEqual(target("sub/../stuff"), j(folder, "stuff.zip"), "the path is tidied")

        self.assertEqual(target("/x/y"), "/x/y.zip", "a rooted path is kept to")
        self.assertEqual(target("D:/y"), j(folder, "D:", "y.zip"), "one letter before a colon is not a packer")

        none, why = zip_packer.resolve("   ", folder, "offered")
        self.assertIsNone(none)
        self.assertIsNotNone(why)
        self.assertIsNone(zip_packer.resolve(None, folder, "offered")[0])

        none, why = zip_packer.resolve("stuff.7z", folder, "offered")
        self.assertIsNone(none)
        self.assertIn(".7z", why)
        none, why = zip_packer.resolve("stuff.TAR", folder, "offered")
        self.assertIsNone(none)
        self.assertIn(".tar", why)

        none, why = zip_packer.resolve("rar:stuff", folder, "offered")
        self.assertIsNone(none)
        self.assertIn("rar", why)

        none, why = zip_packer.resolve("sub:stream", folder, "offered")
        self.assertIsNone(none, "two letters or more before a colon name a packer, and only zip is made")

        # "|" is a fine Linux name character; NUL is the one that is not
        self.assertEqual(target("bad|name"), j(folder, "bad|name.zip"))
        none, why = zip_packer.resolve("bad\0name", folder, "offered")
        self.assertIsNone(none)
        self.assertIn("not a path", why)

        z = make_zip(folder, "pack.zip", ("a.txt", "a"))
        none, why = zip_packer.resolve(z + "/inside", folder, "offered")
        self.assertIsNone(none)
        self.assertIn("inside a zip", why)

    def test_suggest(self):
        folder = self.fresh("pack_suggest")
        os.makedirs(os.path.join(folder, "sub"))
        j = os.path.join
        self.assertEqual(zip_packer.suggest([j(folder, "report.final.txt")], folder), "report.final")
        self.assertEqual(zip_packer.suggest([j(folder, "sub")], folder), "sub")
        self.assertEqual(zip_packer.suggest([j(folder, "a"), j(folder, "b")], folder), os.path.basename(folder))
        self.assertEqual(zip_packer.suggest(["/a", "/b"], "/"), "Archive", "the root has no name")
        self.assertEqual(zip_packer.suggest([j(folder, ".gitignore")], folder), ".gitignore")


class FilesArePackedIntoAZip(TempCase):
    def test_pack(self):
        d = sample_to_pack(self, "pack_basic")
        out = self.fresh("pack_basic_out")
        z = os.path.join(out, "out.zip")
        sources = [os.path.join(d, n) for n in ("readme.txt", "docs")]

        plans = zip_packer.plan(sources, z, PackOptions())
        self.assertEqual(len(plans), 1)
        self.assertEqual(plans[0].archive, z)
        self.assertFalse(os.path.exists(z), "working that out wrote nothing")
        self.assertEqual(plans[0].bytes, len("read me") + len("the guide") + len("deep"))

        spy = ProgressSpy()
        outcome = zip_packer.pack(plans, CompressionLevel.OPTIMAL, spy)
        self.assertEqual((outcome.packed, outcome.cancelled, outcome.failures), (3, False, []))
        self.assertEqual(outcome.made, [z])

        self.assertEqual(entries_of(z), ["docs/empty/", "docs/guide.txt", "docs/img/deep/note.txt", "readme.txt"])
        self.assertEqual(text_in(z, "docs/img/deep/note.txt"), "deep")

        listed = sorted(i.file_name for i in zip_folder.list_folder(zip_folder.locate(z), False) if not i.is_parent)
        self.assertEqual(listed, ["docs", "readme.txt"], "the pane can go into what was made")

        with zipfile.ZipFile(z) as zf:
            info = zf.getinfo("readme.txt")
            stored = time.mktime(info.date_time + (0, 0, -1))
            self.assertLessEqual(abs(stored - os.path.getmtime(os.path.join(d, "readme.txt"))), 2,
                                 "a file keeps its date")
            mode = info.external_attr >> 16
            self.assertTrue(stat.S_ISREG(mode))
            self.assertEqual(stat.S_IMODE(mode), stat.S_IMODE(os.stat(os.path.join(d, "readme.txt")).st_mode))
            self.assertTrue(stat.S_ISDIR(zf.getinfo("docs/empty/").external_attr >> 16))

        self.assertTrue(os.path.isfile(os.path.join(d, "readme.txt")), "the originals are left where they were")
        self.assertTrue(os.path.isfile(os.path.join(d, "docs", "guide.txt")))
        self.assertEqual(os.listdir(out), ["out.zip"], "nothing is left behind from the writing of it")

        self.assertTrue(spy.was_started and spy.was_finished)
        self.assertEqual(spy.completed, 3)
        self.assertAlmostEqual(spy.fraction, 1, places=3)
        self.assertFalse(spy.went_backwards)

        # a folder packed into itself
        inside = os.path.join(d, "docs", "self.zip")
        self_ = zip_packer.pack(zip_packer.plan([os.path.join(d, "docs")], inside, PackOptions()), FAST)
        self.assertEqual(self_.failures, [])
        self.assertIn("docs/guide.txt", entries_of(inside))
        self.assertFalse(any(e.endswith(".zip") for e in entries_of(inside)), "which does not go into itself")

        again = zip_packer.plan([os.path.join(d, "docs")], inside, PackOptions())[0]
        self.assertTrue(again.clashes)
        self.assertTrue(all(not f.source.endswith("self.zip") for f in again.files))
        self.assertTrue(any(r.name == "self.zip" for r in again.refused))

    def test_links(self):
        d = sample_to_pack(self, "pack_links")
        os.symlink(os.path.join(d, "docs"), os.path.join(d, "docs", "img", "loop"))
        os.symlink(os.path.join(d, "readme.txt"), os.path.join(d, "docs", "linked.txt"))
        os.symlink(os.path.join(d, "nowhere"), os.path.join(d, "docs", "dangling"))
        z = os.path.join(self.fresh("pack_links_out"), "l.zip")

        p = zip_packer.plan([os.path.join(d, "docs")], z, PackOptions())[0]
        why = {r.name: r.why for r in p.refused}
        self.assertEqual(why.get("loop"), "it is a link to another folder, and is not followed")
        self.assertIn("dangling", why)
        outcome = zip_packer.pack([p], FAST)
        self.assertIn("docs/linked.txt", entries_of(z))
        self.assertEqual(text_in(z, "docs/linked.txt"), "read me", "a linked file goes in as what it points at")
        with zipfile.ZipFile(z) as zf:
            self.assertTrue(stat.S_ISREG(zf.getinfo("docs/linked.txt").external_attr >> 16))
        self.assertEqual(outcome.done, [], "a folder with something left out is not whole")


class PackingFollowsItsOptions(TempCase):
    def test_options(self):
        d = sample_to_pack(self, "pack_options")
        out = self.fresh("pack_options_out")
        docs = os.path.join(d, "docs")
        readme = os.path.join(d, "readme.txt")

        flat = os.path.join(out, "flat.zip")
        zip_packer.pack(zip_packer.plan([docs, readme], flat, PackOptions(keep_paths=False)), FAST)
        self.assertEqual(entries_of(flat), ["guide.txt", "note.txt", "readme.txt"])

        only_files = os.path.join(out, "files.zip")
        outcome = zip_packer.pack(zip_packer.plan([docs, readme], only_files, PackOptions(recurse=False)), FAST)
        self.assertEqual(entries_of(only_files), ["readme.txt"])
        self.assertEqual(outcome.failures, [])
        self.assertEqual(outcome.done, [readme], "a folder passed over is not taken away by a move")

        nothing = zip_packer.plan([docs], os.path.join(out, "none.zip"), PackOptions(recurse=False))
        self.assertTrue(nothing[0].empty)

        write(os.path.join(d, "other", "guide.txt"), "another guide")
        twice = zip_packer.plan([docs, os.path.join(d, "other")], os.path.join(out, "twice.zip"),
                                PackOptions(keep_paths=False))[0]
        self.assertEqual(sum(1 for f in twice.files if f.entry == "guide.txt"), 1)
        self.assertTrue(any(r.name == "guide.txt" and r.top == os.path.join(d, "other") for r in twice.refused))

        # Linux tells names apart by case, so these are two files
        write(os.path.join(d, "cased", "Guide.txt"), "upper")
        cased = zip_packer.plan([docs, os.path.join(d, "cased")], os.path.join(out, "cased.zip"),
                                PackOptions(keep_paths=False))[0]
        self.assertEqual(sorted(f.entry for f in cased.files), ["Guide.txt", "guide.txt", "note.txt"])

        plans = zip_packer.plan([docs, readme, os.path.join(d, "notes.md")], os.path.join(out, "ignored.zip"),
                                PackOptions(separate=True))
        self.assertEqual([os.path.basename(p.archive) for p in plans], ["docs.zip", "readme.zip", "notes.zip"])
        self.assertTrue(all(os.path.dirname(p.archive) == out for p in plans))

        separate = zip_packer.pack(plans, FAST)
        self.assertEqual(len(separate.made), 3)
        self.assertEqual(entries_of(os.path.join(out, "readme.zip")), ["readme.txt"])
        self.assertIn("docs/guide.txt", entries_of(os.path.join(out, "docs.zip")))

        write(os.path.join(d, "readme.md"), "another readme")
        clash = zip_packer.plan([readme, os.path.join(d, "readme.md")], os.path.join(out, "x.zip"),
                                PackOptions(separate=True))
        self.assertEqual([os.path.basename(p.archive) for p in clash], ["readme.zip", "readme (2).zip"])

        big = os.path.join(d, "repetitive.txt")
        write(big, "the same line again and again\n" * 4000)
        stored = os.path.join(out, "stored.zip")
        squeezed = os.path.join(out, "squeezed.zip")
        zip_packer.pack(zip_packer.plan([big], stored, PackOptions()), CompressionLevel.STORED)
        zip_packer.pack(zip_packer.plan([big], squeezed, PackOptions()), CompressionLevel.SMALLEST)
        size = os.path.getsize(big)
        self.assertGreater(os.path.getsize(stored), size)
        self.assertLess(os.path.getsize(squeezed), size / 20)
        with zipfile.ZipFile(stored) as zf:
            self.assertEqual(zf.infolist()[0].compress_type, zipfile.ZIP_STORED)

    def test_options_are_frozen(self):
        o = PackOptions()
        self.assertEqual((o.keep_paths, o.recurse, o.move, o.separate, o.level),
                         (True, True, False, False, CompressionLevel.OPTIMAL))
        changed = dataclasses.replace(o, separate=True)
        self.assertTrue(changed.separate)
        self.assertFalse(o.separate)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            o.move = True  # type: ignore[misc]


class PackLeavesNothingHalfMade(TempCase):
    def test_halt(self):
        d = sample_to_pack(self, "pack_halt")
        out = self.fresh("pack_halt_out")
        z = os.path.join(out, "out.zip")
        write(z, "the zip file that was there before")

        plans = zip_packer.plan([os.path.join(d, "docs"), os.path.join(d, "readme.txt")], z, PackOptions())
        self.assertTrue(plans[0].clashes)

        stop = ProgressSpy(cancel=True)
        outcome = zip_packer.pack(plans, FAST, stop)
        self.assertTrue(outcome.cancelled)
        self.assertEqual(outcome.packed, 0)
        self.assertEqual(outcome.made, [])
        self.assertEqual(read(z), "the zip file that was there before")
        self.assertEqual(os.listdir(out), ["out.zip"], "nothing half written beside it")
        self.assertTrue(stop.was_finished)

        replaced = zip_packer.pack(plans, FAST)
        self.assertEqual(len(replaced.made), 1)
        self.assertIn("readme.txt", entries_of(z))

        # A file that cannot be read must not cost the others. With no mandatory locks on
        # Linux, it is taken away between planning and packing.
        partly = os.path.join(out, "partly.zip")
        p = zip_packer.plan([os.path.join(d, "docs"), os.path.join(d, "readme.txt")], partly, PackOptions())
        os.remove(os.path.join(d, "docs", "guide.txt"))
        some = zip_packer.pack(p, FAST)
        self.assertEqual(len(some.failures), 1, some.failures)
        self.assertTrue(some.failures[0].startswith("guide.txt"))
        self.assertEqual(some.packed, 2)
        self.assertIn("readme.txt", entries_of(partly))
        self.assertNotIn("docs/guide.txt", entries_of(partly))
        self.assertEqual(some.done, [os.path.join(d, "readme.txt")], "the folder is not whole, so a move leaves it")

        # nowhere to put it: a folder stands where the unfinished archive would be written
        blocked = os.path.join(out, "blocked.zip")
        os.mkdir(blocked + ".packing")
        failed = zip_packer.pack(zip_packer.plan([os.path.join(d, "readme.txt")], blocked, PackOptions()), FAST)
        self.assertEqual(failed.made, [])
        self.assertEqual(failed.done, [])
        self.assertEqual(len(failed.failures), 1, failed.failures)
        self.assertTrue(failed.failures[0].startswith("blocked.zip: it was not made."))
        self.assertFalse(os.path.exists(blocked))

    def test_cancel_mid_file(self):
        d = self.fresh("pack_mid")
        big = os.path.join(d, "big.bin")
        with open(big, "wb") as f:
            f.write(os.urandom(512 * 1024))
        out = self.fresh("pack_mid_out")

        class StopPartWay(ProgressSpy):
            def advanced(self, fraction):
                super().advanced(fraction)
                if 0 < fraction:
                    self.cancel = True

        outcome = zip_packer.pack(zip_packer.plan([big], os.path.join(out, "b.zip"), PackOptions()), FAST,
                                  StopPartWay())
        self.assertTrue(outcome.cancelled)
        self.assertEqual(outcome.made, [])
        self.assertEqual(os.listdir(out), [])


class PackSaysWhatIsSafeToTakeAway(TempCase):
    def test_done(self):
        d = sample_to_pack(self, "pack_move")
        z = os.path.join(self.fresh("pack_move_out"), "out.zip")
        gone = os.path.join(d, "gone.txt")

        sources = [os.path.join(d, "docs"), os.path.join(d, "readme.txt"), gone]
        outcome = zip_packer.pack(zip_packer.plan(sources, z, PackOptions(move=True)), FAST)

        self.assertEqual(outcome.done, [os.path.join(d, "docs"), os.path.join(d, "readme.txt")])
        self.assertTrue(any(f.startswith("gone.txt") for f in outcome.failures))
        self.assertNotIn(gone, outcome.done)

        # packing takes nothing away itself: that is the UI's, to the trash
        self.assertTrue(os.path.isfile(os.path.join(d, "readme.txt")))
        self.assertTrue(os.path.isdir(os.path.join(d, "docs")))


if __name__ == "__main__":
    unittest.main()
