#!/usr/bin/python3
"""Light-PDF, a small and fast GTK 3 PDF reader with text selection."""

import os
import sys
import subprocess
import argparse
from collections import OrderedDict

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Poppler", "0.18")

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango, Poppler  # noqa: E402

APP_ID = "io.github.tanhank.LightPdf"
APP_NAME = "Light-PDF"
VERSION = "1.1.1"
ICON_FILE = "io.github.tanhank.LightPdf.png"
PROJECT_URL = "https://github.com/tanhank/light-pdf"

PAGE_MARGIN = 28
PAGE_SPACING = 24
MIN_ZOOM = 0.1
MAX_ZOOM = 6.0
SELECTION_COLOR = (0.24, 0.47, 0.94, 0.32)

# Rendering budgets. A page surface is dropped once the cache exceeds this.
CACHE_BUDGET_BYTES = 128 * 1024 * 1024  # increased cache for smoother scrolling
MAX_PAGE_PIXELS = 12_000_000  # allow larger pages without throttling
MAX_PAGE_PIXELS = 9_000_000
KEEP_PAGES = 2

CSS = b"""
.reader-canvas {
    background-color: @theme_bg_color;
}
.empty-title {
    font-size: 20px;
    font-weight: bold;
}
.empty-body {
    color: alpha(@theme_fg_color, 0.68);
}
.zoom-button {
    min-width: 68px;
}
.shortcut-key {
    font-family: monospace;
    color: alpha(@theme_fg_color, 0.75);
}
"""


def install_css():
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )


def set_accessible_name(widget, name):
    accessible = widget.get_accessible()
    if accessible is not None:
        accessible.set_name(name)


def app_icon_path():
    here = os.path.dirname(os.path.realpath(__file__))
    candidates = (
        os.path.join(here, "..", "share", "icons", "hicolor", "256x256", "apps", ICON_FILE),
        os.path.join(here, "..", "data", "icons", "hicolor", "256x256", "apps", ICON_FILE),
        os.path.join(here, "..", "data", ICON_FILE),
    )
    for path in candidates:
        if os.path.exists(path):
            return os.path.abspath(path)
    return None


def page_rect(x1, y1, x2, y2):
    rect = Poppler.Rectangle()
    rect.x1 = x1
    rect.y1 = y1
    rect.x2 = x2
    rect.y2 = y2
    return rect


class PageText:
    """Lazily built text layout for one page, in PDF points."""

    __slots__ = ("page", "width", "height", "lines", "_probed")

    def __init__(self, page):
        self.page = page
        self.width, self.height = page.get_size()
        self.lines = None
        self._probed = False

    def has_text(self):
        if not self._probed:
            self._probed = True
            try:
                ok, _rects = self.page.get_text_layout()
            except GLib.Error:
                ok = False
            self.has_text_value = ok
        return self.has_text_value

    def get_lines(self):
        if self.lines is None:
            lines = []
            try:
                ok, rectangles = self.page.get_text_layout()
            except GLib.Error:
                ok, rectangles = False, []
            if ok:
                for rect in rectangles:
                    rect_h = rect.y2 - rect.y1
                    if rect_h <= 0.5 or (rect.x2 - rect.x1) <= 0.05:
                        continue
                    for line in reversed(lines[-4:]):
                        overlap = min(line["bottom"], rect.y2) - max(line["top"], rect.y1)
                        if overlap > 0.45 * min(line["bottom"] - line["top"], rect_h):
                            line["top"] = min(line["top"], rect.y1)
                            line["bottom"] = max(line["bottom"], rect.y2)
                            line["left"] = min(line["left"], rect.x1)
                            line["right"] = max(line["right"], rect.x2)
                            line["rects"].append(rect)
                            break
                    else:
                        lines.append(
                            {
                                "top": rect.y1,
                                "bottom": rect.y2,
                                "left": rect.x1,
                                "right": rect.x2,
                                "rects": [rect],
                            }
                        )
                lines.sort(key=lambda line: line["top"])
            self.lines = lines
        return self.lines

    def line_text(self, line, x1=None, x2=None):
        left = line["left"] if x1 is None else max(line["left"], min(x1, line["right"]))
        right = line["right"] if x2 is None else max(line["left"], min(x2, line["right"]))
        if right - left <= 0.1:
            return "", None
        rect = page_rect(left, line["top"] - 0.4, right, line["bottom"] + 0.4)
        text = self.page.get_selected_text(Poppler.SelectionStyle.GLYPH, rect)
        return text.strip("\n"), rect

    @staticmethod
    def nearest_line(lines, y):
        for index, line in enumerate(lines):
            if line["top"] - 1 <= y <= line["bottom"] + 1:
                return index
        return min(
            range(len(lines)),
            key=lambda index: abs((lines[index]["top"] + lines[index]["bottom"]) / 2.0 - y),
        )

    def select(self, start, end):
        """Return (text, regions) for a selection in PDF points."""
        ax, ay = start
        fx, fy = end
        ax = max(0.0, min(ax, self.width))
        fx = max(0.0, min(fx, self.width))
        ay = max(0.0, min(ay, self.height))
        fy = max(0.0, min(fy, self.height))
        if (ay, ax) > (fy, fx):
            ax, ay, fx, fy = fx, fy, ax, ay

        lines = self.get_lines()
        if not lines:
            rect = page_rect(min(ax, fx), min(ay, fy), max(ax, fx), max(ay, fy))
            text = self.page.get_selected_text(Poppler.SelectionStyle.GLYPH, rect)
            return text.strip("\n"), [rect]

        first_top = lines[0]["top"]
        last_bottom = lines[-1]["bottom"]
        if ay > last_bottom + 6 or fy < first_top - 6:
            return "", []
        if ay < first_top:
            ay, ax = first_top, lines[0]["left"]
        if fy > last_bottom:
            fy, fx = last_bottom, lines[-1]["right"]

        first_line = self.nearest_line(lines, ay)
        last_line = self.nearest_line(lines, fy)
        if last_line < first_line:
            first_line, last_line = last_line, first_line

        parts = []
        regions = []
        for index in range(first_line, last_line + 1):
            line = lines[index]
            if first_line == last_line:
                text, rect = self.line_text(line, min(ax, fx), max(ax, fx))
            elif index == first_line:
                text, rect = self.line_text(line, ax, None)
            elif index == last_line:
                text, rect = self.line_text(line, None, fx)
            else:
                text, rect = self.line_text(line)
            if rect is not None:
                regions.append(rect)
            if text:
                parts.append(text)
        return "\n".join(parts).strip("\n"), regions

    def select_all(self):
        rect = page_rect(0, 0, self.width, self.height)
        text = self.page.get_selected_text(Poppler.SelectionStyle.GLYPH, rect)
        return text.strip("\n"), [rect]


class Canvas(Gtk.DrawingArea):
    """One widget for the whole document: draws visible pages only."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.cache = OrderedDict()
        self.cache_bytes = 0
        self._cursor = None
        self._over_page = False

        self.set_redraw_on_allocate(False)
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.SCROLL_MASK
        )
        self.connect("draw", self._on_draw)
        self.connect("realize", self._on_realize)
        self.connect("button-press-event", self._on_button_press)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("button-release-event", self._on_button_release)

    def _on_realize(self, _widget):
        try:
            self._cursor = Gdk.Cursor.new_from_name(self.get_display(), "text")
        except GLib.Error:
            self._cursor = None

    def clear_cache(self):
        self.cache.clear()
        self.cache_bytes = 0

    def _trim_cache(self, keep_first, keep_last):
        for key in list(self.cache.keys()):
            index = key[0]
            if index < keep_first or index > keep_last:
                surface, _w, _h = self.cache.pop(key)
                self.cache_bytes -= surface.get_height() * surface.get_stride()
        while self.cache_bytes > CACHE_BUDGET_BYTES and len(self.cache) > 1:
            key = next(iter(self.cache))
            surface, _w, _h = self.cache.pop(key)
            self.cache_bytes -= surface.get_height() * surface.get_stride()

    def _surface_for(self, index, width_px, height_px):
        key = (index, width_px, height_px)
        cached = self.cache.get(key)
        if cached is not None:
            self.cache.move_to_end(key)
            return cached[0]

        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width_px, height_px)
        context = cairo.Context(surface)
        context.set_source_rgb(1, 1, 1)
        context.paint()

        page = self.window.text_pages[index]
        # Render at a bounded resolution; cairo scales the result up if needed.
        budget = MAX_PAGE_PIXELS / float(max(1, width_px * height_px))
        render_scale = 1.0 if budget >= 1.0 else budget ** 0.5
        if render_scale < 1.0:
            context.scale(render_scale, render_scale)
        context.scale(width_px / page.width, height_px / page.height)
        try:
            page.page.render(context)
        except GLib.Error:
            pass

        self.cache[key] = (surface, width_px, height_px)
        self.cache_bytes += surface.get_height() * surface.get_stride()
        return surface

    def _on_draw(self, _widget, cr):
        win = self.window
        if not win.text_pages:
            return False

        scale = self.get_scale_factor()
        top = win.adjustment.get_value()
        height = self.get_allocated_height()
        width = self.get_allocated_width()
        content_w = win.content_width
        zoom = win.zoom

        first = win.page_at_or_near(top)
        last = win.page_at_or_near(top + height + PAGE_SPACING)

        cr.set_source_rgb(*win.page_color)
        cr.paint()

        for index in range(first, last + 1):
            page = win.text_pages[index]
            page_w = page.width * zoom
            page_h = page.height * zoom
            y = win.offsets[index] - top
            x = PAGE_MARGIN + (content_w - 2 * PAGE_MARGIN - page_w) / 2.0

            cr.set_source_rgba(0, 0, 0, 0.28)
            cr.rectangle(x + 1.5, y + 2.5, page_w, page_h)
            cr.fill()

            cr.set_source_rgb(1, 1, 1)
            cr.rectangle(x, y, page_w, page_h)
            cr.fill()

            width_px = max(1, round(page_w * scale))
            height_px = max(1, round(page_h * scale))
            surface = self._surface_for(index, width_px, height_px)

            cr.save()
            cr.rectangle(x, y, page_w, page_h)
            cr.clip()
            cr.translate(x, y)
            cr.scale(page_w / surface.get_width(), page_h / surface.get_height())
            cr.set_source_surface(surface, 0, 0)
            cr.paint()
            cr.restore()

            regions = win.selection_regions.get(index)
            if regions:
                cr.save()
                cr.set_source_rgba(*SELECTION_COLOR)
                for region in regions:
                    cr.rectangle(
                        x + region.x1 * zoom,
                        y + region.y1 * zoom,
                        (region.x2 - region.x1) * zoom,
                        (region.y2 - region.y1) * zoom,
                    )
                cr.fill()
                cr.restore()

        win.maybe_trim_cache(first, last)
        return False

    def _on_button_press(self, _widget, event):
        if event.button == 3:
            win = self.window
            index = win.page_at(event.y)
            if index is not None:
                win.show_page_menu(event)
                return True
            return False
        if event.button != 1:
            return False
        win = self.window
        point = win.point_at(event.x, event.y)
        if point is None:
            return False
        win.start_selection(point)
        return True

    def _on_motion(self, _widget, event):
        win = self.window
        if win.selecting:
            point = win.point_at(event.x, event.y)
            if point is not None:
                win.update_selection(point)
            return True

        over = win.page_at(event.y) is not None
        if over != self._over_page:
            self._over_page = over
            if self._cursor is not None:
                self.get_window().set_cursor(self._cursor if over else None)
        return False

    def _on_button_release(self, _widget, event):
        if event.button != 1 or not self.window.selecting:
            return False
        point = self.window.point_at(event.x, event.y)
        if point is not None:
            self.window.update_selection(point)
        self.window.finish_selection()
        return True


class LightPdfWindow(Gtk.ApplicationWindow):
    def __init__(self, application):
        super().__init__(application=application)
        self.set_default_size(980, 800)
        self.set_position(Gtk.WindowPosition.CENTER)

        self.document = None
        self.text_pages = []
        self.zoom = 1.0
        self.fit_mode = "width"
        self.max_page_width = 595.0
        self.max_page_height = 842.0
        self.current_page = 0
        self.open_path = None
        self.page_color = (0.929, 0.918, 0.898)

        self.offsets = []
        self.content_width = 0
        self.total_height = 0
        self.page_heights = []

        self._pending_path = None
        self._updating_page = False
        self._scroll_idle = 0
        self._resize_id = 0
        self._fit_attempts = 0
        self._anchor = None

        self.selecting = False
        self._sel_anchor = None
        self._sel_focus = None
        self._sel_text = ""
        self._bulk_selection = False
        self.selection_regions = {}
        self._trim_idle = 0

        self._build_header()
        self._build_content()
        self._set_controls_sensitive(False)
        self.connect("key-press-event", self._on_key_press)
        self._setup_drag_and_drop()

        icon = app_icon_path()
        if icon:
            try:
                self.set_icon_from_file(icon)
            except GLib.Error:
                pass
        self.show_all()
        self._set_controls_visible(False)

    # ------------------------------------------------------------------ UI

    def _build_header(self):
        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.set_title(APP_NAME)
        self.set_titlebar(header)
        self.header = header

        self.open_button = Gtk.Button.new_from_icon_name(
            "document-open-symbolic", Gtk.IconSize.BUTTON
        )
        self.open_button.set_tooltip_text("Open a PDF (Ctrl+O)")
        set_accessible_name(self.open_button, "Open a PDF")
        self.open_button.connect("clicked", self._on_open_clicked)
        header.pack_start(self.open_button)

        self.filename_label = Gtk.Label(label=APP_NAME)
        self.filename_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.filename_label.set_max_width_chars(26)
        self.filename_label.set_xalign(0.0)
        self.filename_label.get_style_context().add_class("title")
        self.filename_label.set_tooltip_text(APP_NAME)
        header.pack_start(self.filename_label)

        self.page_spin = Gtk.SpinButton.new_with_range(1, 1, 1)
        self.page_spin.set_width_chars(4)
        self.page_spin.set_tooltip_text("Go to page")
        set_accessible_name(self.page_spin, "Current page")
        self.page_spin.connect("value-changed", self._on_page_spin_changed)
        self.page_total = Gtk.Label(label="/ 0")
        self.page_total.get_style_context().add_class("dim-label")

        page_box = Gtk.Box(spacing=6)
        page_box.set_valign(Gtk.Align.CENTER)
        page_box.pack_start(self.page_spin, False, False, 0)
        page_box.pack_start(self.page_total, False, False, 0)
        header.set_custom_title(page_box)
        self.page_controls = page_box

        self.zoom_out_button = Gtk.Button.new_from_icon_name(
            "zoom-out-symbolic", Gtk.IconSize.BUTTON
        )
        self.zoom_out_button.set_tooltip_text("Zoom out (Ctrl+-)")
        set_accessible_name(self.zoom_out_button, "Zoom out")
        self.zoom_out_button.connect("clicked", lambda _b: self.zoom_by(0.8))

        self.zoom_in_button = Gtk.Button.new_from_icon_name(
            "zoom-in-symbolic", Gtk.IconSize.BUTTON
        )
        self.zoom_in_button.set_tooltip_text("Zoom in (Ctrl++)")
        set_accessible_name(self.zoom_in_button, "Zoom in")
        self.zoom_in_button.connect("clicked", lambda _b: self.zoom_by(1.25))

        self.zoom_menu = Gtk.MenuButton()
        self.zoom_menu.set_tooltip_text("Zoom level")
        set_accessible_name(self.zoom_menu, "Zoom level")
        self.zoom_label = Gtk.Label(label="Fit width")
        self.zoom_label.get_style_context().add_class("zoom-button")
        self.zoom_menu.add(self.zoom_label)
        popover = Gtk.Popover()
        popover.set_no_show_all(True)
        zoom_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin=6)
        for label, mode in (
            ("Fit width", "width"),
            ("Fit page", "page"),
            ("100%", "100"),
            ("125%", "125"),
            ("150%", "150"),
            ("200%", "200"),
        ):
            button = Gtk.ModelButton()
            button.set_label(label)
            button.connect("clicked", self._on_zoom_preset, mode)
            zoom_box.pack_start(button, False, False, 0)
        popover.add(zoom_box)
        zoom_box.show_all()
        self.zoom_menu.set_popover(popover)

        menu_button = Gtk.MenuButton()
        menu_button.set_image(
            Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.BUTTON)
        )
        menu_button.set_tooltip_text("Main menu")
        set_accessible_name(menu_button, "Main menu")
        menu = Gtk.Popover()
        menu.set_no_show_all(True)
        menu_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin=6)
        shortcuts_item = Gtk.ModelButton()
        shortcuts_item.set_label("Keyboard shortcuts")
        shortcuts_item.connect("clicked", lambda _b: self.show_shortcuts())
        about_item = Gtk.ModelButton()
        about_item.set_label("About Light-PDF")
        about_item.connect("clicked", lambda _b: self.show_about())
        menu_box.pack_start(shortcuts_item, False, False, 0)
        menu_box.pack_start(about_item, False, False, 0)
        menu.add(menu_box)
        menu_box.show_all()
        menu_button.set_popover(menu)

        header.pack_end(menu_button)
        header.pack_end(self.zoom_in_button)
        header.pack_end(self.zoom_menu)
        header.pack_end(self.zoom_out_button)

    def _build_content(self):
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.add(self.stack)

        self.empty_page = self._build_empty_page()
        self.loading_page = self._build_loading_page()

        self.scrolled = Gtk.ScrolledWindow()
        self.scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.scrolled.get_style_context().add_class("reader-canvas")
        self.scrolled.connect("size-allocate", self._on_viewport_resize)
        self.scrolled.connect("scroll-event", self._on_scroll_event)

        self.canvas = Canvas(self)
        self.canvas.get_style_context().add_class("reader-canvas")
        self.scrolled.add(self.canvas)
        self.adjustment = self.scrolled.get_vadjustment()
        self.adjustment.connect("value-changed", self._on_scroll)

        self.stack.add_named(self.empty_page, "empty")
        self.stack.add_named(self.loading_page, "loading")
        self.stack.add_named(self.scrolled, "document")
        self.stack.set_visible_child(self.empty_page)

    def _build_empty_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_valign(Gtk.Align.CENTER)
        box.set_halign(Gtk.Align.CENTER)

        icon = Gtk.Image.new_from_icon_name("x-office-document", Gtk.IconSize.DIALOG)
        icon.set_pixel_size(72)
        icon.get_style_context().add_class("dim-label")

        title = Gtk.Label(label="No PDF open")
        title.get_style_context().add_class("empty-title")

        body = Gtk.Label(label="Drop a PDF here, or open one from disk.")
        body.get_style_context().add_class("empty-body")

        button = Gtk.Button(label="Open PDF…")
        button.set_halign(Gtk.Align.CENTER)
        button.set_margin_top(10)
        button.connect("clicked", self._on_open_clicked)

        box.pack_start(icon, False, False, 0)
        box.pack_start(title, False, False, 0)
        box.pack_start(body, False, False, 0)
        box.pack_start(button, False, False, 0)
        return box

    def _build_loading_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_valign(Gtk.Align.CENTER)
        box.set_halign(Gtk.Align.CENTER)
        self.spinner = Gtk.Spinner()
        self.spinner.set_size_request(40, 40)
        label = Gtk.Label(label="Opening document…")
        label.get_style_context().add_class("empty-body")
        box.pack_start(self.spinner, False, False, 0)
        box.pack_start(label, False, False, 0)
        return box

    def _setup_drag_and_drop(self):
        self.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.COPY)
        self.drag_dest_add_uri_targets()
        self.connect("drag-data-received", self._on_drag_data)

    def _set_controls_sensitive(self, sensitive):
        for widget in (
            self.page_spin,
            self.zoom_out_button,
            self.zoom_in_button,
            self.zoom_menu,
        ):
            widget.set_sensitive(sensitive)

    def _set_controls_visible(self, visible):
        for widget in (
            self.page_controls,
            self.zoom_out_button,
            self.zoom_in_button,
            self.zoom_menu,
        ):
            widget.set_visible(visible)

    # -------------------------------------------------------------- opening

    def _on_open_clicked(self, _button):
        self.choose_file()

    def choose_file(self):
        dialog = Gtk.FileChooserDialog(
            title="Open PDF",
            transient_for=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons(
            "Cancel", Gtk.ResponseType.CANCEL, "Open", Gtk.ResponseType.ACCEPT
        )
        dialog.set_default_response(Gtk.ResponseType.ACCEPT)

        pdf_filter = Gtk.FileFilter()
        pdf_filter.set_name("PDF documents")
        pdf_filter.add_mime_type("application/pdf")
        pdf_filter.add_pattern("*.pdf")
        pdf_filter.add_pattern("*.PDF")
        dialog.add_filter(pdf_filter)

        all_filter = Gtk.FileFilter()
        all_filter.set_name("All files")
        all_filter.add_pattern("*")
        dialog.add_filter(all_filter)

        if self.open_path:
            dialog.set_current_folder(os.path.dirname(self.open_path))

        response = dialog.run()
        path = dialog.get_filename() if response == Gtk.ResponseType.ACCEPT else None
        dialog.destroy()
        if path:
            self.open_path_async(path)

    def open_path_async(self, path):
        if not path:
            return
        self._pending_path = os.path.abspath(path)
        self.spinner.start()
        self.stack.set_visible_child(self.loading_page)
        GLib.idle_add(self._load_pending)

    def _load_pending(self):
        path = self._pending_path
        self._pending_path = None
        if not path:
            return False

        uri = GLib.filename_to_uri(path, None)
        password = None
        document = None
        for _attempt in range(3):
            try:
                document = Poppler.Document.new_from_file(uri, password)
                break
            except GLib.Error as error:
                if error.code == Poppler.Error.ENCRYPTED:
                    password = self._prompt_password(path)
                    if password is None:
                        break
                    continue
                self.spinner.stop()
                self._show_open_error(path, error.message)
                self._restore_after_failed_open()
                return False

        if document is None:
            self.spinner.stop()
            self._restore_after_failed_open()
            return False

        page_count = document.get_n_pages()
        if page_count < 1:
            self.spinner.stop()
            self._show_open_error(path, "The document has no pages.")
            self._restore_after_failed_open()
            return False

        self._set_document(document, path)
        return False

    def _restore_after_failed_open(self):
        if self.document is not None:
            self.stack.set_visible_child(self.scrolled)
        else:
            self.stack.set_visible_child(self.empty_page)

    def _prompt_password(self, path):
        dialog = Gtk.Dialog(title="Password required", transient_for=self, modal=True)
        dialog.add_buttons(
            "Cancel", Gtk.ResponseType.CANCEL, "Open", Gtk.ResponseType.ACCEPT
        )
        dialog.set_default_response(Gtk.ResponseType.ACCEPT)
        area = dialog.get_content_area()
        area.set_spacing(10)
        area.set_margin_top(16)
        area.set_margin_bottom(16)
        area.set_margin_start(16)
        area.set_margin_end(16)

        label = Gtk.Label(
            label="“%s” is protected. Enter its password to open it."
            % os.path.basename(path)
        )
        label.set_line_wrap(True)
        label.set_max_width_chars(48)
        entry = Gtk.Entry()
        entry.set_visibility(False)
        entry.set_activates_default(True)
        entry.set_placeholder_text("Password")
        set_accessible_name(entry, "Password")

        area.pack_start(label, False, False, 0)
        area.pack_start(entry, False, False, 0)
        dialog.show_all()

        password = None
        if dialog.run() == Gtk.ResponseType.ACCEPT:
            password = entry.get_text()
        dialog.destroy()
        return password

    def _set_document(self, document, path):
        self._clear_selection()
        self.selecting = False

        self.document = document
        self.open_path = path
        self.current_page = 0
        self.fit_mode = "width"
        self.zoom = 1.0
        self._fit_attempts = 0
        self._anchor = None

        self.text_pages = []
        widths = []
        heights = []
        for index in range(document.get_n_pages()):
            page = PageText(document.get_page(index))
            self.text_pages.append(page)
            widths.append(page.width)
            heights.append(page.height)

        self.max_page_width = max(widths) if widths else 595.0
        self.max_page_height = max(heights) if heights else 842.0

        self.page_spin.set_range(1, len(self.text_pages))
        self._updating_page = True
        self.page_spin.set_value(1)
        self._updating_page = False
        self.page_total.set_text("/ %d" % len(self.text_pages))
        self._set_controls_sensitive(True)
        self._set_controls_visible(True)
        self.spinner.stop()
        self.stack.set_visible_child(self.scrolled)

        name = os.path.basename(path) or APP_NAME
        self.header.set_title(name)
        self.set_title(name)
        self.filename_label.set_text(name)
        self.filename_label.set_tooltip_text(path)

        self.canvas.clear_cache()
        self._relayout()
        self.adjustment.set_value(0)
        self._update_zoom_label()
        GLib.idle_add(self._apply_fit)

    def _show_open_error(self, path, detail):
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text="Could not open the PDF",
        )
        dialog.format_secondary_text(
            "%s\n\n%s" % (os.path.basename(path), detail or "Unknown error.")
        )
        dialog.run()
        dialog.destroy()

    # --------------------------------------------------------------- layout

    def _relayout(self):
        zoom = self.zoom
        heights = [page.height * zoom for page in self.text_pages]
        self.page_heights = heights

        offsets = []
        y = PAGE_MARGIN
        for height in heights:
            offsets.append(y)
            y += height + PAGE_SPACING
        self.offsets = offsets
        self.total_height = max(1, y - PAGE_SPACING + PAGE_MARGIN)

        widest = max((page.width for page in self.text_pages), default=595.0)
        self.content_width = max(1, round(widest * zoom + 2 * PAGE_MARGIN))

        self.canvas.set_size_request(self.content_width, int(self.total_height))
        self.canvas.queue_resize()

    def page_at(self, y):
        """Index of the page at a document y coordinate, or None in a gap."""
        if not self.offsets:
            return None
        if y < PAGE_MARGIN or y > self.total_height - PAGE_MARGIN:
            return None
        lo, hi = 0, len(self.offsets) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            top = self.offsets[mid]
            bottom = top + self.page_heights[mid]
            if y < top:
                hi = mid - 1
            elif y > bottom:
                lo = mid + 1
            else:
                return mid
        return None

    def page_at_or_near(self, y):
        index = self.page_at(y)
        if index is not None:
            return index
        if not self.offsets:
            return 0
        # Binary search for the closest page centre.
        lo, hi = 0, len(self.offsets) - 1
        best = 0
        best_distance = None
        while lo <= hi:
            mid = (lo + hi) // 2
            centre = self.offsets[mid] + self.page_heights[mid] / 2.0
            distance = abs(y - centre)
            if best_distance is None or distance < best_distance:
                best, best_distance = mid, distance
            if y < centre:
                hi = mid - 1
            else:
                lo = mid + 1
        return best

    def point_at(self, x, y):
        """Widget coordinates to (page index, page x, page y) in PDF points."""
        index = self.page_at_or_near(y)
        page = self.text_pages[index]
        top = self.offsets[index]
        local_y = y - top
        local_y = max(0.0, min(local_y, page.height * self.zoom))
        left = PAGE_MARGIN + (
            self.content_width - 2 * PAGE_MARGIN - page.width * self.zoom
        ) / 2.0
        local_x = max(0.0, min(x - left, page.width * self.zoom))
        return index, local_x / self.zoom, local_y / self.zoom

    def maybe_trim_cache(self, first, last):
        if self._trim_idle:
            return
        self._trim_idle = GLib.idle_add(self._trim_cache, first, last)

    def _trim_cache(self, first, last):
        self._trim_idle = 0
        self.canvas._trim_cache(max(0, first - KEEP_PAGES), last + KEEP_PAGES)
        return False

    # ------------------------------------------------------------- selection

    def start_selection(self, point):
        self._clear_selection()
        self._sel_anchor = point
        self._sel_focus = point
        self.selecting = True

    def update_selection(self, point):
        if not self.selecting:
            return
        self._sel_focus = point
        self._compute_selection()

    def finish_selection(self):
        self.selecting = False
        if self._sel_text:
            self._set_primary(self._sel_text)

    def _compute_selection(self):
        if self._sel_anchor is None or self._sel_focus is None:
            return
        self.selection_regions = {}
        self._sel_text = ""

        a_page, ax, ay = self._sel_anchor
        f_page, fx, fy = self._sel_focus
        if a_page > f_page:
            a_page, f_page = f_page, a_page
            ax, ay, fx, fy = fx, fy, ax, ay

        texts = []
        if a_page == f_page:
            text, regions = self.text_pages[a_page].select((ax, ay), (fx, fy))
            if regions:
                self.selection_regions[a_page] = regions
            if text:
                texts.append(text)
        else:
            start = self.text_pages[a_page]
            text, regions = start.select((ax, ay), (start.width, start.height))
            if regions:
                self.selection_regions[a_page] = regions
            if text:
                texts.append(text)

            # Only fully covered pages need work; skip the bulk when the
            # range is large and the caller just wants the endpoints.
            middle = range(a_page + 1, f_page)
            if len(middle) > 40:
                self._bulk_selection = True
            else:
                self._bulk_selection = False
                for index in middle:
                    text, regions = self.text_pages[index].select_all()
                    if regions:
                        self.selection_regions[index] = regions
                    if text:
                        texts.append(text)

            end = self.text_pages[f_page]
            text, regions = end.select((0.0, 0.0), (fx, fy))
            if regions:
                self.selection_regions[f_page] = regions

            if self._bulk_selection:
                if text:
                    texts.append(text)
                self._sel_text = self._bulk_text(a_page, f_page, texts)
            else:
                if text:
                    texts.append(text)
                self._sel_text = "\n".join(texts).strip("\n")
        self.canvas.queue_draw()

    def _bulk_text(self, first, last, head_texts):
        """Build the text of a large page range with one call per page."""
        parts = list(head_texts)
        for index in range(first + 1, last):
            page = self.text_pages[index]
            rect = page_rect(0, 0, page.width, page.height)
            try:
                text = page.page.get_selected_text(
                    Poppler.SelectionStyle.GLYPH, rect
                ).strip("\n")
            except GLib.Error:
                continue
            if text:
                parts.append(text)
        return "\n".join(p for p in parts if p).strip("\n")

    def _clear_selection(self):
        if self.selection_regions:
            self.selection_regions = {}
            self.canvas.queue_draw()
        self._sel_text = ""
        self._sel_anchor = None
        self._sel_focus = None

    def select_all(self):
        if not self.text_pages:
            return
        self.selecting = False
        last = len(self.text_pages) - 1
        last_page = self.text_pages[last]
        self._sel_anchor = (0, 0.0, 0.0)
        self._sel_focus = (last, last_page.width, last_page.height)
        self._compute_selection()
        if self._sel_text:
            self._set_primary(self._sel_text)

    def copy_selection(self):
        if not self._sel_text:
            return
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clipboard.set_text(self._sel_text, -1)
        clipboard.store()

    def _set_primary(self, text):
        Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY).set_text(text, -1)

    def show_page_menu(self, event):
        menu = Gtk.Menu()
        copy_item = Gtk.MenuItem(label="Copy")
        copy_item.set_sensitive(bool(self._sel_text))
        copy_item.connect("activate", lambda _item: self.copy_selection())
        select_item = Gtk.MenuItem(label="Select All")
        select_item.connect("activate", lambda _item: self.select_all())
        menu.append(copy_item)
        menu.append(select_item)
        menu.show_all()
        menu.popup_at_pointer(event)

    # ----------------------------------------------------------------- zoom

    def _on_zoom_preset(self, _button, mode):
        if not self.text_pages:
            return
        self.zoom_menu.get_popover().popdown()
        if mode == "width":
            self.fit_mode = "width"
            self._apply_fit()
        elif mode == "page":
            self.fit_mode = "page"
            self._apply_fit()
        else:
            self.fit_mode = "custom"
            self.set_zoom(float(mode) / 100.0)

    def _apply_fit(self, *_args):
        if not self.text_pages:
            return False
        viewport = self.scrolled.get_child()
        width = viewport.get_allocated_width() if viewport is not None else 0
        height = self.scrolled.get_allocated_height()
        if width < 80 or height < 80:
            self._fit_attempts += 1
            if self._fit_attempts < 20:
                GLib.timeout_add(30, self._apply_fit)
            return False
        self._fit_attempts = 0

        available_w = max(120.0, width - 2 * PAGE_MARGIN - 2)
        available_h = max(120.0, height - 2 * PAGE_MARGIN - 2)
        target = available_w / self.max_page_width
        if self.fit_mode == "page":
            target = min(target, available_h / self.max_page_height)
        target = max(MIN_ZOOM, min(MAX_ZOOM, target))
        self.set_zoom(target, self.fit_mode)
        return False

    def set_zoom(self, zoom, fit_mode=None):
        if not self.text_pages:
            return
        zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        if fit_mode is not None:
            self.fit_mode = fit_mode
        elif abs(zoom - self.zoom) < 1e-6:
            self._update_zoom_label()
            return
        elif self.fit_mode in ("width", "page"):
            self.fit_mode = "custom"

        anchor = self._anchor
        self.zoom = zoom
        self.canvas.clear_cache()
        self._relayout()
        self._update_zoom_label()
        if anchor is not None:
            GLib.idle_add(self._restore_anchor, anchor, 0)
        GLib.idle_add(self._refresh_current_page)

    def zoom_by(self, factor):
        if not self.text_pages:
            return
        self.set_zoom(self.zoom * factor)

    def _update_zoom_label(self):
        if self.fit_mode == "width":
            text = "Fit width"
        elif self.fit_mode == "page":
            text = "Fit page"
        else:
            text = "%d%%" % round(self.zoom * 100)
        self.zoom_label.set_text(text)

    def _restore_anchor(self, anchor, attempt):
        if not self.offsets:
            return False
        index, ratio = anchor
        index = max(0, min(index, len(self.offsets) - 1))
        expected = self.page_heights[index]
        target = self.offsets[index] + ratio * max(1.0, expected)
        self.adjustment.set_value(max(0.0, target - PAGE_MARGIN))
        self._anchor = None
        return False

    # ------------------------------------------------------------- scrolling

    def _on_viewport_resize(self, _widget, _allocation):
        if not self.text_pages:
            return
        if self._resize_id:
            GLib.source_remove(self._resize_id)
        self._resize_id = GLib.timeout_add(160, self._refit)

    def _refit(self):
        self._resize_id = 0
        if self.text_pages and self.fit_mode in ("width", "page"):
            self._apply_fit()
        return False

    def _on_scroll(self, _adjustment):
        self._anchor = self._capture_anchor()
        if self._scroll_idle:
            return
        self._scroll_idle = GLib.idle_add(self._scroll_settled)

    def _capture_anchor(self):
        value = self.adjustment.get_value()
        for index, top in enumerate(self.offsets):
            height = self.page_heights[index]
            if top <= value < top + height:
                return index, (value - top) / max(1.0, height)
        return 0, 0.0

    def _scroll_settled(self):
        self._scroll_idle = 0
        if not self.text_pages:
            return False
        self._refresh_current_page()
        self.canvas.queue_draw()
        return False

    def _refresh_current_page(self):
        if not self.text_pages:
            return
        middle = self.adjustment.get_value() + self.adjustment.get_page_size() * 0.4
        index = self.page_at_or_near(middle)
        self.current_page = index
        if int(self.page_spin.get_value()) != index + 1:
            self._updating_page = True
            self.page_spin.set_value(index + 1)
            self._updating_page = False

    def _on_scroll_event(self, _widget, event):
        if not self.text_pages:
            return False
        if not (event.state & Gdk.ModifierType.CONTROL_MASK):
            return False
        if event.direction == Gdk.ScrollDirection.UP:
            self.zoom_by(1.1)
        elif event.direction == Gdk.ScrollDirection.DOWN:
            self.zoom_by(1 / 1.1)
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            if event.delta_y < 0:
                self.zoom_by(1.1)
            elif event.delta_y > 0:
                self.zoom_by(1 / 1.1)
        return True

    def _on_page_spin_changed(self, spin):
        if self._updating_page or not self.text_pages:
            return
        self.go_to_page(int(spin.get_value()) - 1)

    def go_to_page(self, index):
        if not self.text_pages:
            return
        index = max(0, min(index, len(self.text_pages) - 1))
        self.adjustment.set_value(max(0.0, self.offsets[index] - PAGE_MARGIN))
        self.current_page = index
        if int(self.page_spin.get_value()) != index + 1:
            self._updating_page = True
            self.page_spin.set_value(index + 1)
            self._updating_page = False

    def scroll_by(self, amount):
        self.adjustment.set_value(
            max(
                0.0,
                min(
                    self.adjustment.get_upper() - self.adjustment.get_page_size(),
                    self.adjustment.get_value() + amount,
                ),
            )
        )

    # -------------------------------------------------------------- keyboard

    def _on_key_press(self, _widget, event):
        state = event.state & Gtk.accelerator_get_default_mod_mask()
        control = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        key = Gdk.keyval_name(event.keyval) or ""

        if control and key.lower() == "o":
            self.choose_file()
            return True
        if control and key.lower() == "q":
            self.close()
            return True
        if control and key.lower() == "c" and self._sel_text:
            self.copy_selection()
            return True
        if control and key.lower() == "a" and self.text_pages:
            self.select_all()
            return True
        if control and key in ("equal", "plus", "KP_Add"):
            self.zoom_by(1.25)
            return True
        if control and key in ("minus", "KP_Subtract"):
            self.zoom_by(0.8)
            return True
        if control and key in ("0", "KP_0"):
            if self.text_pages:
                self.set_zoom(1.0, "custom")
            return True
        if key == "F11":
            if self._is_fullscreen():
                self.unfullscreen()
            else:
                if self.is_maximized():
                    self.unmaximize()
                self.fullscreen()
            return True
        if key == "Escape" and self._is_fullscreen():
            self.unfullscreen()
            return True
        if control and key == "Home" and self.text_pages:
            self.go_to_page(0)
            return True
        if control and key == "End" and self.text_pages:
            self.go_to_page(len(self.text_pages) - 1)
            return True
        if not control and self.text_pages:
            page_step = max(80.0, self.adjustment.get_page_size() * 0.9)
            if key in ("Page_Down", "space") and not shift:
                self.scroll_by(page_step)
                return True
            if key in ("Page_Up", "space") and shift:
                self.scroll_by(-page_step)
                return True
            if key == "Home":
                self.adjustment.set_value(0)
                return True
            if key == "End":
                self.adjustment.set_value(self.adjustment.get_upper())
                return True
        return False

    def _is_fullscreen(self):
        return bool(
            self.get_window()
            and self.get_window().get_state() & Gdk.WindowState.FULLSCREEN
        )

    # ----------------------------------------------------------------- misc

    def _on_drag_data(self, _widget, context, _x, _y, data, _info, timestamp):
        uris = data.get_uris()
        Gtk.drag_finish(context, bool(uris), False, timestamp)
        if uris:
            path = GLib.filename_from_uri(uris[0])[0]
            if path and path.lower().endswith(".pdf"):
                self.open_path_async(path)

    def show_shortcuts(self):
        dialog = Gtk.Dialog(title="Keyboard shortcuts", transient_for=self, modal=True)
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        area = dialog.get_content_area()
        area.set_margin_top(18)
        area.set_margin_bottom(18)
        area.set_margin_start(22)
        area.set_margin_end(22)
        grid = Gtk.Grid(column_spacing=32, row_spacing=10)
        rows = (
            ("Open a PDF", "Ctrl+O"),
            ("Select text", "Drag across a page"),
            ("Copy selected text", "Ctrl+C"),
            ("Select all text", "Ctrl+A"),
            ("Zoom in", "Ctrl++"),
            ("Zoom out", "Ctrl+-"),
            ("Reset zoom to 100%", "Ctrl+0"),
            ("Next page", "Page Down / Space"),
            ("Previous page", "Page Up / Shift+Space"),
            ("First page", "Ctrl+Home"),
            ("Last page", "Ctrl+End"),
            ("Fullscreen", "F11"),
            ("Quit", "Ctrl+Q"),
        )
        for row, (label, shortcut) in enumerate(rows):
            name = Gtk.Label(label=label, xalign=0)
            keys = Gtk.Label(label=shortcut, xalign=0)
            keys.get_style_context().add_class("shortcut-key")
            grid.attach(name, 0, row, 1, 1)
            grid.attach(keys, 1, row, 1, 1)
        area.pack_start(grid, False, False, 0)
        dialog.show_all()
        dialog.run()
        dialog.destroy()

    def show_about(self):
        dialog = Gtk.AboutDialog(transient_for=self, modal=True)
        dialog.set_program_name(APP_NAME)
        dialog.set_version(VERSION)
        dialog.set_comments("A small PDF reader with text selection.")
        dialog.set_website(PROJECT_URL)
        dialog.set_website_label("View on GitHub")
        dialog.set_license_type(Gtk.License.MIT_X11)
        dialog.set_authors(["tanhank"])
        icon = app_icon_path()
        if icon:
            try:
                dialog.set_logo(
                    GdkPixbuf.Pixbuf.new_from_file_at_scale(icon, 128, 128, True)
                )
            except GLib.Error:
                pass
        dialog.run()
        dialog.destroy()


class LightPdfApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.window = None

    def do_startup(self):
        Gtk.Application.do_startup(self)
        install_css()
        icon = app_icon_path()
        if icon:
            try:
                Gtk.Window.set_default_icon_from_file(icon)
            except GLib.Error:
                pass

    def _ensure_window(self):
        if self.window is None:
            self.window = LightPdfWindow(self)
        self.window.present()
        return self.window

    def do_activate(self):
        self._ensure_window()

    def do_open(self, files, _n_files, _hint):
        window = self._ensure_window()
        for file in files:
            path = file.get_path()
            if path:
                window.open_path_async(path)
                break


def main():
    GLib.set_application_name(APP_NAME)
    GLib.set_prgname("light-pdf")
    app = LightPdfApp()
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())