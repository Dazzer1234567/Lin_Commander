"""The application object and its startup wiring."""

from __future__ import annotations

import os
import sys

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import APP_ID
from .models.state import AppState
from .views import actions
from .views.window import MainWindow


class LinCommanderApp(Adw.Application):
    def __init__(self, left_start=None, right_start=None, self_test=False):
        super().__init__(
            application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE
        )
        self._left_start = left_start
        self._right_start = right_start
        self._self_test = self_test
        self.state = None
        self.window = None

    def do_command_line(self, command_line):
        self.activate()
        return 0

    def do_startup(self):
        Adw.Application.do_startup(self)
        _load_css()

    def do_activate(self):
        if self.window is not None:
            self.window.present()
            return

        self.state = AppState(self._left_start, self._right_start)
        self.window = MainWindow(self, self.state)
        actions.install(self, self.window, self.state)
        self.window.present()

        if self._self_test:
            GLib.timeout_add(1200, self._finish_self_test)

    def _finish_self_test(self):
        """Builds the window, exercises a few paths, and quits — enough to catch
        tracebacks and CSS warnings without a human watching.
        """
        try:
            pane = self.state.active
            pane.select_all()
            pane.toggle_mark()
            pane.invert_marks()
            pane.unmark_all()
            self.state.toggle_active_side()
            self.state.toggle_hidden()
            self.state.toggle_hidden()
            self.window.fit_panes()
            self.state.refresh_both()
            print("self-test: ok")
        except Exception:
            import traceback

            traceback.print_exc()
            self.quit()
            os._exit(1)
        self.quit()
        return GLib.SOURCE_REMOVE


def _load_css():
    provider = Gtk.CssProvider()
    css_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "style.css")
    provider.load_from_path(css_path)
    display = Gdk.Display.get_default()
    if display is not None:
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)

    self_test = "--self-test" in argv
    if self_test:
        argv.remove("--self-test")

    # Any folder paths given on the command line open in the two panes.
    folders = [a for a in argv[1:] if not a.startswith("-") and os.path.isdir(a)]
    left = os.path.abspath(folders[0]) if len(folders) > 0 else None
    right = os.path.abspath(folders[1]) if len(folders) > 1 else None

    app = LinCommanderApp(left_start=left, right_start=right, self_test=self_test)
    return app.run([argv[0]])
