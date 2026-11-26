"""The application object and its startup wiring."""

from __future__ import annotations

import os
import sys
import traceback

from gi.repository import Adw, Gio, GLib

from . import APP_ID


class LinCommanderApp(Adw.Application):
    def __init__(self, left_start=None, right_start=None, self_test=False):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self._left_start = left_start
        self._right_start = right_start
        self._self_test = self_test
        self.window = None

    def do_activate(self):
        if self.window is not None:
            self.window.present()
            return
        from .views.dialogs import base as dialogs
        from .views.window import MainWindow

        # Anything unexpected is reported rather than lost, as the Windows app
        # did with its dispatcher handler.
        showing = []

        def report(kind, value, tb):
            traceback.print_exception(kind, value, tb)
            if self._self_test or showing:
                return

            # Later, never from inside whatever failed (it may be drawing).
            def show():
                showing.append(True)
                try:
                    dialogs.warn(self.window, str(value) or kind.__name__)
                except Exception:
                    pass
                finally:
                    showing.clear()
                return False

            GLib.idle_add(show)

        sys.excepthook = report

        self.window = MainWindow(self, self._left_start, self._right_start)
        self.window.present()
        if self._self_test:
            GLib.timeout_add(1500, self._finish_self_test)

    def _finish_self_test(self):
        """Builds the window, exercises a few paths, and quits."""
        try:
            w = self.window
            w.active.mark_all(True)
            w.active.invert_marks()
            w.set_active(w.other)
            w.toggle_hidden()
            w.toggle_hidden()
            w.apply_ui_scale(1.25)
            w.apply_ui_scale(1.0)
            w.apply_theme("light")
            w.apply_theme("dark")
            w.active.show_scratchpad(True)
            w.active.show_scratchpad(False)
            w.refresh_both()
            print("self-test: ok")
        except Exception:
            traceback.print_exc()
            os._exit(1)
        self.window.close()
        self.quit()
        return GLib.SOURCE_REMOVE


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    self_test = "--self-test" in argv
    if self_test:
        argv.remove("--self-test")
    folders = [a for a in argv[1:] if not a.startswith("-") and os.path.isdir(a)]
    left = os.path.abspath(folders[0]) if len(folders) > 0 else None
    right = os.path.abspath(folders[1]) if len(folders) > 1 else None
    app = LinCommanderApp(left_start=left, right_start=right, self_test=self_test)
    return app.run([argv[0]])
