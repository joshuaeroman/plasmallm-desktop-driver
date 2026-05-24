#!/usr/bin/env python3
"""
plasmallm-indicator.py
SPDX-FileCopyrightText: 2026 Joshua Roman
SPDX-License-Identifier: GPL-2.0-or-later

System Tray Status Indicator for active PlasmaLLM remote control sessions.
Runs natively on Wayland. Shows tooltips, notifications, and context menu to disconnect.
"""

import sys
import argparse
import dbus

try:
    from PySide6.QtCore import Qt, QObject, QTimer
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon, QMenu
    from PySide6.QtGui import QIcon, QAction, QPixmap, QPainter, QColor
except ImportError:
    try:
        from PyQt6.QtCore import Qt, QObject, QTimer
        from PyQt6.QtWidgets import QApplication, QSystemTrayIcon, QMenu
        from PyQt6.QtGui import QIcon, QAction, QPixmap, QPainter, QColor
    except ImportError:
        print("Error: PySide6 or PyQt6 is required to run the indicator.")
        sys.exit(2)


def create_tray_icon():
    # Draw a beautiful status icon (Catppuccin styling)
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Draw background shape (Catppuccin Crust #11111b)
    painter.setBrush(QColor("#11111b"))
    painter.setPen(QColor("#eba0ac"))  # Peach border
    painter.drawRoundedRect(2, 2, 28, 28, 8, 8)

    # Draw status dot (Catppuccin Green #a6e3a1)
    painter.setBrush(QColor("#a6e3a1"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(10, 10, 12, 12)

    painter.end()
    return QIcon(pixmap)


class TrayIndicator(QObject):
    def __init__(self, app_name):
        super().__init__()
        self.app_name = app_name
        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(create_tray_icon())
        self.tray.setToolTip(f"PlasmaLLM Session Active\nClient: {app_name}")

        self.setup_menu()
        self.tray.show()

        # Show a desktop notification balloon
        self.tray.showMessage(
            "PlasmaLLM Remote Active",
            f"Authorized client: {app_name}",
            QSystemTrayIcon.MessageIcon.Information,
            3000,
        )

        # Watchdog timer to automatically close if the daemon dies/crashes
        self.watchdog_timer = QTimer(self)
        self.watchdog_timer.timeout.connect(self.check_daemon)
        self.watchdog_timer.start(1500)

    def check_daemon(self):
        try:
            import dbus
            bus = dbus.SessionBus()
            if not bus.name_has_owner("com.joshuaroman.plasmallm.DesktopDriver"):
                print("[Indicator] Daemon disconnected. Exiting indicator.")
                QApplication.quit()
        except Exception:
            QApplication.quit()

    def setup_menu(self):
        self.menu = QMenu()
        self.menu.setStyleSheet("""
            QMenu {
                background-color: #1e1e2e;
                color: #cdd6f4;
                border: 1px solid #313244;
            }
            QMenu::item:selected {
                background-color: #89b4fa;
                color: #11111b;
            }
            QMenu::item:disabled {
                color: #585b70;
            }
        """)

        # Header Info
        header_action = QAction("● PlasmaLLM Session Active", self.menu)
        header_action.setEnabled(False)
        self.menu.addAction(header_action)

        client_action = QAction(f"Client: {self.app_name}", self.menu)
        client_action.setEnabled(False)
        self.menu.addAction(client_action)

        self.menu.addSeparator()

        # Disconnect Option
        disconnect_action = QAction("Disconnect", self.menu)
        disconnect_action.triggered.connect(self.on_disconnect)
        self.menu.addAction(disconnect_action)

        self.tray.setContextMenu(self.menu)

    def on_disconnect(self):
        try:
            bus = dbus.SessionBus()
            driver_obj = bus.get_object(
                "com.joshuaroman.plasmallm.DesktopDriver",
                "/com/joshuaroman/plasmallm/DesktopDriver",
            )
            driver = dbus.Interface(
                driver_obj, "com.joshuaroman.plasmallm.DesktopDriver"
            )
            driver.StopSession()
        except Exception as e:
            print(f"[Indicator] Failed to stop session via D-Bus: {e}")
            sys.exit(1)


def main():
    import os

    parser = argparse.ArgumentParser(description="PlasmaLLM Tray Status Indicator")
    parser.add_argument(
        "--app", default="External Application", help="Name of connection client"
    )
    args = parser.parse_args()

    app_name = os.environ.get("PLASMALLM_APP_NAME", args.app)

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # Do not exit when dialogs close

    if not QSystemTrayIcon.isSystemTrayAvailable():
        print("Error: System tray is not available on this system.")
        sys.exit(1)

    _indicator = TrayIndicator(app_name)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
