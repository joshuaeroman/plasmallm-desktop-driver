Name:           plasmallm-desktop-driver
Version:        1.0.0
Release:        1%{?dist}
Summary:        General-purpose LLM desktop automation driver daemon
License:        GPL-2.0-or-later
URL:            https://github.com/joshuaroman/plasmallm-desktop-driver
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

Requires:       python3
Requires:       python3-pillow
Requires:       python3-dbus
Requires:       python3-gobject
Requires:       (python3-pyside6 or python3-pyqt6)
Requires:       gstreamer1
Requires:       gstreamer1-plugins-base
Requires:       pipewire-gstreamer

%description
Companion driver daemon for general-purpose LLM desktop automation and the PlasmaLLM KDE widget.

%prep
%setup -q

%build

%install
rm -rf $RPM_BUILD_ROOT
make install DESTDIR=$RPM_BUILD_ROOT

%clean
rm -rf $RPM_BUILD_ROOT

%files
/opt/plasmallm-desktop-driver/
/usr/lib/systemd/user/plasmallm-desktop-driver.service
/usr/share/applications/com.joshuaroman.plasmallm.DesktopDriver.desktop

%post
echo "To enable the service for your user, run:"
echo "  systemctl --user enable plasmallm-desktop-driver"
echo "  systemctl --user start plasmallm-desktop-driver"

%changelog
* Sun May 24 2026 Joshua Roman - 1.0.0-1
- Initial release as plasmallm-desktop-driver
