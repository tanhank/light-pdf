# Light‑PDF

[![Version](https://img.shields.io/badge/version-1.1.0-blue.svg)](https://github.com/tanhank/light-pdf/releases/tag/v1.1.0)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

Light‑PDF is a minimal, high‑performance PDF reader for Linux built with GTK 3 and Poppler. It focuses on fast rendering, reliable text selection, and a clean native look that follows the system theme.

---

## Screenshot

![](docs/screenshot.png)

---

## Features

- Continuous scrolling with smooth paging.
- Fit‑width / fit‑page zoom presets (100 % · 125 % · 150 % · 200 %).
- Page‑number entry for quick navigation.
- Drag‑to‑select text across page breaks, with copy to clipboard (primary & secondary).
- Password‑protected PDF support.
- Opens files via command line, desktop drop, or file‑open dialog.
- Full‑screen mode (`F11`).

---

## Installation

### From the pre‑built packages

#### Fedora / RHEL
```bash
sudo dnf install ./dist/light-pdf-1.1.0-1.fc45.noarch.rpm
```
#### Debian / Ubuntu
```bash
sudo apt install ./dist/light-pdf_1.1.0_all.deb
```

### From source
```bash
# Install runtime dependencies
sudo dnf install python3-gobject gtk3 poppler-glib   # Fedora
# or
sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-poppler-0.18   # Debian

# Run the application
python3 src/light_pdf.py /path/to/file.pdf
```

---

## Usage tips

- **Zoom**: `Ctrl++` / `Ctrl+-` or use the zoom buttons.
- **Navigation**: `Page Down` / `Space` (next), `Page Up` / `Shift+Space` (previous).
- **Select all**: `Ctrl+A`.
- **Copy**: `Ctrl+C` copies both the primary selection and clipboard.
- **Fullscreen**: `F11`.

---

## Logo & icons

The application icon `io.github.tanhank.LightPdf.png` is provided in multiple sizes under `data/icons/hicolor/*/apps/`. They are installed automatically by the package.

---

## Development

To build the Debian and RPM packages:
```bash
./packaging/build.sh
```
The build script now uses the current version (`1.1.0`) and creates:
- `dist/light-pdf_1.1.0_all.deb`
- `dist/light-pdf-1.1.0-1.fc45.noarch.rpm`

---

## License

MIT – see [LICENSE](LICENSE).
