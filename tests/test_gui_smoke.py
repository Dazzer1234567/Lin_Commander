"""Builds the real window and drives it, in a child process: the app's main
loop cannot share a process with the test runner. Skipped without a display."""

import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
HAS_DISPLAY = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def run(script: str) -> str:
    result = subprocess.run([sys.executable, os.path.join(HERE, "gui", script)],
                            capture_output=True, text=True, timeout=90)
    return result.stdout + result.stderr


@unittest.skipUnless(HAS_DISPLAY, "needs a display")
class GuiSmokeTests(unittest.TestCase):
    def check(self, output: str):
        self.assertIn("PASS", output)
        self.assertNotIn("FAIL", output, output)
        self.assertNotIn("Traceback", output, output)
        self.assertNotIn("CRITICAL", output, output)

    def test_commands(self):
        self.check(run("drive_commands.py"))

    def test_keys(self):
        self.check(run("drive_keys.py"))

    def test_self_test(self):
        env = dict(os.environ, XDG_CONFIG_HOME=os.path.join(HERE, "gui", ".cfg-test"))
        result = subprocess.run([sys.executable, "-m", "lin_commander", "--self-test"], capture_output=True,
                                text=True, timeout=90, cwd=os.path.dirname(HERE), env=env)
        self.assertIn("self-test: ok", result.stdout)
        self.assertNotIn("CRITICAL", result.stderr)


if __name__ == "__main__":
    unittest.main()
