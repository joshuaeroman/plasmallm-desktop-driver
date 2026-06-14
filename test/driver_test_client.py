#!/usr/bin/env python3
import os
import sys
import json
import base64
import asyncio
import argparse
from dbus_next.aio import MessageBus
from dbus_next import Message, MessageType

# D-Bus interface constants
BUS_NAME = "com.joshuaroman.plasmallm.DesktopDriver"
OBJ_PATH = "/com/joshuaroman/plasmallm/DesktopDriver"
INTERFACE = "com.joshuaroman.plasmallm.DesktopDriver"

OUTPUT_DIR = "test_outputs"

class DesktopDriverTestClient:
    def __init__(self):
        self.bus = None
        self.interface = None
        self.token = None
        self.authorized_event = asyncio.Event()
        self.authorized_status = False

    async def connect(self):
        """Connect to the D-Bus session bus and retrieve the DesktopDriver interface."""
        print("[*] Connecting to D-Bus Session Bus...")
        self.bus = await MessageBus().connect()
        
        # Introspect and get proxy object
        print("[*] Introspecting service...")
        introspection = await self.bus.introspect(BUS_NAME, OBJ_PATH)
        proxy_object = self.bus.get_proxy_object(BUS_NAME, OBJ_PATH, introspection)
        self.interface = proxy_object.get_interface(INTERFACE)

        # Register SessionStatusChanged signal handler
        print("[*] Subscribing to SessionStatusChanged signal...")
        self.interface.on_session_status_changed(self._handle_status_change)

    def _handle_status_change(self, status: bool):
        """Signal handler callback for SessionStatusChanged."""
        print(f"\n[Signal Received] SessionStatusChanged: {status}")
        self.authorized_status = status
        self.authorized_event.set()

    async def start_session(self, client_token: str = "") -> bool:
        """Call StartSession and wait for user approval signal."""
        print(f"[*] Calling StartSession(client_token='{client_token}')...")
        success, token = await self.interface.call_start_session(client_token)
        print(f"[+] StartSession returned success={success}, token='{token}'")
        self.token = token

        if not success:
            print("[-] StartSession call failed.")
            return False

        print("[*] Waiting for user authorization (via system consent dialog)...")
        # Wait up to 60 seconds for the user to approve or deny
        try:
            await asyncio.wait_for(self.authorized_event.wait(), timeout=60.0)
            if self.authorized_status:
                print("[+] Session authorized successfully by user!")
                return True
            else:
                print("[-] Session authorization was denied by user.")
                return False
        except asyncio.TimeoutError:
            print("[-] Timeout waiting for user authorization.")
            return False

    async def execute_command(self, method: str, params: dict = None) -> dict:
        """Send a JSON-RPC command to the driver via ExecuteCommand."""
        if not self.token:
            raise ValueError("No session token available. Did you start the session?")

        payload = {
            "method": method,
            "params": params or {}
        }
        payload_str = json.dumps(payload)
        
        print(f"\n[Command Request] Method: {method}")
        if params:
            print(f"  Params: {json.dumps(params, indent=2)}")

        # Execute
        response_str = await self.interface.call_execute_command(self.token, payload_str)
        response = json.loads(response_str)

        # Print state updates if they exist (added by driver automatically)
        if "status" in response and response["status"] == "success":
            print(f"[Command Response] Status: {response['status']}")
            if "operating_context_uuid" in response:
                print(f"  Context UUID: {response['operating_context_uuid']}")
            if "focused_item" in response:
                print(f"  Focused Item: {json.dumps(response['focused_item'])}")
            if "windows_summary" in response:
                print(f"  Windows Summary: {len(response['windows_summary'])} window(s) open")
        else:
            print(f"[Command Response] Error/Failed: {response.get('message', 'Unknown error')}")

        # Process any images returned
        self._save_returned_images(method, response)
        
        return response

    def _save_returned_images(self, method: str, response: dict):
        """Decode and save any returned confirmation crop or screenshot images."""
        if not os.path.exists(OUTPUT_DIR):
            os.makedirs(OUTPUT_DIR)

        # 1. Check for single main screenshot (get_desktop_state / reset_context)
        if "image" in response and response["image"]:
            try:
                img_data = base64.b64decode(response["image"])
                filename = f"{OUTPUT_DIR}/screenshot_{method}.jpg"
                with open(filename, "wb") as f:
                    f.write(img_data)
                print(f"  [Saved] Full screenshot saved to {filename}")
            except Exception as e:
                print(f"  [-] Failed to decode and save main image: {e}")

        # 2. Check for action confirmation crops
        if "images" in response and isinstance(response["images"], list):
            for idx, img_b64 in enumerate(response["images"]):
                try:
                    img_data = base64.b64decode(img_b64)
                    filename = f"{OUTPUT_DIR}/crop_{method}_{idx}.jpg"
                    with open(filename, "wb") as f:
                        f.write(img_data)
                    print(f"  [Saved] Confirmation crop saved to {filename}")
                except Exception as e:
                    print(f"  [-] Failed to decode and save confirmation crop {idx}: {e}")

    async def stop_session(self):
        """Call StopSession to clean up the session."""
        print("\n[*] Calling StopSession()...")
        success = await self.interface.call_stop_session()
        print(f"[+] StopSession returned success={success}")
        self.token = None

async def run_automated_tests(client: DesktopDriverTestClient):
    """Run sequential test scenarios to cover all driver capabilities."""
    print("\n" + "="*50)
    print("STARTING AUTOMATED DRIVER CAPABILITY TESTS")
    print("="*50)

    # Test 1: Get Initial Desktop State
    print("\n--- Test 1: get_desktop_state ---")
    state = await client.execute_command("get_desktop_state", {"include_tree": True})
    
    # Store some window info for later testing context
    target_window_uuid = None
    if "windows" in state and len(state["windows"]) > 0:
        target_window_uuid = state["windows"][0]["uuid"]
        print(f"Found active window for context tests: Title='{state['windows'][0]['title']}', UUID='{target_window_uuid}'")

    # Test 2: Mouse Movement
    print("\n--- Test 2: move_mouse ---")
    await client.execute_command("move_mouse", {"nx": 500, "ny": 500, "zoom": "tight"})

    # Test 3: Click
    print("\n--- Test 3: click (Left Click) ---")
    await client.execute_command("click", {"nx": 500, "ny": 500, "button": 1})

    # Test 4: Scroll
    print("\n--- Test 4: scroll (Down) ---")
    await client.execute_command("scroll", {"direction": "down", "amount": 2, "nx": 500, "ny": 500})

    # Test 5: Drag Path
    print("\n--- Test 5: drag (Bezier Curve) ---")
    path = [{"nx": 300, "ny": 300}, {"nx": 400, "ny": 350}, {"nx": 500, "ny": 300}]
    await client.execute_command("drag", {"path": path, "button": 1, "interpolation": "bezier"})

    # Test 6: Compound text entry
    print("\n--- Test 6: fill_text ---")
    await client.execute_command("fill_text", {"nx": 500, "ny": 500, "text": "Test Fill Macro", "clear_first": True})

    # Test 7: Clipboard read selection
    print("\n--- Test 7: read_selection ---")
    await client.execute_command("read_selection")

    # Test 8: Operating Context
    if target_window_uuid:
        print("\n--- Test 8: set_operating_context & reset ---")
        await client.execute_command("set_operating_context", {"uuid": target_window_uuid})
        # Test mouse movement within window relative coordinates
        await client.execute_command("move_mouse", {"nx": 100, "ny": 100})
        # Reset context
        await client.execute_command("reset_context")
    else:
        print("\n--- Test 8: Skipped (no open windows found for context) ---")

    # Test 9: Apply Window Action (Minimize/Restore)
    if target_window_uuid:
        print("\n--- Test 9: apply_window_action (minimize) ---")
        await client.execute_command("apply_window_action", {"uuid": target_window_uuid, "action": "minimize"})
    else:
        print("\n--- Test 9: Skipped (no open windows found for actions) ---")

    print("\n" + "="*50)
    print("ALL AUTOMATED TESTS EXECUTED")
    print("="*50)

async def run_interactive_mode(client: DesktopDriverTestClient):
    """Start an interactive JSON-RPC command shell."""
    print("\n" + "="*50)
    print("ENTERED INTERACTIVE COMMAND SHELL")
    print("Type JSON-RPC method names and optional params.")
    print("Type 'exit' to quit interactive shell.")
    print("="*50)
    
    loop = asyncio.get_event_loop()
    
    # Preset templates for easy selection
    presets = {
        "1": ("get_desktop_state", {"include_tree": True}),
        "2": ("move_mouse", {"nx": 500, "ny": 500, "zoom": "broad"}),
        "3": ("click", {"nx": 500, "ny": 500, "button": 1}),
        "4": ("fill_text", {"nx": 500, "ny": 500, "text": "Hello Desktop!", "clear_first": True}),
        "5": ("read_selection", {}),
    }

    while True:
        print("\nPresets:")
        for k, v in presets.items():
            print(f"  [{k}] {v[0]} with params {v[1]}")
        print("  [or type your custom command: <method_name> <optional_json_params>]")
        
        user_input = await loop.run_in_executor(None, input, "driver-test> ")
        user_input = user_input.strip()
        
        if not user_input:
            continue
        if user_input.lower() in ("exit", "quit"):
            break

        method = ""
        params = {}

        if user_input in presets:
            method, params = presets[user_input]
        else:
            parts = user_input.split(maxsplit=1)
            method = parts[0]
            if len(parts) > 1:
                try:
                    params = json.loads(parts[1])
                except json.JSONDecodeError as e:
                    print(f"[-] Invalid parameters JSON: {e}")
                    continue
        
        try:
            await client.execute_command(method, params)
        except Exception as e:
            print(f"[-] Error executing command: {e}")

async def main():
    parser = argparse.ArgumentParser(description="Desktop Driver Test Client")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--automated", action="store_true", help="Run automated test suite")
    group.add_argument("--interactive", action="store_true", help="Run interactive shell")
    parser.add_argument("--token", type=str, default="", help="Client token for StartSession")
    
    args = parser.parse_args()

    client = DesktopDriverTestClient()
    
    try:
        await client.connect()
        
        # Start the session and wait for user approval
        authorized = await client.start_session(client_token=args.token)
        if not authorized:
            print("[-] Unable to proceed without session authorization.")
            return

        if args.automated:
            await run_automated_tests(client)
        elif args.interactive:
            await run_interactive_mode(client)

    except Exception as e:
        print(f"\n[-] Unhandled runner exception: {e}")
        import traceback
        traceback.print_exc()
    finally:
        # Stop session if active
        if client.token:
            try:
                await client.stop_session()
            except Exception as e:
                print(f"[-] Error during stop_session: {e}")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[!] Exiting due to keyboard interrupt.")
        sys.exit(0)
