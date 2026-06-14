#!/usr/bin/env python3
"""
random_color_clicker.py
SPDX-FileCopyrightText: 2026 Joshua Roman
SPDX-License-Identifier: GPL-2.0-or-later

A premium Python GUI application that spawns a window with a randomly colored button.
When clicked, it displays the click count via a dynamically appearing label.
Supports launching multiple instances concurrently.
"""

import sys
import random


# Generate a random, vibrant HSL color that is guaranteed to look premium and readable
def get_random_vibrant_color():
    h = random.randint(0, 360)  # nosec B311
    s = random.randint(75, 95)  # nosec B311
    lightness = random.randint(55, 70)  # nosec B311
    return f"hsl({h}, {s}%, {lightness}%)"


# Try to use PySide6 or PyQt6 for a modern, hardware-accelerated GUI with rich stylesheets.
# Fall back to Tkinter if Qt is not installed.
try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QApplication,
        QWidget,
        QVBoxLayout,
        QPushButton,
        QLabel,
    )

    GUI_LIB = "pyside"
except ImportError:
    try:
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import (
            QApplication,
            QWidget,
            QVBoxLayout,
            QPushButton,
            QLabel,
        )

        GUI_LIB = "pyqt"
    except ImportError:
        import tkinter as tk

        GUI_LIB = "tkinter"

if GUI_LIB in ("pyside", "pyqt"):

    class ColorClickerWindow(QWidget):
        def __init__(self):
            super().__init__()
            self.click_count = 0
            self.current_color = get_random_vibrant_color()
            self.init_ui()

        def init_ui(self):
            self.setWindowTitle("Color Clicker")
            self.resize(380, 240)

            # Premium dark mode background styling
            self.setStyleSheet("""
                QWidget {
                    background-color: #11111b; /* Catppuccin Crust */
                    color: #cdd6f4;            /* Catppuccin Text */
                    font-family: 'Segoe UI', 'Inter', 'Outfit', sans-serif;
                }
            """)

            # Main Layout
            layout = QVBoxLayout(self)
            layout.setContentsMargins(30, 30, 30, 30)
            layout.setSpacing(20)
            layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

            # Title / Header
            self.title_label = QLabel("Interactive Clicker")
            self.title_label.setStyleSheet(
                "color: #a6adc8; font-size: 14px; font-weight: bold; letter-spacing: 1px;"
            )
            self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(self.title_label)

            # Randomly Colored Button
            self.button = QPushButton("Click Me!")
            self.button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.update_button_style()
            self.button.clicked.connect(self.on_button_clicked)
            layout.addWidget(self.button)

            # Click Count Label
            self.count_label = QLabel("Clicks: 0")
            self.count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.count_label.setStyleSheet("""
                color: #cba6f7; /* Mauve */
                font-size: 18px;
                font-weight: bold;
                padding: 10px;
                background-color: #181825; /* Catppuccin Mantle */
                border-radius: 8px;
                border: 1px solid #313244;
            """)
            layout.addWidget(self.count_label)

            # Reset Button
            self.reset_button = QPushButton("Reset")
            self.reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.reset_button.setStyleSheet("""
                QPushButton {
                    background-color: #313244;
                    color: #cdd6f4;
                    font-size: 12px;
                    font-weight: bold;
                    border: none;
                    border-radius: 6px;
                    padding: 8px 16px;
                }
                QPushButton:hover {
                    background-color: #45475a;
                }
                QPushButton:pressed {
                    background-color: #585b70;
                }
            """)
            self.reset_button.clicked.connect(self.on_reset_clicked)
            layout.addWidget(self.reset_button)

        def update_button_style(self):
            # Dynamic stylesheet application for the button to support hover/active transitions
            self.button.setStyleSheet(f"""
                QPushButton {{
                    background-color: {self.current_color};
                    color: #11111b;
                    font-size: 16px;
                    font-weight: bold;
                    border: none;
                    border-radius: 10px;
                    padding: 14px 28px;
                }}
                QPushButton:hover {{
                    background-color: {self.current_color};
                    opacity: 0.9;
                    border: 2px solid #ffffff;
                }}
                QPushButton:pressed {{
                    background-color: #ffffff;
                }}
            """)

        def on_button_clicked(self):
            self.click_count += 1
            self.count_label.setText(f"Clicks: {self.click_count}")

        def on_reset_clicked(self):
            self.click_count = 0
            self.current_color = get_random_vibrant_color()
            self.update_button_style()
            self.count_label.setText("Clicks: 0")


    def main():
        app = QApplication(sys.argv)
        window = ColorClickerWindow()
        window.show()
        sys.exit(app.exec())

else:
    # Tkinter Fallback Implementation
    class TkinterColorClickerApp:
        def __init__(self, root):
            self.root = root
            self.root.title("Color Clicker")
            self.root.geometry("380x240")
            self.root.configure(bg="#11111b")

            self.click_count = 0
            self.current_color = get_random_vibrant_color()

            # Main container
            self.frame = tk.Frame(root, bg="#11111b")
            self.frame.pack(expand=True, fill="both", padx=30, pady=30)

            # Header
            self.title_label = tk.Label(
                self.frame,
                text="INTERACTIVE CLICKER",
                fg="#a6adc8",
                bg="#11111b",
                font=("Helvetica", 10, "bold"),
            )
            self.title_label.pack(pady=(0, 15))

            # Button
            self.button = tk.Button(
                self.frame,
                text="Click Me!",
                font=("Helvetica", 12, "bold"),
                bd=0,
                padx=20,
                pady=10,
                activebackground="#ffffff",
                cursor="hand2",
                command=self.on_button_clicked,
            )
            self.update_button_style()
            self.button.pack(pady=10)

            # Count Label
            self.count_label = tk.Label(
                self.frame,
                text="Clicks: 0",
                font=("Helvetica", 14, "bold"),
                fg="#cba6f7",
                bg="#181825",
                highlightbackground="#313244",
                highlightcolor="#313244",
                highlightthickness=1,
                padx=15,
                pady=8,
            )
            self.count_label.pack(pady=(15, 0), fill="x")

            # Reset Button
            self.reset_button = tk.Button(
                self.frame,
                text="Reset",
                font=("Helvetica", 10, "bold"),
                bd=0,
                padx=10,
                pady=5,
                bg="#313244",
                fg="#cdd6f4",
                activebackground="#45475a",
                activeforeground="#cdd6f4",
                cursor="hand2",
                command=self.on_reset_clicked,
            )
            self.reset_button.pack(pady=10)

        def update_button_style(self):
            # Convert HSL format to Hex/RGB or compatible color name for tkinter
            # Let's parse/generate hex directly for Tkinter's background
            h = random.randint(0, 360)  # nosec B311
            s = random.randint(75, 95) / 100.0  # nosec B311
            lightness = random.randint(55, 70) / 100.0  # nosec B311

            # HSL to RGB conversion
            c = (1 - abs(2 * lightness - 1)) * s
            x = c * (1 - abs((h / 60.0) % 2 - 1))
            m = lightness - c / 2

            if 0 <= h < 60:
                r, g, b = c, x, 0
            elif 60 <= h < 120:
                r, g, b = x, c, 0
            elif 120 <= h < 180:
                r, g, b = 0, c, x
            elif 180 <= h < 240:
                r, g, b = 0, x, c
            elif 240 <= h < 300:
                r, g, b = x, 0, c
            else:
                r, g, b = c, 0, x

            r_hex = int((r + m) * 255)
            g_hex = int((g + m) * 255)
            b_hex = int((b + m) * 255)

            hex_color = f"#{r_hex:02x}{g_hex:02x}{b_hex:02x}"
            self.button.configure(bg=hex_color, fg="#11111b")

        def on_button_clicked(self):
            self.click_count += 1
            self.count_label.configure(text=f"Clicks: {self.click_count}")

        def on_reset_clicked(self):
            self.click_count = 0
            self.update_button_style()
            self.count_label.configure(text="Clicks: 0")

    def main():
        root = tk.Tk()
        _app = TkinterColorClickerApp(root)
        root.mainloop()


if __name__ == "__main__":
    main()
