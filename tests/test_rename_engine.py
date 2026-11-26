"""Ported from DAZ Commander's multi-rename tests."""

import glob
import os
import tempfile
import time
import unittest

from lin_commander.models.rename_engine import (
    LetterCase,
    RenameOptions,
    RenamePlan,
    RenameStatus,
    apply,
    build_name,
    build_plan,
    revert,
)


class RenameTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def files(self, *names):
        paths = []
        for name in names:
            path = os.path.join(self.dir, name)
            with open(path, "w", encoding="utf-8") as f:
                f.write(name)
            paths.append(path)
        return paths

    def read(self, name):
        with open(os.path.join(self.dir, name), encoding="utf-8") as f:
            return f.read()

    def test_keeps_name_and_extension_by_default(self):
        plan = build_plan(self.files("report.txt"), RenameOptions())
        self.assertEqual(plan[0].new_name, "report.txt")
        self.assertEqual(plan[0].status, RenameStatus.UNCHANGED)
        self.assertFalse(plan[0].will_rename)

    def test_slices_character_ranges(self):
        path = self.files("abcdefgh.txt")[0]

        def name(mask, ext=""):
            return build_name(path, 0, RenameOptions(name_mask=mask, extension_mask=ext))

        self.assertEqual(name("[N]"), "abcdefgh")
        self.assertEqual(name("[N2]"), "b")
        self.assertEqual(name("[N2-5]"), "bcde")
        self.assertEqual(name("[N3-]"), "cdefgh")
        self.assertEqual(name("[N2,3]"), "bcd")
        self.assertEqual(name("[N6-99]"), "fgh")
        self.assertEqual(name("[N1]", "[E]"), "a.txt")
        self.assertEqual(name("x_[N1-3]_y", "[E]"), "x_abc_y.txt")
        self.assertEqual(name("[Z]"), "[Z]")
        self.assertEqual(name("a[]b"), "a[]b")
        self.assertEqual(name("[N99]"), "")
        self.assertEqual(name("[Nx]"), "abcdefgh")
        self.assertEqual(name("[N]", "[E2-]"), "abcdefgh.xt")

    def test_dotfile_splits_like_dotnet(self):
        path = self.files(".bashrc")[0]
        self.assertEqual(build_name(path, 0, RenameOptions(name_mask="[N]", extension_mask="")), "")
        self.assertEqual(build_name(path, 0, RenameOptions(name_mask="x", extension_mask="[E]")),
                         "x.bashrc")
        self.assertEqual(build_name(path, 0, RenameOptions()), ".bashrc")

    def test_counter_counts_and_pads(self):
        files = self.files("a.txt", "b.txt", "c.txt")
        options = RenameOptions(name_mask="img[C]", extension_mask="[E]",
                                counter_start=5, counter_step=10, counter_digits=3)
        got = ", ".join(p.new_name for p in build_plan(files, options))
        self.assertEqual(got, "img005.txt, img015.txt, img025.txt")

    def test_inline_counter_overrides_settings(self):
        files = self.files("a.txt", "b.txt")
        options = RenameOptions(name_mask="[C100+5:4]", extension_mask="[E]")
        got = ", ".join(p.new_name for p in build_plan(files, options))
        self.assertEqual(got, "0100.txt, 0105.txt")

    def test_negative_counter_pads_after_the_sign(self):
        path = self.files("a.txt")[0]
        options = RenameOptions(name_mask="[C-5:3]", extension_mask="")
        self.assertEqual(build_name(path, 0, options), "-005")

    def test_converts_case(self):
        path = self.files("hello world.TXT")[0]
        self.assertEqual(build_name(path, 0, RenameOptions(case=LetterCase.UPPER)), "HELLO WORLD.TXT")
        # Lower case leaves the extension as the mask built it.
        self.assertEqual(build_name(path, 0, RenameOptions(case=LetterCase.LOWER)), "hello world.TXT")
        self.assertEqual(build_name(path, 0, RenameOptions(case=LetterCase.FIRST_UPPER)),
                         "Hello world.TXT")
        self.assertEqual(build_name(path, 0, RenameOptions(case=LetterCase.TITLE_CASE)),
                         "Hello World.TXT")

    def test_search_and_replace(self):
        path = self.files("Draft Report v2.txt")[0]

        def name(**kw):
            return build_name(path, 0, RenameOptions(**kw))

        self.assertEqual(name(search_for="Draft", replace_with="Final"), "Final Report v2.txt")
        self.assertEqual(name(search_for="draft", replace_with="Final"), "Final Report v2.txt")
        self.assertEqual(name(search_for="draft", replace_with="Final", case_sensitive=True),
                         "Draft Report v2.txt")
        self.assertEqual(name(search_for="v([0-9]+)", replace_with="version$1", use_regex=True),
                         "Draft Report version2.txt")
        self.assertEqual(name(search_for="([", replace_with="x", use_regex=True),
                         "Draft Report v2.txt")
        # .NET replacement syntax beyond $1.
        self.assertEqual(name(search_for=r"(?<ver>v\d)", replace_with="[${ver}]", use_regex=True),
                         "Draft Report [v2].txt")
        self.assertEqual(name(search_for="Report", replace_with="$$ $& $9", use_regex=True),
                         "Draft $ Report $9 v2.txt")
        # A backslash in plain replacement text is just a character.
        self.assertEqual(name(search_for=" ", replace_with=r"\1"), r"Draft\1Report\1v2.txt")

    def test_date_placeholders(self):
        path = self.files("a.txt")[0]
        stamp = time.mktime((2024, 3, 7, 9, 5, 4, 0, 0, -1))
        os.utime(path, (stamp, stamp))
        options = RenameOptions(name_mask="[Y][M][D]_[h][m][s]_[d]_[t]", extension_mask="")
        self.assertEqual(build_name(path, 0, options), "20240307_090504_2024-03-07_09-05-04")

    def test_parent_and_grandparent_names(self):
        sub = os.path.join(self.dir, "outer", "inner")
        os.makedirs(sub)
        path = os.path.join(sub, "a.txt")
        open(path, "w").close()
        options = RenameOptions(name_mask="[G]-[P]", extension_mask="[E]")
        self.assertEqual(build_name(path, 0, options), "outer-inner.txt")
        # At the root there is no name to give.
        self.assertEqual(build_name("/a.txt", 0, RenameOptions(name_mask="[P][G]x",
                                                               extension_mask="")), "x")

    def test_flags_conflicts(self):
        files = self.files("one.txt", "two.txt")
        self.files("taken.txt")

        collide = build_plan(files, RenameOptions(name_mask="same", extension_mask="[E]"))
        self.assertEqual(collide[0].status, RenameStatus.OK)
        self.assertEqual(collide[1].status, RenameStatus.DUPLICATE)

        occupied = build_plan([files[0]], RenameOptions(name_mask="taken", extension_mask="[E]"))
        self.assertEqual(occupied[0].status, RenameStatus.EXISTS)

        empty = build_plan([files[0]], RenameOptions(name_mask="", extension_mask=""))
        self.assertEqual(empty[0].status, RenameStatus.INVALID)

        illegal = build_plan([files[0]], RenameOptions(name_mask="a/b", extension_mask="[E]"))
        self.assertEqual(illegal[0].status, RenameStatus.INVALID)

        dots = build_plan([files[0]], RenameOptions(name_mask="..", extension_mask=""))
        self.assertEqual(dots[0].status, RenameStatus.INVALID)

        # Linux names are case-sensitive: these do not collide.
        cased = build_plan(files, RenameOptions(name_mask="[C]", extension_mask="TXT"))
        self.assertEqual([p.status for p in cased], [RenameStatus.OK, RenameStatus.OK])
        differ = build_plan([files[0]], RenameOptions(name_mask="TAKEN", extension_mask="[E]"))
        self.assertEqual(differ[0].status, RenameStatus.OK)

    def test_a_blocker_that_moves_away_counts_as_free(self):
        files = self.files("1.txt", "2.txt")
        # 1 -> 2 and 2 -> 3: "2.txt" is on disk but about to move.
        plan = build_plan(files, RenameOptions(name_mask="[C2]", extension_mask="[E]"))
        self.assertEqual([p.new_name for p in plan], ["2.txt", "3.txt"])
        self.assertEqual([p.status for p in plan], [RenameStatus.OK, RenameStatus.OK])
        result = apply(plan)
        self.assertEqual(result.renamed, 2, result.errors)
        self.assertEqual(self.read("2.txt"), "1.txt")
        self.assertEqual(self.read("3.txt"), "2.txt")

    def test_applies_and_undoes(self):
        files = self.files("a.txt", "b.txt", "c.txt")
        options = RenameOptions(name_mask="file[C]", extension_mask="[E]", counter_digits=2)
        result = apply(build_plan(files, options))

        self.assertEqual(result.renamed, 3, result.errors)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "file01.txt")))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "file03.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "a.txt")))
        self.assertEqual(glob.glob(os.path.join(self.dir, "~lin*")), [])

        reverted = revert(result.undo)
        self.assertEqual(reverted.renamed, 3)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "a.txt")))
        self.assertEqual(reverted.undo, [])

    def test_swaps_two_names(self):
        files = self.files("alpha.txt", "beta.txt")
        plan = [
            RenamePlan(files[0], "alpha.txt", "beta.txt", RenameStatus.OK),
            RenamePlan(files[1], "beta.txt", "alpha.txt", RenameStatus.OK),
        ]
        result = apply(plan)
        self.assertEqual(result.renamed, 2, result.errors)
        self.assertEqual(self.read("beta.txt"), "alpha.txt")
        self.assertEqual(self.read("alpha.txt"), "beta.txt")

    def test_apply_does_not_overwrite_and_puts_the_file_back(self):
        files = self.files("a.txt", "b.txt")
        plan = [RenamePlan(files[0], "a.txt", "b.txt", RenameStatus.OK)]
        result = apply(plan)
        self.assertEqual(result.renamed, 0)
        self.assertEqual(len(result.errors), 1)
        self.assertTrue(result.errors[0].startswith("b.txt: "))
        self.assertEqual(self.read("a.txt"), "a.txt")
        self.assertEqual(self.read("b.txt"), "b.txt")
        self.assertEqual(glob.glob(os.path.join(self.dir, "~lin*")), [])

    def test_directories_rename_too(self):
        folder = os.path.join(self.dir, "old")
        os.mkdir(folder)
        result = apply(build_plan([folder], RenameOptions(name_mask="new", extension_mask="")))
        self.assertEqual(result.renamed, 1, result.errors)
        self.assertTrue(os.path.isdir(os.path.join(self.dir, "new")))


if __name__ == "__main__":
    unittest.main()
