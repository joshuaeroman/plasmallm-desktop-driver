#!/usr/bin/env bash
# check_deps.sh
# SPDX-FileCopyrightText: 2026 Joshua Roman
# SPDX-License-Identifier: GPL-2.0-or-later

set -e

echo "=== PlasmaLLM Desktop Driver Dependency Checker ==="

check_cmd() {
    if ! command -v "$1" &> /dev/null; then
        echo "   [WARNING] $1 is not installed."
        return 1
    else
        echo "   [OK] $1 found."
        return 0
    fi
}

check_python_module() {
    if ! python3 -c "import $1" &> /dev/null; then
        echo "   [WARNING] Python module '$1' is missing."
        return 1
    else
        echo "   [OK] Python module '$1' found."
        return 0
    fi
}

check_python_gi() {
    if ! python3 -c "from gi.repository import GLib" &> /dev/null; then
        echo "   [WARNING] PyGObject (gi.repository) is missing."
        return 1
    else
        echo "   [OK] PyGObject (gi.repository) found."
        return 0
    fi
}

check_gui_library() {
    if python3 -c "import PySide6" &> /dev/null; then
        echo "   [OK] PySide6 found."
        return 0
    elif python3 -c "import PyQt6" &> /dev/null; then
        echo "   [OK] PyQt6 found."
        return 0
    else
        echo "   [WARNING] Neither PySide6 nor PyQt6 found. GUI components will fail."
        return 1
    fi
}

MISSING_DEPS=0

check_cmd python3 || MISSING_DEPS=1
check_cmd gst-launch-1.0 || MISSING_DEPS=1
check_python_module PIL || MISSING_DEPS=1
check_python_module dbus || MISSING_DEPS=1
check_python_gi || MISSING_DEPS=1
check_gui_library || MISSING_DEPS=1

if [ $MISSING_DEPS -ne 0 ]; then
    echo ""
    echo "[!] Some dependencies are missing. Please install them using your package manager."
    echo "    On Fedora/RHEL:"
    echo "        sudo dnf install gstreamer1 gstreamer1-plugins-base pipewire-gstreamer python3-pillow python3-dbus python3-gobject python3-pyside6"
    echo "    On Ubuntu/Debian:"
    echo "        sudo apt install gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-pipewire python3-pillow python3-dbus python3-gi python3-pyside6"
    echo "    Alternatively, you can install python dependencies via pip:"
    echo "        pip install -r requirements.txt"
    echo ""
    exit 1
else
    echo "   All dependencies satisfied!"
    exit 0
fi

