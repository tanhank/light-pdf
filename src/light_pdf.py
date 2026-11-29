#!/usr/bin/python3
"""Light-PDF, a small GTK 3 PDF reader with text selection."""

import os
import sys

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Poppler", "0.18")

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango, Poppler  # noqa: E402

APP_ID = "io.github.tanhank.LightPdf"
APP_NAME = "Light-PDF"
VERSION = "1.0.0"
ICON_FILE = "io.github.tanhank.LightPdf.png"
PROJECT_URL = "https://github.com/tanhank/light-pdf"

PAGE_MARGIN = 28
PAGE_SPACING = 24
MIN_ZOOM = 0.1
MAX_ZOOM = 5.0
SELECTION_COLOR = (0.24, 0.47, 0.94, 0.32)

CSS = b"""
.reader-canvas {
    background-color: @theme_bg_color;
}
.page {
    background-color: #ffffff;
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.30);
    border-radius: 2px;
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


def page_rectangle(x1, y1, x2, y2):
    rect = Poppler.Rectangle()
    rect.x1 = x1
    rect.y1 = y1
    rect.x2 = x2
    rect.y2 = y2
    return rect


class PageView(Gtk.DrawingArea):
    """One PDF page, with cached rendering and text selection."""

    def __init__(self, page, window, index):
        super().__init__()
        self.page = page
        self.window = window
        self.index = index
        self.width_pt, self.height_pt = page.get_size()
        self.zoom = 1.0
        self.surface = None
        self.selection_regions = []
        self.selection_text = ""
        self._lines = None
        self._press_active = False

        self.get_style_context().add_class("page")
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.START)
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        self.connect("draw", self._on_draw)
        self.connect("realize", self._on_realize)
        self.connect("button-press-event", self._on_button_press)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("button-release-event", self._on_button_release)
        self.apply_zoom(1.0)

    def apply_zoom(self, zoom):
        self.zoom = zoom
        self.set_size_request(
            max(1, round(self.width_pt * zoom)),
            max(1, round(self.height_pt * zoom)),
        )
        self.release()
        self.queue_draw()

    def release(self):
        """Drop the rendered surface so memory stays flat on long documents."""
        self.surface = None

    def _on_realize(self, _widget):
        try:
            cursor = Gdk.Cursor.new_from_name(self.get_display(), "text")
        except GLib.Error:
            cursor = None
        if cursor is not None:
            self.get_window().set_cursor(cursor)

    def _on_draw(self, _widget, cr):
        width = max(1, self.get_allocated_width())
        height = max(1, self.get_allocated_height())
        factor = self.get_scale_factor()
        target_w = max(1, round(width * factor))
        target_h = max(1, round(height * factor))

        if (
            self.surface is None
            or self.surface.get_width() != target_w
            or self.surface.get_height() != target_h
        ):
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, target_w, target_h)
            context = cairo.Context(surface)
            context.set_source_rgb(1, 1, 1)
            context.paint()
            try:
                context.save()
                context.scale(
                    target_w / max(1.0, self.width_pt),
                    target_h / max(1.0, self.height_pt),
                )
                self.page.render(context)
                context.restore()
            except GLib.Error:
                context.restore()
            self.surface = surface

        cr.save()
        cr.scale(1.0 / factor, 1.0 / factor)
        cr.set_source_surface(self.surface, 0, 0)
        cr.paint()
        cr.restore()

        if self.selection_regions:
            cr.save()
            cr.set_source_rgba(*SELECTION_COLOR)
            for x, y, region_w, region_h in self.selection_regions:
                cr.rectangle(x, y, region_w, region_h)
            cr.fill()
            cr.restore()
        return False

    # ------------------------------------------------------------- selection

    def clear_selection(self):
        if self.selection_regions or self.selection_text:
            self.selection_regions = []
            self.selection_text = ""
            self.queue_draw()

    def has_selection(self):
        return bool(self.selection_text)

    def _text_lines(self):
        if self._lines is None:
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
            self._lines = lines
        return self._lines

    @staticmethod
    def _nearest_line(lines, y):
        for index, line in enumerate(lines):
            if line["top"] - 1 <= y <= line["bottom"] + 1:
                return index
        return min(
            range(len(lines)),
            key=lambda index: abs(
                (lines[index]["top"] + lines[index]["bottom"]) / 2.0 - y
            ),
        )

    def _line_text(self, line, x1=None, x2=None):
        left = line["left"] if x1 is None else max(line["left"], min(x1, line["right"]))
        right = line["right"] if x2 is None else max(line["left"], min(x2, line["right"]))
        if right - left <= 0.1:
            return "", None
        rect = page_rectangle(left, line["top"] - 0.4, right, line["bottom"] + 0.4)
        text = self.page.get_selected_text(Poppler.SelectionStyle.GLYPH, rect)
        return text.strip("\n"), rect

    def _add_regions(self, rect):
        region = self.page.get_selected_region(
            self.zoom, Poppler.SelectionStyle.GLYPH, rect
        )
        for index in range(region.num_rectangles()):
            region_rect = region.get_rectangle(index)
            if region_rect.width > 0 and region_rect.height > 0:
                self.selection_regions.append(
                    (
                        float(region_rect.x),
                        float(region_rect.y),
                        float(region_rect.width),
                        float(region_rect.height),
                    )
                )

    def select_linear(self, start, end):
        """Select text from start to end, following lines instead of a box."""
        self.clear_selection()
        ax, ay = start
        fx, fy = end
        ax = max(0.0, min(ax, self.width_pt))
        fx = max(0.0, min(fx, self.width_pt))
        ay = max(0.0, min(ay, self.height_pt))
        fy = max(0.0, min(fy, self.height_pt))

        if (ay, ax) > (fy, fx):
            ax, ay, fx, fy = fx, fy, ax, ay

        lines = self._text_lines()
        if not lines:
            rect = page_rectangle(min(ax, fx), min(ay, fy), max(ax, fx), max(ay, fy))
            self.selection_text = self.page.get_selected_text(
                Poppler.SelectionStyle.GLYPH, rect
            ).strip("\n")
            self._add_regions(rect)
            self.queue_draw()
            return self.selection_text

        first_top = lines[0]["top"]
        last_bottom = lines[-1]["bottom"]
        if ay > last_bottom + 6:
            return ""
        if fy < first_top - 6:
            return ""
        if ay < first_top:
            ay = first_top
            ax = lines[0]["left"]
        if fy > last_bottom:
            fy = last_bottom
            fx = lines[-1]["right"]

        first_line = self._nearest_line(lines, ay)
        last_line = self._nearest_line(lines, fy)
        if last_line < first_line:
            first_line, last_line = last_line, first_line

        parts = []
        for index in range(first_line, last_line + 1):
            line = lines[index]
            if first_line == last_line:
                text, rect = self._line_text(line, min(ax, fx), max(ax, fx))
            elif index == first_line:
                text, rect = self._line_text(line, ax, None)
            elif index == last_line:
                text, rect = self._line_text(line, None, fx)
            else:
                text, rect = self._line_text(line)
            if rect is not None:
                self._add_regions(rect)
            if text:
                parts.append(text)

        self.selection_text = "\n".join(parts).strip("\n")
        self.queue_draw()
        return self.selection_text

    def select_all(self):
        self.clear_selection()
        rect = page_rectangle(0, 0, self.width_pt, self.height_pt)
        self.selection_text = self.page.get_selected_text(
            Poppler.SelectionStyle.GLYPH, rect
        ).strip("\n")
        self._add_regions(rect)
        self.queue_draw()
        return self.selection_text

    # ---------------------------------------------------------------- events

    def _on_button_press(self, _widget, event):
        if event.button == 3:
            self.window.show_page_menu(self, event)
            return True
        if event.button != 1:
            return False
        self._press_active = True
        self.window.start_selection(
            self.index, event.x / self.zoom, event.y / self.zoom
        )
        return True

    def _on_motion(self, _widget, event):
        if not self._press_active:
            return False
        self.window.update_selection(self.index, event.x, event.y)
        return True

    def _on_button_release(self, _widget, event):
        if event.button != 1 or not self._press_active:
            return False
        self._press_active = False
        self.window.finish_selection()
        return True


class LightPdfWindow(Gtk.ApplicationWindow):
    def __init__(self, application):
        super().__init__(application=application)
        self.set_default_size(940, 780)
        self.set_position(Gtk.WindowPosition.CENTER)

        self.document = None
        self.pages = []
        self.zoom = 1.0
        self.fit_mode = "width"
        self.max_page_width = 595.0
        self.max_page_height = 842.0
        self.current_page = 0
        self.open_path = None
        self._pending_path = None
        self._updating_page = False
        self._scroll_idle = 0
        self._resize_id = 0
        self._fit_attempts = 0
        self._selecting = False
        self._selection_anchor = None
        self._selection_focus = None
        self._selection_text = ""
        self._selection_pages = []
        self._context_menu = None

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
        self.filename_label.set_max_width_chars(28)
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
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(120)
        self.add(self.stack)

        self.empty_page = self._build_empty_page()
        self.loading_page = self._build_loading_page()
        self.scrolled = Gtk.ScrolledWindow()
        self.scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.scrolled.get_style_context().add_class("reader-canvas")
        self.scrolled.connect("size-allocate", self._on_viewport_resize)
        self.scrolled.connect("scroll-event", self._on_scroll_event)

        self.page_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=PAGE_SPACING, margin=PAGE_MARGIN
        )
        self.scrolled.add(self.page_box)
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
                encrypted = error.code == Poppler.Error.ENCRYPTED
                if encrypted:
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
        dialog = Gtk.Dialog(
            title="Password required",
            transient_for=self,
            modal=True,
        )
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
        self._selecting = False
        self._selection_anchor = None
        self._selection_focus = None

        self.document = document
        self.open_path = path
        self.current_page = 0
        self.fit_mode = "width"
        self.zoom = 1.0
        self._fit_attempts = 0

        for child in self.page_box.get_children():
            child.destroy()
        self.pages = []

        page_count = document.get_n_pages()
        widths = []
        heights = []
        for index in range(page_count):
            page = document.get_page(index)
            view = PageView(page, self, index)
            widths.append(view.width_pt)
            heights.append(view.height_pt)
            self.pages.append(view)
            self.page_box.pack_start(view, False, False, 0)

        self.max_page_width = max(widths) if widths else 595.0
        self.max_page_height = max(heights) if heights else 842.0

        self.page_box.show_all()
        self.page_spin.set_range(1, page_count)
        self._updating_page = True
        self.page_spin.set_value(1)
        self._updating_page = False
        self.page_total.set_text("/ %d" % page_count)
        self._set_controls_sensitive(True)
        self._set_controls_visible(True)
        self.spinner.stop()
        self.stack.set_visible_child(self.scrolled)
        self.header.set_title(os.path.basename(path) or APP_NAME)
        self.set_title(os.path.basename(path) or APP_NAME)
        self.filename_label.set_text(os.path.basename(path) or APP_NAME)
        self.filename_label.set_tooltip_text(path)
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

    # ------------------------------------------------------------- selection

    def start_selection(self, page_index, x, y):
        self._clear_selection()
        point = (page_index, x, y)
        self._selection_anchor = point
        self._selection_focus = point
        self._selecting = True

    def update_selection(self, source_index, x, y):
        if not self._selecting:
            return
        point = self._map_selection_point(source_index, x, y)
        if point is None:
            return
        self._selection_focus = point
        self._compute_selection()

    def finish_selection(self):
        self._selecting = False
        if self._selection_text:
            self._set_primary_selection(self._selection_text)

    def _map_selection_point(self, source_index, x, y):
        if not self.pages:
            return None
        source = self.pages[source_index]
        source_alloc = source.get_allocation()
        global_x = source_alloc.x + x
        global_y = source_alloc.y + y

        target = source
        local_y = y
        first_alloc = self.pages[0].get_allocation()
        if global_y < first_alloc.y:
            target = self.pages[0]
            local_y = 0.0
        else:
            found = False
            for page in self.pages:
                alloc = page.get_allocation()
                if alloc.height <= 0:
                    continue
                if alloc.y <= global_y <= alloc.y + alloc.height:
                    target = page
                    local_y = global_y - alloc.y
                    found = True
                    break
            if not found:
                previous = self.pages[0]
                for page in self.pages:
                    alloc = page.get_allocation()
                    if global_y < alloc.y:
                        previous_alloc = previous.get_allocation()
                        previous_gap = global_y - (
                            previous_alloc.y + previous_alloc.height
                        )
                        next_gap = alloc.y - global_y
                        if previous_gap <= next_gap:
                            target = previous
                            local_y = previous_alloc.height
                        else:
                            target = page
                            local_y = 0.0
                        found = True
                        break
                    previous = page
                if not found:
                    target = self.pages[-1]
                    local_y = target.get_allocation().height

        local_x = global_x - target.get_allocation().x
        local_x = max(0.0, min(local_x, target.get_allocated_width()))
        local_y = max(0.0, min(local_y, target.get_allocated_height()))
        return (target.index, local_x / self.zoom, local_y / self.zoom)

    def _compute_selection(self):
        if not self._selection_anchor or not self._selection_focus:
            return
        for index in self._selection_pages:
            if 0 <= index < len(self.pages):
                self.pages[index].clear_selection()
        self._selection_pages = []
        self._selection_text = ""

        a_page, ax, ay = self._selection_anchor
        f_page, fx, fy = self._selection_focus
        if a_page > f_page:
            a_page, f_page = f_page, a_page
            ax, ay, fx, fy = fx, fy, ax, ay

        if a_page == f_page:
            page = self.pages[a_page]
            self._selection_text = page.select_linear((ax, ay), (fx, fy))
            self._selection_pages = [a_page]
        else:
            texts = []
            start_page = self.pages[a_page]
            text = start_page.select_linear(
                (ax, ay), (start_page.width_pt, start_page.height_pt)
            )
            if text:
                texts.append(text)
            self._selection_pages.append(a_page)

            for index in range(a_page + 1, f_page):
                page = self.pages[index]
                text = page.select_all()
                if text:
                    texts.append(text)
                self._selection_pages.append(index)

            end_page = self.pages[f_page]
            text = end_page.select_linear((0.0, 0.0), (fx, fy))
            if text:
                texts.append(text)
            self._selection_pages.append(f_page)

            self._selection_text = "\n".join(texts).strip("\n")

    def _clear_selection(self):
        for index in self._selection_pages:
            if 0 <= index < len(self.pages):
                self.pages[index].clear_selection()
        self._selection_pages = []
        self._selection_text = ""

    def _refresh_selection(self):
        if self._selection_pages and self._selection_anchor and self._selection_focus:
            self._compute_selection()

    def select_all(self):
        if not self.pages:
            return
        self._selecting = False
        last = len(self.pages) - 1
        self._selection_anchor = (0, 0.0, 0.0)
        self._selection_focus = (
            last,
            self.pages[last].width_pt,
            self.pages[last].height_pt,
        )
        self._compute_selection()
        if self._selection_text:
            self._set_primary_selection(self._selection_text)

    def copy_selection(self):
        if not self._selection_text:
            return
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clipboard.set_text(self._selection_text, -1)
        clipboard.store()

    def _set_primary_selection(self, text):
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY)
        clipboard.set_text(text, -1)

    def show_page_menu(self, page, event):
        menu = Gtk.Menu()
        copy_item = Gtk.MenuItem(label="Copy")
        copy_item.set_sensitive(bool(self._selection_text))
        copy_item.connect("activate", lambda _item: self.copy_selection())
        select_item = Gtk.MenuItem(label="Select All")
        select_item.connect("activate", lambda _item: self.select_all())
        menu.append(copy_item)
        menu.append(select_item)
        menu.show_all()
        menu.connect("hide", self._on_context_menu_hide)
        self._context_menu = menu
        menu.popup_at_pointer(event)

    def _on_context_menu_hide(self, _menu):
        self._context_menu = None

    # ----------------------------------------------------------------- zoom

    def _on_zoom_preset(self, _button, mode):
        if not self.pages:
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
        if not self.pages:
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
        width_scale = available_w / self.max_page_width
        if self.fit_mode == "page":
            height_scale = available_h / self.max_page_height
            target = min(width_scale, height_scale)
        else:
            target = width_scale
        target = max(MIN_ZOOM, min(MAX_ZOOM, target))
        self.set_zoom(target, self.fit_mode)
        return False

    def set_zoom(self, zoom, fit_mode=None):
        if not self.pages:
            return
        zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        if fit_mode is not None:
            self.fit_mode = fit_mode
        elif abs(zoom - self.zoom) < 1e-6:
            self._update_zoom_label()
            return
        elif self.fit_mode in ("width", "page"):
            self.fit_mode = "custom"

        anchor = self._anchor()
        self.zoom = zoom
        for page in self.pages:
            page.apply_zoom(zoom)
        self._refresh_selection()
        self._update_zoom_label()
        self.page_box.queue_resize()
        GLib.idle_add(self._restore_anchor, anchor, 0)
        GLib.idle_add(self._refresh_current_page)

    def zoom_by(self, factor):
        if not self.pages:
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

    def _anchor(self):
        value = self.adjustment.get_value()
        for index, page in enumerate(self.pages):
            allocation = page.get_allocation()
            if allocation.height <= 0:
                continue
            if allocation.y <= value < allocation.y + allocation.height:
                ratio = (value - allocation.y) / allocation.height
                return index, max(0.0, min(1.0, ratio))
        return 0, 0.0

    def _restore_anchor(self, anchor, attempt):
        if not self.pages:
            return False
        index, ratio = anchor
        index = max(0, min(index, len(self.pages) - 1))
        page = self.pages[index]
        allocation = page.get_allocation()
        expected = round(page.height_pt * self.zoom)
        if abs(allocation.height - expected) > 2 and attempt < 8:
            GLib.timeout_add(20, self._restore_anchor, anchor, attempt + 1)
            return False
        target = allocation.y + ratio * max(1, allocation.height)
        self.adjustment.set_value(max(0.0, target - PAGE_MARGIN))
        return False

    # ------------------------------------------------------------- scrolling

    def _on_viewport_resize(self, _widget, _allocation):
        if not self.pages or self.fit_mode not in ("width", "page"):
            return
        if self._resize_id:
            GLib.source_remove(self._resize_id)
        self._resize_id = GLib.timeout_add(140, self._refit)

    def _refit(self):
        self._resize_id = 0
        if self.pages and self.fit_mode in ("width", "page"):
            self._apply_fit()
        return False

    def _on_scroll(self, _adjustment):
        if self._scroll_idle:
            return
        self._scroll_idle = GLib.idle_add(self._scroll_settled)

    def _scroll_settled(self):
        self._scroll_idle = 0
        if not self.pages:
            return False
        self._refresh_current_page()
        self._release_far_pages()
        return False

    def _visible_range(self):
        top = self.adjustment.get_value()
        bottom = top + self.adjustment.get_page_size()
        first = 0
        last = len(self.pages) - 1
        for index, page in enumerate(self.pages):
            allocation = page.get_allocation()
            if allocation.y + allocation.height >= top:
                first = index
                break
        for index, page in enumerate(self.pages):
            allocation = page.get_allocation()
            if allocation.y > bottom:
                last = max(first, index - 1)
                break
        return first, last

    def _refresh_current_page(self):
        if not self.pages:
            return
        first, last = self._visible_range()
        if first == last:
            index = first
        else:
            middle = self.adjustment.get_value() + self.adjustment.get_page_size() * 0.4
            index = first
            for candidate in range(first, last + 1):
                allocation = self.pages[candidate].get_allocation()
                if allocation.y <= middle:
                    index = candidate
                else:
                    break
        self.current_page = index
        if int(self.page_spin.get_value()) != index + 1:
            self._updating_page = True
            self.page_spin.set_value(index + 1)
            self._updating_page = False

    def _release_far_pages(self):
        first, last = self._visible_range()
        keep_first = max(0, first - 3)
        keep_last = min(len(self.pages) - 1, last + 3)
        for index, page in enumerate(self.pages):
            if index < keep_first or index > keep_last:
                page.release()

    def _on_scroll_event(self, _widget, event):
        if not self.pages:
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
        if self._updating_page or not self.pages:
            return
        self.go_to_page(int(spin.get_value()) - 1)

    def go_to_page(self, index):
        if not self.pages:
            return
        index = max(0, min(index, len(self.pages) - 1))
        allocation = self.pages[index].get_allocation()
        self.adjustment.set_value(max(0.0, allocation.y - PAGE_MARGIN))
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
        if control and key.lower() == "c":
            if self._selection_text:
                self.copy_selection()
                return True
        if control and key.lower() == "a":
            if self.pages:
                self.select_all()
                return True
        if control and key in ("equal", "plus", "KP_Add"):
            self.zoom_by(1.25)
            return True
        if control and key in ("minus", "KP_Subtract"):
            self.zoom_by(0.8)
            return True
        if control and key in ("0", "KP_0"):
            if self.pages:
                self.set_zoom(1.0, "custom")
            return True
        if key == "F11":
            if self.is_maximized():
                self.unmaximize()
            self.fullscreen() if not self._is_fullscreen() else self.unfullscreen()
            return True
        if key == "Escape" and self._is_fullscreen():
            self.unfullscreen()
            return True
        if control and key == "Home" and self.pages:
            self.go_to_page(0)
            return True
        if control and key == "End" and self.pages:
            self.go_to_page(len(self.pages) - 1)
            return True
        if not control and self.pages:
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
