# Light-PDF

A small PDF reader for Linux, built with GTK 3 and Poppler.

![Light-PDF showing selected text](docs/screenshot.png)

## Features

- Continuous scrolling through every page.
- Fit width and fit page zoom, plus 100%, 125%, 150%, and 200% presets.
- Page number entry for quick jumps.
- Drag to select text on a page, or drag across page breaks to select a range.
- Copy with `Ctrl+C`, select the whole document with `Ctrl+A`, or use the right-click menu.
- Copying places text on both the clipboard and the primary selection.
- Opens password-protected PDFs.
- Accepts a file argument, a desktop drop, or the Open dialog.
- Follows the system GTK theme. Pages stay white in dark themes.
- Fullscreen reading with `F11`.

## Install

### Fedora and RHEL family

```bash
sudo dnf install ./dist/light-pdf-*.rpm
```

### Debian and Ubuntu family

```bash
sudo apt install ./dist/light-pdf_*.deb
```

Runtime dependencies are `python3-gobject`, `gtk3`, and `poppler-glib` on Fedora, or `python3-gi`, `gir1.2-gtk-3.0`, and `gir1.2-poppler-0.18` on Debian.

## Run from source

```bash
sudo dnf install python3-gobject gtk3 poppler-glib
python3 src/light_pdf.py /path/to/document.pdf
```

## Keyboard and mouse

| Action | Shortcut |
| --- | --- |
| Open a PDF | `Ctrl+O` |
| Select text | Drag across a page |
| Copy selected text | `Ctrl+C` |
| Select all text | `Ctrl+A` |
| Zoom in | `Ctrl++` |
| Zoom out | `Ctrl+-` |
| Reset zoom to 100% | `Ctrl+0` |
| Next page | `Page Down` or `Space` |
| Previous page | `Page Up` or `Shift+Space` |
| First page | `Ctrl+Home` |
| Last page | `Ctrl+End` |
| Fullscreen | `F11` |
| Quit | `Ctrl+Q` |

Right-click a page for Copy and Select All. Hold `Ctrl` while scrolling to zoom.

## Build the packages

```bash
./packaging/build.sh
```

The script writes the RPM and DEB to `dist/`. It needs `ar`, `tar`, `xz`, and `rpmbuild`. If `rpmbuild` is not installed but the `rpm` binary is, the script uses a local `rpmbuild` symlink.

## Implementation notes

Light-PDF is a single Python file. Poppler renders each page into a cached Cairo surface, and surfaces outside the visible range are released so long documents do not grow without bound. Text selection uses Poppler's text layout and selection regions, grouped into lines so a drag selects reading-order text rather than a rectangular block.

Built and tested on Fedora 45 x86_64 with GTK 3.24.52 and Poppler 26.08.0.

## License

MIT. See [LICENSE](LICENSE).
