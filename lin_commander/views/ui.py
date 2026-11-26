"""Small widget helpers shared by the window and the dialogs.

The interface scale is applied by recording each size set in code against the
widget it belongs to, so `rescale()` can set it again at a new scale. Fonts
and paddings scale through the stylesheet (theme.py).
"""

from __future__ import annotations

import re
import weakref

import gi

gi.require_version("Rsvg", "2.0")
gi.require_version("Graphene", "1.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import GLib, GObject, Gdk, GdkPixbuf, Graphene, Gtk, Rsvg  # noqa: E402

from . import theme  # noqa: E402

# ================= Scaled sizes =================

_sized: "weakref.WeakKeyDictionary[Gtk.Widget, tuple[float, float]]" = weakref.WeakKeyDictionary()
_rescalers: list = []


def size(widget: Gtk.Widget, width: float = -1, height: float = -1) -> Gtk.Widget:
    """Sets a widget's size request in layout units, and remembers it so a
    change of interface size can set it again."""
    _sized[widget] = (width, height)
    widget.set_size_request(
        theme.px(width) if width >= 0 else -1, theme.px(height) if height >= 0 else -1
    )
    return widget


def on_rescale(callback) -> None:
    """For sizes that are not a widget's size request: column widths, margins."""
    _rescalers.append(callback)


def rescale() -> None:
    for widget, (width, height) in list(_sized.items()):
        widget.set_size_request(
            theme.px(width) if width >= 0 else -1, theme.px(height) if height >= 0 else -1
        )
        if isinstance(widget, Glyph):
            widget.queue_resize()
    for callback in list(_rescalers):
        try:
            callback()
        except Exception as error:
            print(f"rescale callback failed: {error}")


def margins(widget: Gtk.Widget, left=0, top=0, right=0, bottom=0) -> Gtk.Widget:
    def apply():
        widget.set_margin_start(theme.px(left))
        widget.set_margin_top(theme.px(top))
        widget.set_margin_end(theme.px(right))
        widget.set_margin_bottom(theme.px(bottom))

    apply()
    ref = weakref.ref(widget)
    on_rescale(lambda: ref() is not None and apply())
    return widget


# ================= Vector glyphs =================

# The app's own drawings, as SVG with the colour left as {c}. Fill glyphs are
# traced from the files in buttons/; stroke glyphs are WPF path data on a
# 24-unit canvas, which SVG path syntax reads unchanged.

GEAR = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="-0.05 288.55 8.5 8.5">'
    '<path fill="{c}" fill-rule="nonzero" d="M 3.7041666,288.7979 a 0.26460976,0.26460976 0 0 0 -0.2511475,0.18087 l -0.2687174,0.80615 c -0.1084927,0.0382 -0.2146168,0.082 -0.3183269,0.13178 l -0.7601602,-0.37982 a 0.26460976,0.26460976 0 0 0 -0.3054077,0.0496 l -0.7482748,0.74827 a 0.26460976,0.26460976 0 0 0 -0.049609,0.30541 l 0.379305,0.75861 c -0.049895,0.10423 -0.094048,0.21083 -0.1322917,0.31988 l -0.80511879,0.26871 a 0.26460976,0.26460976 0 0 0 -0.18086751,0.25115 v 1.05833 a 0.26460976,0.26460976 0 0 0 0.18086751,0.25115 l 0.80770259,0.26924 c 0.038069,0.10784 0.081782,0.21314 0.1312582,0.31625 l -0.3808553,0.76172 a 0.26460976,0.26460976 0 0 0 0.049609,0.3054 l 0.7482748,0.74879 a 0.26460976,0.26460976 0 0 0 0.3054077,0.0496 l 0.7601602,-0.38033 c 0.1036035,0.0495 0.209454,0.0932 0.3178101,0.13125 l 0.2692342,0.80719 a 0.26460976,0.26460976 0 0 0 0.2511475,0.18087 h 1.0583333 a 0.26460976,0.26460976 0 0 0 0.2511476,-0.18087 l 0.2692341,-0.80874 c 0.1075521,-0.0379 0.2128936,-0.0815 0.3157429,-0.13074 l 0.7622276,0.38137 a 0.26460976,0.26460976 0 0 0 0.3054074,-0.0496 l 0.748275,-0.74879 a 0.26460976,0.26460976 0 0 0 0.049609,-0.3054 l -0.3798218,-0.75965 c 0.049789,-0.10387 0.093561,-0.21018 0.1317749,-0.31884 L 8.0222491,293.548 a 0.26460976,0.26460976 0 0 0 0.1808676,-0.25115 v -1.05833 a 0.26460976,0.26460976 0 0 0 -0.1808676,-0.25115 l -0.806669,-0.26871 c -0.038193,-0.10832 -0.082077,-0.21427 -0.1317747,-0.31781 l 0.3803385,-0.76068 a 0.26460976,0.26460976 0 0 0 -0.049609,-0.30541 l -0.748275,-0.74827 a 0.26460976,0.26460976 0 0 0 -0.3054074,-0.0496 l -0.7580934,0.37878 c -0.1045763,-0.05 -0.2115013,-0.094 -0.3209105,-0.13229 l -0.2682007,-0.8046 a 0.26460976,0.26460976 0 0 0 -0.251148,-0.18088 z m 0.190686,0.52917 h 0.6769613 l 0.245463,0.73691 a 0.26460976,0.26460976 0 0 0 0.1757,0.17001 c 0.1722022,0.0512 0.3388331,0.11967 0.4971272,0.20464 a 0.26460976,0.26460976 0 0 0 0.243396,0.004 l 0.6934978,-0.34675 0.4785236,0.47852 -0.3482991,0.6966 a 0.26460976,0.26460976 0 0 0 0.00362,0.24391 c 0.084769,0.15725 0.1537229,0.32244 0.2051555,0.49351 a 0.26460976,0.26460976 0 0 0 0.1694987,0.17519 l 0.738456,0.24598 v 0.67696 l -0.7379393,0.24598 a 0.26460976,0.26460976 0 0 0 -0.1694987,0.17518 c -0.051373,0.1714 -0.1203285,0.337 -0.2051555,0.49454 a 0.26460976,0.26460976 0 0 0 -0.00362,0.24392 l 0.3477824,0.69556 -0.4785236,0.47904 -0.6981486,-0.34933 a 0.26460976,0.26460976 0 0 0 -0.2439128,0.004 c -0.1566825,0.0843 -0.3210488,0.15287 -0.4914429,0.20412 a 0.26460976,0.26460976 0 0 0 -0.175183,0.1695 l -0.2464967,0.74052 H 3.8948526 l -0.2464967,-0.73949 a 0.26460976,0.26460976 0 0 0 -0.175183,-0.17001 c -0.1710385,-0.0511 -0.3367447,-0.11916 -0.4940265,-0.20361 a 0.26460976,0.26460976 0 0 0 -0.243396,-0.004 l -0.6960816,0.3483 -0.4785238,-0.47904 0.3488159,-0.69763 a 0.26460976,0.26460976 0 0 0 -0.00362,-0.24391 c -0.08452,-0.15682 -0.1532676,-0.32191 -0.2046387,-0.49248 a 0.26460976,0.26460976 0 0 0 -0.1694987,-0.17467 l -0.73948973,-0.24649 v -0.67696 l 0.73742263,-0.24598 a 0.26460976,0.26460976 0 0 0 0.1700155,-0.17519 c 0.051313,-0.17172 0.1197532,-0.33773 0.2046387,-0.49557 a 0.26460976,0.26460976 0 0 0 0.00362,-0.24392 l -0.3472656,-0.69453 0.4785238,-0.47852 0.6960816,0.34778 a 0.26460976,0.26460976 0 0 0 0.2439127,-0.004 c 0.1573948,-0.0848 0.3227911,-0.15375 0.4940266,-0.20515 a 0.26460976,0.26460976 0 0 0 0.1751832,-0.1695 z M 4.2324219,290.91406 c -1.0197435,0 -1.8515625,0.83377 -1.8515625,1.85352 0,1.01974 0.831819,1.85156 1.8515625,1.85156 1.0197434,0 1.8535156,-0.83182 1.8535156,-1.85156 0,-1.01975 -0.8337722,-1.85352 -1.8535156,-1.85352 z m 0,0.5293 c 0.7337606,0 1.3242187,0.59046 1.3242187,1.32422 0,0.73376 -0.5904581,1.32226 -1.3242187,1.32226 -0.7337606,0 -1.3222657,-0.5885 -1.3222657,-1.32226 0,-0.73376 0.5885051,-1.32422 1.3222657,-1.32422 z"/></svg>'
)

MAGNIFIER = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path fill="{c}" fill-rule="nonzero" '
    'd="M0.292,15.001l0.707,0.707c0.389,0.389,1.025,0.389,1.414,0l3.675-3.675C7.08,12.646,8.249,13,9.5,13 '
    "c3.59,0,6.5-2.91,6.5-6.5S13.09,0,9.5,0S3,2.91,3,6.5c0,1.251,0.354,2.42,0.967,3.412l-3.675,3.675 "
    "C-0.097,13.976-0.097,14.612,0.292,15.001z M9.5,11c-1.202,0-2.332-0.468-3.182-1.318C5.468,8.832,5,7.702,5,6.5 "
    "s0.468-2.332,1.318-3.182S8.298,2,9.5,2s2.332,0.468,3.182,1.318C13.532,4.168,14,5.298,14,6.5s-0.468,2.332-1.318,3.182 "
    'C11.832,10.532,10.702,11,9.5,11z"/></svg>'
)

ZIP = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><path fill="{c}" '
    'd="M480,224a31.991,31.991,0,0,0-32,32V448H64V256a32,32,0,0,0-64,0V480a31.991,31.991,0,0,0,32,32H480a31.991,31.991,0,0,0,32-32V256A31.991,31.991,0,0,0,480,224Z '
    'M288,224V28.091C288,12.578,273.688,0,256,0s-32,12.578-32,28.091V224H128L256,352,384,224Z"/></svg>'
)

UNZIP = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><path fill="{c}" '
    'd="M480,224a31.991,31.991,0,0,0-32,32V448H64V256a32,32,0,0,0-64,0V480a31.991,31.991,0,0,0,32,32H480a31.991,31.991,0,0,0,32-32V256A31.991,31.991,0,0,0,480,224Z '
    'M224,128V323.909C224,339.422,238.312,352,256,352s32-12.578,32-28.091V128H384L256,0,128,128Z"/></svg>'
)


def stroke_svg(data: str, canvas: float, thickness: float) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {canvas} {canvas}">'
        f'<path d="{data}" fill="none" stroke="{{c}}" stroke-width="{thickness}" '
        'stroke-linecap="round" stroke-linejoin="round"/></svg>'
    )


PENCIL = stroke_svg("M 4,20 L 4,16 L 15.5,4.5 L 19.5,8.5 L 8,20 Z M 13.5,6.5 L 17.5,10.5", 24, 1.9)
PLUS = stroke_svg("M 0,7 L 14,7 M 7,0 L 7,14", 14, 2)
MINUS = stroke_svg("M 0,7 L 14,7", 14, 2)
UP_ARROW = stroke_svg("M 8,13.5 L 8,3 M 3.5,7.5 L 8,3 L 12.5,7.5", 16, 1.9)
STRIP_SEARCH = stroke_svg(
    "M 10.5,3.5 A 7,7 0 1 1 10.5,17.5 A 7,7 0 1 1 10.5,3.5 Z M 15.6,15.6 L 20.5,20.5", 24, 2.2
)
STRIP_MATCH = stroke_svg("M 3,9 H 21 M 3,15 H 21", 24, 2.6)
STRIP_QUICK = stroke_svg("M 12,3 V 19 M 4.5,12 L 12,19.5 L 19.5,12", 24, 2.8)
COMBO_ARROW = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 5"><path fill="{c}" d="M 0 0 L 8 0 L 4 5 Z"/></svg>'


def _hex(rgba: Gdk.RGBA) -> str:
    return "#{:02x}{:02x}{:02x}".format(
        int(round(rgba.red * 255)), int(round(rgba.green * 255)), int(round(rgba.blue * 255))
    )


_ROOT = re.compile(r"<svg\b[^>]*>", re.IGNORECASE | re.DOTALL)


def _with_size(svg: str, width: int, height: int, viewbox: str | None = None) -> str:
    """The SVG text with its outer size set, which is what the pixbuf loader renders at."""
    match = _ROOT.search(svg)
    if match is None:
        return svg
    tag = match.group(0)
    tag = re.sub(r'\s(width|height)\s*=\s*("[^"]*"|\'[^\']*\')', "", tag)
    extra = f' width="{width}" height="{height}"'
    if viewbox and not re.search(r"viewBox\s*=", tag):
        extra += f' viewBox="{viewbox}"'
    tag = tag[:4] + extra + tag[4:]
    return svg[: match.start()] + tag + svg[match.end():]


def svg_pixbuf(svg: str, width: int, height: int):
    """Renders SVG text at an exact pixel size. Uses the gdk-pixbuf SVG loader,
    so no cairo bindings are needed."""
    loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
    try:
        loader.write(_with_size(svg, max(1, width), max(1, height)).encode("utf-8"))
        loader.close()
    except GLib.Error:
        try:
            loader.close()
        except GLib.Error:
            pass
        return None
    return loader.get_pixbuf()


def svg_fitted_pixbuf(svg: str, pixels: int, margin: float = 0.04):
    """Renders SVG fitted to a square: the drawing itself, not its canvas, is
    centred with a small margin, so icon sets that leave different amounts of
    empty canvas come out the same size."""
    try:
        handle = Rsvg.Handle.new_from_data(svg.encode("utf-8"))
    except GLib.Error:
        return None
    try:
        _w_ok, _w, _h_ok, _h, has_box, box = handle.get_intrinsic_dimensions()
    except (TypeError, ValueError, GLib.Error):
        has_box, box = False, None
    if has_box and box is not None and box.width > 0 and box.height > 0:
        aspect_w, aspect_h, viewbox = box.width, box.height, None
    else:
        ok, iw, ih = handle.get_intrinsic_size_in_pixels()
        if not ok or iw <= 0 or ih <= 0:
            iw = ih = 100.0
        aspect_w, aspect_h, viewbox = iw, ih, f"0 0 {iw} {ih}"
    big = 512
    scale = big / max(aspect_w, aspect_h)
    render_w, render_h = max(1, int(aspect_w * scale)), max(1, int(aspect_h * scale))
    text = _with_size(svg, render_w, render_h, viewbox)
    try:
        sized = Rsvg.Handle.new_from_data(text.encode("utf-8"))
        viewport = Rsvg.Rectangle()
        viewport.x, viewport.y, viewport.width, viewport.height = 0, 0, render_w, render_h
        ok, ink, _logical = sized.get_geometry_for_layer(None, viewport)
    except GLib.Error:
        return None
    if not ok or ink.width <= 0 or ink.height <= 0:
        return None
    whole = svg_pixbuf(text, render_w, render_h) if viewbox else svg_pixbuf(svg, render_w, render_h)
    if whole is None:
        return None
    x0 = max(0, int(ink.x)); y0 = max(0, int(ink.y))
    x1 = min(whole.get_width(), int(ink.x + ink.width + 0.999))
    y1 = min(whole.get_height(), int(ink.y + ink.height + 0.999))
    if x1 <= x0 or y1 <= y0:
        return None
    crop = whole.new_subpixbuf(x0, y0, x1 - x0, y1 - y0)
    room = max(1, int(pixels * (1 - 2 * margin)))
    fit = room / max(crop.get_width(), crop.get_height())
    cw, ch = max(1, int(round(crop.get_width() * fit))), max(1, int(round(crop.get_height() * fit)))
    scaled = crop.scale_simple(cw, ch, GdkPixbuf.InterpType.HYPER)
    square = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, pixels, pixels)
    square.fill(0x00000000)
    scaled.copy_area(0, 0, cw, ch, square, (pixels - cw) // 2, (pixels - ch) // 2)
    return square


class Glyph(Gtk.Widget):
    """A vector drawing in the widget's own text colour, so it follows the
    theme, a button's hover and the orange of a switched-on button."""

    __gtype_name__ = "LcGlyph"

    def __init__(self, svg: str, width: float, height: float | None = None):
        super().__init__()
        self._svg = svg
        self._width = width
        self._height = width if height is None else height
        self._cache: dict = {}
        self.set_can_target(False)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)

    def set_size(self, width: float, height: float | None = None) -> None:
        self._width = width
        self._height = width if height is None else height
        self.queue_resize()

    def do_measure(self, orientation, for_size):
        value = theme.px(self._width if orientation == Gtk.Orientation.HORIZONTAL else self._height)
        return value, value, -1, -1

    def do_snapshot(self, snapshot):
        width, height = self.get_width(), self.get_height()
        if width <= 0 or height <= 0:
            return
        factor = max(1, self.get_scale_factor())
        ink = _hex(self.get_color())
        key = (ink, width, height, factor)
        texture = self._cache.get(key)
        if texture is None:
            pixbuf = svg_pixbuf(self._svg.replace("{c}", ink), width * factor, height * factor)
            if pixbuf is None:
                return
            texture = Gdk.Texture.new_for_pixbuf(pixbuf)
            if len(self._cache) > 8:
                self._cache.clear()
            self._cache[key] = texture
        snapshot.append_texture(texture, Graphene.Rect().init(0, 0, width, height))


# ================= Plain widgets =================


def label(text: str = "", css: tuple = (), xalign: float = 0.0, wrap: bool = False,
          ellipsize: bool = False, selectable: bool = False) -> Gtk.Label:
    widget = Gtk.Label(label=text, xalign=xalign)
    for name in css:
        widget.add_css_class(name)
    if wrap:
        widget.set_wrap(True)
        widget.set_wrap_mode(2)  # Pango.WrapMode.WORD_CHAR
    if ellipsize:
        widget.set_ellipsize(3)  # Pango.EllipsizeMode.END
    widget.set_selectable(selectable)
    return widget


def button(text: str | None = None, child: Gtk.Widget | None = None, css: tuple = (),
           tooltip: str | None = None, on_click=None, width: float = -1, height: float = -1,
           focusable: bool = False) -> Gtk.Button:
    widget = Gtk.Button()
    widget.add_css_class("lc-button")
    for name in css:
        widget.add_css_class(name)
    if child is not None:
        widget.set_child(child)
    elif text is not None:
        widget.set_label(text)
    if tooltip:
        widget.set_tooltip_text(tooltip)
    widget.set_focusable(focusable)
    widget.set_focus_on_click(False)
    if on_click is not None:
        widget.connect("clicked", lambda *_: on_click())
    if width >= 0 or height >= 0:
        size(widget, width, height)
    return widget


def entry(text: str = "", css: tuple = (), mono: bool = False, padded: bool = False) -> Gtk.Entry:
    widget = Gtk.Entry()
    widget.set_text(text)
    widget.add_css_class("lc-entry")
    if mono:
        widget.add_css_class("lc-mono")
    if padded:
        widget.add_css_class("lc-padded")
    for name in css:
        widget.add_css_class(name)
    return widget


def check(text: str, active: bool = False, on_toggle=None) -> Gtk.CheckButton:
    widget = Gtk.CheckButton(label=text)
    widget.add_css_class("lc-check")
    widget.set_active(active)
    if on_toggle is not None:
        widget.connect("toggled", lambda *_: on_toggle())
    return widget


def dropdown(options: list[str], selected: int = 0, on_change=None, width: float = -1,
             height: float = -1) -> Gtk.DropDown:
    widget = Gtk.DropDown.new_from_strings(options)
    widget.add_css_class("lc-dropdown")
    widget.set_selected(max(0, selected))
    if on_change is not None:
        widget.connect("notify::selected", lambda *_: on_change())
    if width >= 0 or height >= 0:
        size(widget, width, height)
    return widget


def scrolled(child: Gtk.Widget, horizontal: bool = False) -> Gtk.ScrolledWindow:
    window = Gtk.ScrolledWindow()
    window.add_css_class("lc-scroll")
    window.set_overlay_scrolling(False)
    window.set_policy(
        Gtk.PolicyType.AUTOMATIC if horizontal else Gtk.PolicyType.NEVER,
        Gtk.PolicyType.AUTOMATIC,
    )
    window.set_child(child)
    window.set_hexpand(True)
    window.set_vexpand(True)
    return window


def hbox(spacing: float = 0, *children) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=theme.px(spacing))
    for child in children:
        box.append(child)
    return box


def vbox(spacing: float = 0, *children) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=theme.px(spacing))
    for child in children:
        box.append(child)
    return box


def clear(box: Gtk.Widget) -> None:
    child = box.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        box.remove(child)
        child = following


def control_held(gesture_or_controller) -> bool:
    try:
        state = gesture_or_controller.get_current_event_state()
    except Exception:
        return False
    return bool(state & Gdk.ModifierType.CONTROL_MASK)


def context_menu(widget: Gtk.Widget, entries: list[tuple[str, object]]) -> None:
    """A right-click menu of plain entries, each (label, callback)."""
    popover = Gtk.Popover()
    popover.add_css_class("lc-popover")
    popover.set_has_arrow(False)
    popover.set_parent(widget)
    # A bar is rebuilt often; its buttons must let go of their menus as they go.
    def let_go(*_):
        try:
            if popover.get_parent() is not None:
                popover.unparent()
        except Exception:  # the interpreter may be shutting down
            pass

    widget.connect("destroy", let_go)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    for text, callback in entries:
        item = Gtk.Button(label=text)
        item.add_css_class("flat")
        item.add_css_class("lc-menu-item")
        item.get_child().set_xalign(0.0)

        def clicked(_button, cb=callback):
            popover.popdown()
            GLib.idle_add(lambda: (cb(), False)[1])

        item.connect("clicked", clicked)
        box.append(item)
    popover.set_child(box)

    gesture = Gtk.GestureClick(button=3)

    def pressed(g, _n, x, y):
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        popover.set_pointing_to(rect)
        popover.popup()
        g.set_state(Gtk.EventSequenceState.CLAIMED)

    gesture.connect("pressed", pressed)
    widget.add_controller(gesture)


# ================= A combo box with an "opened" moment =================


class ComboButton(Gtk.MenuButton):
    """A drop-down list whose contents can be rebuilt each time it opens - the
    drive list asks Tailscale again then - and which takes a right-click menu
    of its own. Gtk.DropDown offers neither."""

    __gtype_name__ = "LcComboButton"

    __gsignals__ = {
        "selected": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    def __init__(self, width: float = 160, height: float = -1):
        super().__init__()
        self.add_css_class("lc-combo")
        self.set_always_show_arrow(False)
        self.set_focus_on_click(False)
        self._items: list[tuple[str, object]] = []
        self._selected = -1
        self.on_open = None

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self._label = label("", ellipsize=True)
        self._label.set_hexpand(True)
        content.append(self._label)
        arrow = Glyph(COMBO_ARROW, 8, 5)
        arrow.add_css_class("lc-combo-arrow")
        content.append(arrow)
        self.set_child(content)

        self._popover = Gtk.Popover()
        self._popover.add_css_class("lc-popover")
        self._popover.set_has_arrow(False)
        self._popover.set_position(Gtk.PositionType.BOTTOM)
        self._list = Gtk.ListBox()
        self._list.add_css_class("lc-rows")
        self._list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._list.connect("row-activated", self._activated)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(500)
        scroller.set_child(self._list)
        self._popover.set_child(scroller)
        self.set_popover(self._popover)
        self._popover.connect("show", self._on_show)

        size(self, width, height)

    def _on_show(self, *_):
        if self.on_open is not None:
            self.on_open()
        self._list.set_size_request(max(self.get_width() - 2, 0), -1)

    def set_items(self, items: list[tuple[str, object]], selected_data=None, keep: bool = True):
        current = self.selected_data if keep else None
        self._items = list(items)
        clear(self._list)
        for text, _data in self._items:
            row = Gtk.ListBoxRow()
            row.set_child(label(text))
            self._list.append(row)
        target = selected_data if selected_data is not None else current
        self._selected = -1
        for index, (_text, data) in enumerate(self._items):
            if data == target:
                self._selected = index
        self._show_selected()

    def select_data(self, data) -> None:
        self._selected = -1
        for index, (_text, item) in enumerate(self._items):
            if item == data:
                self._selected = index
        self._show_selected()

    def _show_selected(self):
        self._label.set_text(self._items[self._selected][0] if 0 <= self._selected < len(self._items) else "")

    @property
    def selected_data(self):
        return self._items[self._selected][1] if 0 <= self._selected < len(self._items) else None

    def _activated(self, _list, row):
        index = row.get_index()
        self._popover.popdown()
        if 0 <= index < len(self._items):
            self._selected = index
            self._show_selected()
            self.emit("selected", index)

    def open(self):
        self.popup()


# ================= Modal dialogs =================


def run_modal(window: Gtk.Window) -> None:
    """Shows a window and waits for it to close, keeping the app running
    meanwhile - the counterpart of WPF's ShowDialog, which the ported control
    flow depends on throughout."""
    loop = GLib.MainLoop()
    window.connect("close-request", lambda *_: (loop.quit(), False)[1])
    window.connect("destroy", lambda *_: loop.is_running() and loop.quit())
    window.present()
    loop.run()
