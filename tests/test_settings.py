"""Settings, workspaces and shortcuts - ported from the DAZ Commander tests
ThemeSurvivesARoundTrip, ABadThemeNameCostsNothingElse,
SettingsGoPortableOnlyWhenAFileIsBesideTheExe,
ShortcutsTakeFilesOnlyWhenTheyCanRunThem, IconSizeStaysWithinTheButton and
DroppedFilesAreQuotedOnTheCommandLine."""

import json
import os
import stat
import tempfile
import unittest

from lin_commander.models import settings
from lin_commander.models.settings import AppSettings, CenterItem, Shortcut, Workspace


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "settings.json")

    def tearDown(self):
        self.dir.cleanup()

    def test_theme_survives_a_round_trip(self):
        s = AppSettings.load(self.path)
        s.theme = settings.THEME_LIGHT
        s.workspaces[0].buttons.append(Shortcut(label="Docs", target="/tmp", row=0))
        s.save()
        again = AppSettings.load(self.path)
        self.assertEqual(again.theme, "light")
        self.assertEqual(again.workspaces[0].buttons[0].label, "Docs")
        with open(self.path) as handle:
            self.assertEqual(json.load(handle)["theme"], "light")

    def test_a_bad_theme_name_costs_nothing_else(self):
        data = {"theme": "purple", "workspaces": [{"name": "Admin", "buttons": [{"label": "x", "target": "/"}]}],
                "active_workspace": "Admin"}
        with open(self.path, "w") as handle:
            json.dump(data, handle)
        loaded = AppSettings.load(self.path)
        self.assertEqual(loaded.theme, "dark")
        self.assertEqual(loaded.workspaces[0].name, "Admin")
        self.assertEqual(len(loaded.workspaces[0].buttons), 1)

    def test_corrupt_file_is_kept_aside(self):
        with open(self.path, "w") as handle:
            handle.write("{ not json")
        loaded = AppSettings.load(self.path)
        self.assertEqual(loaded.workspaces[0].name, "General")
        self.assertTrue(os.path.isfile(self.path + ".bad"))

    def test_defaults_seed_the_centre_strip_once(self):
        s = AppSettings.load(self.path)
        self.assertEqual([c.command for c in s.center_bar], settings.BUILT_INS)
        s.center_bar = [c for c in s.center_bar if c.command != settings.VOLUME]
        s.save()
        again = AppSettings.load(self.path)
        # removed stays removed
        self.assertNotIn(settings.VOLUME, [c.command for c in again.center_bar])

    def test_scale_goes_to_the_nearest_rung(self):
        with open(self.path, "w") as handle:
            json.dump({"ui_scale": 1.1}, handle)
        self.assertEqual(AppSettings.load(self.path).ui_scale, 1.0)
        self.assertEqual(settings.nearest_scale(1.4), 1.5)

    def test_settings_go_portable_only_when_a_file_is_beside_the_program(self):
        app_dir = os.path.join(self.dir.name, "app")
        user_dir = os.path.join(self.dir.name, "user")
        os.makedirs(app_dir)
        self.assertEqual(settings.resolve(app_dir, user_dir), os.path.join(user_dir, "settings.json"))
        open(os.path.join(app_dir, "settings.json"), "w").close()
        self.assertEqual(settings.resolve(app_dir, user_dir), os.path.join(app_dir, "settings.json"))


class ShortcutTests(unittest.TestCase):
    def test_shortcuts_take_files_only_when_they_can_run_them(self):
        with tempfile.TemporaryDirectory() as folder:
            script = os.path.join(folder, "tool")
            with open(script, "w") as handle:
                handle.write("#!/bin/sh\n")
            os.chmod(script, os.stat(script).st_mode | stat.S_IXUSR)
            self.assertTrue(Shortcut.accepts_files(script))
            self.assertTrue(Shortcut.accepts_files("/x/app.desktop"))
            self.assertTrue(Shortcut.accepts_files("/x/run.sh"))
            self.assertFalse(Shortcut.accepts_files("/x/report.pdf"))
            self.assertFalse(Shortcut.accepts_files(folder))
            self.assertTrue(Shortcut.is_application("/x/app.desktop"))
            self.assertFalse(Shortcut.is_application("/x/notes.txt"))

    def test_icon_size_stays_within_the_button(self):
        s = Shortcut()
        self.assertEqual(s.icon_size_within(36), 30)
        s.icon_size = 100
        self.assertEqual(s.icon_size_within(36), 36)
        s.icon_size = 2
        self.assertEqual(s.icon_size_within(36), 12)
        self.assertEqual(Shortcut(icon_size=40).icon_size_within(5), 12)

    def test_dropped_files_are_separate_arguments(self):
        s = Shortcut(target="/usr/bin/tool", arguments="--new-window")
        self.assertEqual(s.argv_for(["/a b/c d.txt", "/e"]), ["--new-window", "/a b/c d.txt", "/e"])
        self.assertEqual(Shortcut(target="/t").argv_for(["/x y"]), ["/x y"])

    def test_buttons_on_a_removed_row_fall_back_to_the_last(self):
        w = Workspace(name="W", buttons=[Shortcut(label="a", row=0), Shortcut(label="b", row=5)], shortcut_rows=2)
        self.assertEqual([b.label for b in w.buttons_on_row(1)], ["b"])

    def test_centre_item_gains_a_look(self):
        item = CenterItem.for_command(settings.MATCH)
        self.assertEqual(item.look.label, "Match panes")
        self.assertFalse(item.look.show_label)


if __name__ == "__main__":
    unittest.main()
