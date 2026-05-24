# PlasmaLLM Desktop Driver

PlasmaLLM Desktop Driver is a secure, general-purpose daemon that enables autonomous AI agents (such as LLMs) to interact with the Linux desktop environment under Wayland and KDE Plasma 6. While designed to be used by any local application, its primary example client is the `plasmallm` KDE Plasma 6 widget.

![License: GPL-2.0-or-later](https://img.shields.io/badge/License-GPL--2.0--or--later-blue.svg)
![KDE Plasma 6](https://img.shields.io/badge/Plasma-6.0%2B-blue)
![Python 3](https://img.shields.io/badge/Python-3.8%2B-yellow)

By leveraging the Freedesktop Remote Desktop portal for input injection and GStreamer/PipeWire for visual captures, the driver facilitates secure input emulation, and visual feedback (screenshots, grids, cell crops), all while giving the user absolute authority and visibility.

PlasmaLLM Desktop Driver is designed as a transactional, consent-gated service—not a persistent remote control daemon. Every session requires explicit user approval, and all operations return visual confirmation images for instant verification.

## Features

- **Wayland-Native Input Injection**: Utilizes `org.freedesktop.portal.RemoteDesktop` for keyboard and pointer input emulation, avoiding deprecated X11/XWayland methods.
- **GStreamer/PipeWire Vision Pipeline**: Captures screenshots via the compositor's PipeWire stream using GStreamer, processing frames fully in-memory and returning them as Base64-encoded JPEGs (zero disk I/O for API responses).
- **D-Bus Handshake & Consent Protocol**: External applications must call `StartSession()` over D-Bus, prompting a native authorization modal asking the user to approve or deny the connection.
- **Normalized Coordinate System**: All mouse coordinates use a 0–1000 normalized scale, eliminating LLM math errors from raw pixel calculations. Automatic translation to logical screen resolution.

- **Confirmation Screenshots**: Every input command (`click`, `drag`, `fill_text`, `input_text`, `press_key`) returns a Base64-encoded confirmation crop, enabling instant visual verification without a separate screenshot request.
- **Dynamic Grid Overlays**: Full-screen screenshots include a 10x10 coordinate grid with labels at 200-unit intervals, a highlighted CENTER tile (50% of screen), and customizable grid sizes.
- **Compound `fill_text` Macro**: Single-command workflow that clicks, focuses, clears, and types text—reducing tool call roundtrips.
- **HiDPI-Aware Scaling**: Automatically detects the compositor's display scale factor from the portal and adjusts screenshot dimensions and crop coordinates accordingly.
- **Dual Communication Paths**: Commands can be issued natively over D-Bus `ExecuteCommand` method (recommended for QML/PlasmaLLM).
- **Native Wayland Tray Icon**: Displays a system tray indicator (`QSystemTrayIcon`) with a green status dot, desktop notifications, and a context menu for forceful disconnect.
- **Single-Instance Enforcement**: Automatically detects and terminates any running instance before starting, ensuring clean session state.

---

## Requirements

### System Packages

> [!IMPORTANT]
> GStreamer (`gst-launch-1.0` and basic plugins) is required for low-latency, Wayland-native screen captures. Spectacle is no longer required or utilized by this driver.

- **Fedora/RHEL**:
  ```bash
  sudo dnf install gstreamer1 gstreamer1-plugins-base pipewire-gstreamer python3-dbus python3-gobject python3-pyside6
  ```
- **Ubuntu/Debian**:
  ```bash
  sudo apt install gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-pipewire python3-dbus python3-gi python3-pyside6
  ```

### Python Dependencies

```bash
pip install dbus-python PyGObject PySide6 Pillow
```

---

## Installation & Setup

### From Source

```bash
git clone https://github.com/joshuaroman/plasmallm-desktop-driver.git
cd plasmallm-desktop-driver
make install-user
```

The `make install-user` target:
- Verifies system dependencies.
- Creates a user-local systemd service `plasmallm-desktop-driver.service` pointing to the source directory to run the daemon easily.

Alternatively, for a system-wide installation to `/opt/plasmallm-desktop-driver`:
```bash
sudo make install
```

To build a Debian/Ubuntu `.deb` package:
```bash
make deb
```

To build a Fedora/RHEL `.rpm` package:
```bash
make rpm
```

### Manual Start

```bash
python3 plasmallm-desktop-driver.py
```

### Terminate Running Instance

```bash
python3 plasmallm-desktop-driver.py --terminate
```

### Running the Test Applet

Use the built-in test applet to manually test portal negotiation, user authorization, screenshot grabs, grid crops, and input emulation:

```bash
python3 plasmallm-test-applet.py
```

---

## Directory Structure

```
plasmallm-desktop-driver/
├── docs/
│   ├── developer_guide.md          # D-Bus protocol and JSON-RPC API spec
│   └── llm_user_guide.md           # Coordinate navigation, grid workflows, best practices for LLMs
├── Makefile                        # Installation, packaging (deb, rpm) and check tasks
├── check_deps.sh                   # Dependency checker script
├── requirements.txt                # Python dependencies
├── plasmallm-desktop-driver.py     # Core general-purpose daemon (D-Bus service + portal controller)
├── plasmallm-auth-dialog.py        # PySide6/PyQt6 user consent dialog
├── plasmallm-indicator.py          # PySide6/PyQt6 system tray status indicator
├── plasmallm-test-applet.py        # PySide6/PyQt6 diagnostic UI client for testing
└── random_color_clicker.py         # Test GUI application for input emulation verification
```

---

## Security Model

The daemon is designed with strict boundaries to ensure the user retains complete ownership of their desktop:

```mermaid
sequenceDiagram
    participant Client as Client Application
    participant DBus as D-Bus Session Bus
    participant Daemon as plasmallm-desktop-driver
    participant Auth as Consent Dialog (PySide6)
    participant Tray as System Tray Icon

    Client->>DBus: Call StartSession()
    DBus->>Daemon: StartSession()
    Daemon->>Daemon: Retrieve client PID and process name
    Daemon->>Daemon: Generate random UUID token
    Daemon->>Auth: Spawn Consent Dialog in background thread
    Daemon-->>Client: Return (True, token) immediately to avoid D-Bus timeout
    Note over Auth: User clicks "Authorize" or "Deny"
    Auth-->>Daemon: Return exit code (0 = Authorize, 1 = Deny)
    
    alt User Authorized Connection
        Daemon->>Daemon: Negotiate Wayland Portal RemoteDesktop/ScreenCast
        Daemon->>Tray: Show system tray indicator
        Daemon->>DBus: Emit SessionStatusChanged(True) signal
    else User Denied/Timed Out
        Daemon->>DBus: Emit SessionStatusChanged(False) signal
        Note over Client: Any ExecuteCommand with the token\nwill return an auth error
    end
```

1. **Verification**: When `StartSession` is called on D-Bus, the daemon resolves the calling application's PID and process name to present to the user.
2. **Explicit Consent**: A secure PySide6/PyQt6 modal dialog prompts the user with the name of the requesting application. The session is blocked until the user clicks **Authorize**.
3. **Session Tokens**: A random UUID token is generated when a connection request begins. The client must present this token on every `ExecuteCommand` D-Bus call. Commands will fail until the portal session is fully established and active.
4. **Visibility & Control**: During an active session, a tray icon is visible with a green dot. The user can right-click the icon and choose **Disconnect** at any time to immediately close the Wayland portal and revoke remote control.
5. **Restricted Direct Methods**: All operations must go through the authenticated `ExecuteCommand` interface. Unauthorized callers receive an `"Not authenticated or session inactive"` error response.

---

## JSON-RPC API Overview

All commands use the same JSON-RPC format when sent over D-Bus `ExecuteCommand`.

### Input Commands (with confirmation screenshots)

| Method | Description | Key Parameters |
|--------|-------------|----------------|
| `click` | Emulate pointer click at normalized coordinate | `nx`, `ny` (0–1000), `button`, `zoom` |
| `drag` | Emulate click-hold-drag-release | `path` (array of dicts with `nx`, `ny`), `button`, `interpolation`, `zoom` |
| `fill_text` | Click, focus, clear, and type text in one command | `nx`, `ny`, `text`, `clear_first`, `zoom` |
| `input_text` | Type text at current cursor position | `text`, `zoom` |
| `press_key` | Trigger key combinations | `key` (e.g., `"ctrl+alt+t"`), `zoom` |

### Desktop State & Vision Commands

| Method | Description | Key Parameters |
|--------|-------------|----------------|
| `get_desktop_state` | Visual screenshot, window metadata list, and accessibility tree | `include_tree` (bool), `save_path` (string) |
| `set_operating_context` | Focus subsequent state crops and tree nodes to a single window | `uuid` (string) |
| `reset_context` | Clear active operating context window and return to global mode | |
| `scroll` | Emulate mouse wheel scrolling | `direction` (`"up"`, `"down"`), `amount` (int), `nx`, `ny` (optional) |
| `apply_window_action` | Perform window manager actions (minimize, close, move, etc.) | `uuid` (string), `action` (string), `nx`, `ny`, `nw`, `nh` (optional) |
| `read_selection` | Highlight text, copy it, and return the clipboard contents | |

### Session Management

| Method | Description |
|--------|-------------|
| `StartSession` (D-Bus) | Request session with user consent |
| `StopSession` (D-Bus) | Terminate active session |
| `IsSessionActive` (D-Bus) | Check if a session is currently active |
| `Terminate` (D-Bus) | Shut down the daemon |

---

## Detailed Documentation

- **[Developer Guide](docs/developer_guide.md)**: D-Bus method definitions, path conventions, and complete JSON-RPC command/response specifications.
- **[LLM User Guide](docs/llm_user_guide.md)**: Screen navigation best practices, range crops (e.g. `A6-C6`), and normalized coordinate workflows designed for LLM prompts.

---

## Support

If you find this widget useful, please consider supporting the [KDE Project](https://kde.org/community/donations/).

## License

This project is licensed under the [GNU General Public License v2.0 or later](LICENSE).

## AI Disclosure

This project was created with extensive use of AI-based tooling.
