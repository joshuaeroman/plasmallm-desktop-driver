#!/usr/bin/env python3
"""
plasmallm-auth-dialog.py
SPDX-FileCopyrightText: 2026 Joshua Roman
SPDX-License-Identifier: GPL-2.0-or-later

Consent dialog for PlasmaLLM transactional session requests.
Displays connection details and requests user permission.
Exits 0 for Authorize, 1 for Deny/Close.
"""

import sys
import argparse
import html

try:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import (
        QApplication,
        QWidget,
        QVBoxLayout,
        QHBoxLayout,
        QLabel,
        QPushButton,
        QFrame,
        QSizePolicy,
    )
    from PySide6.QtGui import QFont, QIcon, QPalette
except ImportError:
    try:
        from PyQt6.QtCore import Qt, QTimer
        from PyQt6.QtWidgets import (
            QApplication,
            QWidget,
            QVBoxLayout,
            QHBoxLayout,
            QLabel,
            QPushButton,
            QFrame,
            QSizePolicy,
        )
        from PyQt6.QtGui import QFont, QIcon, QPalette
    except ImportError:
        print("Error: PySide6 or PyQt6 is required to run the auth dialog.")
        sys.exit(2)


def get_native_stylesheet(app):
    palette = app.palette()

    # Retrieve system color roles
    window_color = palette.color(QPalette.ColorRole.Window).name()
    window_text = palette.color(QPalette.ColorRole.WindowText).name()
    base_color = palette.color(QPalette.ColorRole.Base).name()
    text_color = palette.color(QPalette.ColorRole.Text).name()

    button_color = palette.color(QPalette.ColorRole.Button).name()
    button_text = palette.color(QPalette.ColorRole.ButtonText).name()

    highlight_color = palette.color(QPalette.ColorRole.Highlight).name()
    highlight_text = palette.color(QPalette.ColorRole.HighlightedText).name()

    # Detect dark or light mode based on window color luminance
    win_rgb = palette.color(QPalette.ColorRole.Window)
    luminance = (
        0.2126 * win_rgb.red() + 0.7152 * win_rgb.green() + 0.0722 * win_rgb.blue()
    ) / 255.0
    is_dark = luminance < 0.5

    # Calculate warning/error color and dynamic hover colors
    button_qcolor = palette.color(QPalette.ColorRole.Button)
    highlight_qcolor = palette.color(QPalette.ColorRole.Highlight)

    if is_dark:
        # Breeze Dark style
        warning_color = "#e07a5f"  # Soft coral/orange
        card_border = button_qcolor.lighter(115).name()
        hover_button = button_qcolor.lighter(120).name()
        hover_highlight = highlight_qcolor.lighter(110).name()
    else:
        # Breeze Light style
        warning_color = "#b55400"  # Warm rust/orange
        card_border = button_qcolor.darker(110).name()
        hover_button = button_qcolor.darker(105).name()
        hover_highlight = highlight_qcolor.darker(110).name()

    stylesheet = f"""
    QWidget {{
        background-color: {window_color};
        color: {window_text};
    }}
    QFrame#permissions_box {{
        background-color: {base_color};
        border: 1px solid {card_border};
        border-radius: 4px;
    }}
    QLabel {{
        background-color: transparent;
        color: {window_text};
    }}
    QLabel#permission_item {{
        color: {text_color};
    }}
    QLabel#warning {{
        color: {warning_color};
    }}
    QPushButton {{
        background-color: {button_color};
        color: {button_text};
        border: 1px solid {card_border};
        border-radius: 4px;
        padding: 6px 16px;
        font-weight: bold;
    }}
    QPushButton:hover {{
        background-color: {hover_button};
    }}
    QPushButton#authorize {{
        background-color: {highlight_color};
        color: {highlight_text};
        border: 1px solid {highlight_color};
    }}
    QPushButton#authorize:hover {{
        background-color: {hover_highlight};
    }}
    """
    return stylesheet


class AuthDialog(QWidget):
    def __init__(self, app_name, pid):
        super().__init__()
        self.setWindowTitle("PlasmaLLM Client Connection Request")
        self.resize(550, 390)

        # Stays on top, dialog style
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.CustomizeWindowHint
            | Qt.WindowType.WindowTitleHint
        )

        self.setup_ui(app_name, pid)
        self.center_on_screen()

        # Watchdog timer to automatically close if the daemon dies/crashes
        self.watchdog_timer = QTimer(self)
        self.watchdog_timer.timeout.connect(self.check_daemon)
        self.watchdog_timer.start(1500)

    def check_daemon(self):
        try:
            import dbus
            bus = dbus.SessionBus()
            if not bus.name_has_owner("com.joshuaroman.plasmallm.DesktopDriver"):
                print("[Auth Dialog] Daemon disconnected. Exiting.")
                sys.exit(1)
        except Exception:
            sys.exit(1)

    def setup_ui(self, app_name, pid):
        # Apply the native stylesheet
        self.setStyleSheet(get_native_stylesheet(QApplication.instance()))

        # Main horizontal layout to split between Icon and Content
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(16)

        # Left Icon column
        icon_layout = QVBoxLayout()
        lbl_icon = QLabel()
        lbl_icon.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        # Load system theme icon reflecting connection/sharing rather than system security warning
        icon_names = [
            "network-connect",
            "emblem-shared",
            "preferences-system-network",
            "dialog-information",
        ]
        icon = QIcon()
        for name in icon_names:
            icon = QIcon.fromTheme(name)
            if not icon.isNull():
                break

        if not icon.isNull():
            lbl_icon.setPixmap(icon.pixmap(48, 48))
        icon_layout.addWidget(lbl_icon)
        icon_layout.addStretch()
        main_layout.addLayout(icon_layout)

        # Right Content column
        content_layout = QVBoxLayout()
        content_layout.setSpacing(12)

        # Header Title
        lbl_title = QLabel("PlasmaLLM Client Connection")
        lbl_title.setObjectName("title")
        title_font = QFont(self.font())
        title_font.setPointSize(title_font.pointSize() + 3)
        title_font.setBold(True)
        lbl_title.setFont(title_font)
        content_layout.addWidget(lbl_title)

        # Caller Application Info
        escaped_app = html.escape(app_name)
        app_text = f"The client application <b>{escaped_app}</b>"
        if pid:
            escaped_pid = html.escape(str(pid))
            app_text += f" (PID: {escaped_pid})"
        app_text += " is requesting to connect to your PlasmaLLM Desktop Driver."

        lbl_app = QLabel(app_text)
        lbl_app.setWordWrap(True)
        content_layout.addWidget(lbl_app)

        # Permissions List Box
        permissions_box = QFrame()
        permissions_box.setObjectName("permissions_box")
        box_layout = QVBoxLayout(permissions_box)
        box_layout.setContentsMargins(12, 12, 12, 12)
        box_layout.setSpacing(6)

        permissions = [
            "• <b>Connection:</b> Links the client to your active desktop automation session.",
            "• <b>Control:</b> Allows the client to send automation instructions and receive screenshot crops through the driver.",
            "• <b>System Sharing:</b> If not already approved, your system (KDE Portal) will prompt you next to authorize screen sharing and remote control.",
        ]
        for perm in permissions:
            lbl_perm = QLabel(perm)
            lbl_perm.setObjectName("permission_item")
            lbl_perm.setWordWrap(True)
            box_layout.addWidget(lbl_perm)

        content_layout.addWidget(permissions_box)

        # Security Warning
        lbl_warn = QLabel("Only authorize client applications you trust to control your session.")
        lbl_warn.setObjectName("warning")
        lbl_warn.setWordWrap(True)
        warn_font = QFont(self.font())
        warn_font.setBold(True)
        lbl_warn.setFont(warn_font)
        content_layout.addWidget(lbl_warn)

        content_layout.addStretch()

        # Bottom Button Bar
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(10)

        btn_deny = QPushButton("Deny")
        btn_deny.setObjectName("deny")
        btn_deny.clicked.connect(self.on_deny)

        btn_auth = QPushButton("Authorize")
        btn_auth.setObjectName("authorize")
        btn_auth.clicked.connect(self.on_authorize)

        btn_layout.addStretch()
        btn_layout.addWidget(btn_deny)
        btn_layout.addWidget(btn_auth)

        content_layout.addLayout(btn_layout)
        main_layout.addLayout(content_layout)

    def center_on_screen(self):
        primary_screen = QApplication.primaryScreen()
        if primary_screen:
            geo = primary_screen.geometry()
            self.move(geo.center() - self.rect().center())

    def on_authorize(self):
        sys.exit(0)

    def on_deny(self):
        sys.exit(1)

    def closeEvent(self, event):
        sys.exit(1)


def main():
    import os

    parser = argparse.ArgumentParser(description="PlasmaLLM Auth Dialog")
    parser.add_argument(
        "--app",
        default="Unknown Application",
        help="Name of application requesting session",
    )
    parser.add_argument(
        "--pid", default="", help="PID of application requesting session"
    )
    args = parser.parse_args()

    app_name = os.environ.get("PLASMALLM_APP_NAME", args.app)
    pid = os.environ.get("PLASMALLM_PID", args.pid)

    app = QApplication(sys.argv)
    dialog = AuthDialog(app_name, pid)
    dialog.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
