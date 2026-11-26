"""Asks for a login to another computer's shared folders, and keeps asking until
one works or the user gives up.

Ported from DAZ Commander's Dialogs/LoginWindow. The login is handed to GVfs
(network.mount), and a remembered one is kept in the desktop's keyring.
"""

from __future__ import annotations

from gi.repository import Gtk

from ...models import network
from .. import ui
from .base import Dialog


class LoginWindow(Dialog):
    def __init__(self, owner, computer: str, problem: str, whole_drive: bool):
        super().__init__(owner, f"Log in to {computer}", width=460)

        box = ui.vbox(0)
        ui.margins(box, 14, 14, 14, 14)

        prompt = ui.label(
            f"Log in to {computer} to see its shared folders.\n\n"
            "For an account on that PC, put the PC's name in front:\n"
            f"      {computer}\\yourname\n"
            "A Microsoft account is its email address. On a Linux PC, its user name will do.",
            wrap=True)
        prompt.set_max_width_chars(1)  # wrap to the window's width, not the text's
        ui.margins(prompt, 0, 0, 0, 4)
        box.append(prompt)

        # Windows says only "Access is denied" when the password was right but the
        # drive is closed to logins from other computers, which reads as if the
        # password were wrong.
        if whole_drive and problem == network.describe(network.ACCESS_DENIED):
            problem += ("\n\nA whole drive opens only for an administrator of that PC, and only once "
                        "that PC allows administrators in over the network. See \"Whole drives\" "
                        "in the README.")

        self.problem = ui.label(problem, css=("lc-marked-text",), wrap=True)
        self.problem.set_max_width_chars(1)
        ui.margins(self.problem, 0, 0, 0, 4)
        self.problem.set_visible(len(problem) > 0)
        box.append(self.problem)

        user_label = ui.label("User name", css=("lc-dim",))
        ui.margins(user_label, 0, 8, 0, 3)
        box.append(user_label)
        self.user_box = ui.entry(padded=True)
        box.append(self.user_box)

        password_label = ui.label("Password", css=("lc-dim",))
        ui.margins(password_label, 0, 8, 0, 3)
        box.append(password_label)
        self.password_box = Gtk.PasswordEntry()
        self.password_box.add_css_class("lc-entry")
        self.password_box.add_css_class("lc-padded")
        box.append(self.password_box)

        self.remember_box = ui.check("Remember this login on this PC", True)
        ui.margins(self.remember_box, 0, 10, 0, 0)
        box.append(self.remember_box)
        note = ui.label("Kept in the desktop's keyring, where it can be removed.",
                        css=("lc-dim", "lc-small"), wrap=True)
        ui.margins(note, 20, 2, 0, 0)
        box.append(note)

        ok = ui.button("OK", width=90, focusable=True, on_click=lambda: self.finish(True))
        cancel = ui.button("Cancel", width=90, focusable=True, on_click=lambda: self.finish(False))
        self.set_default_button(ok)
        row = self.buttons_row(ok, cancel)
        ui.margins(row, 0, 14, 0, 0)
        box.append(row)
        self.set_child(box)

        self.connect("map", lambda *_: self.user_box.grab_focus())


def split_user(user: str) -> tuple[str | None, str]:
    """"PC\\name" is a user on that PC, "DOMAIN\\name" one of the domain:
    (domain, name). A name alone has no domain."""
    if "\\" in user:
        domain, name = user.split("\\", 1)
        return (domain or None), name
    return None, user


def log_in(owner, remote: str, computer: str, error: str) -> bool:
    """Logs in to a share, or to the computer itself, asking for a user name and
    password.

    remote: //server or //server/share. computer: what to call the computer
    when asking. error: what went wrong the first time, shown above the boxes.
    True once connected; False if the user cancelled."""
    user = ""

    while True:
        whole_drive = network.is_drive_share(network.last_name(remote))
        dialog = LoginWindow(owner, computer, network.describe(error), whole_drive)
        dialog.user_box.set_text(user)
        if dialog.run() is not True:
            return False

        user = dialog.user_box.get_text().strip()
        password = dialog.password_box.get_text()
        remember = dialog.remember_box.get_active()
        domain, name = split_user(user)

        error = network.mount(remote, user=name, domain=domain, password=password, remember=remember)
        if error is None:
            return True
