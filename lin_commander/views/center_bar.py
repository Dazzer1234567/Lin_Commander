"""The vertical strip between the two panes, ported from CenterBar.swift.

It holds the actions that are inherently *about* both panes, where a left/right
arrow says which way things travel. Clicks here deliberately do not change which
pane is active — every button is `can_focus=False` and nothing installs a focus
controller — so pressing Copy sends from the pane you were working in, not from
whichever one you touched last.
"""

from __future__ import annotations

from gi.repository import Gtk

from ..models.pane import LEFT
from . import icons

WIDTH = 56


class CenterBar(Gtk.Box):
    __gtype_name__ = "LcCenterBar"

    def __init__(self, state):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.state = state
        self.add_css_class("lc-center-bar")
        self.set_size_request(WIDTH, -1)
        self.set_valign(Gtk.Align.CENTER)

        self._directional = []

        self.copy_button = self._button(
            "arrow.right.doc.on.clipboard", "Copy", directional=True,
            on_click=lambda: state.copy_to_other_pane(),
        )
        self.move_button = self._button(
            "arrow.right.square", "Move", directional=True,
            on_click=lambda: state.move_to_other_pane(),
        )
        self.unzip_button = self._button(
            "arrow.up.bin", "Unzip", directional=True,
            on_click=lambda: state.extract_to_other_pane(),
        )

        separator = Gtk.Separator()
        separator.set_margin_start(8)
        separator.set_margin_end(8)
        self.append(separator)

        self._button(
            "arrow.left.arrow.right", "Swap",
            tooltip="Swap the two panes — Ctrl+U",
            on_click=lambda: state.swap_panes(),
        )
        self._button(
            "equal.square", "Same",
            tooltip="Point the other pane at this folder — Ctrl+Shift+=",
            on_click=lambda: state.sync_other_pane_to_active(),
        )
        self._button(
            "rectangle.split.2x1", "Fit",
            tooltip="Give both panes the same width — Ctrl+Alt+=",
            on_click=lambda: state.fit_panes(),
        )

        state.connect("changed", lambda *_: self.refresh())
        state.connect("active-side-changed", lambda *_: self.refresh())
        self.refresh()

    def _button(self, symbol, title, on_click, tooltip=None, directional=False):
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        image = icons.image(symbol, 15)
        content.append(image)
        label = Gtk.Label(label=title)
        label.add_css_class("lc-tiny")
        content.append(label)

        button = Gtk.Button(child=content)
        button.add_css_class("lc-center-button")
        button.set_size_request(44, 36)
        # Not focusable, so clicking never steals the active pane.
        button.set_can_focus(False)
        if tooltip:
            button.set_tooltip_text(tooltip)
        button.connect("clicked", lambda *_: on_click())
        self.append(button)

        if directional:
            self._directional.append((button, label, title))
        return button

    # Which key each directional action answers to, and how to describe it.
    _DIRECTIONAL = {
        "Copy": ("Copy", "F5"),
        "Move": ("Move", "F6"),
        "Unzip": ("Extract", "Ctrl+E"),
    }

    def refresh(self):
        """The direction marker points the way files travel and flips when the
        other pane becomes active (CenterBar.swift:16, :92).

        The Swift mirrored the glyph with scaleEffect(x: -1). GTK has no
        equivalent that reliably mirrors a symbolic icon, so the arrow moves
        into the label — which also reads correctly at this size, where a
        flipped 15px glyph would be near-impossible to tell apart.
        """
        points_right = self.state.active_side == LEFT
        where = "right" if points_right else "left"

        for button, label, title in self._directional:
            verb, key = self._DIRECTIONAL[title]
            label.set_text(f"{title} ▸" if points_right else f"◂ {title}")
            button.set_tooltip_text(f"{verb} to the {where} pane — {key}")

        has_operands = bool(self.state.operands)
        self.copy_button.set_sensitive(has_operands)
        self.move_button.set_sensitive(has_operands)
        self.unzip_button.set_sensitive(self.state.can_extract)
