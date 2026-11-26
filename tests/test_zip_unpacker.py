"""Ported from DAZ Commander's tests: UnpackTargetIsReadFromWhatWasTyped .. SeveralArchivesUnpackAsOneJob."""

from __future__ import annotations

import os
import unittest

from lin_commander.models import zip_folder, zip_unpacker
from lin_commander.models.zip_unpacker import UnpackOptions

from tests.test_zip_folder import ProgressSpy, TempCase, make_zip, read, sample_zip, write


class UnpackTargetIsReadFromWhatWasTyped(TempCase):
    def test_resolve(self):
        folder = self.fresh("unpack_target")

        self.assertEqual(zip_unpacker.resolve("out", folder)[0], os.path.join(folder, "out"))
        self.assertEqual(zip_unpacker.resolve(f'"{folder}/"', folder)[0], folder,
                         "a closing slash and quotes are taken as read")
        self.assertEqual(zip_unpacker.resolve("/", folder)[0], "/", "the root stays the root")
        self.assertEqual(zip_unpacker.resolve("a/../b/", folder)[0], os.path.join(folder, "b"))

        file = os.path.join(folder, "a.txt")
        write(file, "a")
        none, why = zip_unpacker.resolve(file, folder)
        self.assertIsNone(none, "a file is not a folder to unpack into")
        self.assertIn("is a file", why)
        self.assertIsNone(zip_unpacker.resolve("  ", folder)[0])
        self.assertIsNone(zip_unpacker.resolve(None, folder)[0])
        self.assertIsNone(zip_unpacker.resolve("bad\0name", folder)[0], "a name Linux will not have is refused")
        self.assertEqual(zip_unpacker.resolve("bad|name", folder)[0], os.path.join(folder, "bad|name"))

        z = make_zip(folder, "pack.zip", ("a.txt", "a"))
        none, why = zip_unpacker.resolve(z + "/inside", folder)
        self.assertIsNone(none)
        self.assertIn("inside a zip", why)
        none, why = zip_unpacker.resolve(z, folder)
        self.assertIsNone(none, "nor is the zip file itself")


class UnpackFollowsItsOptions(TempCase):
    def test_options(self):
        at = zip_folder.locate(sample_zip(self.fresh("unpack_opts")))
        everything = zip_unpacker.everything(at)
        self.assertEqual(sorted(everything), ["docs", "empty", "readme.txt"])

        into = self.fresh("unpack_opts_all")
        outcome = zip_unpacker.unpack([zip_unpacker.plan(at, everything, into, UnpackOptions())], overwrite=False)
        self.assertEqual(outcome.copied, 4, outcome.failures)
        self.assertEqual(read(os.path.join(into, "docs", "img", "deep", "note.txt")), "deep")
        self.assertTrue(os.path.isdir(os.path.join(into, "empty")))

        single = os.path.join(self.fresh("unpack_opts_one"), "not yet there")
        zip_unpacker.unpack([zip_unpacker.plan(at, ["readme.txt"], single, UnpackOptions())], overwrite=False)
        self.assertEqual(read(os.path.join(single, "readme.txt")), "read me",
                         "one file into a folder not yet there goes into it, not in place of it")

        flat = self.fresh("unpack_opts_flat")
        zip_unpacker.unpack([zip_unpacker.plan(at, everything, flat, UnpackOptions(keep_paths=False))],
                            overwrite=False)
        self.assertEqual(sorted(os.listdir(flat)), ["guide.txt", "logo.png", "note.txt", "readme.txt"])

        masked = self.fresh("unpack_opts_mask")
        zip_unpacker.unpack([zip_unpacker.plan(at, everything, masked, UnpackOptions(mask="*.txt|readme*"))],
                            overwrite=False)
        got = sorted(os.path.relpath(os.path.join(dp, f), masked) for dp, _, fs in os.walk(masked) for f in fs)
        self.assertEqual(got, ["docs/guide.txt", "docs/img/deep/note.txt"],
                         "the mask picks the files, excludes and all, and keeps their folders")
        self.assertFalse(os.path.exists(os.path.join(masked, "empty")))

        own = self.fresh("unpack_opts_own")
        plan = zip_unpacker.plan(at, everything, own, UnpackOptions(own_folder=True))
        zip_unpacker.unpack([plan], overwrite=False)
        self.assertEqual(plan.folder, os.path.join(own, "pack"))
        self.assertTrue(os.path.isfile(os.path.join(own, "pack", "readme.txt")))
        self.assertEqual(zip_unpacker.own_folder_for("/out", at), "/out/pack")

        twice = zip_folder.locate(make_zip(self.fresh("unpack_twice"), "twice.zip",
                                           ("a/same.txt", "first"), ("b/same.txt", "second")))
        same_into = self.fresh("unpack_twice_into")
        dup = zip_unpacker.plan(twice, zip_unpacker.everything(twice), same_into, UnpackOptions(keep_paths=False))
        self.assertEqual(dup.dropped, ["b/same.txt"])
        done = zip_unpacker.unpack([dup], overwrite=True)
        self.assertEqual(read(os.path.join(same_into, "same.txt")), "first")
        self.assertEqual(len(done.failures), 1, done.failures)
        self.assertTrue(done.failures[0].startswith("b/same.txt"))

    def test_defaults(self):
        o = UnpackOptions()
        self.assertEqual((o.mask, o.keep_paths, o.overwrite, o.own_folder), ("*.*", True, False, False))

    def test_hostile_and_missing_folders(self):
        d = self.fresh("unpack_hostile")
        at = zip_folder.locate(make_zip(d, "h.zip", ("../evil", "no"), ("x/y/z.txt", "z")))
        names = zip_unpacker.everything(at)
        self.assertEqual(names, ["x"], "a climbing entry is not offered, a folder without entries is")
        into = self.fresh("unpack_hostile_into")
        outcome = zip_unpacker.unpack([zip_unpacker.plan(at, names, into, UnpackOptions())], overwrite=False)
        self.assertEqual((outcome.copied, outcome.failures), (1, []))
        self.assertEqual(read(os.path.join(into, "x", "y", "z.txt")), "z")
        self.assertFalse(os.path.exists(os.path.join(self.root, "evil")))


class SeveralArchivesUnpackAsOneJob(TempCase):
    def test_many(self):
        d = self.fresh("unpack_many")
        one = zip_folder.locate(make_zip(d, "one.zip", ("a.txt", "aaaa"), ("b.txt", "bb")))
        two = zip_folder.locate(make_zip(d, "two.zip", ("c.txt", "cccccc")))
        into = self.fresh("unpack_many_into")

        plans = [zip_unpacker.plan(z, zip_unpacker.everything(z), into, UnpackOptions(own_folder=True))
                 for z in (one, two)]

        spy = ProgressSpy()
        outcome = zip_unpacker.unpack(plans, overwrite=False, progress=spy)
        self.assertEqual(outcome.copied, 3)
        self.assertTrue(os.path.isfile(os.path.join(into, "one", "b.txt")))
        self.assertTrue(os.path.isfile(os.path.join(into, "two", "c.txt")))

        self.assertTrue(spy.was_started and spy.was_finished)
        self.assertEqual(spy.completed, 3)
        self.assertAlmostEqual(spy.fraction, 1, places=3)
        self.assertFalse(spy.went_backwards)

        write(os.path.join(into, "one", "a.txt"), "mine")
        clashes = [c for p in plans for c in p.plan.clashes()]
        self.assertEqual(len(clashes), 3)

        kept = zip_unpacker.unpack(plans, overwrite=False)
        self.assertEqual(kept.skipped, 3)
        self.assertEqual(read(os.path.join(into, "one", "a.txt")), "mine")

        stop = ProgressSpy(cancel=True)
        halted = zip_unpacker.unpack(plans, overwrite=True, progress=stop)
        self.assertTrue(halted.cancelled)
        self.assertTrue(stop.was_finished)
        self.assertEqual(read(os.path.join(into, "one", "a.txt")), "mine")


if __name__ == "__main__":
    unittest.main()
