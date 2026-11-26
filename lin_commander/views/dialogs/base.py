"""The app's own dialog window, and the message and input boxes.

Ported from DAZ Commander's Dialogs/MessageWindow and InputWindow. Each is a
themed window of the app's own rather than a stock one, so it follows the
palette and the interface size, and each runs modally (ui.run_modal), which
is what lets the ported code ask a question and carry on with the answer.
"""

from __future__ import annotations

from gi.repository import Gdk, GLib, Gtk

from .. import theme, ui

APP_TITLE = "Lin Commander"


class Dialog(Gtk.Window):
    """A modal window over the main one. Esc is Cancel; the default button
    answers Enter."""

    def __init__(self, owner: Gtk.Window | None, title: str, width: float = -1,
                 height: float = -1, resizable: bool = False):
        super().__init__()
        self.add_css_class("lc-dialog")
        self.set_title(title)
        self.set_modal(True)
        if owner is not None:
            self.set_transient_for(owner)
        self.set_resizable(resizable)
        self.set_destroy_with_parent(True)
        self.result = None
        self._default: Gtk.Button | None = None
        self._base_size = (width, height)
        self._apply_size()
        ui.on_rescale(self._apply_size)

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._key_pressed)
        self.add_controller(keys)

    def _apply_size(self):
        width, height = self._base_size
        self.set_default_size(theme.px(width) if width > 0 else -1, theme.px(height) if height > 0 else -1)
        if not self.get_resizable() and width > 0:
            self.set_size_request(theme.px(width), -1)

    def set_default_button(self, button: Gtk.Button) -> None:
        self._default = button

    def on_escape(self) -> bool:
        """Esc pressed. Return True when handled; the default closes."""
        self.close()
        return True

    def on_enter(self) -> bool:
        if self._default is not None and self._default.get_sensitive():
            self._default.emit("clicked")
            return True
        return False

    def _key_pressed(self, _controller, keyval, _code, state):
        if keyval == Gdk.KEY_Escape:
            return self.on_escape()
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and not state & (
            Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK
        ):
            focus = self.get_focus()
            # A multi-line box keeps its Enter.
            if isinstance(focus, Gtk.TextView):
                return False
            return self.on_enter()
        return False

    def finish(self, result) -> None:
        self.result = result
        self.close()

    def run(self):
        ui.run_modal(self)
        return self.result

    def buttons_row(self, *buttons: Gtk.Widget, left: Gtk.Widget | None = None) -> Gtk.Widget:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=theme.px(8))
        if left is not None:
            row.append(left)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        row.append(spacer)
        for button in buttons:
            row.append(button)
        return row


def _owner(owner):
    if owner is not None and owner.get_visible():
        return owner
    app = Gtk.Application.get_default() if hasattr(Gtk.Application, "get_default") else None
    if app is not None and app.get_active_window() is not None:
        return app.get_active_window()
    return None


class MessageWindow(Dialog):
    def __init__(self, owner, title: str, message: str, confirm_text: str, askable: bool):
        super().__init__(_owner(owner), title, width=520)
        box = ui.vbox(0)
        ui.margins(box, 20, 18, 20, 16)

        body = ui.label(message, wrap=True)
        body.set_max_width_chars(70)
        body.set_selectable(False)
        box.append(body)

        confirm = ui.button(confirm_text, width=110, focusable=True)
        confirm.connect("clicked", lambda *_: self.finish(True))
        self.set_default_button(confirm)
        buttons = [confirm]
        if askable:
            cancel = ui.button("Cancel", width=110, focusable=True)
            cancel.connect("clicked", lambda *_: self.finish(False))
            buttons.append(cancel)
        row = self.buttons_row(*buttons)
        ui.margins(row, 0, 22, 0, 0)
        box.append(row)
        self.set_child(box)
        self.connect("map", lambda *_: confirm.grab_focus())


def warn(owner, message: str, title: str = APP_TITLE) -> None:
    """Tells the user something. There is nothing to decide."""
    MessageWindow(owner, title, message, "OK", askable=False).run()


def confirm(owner, message: str, title: str, confirm_text: str = "OK") -> bool:
    """Asks the user to confirm. True means they did."""
    return MessageWindow(owner, title, message, confirm_text, askable=True).run() is True


class InputWindow(Dialog):
    def __init__(self, owner, title: str, prompt: str, initial: str, select_length: int):
        super().__init__(_owner(owner), title, width=560)
        box = ui.vbox(0)
        ui.margins(box, 14, 14, 14, 14)

        prompt_label = ui.label(prompt, wrap=True)
        ui.margins(prompt_label, 0, 0, 0, 8)
        box.append(prompt_label)

        self.entry = ui.entry(initial, mono=True, padded=True)
        self.entry.connect("activate", lambda *_: self.finish(self.entry.get_text()))
        box.append(self.entry)

        ok = ui.button("OK", width=90, focusable=True)
        ok.connect("clicked", lambda *_: self.finish(self.entry.get_text()))
        cancel = ui.button("Cancel", width=90, focusable=True)
        cancel.connect("clicked", lambda *_: self.finish(None))
        self.set_default_button(ok)
        row = self.buttons_row(ok, cancel)
        ui.margins(row, 0, 14, 0, 0)
        box.append(row)
        self.set_child(box)

        def focus(*_):
            self.entry.grab_focus()
            length = len(initial)
            # select_length < 0 means "select everything"
            end = length if select_length < 0 else min(select_length, length)
            GLib.idle_add(lambda: (self.entry.select_region(0, end), False)[1])

        self.connect("map", focus)


def ask(owner, title: str, prompt: str, initial: str = "", select_length: int = -1) -> str | None:
    """The entered text, or None if the dialog was cancelled."""
    return InputWindow(owner, title, prompt, initial, select_length).run()
