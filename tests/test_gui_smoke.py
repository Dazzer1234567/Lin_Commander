"""Builds the real window under Xvfb and drives it.

The other suites cover behaviour with no display. This one exists to catch the
things only a realised widget tree shows: CSS that fails to parse, a factory
that crashes on bind, an action name that does not resolve, a dialog that will
not construct.

Skipped automatically when Xvfb is unavailable.
"""

import os
import shutil
import subprocess
import sys
import textwrap

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

pytestmark = pytest.mark.skipif(
    shutil.which("xvfb-run") is None, reason="xvfb-run is not installed"
)


def run_in_gui(body: str, *args: str) -> subprocess.CompletedProcess:
    """Runs `body` inside a real GTK application, under a throwaway X server.

    A subprocess is the only honest way to do this: GTK can be initialised once
    per process, and a crash in the widget tree would take pytest with it.
    """
    script = textwrap.dedent(
        f"""
        import os, sys
        sys.path.insert(0, {ROOT!r})
        import lin_commander
        from gi.repository import GLib
        from lin_commander.app import LinCommanderApp

        ARGS = sys.argv[1:]
        app = LinCommanderApp(
            left_start=ARGS[0] if ARGS else None,
            right_start=ARGS[1] if len(ARGS) > 1 else None,
        )

        def settle(rounds=500):
            '''Lets GTK finish laying out and repainting.

            Widget geometry only updates once control returns to the main loop,
            so anything measuring a width must pump it first.
            '''
            context = GLib.MainContext.default()
            for _ in range(rounds):
                if not context.pending():
                    break
                context.iteration(False)

        def body():
            state, window = app.state, app.window
{textwrap.indent(textwrap.dedent(body), " " * 12)}

        def go():
            try:
                body()
                print("SMOKE-OK")
            except Exception:
                import traceback
                traceback.print_exc()
                app.quit()
                os._exit(1)
            app.quit()
            return GLib.SOURCE_REMOVE

        GLib.timeout_add(700, go)
        app.run([sys.argv[0]])
        """
    )
    return subprocess.run(
        [
            "xvfb-run", "-a", "-s", "-screen 0 1400x900x24",
            "env", "GDK_BACKEND=x11", "GTK_A11Y=none", "GSK_RENDERER=cairo",
            sys.executable, "-c", script, *args,
        ],
        capture_output=True,
        text=True,
        timeout=180,
        cwd=ROOT,
    )


def expect_ok(result: subprocess.CompletedProcess):
    combined = result.stdout + result.stderr
    assert "SMOKE-OK" in combined, f"failed:\n{combined}"
    assert "Traceback" not in combined, f"traceback:\n{combined}"
    return combined


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    root = tmp_path_factory.mktemp("demo")
    (root / "Projects" / "src").mkdir(parents=True)
    (root / "Projects" / "src" / "main.py").write_bytes(b"x" * 4000)
    (root / "notes.txt").write_bytes(b"n" * 1200)
    (root / "photo2.jpg").write_bytes(b"p" * 4500)
    (root / "photo10.jpg").write_bytes(b"p" * 9000)
    (root / ".hidden").write_text("h")
    os.symlink("notes.txt", root / "alias.txt")
    subprocess.run(
        ["zip", "-qr", str(root / "backup.zip"), "Projects"], cwd=root, check=True
    )
    return str(root)


def test_window_builds_and_lists_files(demo):
    """Catches CSS parse errors and cell-factory crashes."""
    out = expect_ok(run_in_gui(
        """
        names = [i.name for i in state.left.items]
        assert "notes.txt" in names, names
        assert ".hidden" not in names, "hidden files must start out hidden"
        # Folders above files, then natural ordering within each group.
        assert names[0] == "Projects", names
        assert names.index("photo2.jpg") < names.index("photo10.jpg"), names
        print("NAMES", names)
        """,
        demo,
    ))
    assert "NAMES" in out


def test_marking_paints_and_counts(demo):
    out = expect_ok(run_in_gui(
        """
        left = state.left
        rows = left.items
        left.select_paths({rows[1].path, rows[2].path})
        left.toggle_mark()
        assert len(left.marked) == 2, left.marked
        assert rows[1].marked and rows[2].marked
        view = window.pane_view("left")
        assert "2 marked" in view.marked_label.get_text(), view.marked_label.get_text()

        left.toggle_mark()  # the same press reverses it
        assert left.marked == set()
        assert not rows[1].marked and not rows[2].marked
        # The cursor is still on those rows, so the footer falls back to
        # reporting it rather than going blank (PaneView.swift:363-367).
        assert "under cursor" in view.marked_label.get_text(), view.marked_label.get_text()

        left.deselect_all()
        assert not view.marked_label.get_visible()
        """,
        demo,
    ))


def test_every_action_resolves_and_fires(demo):
    """A typo in an action name only shows up when something activates it."""
    expect_ok(run_in_gui(
        """
        from lin_commander.views import actions
        harmless = [
            "select-all", "invert-selection", "deselect-all",
            "mark-all", "invert-marks", "unmark-all",
            "go-home", "go-up", "go-back", "go-forward",
            "switch-pane", "swap", "sync", "fit", "refresh",
            "toggle-hidden", "copy-name", "copy-path", "undo",
            "add-bookmark-here", "link", "remove-all-links", "filter",
        ]
        for name in harmless:
            action = window.lookup_action(name)
            assert action is not None, f"missing action: {name}"
            if action.get_enabled():
                action.activate(None)
        # Every accelerator must name an action that exists.
        for full_name in actions.ACCELS:
            scope, _, short = full_name.partition(".")
            if scope == "win":
                assert window.lookup_action(short) is not None, full_name
        """,
        demo,
    ))


def test_dialogs_construct(demo):
    """Each dialog is built for real; none is ever answered."""
    expect_ok(run_in_gui(
        """
        from lin_commander.views import actions, dialogs
        left = state.left
        left.select_all()
        items = left.items

        dialogs.show_new_folder(window, left.directory, lambda name: None)
        dialogs.show_rename(window, items[0], lambda item, name: None)
        dialogs.show_trash_confirm(window, items, lambda items: None)
        dialogs.show_conflict(
            window, items[0].path, items[1].path, lambda decision, all_: None
        )
        dialogs.show_errors(window, ["something went wrong"])
        dialogs.show_bookmarks(window, state.bookmarks)
        archive = [i for i in items if i.name == "backup.zip"][0]
        dialogs.show_peek(window, archive)
        actions.show_shortcuts(window)
        """,
        demo,
    ))


def test_archive_browsing_in_the_live_window(demo):
    expect_ok(run_in_gui(
        """
        import os
        left = state.left
        archive = os.path.join(left.directory, "backup.zip")
        left.enter_archive(archive)
        assert left.is_inside_archive
        assert [i.name for i in left.items] == ["Projects"], left.items

        view = window.pane_view("left")
        assert view.readonly_box.get_visible(), "read-only badge must show"

        left.open({left.items[0].path})
        left.open({i.path for i in left.items if i.name == "src"})
        assert [i.name for i in left.items] == ["main.py"]
        assert left.items[0].is_virtual

        # The breadcrumb runs through the archive as one continuous route.
        labels = [c.label for c in left.crumbs]
        assert labels[-3:] == ["backup.zip", "Projects", "src"], labels

        left.go_up(); left.go_up(); left.go_up()
        assert not left.is_inside_archive
        assert {i.name for i in left.selected_items} == {"backup.zip"}
        """,
        demo,
    ))


def test_filter_bar_opens_and_filters(demo):
    expect_ok(run_in_gui(
        """
        view = window.pane_view("left")
        view.open_filter()
        assert view.filter_revealer.get_reveal_child()
        view.filter_entry.set_text("photo")
        names = [i.name for i in state.left.items]
        assert sorted(names) == ["photo10.jpg", "photo2.jpg"], names
        view.close_filter()
        assert state.left.filter_text == ""
        assert len(state.left.items) > 2
        """,
        demo,
    ))


def test_fit_gives_both_panes_the_same_width(demo):
    expect_ok(run_in_gui(
        """
        settle()
        window.fit_panes()
        settle()  # the new position only reaches the panes after a layout pass
        left_width = window.left_pane.get_width()
        right_width = window.right_pane.get_width()
        # Allow a pixel or two for integer division of an odd remainder.
        assert abs(left_width - right_width) <= 2, (left_width, right_width)
        """,
        demo,
    ))


def test_sorting_by_a_column_keeps_folders_on_top(demo):
    """The clicked header slots between folders-first and the tie-break."""
    expect_ok(run_in_gui(
        """
        from gi.repository import Gtk
        view = window.pane_view("left")
        column = view.column_view.get_columns()[2]  # Size
        view.column_view.sort_by_column(column, Gtk.SortType.DESCENDING)
        items = state.left.items
        folders = [i.name for i in items if i.navigable]
        assert [i.name for i in items][:len(folders)] == folders, [i.name for i in items]
        files = [i for i in items if not i.navigable]
        sizes = [i.size for i in files]
        assert sizes == sorted(sizes, reverse=True), sizes
        """,
        demo,
    ))
