"""The two palettes and every style the app draws itself with, plus the
interface scale.

Ported from DAZ Commander's Themes/Palette.Dark.xaml, Palette.Light.xaml and
Controls.xaml. WPF swapped a resource dictionary under DynamicResource styles;
here the whole stylesheet is regenerated from the palette and the scale and
loaded into one CSS provider, so every widget repaints without being rebuilt.

WPF scaled the window with a LayoutTransform. GTK has nothing like it, so the
scale is applied the long way round: every size in the stylesheet is multiplied
by it, and sizes set in code go through `px()` and are re-applied by
`ui.rescale()` when it changes.
"""

from __future__ import annotations

from gi.repository import Adw, Gdk, Gtk

DARK = {
    "window": "#1E1F22",
    "panel": "#141517",
    "header": "#2B2D31",
    "border": "#3A3D42",
    "border_active": "#4C8DFF",
    "text": "#D6D8DC",
    "text_dim": "#8A8F98",
    "marked": "#FF6B5B",
    "marked_bg": "#2A1D1B",
    "cursor": "#2F5FA8",
    "cursor_inactive": "#2C3E5C",
    "accent": "#4C8DFF",
    "fn_key": "#2B2D31",
    "hover": "#26282D",
    "toggled": "#FF9130",
    "good": "#7AC88A",
}

LIGHT = {
    "window": "#F0F0F3",
    "panel": "#FFFFFF",
    "header": "#E4E6EA",
    "border": "#B9BDC4",
    "border_active": "#1F6FD0",
    "text": "#1B1D20",
    "text_dim": "#63696F",
    "marked": "#C0392B",
    "marked_bg": "#FCE9E6",
    "cursor": "#BBD6F5",
    "cursor_inactive": "#D6E4F5",
    "accent": "#1F6FD0",
    "fn_key": "#E4E6EA",
    "hover": "#D6DAE0",
    "toggled": "#D2691E",
    "good": "#1E7B34",
}

MONO = '"Ubuntu Sans Mono", "Ubuntu Mono", "DejaVu Sans Mono", "Liberation Mono", monospace'

_state = {"theme": "dark", "scale": 1.0}
_provider: Gtk.CssProvider | None = None
_listeners: list = []


def palette() -> dict:
    return LIGHT if _state["theme"] == "light" else DARK


def color(key: str) -> str:
    return palette()[key]


def rgba(key: str) -> Gdk.RGBA:
    value = Gdk.RGBA()
    value.parse(color(key))
    return value


def scale() -> float:
    return _state["scale"]


def px(value: float) -> int:
    """A size in the units the Windows layout used, at the current scale."""
    return max(0, int(round(value * _state["scale"])))


def theme_name() -> str:
    return _state["theme"]


def on_change(callback) -> None:
    """Called after the palette or the scale changes."""
    _listeners.append(callback)


def apply(theme: str | None = None, scale_value: float | None = None) -> None:
    global _provider
    if theme is not None:
        _state["theme"] = "light" if theme == "light" else "dark"
    if scale_value is not None:
        _state["scale"] = scale_value

    # The stock widgets (file choosers, popover menus) follow the same choice.
    try:
        Adw.StyleManager.get_default().set_color_scheme(
            Adw.ColorScheme.FORCE_LIGHT if _state["theme"] == "light" else Adw.ColorScheme.FORCE_DARK
        )
    except Exception:
        pass

    display = Gdk.Display.get_default()
    if display is None:
        return
    if _provider is None:
        _provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            display, _provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )
    _provider.load_from_string(stylesheet())

    for callback in list(_listeners):
        try:
            callback()
        except Exception as error:  # one broken listener must not stop the rest
            print(f"theme listener failed: {error}")


def stylesheet() -> str:
    p = palette()
    s = _state["scale"]

    def u(value: float) -> str:
        return f"{value * s:.2f}px"

    return f"""
/* ============ Base ============ */
window.lc-window, window.lc-dialog, .lc-root {{
  background-color: {p['window']};
  color: {p['text']};
  font-size: {u(12)};
}}
window.lc-window *, window.lc-dialog * {{
  font-size: {u(12)};
}}
.lc-root label {{ color: inherit; }}
.lc-dim {{ color: {p['text_dim']}; }}
.lc-accent-text {{ color: {p['accent']}; }}
.lc-marked-text {{ color: {p['marked']}; }}
.lc-good-text {{ color: {p['good']}; }}
.lc-small, window.lc-window .lc-small, window.lc-dialog .lc-small {{ font-size: {u(11)}; }}
.lc-tiny, window.lc-window .lc-tiny, window.lc-dialog .lc-tiny {{ font-size: {u(10)}; }}
.lc-mono {{ font-family: {MONO}; }}
.lc-bold {{ font-weight: bold; }}
.lc-semibold {{ font-weight: 600; }}

tooltip, tooltip.background {{
  background-color: {p['header']};
  color: {p['text']};
  border: 1px solid {p['border']};
  border-radius: 0;
  box-shadow: none;
}}
tooltip > box {{ padding: {u(5)} {u(8)}; }}
tooltip label {{ color: {p['text']}; font-size: {u(12)}; }}

/* ============ Buttons ============ */
button.lc-button {{
  background-color: {p['header']};
  background-image: none;
  color: {p['text']};
  border: 1px solid {p['border']};
  border-radius: 0;
  box-shadow: none;
  padding: {u(4)} {u(10)};
  min-height: 0;
  min-width: 0;
  outline: none;
  text-shadow: none;
  -gtk-icon-shadow: none;
}}
button.lc-button:hover {{
  background-color: {p['hover']};
  border-color: {p['accent']};
}}
button.lc-button:active, button.lc-button:checked {{
  background-color: {p['accent']};
}}
button.lc-button:disabled {{
  color: {p['text_dim']};
  background-color: {p['header']};
  border-color: {p['border']};
}}
button.lc-button:disabled label {{ color: {p['text_dim']}; }}
button.lc-button label {{ color: inherit; }}
button.lc-fn {{ background-color: {p['fn_key']}; padding: {u(3)} {u(4)}; }}
button.lc-fn:hover {{ background-color: {p['hover']}; }}
button.lc-fn:active {{ background-color: {p['accent']}; }}
button.lc-icon {{ padding: 0; font-size: {u(15)}; font-weight: 600; }}
button.lc-icon label {{ font-size: {u(15)}; font-weight: 600; }}
button.lc-danger, button.lc-danger label {{ color: {p['marked']}; }}
button.lc-toggled {{
  border: 2px solid {p['toggled']};
  color: {p['toggled']};
}}
button.lc-toggled:hover {{ border-color: {p['toggled']}; background-color: {p['hover']}; }}
button.lc-toggled:active {{ background-color: {p['hover']}; }}
.lc-toggled-fg {{ color: {p['toggled']}; }}
button.lc-layout {{ padding: 0 {u(10)}; }}
button.lc-shortcut {{ padding: 0 {u(10)}; }}
button.lc-shortcut.lc-icon-only {{ padding: 0 {u(4)}; }}

/* ============ Text boxes ============ */
entry.lc-entry, text.lc-entry, .lc-entry text {{
  background-color: {p['panel']};
  color: {p['text']};
  caret-color: {p['text']};
}}
entry.lc-entry {{
  border: 1px solid {p['border']};
  border-radius: 0;
  box-shadow: none;
  outline: none;
  padding: {u(2)} {u(3)};
  min-height: 0;
}}
entry.lc-entry:focus-within {{ border-color: {p['accent']}; }}
entry.lc-entry selection, textview.lc-text selection, text selection {{
  background-color: {p['accent']};
  color: #FFFFFF;
}}
entry.lc-entry:disabled {{ color: {p['text_dim']}; }}
entry.lc-entry.lc-padded {{ padding: {u(4)} {u(5)}; }}
entry.lc-rename {{ padding: 0 {u(1)}; margin: 0 {u(4)} 0 0; }}
textview.lc-text, textview.lc-text text {{
  background-color: {p['panel']};
  color: {p['text']};
  caret-color: {p['text']};
}}
textview.lc-scratchpad, textview.lc-scratchpad text {{ font-family: {MONO}; font-size: {u(13)}; }}

/* ============ Check boxes ============ */
checkbutton.lc-check {{ color: {p['text']}; }}
checkbutton.lc-check label {{ color: {p['text']}; margin-left: {u(4)}; }}
checkbutton.lc-check:disabled label {{ color: {p['text_dim']}; }}
checkbutton.lc-check check {{
  background-color: {p['panel']};
  background-image: none;
  border: 1px solid {p['border']};
  border-radius: 0;
  min-width: {u(13)};
  min-height: {u(13)};
  color: {p['accent']};
  box-shadow: none;
  -gtk-icon-size: {u(12)};
}}
checkbutton.lc-check:hover check {{ border-color: {p['accent']}; }}
checkbutton.lc-check check:checked {{
  -gtk-icon-source: -gtk-icontheme("object-select-symbolic");
  background-color: {p['panel']};
  color: {p['accent']};
}}
checkbutton.lc-check:disabled check {{ color: {p['text_dim']}; }}

/* ============ Combo boxes and menus ============ */
menubutton.lc-combo > button, button.lc-combo {{
  background-color: {p['header']};
  background-image: none;
  color: {p['text']};
  border: 1px solid {p['border']};
  border-radius: 0;
  box-shadow: none;
  padding: {u(3)} {u(8)};
  min-height: 0;
}}
menubutton.lc-combo > button:hover, button.lc-combo:hover {{ border-color: {p['accent']}; }}
menubutton.lc-combo > button:checked {{ background-color: {p['header']}; }}
.lc-combo-arrow {{ color: {p['text_dim']}; }}
dropdown.lc-dropdown > button {{
  background-color: {p['header']};
  background-image: none;
  color: {p['text']};
  border: 1px solid {p['border']};
  border-radius: 0;
  box-shadow: none;
  padding: {u(3)} {u(8)};
  min-height: 0;
}}
dropdown.lc-dropdown > button:hover {{ border-color: {p['accent']}; }}
dropdown.lc-dropdown:disabled > button {{ color: {p['text_dim']}; }}

popover.lc-popover > contents, popover.menu > contents, popover > contents {{
  background-color: {p['header']};
  color: {p['text']};
  border: 1px solid {p['border']};
  border-radius: 0;
  box-shadow: 0 2px 6px rgba(0,0,0,0.35);
  padding: {u(3)} 0;
}}
popover > arrow {{ background-color: {p['header']}; border: 1px solid {p['border']}; }}
popover.menu modelbutton, popover modelbutton {{
  color: {p['text']};
  border-radius: 0;
  padding: {u(6)} {u(14)} {u(6)} {u(4)};
  min-height: 0;
}}
popover modelbutton:hover, popover modelbutton:selected {{ background-color: {p['cursor']}; }}
popover modelbutton accelerator {{ color: {p['text_dim']}; margin-left: {u(24)}; }}
popover modelbutton check, popover modelbutton radio {{
  background: none; border: none; box-shadow: none; color: {p['accent']};
}}
popover separator {{ background-color: {p['border']}; margin: {u(4)} {u(4)} {u(4)} {u(24)}; min-height: 1px; }}
popover listview, popover list, popover listview row, popover list row {{
  background-color: transparent;
  color: {p['text']};
}}
popover listview row, popover list row {{ padding: {u(4)} {u(8)}; border-radius: 0; }}
popover listview row:hover, popover list row:hover,
popover listview row:selected, popover list row:selected {{ background-color: {p['cursor']}; }}

popovermenubar.lc-menubar {{
  background-color: {p['header']};
  color: {p['text']};
  border: none;
  box-shadow: none;
  padding: 0;
  min-height: 0;
}}
popovermenubar.lc-menubar > item {{ padding: {u(6)} {u(11)}; border-radius: 0; color: {p['text']}; }}
popovermenubar.lc-menubar > item:hover, popovermenubar.lc-menubar > item:selected {{
  background-color: {p['hover']};
}}

/* ============ Bars ============ */
.lc-bar {{
  background-color: {p['header']};
  border: 1px solid {p['border']};
}}
.lc-bar.lc-drop-target {{ border-color: {p['accent']}; }}
.lc-header-bg {{ background-color: {p['header']}; }}
.lc-strip {{ background-color: {p['header']}; }}
.lc-strip.lc-drop-target {{ background-color: {p['accent']}; }}
.lc-insert-line {{ background-color: {p['accent']}; }}
.lc-insert-before {{ box-shadow: inset {u(3)} 0 0 0 {p['accent']}; }}
.lc-insert-after {{ box-shadow: inset -{u(3)} 0 0 0 {p['accent']}; }}
.lc-insert-above {{ box-shadow: inset 0 {u(3)} 0 0 {p['accent']}; }}
.lc-insert-below {{ box-shadow: inset 0 -{u(3)} 0 0 {p['accent']}; }}
button.lc-menu-item {{
  background: none; border: none; border-radius: 0; box-shadow: none;
  color: {p['text']}; padding: {u(6)} {u(14)} {u(6)} {u(24)}; min-height: 0;
}}
button.lc-menu-item:hover {{ background-color: {p['cursor']}; }}
button.lc-menu-item label {{ color: {p['text']}; }}
entry.lc-fresh {{ caret-color: transparent; }}
.lc-toolbar-message {{ color: {p['accent']}; }}

/* ============ Panes ============ */
.lc-pane {{
  border: {u(3)} solid {p['border']};
  background-color: {p['panel']};
}}
.lc-pane.lc-active {{ border-color: {p['border_active']}; }}
.lc-pane-list, .lc-pane-list > listview, .lc-pane-list listview {{
  background-color: {p['panel']};
  color: {p['text']};
}}
.lc-status {{ background-color: {p['header']}; color: {p['text_dim']}; padding: {u(3)} {u(5)}; }}
.lc-badge {{
  background-color: {p['accent']};
  border-radius: {u(3)};
  padding: {u(4)} {u(8)};
}}
.lc-badge label {{ color: #FFFFFF; font-family: {MONO}; }}

columnview.lc-pane-list {{ border: none; }}
columnview.lc-pane-list > header {{ background-color: {p['header']}; }}
columnview.lc-pane-list > header > button {{
  background-color: {p['header']};
  background-image: none;
  color: {p['text_dim']};
  border: none;
  border-right: 1px solid {p['border']};
  border-bottom: 1px solid {p['border']};
  border-radius: 0;
  box-shadow: none;
  padding: {u(3)} {u(5)};
  min-height: 0;
}}
columnview.lc-pane-list > header > button label {{ font-size: {u(11)}; color: {p['text_dim']}; }}
columnview.lc-pane-list > header > button:hover {{ background-color: {p['hover']}; }}
columnview.lc-pane-list > header > button sort-indicator {{ color: {p['text_dim']}; min-width: {u(10)}; }}
columnview.lc-pane-list > listview > row {{
  padding: 0;
  min-height: 0;
  border-radius: 0;
  background-color: transparent;
  color: {p['text']};
  outline: none;
}}
columnview.lc-pane-list > listview > row:hover {{ background-color: {p['hover']}; }}
columnview.lc-pane-list > listview > row > cell {{ padding: 0; }}
columnview.lc-pane-list .lc-cell {{ padding: {u(1)} {u(3)}; }}
columnview.lc-pane-list .lc-cell.lc-pad-right {{ padding-right: {u(11)}; }}
columnview.lc-pane-list .lc-cell.lc-marked {{ background-color: {p['marked_bg']}; color: {p['marked']}; }}
columnview.lc-pane-list .lc-cell.lc-marked label, columnview.lc-pane-list label.lc-cell.lc-marked {{ color: {p['marked']}; }}
columnview.lc-pane-list > listview > row:selected {{ background-color: {p['cursor_inactive']}; color: {p['text']}; }}
columnview.lc-pane-list.lc-active-list > listview > row:selected {{ background-color: {p['cursor']}; }}
columnview.lc-pane-list > listview > row:selected .lc-cell.lc-marked {{ background-color: transparent; }}
columnview.lc-pane-list label {{ color: inherit; }}
.lc-up-glyph {{ color: inherit; }}

/* the search, rename and picker lists use the same look without the panes' cursor rules */
columnview.lc-list {{ background-color: {p['panel']}; color: {p['text']}; border: none; }}
columnview.lc-list > header > button {{
  background-color: {p['header']}; background-image: none; color: {p['text_dim']};
  border: none; border-right: 1px solid {p['border']}; border-bottom: 1px solid {p['border']};
  border-radius: 0; box-shadow: none; padding: {u(3)} {u(5)}; min-height: 0;
}}
columnview.lc-list > header > button label {{ font-size: {u(11)}; color: {p['text_dim']}; }}
columnview.lc-list > listview {{ background-color: {p['panel']}; }}
columnview.lc-list > listview > row {{ padding: {u(1)} 0; min-height: 0; border-radius: 0; color: {p['text']}; }}
columnview.lc-list > listview > row > cell {{ padding: {u(1)} {u(5)}; min-height: 0; }}
columnview.lc-list > listview > row:hover {{ background-color: {p['hover']}; }}
columnview.lc-list > listview > row:selected {{ background-color: {p['cursor']}; }}
columnview.lc-list label {{ color: inherit; }}
.lc-framed {{ border: 1px solid {p['border']}; background-color: {p['panel']}; }}

gridview.lc-gallery {{ background-color: {p['panel']}; }}
gridview.lc-gallery > child {{
  margin: {u(3)}; border-radius: {u(3)}; border: 1px solid transparent; padding: {u(4)};
}}
gridview.lc-gallery > child:hover {{ background-color: {p['hover']}; }}
gridview.lc-gallery > child:selected {{ background-color: {p['cursor']}; border-color: {p['accent']}; }}
gridview.lc-gallery label {{ color: {p['text']}; font-size: {u(10)}; }}

list.lc-rows {{ background-color: transparent; }}
list.lc-rows > row {{ padding: {u(6)} {u(8)}; border-radius: 0; background-color: transparent; }}
list.lc-rows > row:hover {{ background-color: {p['hover']}; }}

/* ============ Scroll bars ============ */
scrolledwindow.lc-scroll > scrollbar {{
  background-color: {p['panel']};
  border: none;
}}
scrolledwindow.lc-scroll > scrollbar.vertical {{ min-width: {u(22)}; }}
scrolledwindow.lc-scroll > scrollbar.horizontal {{ min-height: {u(22)}; }}
scrolledwindow.lc-scroll > scrollbar slider {{
  background-color: {p['border']};
  border: none;
  border-radius: {u(3)};
  margin: {u(3)};
  min-width: {u(16)};
  min-height: {u(16)};
}}
scrolledwindow.lc-scroll > scrollbar slider:hover {{ background-color: {p['text_dim']}; }}
scrolledwindow.lc-scroll > scrollbar slider:active {{ background-color: {p['accent']}; }}
scrolledwindow.lc-scroll > undershoot, scrolledwindow.lc-scroll > overshoot {{ background: none; }}

/* ============ Sliders ============ */
scale.lc-slider trough {{
  background-color: {p['panel']};
  border: 1px solid {p['border']};
  border-radius: 0;
  min-height: {u(4)};
  min-width: {u(4)};
}}
scale.lc-slider highlight {{ background: none; border: none; }}
scale.lc-slider slider {{
  background-color: {p['accent']};
  background-image: none;
  border: none;
  border-radius: {u(2)};
  box-shadow: none;
  min-width: {u(14)};
  min-height: {u(20)};
  margin: -{u(9)} 0;
}}
scale.lc-slider.vertical slider {{ min-width: {u(20)}; min-height: {u(14)}; margin: 0 -{u(9)}; }}

/* ============ Tabs ============ */
notebook.lc-tabs > header {{ background: none; border: none; box-shadow: none; }}
notebook.lc-tabs > header tab {{
  color: {p['text_dim']}; padding: {u(4)} {u(12)}; border-radius: 0; min-height: 0;
  border: 1px solid transparent;
}}
notebook.lc-tabs > header tab:checked {{
  color: {p['text']}; background-color: {p['header']}; border-color: {p['border']};
  box-shadow: none;
}}
notebook.lc-tabs > header tab label {{ color: inherit; }}
notebook.lc-tabs > stack {{ background: none; }}
notebook.lc-tabs {{ background: none; border: none; }}

/* ============ Progress boxes ============ */
.lc-progress-box {{
  background-color: {p['window']};
  border: 1px solid {p['border']};
  box-shadow: 0 {u(2)} {u(8)} rgba(0,0,0,0.4);
}}
.lc-progress-title {{ background-color: {p['header']}; padding: {u(3)} {u(8)}; }}
progressbar.lc-progress > trough {{
  background-color: {p['panel']};
  border: 1px solid {p['border']};
  border-radius: {u(2)};
  min-height: {u(6)};
}}
progressbar.lc-progress > trough > progress {{
  background-color: {p['accent']};
  border-radius: {u(2)};
  min-height: {u(6)};
}}

/* ============ Calendar ============ */
calendar.lc-calendar {{ background-color: {p['panel']}; color: {p['text']}; border: 1px solid {p['border']}; }}
calendar.lc-calendar > grid > label.day-number:selected {{ background-color: {p['accent']}; color: #FFFFFF; }}
"""
