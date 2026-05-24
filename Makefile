# Makefile for PlasmaLLM Desktop Driver

PREFIX ?= /opt/plasmallm-desktop-driver
DESTDIR ?=
SPEC_FILE := packaging/rpm/plasmallm-desktop-driver.spec
GET_VERSION = grep '^Version:' $(SPEC_FILE) | awk '{print $$2}'

.PHONY: all install install-user package-version deb rpm clean check

all: check

check:
	@./check_deps.sh

INSTALL_PY_FILES := \
	plasmallm-desktop-driver.py \
	plasmallm-auth-dialog.py \
	plasmallm-indicator.py \
	plasmallm-test-applet.py

install:
	@echo "Installing to $(DESTDIR)$(PREFIX)..."
	@install -d $(DESTDIR)$(PREFIX)
	@cp -a $(INSTALL_PY_FILES) check_deps.sh requirements.txt README.md $(DESTDIR)$(PREFIX)/
	@chmod -x $(addprefix $(DESTDIR)$(PREFIX)/,$(INSTALL_PY_FILES))
	@chmod +x $(DESTDIR)$(PREFIX)/plasmallm-desktop-driver.py \
	         $(DESTDIR)$(PREFIX)/plasmallm-test-applet.py \
	         $(DESTDIR)$(PREFIX)/plasmallm-auth-dialog.py \
	         $(DESTDIR)$(PREFIX)/plasmallm-indicator.py \
	         $(DESTDIR)$(PREFIX)/check_deps.sh
	@install -d $(DESTDIR)/usr/lib/systemd/user
	@cat packaging/systemd/plasmallm-desktop-driver.service | \
		sed "s|/opt/plasmallm-desktop-driver|$(PREFIX)|" > \
		$(DESTDIR)/usr/lib/systemd/user/plasmallm-desktop-driver.service
	@chmod 644 $(DESTDIR)/usr/lib/systemd/user/plasmallm-desktop-driver.service
	@install -d $(DESTDIR)/usr/share/applications
	@cat packaging/com.joshuaroman.plasmallm.DesktopDriver.desktop | \
		sed "s|EXEC_PATH|/usr/bin/python3 $(PREFIX)/plasmallm-desktop-driver.py|" > \
		$(DESTDIR)/usr/share/applications/com.joshuaroman.plasmallm.DesktopDriver.desktop
	@chmod 644 $(DESTDIR)/usr/share/applications/com.joshuaroman.plasmallm.DesktopDriver.desktop

install-user:
	@echo "Installing user-local systemd service..."
	@mkdir -p $(HOME)/.config/systemd/user
	@VENV_PYTHON="$(PWD)/.venv/bin/python3"; \
	if [ -f "$$VENV_PYTHON" ]; then \
		PYTHON_EXEC="$$VENV_PYTHON"; \
	else \
		PYTHON_EXEC="/usr/bin/python3"; \
	fi; \
	cat packaging/systemd/plasmallm-desktop-driver.service | \
		sed "s|ExecStart=.*|ExecStart=$$PYTHON_EXEC $(PWD)/plasmallm-desktop-driver.py|" > \
		$(HOME)/.config/systemd/user/plasmallm-desktop-driver.service
	@systemctl --user daemon-reload
	@mkdir -p $(HOME)/.local/share/applications
	@cat packaging/com.joshuaroman.plasmallm.DesktopDriver.desktop | \
		sed "s|EXEC_PATH|$$PYTHON_EXEC $(PWD)/plasmallm-desktop-driver.py|" > \
		$(HOME)/.local/share/applications/com.joshuaroman.plasmallm.DesktopDriver.desktop
	@chmod 644 $(HOME)/.local/share/applications/com.joshuaroman.plasmallm.DesktopDriver.desktop
	@echo "User installation complete. Scripts will run from $(PWD)."

package-version:
	@CURRENT_VERSION=$$($(GET_VERSION)); \
	if [ -n "$(VERSION)" ]; then \
		NEW_VERSION="$(VERSION)"; \
	elif [ -t 0 ]; then \
		read -p "Enter new version number (current: $$CURRENT_VERSION) [Press Enter to keep current]: " NEW_VERSION; \
	else \
		NEW_VERSION=""; \
	fi; \
	if [ -n "$$NEW_VERSION" ] && [ "$$NEW_VERSION" != "$$CURRENT_VERSION" ]; then \
		sed -i 's/^Version:.*/Version:        '$$NEW_VERSION'/' $(SPEC_FILE); \
		echo "Updated spec file to version $$NEW_VERSION"; \
	fi

deb: package-version
	@CURRENT_VERSION=$$($(GET_VERSION)); \
	DEB_DIR=build/deb/fakeroot; \
	echo "Building Debian package (version $$CURRENT_VERSION)..."; \
	rm -rf build/deb; \
	mkdir -p $$DEB_DIR/DEBIAN; \
	$(MAKE) install DESTDIR=$$DEB_DIR; \
	echo "Package: plasmallm-desktop-driver" > $$DEB_DIR/DEBIAN/control; \
	echo "Version: $$CURRENT_VERSION" >> $$DEB_DIR/DEBIAN/control; \
	echo "Section: utils" >> $$DEB_DIR/DEBIAN/control; \
	echo "Priority: optional" >> $$DEB_DIR/DEBIAN/control; \
	echo "Architecture: all" >> $$DEB_DIR/DEBIAN/control; \
	echo "Depends: python3, python3-dbus, python3-gi, python3-pyside6 | python3-pyqt6, python3-pillow, gstreamer1.0-tools, gstreamer1.0-pipewire" >> $$DEB_DIR/DEBIAN/control; \
	echo "Maintainer: Joshua Roman <jeroman1192@gmail.com>" >> $$DEB_DIR/DEBIAN/control; \
	echo "Description: General-purpose LLM desktop automation driver daemon" >> $$DEB_DIR/DEBIAN/control; \
	echo " Companion driver daemon for general-purpose LLM desktop automation and the PlasmaLLM KDE widget." >> $$DEB_DIR/DEBIAN/control; \
	dpkg-deb --root-owner-group --build $$DEB_DIR build/plasmallm-desktop-driver_$$CURRENT_VERSION\_all.deb; \
	echo "Created build/plasmallm-desktop-driver_$$CURRENT_VERSION\_all.deb"

rpm: package-version
	@CURRENT_VERSION=$$($(GET_VERSION)); \
	RPM_DIR=$$(pwd)/build/rpm; \
	echo "Building RPM package (version $$CURRENT_VERSION)..."; \
	rm -rf build/rpm; \
	mkdir -p $$RPM_DIR/{BUILD,RPMS,SOURCES,SPECS,SRPMS}; \
	TARBALL=plasmallm-desktop-driver-$$CURRENT_VERSION.tar.gz; \
	tar -czf $$RPM_DIR/SOURCES/$$TARBALL --transform "s|^|plasmallm-desktop-driver-$$CURRENT_VERSION/|" --exclude=build --exclude=.git --exclude=.venv --exclude=.ruff_cache --exclude=__pycache__ --exclude=reference --exclude=.antigravitycli *; \
	rpmbuild --define "_topdir $$RPM_DIR" -ba $(SPEC_FILE); \
	cp $$RPM_DIR/RPMS/noarch/*.rpm build/; \
	cp $$RPM_DIR/SRPMS/*.rpm build/; \
	echo "Created RPMs in build/"

clean:
	@echo "Cleaning up..."
	@rm -rf build
