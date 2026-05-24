#!/usr/bin/env python3
"""
plasmallm-desktop-driver.py
SPDX-FileCopyrightText: 2026 Joshua Roman
SPDX-License-Identifier: GPL-2.0-or-later

Companion daemon for plasmallm KDE widget.
Handles Wayland input injection and screenshot capabilities over D-Bus.
"""

import sys
import os
import uuid
import subprocess
import json
import time
import threading
import base64
import io
import math
import random
import signal
import argparse
import queue
from typing import Optional, Tuple, List

try:
    import dbus
    import dbus.service
    import dbus.mainloop.glib
    from gi.repository import GLib
    from PIL import Image, ImageDraw, ImageFont
except ImportError as e:
    print(f"Error: Missing dependency: {e}", file=sys.stderr)
    print("Please run './check_deps.sh' or install the required packages.", file=sys.stderr)
    sys.exit(1)


def _get_mono_font_path() -> Optional[str]:
    try:
        result = subprocess.run(  # nosec B603
            ["fc-match", "-f", "%{file}", "monospace"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        path = result.stdout.strip()
        if path and os.path.isfile(path):
            return path
    except Exception:
        pass
    # Fallback to common Linux system monospace font paths
    fallbacks = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/dejavu-sans-mono-fonts/DejaVuSansMono.ttf",
        "/usr/share/fonts/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/liberation-mono/LiberationMono-Regular.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    ]
    for path in fallbacks:
        if os.path.isfile(path):
            return path
    return None


def get_focused_accessibility_element() -> Optional[dict]:
    try:
        import gi
        gi.require_version('Atspi', '2.0')
        from gi.repository import Atspi
        
        def find_focused(accessible):
            if not accessible:
                return None
            try:
                state_set = accessible.get_state_set()
                if state_set and state_set.contains(Atspi.StateType.FOCUSED):
                    return accessible
            except Exception:
                return None
            
            try:
                count = accessible.get_child_count()
                for i in range(count):
                    child = accessible.get_child_at_index(i)
                    res = find_focused(child)
                    if res:
                        return res
            except Exception:
                pass
            return None

        desktop_count = Atspi.get_desktop_count()
        for d_idx in range(desktop_count):
            desktop = Atspi.get_desktop(d_idx)
            if not desktop:
                continue
            app_count = desktop.get_child_count()
            for a_idx in range(app_count):
                app = desktop.get_child_at_index(a_idx)
                if not app:
                    continue
                focused = find_focused(app)
                if focused:
                    try:
                        app_name = app.get_name()
                    except Exception:
                        app_name = "Unknown"
                    try:
                        name = focused.get_name()
                    except Exception:
                        name = "Unknown"
                    try:
                        role = focused.get_role_name()
                    except Exception:
                        role = "Unknown"
                    return {
                        "app_name": app_name,
                        "name": name,
                        "role": role
                    }
    except Exception as e:
        print(f"[Daemon] Warning: Failed to query AT-SPI focus: {e}")
    return None


# X11 keysym mappings for common keys
KEYSYM_MAP = {
    "ctrl": 0xFFE3,
    "control": 0xFFE3,
    "alt": 0xFFE9,
    "shift": 0xFFE1,
    "super": 0xFFEB,
    "win": 0xFFEB,
    "meta": 0xFFEB,
    "enter": 0xFF0D,
    "return": 0xFF0D,
    "escape": 0xFF1B,
    "esc": 0xFF1B,
    "backspace": 0xFF08,
    "tab": 0xFF09,
    "space": 0x0020,
    "delete": 0xFFFF,
    "del": 0xFFFF,
    "insert": 0xFF63,
    "ins": 0xFF63,
    "home": 0xFF50,
    "end": 0xFF57,
    "pageup": 0xFF55,
    "pagedown": 0xFF56,
    "left": 0xFF51,
    "up": 0xFF52,
    "right": 0xFF53,
    "down": 0xFF54,
    "f1": 0xFFBE,
    "f2": 0xFFBF,
    "f3": 0xFFC0,
    "f4": 0xFFC1,
    "f5": 0xFFC2,
    "f6": 0xFFC3,
    "f7": 0xFFC4,
    "f8": 0xFFC5,
    "f9": 0xFFC6,
    "f10": 0xFFC7,
    "f11": 0xFFC8,
    "f12": 0xFFC9,
}

SHIFT_MAP = {
    "~": "`",
    "!": "1",
    "@": "2",
    "#": "3",
    "$": "4",
    "%": "5",
    "^": "6",
    "&": "7",
    "*": "8",
    "(": "9",
    ")": "0",
    "_": "-",
    "+": "=",
    "{": "[",
    "}": "]",
    "|": "\\",
    ":": ";",
    '"': "'",
    "<": ",",
    ">": ".",
    "?": "/",
}


class PortalRemoteDesktop:
    def __init__(self, bus):
        self.bus = bus
        self.portal = self.bus.get_object(
            "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
        )
        self.remote_desktop = dbus.Interface(
            self.portal, "org.freedesktop.portal.RemoteDesktop"
        )
        self.screencast = dbus.Interface(
            self.portal, "org.freedesktop.portal.ScreenCast"
        )

        # Register host application identity to customize portal dialog name/icon
        try:
            registry = dbus.Interface(
                self.portal, "org.freedesktop.host.portal.Registry"
            )
            registry.Register("com.joshuaroman.plasmallm.DesktopDriver", {})
        except Exception as e:
            print("[Portal] Error registering host application:", e)

        self.session_handle = None
        self.stream_id = None
        self.width = 1920
        self.height = 1080
        self.scale_factor = 1.0
        self.pending_callback = None
        self.current_x = None
        self.current_y = None

    def start(self, on_ready_callback):
        self.pending_callback = on_ready_callback
        self.create_session()

    def create_session(self):
        token = str(uuid.uuid4()).replace("-", "")
        options = {
            "session_handle_token": dbus.String(f"plm_sess_{token}", variant_level=1),
            "handle_token": dbus.String(f"plm_req_{token}", variant_level=1),
        }

        try:
            req_path = self.remote_desktop.CreateSession(options)
            self._req_path_create = req_path
            self.bus.add_signal_receiver(
                self.on_create_session_response,
                signal_name="Response",
                dbus_interface="org.freedesktop.portal.Request",
                path=req_path,
            )
        except Exception as e:
            print("[Portal] Error calling CreateSession:", e)
            if self.pending_callback:
                self.pending_callback(False)

    def on_create_session_response(self, response_code, results):
        if hasattr(self, "_req_path_create") and self._req_path_create:
            self.bus.remove_signal_receiver(
                self.on_create_session_response,
                signal_name="Response",
                dbus_interface="org.freedesktop.portal.Request",
                path=self._req_path_create,
            )
            self._req_path_create = None
        try:
            if response_code != 0:
                print(
                    f"[Portal] Failed to create session. Response code: {response_code}"
                )
                self.close()
                if self.pending_callback:
                    self.pending_callback(False)
                return

            self.session_handle = results.get("session_handle")
            print(f"[Portal] Created session handle: {self.session_handle}")
            self.select_sources()
        except Exception as e:
            print("[Portal] Error in create session response:", e)
            if self.pending_callback:
                self.pending_callback(False)

    def select_sources(self):
        token = str(uuid.uuid4()).replace("-", "")
        options = {
            "handle_token": dbus.String(f"plm_req_{token}", variant_level=1),
            "types": dbus.UInt32(1, variant_level=1),  # 1 = Monitor
            "multiple": dbus.Boolean(False, variant_level=1),
        }

        try:
            req_path = self.screencast.SelectSources(self.session_handle, options)
            self._req_path_select_sources = req_path
            self.bus.add_signal_receiver(
                self.on_select_sources_response,
                signal_name="Response",
                dbus_interface="org.freedesktop.portal.Request",
                path=req_path,
            )
        except Exception as e:
            print("[Portal] Error calling SelectSources:", e)
            if self.pending_callback:
                self.pending_callback(False)

    def on_select_sources_response(self, response_code, results):
        if hasattr(self, "_req_path_select_sources") and self._req_path_select_sources:
            self.bus.remove_signal_receiver(
                self.on_select_sources_response,
                signal_name="Response",
                dbus_interface="org.freedesktop.portal.Request",
                path=self._req_path_select_sources,
            )
            self._req_path_select_sources = None
        try:
            if response_code != 0:
                print(
                    f"[Portal] Failed to select sources. Response code: {response_code}"
                )
                self.close()
                if self.pending_callback:
                    self.pending_callback(False)
                return

            self.select_devices()
        except Exception as e:
            print("[Portal] Error in select sources response:", e)
            if self.pending_callback:
                self.pending_callback(False)

    def select_devices(self):
        token = str(uuid.uuid4()).replace("-", "")
        options = {
            "handle_token": dbus.String(f"plm_req_{token}", variant_level=1),
            "types": dbus.UInt32(3, variant_level=1),  # 1 = Keyboard, 2 = Pointer -> 3
        }

        try:
            req_path = self.remote_desktop.SelectDevices(self.session_handle, options)
            self._req_path_select_devices = req_path
            self.bus.add_signal_receiver(
                self.on_select_devices_response,
                signal_name="Response",
                dbus_interface="org.freedesktop.portal.Request",
                path=req_path,
            )
        except Exception as e:
            print("[Portal] Error calling SelectDevices:", e)
            if self.pending_callback:
                self.pending_callback(False)

    def on_select_devices_response(self, response_code, results):
        if hasattr(self, "_req_path_select_devices") and self._req_path_select_devices:
            self.bus.remove_signal_receiver(
                self.on_select_devices_response,
                signal_name="Response",
                dbus_interface="org.freedesktop.portal.Request",
                path=self._req_path_select_devices,
            )
            self._req_path_select_devices = None
        try:
            if response_code != 0:
                print(
                    f"[Portal] Failed to select devices. Response code: {response_code}"
                )
                self.close()
                if self.pending_callback:
                    self.pending_callback(False)
                return

            self.start_session()
        except Exception as e:
            print("[Portal] Error in select devices response:", e)
            if self.pending_callback:
                self.pending_callback(False)

    def start_session(self):
        token = str(uuid.uuid4()).replace("-", "")
        options = {"handle_token": dbus.String(f"plm_req_{token}", variant_level=1)}

        try:
            req_path = self.remote_desktop.Start(self.session_handle, "", options)
            self._req_path_start = req_path
            self.bus.add_signal_receiver(
                self.on_start_response,
                signal_name="Response",
                dbus_interface="org.freedesktop.portal.Request",
                path=req_path,
            )
        except Exception as e:
            print("[Portal] Error calling Start:", e)
            if self.pending_callback:
                self.pending_callback(False)

    def on_start_response(self, response_code, results):
        if hasattr(self, "_req_path_start") and self._req_path_start:
            self.bus.remove_signal_receiver(
                self.on_start_response,
                signal_name="Response",
                dbus_interface="org.freedesktop.portal.Request",
                path=self._req_path_start,
            )
            self._req_path_start = None
        try:
            if response_code != 0:
                print(
                    f"[Portal] Failed to start session. Response code: {response_code}"
                )
                self.close()
                if self.pending_callback:
                    self.pending_callback(False)
                return

            streams = results.get("streams", [])
            if not streams:
                print(
                    "[Portal] No streams returned. Input coordinates may not map correctly."
                )
                self.close()  # Release the portal session handle before signalling failure
                if self.pending_callback:
                    self.pending_callback(False)
                return

            first_stream = streams[0]
            self.stream_id = int(first_stream[0])
            properties = first_stream[1]

            physical_w, physical_h = self.width, self.height
            if "size" in properties:
                sz = properties["size"]
                physical_w = int(sz[0])
                physical_h = int(sz[1])

            if "logical_size" in properties:
                ls = properties["logical_size"]
                self.width = int(ls[0])
                self.height = int(ls[1])
            elif "size" in properties:
                self.width = physical_w
                self.height = physical_h

            self.scale_factor = (
                float(physical_w) / float(self.width) if self.width > 0 else 1.0
            )
        except Exception as e:
            print("[Portal] Error in start response:", e)
            if self.pending_callback:
                self.pending_callback(False)
        print(
            f"[Portal] Session started successfully! Stream ID: {self.stream_id}, Resolution: {self.width}x{self.height}, Scale Factor: {self.scale_factor}"
        )
        if self.pending_callback:
            self.pending_callback(True)

    def close(self):
        # Clean up any pending request signal receivers to avoid leaks
        for attr, receiver, sig_name, interface in [
            ("_req_path_create", self.on_create_session_response, "Response", "org.freedesktop.portal.Request"),
            ("_req_path_select_sources", self.on_select_sources_response, "Response", "org.freedesktop.portal.Request"),
            ("_req_path_select_devices", self.on_select_devices_response, "Response", "org.freedesktop.portal.Request"),
            ("_req_path_start", self.on_start_response, "Response", "org.freedesktop.portal.Request"),
        ]:
            path = getattr(self, attr, None)
            if path:
                try:
                    self.bus.remove_signal_receiver(
                        receiver,
                        signal_name=sig_name,
                        dbus_interface=interface,
                        path=path,
                    )
                except Exception:
                    pass
                setattr(self, attr, None)

        if self.session_handle:
            print(f"[Portal] Closing portal session: {self.session_handle}")
            try:
                session_obj = self.bus.get_object(
                    "org.freedesktop.portal.Desktop", self.session_handle
                )
                session_iface = dbus.Interface(
                    session_obj, "org.freedesktop.portal.Session"
                )
                session_iface.Close()
            except Exception as e:
                print("[Portal] Error closing portal session:", e)
            self.session_handle = None
            self.stream_id = None

    def _evaluate_bezier_interpolated_path(
        self, start_x, start_y, end_x, end_y, steps=30
    ):
        """
        Generates a cubic Bezier trajectory from (start_x, start_y) to (end_x, end_y)
        with perpendicular deflection (english) proportional to the distance.
        """
        dx = end_x - start_x
        dy = end_y - start_y
        dist = math.hypot(dx, dy)

        if dist < 5.0:
            return [(start_x, start_y), (end_x, end_y)]

        # Normal vector to the path (perpendicular direction)
        nx_dir = -dy / dist
        ny_dir = dx / dist

        # "English" deflection scale: 10% to 20% of distance, clamped between 20 and 150 pixels
        deflection_scale = dist * random.uniform(0.1, 0.2)
        deflection_scale = max(20.0, min(150.0, deflection_scale))

        # Decide direction randomly
        side = random.choice([-1.0, 1.0])
        deflection = side * deflection_scale

        # Generate control points for cubic Bezier
        # Control point 1 at 25% of path, full deflection
        cp1_x = start_x + dx * 0.25 + deflection * nx_dir
        cp1_y = start_y + dy * 0.25 + deflection * ny_dir

        # Control point 2 at 75% of path, 60% deflection
        cp2_x = start_x + dx * 0.75 + deflection * 0.6 * nx_dir
        cp2_y = start_y + dy * 0.75 + deflection * 0.6 * ny_dir

        control_points = [
            (start_x, start_y),
            (cp1_x, cp1_y),
            (cp2_x, cp2_y),
            (end_x, end_y),
        ]

        # Evaluate the cubic Bezier curve using De Casteljau's algorithm
        path_points = []
        n = len(control_points)
        for step in range(steps + 1):
            t = step / steps
            temp = list(control_points)
            for r in range(1, n):
                for i in range(n - r):
                    x_val = (1.0 - t) * temp[i][0] + t * temp[i + 1][0]
                    y_val = (1.0 - t) * temp[i][1] + t * temp[i + 1][1]
                    temp[i] = (x_val, y_val)
            path_points.append(temp[0])

        # Clamp points to screen resolution
        clamped_points = []
        for px, py in path_points:
            cx = max(0.0, min(float(self.width), float(px)))
            cy = max(0.0, min(float(self.height), float(py)))
            clamped_points.append((cx, cy))

        return clamped_points

    def _execute_interpolated_motion(self, path, duration_ms=500):
        """
        Moves the pointer along the specified path points so that the total movement
        takes approximately duration_ms.
        """
        if not path:
            return

        steps = len(path) - 1
        if steps <= 0:
            self.remote_desktop.NotifyPointerMotionAbsolute(
                self.session_handle,
                {},
                dbus.UInt32(self.stream_id),
                dbus.Double(path[0][0]),
                dbus.Double(path[0][1]),
            )
            self.current_x = path[0][0]
            self.current_y = path[0][1]
            return

        duration_us = duration_ms * 1000
        sleep_us = duration_us // steps

        start_x, start_y = path[0]
        self.remote_desktop.NotifyPointerMotionAbsolute(
            self.session_handle,
            {},
            dbus.UInt32(self.stream_id),
            dbus.Double(start_x),
            dbus.Double(start_y),
        )
        self.current_x = start_x
        self.current_y = start_y
        time.sleep(0.05)

        for x_val, y_val in path[1:]:
            self.remote_desktop.NotifyPointerMotionAbsolute(
                self.session_handle,
                {},
                dbus.UInt32(self.stream_id),
                dbus.Double(x_val),
                dbus.Double(y_val),
            )
            self.current_x = x_val
            self.current_y = y_val
            time.sleep(sleep_us / 1000000.0)

    def _move_mouse_to(self, x_val, y_val):
        start_x = self.current_x if self.current_x is not None else (self.width / 2.0)
        start_y = self.current_y if self.current_y is not None else (self.height / 2.0)

        dx = x_val - start_x
        dy = y_val - start_y
        dist = math.hypot(dx, dy)
        max_dist = math.hypot(self.width, self.height)

        if dist < 2.0:
            self.remote_desktop.NotifyPointerMotionAbsolute(
                self.session_handle,
                {},
                dbus.UInt32(self.stream_id),
                dbus.Double(x_val),
                dbus.Double(y_val),
            )
            self.current_x = x_val
            self.current_y = y_val
        else:
            fraction = dist / max_dist if max_dist > 0 else 0.0
            duration_ms = int(150 + fraction * (500 - 150))
            steps = int(10 + fraction * (30 - 10))

            path = self._evaluate_bezier_interpolated_path(
                start_x, start_y, x_val, y_val, steps=steps
            )
            self._execute_interpolated_motion(path, duration_ms=duration_ms)

    def click(self, x=None, y=None, button=1, clicks=1, modifiers=None):
        if self.session_handle is None or self.stream_id is None:
            return False

        # BTN Codes: Left=0x110 (272), Right=0x111 (273), Middle=0x112 (274)
        btn_code = 0x110
        if button == 2:
            btn_code = 0x112
        elif button == 3:
            btn_code = 0x111

        keysyms_to_press = []
        if modifiers:
            if isinstance(modifiers, str):
                mods = [m.strip().lower() for m in modifiers.split(",") if m.strip()]
            elif isinstance(modifiers, list):
                mods = [str(m).strip().lower() for m in modifiers if m]
            else:
                mods = []
            for mod in mods:
                if mod in KEYSYM_MAP:
                    val = KEYSYM_MAP[mod]
                    keysyms_to_press.append(val)
                    if mod in ("meta", "super", "win"):
                        other = 0xFFE7 if val == 0xFFEB else 0xFFEB
                        if other not in keysyms_to_press:
                            keysyms_to_press.append(other)
                else:
                    print(f"[Input] Warning: Unknown modifier key: {mod}")

        try:
            # Press modifier keys
            for keysym in keysyms_to_press:
                self.remote_desktop.NotifyKeyboardKeysym(
                    self.session_handle, {}, dbus.UInt32(keysym), dbus.UInt32(1)
                )
                time.sleep(0.05)
            if keysyms_to_press:
                time.sleep(0.1)

            if x is not None and y is not None:
                nx = max(0.0, min(1.0, float(x) / self.width))
                ny = max(0.0, min(1.0, float(y) / self.height))
                print(
                    f"[Input] Click at ({x}, {y}) -> norm ({nx:.4f}, {ny:.4f}) with button {button} (code {hex(btn_code)}) clicks {clicks} modifiers {modifiers}"
                )
                x_val = max(0.0, min(float(self.width), float(x)))
                y_val = max(0.0, min(float(self.height), float(y)))
                self._move_mouse_to(x_val, y_val)
                time.sleep(0.05)
            else:
                curr_x_str = f"{self.current_x:.1f}" if self.current_x is not None else "None"
                curr_y_str = f"{self.current_y:.1f}" if self.current_y is not None else "None"
                print(
                    f"[Input] Click at current position ({curr_x_str}, {curr_y_str}) with button {button} (code {hex(btn_code)}) clicks {clicks} modifiers {modifiers}"
                )

            for _ in range(clicks):
                self.remote_desktop.NotifyPointerButton(
                    self.session_handle, {}, dbus.Int32(btn_code), dbus.UInt32(1)
                )
                time.sleep(0.05)
                self.remote_desktop.NotifyPointerButton(
                    self.session_handle, {}, dbus.Int32(btn_code), dbus.UInt32(0)
                )
                time.sleep(0.05)
            return True
        except Exception as e:
            print("[Input] Click failed:", e)
            return False
        finally:
            # Release modifier keys in reverse order
            for keysym in reversed(keysyms_to_press):
                try:
                    self.remote_desktop.NotifyKeyboardKeysym(
                        self.session_handle, {}, dbus.UInt32(keysym), dbus.UInt32(0)
                    )
                    time.sleep(0.05)
                except Exception as ex:
                    print(f"[Input] Error releasing modifier keysym {keysym}:", ex)

    def move_mouse(self, x, y):
        if self.session_handle is None or self.stream_id is None:
            return False

        nx = max(0.0, min(1.0, float(x) / self.width))
        ny = max(0.0, min(1.0, float(y) / self.height))

        print(
            f"[Input] Move mouse to ({x}, {y}) -> norm ({nx:.4f}, {ny:.4f})"
        )

        x_val = max(0.0, min(float(self.width), float(x)))
        y_val = max(0.0, min(float(self.height), float(y)))

        try:
            self._move_mouse_to(x_val, y_val)
            return True
        except Exception as e:
            print("[Input] Move mouse failed:", e)
            return False

    def scroll(self, direction="down", amount=1):
        if self.session_handle is None or self.stream_id is None:
            return False
        try:
            dx, dy = 0.0, 0.0
            val = 15.0 * amount
            if direction == "up":
                dy = -val
            elif direction == "down":
                dy = val
            elif direction == "left":
                dx = -val
            elif direction == "right":
                dx = val

            self.remote_desktop.NotifyPointerAxis(
                self.session_handle, {}, dbus.Double(dx), dbus.Double(dy)
            )
            return True
        except Exception as e:
            print("[Input] Scroll failed:", e)
            return False

    def drag(self, path, button=1, interpolation="linear", modifiers=None):
        if self.session_handle is None or self.stream_id is None:
            return False

        if not path or len(path) < 2:
            print("[Input] Drag failed: path must have at least 2 points")
            return False

        btn_code = 0x110
        if button == 2:
            btn_code = 0x112
        elif button == 3:
            btn_code = 0x111

        # Clamp path coordinates to screen dimensions
        clamped_path = []
        for x, y in path:
            cx = max(0.0, min(float(self.width), float(x)))
            cy = max(0.0, min(float(self.height), float(y)))
            clamped_path.append((cx, cy))

        print(
            f"[Input] Drag path of {len(clamped_path)} points with button {button}, interpolation={interpolation}, modifiers={modifiers}"
        )

        # Helper to evaluate Bezier curve using De Casteljau's algorithm
        def evaluate_bezier(control_points, steps=60):
            path_points = []
            n = len(control_points)
            for step in range(steps + 1):
                t = step / steps
                temp = list(control_points)
                for r in range(1, n):
                    for i in range(n - r):
                        x_val = (1.0 - t) * temp[i][0] + t * temp[i + 1][0]
                        y_val = (1.0 - t) * temp[i][1] + t * temp[i + 1][1]
                        temp[i] = (x_val, y_val)
                path_points.append(temp[0])
            return path_points

        # Helper to evaluate linear path at constant speed
        def evaluate_linear_path(points, steps=60):
            segments = []
            total_length = 0.0
            for i in range(len(points) - 1):
                x1, y1 = points[i]
                x2, y2 = points[i + 1]
                dist = math.hypot(x2 - x1, y2 - y1)
                segments.append(dist)
                total_length += dist

            if total_length == 0:
                return [points[0]] * (steps + 1)

            path_points = [points[0]]
            for step in range(1, steps + 1):
                target_dist = (step / steps) * total_length
                accum_dist = 0.0
                for i, dist in enumerate(segments):
                    if accum_dist + dist >= target_dist or i == len(segments) - 1:
                        segment_t = (
                            (target_dist - accum_dist) / dist if dist > 0 else 0.0
                        )
                        x1, y1 = points[i]
                        x2, y2 = points[i + 1]
                        x_val = x1 + (x2 - x1) * segment_t
                        y_val = y1 + (y2 - y1) * segment_t
                        path_points.append((x_val, y_val))
                        break
                    accum_dist += dist
            return path_points

        # Generate trajectory points
        STEPS = 60
        if interpolation.lower() == "bezier":
            trajectory = evaluate_bezier(clamped_path, steps=STEPS)
        else:
            trajectory = evaluate_linear_path(clamped_path, steps=STEPS)

        keysyms_to_press = []
        if modifiers:
            if isinstance(modifiers, str):
                mods = [m.strip().lower() for m in modifiers.split(",") if m.strip()]
            elif isinstance(modifiers, list):
                mods = [str(m).strip().lower() for m in modifiers if m]
            else:
                mods = []
            for mod in mods:
                if mod in KEYSYM_MAP:
                    val = KEYSYM_MAP[mod]
                    keysyms_to_press.append(val)
                    if mod in ("meta", "super", "win"):
                        other = 0xFFE7 if val == 0xFFEB else 0xFFEB
                        if other not in keysyms_to_press:
                            keysyms_to_press.append(other)
                else:
                    print(f"[Input] Warning: Unknown modifier key: {mod}")

        try:
            # Move to start using Bezier-interpolated movement
            curr_x = (
                self.current_x if self.current_x is not None else (self.width / 2.0)
            )
            curr_y = (
                self.current_y
                if self.current_y is not None
                else (self.height / 2.0)
            )
            dest_x, dest_y = trajectory[0]

            to_start_path = self._evaluate_bezier_interpolated_path(
                curr_x, curr_y, dest_x, dest_y, steps=30
            )
            self._execute_interpolated_motion(to_start_path, duration_ms=500)

            time.sleep(0.05)

            # Press modifier keys right before pressing pointer button
            for keysym in keysyms_to_press:
                self.remote_desktop.NotifyKeyboardKeysym(
                    self.session_handle, {}, dbus.UInt32(keysym), dbus.UInt32(1)
                )
                time.sleep(0.05)
            if keysyms_to_press:
                time.sleep(0.1)

            try:
                # Press button
                self.remote_desktop.NotifyPointerButton(
                    self.session_handle, {}, dbus.Int32(btn_code), dbus.UInt32(1)
                )
                time.sleep(0.1)  # Wait 100ms after button press

                # Perform interpolated motions
                DURATION_US = 1000000
                SLEEP_US = DURATION_US // STEPS
                for x_val, y_val in trajectory[1:]:
                    self.remote_desktop.NotifyPointerMotionAbsolute(
                        self.session_handle,
                        {},
                        dbus.UInt32(self.stream_id),
                        dbus.Double(x_val),
                        dbus.Double(y_val),
                    )
                    self.current_x = x_val
                    self.current_y = y_val
                    time.sleep(SLEEP_US / 1000000.0)

                time.sleep(0.1)  # Wait 100ms before releasing
            finally:
                self.remote_desktop.NotifyPointerButton(
                    self.session_handle, {}, dbus.Int32(btn_code), dbus.UInt32(0)
                )
                time.sleep(0.05)
            return True
        except Exception as e:
            print("[Input] Drag failed:", e)
            return False
        finally:
            # Release modifier keys in reverse order
            for keysym in reversed(keysyms_to_press):
                try:
                    self.remote_desktop.NotifyKeyboardKeysym(
                        self.session_handle, {}, dbus.UInt32(keysym), dbus.UInt32(0)
                    )
                    time.sleep(0.05)
                except Exception as ex:
                    print(f"[Input] Error releasing modifier keysym {keysym}:", ex)

    def type_char(self, char):
        needs_shift = False
        base_char = char

        if char == "\n":
            keysym = 0xFF0D
        elif char == "\t":
            keysym = 0xFF09
        else:
            if char.isupper():
                needs_shift = True
                base_char = char.lower()
            elif char in SHIFT_MAP:
                needs_shift = True
                base_char = SHIFT_MAP[char]

            base_ord = ord(base_char)
            if base_ord > 0xFF:
                keysym = 0x01000000 | base_ord
            else:
                keysym = base_ord

        try:
            try:
                if needs_shift:
                    self.remote_desktop.NotifyKeyboardKeysym(
                        self.session_handle, {}, dbus.UInt32(0xFFE1), dbus.UInt32(1)
                    )
                    time.sleep(0.025)

                self.remote_desktop.NotifyKeyboardKeysym(
                    self.session_handle, {}, dbus.UInt32(keysym), dbus.UInt32(1)
                )
                time.sleep(0.025)
            finally:
                self.remote_desktop.NotifyKeyboardKeysym(
                    self.session_handle, {}, dbus.UInt32(keysym), dbus.UInt32(0)
                )
                time.sleep(0.025)

                if needs_shift:
                    self.remote_desktop.NotifyKeyboardKeysym(
                        self.session_handle, {}, dbus.UInt32(0xFFE1), dbus.UInt32(0)
                    )
                    time.sleep(0.025)
            return True
        except Exception as e:
            print(f"[Input] Type character '{char}' failed:", e)
            return False

    def input_text(self, text):
        if self.session_handle is None:
            return False

        print(f'[Input] Typing text: "{text}"')
        for char in text:
            if not self.type_char(char):
                return False
        return True

    def press_key(self, key):
        if self.session_handle is None:
            return False

        # Parse key combinations, handling '+' as a key safely
        if key == "+":
            parts = ["+"]
        else:
            raw_parts = key.split("+")
            parts = []
            i = 0
            while i < len(raw_parts):
                part = raw_parts[i]
                if part == "" and i > 0 and raw_parts[i - 1] != "":
                    parts.append("+")
                elif part != "":
                    parts.append(part.strip().lower())
                i += 1

        keysyms = []
        for part in parts:
            if part in KEYSYM_MAP:
                val = KEYSYM_MAP[part]
                keysyms.append(val)
                if part in ("meta", "super", "win"):
                    other = 0xFFE7 if val == 0xFFEB else 0xFFEB
                    if other not in keysyms:
                        keysyms.append(other)
            elif len(part) == 1:
                keysyms.append(ord(part))
            else:
                print(f"[Input] Unknown key keysym mapping for: {part}")
                return False

        print(
            f"[Input] Pressing key combo: {key} (keysyms: {[hex(k) for k in keysyms]})"
        )
        try:
            try:
                for keysym in keysyms:
                    self.remote_desktop.NotifyKeyboardKeysym(
                        self.session_handle, {}, dbus.UInt32(keysym), dbus.UInt32(1)
                    )
                    time.sleep(0.05)
                if any(part in ("meta", "super", "win") for part in parts):
                    time.sleep(0.1)
            finally:
                for keysym in reversed(keysyms):
                    self.remote_desktop.NotifyKeyboardKeysym(
                        self.session_handle, {}, dbus.UInt32(keysym), dbus.UInt32(0)
                    )
                    time.sleep(0.05)
            return True
        except Exception as e:
            print(f"[Input] Press combo {key} failed:", e)
            return False


class PlasmallmDriverService(dbus.service.Object):
    def __init__(self, portal_controller):
        self.portal = portal_controller
        self.session_active = False
        self.session_pending = False
        self.token = ""
        self.owner_pid = ""
        self._temp_windows_data = None
        self.owner_name = ""
        self.auth_proc = None
        self.indicator_proc = None
        self.last_request_time = 0
        self.loop = None
        self.whitelist = set()
        self.operating_context_uuid = None
        self.window_id_map = {}
        self.window_uuid_map = {}

        self.command_queue = queue.Queue()
        self.command_lock = threading.Lock()
        self.session_lock = threading.Lock()
        self.worker_thread = threading.Thread(target=self._command_worker, daemon=True)
        self.worker_thread.start()

        try:
            self.session_bus = dbus.SessionBus()
            self.bus_name = dbus.service.BusName(
                "com.joshuaroman.plasmallm.DesktopDriver",
                bus=self.session_bus,
                do_not_queue=True,
            )
            dbus.service.Object.__init__(
                self, self.bus_name, "/com/joshuaroman/plasmallm/DesktopDriver"
            )
            print(
                "[D-Bus] Service registered: com.joshuaroman.plasmallm.DesktopDriver at /com/joshuaroman/plasmallm/DesktopDriver"
            )

            # Watch for client disconnects
            self.session_bus.add_signal_receiver(
                self.on_name_owner_changed,
                signal_name="NameOwnerChanged",
                dbus_interface="org.freedesktop.DBus",
                bus_name="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
            )
        except Exception as e:
            print(
                "[D-Bus] Error registering service: PlasmallmDriverService name registration failed.",
                e,
            )
            print("[D-Bus] Make sure no other instance is running.")
            sys.exit(1)

    def on_name_owner_changed(self, name, old_owner, new_owner):
        if self.session_active or self.session_pending:
            if name == self.owner_name and not new_owner:
                print(
                    f"[Daemon] Client {name} disconnected from D-Bus. Stopping session."
                )
                GLib.idle_add(self.stop_session_impl)

    def set_loop(self, loop):
        self.loop = loop

    @dbus.service.signal("com.joshuaroman.plasmallm.DesktopDriver", signature="b")
    def SessionStatusChanged(self, active):
        print(f"[D-Bus Signal] SessionStatusChanged emitted: {active}")

    @dbus.service.method(
        "com.joshuaroman.plasmallm.DesktopDriver", in_signature="s", out_signature=""
    )
    def ReceiveWindowsInfo(self, data):
        self._temp_windows_data = str(data)

    @dbus.service.method(
        "com.joshuaroman.plasmallm.DesktopDriver", in_signature="", out_signature="b"
    )
    def Terminate(self):
        print("[D-Bus Method] Terminate called")
        if self.loop:
            GLib.idle_add(self.loop.quit)
        else:
            sys.exit(0)
        return True

    def get_caller_info(self, sender):
        if not sender:
            return "Unknown App", ""
        try:
            bus = self.session_bus
            dbus_obj = bus.get_object("org.freedesktop.DBus", "/org/freedesktop/DBus")
            dbus_iface = dbus.Interface(dbus_obj, "org.freedesktop.DBus")
            pid = int(dbus_iface.GetConnectionUnixProcessID(sender))

            cmdline_path = f"/proc/{pid}/cmdline"
            if os.path.exists(cmdline_path):
                with open(cmdline_path, "rb") as f:
                    content = f.read()
                parts = [
                    p.decode("utf-8", errors="ignore")
                    for p in content.split(b"\x00")
                    if p
                ]
                if parts:
                    binary = os.path.basename(parts[0])
                    if (binary.startswith("python") or binary == "python3") and len(
                        parts
                    ) > 1:
                        # Skip interpreter options (like -u, -m, etc.) to find the actual script/module name
                        script_name = None
                        for part in parts[1:]:
                            if not part.startswith("-"):
                                script_name = os.path.basename(part)
                                break
                        if script_name:
                            return script_name, str(pid)
                        return binary, str(pid)
                    return binary, str(pid)
            return f"PID {pid}", str(pid)
        except Exception as e:
            print(f"[Daemon] Error getting caller info: {e}")
            return "Unknown App", ""

    @dbus.service.method(
        "com.joshuaroman.plasmallm.DesktopDriver", in_signature="", out_signature="b"
    )
    def IsSessionActive(self):
        with self.session_lock:
            active = self.session_active and self.portal.session_handle is not None
        return active

    @dbus.service.method(
        "com.joshuaroman.plasmallm.DesktopDriver",
        in_signature="s",
        out_signature="bs",
        sender_keyword="sender",
        async_callbacks=("callback", "errback"),
    )
    def StartSession(self, client_token, sender=None, callback=None, errback=None):
        print(f"[D-Bus Method] StartSession called (sender: {sender})")
        if time.time() - self.last_request_time < 5.0:
            print("[Daemon] Rate limiting active. Connection request denied.")
            callback(False, "")
            return

        self.last_request_time = time.time()

        app_name, pid = self.get_caller_info(sender)
        print(
            f'[Daemon] Connection request from application: "{app_name}" (PID: {pid})'
        )

        with self.session_lock:
            if self.session_active or self.session_pending:
                if pid and pid == self.owner_pid:
                    print(
                        "[Daemon] Session active or pending from same client PID. Returning existing token."
                    )
                    callback(True, self.token)
                    return
                else:
                    print(
                        f"[Daemon] Active or pending session exists with different PID ({self.owner_pid}). Terminating previous session to allow new connection."
                    )
                    old_auth_proc = self.auth_proc
                    self.auth_proc = None
                    old_indicator_proc = self.indicator_proc
                    self.indicator_proc = None
                    
                    self.session_active = False
                    self.session_pending = False
                    self.token = ""
                    self.owner_pid = ""
                    self.owner_name = ""
                    
                    if old_auth_proc:
                        try:
                            old_auth_proc.terminate()
                            old_auth_proc.wait(timeout=1.0)
                        except Exception:
                            try:
                                old_auth_proc.kill()
                            except Exception:
                                pass
                    if old_indicator_proc:
                        try:
                            old_indicator_proc.terminate()
                            old_indicator_proc.wait(timeout=1.0)
                        except Exception:
                            try:
                                old_indicator_proc.kill()
                            except Exception:
                                pass
                    self.SessionStatusChanged(False)

            self.token = str(uuid.uuid4())
            self.session_pending = True
            self.session_active = False
            self.owner_pid = pid
            self.owner_name = sender or ""
            sess_token = self.token

        def run_auth_and_negotiate():
            is_whitelisted = False
            if client_token and client_token in self.whitelist:
                print(f"[Daemon] Client token '{client_token}' is whitelisted. Bypassing auth dialog.")
                is_whitelisted = True

            if not is_whitelisted:
                auth_script = os.path.join(
                    os.path.dirname(os.path.abspath(__file__)), "plasmallm-auth-dialog.py"
                )
                cmd = [sys.executable, auth_script]

                env = os.environ.copy()
                env["PLASMALLM_APP_NAME"] = app_name
                if pid:
                    env["PLASMALLM_PID"] = pid

                try:
                    proc = subprocess.Popen(cmd, env=env)
                    with self.session_lock:
                        if self.token != sess_token:
                            try:
                                proc.terminate()
                            except Exception:
                                pass
                            GLib.idle_add(callback, False, "")
                            return
                        self.auth_proc = proc
                        
                    res_code = proc.wait(timeout=60.0)
                    
                    with self.session_lock:
                        if self.auth_proc == proc:
                            self.auth_proc = None
                        if self.token != sess_token:
                            GLib.idle_add(callback, False, "")
                            return
                            
                    if res_code != 0:
                        if res_code == 2:
                            print(
                                "[Daemon] Error: Consent dialog failed because PySide6/PyQt6 is not installed on the system."
                            )
                        else:
                            print("[Daemon] User rejected connection request.")
                        self.last_request_time = time.time()
                        with self.session_lock:
                            self.session_pending = False
                            self.session_active = False
                        GLib.idle_add(self.SessionStatusChanged, False)
                        GLib.idle_add(callback, False, "")
                        return
                    
                    if client_token:
                        print(f"[Daemon] Adding client token '{client_token}' to in-memory whitelist.")
                        self.whitelist.add(client_token)

                except subprocess.TimeoutExpired:
                    with self.session_lock:
                        if self.token != sess_token:
                            GLib.idle_add(callback, False, "")
                            return
                        proc_to_kill = self.auth_proc
                        if self.auth_proc == proc:
                            self.auth_proc = None
                    print("[Daemon] Authorization dialog timed out.")
                    if proc_to_kill:
                        try:
                            proc_to_kill.terminate()
                            proc_to_kill.wait(timeout=1.0)
                        except Exception:
                            try:
                                proc_to_kill.kill()
                            except Exception:
                                pass
                    self.last_request_time = time.time()
                    with self.session_lock:
                        self.session_pending = False
                        self.session_active = False
                    GLib.idle_add(self.SessionStatusChanged, False)
                    GLib.idle_add(callback, False, "")
                    return
                except Exception as e:
                    with self.session_lock:
                        if self.token != sess_token:
                            GLib.idle_add(callback, False, "")
                            return
                        if self.auth_proc == proc:
                            self.auth_proc = None
                    print(f"[Daemon] Failed to execute auth dialog: {e}")
                    self.last_request_time = time.time()
                    with self.session_lock:
                        self.session_pending = False
                        self.session_active = False
                    GLib.idle_add(self.SessionStatusChanged, False)
                    GLib.idle_add(callback, False, "")
                    return

            with self.session_lock:
                if self.token != sess_token:
                    GLib.idle_add(callback, False, "")
                    return
            
            if is_whitelisted:
                print("[Daemon] Autologin bypass active. Negotiating Wayland portal...")
            else:
                print("[Daemon] Authorization approved by user. Negotiating Wayland portal...")

            def start_portal_on_main():
                with self.session_lock:
                    if self.token != sess_token:
                        GLib.idle_add(callback, False, "")
                        return
                if self.portal.session_handle and self.portal.stream_id:
                    on_portal_ready(True)
                else:
                    self.portal.start(on_portal_ready)

            GLib.idle_add(start_portal_on_main)

        def on_portal_ready(ok):
            with self.session_lock:
                if self.token != sess_token:
                    GLib.idle_add(callback, False, "")
                    return
                if not ok:
                    print("[Daemon] Portal session negotiation failed.")
                    self.last_request_time = time.time()
                    self.session_pending = False
                    self.session_active = False
                    self.SessionStatusChanged(False)
                    GLib.idle_add(callback, False, "")
                    return

                print("[Daemon] Portal session negotiation succeeded.")

                self.session_active = True
                self.session_pending = False
                self.SessionStatusChanged(True)

            indicator_script = os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "plasmallm-indicator.py"
            )
            env = os.environ.copy()
            env["PLASMALLM_APP_NAME"] = app_name
            try:
                proc = subprocess.Popen(
                    [sys.executable, indicator_script], env=env
                )
                with self.session_lock:
                    if self.token != sess_token:
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                    else:
                        self.indicator_proc = proc
                        print("[Daemon] Status indicator overlay spawned.")
            except Exception as e:
                print(f"[Daemon] Failed to spawn indicator: {e}")

            GLib.idle_add(callback, True, self.token)

        auth_thread = threading.Thread(target=run_auth_and_negotiate, daemon=True)
        auth_thread.start()

    @dbus.service.method(
        "com.joshuaroman.plasmallm.DesktopDriver", in_signature="", out_signature="b"
    )
    def StopSession(self):
        print("[D-Bus Method] StopSession called")
        self.stop_session_impl()
        return True

    def stop_session_impl(self, close_portal=False):
        print("[Daemon] Stopping active session...")
        with self.session_lock:
            was_active = self.session_active or self.session_pending
            self.session_active = False
            self.session_pending = False
            
            auth_proc = self.auth_proc
            self.auth_proc = None
            
            indicator_proc = self.indicator_proc
            self.indicator_proc = None

            self.token = ""
            self.owner_pid = ""
            self.owner_name = ""

        if auth_proc:
            try:
                auth_proc.terminate()
                auth_proc.wait(timeout=1.0)
            except Exception:
                try:
                    auth_proc.kill()
                except Exception:
                    pass

        if indicator_proc:
            try:
                indicator_proc.terminate()
                indicator_proc.wait(timeout=1.0)
            except Exception:
                try:
                    indicator_proc.kill()
                except Exception:
                    pass

        if close_portal:
            self.portal.close()
        print("[Daemon] Session stopped cleanly.")
        if was_active:
            self.SessionStatusChanged(False)

    def _get_active_window_geometry(self) -> Optional[Tuple[float, float, float, float]]:
        import tempfile
        import os
        import time

        self._temp_windows_data = None
        js_code = """
        var w = workspace.activeWindow;
        if (w && w.normalWindow) {
            var uuid_str = "";
            try {
                uuid_str = w.internalId.toString();
            } catch(e) {
                uuid_str = String(w.internalId);
            }
            callDBus("com.joshuaroman.plasmallm.DesktopDriver", "/com/joshuaroman/plasmallm/DesktopDriver", "com.joshuaroman.plasmallm.DesktopDriver", "ReceiveWindowsInfo", w.x + "|" + w.y + "|" + w.width + "|" + w.height + "|" + uuid_str);
        } else {
            callDBus("com.joshuaroman.plasmallm.DesktopDriver", "/com/joshuaroman/plasmallm/DesktopDriver", "com.joshuaroman.plasmallm.DesktopDriver", "ReceiveWindowsInfo", "none");
        }
        """

        script_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".js", mode="w", delete=False) as f:
                f.write(js_code)
                script_path = f.name

            scripting_obj = self.session_bus.get_object('org.kde.KWin', '/Scripting')
            scripting_iface = dbus.Interface(scripting_obj, 'org.kde.kwin.Scripting')

            script_id = scripting_iface.loadScript(script_path, "kwin_get_active_window_temp", signature='ss')

            script_obj_path = f"/Scripting/Script{script_id}"
            script_obj = self.session_bus.get_object('org.kde.KWin', script_obj_path)
            script_iface = dbus.Interface(script_obj, 'org.kde.kwin.Script')

            script_iface.run()

            # Wait up to 1.5 seconds for D-Bus call to ReceiveWindowsInfo
            for _ in range(30):
                if self._temp_windows_data is not None:
                    break
                time.sleep(0.05)
        except Exception as e:
            print(f"[Screenshot] KWin active window query failed: {e}")
            return None
        finally:
            if script_path:
                try:
                    scripting_iface.unloadScript("kwin_get_active_window_temp")
                except Exception:
                    pass
                if os.path.exists(script_path):
                    try:
                        os.remove(script_path)
                    except OSError:
                        pass

        data = self._temp_windows_data
        self._temp_windows_data = None  # Reset

        if not data or data.strip() == "none":
            return None

        parts = data.strip().split("|")
        if len(parts) >= 4:
            try:
                wx = float(parts[0])
                wy = float(parts[1])
                ww = float(parts[2])
                wh = float(parts[3])
                return (wx, wy, ww, wh)
            except ValueError:
                pass
        return None

    def _crop_cursor_region(self, img: Image.Image) -> Image.Image:
        curr_x = self.portal.current_x
        curr_y = self.portal.current_y

        if curr_x is None or curr_y is None:
            curr_x = self.portal.width / 2.0
            curr_y = self.portal.height / 2.0

        orig_w, orig_h = img.size
        scale_x = float(orig_w) / self.portal.width if self.portal.width > 0 else 1.0
        scale_y = float(orig_h) / self.portal.height if self.portal.height > 0 else 1.0

        phys_x = int(curr_x * scale_x)
        phys_y = int(curr_y * scale_y)

        crop_w = 400
        crop_h = 400

        x1 = max(0, phys_x - crop_w // 2)
        y1 = max(0, phys_y - crop_h // 2)
        x2 = min(orig_w, phys_x + crop_w // 2)
        y2 = min(orig_h, phys_y + crop_h // 2)

        if x2 > x1 and y2 > y1:
            return img.crop((x1, y1, x2, y2))
        return img

    def _crop_active_window_region(self, img: Image.Image) -> Image.Image:
        geom = self._get_active_window_geometry()
        if not geom:
            print("[Screenshot] No active window found or query failed. Returning full-screen image.")
            return img

        wx, wy, ww, wh = geom

        orig_w, orig_h = img.size
        scale_x = float(orig_w) / self.portal.width if self.portal.width > 0 else 1.0
        scale_y = float(orig_h) / self.portal.height if self.portal.height > 0 else 1.0

        x1 = max(0, int(wx * scale_x))
        y1 = max(0, int(wy * scale_y))
        x2 = min(orig_w, int((wx + ww) * scale_x))
        y2 = min(orig_h, int((wy + wh) * scale_y))

        if x2 > x1 and y2 > y1:
            return img.crop((x1, y1, x2, y2))
        return img

    def _get_screenshot_image(self, window="full") -> Image.Image:
        img = None
        if (
            hasattr(self, "portal")
            and self.portal
            and self.portal.stream_id is not None
        ):
            try:
                cmd = [
                    "gst-launch-1.0", "-q",
                    "pipewiresrc", f"path={self.portal.stream_id}", "num-buffers=1",
                    "!", "videoconvert",
                    "!", "pngenc",
                    "!", "fdsink", "fd=1"
                ]
                res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
                if res.returncode == 0 and len(res.stdout) > 0:
                    img = Image.open(io.BytesIO(res.stdout))
                    img.load()
                else:
                    print(f"[Screenshot] PipeWire capture failed with code {res.returncode}. Stderr: {res.stderr.decode('utf-8', errors='ignore')}")
            except Exception as e:
                print(f"[Screenshot] PipeWire capture failed with exception: {e}")

        if img is None:
            raise Exception("Screenshot capture failed: Active portal session and GStreamer are required.")

        if window == "full":
            return img
        elif window == "cursor":
            return self._crop_cursor_region(img)
        elif window == "active":
            return self._crop_active_window_region(img)
        
        return img

    def _capture_raw_screenshot(self) -> Optional[Image.Image]:
        try:
            return self._get_screenshot_image(window="full")
        except Exception as e:
            print("[Screenshot] Raw capture failed:", e)
        return None


    def _execute_screenshot(
        self, window="full", draw_target=None, draw_drag=None, preloaded_img=None, save_path=None
    ) -> dict:
        try:
            if window == "full" and preloaded_img is not None:
                img = preloaded_img.copy()
            else:
                img = self._get_screenshot_image(window=window)

            orig_w, orig_h = img.size

            if draw_target or draw_drag:
                img = img.convert("RGBA")
                overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
                draw = ImageDraw.Draw(overlay)

                scale_x = float(orig_w) / self.portal.width if self.portal.width > 0 else 1.0
                scale_y = float(orig_h) / self.portal.height if self.portal.height > 0 else 1.0

                if draw_target:
                    tx_log, ty_log = draw_target
                    cx_rel = int(tx_log * scale_x)
                    cy_rel = int(ty_log * scale_y)
                    color = (243, 139, 168, 255)
                    # Left arrow pointing right
                    draw.line(
                        [(cx_rel - 30, cy_rel), (cx_rel - 10, cy_rel)],
                        fill=color,
                        width=2,
                    )
                    draw.line(
                        [(cx_rel - 15, cy_rel - 5), (cx_rel - 10, cy_rel)],
                        fill=color,
                        width=2,
                    )
                    draw.line(
                        [(cx_rel - 15, cy_rel + 5), (cx_rel - 10, cy_rel)],
                        fill=color,
                        width=2,
                    )

                    # Right arrow pointing left
                    draw.line(
                        [(cx_rel + 30, cy_rel), (cx_rel + 10, cy_rel)],
                        fill=color,
                        width=2,
                    )
                    draw.line(
                        [(cx_rel + 15, cy_rel - 5), (cx_rel + 10, cy_rel)],
                        fill=color,
                        width=2,
                    )
                    draw.line(
                        [(cx_rel + 15, cy_rel + 5), (cx_rel + 10, cy_rel)],
                        fill=color,
                        width=2,
                    )

                    # Top arrow pointing down
                    draw.line(
                        [(cx_rel, cy_rel - 30), (cx_rel, cy_rel - 10)],
                        fill=color,
                        width=2,
                    )
                    draw.line(
                        [(cx_rel - 5, cy_rel - 15), (cx_rel, cy_rel - 10)],
                        fill=color,
                        width=2,
                    )
                    draw.line(
                        [(cx_rel + 5, cy_rel - 15), (cx_rel, cy_rel - 10)],
                        fill=color,
                        width=2,
                    )

                    # Bottom arrow pointing up
                    draw.line(
                        [(cx_rel, cy_rel + 30), (cx_rel, cy_rel + 10)],
                        fill=color,
                        width=2,
                    )
                    draw.line(
                        [(cx_rel - 5, cy_rel + 15), (cx_rel, cy_rel + 10)],
                        fill=color,
                        width=2,
                    )
                    draw.line(
                        [(cx_rel + 5, cy_rel + 15), (cx_rel, cy_rel + 10)],
                        fill=color,
                        width=2,
                    )

                if draw_drag:
                    pts = [(int(p[0] * scale_x), int(p[1] * scale_y)) for p in draw_drag]
                    if len(pts) > 0:
                        x1_rel, y1_rel = pts[0]
                        draw.ellipse(
                            [x1_rel - 8, y1_rel - 8, x1_rel + 8, y1_rel + 8],
                            outline=(166, 227, 161, 255),
                            width=2,
                        )
                        draw.ellipse(
                            [x1_rel - 3, y1_rel - 3, x1_rel + 3, y1_rel + 3],
                            fill=(166, 227, 161, 255),
                        )
                        if len(pts) > 1:
                            draw.line(pts, fill=(137, 180, 250, 255), width=3)
                            x2_rel, y2_rel = pts[-1]
                            draw.polygon(
                                [
                                    (x2_rel, y2_rel - 8),
                                    (x2_rel + 8, y2_rel),
                                    (x2_rel, y2_rel + 8),
                                    (x2_rel - 8, y2_rel),
                                ],
                                fill=(137, 180, 250, 255),
                            )

                img = Image.alpha_composite(img, overlay).convert("RGB")

            scale_factor = getattr(self.portal, "scale_factor", 1.0)
            if scale_factor > 0:
                dpi_scale_multiplier = 1.0 / scale_factor
            else:
                dpi_scale_multiplier = 1.0

            # Apply display scale factor reduction AND an additional 50% reduction for token savings
            total_scale = dpi_scale_multiplier * 0.5
            new_w = max(1, int(orig_w * total_scale))
            new_h = max(1, int(orig_h * total_scale))

            img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

            if save_path:
                if self._save_pil_to_file(img, save_path):
                    return {"status": "success", "image": save_path}

            buffered = io.BytesIO()
            img.convert("RGB").save(buffered, format="JPEG", quality=95)
            img_data = base64.b64encode(buffered.getvalue()).decode("utf-8")

            return {"status": "success", "image": img_data}
        except FileNotFoundError:
            msg = "Screenshot capture failed: 'gst-launch-1.0' binary not found. Please install GStreamer."
            print(f"[Screenshot] Error: {msg}")
            return {"status": "error", "message": msg}
        except Exception as e:
            return {"status": "error", "message": f"Screenshot failed: {str(e)}"}

    def resolve_normalized_point(self, params: dict, nx_key: str, ny_key: str) -> Tuple[int, int]:
        if nx_key not in params or ny_key not in params:
            raise ValueError(
                f"Missing required normalized coordinates: {nx_key}, {ny_key}"
            )

        try:
            nx = float(params[nx_key])
            ny = float(params[ny_key])
        except ValueError:
            raise ValueError(
                f"Normalized coordinates {nx_key} and {ny_key} must be numbers"
            )

        if not (0 <= nx <= 1000 and 0 <= ny <= 1000):
            raise ValueError(
                f"Normalized coordinates {nx_key} and {ny_key} must be between 0 and 1000"
            )

        if self.operating_context_uuid:
            geom = self._get_operating_context_geometry()
            if not geom:
                raise ValueError(
                    f"Active operating context window (UUID: {self.operating_context_uuid}) was not found."
                )
            wx, wy, ww, wh = geom["x"], geom["y"], geom["width"], geom["height"]
            x = int(wx + (nx / 1000.0) * ww)
            y = int(wy + (ny / 1000.0) * wh)
        else:
            screen_w = self.portal.width
            screen_h = self.portal.height
            x = int((nx / 1000.0) * screen_w)
            y = int((ny / 1000.0) * screen_h)
        return x, y

    def _query_kwin_windows(self) -> List[dict]:
        import tempfile
        
        # Clear previous data
        self._temp_windows_data = None
        
        # Write JS code to temporary file
        js_code = """
        var windows = workspace.windowList();
        var res = [];
        var activeWin = null;
        try {
            activeWin = workspace.activeWindow;
        } catch(e) {
            try {
                activeWin = workspace.activeClient;
            } catch(e2) {}
        }
        for (var i = 0; i < windows.length; ++i) {
            var w = windows[i];
            if (w.normalWindow) {
                var uuid_str = "";
                try {
                    uuid_str = w.internalId.toString();
                } catch(e) {
                    uuid_str = String(w.internalId);
                }
                var isMinimized = w.minimized ? "1" : "0";
                var isActive = (activeWin && w.internalId === activeWin.internalId) ? "1" : "0";
                var onCurrentDesktop = "1";
                try {
                    if (!w.onAllDesktops) {
                        if (workspace.currentDesktop && w.desktops) {
                            onCurrentDesktop = "0";
                            for (var j = 0; j < w.desktops.length; j++) {
                                if (w.desktops[j] === workspace.currentDesktop) {
                                    onCurrentDesktop = "1";
                                    break;
                                }
                            }
                        } else if (w.desktop !== undefined) {
                            onCurrentDesktop = (w.desktop === workspace.currentDesktop || w.desktop === -1) ? "1" : "0";
                        }
                    }
                } catch(e) {}
                res.push(w.caption + "|" + w.x + "|" + w.y + "|" + w.width + "|" + w.height + "|" + uuid_str + "|" + isMinimized + "|" + isActive + "|" + onCurrentDesktop);
            }
        }
        callDBus("com.joshuaroman.plasmallm.DesktopDriver", "/com/joshuaroman/plasmallm/DesktopDriver", "com.joshuaroman.plasmallm.DesktopDriver", "ReceiveWindowsInfo", res.join("\\n"));
        """
        
        script_path = None
        script_id = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".js", mode="w", delete=False) as f:
                f.write(js_code)
                script_path = f.name
                
            # Load and run script using our session bus
            scripting_obj = self.session_bus.get_object('org.kde.KWin', '/Scripting')
            scripting_iface = dbus.Interface(scripting_obj, 'org.kde.kwin.Scripting')
            
            script_id = scripting_iface.loadScript(script_path, "kwin_get_windows_temp", signature='ss')
            
            script_obj_path = f"/Scripting/Script{script_id}"
            script_obj = self.session_bus.get_object('org.kde.KWin', script_obj_path)
            script_iface = dbus.Interface(script_obj, 'org.kde.kwin.Script')
            
            # Run script
            script_iface.run()
            
            # Wait up to 1.5 seconds for D-Bus call to ReceiveWindowsInfo
            for _ in range(30):
                if self._temp_windows_data is not None:
                    break
                time.sleep(0.05)
        except Exception as e:
            print(f"[Daemon] KWin query failed: {e}")
            return []
        finally:
            if script_id is not None:
                try:
                    scripting_iface.unloadScript("kwin_get_windows_temp")
                except Exception:
                    pass
            if script_path and os.path.exists(script_path):
                try:
                    os.remove(script_path)
                except OSError:
                    pass

        if self._temp_windows_data is None:
            return []
        
        windows_list = []
        screen_w = float(self.portal.width)
        screen_h = float(self.portal.height)
        
        raw_lines = self._temp_windows_data.split("\n")
        self._temp_windows_data = None  # Clear it
        
        for line in raw_lines:
            if not line:
                continue
            parts = line.split("|")
            if len(parts) >= 6:
                try:
                    title = parts[0]
                    wx = float(parts[1])
                    wy = float(parts[2])
                    ww = float(parts[3])
                    wh = float(parts[4])
                    uuid_val = parts[5]
                    
                    is_minimized = parts[6] == "1" if len(parts) > 6 else False
                    is_active = parts[7] == "1" if len(parts) > 7 else False
                    on_current_desktop = parts[8] == "1" if len(parts) > 8 else True
                    
                    # Calculate normalized bounds
                    left_nx = max(0, min(1000, int((wx / screen_w) * 1000.0)))
                    right_nx = max(0, min(1000, int(((wx + ww) / screen_w) * 1000.0)))
                    top_ny = max(0, min(1000, int((wy / screen_h) * 1000.0)))
                    bottom_ny = max(0, min(1000, int(((wy + wh) / screen_h) * 1000.0)))
                    center_nx = max(0, min(1000, int(((wx + ww / 2.0) / screen_w) * 1000.0)))
                    center_ny = max(0, min(1000, int(((wy + wh / 2.0) / screen_h) * 1000.0)))
                    
                    if uuid_val not in self.window_uuid_map:
                        w_id = f"w{len(self.window_uuid_map) + 1}"
                        self.window_uuid_map[uuid_val] = w_id
                        self.window_id_map[w_id] = uuid_val
                    simple_uuid = self.window_uuid_map[uuid_val]
                    
                    windows_list.append({
                        "title": title,
                        "uuid": simple_uuid,
                        "minimized": is_minimized,
                        "active": is_active,
                        "on_current_desktop": on_current_desktop,
                        "geometry": {
                            "x": wx,
                            "y": wy,
                            "width": ww,
                            "height": wh
                        },
                        "normalized_bounds": {
                            "left_nx": left_nx,
                            "right_nx": right_nx,
                            "top_ny": top_ny,
                            "bottom_ny": bottom_ny,
                            "center_nx": center_nx,
                            "center_ny": center_ny
                        }
                    })
                except Exception as parse_e:
                    print(f"[Daemon] Warning: failed to parse window line '{line}': {parse_e}")
                    
        return windows_list

    def _get_operating_context_geometry(self) -> Optional[dict]:
        if not self.operating_context_uuid:
            return None
        wins = self._query_kwin_windows()
        for w in wins:
            real_uuid = self.window_id_map.get(w["uuid"])
            if real_uuid == self.operating_context_uuid:
                return w["geometry"]
        return None

    def _get_pruned_accessibility_tree(self) -> List[dict]:
        res = []
        try:
            import gi
            gi.require_version('Atspi', '2.0')
            from gi.repository import Atspi
            
            target_app_name = None
            if self.operating_context_uuid:
                wins = self._query_kwin_windows()
                for w in wins:
                    real_uuid = self.window_id_map.get(w["uuid"])
                    if real_uuid == self.operating_context_uuid:
                        target_app_name = w["title"]
                        break
            
            screen_w = self.portal.width
            screen_h = self.portal.height
            
            def recurse_elements(accessible, depth=0):
                if not accessible or depth > 6:
                    return
                try:
                    state_set = accessible.get_state_set()
                    if state_set and state_set.contains(Atspi.StateType.SHOWING):
                        role = accessible.get_role_name()
                        name = accessible.get_name()
                        
                        if role in ("push button", "text", "check box", "combo box", "toggle button", "radio button", "menu item", "link", "page tab"):
                            try:
                                bbox = accessible.get_extents(Atspi.CoordType.SCREEN)
                                left_nx = max(0, min(1000, int((bbox.x / screen_w) * 1000.0)))
                                right_nx = max(0, min(1000, int(((bbox.x + bbox.width) / screen_w) * 1000.0)))
                                top_ny = max(0, min(1000, int((bbox.y / screen_h) * 1000.0)))
                                bottom_ny = max(0, min(1000, int(((bbox.y + bbox.height) / screen_h) * 1000.0)))
                                center_nx = (left_nx + right_nx) // 2
                                center_ny = (top_ny + bottom_ny) // 2
                                
                                if self.operating_context_uuid:
                                    geom = self._get_operating_context_geometry()
                                    if geom:
                                        wx, wy, ww, wh = geom["x"], geom["y"], geom["width"], geom["height"]
                                        left_nx = max(0, min(1000, int(((bbox.x - wx) / ww) * 1000.0)))
                                        right_nx = max(0, min(1000, int(((bbox.x + bbox.width - wx) / ww) * 1000.0)))
                                        top_ny = max(0, min(1000, int(((bbox.y - wy) / wh) * 1000.0)))
                                        bottom_ny = max(0, min(1000, int(((bbox.y + bbox.height - wy) / wh) * 1000.0)))
                                        center_nx = (left_nx + right_nx) // 2
                                        center_ny = (top_ny + bottom_ny) // 2
                                
                                res.append({
                                    "role": role,
                                    "name": name if name else "",
                                    "bounds": {
                                        "left_nx": left_nx,
                                        "right_nx": right_nx,
                                        "top_ny": top_ny,
                                        "bottom_ny": bottom_ny,
                                        "center_nx": center_nx,
                                        "center_ny": center_ny
                                    }
                                })
                            except Exception:
                                pass
                except Exception:
                    pass
                
                try:
                    count = accessible.get_child_count()
                    for i in range(min(count, 50)):
                        child = accessible.get_child_at_index(i)
                        recurse_elements(child, depth + 1)
                except Exception:
                    pass

            desktop_count = Atspi.get_desktop_count()
            for d_idx in range(desktop_count):
                desktop = Atspi.get_desktop(d_idx)
                if not desktop:
                    continue
                app_count = desktop.get_child_count()
                for a_idx in range(app_count):
                    app = desktop.get_child_at_index(a_idx)
                    if not app:
                        continue
                    try:
                        app_name = app.get_name()
                    except Exception:
                        app_name = "Unknown"
                        
                    if target_app_name and target_app_name.lower() not in app_name.lower() and app_name.lower() not in target_app_name.lower():
                        continue
                        
                    recurse_elements(app)
        except Exception as e:
            print(f"[Daemon] Accessibility tree query failed: {e}")
        return res

    def _execute_screenshot_grid(self, max_width: int, rows: int, cols: int, preloaded_img: Optional[Image.Image] = None, save_path: Optional[str] = None) -> dict:
        """
        Capture a full-screen screenshot overlaid with a coordinate ruler grid.

        NOTE: The `rows`, `cols`, and `max_width` parameters are accepted for API
        compatibility but are not used. The grid is drawn at fixed intervals aligned
        to the 0–1000 normalized coordinate system (major ticks at 250/500/750).
        """
        try:
            if preloaded_img is not None:
                img = preloaded_img.copy()
            else:
                img = self._get_screenshot_image(window="full")
            orig_w, orig_h = img.size

            if hasattr(self, "portal") and self.portal:
                portal_w = self.portal.width if self.portal.width > 0 else orig_w
                portal_h = self.portal.height if self.portal.height > 0 else orig_h
                self.portal.move_mouse(portal_w / 2.0, portal_h / 2.0)

            scale_factor = getattr(self.portal, "scale_factor", 1.0)
            base_multiplier = 1.0 / scale_factor if scale_factor > 0 else 1.0

            # Apply display scale factor reduction AND an additional 50% reduction for token savings
            dpi_scale_multiplier = base_multiplier * 0.5

            new_w = max(1, int(orig_w * dpi_scale_multiplier))
            new_h = max(1, int(orig_h * dpi_scale_multiplier))
            img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

            img = img.convert("RGB")

            mono_path = _get_mono_font_path()
            try:
                font = (
                    ImageFont.truetype(mono_path, size=12)
                    if mono_path
                    else ImageFont.load_default()
                )
            except Exception:
                font = ImageFont.load_default()

            margin = 35
            final_w = new_w + margin
            final_h = new_h + margin

            final_img = Image.new("RGB", (final_w, final_h), (30, 30, 46))
            final_img.paste(img, (margin, margin))
            draw = ImageDraw.Draw(final_img)

            draw.text(
                (margin + new_w // 2, margin - 22),
                "X Axis",
                fill=(243, 139, 168),
                font=font,
                anchor="mm",
            )
            draw.text(
                (margin - 22, margin + new_h // 2),
                "Y",
                fill=(243, 139, 168),
                font=font,
                anchor="mm",
            )

            # Draw X-axis ruler (Top)
            for nx in range(0, 1001, 10):
                px = margin + int((nx / 1000.0) * new_w)
                if nx % 50 == 0:
                    draw.line(
                        [(px, margin - 8), (px, margin)], fill=(205, 214, 244), width=2
                    )
                    if nx % 100 == 0 or nx in (250, 500, 750):
                        label = str(nx)
                        draw.text(
                            (px, margin - 10),
                            label,
                            fill=(205, 214, 244),
                            font=font,
                            anchor="mb",
                        )
                else:
                    draw.line(
                        [(px, margin - 4), (px, margin)], fill=(166, 173, 200), width=1
                    )

                if nx in (250, 500, 750):
                    draw.line(
                        [(px, margin), (px, margin + new_h)],
                        fill=(166, 173, 200),
                        width=1,
                    )

            # Draw Y-axis ruler (Left)
            for ny in range(0, 1001, 10):
                py = margin + int((ny / 1000.0) * new_h)
                if ny % 50 == 0:
                    draw.line(
                        [(margin - 8, py), (margin, py)], fill=(205, 214, 244), width=2
                    )
                    if ny % 100 == 0 or ny in (250, 500, 750):
                        label = str(ny)
                        draw.text(
                            (margin - 10, py),
                            label,
                            fill=(205, 214, 244),
                            font=font,
                            anchor="rm",
                        )
                else:
                    draw.line(
                        [(margin - 4, py), (margin, py)], fill=(166, 173, 200), width=1
                    )

                if ny in (250, 500, 750):
                    draw.line(
                        [(margin, py), (margin + new_w, py)],
                        fill=(166, 173, 200),
                        width=1,
                    )

            if save_path:
                if self._save_pil_to_file(final_img, save_path):
                    return {"status": "success", "image": save_path}

            buffered = io.BytesIO()
            final_img.convert("RGB").save(buffered, format="JPEG", quality=95)
            img_data = base64.b64encode(buffered.getvalue()).decode("utf-8")
            return {"status": "success", "image": img_data}
        except FileNotFoundError:
            msg = "Screenshot capture failed: 'gst-launch-1.0' binary not found. Please install GStreamer."
            print(f"[Screenshot] Error: {msg}")
            return {"status": "error", "message": msg}
        except Exception as e:
            return {"status": "error", "message": f"Grid creation failed: {e}"}

    def _execute_screenshot_region(
        self,
        x: int,
        y: int,
        w: int,
        h: int,
        draw_target: Optional[Tuple[int, int]] = None,
        draw_target_label: str = "you just clicked here",
        draw_drag: Optional[List[Tuple[int, int]]] = None,
        return_pil: bool = False,
        draw_cartesian: bool = True,
        draw_cartesian_overlay: bool = False,
        preloaded_img: Optional[Image.Image] = None,
        zoom: str = "broad",
        save_path: Optional[str] = None,
    ) -> dict:
        try:
            if preloaded_img is not None:
                img = preloaded_img.copy()
            else:
                img = self._get_screenshot_image(window="full")
            orig_w, orig_h = img.size

            if hasattr(self, "portal") and self.portal:
                self.portal.move_mouse(x + w / 2.0, y + h / 2.0)


            portal_w = self.portal.width if self.portal.width > 0 else orig_w
            portal_h = self.portal.height if self.portal.height > 0 else orig_h
            screen_w = max(1.0, float(portal_w))
            screen_h = max(1.0, float(portal_h))
            scale_x_img = float(orig_w) / portal_w
            scale_y_img = float(orig_h) / portal_h
            rx1 = max(0, min(orig_w, int(x * scale_x_img)))
            ry1 = max(0, min(orig_h, int(y * scale_y_img)))
            rx2 = max(0, min(orig_w, int((x + w) * scale_x_img)))
            ry2 = max(0, min(orig_h, int((y + h) * scale_y_img)))

            if rx2 <= rx1 or ry2 <= ry1:
                return {"status": "error", "message": "Invalid crop bounds"}

            cropped_img = img.crop((rx1, ry1, rx2, ry2))
            crop_w = rx2 - rx1
            crop_h = ry2 - ry1

            # Rescale with nearest neighbor to minimum 400px if below
            scale_x = 1.0
            scale_y = 1.0
            min_dim = min(crop_w, crop_h)
            if min_dim > 0 and min_dim < 400:
                scale = 400.0 / min_dim
                crop_w_new = int(round(crop_w * scale))
                crop_h_new = int(round(crop_h * scale))
                cropped_img = cropped_img.resize(
                    (crop_w_new, crop_h_new), Image.Resampling.NEAREST
                )
                scale_x = float(crop_w_new) / crop_w
                scale_y = float(crop_h_new) / crop_h
                crop_w = crop_w_new
                crop_h = crop_h_new

            cropped_img = cropped_img.convert("RGBA")
            overlay = Image.new("RGBA", cropped_img.size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)

            margin = 35 if draw_cartesian else 0

            if draw_cartesian or draw_cartesian_overlay:
                mono_path = _get_mono_font_path()
                try:
                    crop_font = (
                        ImageFont.truetype(mono_path, size=10)
                        if mono_path
                        else ImageFont.load_default()
                    )
                except Exception:
                    crop_font = ImageFont.load_default()

                geom = self._get_operating_context_geometry() if self.operating_context_uuid else None
                if geom:
                    wx, wy, ww, wh = float(geom["x"]), float(geom["y"]), max(1.0, float(geom["width"])), max(1.0, float(geom["height"]))
                    abs_nx_start = ((x - wx) / ww) * 1000.0
                    abs_ny_start = ((y - wy) / wh) * 1000.0
                    abs_nx_end = (((x + w) - wx) / ww) * 1000.0
                    abs_ny_end = (((y + h) - wy) / wh) * 1000.0
                else:
                    screen_w = max(1.0, float(self.portal.width))
                    screen_h = max(1.0, float(self.portal.height))
                    abs_nx_start = (x / screen_w) * 1000.0
                    abs_ny_start = (y / screen_h) * 1000.0
                    abs_nx_end = ((x + w) / screen_w) * 1000.0
                    abs_ny_end = ((y + h) / screen_h) * 1000.0

                span_x = (abs_nx_end - abs_nx_start) if abs_nx_end != abs_nx_start else 1.0
                span_y = (abs_ny_end - abs_ny_start) if abs_ny_end != abs_ny_start else 1.0

                self.last_zoom_bbox = (abs_nx_start, abs_ny_start, abs_nx_end, abs_ny_end)

                final_w = crop_w + margin
                final_h = crop_h + margin
                if draw_cartesian:
                    final_img = Image.new("RGBA", (final_w, final_h), (30, 30, 46, 255))
                    final_img.paste(cropped_img, (margin, margin))
                    overlay = Image.new("RGBA", (final_w, final_h), (0, 0, 0, 0))
                    draw = ImageDraw.Draw(overlay)
                    cropped_img = final_img
                else:
                    final_img = cropped_img
                    overlay = Image.new("RGBA", (final_w, final_h), (0, 0, 0, 0))
                    draw = ImageDraw.Draw(overlay)

                if draw_cartesian:
                    draw.text(
                        (margin + crop_w // 2, margin - 22),
                        "X Axis",
                        fill=(243, 139, 168, 255),
                        font=crop_font,
                        anchor="mm",
                    )
                    draw.text(
                        (margin - 22, margin + crop_h // 2),
                        "Y",
                        fill=(243, 139, 168, 255),
                        font=crop_font,
                        anchor="mm",
                    )

                    # Draw standard minor ticks every 10 coordinate units
                    start_x_tick = int(abs_nx_start / 10.0) * 10
                    start_y_tick = int(abs_ny_start / 10.0) * 10

                    nx = start_x_tick
                    while nx <= abs_nx_end:
                        if nx >= abs_nx_start:
                            px = margin + int(
                                ((nx - abs_nx_start) / span_x) * crop_w
                            )
                            if nx % 10 == 0:
                                draw.line(
                                    [(px, margin - 4), (px, margin)],
                                    fill=(166, 173, 200, 255),
                                    width=1,
                                )
                        nx += 10

                    ny = start_y_tick
                    while ny <= abs_ny_end:
                        if ny >= abs_ny_start:
                            py = margin + int(
                                ((ny - abs_ny_start) / span_y) * crop_h
                            )
                            if ny % 10 == 0:
                                draw.line(
                                    [(margin - 4, py), (margin, py)],
                                    fill=(166, 173, 200, 255),
                                    width=1,
                                )
                        ny += 10

                if draw_cartesian_overlay:
                    # Choose grid step size dynamically based on span
                    if span_x <= 50:
                        step = 5
                    elif span_x <= 150:
                        step = 10
                    elif span_x <= 350:
                        step = 20
                    elif span_x <= 700:
                        step = 50
                    else:
                        step = 100

                    grid_color = (137, 180, 250, 40)   # Soft lavender/blue, low opacity
                    badge_fill = (30, 30, 46, 180)      # Translucent dark badge
                    text_color = (205, 214, 244, 255)  # High-contrast light text

                    # Vertical grid lines & X coordinate labels
                    start_x_tick = int(math.ceil(abs_nx_start / step)) * step
                    nx = start_x_tick
                    while nx <= abs_nx_end:
                        if nx >= abs_nx_start:
                            px = margin + int(((nx - abs_nx_start) / span_x) * crop_w)
                            draw.line([(px, margin), (px, margin + crop_h)], fill=grid_color, width=1)
                            
                            # Label near top edge
                            label = f"{int(nx)}"
                            try:
                                text_bbox = draw.textbbox((px, margin + 8), label, font=crop_font, anchor="mm")
                                bg_bbox = (text_bbox[0] - 2, text_bbox[1] - 1, text_bbox[2] + 2, text_bbox[3] + 1)
                                draw.rectangle(bg_bbox, fill=badge_fill)
                                draw.text((px, margin + 8), label, fill=text_color, font=crop_font, anchor="mm")
                            except Exception:
                                pass
                        nx += step

                    # Horizontal grid lines & Y coordinate labels
                    start_y_tick = int(math.ceil(abs_ny_start / step)) * step
                    ny = start_y_tick
                    while ny <= abs_ny_end:
                        if ny >= abs_ny_start:
                            py = margin + int(((ny - abs_ny_start) / span_y) * crop_h)
                            draw.line([(margin, py), (margin + crop_w, py)], fill=grid_color, width=1)
                            
                            # Label near left edge
                            label = f"{int(ny)}"
                            try:
                                text_bbox = draw.textbbox((margin + 16, py), label, font=crop_font, anchor="mm")
                                bg_bbox = (text_bbox[0] - 2, text_bbox[1] - 1, text_bbox[2] + 2, text_bbox[3] + 1)
                                draw.rectangle(bg_bbox, fill=badge_fill)
                                draw.text((margin + 16, py), label, fill=text_color, font=crop_font, anchor="mm")
                            except Exception:
                                pass
                        ny += step

            if draw_target:
                tx_log, ty_log = draw_target
                cx_rel = int((tx_log * scale_x_img - rx1) * scale_x) + margin
                cy_rel = int((ty_log * scale_y_img - ry1) * scale_y) + margin
                # Determine normalized coordinate labels
                geom = self._get_operating_context_geometry() if self.operating_context_uuid else None
                if geom:
                    wx, wy, ww, wh = float(geom["x"]), float(geom["y"]), max(1.0, float(geom["width"])), max(1.0, float(geom["height"]))
                    nx_clicked = int(round(((tx_log - wx) / ww) * 1000.0))
                    ny_clicked = int(round(((ty_log - wy) / wh) * 1000.0))
                else:
                    nx_clicked = int(round((tx_log / screen_w) * 1000.0))
                    ny_clicked = int(round((ty_log / screen_h) * 1000.0))
                
                color = (243, 139, 168, 255)  # Pink/Red indicator color
                
                # 1. Draw the Point: small solid circle
                draw.ellipse(
                    [cx_rel - 4, cy_rel - 4, cx_rel + 4, cy_rel + 4],
                    fill=color
                )
                
                # 2. Draw a concentric outer ring to make the point extremely noticeable
                draw.ellipse(
                    [cx_rel - 10, cy_rel - 10, cx_rel + 10, cy_rel + 10],
                    outline=color,
                    width=2
                )
                
                # 3. Draw a tiny crosshair lines passing through the ring (leaving center clear)
                draw.line([(cx_rel - 16, cy_rel), (cx_rel - 10, cy_rel)], fill=color, width=2)
                draw.line([(cx_rel + 10, cy_rel), (cx_rel + 16, cy_rel)], fill=color, width=2)
                draw.line([(cx_rel, cy_rel - 16), (cx_rel, cy_rel - 10)], fill=color, width=2)
                draw.line([(cx_rel, cy_rel + 10), (cx_rel, cy_rel + 16)], fill=color, width=2)

                # 4. Prepare label text
                # We show the coordinate and the action description, e.g. "clicked (nx, ny)"
                if "click" in draw_target_label or "here" in draw_target_label:
                    action_text = "clicked"
                elif "moved" in draw_target_label:
                    action_text = "moved"
                else:
                    action_text = draw_target_label
                
                text_str = f"{action_text}: ({nx_clicked}, {ny_clicked})"

                try:
                    text_font = (
                        ImageFont.truetype(mono_path, size=10)
                        if mono_path
                        else ImageFont.load_default()
                    )
                except Exception:
                    text_font = ImageFont.load_default()

                try:
                    text_bbox = text_font.getbbox(text_str)
                    text_w = text_bbox[2] - text_bbox[0]
                    text_h = text_bbox[3] - text_bbox[1]
                except Exception:
                    text_w = len(text_str) * 6
                    text_h = 10

                badge_w = text_w + 10
                badge_h = text_h + 6

                # Position the badge above the point, or below it if close to the top boundary
                tx = cx_rel
                ty = cy_rel - 22
                if ty - badge_h // 2 < margin:
                    # Draw below instead
                    ty = cy_rel + 22

                # Clamp badge position safely within the crop boundaries
                tx = max(
                    badge_w // 2 + 5 + margin,
                    min(crop_w + margin - badge_w // 2 - 5, tx),
                )
                ty = max(
                    badge_h // 2 + 5 + margin,
                    min(crop_h + margin - badge_h // 2 - 5, ty),
                )

                bx1 = tx - badge_w // 2
                by1 = ty - badge_h // 2
                bx2 = tx + badge_w // 2
                by2 = ty + badge_h // 2

                # Draw background badge and coordinate label text
                draw.rounded_rectangle(
                    [bx1, by1, bx2, by2],
                    radius=3,
                    fill=(30, 30, 46, 220),
                    outline=color,
                    width=1,
                )
                draw.text(
                    (tx, ty),
                    text_str,
                    fill=color,
                    font=text_font,
                    anchor="mm",
                )

            if draw_drag:
                pts = list(draw_drag)
                if len(pts) > 0:
                    rel_pts = [
                        (
                            int((p[0] * scale_x_img - rx1) * scale_x) + margin,
                            int((p[1] * scale_y_img - ry1) * scale_y) + margin,
                        )
                        for p in pts
                    ]
                    x1_rel, y1_rel = rel_pts[0]
                    # Start point marker
                    draw.ellipse(
                        [x1_rel - 8, y1_rel - 8, x1_rel + 8, y1_rel + 8],
                        outline=(166, 227, 161, 255),
                        width=2,
                    )
                    draw.ellipse(
                        [x1_rel - 3, y1_rel - 3, x1_rel + 3, y1_rel + 3],
                        fill=(166, 227, 161, 255),
                    )

                    if len(rel_pts) > 1:
                        # Draw connecting lines
                        draw.line(rel_pts, fill=(137, 180, 250, 255), width=3)
                        # End point marker (diamond)
                        x2_rel, y2_rel = rel_pts[-1]
                        draw.polygon(
                            [
                                (x2_rel, y2_rel - 8),
                                (x2_rel + 8, y2_rel),
                                (x2_rel, y2_rel + 8),
                                (x2_rel - 8, y2_rel),
                            ],
                            fill=(137, 180, 250, 255),
                        )

            if cropped_img.mode != "RGBA":
                cropped_img = cropped_img.convert("RGBA")
            cropped_img = Image.alpha_composite(cropped_img, overlay).convert("RGB")

            if return_pil:
                return {"status": "success", "pil_image": cropped_img}

            if save_path:
                if self._save_pil_to_file(cropped_img, save_path):
                    return {"status": "success", "image": save_path}

            buffered = io.BytesIO()
            cropped_img.convert("RGB").save(buffered, format="JPEG", quality=95)
            img_data = base64.b64encode(buffered.getvalue()).decode("utf-8")
            return {"status": "success", "image": img_data}
        except FileNotFoundError:
            msg = "Screenshot capture failed: 'gst-launch-1.0' binary not found. Please install GStreamer."
            print(f"[Screenshot] Error: {msg}")
            return {"status": "error", "message": msg}
        except Exception as e:
            return {"status": "error", "message": f"Region capture failed: {e}"}

    def _get_confirmation_crop(
        self,
        params,
        x=None,
        y=None,
        path=None,
        wait_time=0.15,
        return_pil=False,
        draw_target_override=True,
        draw_target_label="you just clicked here",
        draw_grid=True,
        preloaded_img=None,
        zoom="broad",
    ):
        if wait_time > 0:
            time.sleep(wait_time)  # Wait for UI rendering/state update

        draw_target = None
        draw_drag = None

        if draw_target_override:
            if path is not None and len(path) > 0:
                draw_drag = path
            elif x is not None and y is not None:
                draw_target = (x, y)

        screen_w = self.portal.width
        screen_h = self.portal.height

        if path is not None and len(path) > 0:
            # Drag bounding box with padding enclosing all points in the path
            padding = 50
            min_crop = 400  # Minimum crop size so grid labels are never too dense
            xs = [p[0] for p in path]
            ys = [p[1] for p in path]
            x_min = min(xs) - padding
            y_min = min(ys) - padding
            x_max = max(xs) + padding
            y_max = max(ys) + padding
            # Expand to minimum size, centered on the bounding box
            cx_center = (x_min + x_max) / 2
            cy_center = (y_min + y_max) / 2
            cw_raw = max(min_crop, x_max - x_min)
            ch_raw = max(min_crop, y_max - y_min)
            x_min = cx_center - cw_raw / 2
            y_min = cy_center - ch_raw / 2
            x_max = cx_center + cw_raw / 2
            y_max = cy_center + ch_raw / 2
            geom = self._get_operating_context_geometry() if self.operating_context_uuid else None
            if geom:
                wx, wy, ww, wh = float(geom["x"]), float(geom["y"]), float(geom["width"]), float(geom["height"])
                x_min = max(wx, min(wx + ww, x_min))
                x_max = max(wx, min(wx + ww, x_max))
                y_min = max(wy, min(wy + wh, y_min))
                y_max = max(wy, min(wy + wh, y_max))
            else:
                x_min = max(0.0, min(float(screen_w), x_min))
                x_max = max(0.0, min(float(screen_w), x_max))
                y_min = max(0.0, min(float(screen_h), y_min))
                y_max = max(0.0, min(float(screen_h), y_max))
            cx, cy, cw, ch = (
                int(x_min),
                int(y_min),
                int(x_max - x_min),
                int(y_max - y_min),
            )

            res = self._execute_screenshot_region(
                cx,
                cy,
                cw,
                ch,
                draw_target=draw_target,
                draw_target_label=draw_target_label,
                draw_drag=draw_drag,
                return_pil=return_pil,
                draw_cartesian=False,
                draw_cartesian_overlay=True,
                preloaded_img=preloaded_img,
                zoom=zoom,
            )
            if res.get("status") == "success":
                return res.get("pil_image") if return_pil else res.get("image")
        elif x is not None and y is not None:
            # Click region based on zoom level
            if zoom == "precise":
                box_size = int(0.10 * screen_w)
            elif zoom == "tight":
                box_size = int(0.20 * screen_w)
            else:
                box_size = int(0.33 * screen_w)

            geom = self._get_operating_context_geometry() if self.operating_context_uuid else None
            if geom:
                wx, wy, ww, wh = int(geom["x"]), int(geom["y"]), int(geom["width"]), int(geom["height"])
                cx = max(wx, min(wx + ww, int(x - box_size // 2)))
                cy = max(wy, min(wy + wh, int(y - box_size // 2)))
                cw = max(0, min(wx + ww - cx, box_size))
                ch = max(0, min(wy + wh - cy, box_size))
            else:
                cx = max(0, min(screen_w, int(x - box_size // 2)))
                cy = max(0, min(screen_h, int(y - box_size // 2)))
                cw = max(0, min(screen_w - cx, box_size))
                ch = max(0, min(screen_h - cy, box_size))

            if cw <= 0 or ch <= 0:
                cx = max(0, min(screen_w, int(x - box_size // 2)))
                cy = max(0, min(screen_h, int(y - box_size // 2)))
                cw = max(0, min(screen_w - cx, box_size))
                ch = max(0, min(screen_h - cy, box_size))

            res = self._execute_screenshot_region(
                cx,
                cy,
                cw,
                ch,
                draw_target=draw_target,
                draw_target_label=draw_target_label,
                draw_drag=draw_drag,
                return_pil=return_pil,
                draw_cartesian=False,
                draw_cartesian_overlay=True,
                preloaded_img=preloaded_img,
                zoom=zoom,
            )
            if res.get("status") == "success":
                return res.get("pil_image") if return_pil else res.get("image")

        # Fallback to full screenshot
        res = self._execute_screenshot(
            "full",
            draw_target=draw_target,
            draw_drag=draw_drag,
            preloaded_img=preloaded_img,
        )
        if res.get("status") == "success":
            img_data = res.get("image")
            if return_pil and img_data:
                return Image.open(io.BytesIO(base64.b64decode(img_data)))
            return img_data

        return None

    def _save_pil_to_file(self, img: Image.Image, filepath: str) -> bool:
        """Save a PIL image to a specific filepath on disk."""
        try:
            os.makedirs(os.path.dirname(filepath), exist_ok=True)
            img.convert("RGB").save(filepath, format="JPEG", quality=85)
            return True
        except Exception as e:
            print(f"[DesktopDriver] Error saving image directly to {filepath}: {e}")
            return False

    def _pil_to_b64(self, img: Optional[Image.Image]) -> Optional[str]:
        """Encode a PIL image to a base64 JPEG string."""
        if img is None:
            return None
        buffered = io.BytesIO()
        img.convert("RGB").save(buffered, format="JPEG", quality=85)
        return base64.b64encode(buffered.getvalue()).decode("utf-8")

    def _encode_confirmation_pair(
        self, img_before: Optional[Image.Image], img_after: Optional[Image.Image], save_paths: Optional[List[str]] = None
    ) -> List[str]:
        """Return a list of confirmation paths or base64 strings [before, after]."""
        result = []
        imgs = [img_before, img_after]
        for i, img in enumerate(imgs):
            if img is None:
                continue
            if save_paths and i < len(save_paths) and save_paths[i]:
                if self._save_pil_to_file(img, save_paths[i]):
                    result.append(save_paths[i])
                    continue
            b = self._pil_to_b64(img)
            if b:
                result.append(b)
        return result

    def _get_full_grid_screenshot(self, preloaded_img: Optional[Image.Image] = None) -> Optional[Image.Image]:
        """Capture and return a PIL Image of a full desktop screenshot with a 10x10 grid."""
        res = self._execute_screenshot_grid(
            max_width=1024, rows=10, cols=10, preloaded_img=preloaded_img
        )
        if res.get("status") == "success":
            img = Image.open(io.BytesIO(base64.b64decode(res.get("image"))))
            if hasattr(self, 'last_zoom_bbox') and self.last_zoom_bbox is not None:
                abs_nx_start, abs_ny_start, abs_nx_end, abs_ny_end = self.last_zoom_bbox
                draw = ImageDraw.Draw(img)
                img_w, img_h = img.size
                x1 = (abs_nx_start / 1000.0) * img_w
                y1 = (abs_ny_start / 1000.0) * img_h
                x2 = (abs_nx_end / 1000.0) * img_w
                y2 = (abs_ny_end / 1000.0) * img_h
                draw.rectangle([x1, y1, x2, y2], outline=(243, 139, 168, 255), width=3)
                
                # Draw label
                try:
                    mono_path = _get_mono_font_path()
                    font = ImageFont.truetype(mono_path, size=12) if mono_path else ImageFont.load_default()
                except Exception:
                    font = ImageFont.load_default()
                
                label = "ZOOM AREA"
                bbox = draw.textbbox((x1, max(0, y1 - 15)), label, font=font)
                draw.rectangle(bbox, fill=(30, 30, 46, 255))
                draw.text((x1, max(0, y1 - 15)), label, fill=(243, 139, 168, 255), font=font)
                
            return img
        return None

    def _encode_confirmation_triple(
        self, img_before: Optional[Image.Image], img_after: Optional[Image.Image], img_full: Optional[Image.Image], save_paths: Optional[List[str]] = None
    ) -> List[str]:
        """Return a list of confirmation paths or base64 strings [before, after, full]."""
        result = []
        imgs = [img_before, img_after, img_full]
        for i, img in enumerate(imgs):
            if img is None:
                result.append("")
                continue
            if save_paths and i < len(save_paths) and save_paths[i]:
                if self._save_pil_to_file(img, save_paths[i]):
                    result.append(save_paths[i])
                    continue
            result.append(self._pil_to_b64(img) or "")
        return result

    def execute_command_impl(self, method, params):
        try:
            if method == "click":
                if "nx" in params and "ny" in params:
                    x, y = self.resolve_normalized_point(params, "nx", "ny")
                else:
                    x, y = None, None
                button = int(params.get("button", 1))
                clicks = int(params.get("clicks", 1))
                zoom = str(params.get("zoom", "broad")).lower()
                modifiers = params.get("modifiers")
                res = self.portal.click(x, y, button, clicks, modifiers=modifiers)
                time.sleep(0.5)
                img_raw_after = self._capture_raw_screenshot() if res else None
                crop_x = x if x is not None else (self.portal.current_x if self.portal.current_x is not None else self.portal.width / 2.0)
                crop_y = y if y is not None else (self.portal.current_y if self.portal.current_y is not None else self.portal.height / 2.0)
                img_after = (
                    self._get_confirmation_crop(
                        params,
                        crop_x,
                        crop_y,
                        wait_time=0.0,
                        return_pil=True,
                        draw_target_override=True,
                        draw_target_label="you just clicked here",
                        draw_grid=True,
                        preloaded_img=img_raw_after,
                        zoom=zoom,
                    )
                    if res
                    else None
                )
                img_full = None
                return {
                    "status": "success",
                    "result": res,
                    "images": self._encode_confirmation_pair(
                        img_after, img_full, save_paths=params.get("save_paths") if params else None
                    ),
                }

            elif method in ("move", "move_mouse"):
                x, y = self.resolve_normalized_point(params, "nx", "ny")
                zoom = str(params.get("zoom", "broad")).lower()
                res = self.portal.move_mouse(x, y)
                time.sleep(0.15)
                img_raw_after = self._capture_raw_screenshot() if res else None
                img_after = (
                    self._get_confirmation_crop(
                        params,
                        x,
                        y,
                        wait_time=0.0,
                        return_pil=True,
                        draw_target_override=True,
                        draw_target_label="mouse moved here",
                        draw_grid=True,
                        preloaded_img=img_raw_after,
                        zoom=zoom,
                    )
                    if res
                    else None
                )
                img_full = None
                return {
                    "status": "success",
                    "result": res,
                    "images": self._encode_confirmation_pair(
                        img_after, img_full, save_paths=params.get("save_paths") if params else None
                    ),
                }

            elif method == "drag":
                raw_path = params.get("path", [])
                screen_w = self.portal.width
                screen_h = self.portal.height
                resolved_path = []

                if not raw_path and "dx" in params and "dy" in params:
                    if "nx" in params and "ny" in params:
                        start_x, start_y = self.resolve_normalized_point(params, "nx", "ny")
                    else:
                        start_x = self.portal.current_x if self.portal.current_x is not None else (screen_w / 2.0)
                        start_y = self.portal.current_y if self.portal.current_y is not None else (screen_h / 2.0)

                    try:
                        ndx = float(params["dx"])
                        ndy = float(params["dy"])
                    except ValueError:
                        return {
                            "status": "error",
                            "message": "Destination coordinates dx and dy must be numbers",
                        }
                    if not (0 <= ndx <= 1000 and 0 <= ndy <= 1000):
                        return {
                            "status": "error",
                            "message": "Destination coordinates dx and dy must be between 0 and 1000",
                        }
                    dest_x = (ndx / 1000.0) * screen_w
                    dest_y = (ndy / 1000.0) * screen_h
                    resolved_path = [(start_x, start_y), (dest_x, dest_y)]
                else:
                    if not isinstance(raw_path, list) or len(raw_path) < 2:
                        return {
                            "status": "error",
                            "message": "Parameter 'path' must be a list of at least 2 points, or 'dx'/'dy' must be provided",
                        }

                    # Resolve each point in the path to screen coordinates
                    for pt in raw_path:
                        if not isinstance(pt, dict) or "nx" not in pt or "ny" not in pt:
                            return {
                                "status": "error",
                                "message": "Each point in 'path' must be a dict containing 'nx' and 'ny'",
                            }
                        try:
                            nx = float(pt["nx"])
                            ny = float(pt["ny"])
                        except ValueError:
                            return {
                                "status": "error",
                                "message": "Point coordinates must be numbers",
                            }

                        if not (0 <= nx <= 1000 and 0 <= ny <= 1000):
                            return {
                                "status": "error",
                                "message": "Coordinates must be between 0 and 1000",
                            }

                        x_val = (nx / 1000.0) * screen_w
                        y_val = (ny / 1000.0) * screen_h
                        resolved_path.append((x_val, y_val))

                button = int(params.get("button", 1))
                interpolation = str(params.get("interpolation", "linear"))
                zoom = str(params.get("zoom", "broad")).lower()
                modifiers = params.get("modifiers")

                res = self.portal.drag(resolved_path, button, interpolation, modifiers=modifiers)
                time.sleep(0.5)
                img_raw_after = self._capture_raw_screenshot() if res else None
                img_after = (
                    self._get_confirmation_crop(
                        params,
                        path=resolved_path,
                        wait_time=0.0,
                        return_pil=True,
                        draw_target_override=False,
                        draw_grid=True,
                        preloaded_img=img_raw_after,
                        zoom=zoom,
                    )
                    if res
                    else None
                )
                img_full = None
                return {
                    "status": "success",
                    "result": res,
                    "images": self._encode_confirmation_pair(
                        img_after, img_full, save_paths=params.get("save_paths") if params else None
                    ),
                }

            elif method == "fill_text":
                if "nx" in params and "ny" in params:
                    x, y = self.resolve_normalized_point(params, "nx", "ny")
                else:
                    x, y = None, None
                zoom = str(params.get("zoom", "broad")).lower()

                # Emulate Left Click at (x, y) or current pointer position
                click_res = self.portal.click(x, y, 1)
                if not click_res:
                    return {
                        "status": "error",
                        "message": "Failed to click at coordinate",
                    }

                time.sleep(0.100)

                clear_first = bool(params.get("clear_first", True))
                if clear_first:
                    # Emulate ctrl+a
                    if not self.portal.press_key("ctrl+a"):
                        return {"status": "error", "message": "Failed to press ctrl+a"}
                    # Emulate delete key
                    if not self.portal.press_key("delete"):
                        return {"status": "error", "message": "Failed to press delete"}
                    time.sleep(0.050)

                text = str(params.get("text", ""))
                type_res = self.portal.input_text(text)
                if not type_res:
                    return {"status": "error", "message": "Failed to input text"}

                time.sleep(0.5)
                img_raw_after = self._capture_raw_screenshot()
                crop_x = x if x is not None else (self.portal.current_x if self.portal.current_x is not None else self.portal.width / 2.0)
                crop_y = y if y is not None else (self.portal.current_y if self.portal.current_y is not None else self.portal.height / 2.0)
                img_after = self._get_confirmation_crop(
                    params,
                    crop_x,
                    crop_y,
                    wait_time=0.0,
                    return_pil=True,
                    draw_target_override=False,
                    draw_grid=True,
                    preloaded_img=img_raw_after,
                    zoom=zoom,
                )
                img_full = None
                return {
                    "status": "success",
                    "result": True,
                    "images": self._encode_confirmation_pair(
                        img_after, img_full, save_paths=params.get("save_paths") if params else None
                    ),
                }

            elif method == "input_text":
                text = str(params.get("text", ""))
                zoom = str(params.get("zoom", "broad")).lower()
                res = self.portal.input_text(text)
                time.sleep(0.5)
                img_raw_after = self._capture_raw_screenshot() if res else None
                img_after = (
                    self._get_confirmation_crop(
                        params,
                        wait_time=0.0,
                        return_pil=True,
                        draw_target_override=False,
                        draw_grid=True,
                        preloaded_img=img_raw_after,
                        zoom=zoom,
                    )
                    if res
                    else None
                )
                img_full = None
                return {
                    "status": "success",
                    "result": res,
                    "images": self._encode_confirmation_pair(
                        img_after, img_full, save_paths=params.get("save_paths") if params else None
                    ),
                }

            elif method == "press_key":
                key = str(params.get("key", ""))
                zoom = str(params.get("zoom", "broad")).lower()
                res = self.portal.press_key(key)
                time.sleep(0.5)
                img_raw_after = self._capture_raw_screenshot() if res else None
                img_after = (
                    self._get_confirmation_crop(
                        params,
                        wait_time=0.0,
                        return_pil=True,
                        draw_target_override=False,
                        draw_grid=True,
                        preloaded_img=img_raw_after,
                        zoom=zoom,
                    )
                    if res
                    else None
                )
                img_full = None
                return {
                    "status": "success",
                    "result": res,
                    "images": self._encode_confirmation_pair(
                        img_after, img_full, save_paths=params.get("save_paths") if params else None
                    ),
                }

            elif method == "get_desktop_state":
                geom = None
                if self.operating_context_uuid:
                    geom = self._get_operating_context_geometry()
                    if not geom:
                        self.operating_context_uuid = None
                        print("[Daemon] Active operating context lost. Reverted to global mode.")

                windows_list = self._query_kwin_windows()
                img = self._get_screenshot_image(window="full")

                try:
                    draw = ImageDraw.Draw(img)
                    screen_w_tmp = max(1.0, float(self.portal.width if self.portal.width > 0 else img.width))
                    screen_h_tmp = max(1.0, float(self.portal.height if self.portal.height > 0 else img.height))
                    scale_x = img.width / screen_w_tmp
                    scale_y = img.height / screen_h_tmp

                    mono_path = _get_mono_font_path()
                    try:
                        font = ImageFont.truetype(mono_path, size=24) if mono_path else ImageFont.load_default()
                    except Exception:
                        font = ImageFont.load_default()

                    for win in windows_list:
                        if win.get("minimized") or not win.get("on_current_desktop"):
                            continue
                        if self.operating_context_uuid and win["uuid"] != self.window_uuid_map.get(self.operating_context_uuid, ""):
                            continue

                        geom_win = win.get("geometry")
                        if not geom_win:
                            continue

                        wx = geom_win["x"]
                        wy = geom_win["y"]
                        px = int(wx * scale_x) + 12
                        py = int(wy * scale_y) + 12
                        label_text = f"ID: {win['uuid']}"
                        
                        try:
                            bbox = draw.textbbox((px, py), label_text, font=font)
                            bg_bbox = (bbox[0] - 6, bbox[1] - 4, bbox[2] + 6, bbox[3] + 4)
                            draw.rectangle(bg_bbox, fill=(30, 30, 46))
                            draw.text((px, py), label_text, fill=(166, 227, 161), font=font)
                        except Exception:
                            draw.text((px, py), label_text, fill=(166, 227, 161))
                except Exception as e:
                    print(f"[Daemon] Failed to draw window badges: {e}")

                if self.operating_context_uuid and geom:
                    screen_w = self.portal.width
                    screen_h = self.portal.height
                    img_w, img_h = img.size

                    wx = geom["x"]
                    wy = geom["y"]
                    ww = geom["width"]
                    wh = geom["height"]

                    if hasattr(self, "portal") and self.portal:
                        self.portal.move_mouse(wx + ww / 2.0, wy + wh / 2.0)

                    x1 = int((wx / screen_w) * img_w)
                    y1 = int((wy / screen_h) * img_h)
                    x2 = int(((wx + ww) / screen_w) * img_w)
                    y2 = int(((wy + wh) / screen_h) * img_h)

                    x1 = max(0, min(img_w, x1))
                    y1 = max(0, min(img_h, y1))
                    x2 = max(0, min(img_w, x2))
                    y2 = max(0, min(img_h, y2))

                    if x2 > x1 and y2 > y1:
                        img = img.crop((x1, y1, x2, y2))
                else:
                    if hasattr(self, "portal") and self.portal:
                        screen_w = self.portal.width
                        screen_h = self.portal.height
                        self.portal.move_mouse(screen_w / 2.0, screen_h / 2.0)

                scale_factor = getattr(self.portal, "scale_factor", 1.0)
                if scale_factor > 0:
                    dpi_scale_multiplier = 1.0 / scale_factor
                else:
                    dpi_scale_multiplier = 1.0
                total_scale = dpi_scale_multiplier * 0.5
                
                orig_w, orig_h = img.size
                new_w = max(1, int(orig_w * total_scale))
                new_h = max(1, int(orig_h * total_scale))
                img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

                save_path = params.get("save_path") if params else None
                img_response = ""
                if save_path:
                    if self._save_pil_to_file(img, save_path):
                        img_response = save_path
                else:
                    img_response = self._pil_to_b64(img)

                include_tree = bool(params.get("include_tree", True))
                accessibility_tree = []
                if include_tree:
                    accessibility_tree = self._get_pruned_accessibility_tree()

                simple_context_uuid = ""
                if self.operating_context_uuid:
                    simple_context_uuid = self.window_uuid_map.get(self.operating_context_uuid, "")
                return {
                    "status": "success",
                    "image": img_response,
                    "windows": windows_list,
                    "accessibility_tree": accessibility_tree,
                    "operating_context_uuid": simple_context_uuid
                }

            elif method == "set_operating_context":
                uuid_val = params.get("uuid")
                if not uuid_val:
                    return {"status": "error", "message": "Missing 'uuid' parameter"}
                geom = None
                wins = self._query_kwin_windows()
                for w in wins:
                    if w["uuid"] == uuid_val:
                        geom = w["geometry"]
                        break
                if not geom:
                    return {"status": "error", "message": f"Window with UUID {uuid_val} not found"}
                real_uuid = self.window_id_map.get(uuid_val)
                if not real_uuid:
                    return {"status": "error", "message": f"Window mapping not found for {uuid_val}"}
                self.operating_context_uuid = real_uuid
                return {"status": "success", "message": f"Operating context set to window UUID {uuid_val}"}

            elif method == "reset_context":
                self.operating_context_uuid = None
                return self.execute_command_impl("get_desktop_state", params)

            elif method == "scroll":
                direction = str(params.get("direction", "down")).lower()
                amount = int(params.get("amount", 1))
                if "nx" in params and "ny" in params:
                    x, y = self.resolve_normalized_point(params, "nx", "ny")
                    self.portal.move_mouse(x, y)
                    time.sleep(0.1)
                res = self.portal.scroll(direction, amount)
                return {"status": "success", "result": res}

            elif method == "apply_window_action":
                target_uuid = params.get("uuid")
                action = params.get("action")
                if not target_uuid:
                    return {"status": "error", "message": "Missing 'uuid' parameter"}
                if not action:
                    return {"status": "error", "message": "Missing 'action' parameter"}
                
                # Sanitize input parameters to prevent JavaScript code injection into KWin script
                if action not in ("minimize", "maximize", "restore", "close", "move_resize"):
                    return {"status": "error", "message": f"Invalid action: {action}"}
                if target_uuid not in self.window_id_map:
                    return {"status": "error", "message": f"Window not found or invalid: {target_uuid}"}
                target_uuid = self.window_id_map[target_uuid]
                
                js_geom_assignment = ""
                if action == "move_resize":
                    screen_w = self.portal.width
                    screen_h = self.portal.height
                    try:
                        nx = float(params.get("nx", 0))
                        ny = float(params.get("ny", 0))
                        nw = float(params.get("nw", 100))
                        nh = float(params.get("nh", 100))
                        
                        rx = int((nx / 1000.0) * screen_w)
                        ry = int((ny / 1000.0) * screen_h)
                        rw = int((nw / 1000.0) * screen_w)
                        rh = int((nh / 1000.0) * screen_h)
                        
                        js_geom_assignment = f"w.geometry = {{ x: {rx}, y: {ry}, width: {rw}, height: {rh} }};"
                    except Exception as e:
                        return {"status": "error", "message": f"Invalid move_resize coordinates: {e}"}

                js_code = f"""
                var windows = workspace.windowList();
                var targetUuid = "{target_uuid}";
                var success = false;
                for (var i = 0; i < windows.length; ++i) {{
                    var w = windows[i];
                    var uuid_str = "";
                    try {{
                        uuid_str = w.internalId.toString();
                    }} catch(e) {{
                        uuid_str = String(w.internalId);
                    }}
                    if (uuid_str === targetUuid) {{
                        if ("{action}" === "minimize") {{
                            w.minimized = true;
                        }} else if ("{action}" === "maximize") {{
                            w.maximized = true;
                        }} else if ("{action}" === "restore") {{
                            w.minimized = false;
                            w.maximized = false;
                        }} else if ("{action}" === "close") {{
                            w.closeWindow();
                        }} else if ("{action}" === "move_resize") {{
                            {js_geom_assignment}
                        }}
                        success = true;
                        break;
                    }}
                }}
                callDBus("com.joshuaroman.plasmallm.DesktopDriver", "/com/joshuaroman/plasmallm/DesktopDriver", "com.joshuaroman.plasmallm.DesktopDriver", "ReceiveWindowsInfo", success ? "success" : "not_found");
                """
                
                self._temp_windows_data = None
                script_path = None
                script_id = None
                try:
                    with tempfile.NamedTemporaryFile(suffix=".js", mode="w", delete=False) as f:
                        f.write(js_code)
                        script_path = f.name
                        
                    scripting_obj = self.session_bus.get_object('org.kde.KWin', '/Scripting')
                    scripting_iface = dbus.Interface(scripting_obj, 'org.kde.kwin.Scripting')
                    
                    script_id = scripting_iface.loadScript(script_path, "kwin_window_action_temp", signature='ss')
                    
                    script_obj_path = f"/Scripting/Script{script_id}"
                    script_obj = self.session_bus.get_object('org.kde.KWin', script_obj_path)
                    script_iface = dbus.Interface(script_obj, 'org.kde.kwin.Script')
                    
                    script_iface.run()
                    
                    for _ in range(30):
                        if self._temp_windows_data is not None:
                            break
                        time.sleep(0.05)
                except Exception as e:
                    return {"status": "error", "message": f"KWin scripting failed: {e}"}
                finally:
                    if script_id is not None:
                        try:
                            scripting_iface.unloadScript("kwin_window_action_temp")
                        except Exception:
                            pass
                    if script_path and os.path.exists(script_path):
                        try:
                            os.remove(script_path)
                        except OSError:
                            pass

                if self._temp_windows_data is None:
                    return {"status": "error", "message": "Failed to apply window action (timeout)"}
                
                res_status = self._temp_windows_data.strip()
                self._temp_windows_data = None
                
                if res_status == "success":
                    return {"status": "success"}
                else:
                    return {"status": "error", "message": f"Window not found: {target_uuid}"}

            elif method == "read_selection":
                self.portal.press_key("ctrl+c")
                time.sleep(0.150)
                text = ""
                try:
                    res = subprocess.run(["wl-paste", "-n"], capture_output=True, text=True, timeout=1.0)
                    if res.returncode == 0:
                        text = res.stdout
                    else:
                        res = subprocess.run(["xclip", "-o", "-selection", "clipboard"], capture_output=True, text=True, timeout=1.0)
                        if res.returncode == 0:
                            text = res.stdout
                except Exception as e:
                    print("[Daemon] Failed to read selection clipboard:", e)
                
                return {"status": "success", "text": text}

            else:
                return {"status": "error", "message": f"Unknown method: {method}"}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    def _command_worker(self):
        while True:
            try:
                task = self.command_queue.get()
                if task is None:
                    break
                token, payload_json, callback, pid = task
                if self.session_pending and token == self.token:
                    print(
                        "[D-Bus Method] ExecuteCommand: Session pending authorization, waiting in helper thread..."
                    )
                    for _ in range(600):
                        if self.session_active or not self.session_pending:
                            break
                        time.sleep(0.1)

                if (
                    not self.session_active
                    or token != self.token
                    or not pid
                    or pid != self.owner_pid
                ):
                    print(
                        "[D-Bus Method] ExecuteCommand failed: Not authenticated or session inactive"
                    )
                    GLib.idle_add(
                        callback,
                        json.dumps(
                            {
                                "status": "error",
                                "message": "Not authenticated or session inactive",
                            }
                        ),
                    )
                    continue

                req = json.loads(payload_json)
                method = req.get("method")
                params = req.get("params", {})

                with self.command_lock:
                    res = self.execute_command_impl(method, params)

                if isinstance(res, dict) and res.get("status") == "success":
                    res["focused_item"] = get_focused_accessibility_element()
                    simple_context_uuid = ""
                    if self.operating_context_uuid:
                        simple_context_uuid = self.window_uuid_map.get(self.operating_context_uuid, "")
                    res["operating_context_uuid"] = simple_context_uuid
                    res["windows_summary"] = self._query_kwin_windows()

                GLib.idle_add(callback, json.dumps(res))
            except json.JSONDecodeError:
                GLib.idle_add(
                    callback, json.dumps({"status": "error", "message": "Invalid JSON"})
                )
            except Exception as e:
                GLib.idle_add(
                    callback, json.dumps({"status": "error", "message": str(e)})
                )
            finally:
                if task is not None:
                    self.command_queue.task_done()

    @dbus.service.method(
        "com.joshuaroman.plasmallm.DesktopDriver",
        in_signature="ss",
        out_signature="s",
        async_callbacks=("callback", "errback"),
        sender_keyword="sender",
    )
    def ExecuteCommand(self, token, payload_json, callback, errback, sender=None):
        print(f"[D-Bus Method] ExecuteCommand called (sender: {sender})")
        _, pid = self.get_caller_info(sender)
        self.command_queue.put((token, payload_json, callback, pid))


def terminate_existing_instance(session_bus):
    if not session_bus.name_has_owner("com.joshuaroman.plasmallm.DesktopDriver"):
        print("[Daemon] No running instance of plasmallm-driver detected.")
        return True

    print("[Daemon] Disconnecting sessions and terminating the existing instance...")

    # Get the PID of the owner
    pid = None
    try:
        dbus_obj = session_bus.get_object(
            "org.freedesktop.DBus", "/org/freedesktop/DBus"
        )
        dbus_iface = dbus.Interface(dbus_obj, "org.freedesktop.DBus")
        owner_name = session_bus.get_name_owner(
            "com.joshuaroman.plasmallm.DesktopDriver"
        )
        pid = int(dbus_iface.GetConnectionUnixProcessID(owner_name))
        print(f"[Daemon] Existing instance PID: {pid}")
    except Exception as e:
        print(f"[Daemon] Warning: Could not retrieve PID of the existing instance: {e}")

    # Request termination over D-Bus
    try:
        driver_obj = session_bus.get_object(
            "com.joshuaroman.plasmallm.DesktopDriver",
            "/com/joshuaroman/plasmallm/DesktopDriver",
        )
        driver_iface = dbus.Interface(
            driver_obj, "com.joshuaroman.plasmallm.DesktopDriver"
        )

        print("[Daemon] Disconnecting active sessions via StopSession()...")
        driver_iface.StopSession(timeout=2.0)

        print("[Daemon] Requesting existing instance to Terminate()...")
        driver_iface.Terminate(timeout=2.0)
    except Exception as e:
        print(f"[Daemon] Warning: D-Bus termination request failed: {e}")
        if pid:
            print(f"[Daemon] Falling back to sending SIGTERM to PID {pid}...")
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception as sig_err:
                print(f"[Daemon] Error sending SIGTERM: {sig_err}")

    # Wait for the name to be released
    name_released = False
    for _ in range(30):  # Wait up to 3 seconds
        if not session_bus.name_has_owner("com.joshuaroman.plasmallm.DesktopDriver"):
            name_released = True
            print("[Daemon] Existing instance released D-Bus name successfully.")
            break
        time.sleep(0.1)

    # If it didn't release the name, try forcing it
    if not name_released:
        if pid:
            print(
                f"[Daemon] Existing instance did not exit, sending SIGKILL to PID {pid}..."
            )
            try:
                os.kill(pid, signal.SIGKILL)
            except Exception as sig_err:
                print(f"[Daemon] Error sending SIGKILL: {sig_err}")

            # Wait a bit more for OS cleanup
            for _ in range(10):
                if not session_bus.name_has_owner(
                    "com.joshuaroman.plasmallm.DesktopDriver"
                ):
                    name_released = True
                    break
                time.sleep(0.1)

        if not name_released:
            print("[Daemon] Error: Failed to terminate the existing instance.")
            return False

    return True


def main():
    parser = argparse.ArgumentParser(
        description="Companion daemon for plasmallm KDE widget"
    )
    parser.add_argument(
        "--terminate",
        action="store_true",
        help="Terminate any running instance and exit",
    )
    args = parser.parse_args()

    dbus.mainloop.glib.threads_init()
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    session_bus = dbus.SessionBus()

    if args.terminate:
        success = terminate_existing_instance(session_bus)
        sys.exit(0 if success else 1)

    if session_bus.name_has_owner("com.joshuaroman.plasmallm.DesktopDriver"):
        print("[Daemon] Another instance of plasmallm-driver is already running.")
        success = terminate_existing_instance(session_bus)
        if not success:
            sys.exit(1)

    portal_controller = PortalRemoteDesktop(session_bus)
    service = PlasmallmDriverService(portal_controller)

    # Do not auto-start portal session on boot anymore since session management is transactional now.
    # However, let's keep portal reference initialized.

    print("[Daemon] Running event loop. Press Ctrl+C to exit.")
    loop = GLib.MainLoop()
    service.set_loop(loop)

    # Ensure the portal session is cleanly closed when systemd sends SIGTERM
    def handle_sigterm(signum, frame):
        print("[Daemon] Received SIGTERM. Shutting down cleanly...")
        service.stop_session_impl(close_portal=True)
        loop.quit()

    signal.signal(signal.SIGTERM, handle_sigterm)

    try:
        loop.run()
    except KeyboardInterrupt:
        print("[Daemon] Exiting...")
    finally:
        service.stop_session_impl(close_portal=True)


if __name__ == "__main__":
    main()
