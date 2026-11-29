Name:           light-pdf
Version:        1.1.1
Release:        1%{?dist}
Summary:        Small PDF reader with text selection
License:        MIT
URL:            https://github.com/tanhank/light-pdf
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch
Requires:       python3-gobject
Requires:       poppler-glib
Requires:       gtk3

%description
Light-PDF is a minimal GTK PDF reader built on Poppler. It supports
continuous scrolling, fit width and fit page zoom, page navigation,
drag text selection across pages, copy, and select all.

%prep
%setup -q

%build

%install
install -Dm755 src/light_pdf.py %{buildroot}%{_bindir}/light-pdf
install -Dm644 data/io.github.tanhank.LightPdf.desktop \
    %{buildroot}%{_datadir}/applications/io.github.tanhank.LightPdf.desktop
for size in 16 24 32 48 64 128 256 512; do
    install -Dm644 "data/icons/hicolor/${size}x${size}/apps/io.github.tanhank.LightPdf.png" \
        "%{buildroot}%{_datadir}/icons/hicolor/${size}x${size}/apps/io.github.tanhank.LightPdf.png"
done

%files
%{_bindir}/light-pdf
%{_datadir}/applications/io.github.tanhank.LightPdf.desktop
%{_datadir}/icons/hicolor/*/apps/io.github.tanhank.LightPdf.png
%doc README.md LICENSE

%changelog
* Sun Nov 29 2026 Hank Tan <tanhank.dev@gmail.com> - 1.1.0-1
- Initial release
