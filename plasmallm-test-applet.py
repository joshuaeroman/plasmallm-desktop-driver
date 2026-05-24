#!/usr/bin/env python3
"""
plasmallm-test-applet.py
SPDX-FileCopyrightText: 2026 Joshua Roman
SPDX-License-Identifier: GPL-2.0-or-later

Interactive test application for plasmallm-driver.
Establishes a secure D-Bus session and routes all actions/screenshots over it.
"""

import sys
import os
import datetime
import tempfile
import dbus
import json
import base64

# Proactively try PySide6 and fall back to PyQt6
try:
    from PySide6.QtCore import Qt, QTimer, Slot, QThread, Signal
    from PySide6.QtWidgets import (
        QApplication,
        QMainWindow,
        QWidget,
        QVBoxLayout,
        QHBoxLayout,
        QGridLayout,
        QLabel,
        QPushButton,
        QLineEdit,
        QComboBox,
        QTextEdit,
        QGroupBox,
        QSplitter,
        QFrame,
        QFileDialog,
        QCheckBox,
    )
    from PySide6.QtGui import QPixmap
except ImportError:
    try:
        from PyQt6.QtCore import Qt, QTimer
        from PyQt6.QtCore import pyqtSlot as Slot, pyqtSignal as Signal, QThread
        from PyQt6.QtWidgets import (
            QApplication,
            QMainWindow,
            QWidget,
            QVBoxLayout,
            QHBoxLayout,
            QGridLayout,
            QLabel,
            QPushButton,
            QLineEdit,
            QComboBox,
            QTextEdit,
            QGroupBox,
            QSplitter,
            QFrame,
            QFileDialog,
            QCheckBox,
        )
        from PyQt6.QtGui import QPixmap
    except ImportError:
        print("Error: PySide6 or PyQt6 is required to run the test applet.")
        sys.exit(1)

STYLE_SHEET = """
QMainWindow {
    background-color: #1e1e2e;
}
QWidget {
    font-family: 'Inter', 'Segoe UI', 'Outfit', sans-serif;
    font-size: 13px;
    color: #cdd6f4;
}
QGroupBox {
    border: 1px solid #45475a;
    border-radius: 8px;
    margin-top: 15px;
    font-weight: bold;
    color: #89b4fa;
    padding: 15px;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    padding: 0 5px;
    left: 10px;
}
QLineEdit, QComboBox {
    background-color: #313244;
    border: 1px solid #45475a;
    border-radius: 6px;
    padding: 8px 12px;
    color: #cdd6f4;
}
QLineEdit:focus, QComboBox:focus {
    border: 1px solid #89b4fa;
}
QPushButton {
    background-color: #89b4fa;
    color: #11111b;
    border: none;
    border-radius: 6px;
    padding: 10px 20px;
    font-weight: bold;
}
QPushButton:hover {
    background-color: #b4befe;
}
QPushButton:pressed {
    background-color: #74c7ec;
}
QPushButton:disabled {
    background-color: #313244;
    color: #585b70;
    border: 1px solid #45475a;
}
QPushButton#startButton {
    background-color: #a6e3a1;
}
QPushButton#startButton:hover {
    background-color: #94e2d5;
}
QTextEdit {
    background-color: #11111b;
    border: 1px solid #313244;
    border-radius: 8px;
    color: #a6e3a1;
    font-family: 'Fira Code', 'Cascadia Code', 'Courier New', monospace;
    font-size: 12px;
    padding: 10px;
}
QFrame#statusFrame {
    background-color: #181825;
    border-radius: 8px;
    border: 1px solid #313244;
}
QLabel#statusVal, QLabel#sessionVal {
    font-weight: bold;
}
"""


def parse_cell_spec(cell_spec, rows, cols):
    cell_spec = cell_spec.strip().upper()
    col_str = ""
    row_str = ""
    for char in cell_spec:
        if char.isalpha():
            col_str += char
        elif char.isdigit():
            row_str += char

    if not col_str or not row_str:
        raise ValueError(f"Invalid cell specification: {cell_spec}")

    col_idx = 0
    for char in col_str:
        col_idx = col_idx * 26 + (ord(char) - ord("A") + 1)
    col_idx -= 1

    row_idx = int(row_str) - 1

    if col_idx < 0 or col_idx >= cols or row_idx < 0 or row_idx >= rows:
        raise ValueError(
            f"Cell index out of bounds: col {col_idx} (max {cols - 1}), row {row_idx} (max {rows - 1})"
        )

    cell_w = 1000.0 / cols
    cell_h = 1000.0 / rows

    cx = (col_idx + 0.5) * cell_w
    cy = (row_idx + 0.5) * cell_h
    return cx, cy


class DBusWorker(QThread):
    finished = Signal(object)

    def __init__(self, driver, token, method, params, parent=None):
        super().__init__(parent)
        self.driver = driver
        self.token = token
        self.method = method
        self.params = params

    def run(self):
        req = {"method": self.method, "params": self.params}
        payload_json = json.dumps(req)
        try:
            resp_str = self.driver.ExecuteCommand(self.token, payload_json)
            self.finished.emit(json.loads(str(resp_str)))
        except Exception as e:
            self.finished.emit({"status": "error", "message": str(e)})


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        title = "PlasmaLLM Driver Test Applet (Native D-Bus)"
        self.setWindowTitle(title)
        self.resize(1050, 780)
        self.setStyleSheet(STYLE_SHEET)

        self.driver_obj = None
        self.driver = None
        self.bus = dbus.SessionBus()
        self.in_input_cooldown = False
        self.session_token = ""  # nosec B105

        self.setup_ui()

        # Poll daemon status every 1.5 seconds
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self.check_daemon_status)
        self.poll_timer.start(1500)

        # Initial check
        self.check_daemon_status()
        self.log("Test Applet initialized. Handshake and operations over native D-Bus.")

    def save_image_to_file(self, img_b64, prefix="plasmallm_shot"):
        if not img_b64:
            return
        try:
            fd, path = tempfile.NamedTemporaryFile(
                delete=False, suffix=".png", prefix=prefix + "_"
            )
            with os.fdopen(fd, "wb") as f:
                import base64

                f.write(base64.b64decode(img_b64))
            self.log(f"Saved client copy to {path}")
        except Exception as e:
            self.log(f"Failed to save image to temporary file: {e}")

    def _get_image_from_response(self, resp):
        if not resp:
            return ""
        if "images" in resp:
            images = resp["images"]
            if isinstance(images, list):
                if len(images) == 2:
                    for idx in [0, 1]:
                        if idx < len(images) and images[idx]:
                            return images[idx]
                else:
                    for idx in [1, 0, 2]:
                        if idx < len(images) and images[idx]:
                            return images[idx]
        return resp.get("image", "")

    def setup_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(15, 15, 15, 15)
        main_layout.setSpacing(15)

        # Header Status Panel
        status_frame = QFrame()
        status_frame.setObjectName("statusFrame")
        status_layout = QHBoxLayout(status_frame)
        status_layout.setContentsMargins(15, 12, 15, 12)

        lbl_status = QLabel("Daemon Status:")
        self.val_status = QLabel("Checking...")
        self.val_status.setObjectName("statusVal")
        self.val_status.setStyleSheet("color: #f9e2af;")

        lbl_session = QLabel("Session:")
        self.val_session = QLabel("Checking...")
        self.val_session.setObjectName("sessionVal")
        self.val_session.setStyleSheet("color: #f9e2af;")

        self.btn_start_session = QPushButton("Start Session")
        self.btn_start_session.setObjectName("startButton")
        self.btn_start_session.clicked.connect(self.on_start_session_clicked)
        self.btn_start_session.setEnabled(False)
        self.btn_start_session.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.btn_stop_session = QPushButton("Stop Session")
        self.btn_stop_session.setStyleSheet(
            "background-color: #f38ba8; color: #11111b;"
        )
        self.btn_stop_session.clicked.connect(self.on_stop_session_clicked)
        self.btn_stop_session.setEnabled(False)
        self.btn_stop_session.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        status_layout.addWidget(lbl_status)
        status_layout.addWidget(self.val_status)
        status_layout.addSpacing(30)
        status_layout.addWidget(lbl_session)
        status_layout.addWidget(self.val_session)
        status_layout.addStretch()
        status_layout.addWidget(self.btn_start_session)
        status_layout.addWidget(self.btn_stop_session)

        main_layout.addWidget(status_frame)

        # Splitter for Controls (Left) and Live Preview / Logs (Right)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left Panel (Controls)
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(10)

        # Group 1: Screenshot Tool
        grp_screenshot = QGroupBox("Screenshot Tool (GetScreenshot)")
        g1_layout = QGridLayout(grp_screenshot)

        lbl_mode = QLabel("Mode:")
        self.combo_shot_mode = QComboBox()
        self.combo_shot_mode.addItems(["full", "raw", "active", "cursor"])

        lbl_path = QLabel("Save Path:")
        self.txt_shot_path = QLineEdit(
            os.path.join(tempfile.gettempdir(), "plasmallm_test_shot.png")
        )
        btn_browse = QPushButton("Browse")
        btn_browse.setStyleSheet("padding: 6px 12px;")
        btn_browse.clicked.connect(self.on_browse_clicked)
        btn_browse.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.btn_take_shot = QPushButton("Capture Screenshot")
        self.btn_take_shot.clicked.connect(self.on_take_shot_clicked)

        g1_layout.addWidget(lbl_mode, 0, 0)
        g1_layout.addWidget(self.combo_shot_mode, 0, 1, 1, 2)
        g1_layout.addWidget(lbl_path, 1, 0)
        g1_layout.addWidget(self.txt_shot_path, 1, 1)
        g1_layout.addWidget(btn_browse, 1, 2)
        g1_layout.addWidget(self.btn_take_shot, 2, 0, 1, 3)

        # Group 2: Click Emulation
        grp_click = QGroupBox("Click Emulation (Normalized 0-1000)")
        g2_layout = QGridLayout(grp_click)

        lbl_cx = QLabel("Norm X:")
        self.txt_cx = QLineEdit("500")
        lbl_cy = QLabel("Norm Y:")
        self.txt_cy = QLineEdit("400")

        lbl_cbtn = QLabel("Button:")
        self.combo_cbtn = QComboBox()
        self.combo_cbtn.addItems(["Left (1)", "Middle (2)", "Right (3)"])

        self.btn_click = QPushButton("Trigger Click")
        self.btn_click.clicked.connect(self.on_click_clicked)

        self.btn_move = QPushButton("Trigger Move")
        self.btn_move.clicked.connect(self.on_move_clicked)

        g2_layout.addWidget(lbl_cx, 0, 0)
        g2_layout.addWidget(self.txt_cx, 0, 1)
        g2_layout.addWidget(lbl_cy, 0, 2)
        g2_layout.addWidget(self.txt_cy, 0, 3)
        g2_layout.addWidget(lbl_cbtn, 1, 0)
        g2_layout.addWidget(self.combo_cbtn, 1, 1)
        g2_layout.addWidget(self.btn_click, 2, 0, 1, 2)
        g2_layout.addWidget(self.btn_move, 2, 2, 1, 2)

        # Group 3: Drag Emulation
        grp_drag = QGroupBox("Drag Emulation (Normalized 0-1000)")
        g3_layout = QGridLayout(grp_drag)

        lbl_d_path = QLabel("Path (X,Y;...):")
        self.txt_d_path = QLineEdit("200,200; 600,600")
        self.txt_d_path.setPlaceholderText("e.g. 200,200; 500,200; 500,500")

        lbl_d_interp = QLabel("Interp:")
        self.combo_d_interp = QComboBox()
        self.combo_d_interp.addItems(["linear", "bezier"])

        lbl_dbtn = QLabel("Button:")
        self.combo_dbtn = QComboBox()
        self.combo_dbtn.addItems(["Left (1)", "Middle (2)", "Right (3)"])

        self.btn_drag = QPushButton("Trigger Drag")
        self.btn_drag.clicked.connect(self.on_drag_clicked)

        g3_layout.addWidget(lbl_d_path, 0, 0)
        g3_layout.addWidget(self.txt_d_path, 0, 1, 1, 3)
        g3_layout.addWidget(lbl_dbtn, 1, 0)
        g3_layout.addWidget(self.combo_dbtn, 1, 1)
        g3_layout.addWidget(lbl_d_interp, 1, 2)
        g3_layout.addWidget(self.combo_d_interp, 1, 3)
        g3_layout.addWidget(self.btn_drag, 2, 0, 1, 4)

        # Group 4: Keyboard Emulation
        grp_keyboard = QGroupBox("Keyboard Emulation (InputText / PressKey)")
        g4_layout = QGridLayout(grp_keyboard)

        lbl_text = QLabel("Text to Type:")
        self.txt_type_text = QLineEdit("Hello World!")
        self.btn_type = QPushButton("Type Text")
        self.btn_type.clicked.connect(self.on_type_clicked)

        lbl_combo = QLabel("Combo:")
        self.txt_combo = QLineEdit("ctrl+alt+t")
        self.btn_combo = QPushButton("Press Combo")
        self.btn_combo.clicked.connect(self.on_combo_clicked)

        g4_layout.addWidget(lbl_text, 0, 0)
        g4_layout.addWidget(self.txt_type_text, 0, 1)
        g4_layout.addWidget(self.btn_type, 0, 2)
        g4_layout.addWidget(lbl_combo, 1, 0)
        g4_layout.addWidget(self.txt_combo, 1, 1)
        g4_layout.addWidget(self.btn_combo, 1, 2)

        # Group 4b: Fill Text Macro (fill_text)
        grp_fill_text = QGroupBox("Fill Text Macro (fill_text)")
        g4b_layout = QGridLayout(grp_fill_text)

        lbl_ft_nx = QLabel("Norm X:")
        self.txt_ft_nx = QLineEdit("500")
        lbl_ft_ny = QLabel("Norm Y:")
        self.txt_ft_ny = QLineEdit("400")

        lbl_ft_text = QLabel("Text:")
        self.txt_ft_text = QLineEdit("Replacement Text")

        self.chk_ft_clear = QCheckBox("Clear First")
        self.chk_ft_clear.setChecked(True)

        self.btn_fill_text = QPushButton("Execute fill_text")
        self.btn_fill_text.clicked.connect(self.on_fill_text_clicked)

        g4b_layout.addWidget(lbl_ft_nx, 0, 0)
        g4b_layout.addWidget(self.txt_ft_nx, 0, 1)
        g4b_layout.addWidget(lbl_ft_ny, 0, 2)
        g4b_layout.addWidget(self.txt_ft_ny, 0, 3)
        g4b_layout.addWidget(lbl_ft_text, 1, 0)
        g4b_layout.addWidget(self.txt_ft_text, 1, 1, 1, 3)
        g4b_layout.addWidget(self.chk_ft_clear, 2, 0, 1, 2)
        g4b_layout.addWidget(self.btn_fill_text, 3, 0, 1, 4)

        # Group 5: Vision-LLM Optimization Tools
        grp_vision = QGroupBox("Vision-LLM Tools (Grid & Crops)")
        g5_layout = QGridLayout(grp_vision)

        lbl_grid_w = QLabel("Max W:")
        self.txt_grid_w = QLineEdit("1024")
        lbl_grid_rows = QLabel("Rows:")
        self.txt_grid_rows = QLineEdit("8")
        lbl_grid_cols = QLabel("Cols:")
        self.txt_grid_cols = QLineEdit("8")

        self.btn_grid_shot = QPushButton("Capture Grid")
        self.btn_grid_shot.clicked.connect(self.on_grid_shot_clicked)

        lbl_grid_cell = QLabel("Cell:")
        self.txt_grid_spec = QLineEdit("B3")
        self.btn_grid_cell_shot = QPushButton("Capture Cell/Range")
        self.btn_grid_cell_shot.clicked.connect(self.on_grid_cell_shot_clicked)

        lbl_crop_x = QLabel("Crop NX:")
        self.txt_crop_nx = QLineEdit("100")
        lbl_crop_y = QLabel("NY:")
        self.txt_crop_ny = QLineEdit("100")
        lbl_crop_w = QLabel("NW:")
        self.txt_crop_nw = QLineEdit("300")
        lbl_crop_h = QLabel("NH:")
        self.txt_crop_nh = QLineEdit("300")

        self.btn_crop_shot = QPushButton("Capture Crop")
        self.btn_crop_shot.clicked.connect(self.on_crop_shot_clicked)

        g5_layout.addWidget(lbl_grid_w, 0, 0)
        g5_layout.addWidget(self.txt_grid_w, 0, 1)
        g5_layout.addWidget(lbl_grid_rows, 0, 2)
        g5_layout.addWidget(self.txt_grid_rows, 0, 3)

        g5_layout.addWidget(lbl_grid_cols, 1, 0)
        g5_layout.addWidget(self.txt_grid_cols, 1, 1)
        g5_layout.addWidget(lbl_grid_cell, 1, 2)
        g5_layout.addWidget(self.txt_grid_spec, 1, 3)

        g5_layout.addWidget(self.btn_grid_shot, 2, 0, 1, 2)
        g5_layout.addWidget(self.btn_grid_cell_shot, 2, 2, 1, 2)

        g5_layout.addWidget(lbl_crop_x, 3, 0)
        g5_layout.addWidget(self.txt_crop_nx, 3, 1)
        g5_layout.addWidget(lbl_crop_y, 3, 2)
        g5_layout.addWidget(self.txt_crop_ny, 3, 3)

        g5_layout.addWidget(lbl_crop_w, 4, 0)
        g5_layout.addWidget(self.txt_crop_nw, 4, 1)
        g5_layout.addWidget(lbl_crop_h, 4, 2)
        g5_layout.addWidget(self.txt_crop_nh, 4, 3)

        g5_layout.addWidget(self.btn_crop_shot, 5, 0, 1, 4)

        left_layout.addWidget(grp_screenshot)
        left_layout.addWidget(grp_click)
        left_layout.addWidget(grp_drag)
        left_layout.addWidget(grp_keyboard)
        left_layout.addWidget(grp_fill_text)
        left_layout.addWidget(grp_vision)
        left_layout.addStretch()

        # Right Panel (Preview and logs)
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(10)

        # Preview Group
        grp_preview = QGroupBox("Live Screenshot Preview")
        preview_layout = QVBoxLayout(grp_preview)

        self.lbl_preview = QLabel("No screenshot captured yet.")
        self.lbl_preview.setMinimumSize(320, 200)
        self.lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preview.setStyleSheet(
            "background-color: #11111b; border-radius: 6px; border: 1px dashed #45475a;"
        )
        preview_layout.addWidget(self.lbl_preview)

        # Logs Group
        grp_logs = QGroupBox("Activity Event Log")
        log_layout = QVBoxLayout(grp_logs)

        self.txt_logs = QTextEdit()
        self.txt_logs.setReadOnly(True)
        log_layout.addWidget(self.txt_logs)

        right_layout.addWidget(grp_preview, 2)
        right_layout.addWidget(grp_logs, 3)

        splitter.addWidget(left_widget)
        splitter.addWidget(right_widget)
        splitter.setSizes([450, 550])

        main_layout.addWidget(splitter)

        # Prevent simulated keystrokes (like space/enter) from triggering buttons when they are clicked/focused
        for button in central_widget.findChildren(QPushButton):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    # Core Logic
    def check_daemon_status(self):
        try:
            self.driver_obj = self.bus.get_object(
                "com.joshuaroman.plasmallm.DesktopDriver",
                "/com/joshuaroman/plasmallm/DesktopDriver",
            )
            self.driver = dbus.Interface(
                self.driver_obj, "com.joshuaroman.plasmallm.DesktopDriver"
            )

            self.val_status.setText("Connected (Running)")
            self.val_status.setStyleSheet("color: #a6e3a1;")
            if not self.in_input_cooldown:
                self.btn_start_session.setEnabled(True)

            is_active = bool(self.driver.IsSessionActive(timeout=2.0))
            if is_active:
                self.val_session.setText("Active (D-Bus Live)")
                self.val_session.setStyleSheet("color: #a6e3a1;")
                self.btn_start_session.setText("Re-create Session")
                self.btn_stop_session.setEnabled(True)
                if not self.in_input_cooldown:
                    self.set_controls_enabled(True)
            else:
                self.val_session.setText("Inactive")
                self.val_session.setStyleSheet("color: #f38ba8;")
                self.btn_start_session.setText("Start Session")
                self.btn_stop_session.setEnabled(False)
                self.session_token = ""  # nosec B105
                if not self.in_input_cooldown:
                    self.set_controls_enabled(False)

        except Exception:
            self.val_status.setText("Disconnected (Not Running)")
            self.val_status.setStyleSheet("color: #f38ba8;")
            self.val_session.setText("Unknown")
            self.val_session.setStyleSheet("color: #585b70;")
            self.session_token = ""  # nosec B105
            if not self.in_input_cooldown:
                self.btn_start_session.setEnabled(False)
                self.btn_stop_session.setEnabled(False)
                self.set_controls_enabled(False)
            self.driver = None

    def set_controls_enabled(self, enabled):
        # All control actions require an active, authenticated D-Bus session
        self.btn_take_shot.setEnabled(enabled)
        self.btn_grid_shot.setEnabled(enabled)
        self.btn_grid_cell_shot.setEnabled(enabled)
        self.btn_crop_shot.setEnabled(enabled)
        self.btn_click.setEnabled(enabled)
        self.btn_move.setEnabled(enabled)
        self.btn_drag.setEnabled(enabled)
        self.btn_type.setEnabled(enabled)
        self.btn_combo.setEnabled(enabled)
        self.btn_fill_text.setEnabled(enabled)

    def send_request(self, method, params=None, callback=None):
        if params is None:
            params = {}
        if not self.driver or not self.session_token:
            self.log("Error: D-Bus session not connected.")
            if callback:
                callback({"status": "error", "message": "D-Bus session not connected."})
            return

        self.worker = DBusWorker(self.driver, self.session_token, method, params, self)
        if callback:
            self.worker.finished.connect(callback)
        self.worker.start()

    def run_input_action(self, action_func, desc):
        self.in_input_cooldown = True
        self.set_controls_enabled(False)
        self.btn_start_session.setEnabled(False)
        self.btn_stop_session.setEnabled(False)

        focused = QApplication.focusWidget()
        if focused:
            focused.clearFocus()

        seconds_left = [3]

        def tick():
            if seconds_left[0] > 0:
                self.log(
                    f"[Countdown] Triggering {desc} in {seconds_left[0]}s... Focus your target window!"
                )
                seconds_left[0] -= 1
                QTimer.singleShot(1000, tick)
            else:
                self.log(f"[Countdown] Executing {desc}...")
                try:
                    action_func()
                finally:

                    def end_cooldown():
                        self.in_input_cooldown = False
                        self.check_daemon_status()

                    QTimer.singleShot(300, end_cooldown)

        tick()

    def log(self, message):
        timestamp = datetime.datetime.now().strftime("%H:%M:%S")
        self.txt_logs.append(f"[{timestamp}] {message}")

    def update_preview_from_base64(self, b64_data):
        try:
            img_data = base64.b64decode(b64_data)
            pixmap = QPixmap()
            # No format hint: let Qt auto-detect (daemon sends JPEG)
            if pixmap.loadFromData(img_data):
                scaled_pixmap = pixmap.scaled(
                    self.lbl_preview.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.lbl_preview.setPixmap(scaled_pixmap)
                self.log("Updated live preview from streamed Base64 image.")
                return True
            else:
                self.lbl_preview.setText("Failed to decode image from response.")
                return False
        except Exception as e:
            self.lbl_preview.setText(f"Preview error: {e}")
            return False

    # UI Callbacks
    @Slot()
    def on_browse_clicked(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Copy of Screenshot", self.txt_shot_path.text(), "Images (*.png)"
        )
        if path:
            self.txt_shot_path.setText(path)

    @Slot()
    def on_start_session_clicked(self):
        if not self.driver:
            self.log("Error: Driver not connected!")
            return

        self.log("Requesting StartSession() over D-Bus...")
        self.val_session.setText("Prompting user...")
        self.val_session.setStyleSheet("color: #f9e2af;")
        self.btn_start_session.setEnabled(False)
        self.btn_stop_session.setEnabled(False)

        QTimer.singleShot(50, self._do_start_session)

    def _do_start_session(self):
        def on_reply(success, token):
            success = bool(success)
            token = str(token)
            if success:
                self.log("StartSession() D-Bus handshake approved.")
                self.session_token = token
                self.log("Successfully established session for Native D-Bus commands.")
            else:
                self.log("StartSession() was denied by the user or timed out.")
            self.check_daemon_status()

        def on_error(err):
            self.log(f"StartSession() D-Bus call failed: {err}")
            self.check_daemon_status()

        try:
            self.driver.StartSession(
                "test-applet-token",
                reply_handler=on_reply,
                error_handler=on_error,
                timeout=70.0,
            )
        except Exception as e:
            self.log(f"StartSession() threw exception during async call: {e}")
            self.check_daemon_status()

    @Slot()
    def on_stop_session_clicked(self):
        if not self.driver:
            return
        self.log("Closing session via D-Bus...")
        try:
            self.driver.StopSession(timeout=2.0)
            self.session_token = ""  # nosec B105
        except Exception as e:
            self.log(f"StopSession() threw exception: {e}")
        self.check_daemon_status()

    @Slot()
    def on_take_shot_clicked(self):
        mode = self.combo_shot_mode.currentText()
        self.log(f"Requesting screenshot over D-Bus (mode: {mode})...")

        def on_resp(resp):
            if resp and resp.get("status") == "success":
                img_b64 = self._get_image_from_response(resp)
                if self.update_preview_from_base64(img_b64):
                    save_path = self.txt_shot_path.text()
                    if save_path:
                        try:
                            with open(save_path, "wb") as f:
                                import base64

                                f.write(base64.b64decode(img_b64))
                            self.log(f"Saved copy of screenshot to {save_path}")
                        except Exception as e:
                            self.log(f"Failed to save copy: {e}")
            else:
                self.log(
                    f"Screenshot failed: {resp.get('message') if resp else 'No response'}"
                )

        self.send_request("get_screenshot", {"window": mode}, on_resp)

    @Slot()
    def on_grid_shot_clicked(self):
        try:
            max_w = int(self.txt_grid_w.text())
            rows = int(self.txt_grid_rows.text())
            cols = int(self.txt_grid_cols.text())
        except ValueError:
            self.log("Error: Grid parameters must be integers.")
            return

        self.log(
            f"Requesting grid screenshot over D-Bus ({rows}x{cols}, max_width: {max_w})..."
        )

        def on_resp(resp):
            if resp and resp.get("status") == "success":
                img_b64 = self._get_image_from_response(resp)
                if self.update_preview_from_base64(img_b64):
                    self.save_image_to_file(img_b64, "plasmallm_grid_shot")
            else:
                self.log(
                    f"Grid screenshot failed: {resp.get('message') if resp else 'No response'}"
                )

        self.send_request(
            "get_screenshot_grid",
            {"max_width": max_w, "rows": rows, "cols": cols},
            on_resp,
        )

    @Slot()
    def on_grid_cell_shot_clicked(self):
        try:
            rows = int(self.txt_grid_rows.text())
            cols = int(self.txt_grid_cols.text())
        except ValueError:
            self.log("Error: Grid parameters must be integers.")
            return

        cell_spec = self.txt_grid_spec.text().strip()
        if not cell_spec:
            self.log("Error: Grid cell specification is empty.")
            return

        try:
            cx, cy = parse_cell_spec(cell_spec, rows, cols)
        except Exception as e:
            self.log(f"Error parsing cell spec: {e}")
            return

        cell_w = 1000.0 / cols
        cell_h = 1000.0 / rows
        nx = max(0.0, cx - cell_w / 2.0)
        ny = max(0.0, cy - cell_h / 2.0)

        self.log(
            f"Requesting grid cell crop over D-Bus via region (nx: {nx:.1f}, ny: {ny:.1f}, nw: {cell_w:.1f}, nh: {cell_h:.1f})..."
        )

        def on_resp(resp):
            if resp and resp.get("status") == "success":
                img_b64 = self._get_image_from_response(resp)
                if self.update_preview_from_base64(img_b64):
                    self.save_image_to_file(img_b64, f"plasmallm_grid_cell_{cell_spec}")
            else:
                self.log(
                    f"Grid cell screenshot failed: {resp.get('message') if resp else 'No response'}"
                )

        self.send_request(
            "get_screenshot_region",
            {"nx": nx, "ny": ny, "nw": cell_w, "nh": cell_h},
            on_resp,
        )

    @Slot()
    def on_crop_shot_clicked(self):
        try:
            nx = float(self.txt_crop_nx.text())
            ny = float(self.txt_crop_ny.text())
            nw = float(self.txt_crop_nw.text())
            nh = float(self.txt_crop_nh.text())
        except ValueError:
            self.log("Error: Crop coordinates must be numbers.")
            return

        self.log(
            f"Requesting crop screenshot over D-Bus (nx: {nx}, ny: {ny}, nw: {nw}, nh: {nh})..."
        )

        def on_resp(resp):
            if resp and resp.get("status") == "success":
                img_b64 = self._get_image_from_response(resp)
                if self.update_preview_from_base64(img_b64):
                    self.save_image_to_file(img_b64, "plasmallm_crop_shot")
            else:
                self.log(
                    f"Crop screenshot failed: {resp.get('message') if resp else 'No response'}"
                )

        self.send_request(
            "get_screenshot_region", {"nx": nx, "ny": ny, "nw": nw, "nh": nh}, on_resp
        )

    @Slot()
    def on_click_clicked(self):
        try:
            nx = int(self.txt_cx.text())
            ny = int(self.txt_cy.text())
        except ValueError:
            self.log("Error: Coordinates must be integers.")
            return

        btn_idx = self.combo_cbtn.currentIndex() + 1

        params = {"nx": nx, "ny": ny, "button": btn_idx}

        def action():
            self.log(f"Sending click(nx={nx}, ny={ny}, button={btn_idx}) over D-Bus...")

            def on_resp(resp):
                if resp and resp.get("status") == "success":
                    self.log(f"Click returned success: {resp.get('result')}")
                    img_b64 = self._get_image_from_response(resp)
                    if img_b64:
                        self.update_preview_from_base64(img_b64)
                        self.save_image_to_file(img_b64, "plasmallm_click_shot")
                else:
                    self.log(
                        f"Click failed: {resp.get('message') if resp else 'No response'}"
                    )

            self.send_request("click", params, on_resp)

        desc = f"Click(nx={nx}, ny={ny})"
        self.run_input_action(action, desc)

    @Slot()
    def on_move_clicked(self):
        try:
            nx = int(self.txt_cx.text())
            ny = int(self.txt_cy.text())
        except ValueError:
            self.log("Error: Coordinates must be integers.")
            return

        params = {"nx": nx, "ny": ny}

        def action():
            self.log(f"Sending move_mouse(nx={nx}, ny={ny}) over D-Bus...")

            def on_resp(resp):
                if resp and resp.get("status") == "success":
                    self.log(f"Move mouse returned success: {resp.get('result')}")
                    img_b64 = self._get_image_from_response(resp)
                    if img_b64:
                        self.update_preview_from_base64(img_b64)
                        self.save_image_to_file(img_b64, "plasmallm_move_shot")
                else:
                    self.log(
                        f"Move mouse failed: {resp.get('message') if resp else 'No response'}"
                    )

            self.send_request("move_mouse", params, on_resp)

        desc = f"MoveMouse(nx={nx}, ny={ny})"
        self.run_input_action(action, desc)

    @Slot()
    def on_drag_clicked(self):
        path_str = self.txt_d_path.text().strip()
        points = []
        for part in path_str.split(";"):
            part = part.strip()
            if not part:
                continue
            coords = part.split(",")
            if len(coords) != 2:
                self.log(f"Error: Invalid point format '{part}'. Must be X,Y.")
                return
            try:
                x = int(coords[0].strip())
                y = int(coords[1].strip())
            except ValueError:
                self.log(f"Error: Point coordinates must be integers in '{part}'.")
                return
            points.append({"nx": x, "ny": y})

        if len(points) < 2:
            self.log("Error: Drag path must contain at least 2 points.")
            return

        btn_idx = self.combo_dbtn.currentIndex() + 1
        interpolation = self.combo_d_interp.currentText()

        params = {"path": points, "button": btn_idx, "interpolation": interpolation}

        def action():
            self.log(
                f"Sending drag(path={points}, button={btn_idx}, interpolation={interpolation}) over D-Bus..."
            )

            def on_resp(resp):
                if resp and resp.get("status") == "success":
                    self.log(f"Drag returned success: {resp.get('result')}")
                    img_b64 = self._get_image_from_response(resp)
                    if img_b64:
                        self.update_preview_from_base64(img_b64)
                        self.save_image_to_file(img_b64, "plasmallm_drag_shot")
                else:
                    self.log(
                        f"Drag failed: {resp.get('message') if resp else 'No response'}"
                    )

            self.send_request("drag", params, on_resp)

        desc = f"Drag(path={path_str}, interp={interpolation})"
        self.run_input_action(action, desc)

    @Slot()
    def on_fill_text_clicked(self):
        try:
            nx = int(self.txt_ft_nx.text())
            ny = int(self.txt_ft_ny.text())
        except ValueError:
            self.log("Error: Coordinates must be integers.")
            return

        text = self.txt_ft_text.text()
        clear_first = self.chk_ft_clear.isChecked()

        params = {"nx": nx, "ny": ny, "text": text, "clear_first": clear_first}

        def action():
            self.log(
                f'Sending fill_text(nx={nx}, ny={ny}, text="{text}", clear_first={clear_first}) over D-Bus...'
            )

            def on_resp(resp):
                if resp and resp.get("status") == "success":
                    self.log(f"fill_text returned success: {resp.get('result')}")
                    img_b64 = self._get_image_from_response(resp)
                    if img_b64:
                        self.update_preview_from_base64(img_b64)
                        self.save_image_to_file(img_b64, "plasmallm_fill_shot")
                else:
                    self.log(
                        f"fill_text failed: {resp.get('message') if resp else 'No response'}"
                    )

            self.send_request("fill_text", params, on_resp)

        desc = f'fill_text(nx={nx}, ny={ny}, text="{text}")'
        self.run_input_action(action, desc)

    @Slot()
    def on_type_clicked(self):
        text = self.txt_type_text.text()

        def action():
            self.log(f'Sending input_text("{text}") over D-Bus...')

            def on_resp(resp):
                if resp and resp.get("status") == "success":
                    self.log(f"InputText returned success: {resp.get('result')}")
                    img_b64 = self._get_image_from_response(resp)
                    if img_b64:
                        self.update_preview_from_base64(img_b64)
                else:
                    self.log(
                        f"InputText failed: {resp.get('message') if resp else 'No response'}"
                    )

            self.send_request("input_text", {"text": text}, on_resp)

        self.run_input_action(action, f'InputText("{text}")')

    @Slot()
    def on_combo_clicked(self):
        combo = self.txt_combo.text()

        def action():
            self.log(f'Sending press_key("{combo}") over D-Bus...')

            def on_resp(resp):
                if resp and resp.get("status") == "success":
                    self.log(f"PressKey returned success: {resp.get('result')}")
                    img_b64 = self._get_image_from_response(resp)
                    if img_b64:
                        self.update_preview_from_base64(img_b64)
                else:
                    self.log(
                        f"PressKey failed: {resp.get('message') if resp else 'No response'}"
                    )

            self.send_request("press_key", {"key": combo}, on_resp)

        self.run_input_action(action, f'PressKey("{combo}")')


def main():
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
