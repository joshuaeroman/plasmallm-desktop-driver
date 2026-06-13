# PlasmaLLM Desktop Driver

PlasmaLLM Desktop Driver is a secure, general-purpose daemon that enables autonomous AI agents (such as LLMs) to interact with the Linux desktop environment under Wayland and KDE Plasma 6. While designed primarily as the companion driver for the `plasmallm` KDE Plasma 6 widget, it is built on a standard D-Bus interface and can be utilized by other local automation tools or agentic applications (see the [Developer Guide](docs/developer_guide.md) for API details).

![License: GPL-2.0-or-later](https://img.shields.io/badge/License-GPL--2.0--or--later-blue.svg)
![KDE Plasma 6](https://img.shields.io/badge/Plasma-6.0%2B-blue)
![Python 3](https://img.shields.io/badge/Python-3.8%2B-yellow)

By leveraging the Freedesktop Remote Desktop portal for input injection and GStreamer/PipeWire for visual captures, the driver facilitates secure input emulation and visual feedback (screenshots, grids, cell crops), all while giving the user absolute authority and visibility.

An explicit user approval is required only during the initial connection handshake (e.g. the first time an application interacts with the driver), allowing subsequent conversations and actions to reuse the active session without prompting again. All operations return visual confirmation images for instant verification.

## Features

- **Wayland-Native Input Injection**: Emulates keyboard, mouse, and touch inputs using the Freedesktop Remote Desktop portal.
- **GStreamer/PipeWire Vision Pipeline**: Delivers low-latency screen captures directly from the compositor, processed fully in-memory.
- **D-Bus Handshake & Consent Protocol**: Prompts the user for approval via a GUI dialog only during the initial handshake, authorizing the client process for the duration of the system session.
- **System Tray Indicator**: A system tray icon with a status indicator and disconnect options, giving you ultimate control over the active session.

- **Compound Macros**: Supports complex operations like single-step click-and-type to minimize tool call latency.

## Requirements

- KDE Plasma 6.0+ (Wayland)
- Python 3.8+
- GStreamer & PipeWire (for screen capture)

---

## Installation & Running

### 1. Using Pre-built Packages (Recommended)

Download the latest `.deb` or `.rpm` package from the [Releases](https://github.com/joshuaeroman/plasmallm-desktop-driver/releases) page.

**Debian/Ubuntu**:
```bash
sudo apt install ./plasmallm-desktop-driver_*.deb
```

**Fedora/RHEL**:
```bash
sudo dnf install ./plasmallm-desktop-driver-*.rpm
```

After installing, enable and start the user-level systemd service:
```bash
systemctl --user enable --now plasmallm-desktop-driver.service
```

### 2. Running Directly from Source

If you prefer to run the script directly:

1. Install the required system dependencies:
   - **Fedora/RHEL**:
     ```bash
     sudo dnf install gstreamer1 gstreamer1-plugins-base pipewire-gstreamer python3-dbus python3-gobject python3-pyside6 python3-pillow
     ```
   - **Ubuntu/Debian**:
     ```bash
     sudo apt install gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-pipewire python3-dbus python3-gi python3-pyside6 python3-pillow
     ```

2. Alternatively, install Python packages via pip:
   ```bash
   pip install -r requirements.txt
   ```

3. Run the driver:
   ```bash
   python3 plasmallm-desktop-driver.py
   ```

### 3. Build & Install from Source (Alternative)

To install a user-local systemd service pointing to the source directory:
```bash
make install-user
systemctl --user enable --now plasmallm-desktop-driver.service
```

To install system-wide to `/opt/plasmallm-desktop-driver`:
```bash
sudo make install
systemctl --user enable --now plasmallm-desktop-driver.service
```

---

## Diagnostics & Testing

You can test the daemon's input emulation, portal negotiation, consent dialog, and screenshot functions using the built-in diagnostic applet:

```bash
python3 plasmallm-test-applet.py
```

---

## Documentation

- **[Developer Guide](docs/developer_guide.md)**: D-Bus method definitions, path conventions, and complete JSON-RPC command/response specifications.
- **[LLM User Guide](docs/llm_user_guide.md)**: Screen navigation best practices, range crops (e.g., `A6-C6`), and normalized coordinate workflows designed for LLM prompts.

## Support

If you find this driver useful, please consider supporting the [KDE Project](https://kde.org/community/donations/).

## License

This project is licensed under the [GNU General Public License v2.0 or later](LICENSE).

## AI Disclosure

This project was created with extensive use of AI-based tooling.
