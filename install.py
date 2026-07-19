"""
install.py - one-shot setup for the CTRL100 agent keyboard (Windows + macOS).

  * installs the Python dependencies (hidapi; optional screen deps; pyobjc on macOS)
  * wires the Claude Code hooks into ~/.claude/settings.json (with a backup)
  * checks the platform input layer (AutoHotkey on Windows / pyobjc on macOS)
  * checks the keyboard is reachable

On macOS, run it with the Python you want the daemon to use - a venv - so the hook
launches a python that has the deps (macOS's system Python is externally managed):

    python3 -m venv .venv && .venv/bin/python install.py

On Windows the hook always launches bare `python` from PATH (matching the original
setup, and independent of how you run install.py), so `python install.py` is enough.

Everything is idempotent - safe to run again. Nothing is pushed anywhere.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)                       # so `import devices...` works anywhere
HOOK = os.path.join(HERE, "hooks", "cc_hook.py").replace("\\", "/")
SETTINGS = pathlib.Path.home() / ".claude" / "settings.json"
EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse",
          "Notification", "Stop", "SessionEnd"]
IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"


def step(msg):
    print("\n== " + msg)


def install_dep():
    step("installing Python dependencies")
    try:
        import hid  # noqa: F401
        print("  hidapi already present.")
    except Exception:
        subprocess.run([sys.executable, "-m", "pip", "install", "hidapi"], check=False)
    # optional: the IPS status screen. Non-fatal - the LEDs work without these.
    try:
        import PIL, usb.core, libusb_package  # noqa: F401
        print("  screen dependencies already present.")
    except Exception:
        print("  installing optional screen deps (Pillow, pyusb, libusb-package)...")
        subprocess.run([sys.executable, "-m", "pip", "install",
                        "Pillow", "pyusb", "libusb-package"], check=False)
    # macOS input layer: pyobjc drives the CGEventTap that grabs the numpad.
    if IS_MAC:
        try:
            import Quartz  # noqa: F401
            print("  macOS input-layer deps (pyobjc) already present.")
        except Exception:
            print("  installing macOS input-layer deps (pyobjc)...")
            subprocess.run([sys.executable, "-m", "pip", "install",
                            "pyobjc-framework-Quartz", "pyobjc-framework-Cocoa"],
                           check=False)


def wire_hooks():
    step("wiring Claude Code hooks into " + str(SETTINGS))
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    data = {}
    if SETTINGS.exists():
        try:
            data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        shutil.copy(SETTINGS, str(SETTINGS) + ".bak")
        print("  backed up existing settings to settings.json.bak")

    # Pin the interpreter install.py was run with, on both platforms, so the daemon
    # runs on a python that (a) has the deps and (b) can read the Claude app's
    # session store for the sidebar order. On Windows this must NOT be the sandboxed
    # Store python (it's denied that folder) - run install.py with a python.org build.
    cmd = f'"{sys.executable}" "{HOOK}"'

    def entry(matcher=None):
        e = {"hooks": [{"type": "command", "command": cmd}]}
        if matcher:
            e["matcher"] = matcher
        return [e]

    data.setdefault("hooks", {})
    for ev in EVENTS:
        data["hooks"][ev] = entry("*") if ev == "PreToolUse" else entry()
    SETTINGS.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print("  hooks installed. Restart Claude Code for them to load.")


def check_input_layer():
    if IS_WIN:
        step("checking for AutoHotkey v2")
        for c in (os.path.expandvars(r"%LOCALAPPDATA%\Programs\AutoHotkey\v2\AutoHotkey64.exe"),
                  r"C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe",
                  os.path.expandvars(r"%PROGRAMFILES%\AutoHotkey\v2\AutoHotkey64.exe")):
            if os.path.exists(c):
                print("  found:", c)
                return
        print("  NOT found. Install it:  winget install AutoHotkey.AutoHotkey")
        print("  (the numpad keys won't work without it; the status LEDs still will.)")
    elif IS_MAC:
        step("checking the macOS input layer (pyobjc CGEventTap)")
        try:
            import Quartz  # noqa: F401
            print("  pyobjc present.")
        except Exception:
            print("  pyobjc NOT importable yet; re-run after the deps install.")
        print("  macOS needs two permissions for the app that runs the daemon")
        print("  (System Settings > Privacy & Security):")
        print("   - Input Monitoring  - to drive the keyboard LEDs over HID")
        print("   - Accessibility     - to intercept the numpad keys (numpad_mac.py)")
    else:
        step("input layer")
        print(f"  no numpad input layer for platform {sys.platform!r}; LEDs/screen only.")


def check_keyboard():
    step("checking the keyboard")
    try:
        import devices.ctrl100 as device
    except Exception as e:
        print("  could not import the device layer yet:", e)
        return
    try:
        leds = device.make_leds().open()   # uses the cross-platform interface picker
        leds.close()
        print("  CTRL100 detected - LED interface opened OK.")
    except Exception as e:
        print("  CTRL100 LED interface not available:", e)
        print("  plug it in via USB (VID 1EA7 PID 6199)" +
              ("; grant Input Monitoring when macOS prompts, then re-run." if IS_MAC else "."))


if __name__ == "__main__":
    install_dep()
    wire_hooks()
    check_input_layer()
    check_keyboard()
    print("\nDone. Restart the Claude Code desktop app; the daemon auto-starts on")
    print("first session activity.")
    if IS_WIN:
        print("Turn NumLock OFF to use the numpad console.")
    elif IS_MAC:
        print("Press the NumLock/Clear key (top-left of the numpad) to toggle the")
        print("console on/off. Grant Input Monitoring + Accessibility when prompted.")
