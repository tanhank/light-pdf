#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NAME="light-pdf"
VERSION="$(sed -n 's/^VERSION = "\([^"]*\)"/\1/p' "$ROOT/src/light_pdf.py" | head -n1)"
ICON="io.github.tanhank.LightPdf.png"
DESKTOP="io.github.tanhank.LightPdf.desktop"
BUILD="$ROOT/build"
DIST="$ROOT/dist"
STAGE="$BUILD/stage"

if [ -z "$VERSION" ]; then
    echo "Could not read the version from src/light_pdf.py" >&2
    exit 1
fi

rm -rf "$BUILD" "$DIST"
mkdir -p "$STAGE/usr/bin" "$STAGE/usr/share/applications" \
    "$STAGE/usr/share/doc/$NAME" "$DIST"

install -m755 "$ROOT/src/light_pdf.py" "$STAGE/usr/bin/light-pdf"
install -Dm644 "$ROOT/data/$DESKTOP" \
    "$STAGE/usr/share/applications/$DESKTOP"
for size in 16 24 32 48 64 128 256 512; do
    install -Dm644 "$ROOT/data/icons/hicolor/${size}x${size}/apps/$ICON" \
        "$STAGE/usr/share/icons/hicolor/${size}x${size}/apps/$ICON"
done
install -m644 "$ROOT/README.md" "$STAGE/usr/share/doc/$NAME/README.md"
install -m644 "$ROOT/LICENSE" "$STAGE/usr/share/doc/$NAME/LICENSE"

# ---------------------------------------------------------------- Debian

DEB="$BUILD/deb"
mkdir -p "$DEB/DEBIAN"
cp -a "$STAGE/usr" "$DEB/"

INSTALLED_SIZE="$(du -sk "$DEB/usr" | cut -f1)"
cat > "$DEB/DEBIAN/control" <<EOF
Package: $NAME
Version: $VERSION
Section: graphics
Priority: optional
Architecture: all
Depends: python3, python3-gi, gir1.2-gtk-3.0, gir1.2-poppler-0.18
Installed-Size: $INSTALLED_SIZE
Maintainer: Hank Tan <tanhank.dev@gmail.com>
Homepage: https://github.com/tanhank/light-pdf
Description: Small PDF reader with text selection
 Light-PDF is a minimal GTK PDF reader built on Poppler. It supports
 continuous scrolling, fit width and fit page zoom, page navigation,
 drag text selection across pages, copy, and select all.
EOF
chmod 644 "$DEB/DEBIAN/control"

(
    cd "$DEB"
    find usr -type f -print0 | sort -z | xargs -0 md5sum > DEBIAN/md5sums
)
chmod 644 "$DEB/DEBIAN/md5sums"
printf '2.0\n' > "$BUILD/debian-binary"

tar -C "$DEB" --owner=0 --group=0 --numeric-owner \
    -cJf "$BUILD/control.tar.xz" DEBIAN
tar -C "$DEB" --owner=0 --group=0 --numeric-owner \
    -cJf "$BUILD/data.tar.xz" usr
(
    cd "$BUILD"
    ar rD "$DIST/${NAME}_${VERSION}_all.deb" \
        debian-binary control.tar.xz data.tar.xz
)

# ------------------------------------------------------------------- RPM

RPMTOP="$BUILD/rpmbuild"
mkdir -p "$RPMTOP/BUILD" "$RPMTOP/RPMS" "$RPMTOP/SOURCES" \
    "$RPMTOP/SPECS" "$RPMTOP/SRPMS"

SOURCE="$BUILD/source/$NAME-$VERSION"
mkdir -p "$SOURCE"
cp -a "$ROOT/src" "$ROOT/data" "$ROOT/README.md" "$ROOT/LICENSE" "$SOURCE/"
tar -C "$BUILD/source" -czf "$RPMTOP/SOURCES/$NAME-$VERSION.tar.gz" \
    "$NAME-$VERSION"
cp "$ROOT/packaging/rpm/light-pdf.spec" "$RPMTOP/SPECS/"

if command -v rpmbuild >/dev/null 2>&1; then
    RPMBUILD="$(command -v rpmbuild)"
    RPM_DEFINES=()
else
    if ! command -v rpm >/dev/null 2>&1; then
        echo "rpmbuild is not installed and rpm was not found" >&2
        exit 1
    fi
    # Fedora 45 ships rpm without rpm-build. Use rpmbuild from a local
    # prefix, with the helper paths pointed at that prefix.
    RPM_PREFIX="${RPM_PREFIX:-$HOME/.local/lib/light-pdf/rpmbuild}"
    if [ ! -x "$RPM_PREFIX/usr/bin/rpmbuild" ]; then
        mkdir -p "$BUILD/rpm-pkg"
        if command -v dnf >/dev/null 2>&1; then
            dnf download rpm-build --destdir "$BUILD/rpm-pkg" >/dev/null 2>&1 || true
        fi
        RPM_FILE="$(ls "$BUILD"/rpm-pkg/rpm-build-*.rpm 2>/dev/null | head -n1 || true)"
        if [ -z "$RPM_FILE" ]; then
            echo "rpmbuild is missing. Install rpm-build, or place the rpm in $BUILD/rpm-pkg." >&2
            exit 1
        fi
        mkdir -p "$RPM_PREFIX"
        ( cd "$RPM_PREFIX" && rpm2cpio "$RPM_FILE" | cpio -idm --quiet )
    fi
    RPMBUILD="$RPM_PREFIX/usr/bin/rpmbuild"
    RPM_DEFINES=(
        --define "__rpmuncompress $RPM_PREFIX/usr/bin/rpmuncompress"
        --define "_rpmconfigdir $RPM_PREFIX/usr/lib/rpm"
    )
fi

"$RPMBUILD" -bb "${RPM_DEFINES[@]}" --define "_topdir $RPMTOP" \
    "$RPMTOP/SPECS/light-pdf.spec"
cp "$RPMTOP"/RPMS/noarch/*.rpm "$DIST/"

echo
echo "Packages written to $DIST:"
ls -1 "$DIST"
