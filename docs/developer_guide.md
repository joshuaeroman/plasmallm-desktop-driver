# Developer Guide: plasmallm-desktop-driver Integration

This guide describes how to programmatically request a secure remote-control session from the `plasmallm-desktop-driver` daemon and communicate natively over D-Bus using its JSON-RPC interface.

---

## 1. The Handshake Protocol

Because direct execution of remote control capabilities (like clicking and screen capture) is restricted, client applications must negotiate a session transaction over D-Bus before they can send commands.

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
    Daemon->>Daemon: Generate UUID token (session_pending = True)
    Daemon->>Auth: Spawn Consent Dialog in background thread
    Daemon-->>Client: Return (True, token) immediately to avoid D-Bus timeout
    Note over Auth: User clicks "Authorize" or "Deny"
    Auth-->>Daemon: Return exit code (0 = Authorize, 1 = Deny)
    
    alt User Authorized Connection
        Daemon->>Daemon: Negotiate Wayland Portal RemoteDesktop/ScreenCast
        Daemon->>Tray: Show system tray indicator
        Daemon->>DBus: Emit SessionStatusChanged(True) signal
        Note over Client: ExecuteCommand calls now succeed
    else User Denied/Timed Out
        Daemon->>DBus: Emit SessionStatusChanged(False) signal
        Note over Client: ExecuteCommand calls with token\nreturn auth error
    end
```

### D-Bus Handshake Specification
- **Service Name**: `com.joshuaroman.plasmallm.DesktopDriver`
- **Object Path**: `/com/joshuaroman/plasmallm/DesktopDriver`
- **Interface**: `com.joshuaroman.plasmallm.DesktopDriver`
- **Method**: `StartSession`
  - **Input**: `client_token` (string, optional token for autologin/whitelisting)
  - **Output Signature**: `bs` (boolean `success`, string `token`)

---

## 2. Establishing the Connection

Once `StartSession()` returns `success = True`, the client can issue JSON-RPC commands by passing them natively using the `ExecuteCommand` D-Bus method on the `com.joshuaroman.plasmallm.DesktopDriver` interface.

- **Method**: `ExecuteCommand`
  - **Input**: `ss` (string `token`, string `payload_json`)
  - **Output Signature**: `s` (string `response_json`)
- **Note**: The token must perfectly match the one issued by `StartSession()`.

---

## 3. Communication Protocol (JSON-RPC)

All communications (sent over D-Bus `payload_json` strings) use the JSON-RPC format.

### Message Format
- **Request**: `{"method": "<method_name>", "params": { ... }}` followed by `\n`.
- **Response**: `{"status": "success", "result": ...}` or `{"status": "error", "message": "..."}` followed by `\n`.

### B. Input Emulation Commands

To reduce API roundtrips and enable instant visual feedback, every input emulation command automatically returns a list of base64-encoded confirmation screenshots/crops in the `"images"` field of the response:
- **Response Format**: `"images": ["<base64_jpeg_crop>", "<base64_jpeg_full>"]`
  - Index `0` (`crop`): Bounding crop centered on coordinate after action completes (with layout grid, or with target indicator showing `"mouse moved here"` for move commands).
  - Index `1` (`full`): Full-screen screenshot overlaid with 10x10 coordinate grid.
- **For `move_mouse`, `click`, and `fill_text`**: The crop is centered around the target coordinate.
- **For `drag`**: The crop is a bounding box enclosing all points in the path with 50px of padding.
- **For `input_text` and `press_key`**: Screen-wide crops/screenshots are returned in the list.

#### 1. Move Mouse
Emulates moving the pointer to the specified normalized screen coordinate.
- **Request**:
  ```json
  {
    "method": "move_mouse",
    "params": {
      "nx": 500,
      "ny": 400
    }
  }
  ```
- **Response**:
  ```json
  {"status": "success", "result": true, "images": ["<base64_jpeg_crop>", "<base64_jpeg_full>"]}
  ```
 
#### 2. Click
Emulates a pointer click at the specified normalized screen coordinate.
- **Request**:
  ```json
  {
    "method": "click",
    "params": {
      "nx": 500,
      "ny": 400,
      "button": 1
    }
  }
  ```
  *Note: `nx` and `ny` are normalized coordinates (0 to 1000).*
  *Note: `button` codes: `1` = Left Click, `2` = Middle Click, `3` = Right Click.*
- **Response**:
  ```json
  {"status": "success", "result": true, "images": ["<base64_jpeg_crop>", "<base64_jpeg_full>"]}
  ```
 
#### 3. Drag
Emulates clicking, holding, dragging pointer along a path, and releasing. Supports linear and smooth Bezier curve trajectories.
- **Request**:
  ```json
  {
    "method": "drag",
    "params": {
      "path": [
        {"nx": 200, "ny": 200},
        {"nx": 500, "ny": 200},
        {"nx": 600, "ny": 600}
      ],
      "button": 1,
      "interpolation": "bezier"
    }
  }
  ```
  *Note: `path` is an array of at least 2 normalized coordinate dictionaries (`0` to `1000`).*
  *Note: `interpolation` can be `"linear"` (moving in straight lines between path points at constant speed) or `"bezier"` (evaluating the entire path as a single smooth Bezier curve using De Casteljau's algorithm).*
- **Response**:
  ```json
  {"status": "success", "result": true, "images": ["<base64_jpeg_crop>", "<base64_jpeg_full>"]}
  ```
 
#### 4. Fill Text Macro
Clicks at the specified coordinates, waits, clears the field if specified, and inputs text.
- **Request**:
  ```json
  {
    "method": "fill_text",
    "params": {
      "nx": 500,
      "ny": 400,
      "text": "Hello World!",
      "clear_first": true
    }
  }
  ```
- **Response**:
  ```json
  {"status": "success", "result": true, "images": ["<base64_jpeg_crop>", "<base64_jpeg_full>"]}
  ```
 
#### 5. Input Text
Types a string of text at the current cursor position. Supports alpha-numerics and common shift characters.
- **Request**:
  ```json
  {"method": "input_text", "params": {"text": "Hello, World!"}}
  ```
- **Response**:
  ```json
  {"status": "success", "result": true, "images": ["<base64_jpeg_crop>", "<base64_jpeg_full>"]}
  ```
 
#### 6. Press Key
Triggers key combinations (e.g. `ctrl+c`, `alt+tab`). Keys are case-insensitive and combined with `+`.
- **Request**:
  ```json
  {"method": "press_key", "params": {"key": "ctrl+alt+t"}}
  ```
- **Response**:
  ```json
  {"status": "success", "result": true, "images": ["<base64_jpeg_crop>", "<base64_jpeg_full>"]}
  ```

---

## 4. Desktop State & Vision Commands

To protect performance and avoid disk I/O, all screenshot frames are processed and returned directly in-memory as Base64-encoded JPEG strings unless a file output path is requested.

### Display Scaling and Resizing Behavior
On high-DPI displays, the driver automatically retrieves the compositor's display scale factor (e.g., 2.0x for a scaled 4K screen) from the Remote Desktop / ScreenCast portal.
- **Resizing**: Full-screen screenshots (under `get_desktop_state`) are dynamically scaled down using **LANCZOS interpolation** by a factor of `0.5` combined with display scale factor adjustments to optimize LLM token usage.
- **Active / Context Crops**: When operating under a specific window context (set via `set_operating_context`), the screenshot is automatically cropped to the target window boundaries before up/downscaling.
- **Calibration Grid**: Crop feedback is overlaid with a subtle 10x10 calibration grid and rulers showing logical coordinates from 0 to 1000.

### A. Get Desktop State (Visual & Accessibility Tree)
Queries KWin window geometries, captures the screen frame, and extracts accessible interactive GUI nodes.
- **Request**:
  ```json
  {
    "method": "get_desktop_state",
    "params": {
      "include_tree": true,
      "save_path": ""
    }
  }
  ```
- **Response**:
  ```json
  {
    "status": "success",
    "image": "<base64_encoded_jpeg_data>",
    "windows": [
      {
        "title": "Color Clicker",
        "uuid": "w1",
        "minimized": false,
        "active": true,
        "on_current_desktop": true,
        "geometry": {"x": 100, "y": 100, "width": 380, "height": 240},
        "normalized_bounds": {
          "left_nx": 50, "right_nx": 250, "top_ny": 80, "bottom_ny": 280,
          "center_nx": 150, "center_ny": 180
        }
      }
    ],
    "accessibility_tree": [
      {
        "role": "push button",
        "name": "Click Me!",
        "bounds": {
          "left_nx": 100, "right_nx": 200, "top_ny": 120, "bottom_ny": 160,
          "center_nx": 150, "center_ny": 140
        }
      }
    ],
    "operating_context_uuid": ""
  }
  ```

### B. Operating Context Management
Narrow the visual feedback and accessibility tree search to a single window of interest, mapping coordinate inputs relative to that window.
- **Set Operating Context Request**:
  ```json
  {
    "method": "set_operating_context",
    "params": {
      "uuid": "w1"
    }
  }
  ```
- **Response**:
  ```json
  {"status": "success", "message": "Operating context set to window UUID w1"}
  ```
- **Reset Operating Context Request**:
  ```json
  {"method": "reset_context", "params": {}}
  ```
  *(Returns updated global desktop state response)*

### C. Scroll Control
Emulates scrolling over specific coordinates.
- **Request**:
  ```json
  {
    "method": "scroll",
    "params": {
      "direction": "down",
      "amount": 2,
      "nx": 500,
      "ny": 500
    }
  }
  ```
- **Response**:
  ```json
  {"status": "success", "result": true}
  ```

### D. Apply Window Action
Controls KWin window properties safely.
- **Request**:
  ```json
  {
    "method": "apply_window_action",
    "params": {
      "uuid": "w1",
      "action": "minimize"
    }
  }
  ```
- **Response**:
  ```json
  {"status": "success"}
  ```

### E. Read Selection
Triggers a copy sequence (`ctrl+c`) and reads the text selection buffer.
- **Request**:
  ```json
  {"method": "read_selection", "params": {}}
  ```
- **Response**:
  ```json
  {"status": "success", "text": "Extracted text content from selection..."}
  ```

---

## 5. Ending the Session

A session transaction can be closed from either the client side or the user side.

### Client-Initiated Disconnect
Clients should call `StopSession()` on the `com.joshuaroman.plasmallm.DesktopDriver` interface to cleanly terminate their own session:
- **Method**: `StopSession()`
- **Output**: Returns `True` on success.
- **Daemon Behavior**: Revokes remote control and clears the session token, but maintains the Wayland portal session so it does not need to be approved on a subsequent reconnect. Subsequent `ExecuteCommand` calls will return an authentication error.

### Forceful User-Initiated Disconnect
If the user right-clicks the status icon in their system tray and selects **Disconnect**, the icon process calls `StopSession()` on the daemon over D-Bus:
- **Method**: `StopSession()`
- **Output**: Returns `True` on success.
- **Daemon Behavior**: Instantly terminates the active client session and revokes remote control, but maintains the Wayland portal session so it does not need to be approved on a subsequent reconnect. Future client calls to `ExecuteCommand` will receive an error.

---

## 6. Limitations and Security Model Clarifications

- **Two-Layer Consent Model**: The KDE/Wayland portal consent grants capability to the *daemon*, not to individual client applications. The daemon's own `StartSession` consent is a second, application-level gate that is intentional and necessary.
- **Single-Session Constraint**: Only one active session is permitted at a time. This is a deliberate safety boundary to prevent multiple applications from injecting input concurrently.
- **`input_text` Character Boundaries**: The `input_text` command relies on the Freedesktop Remote Desktop portal for input injection and only supports standard alphanumeric characters and common shift symbols. It cannot inject arbitrary Unicode or complex localized characters.

---

## 7. Bash Integration Example

You can easily interact with the daemon using standard command-line tools like `busctl` and `jq`.

```bash
#!/usr/bin/env bash

# 1. Request a session
echo "Requesting session..."
# The user will see a prompt. If approved, busctl prints the response.
# Expected output signature: b s (success, token)
RESPONSE=$(busctl --user call com.joshuaroman.plasmallm.DesktopDriver \
  /com/joshuaroman/plasmallm/DesktopDriver com.joshuaroman.plasmallm.DesktopDriver \
  StartSession s "")

# Extract success boolean and token (basic parsing for example)
SUCCESS=$(echo "$RESPONSE" | awk '{print $2}')
TOKEN=$(echo "$RESPONSE" | awk '{print $3}' | tr -d '"')

if [ "$SUCCESS" != "true" ]; then
    echo "Session denied."
    exit 1
fi

echo "Session approved! Token: $TOKEN"

# 2. Send a JSON-RPC command via D-Bus
PAYLOAD='{"method": "input_text", "params": {"text": "Hello from Bash!"}}'
echo "Sending command..."

busctl --user call com.joshuaroman.plasmallm.DesktopDriver \
  /com/joshuaroman/plasmallm/DesktopDriver com.joshuaroman.plasmallm.DesktopDriver \
  ExecuteCommand s s "$TOKEN" "$PAYLOAD"
```

