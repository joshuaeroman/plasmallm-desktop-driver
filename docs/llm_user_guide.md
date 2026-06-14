# LLM User Guide: Desktop Control & Automation

This guide is designed for LLMs and autonomous agents interacting with a desktop environment using `plasmallm-desktop-driver`. It explains coordinate structures, navigation tools, and execution best practices.

---

## 1. Operating Coordinates

- Mouse and keyboard input emulation coordinates are normalized from `0` to `1000` (representing `(0, 0)` at top-left to `(1000, 1000)` at bottom-right of the target space).
- These coordinates are automatically translated by the driver to the logical screen resolution (e.g. `1920x1200`).
- **Absolute Coordinates**: Mouse and keyboard input emulation coordinates are normalized from `0` to `1000` (representing `(0, 0)` at top-left to `(1000, 1000)` at bottom-right of the target space). The client can specify targets in this coordinate space directly.
- **Operating Context Mapping**: When a window operating context is set, coordinates (0-1000) automatically shift to map relative to that window (e.g. `nx=0` is Left edge, `nx=1000` is Right edge, `ny=0` is Top edge, `ny=1000` is Bottom edge). Clicks and movements will automatically adapt if the window is resized or moved by the user.

---

## 2. Navigating the Screen: Grid and Crops

To optimize token usage and context window efficiency, do not continually request high-resolution full-screen captures. Instead, use a multi-stage search strategy starting with the default 10x10 coordinate grid:

```
┌────────────────────────────────────────────────┐
│ 1. Default State Capture (get_desktop_state)   │
│    Identify target area by coordinates         │
│    e.g. "(400,600)"                           │
└───────────────────┬────────────────────────────┘
                    │
                    ▼
┌────────────────────────────────────────────────┐
│ 2. Move & Verify (cx=400, cy=600)              │
│    Send move_mouse command to coordinates      │
│    Verify target alignment via returned crop   │
└───────────────────┬────────────────────────────┘
                    │
                    ▼
┌────────────────────────────────────────────────┐
│ 3. Execute Interaction                         │
│    Send click/drag/fill_text commands          │
└────────────────────────────────────────────────┘
```

### Grid & Crop Reference Specs
- **Default Grid**: Requesting a standard screenshot via `get_desktop_state` returns a scaled full-screen screenshot overlaid with a **10x10 layout grid** with coordinate labels at 200-unit intervals. The center vertical and horizontal axes are highlighted with a thicker line as a calibration reference showing that coordinates range from 0 to 1000.
- **Context-Aware Crops**: When operating under a specific window (set via `set_operating_context`), the screenshot returned by `get_desktop_state` is automatically cropped to the target window boundaries (with coordinate scale mapping updated so that `0` is the left/top edge of the window, and `1000` is the right/bottom edge).
- **Automatic Confirmation Crops**: Every input emulation command (like `click`, `drag`, `fill_text`, `input_text`, and `press_key`) automatically returns a close-up bounding crop centered around the targeted action coordinates 500ms after the action completes. This allows you to instantly verify pointer alignment and click accuracy without having to make separate screenshot calls.

---

## 3. Input Emulation Best Practices

### A. Clicking
- **Left Click**: The default interaction for buttons, checkboxes, and menu selection.
- **Double Click**: Emulated by sending two clicks in rapid succession.
- **Right Click**: Opens context menus. If a dropdown does not open, check if right-click was successfully triggered.

### B. Dragging
- **Verify Drag Coordinates**: For a drag, you must first verify the end coordinate (verbalize where the drag should drop in your thoughts/observation), then verify the start coordinate (verbalize where the drag starts and call `move_mouse` to it first to visually verify alignment), and finally execute the drag.


### C. Keyboard and Text Input
- **Focus First**: Always send a `click` command to the text input box *before* sending `input_text`. Verify cursor focus in your visual check.
- **Form Submission**: After typing text, send a `press_key` command with `"enter"` to submit, or click the corresponding form button.
- **Clearing Fields**: If a text box has placeholder or existing values, click the box, then send `press_key` with `"ctrl+a"` followed by `"delete"` to clear the field before entering new text.
- **Compound fill_text Macro**: To reduce tool call roundtrips and avoid clearing/focusing manually, use the `fill_text` command. It executes a click, focuses, optionally selects all and deletes existing content, and inputs the new text in a single command.

### D. Common Shortcuts
Combine keys with `+` in lowercase:
- Copy: `"ctrl+c"`
- Paste: `"ctrl+v"`
- Undo: `"ctrl+z"`
- Tab Switching: `"ctrl+pgdown"` or `"ctrl+pgup"`
- Terminal Break: `"ctrl+c"`

---

## 5. Execution Workflow & Safety

1. **Look Before You Click**: Always call `move_mouse` to place the pointer at the target coordinates first. Inspect the returned close crop to verify alignment before executing a click.
2. **Handle Latency & Animations**: Desktop interfaces have layout changes, transition animations, and page loading delays. Note: The timing and latency handling (e.g. a 500ms wait after a click before the next screenshot is captured) is handled by the driver, but ensure your client allows appropriate time.
3. **Recover from Missed Clicks**: If a click fails to trigger the expected response, check if the window was out of focus. Try clicking the window title bar first, then retry clicking the target control.
4. **Immediate Confirmation Screenshots**: Every input command (like `click`, `drag`, `fill_text`, `input_text`, and `press_key`) returns a list of base64-encoded screenshots in the `"images"` field of the response: `["<after_crop>"]`. The list contains a bounding crop centered around the targeted action coordinates 500ms after the action completes, allowing you to instantly verify the results of your action without making a separate screenshot request.
5. **Automatic State Tracking**: All successful commands automatically append the current `windows_summary` array, the `operating_context_uuid`, and the currently `focused_item` (from the accessibility tree) to the result dictionary. This allows you to track UI state changes (like window focus or active elements) seamlessly without making separate `get_desktop_state` calls.

### Workflow-Level Failure Recovery
If the screen state becomes ambiguous, an expected window closes unexpectedly, or visual context is lost, **do not guess coordinates**. Immediately fall back to requesting a fresh desktop state (`{"method": "get_desktop_state", "params": {"include_tree": true}}`) to reorient yourself and retrieve an updated window hierarchy before continuing execution.

---

## 6. Limitations

- **Single-Session Constraint**: Only one active session is permitted at a time. This is a deliberate safety boundary to prevent multiple applications from injecting input concurrently.
- **`input_text` Character Boundaries**: The `input_text` command relies on the Wayland Remote Desktop portal and only supports standard alphanumeric characters and common shift symbols. It cannot inject arbitrary Unicode or complex localized characters.

---

## 7. LLM Tool Schemas

To allow LLMs to directly invoke these functions as structured tool calls, client applications should expose the following JSON schema definitions to their models:

```json
[
  {
    "name": "move_mouse",
    "description": "Move the mouse pointer to the specified normalized screen coordinate and receive a close crop screenshot.",
    "parameters": {
      "type": "object",
      "properties": {
        "nx": {"type": "number", "description": "Normalized X coordinate (0-1000)"},
        "ny": {"type": "number", "description": "Normalized Y coordinate (0-1000)"},
        "zoom": {"type": "string", "description": "Zoom level for confirmation crop: 'broad', 'tight', or 'precise'. Defaults to 'broad'.", "enum": ["broad", "tight", "precise"]}
      },
      "required": ["nx", "ny"]
    }
  },
  {
    "name": "click",
    "description": "Emulate pointer click at the specified normalized screen coordinate.",
    "parameters": {
      "type": "object",
      "properties": {
        "nx": {"type": "number", "description": "Normalized X coordinate (0-1000)"},
        "ny": {"type": "number", "description": "Normalized Y coordinate (0-1000)"},
        "button": {"type": "integer", "description": "Button to click (1: Left, 2: Middle, 3: Right)", "default": 1}
      }
    }
  },
  {
    "name": "drag",
    "description": "Emulate click, hold, drag along a path, and release.",
    "parameters": {
      "type": "object",
      "properties": {
        "path": {
          "type": "array",
          "items": {
            "type": "object",
            "properties": {
              "nx": {"type": "number"},
              "ny": {"type": "number"}
            },
            "required": ["nx", "ny"]
          },
          "description": "Array of at least 2 normalized coordinates (0-1000)"
        },
        "button": {"type": "integer", "description": "Button to hold (1: Left, 2: Middle, 3: Right)", "default": 1},
        "interpolation": {"type": "string", "enum": ["linear", "bezier"], "default": "linear"}
      },
      "required": ["path"]
    }
  },
  {
    "name": "fill_text",
    "description": "Click at coordinates, focus, optionally clear the field, and type text.",
    "parameters": {
      "type": "object",
      "properties": {
        "nx": {"type": "number", "description": "Normalized X coordinate (0-1000)"},
        "ny": {"type": "number", "description": "Normalized Y coordinate (0-1000)"},
        "text": {"type": "string", "description": "Text to type"},
        "clear_first": {"type": "boolean", "description": "Clear field before typing", "default": true}
      },
      "required": ["nx", "ny", "text"]
    }
  },
  {
    "name": "input_text",
    "description": "Type text at the current cursor position.",
    "parameters": {
      "type": "object",
      "properties": {
        "text": {"type": "string", "description": "Text to type"}
      },
      "required": ["text"]
    }
  },
  {
    "name": "press_key",
    "description": "Trigger a key combination (e.g., 'ctrl+c').",
    "parameters": {
      "type": "object",
      "properties": {
        "key": {"type": "string", "description": "Key combination to press"}
      },
      "required": ["key"]
    }
  },
  {
    "name": "get_desktop_state",
    "description": "Capture a visual screenshot and query KWin window lists and accessibility tree coordinates.",
    "parameters": {
      "type": "object",
      "properties": {
        "include_tree": {"type": "boolean", "description": "Query and include the interactive accessibility tree. Defaults to true."}
      }
    }
  },
  {
    "name": "set_operating_context",
    "description": "Narrow coordinate scaling and crops relative to a specific window UUID.",
    "parameters": {
      "type": "object",
      "properties": {
        "uuid": {"type": "string", "description": "Short client-facing window UUID (e.g., 'w1', 'w2')"}
      },
      "required": ["uuid"]
    }
  },
  {
    "name": "reset_context",
    "description": "Reset active operating context and return to global desktop coordinates.",
    "parameters": {
      "type": "object",
      "properties": {}
    }
  },
  {
    "name": "scroll",
    "description": "Emulate mouse wheel scroll at coordinate position.",
    "parameters": {
      "type": "object",
      "properties": {
        "direction": {"type": "string", "enum": ["up", "down"], "default": "down"},
        "amount": {"type": "integer", "description": "Number of scroll ticks", "default": 1},
        "nx": {"type": "number", "description": "Normalized X coordinate (0-1000)"},
        "ny": {"type": "number", "description": "Normalized Y coordinate (0-1000)"}
      }
    }
  },
  {
    "name": "apply_window_action",
    "description": "Safely apply window manager actions (minimize, close, move, resize) on KWin windows.",
    "parameters": {
      "type": "object",
      "properties": {
        "uuid": {"type": "string", "description": "Window UUID (e.g. 'w1')"},
        "action": {"type": "string", "enum": ["minimize", "maximize", "restore", "close", "move_resize"]},
        "nx": {"type": "number", "description": "Normalized X coordinate for move_resize"},
        "ny": {"type": "number", "description": "Normalized Y coordinate for move_resize"},
        "nw": {"type": "number", "description": "Normalized width for move_resize"},
        "nh": {"type": "number", "description": "Normalized height for move_resize"}
      },
      "required": ["uuid", "action"]
    }
  }
]
```
