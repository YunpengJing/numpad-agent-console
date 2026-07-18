"""
install.py - one-shot setup for the CTRL100 agent keyboard.

  * installs the Python dependency (hidapi)
  * wires the Claude Code hooks into ~/.claude/settings.json (with a backup)
  * checks for AutoHotkey v2
  * checks the keyboard is reachable

Run:  python install.py
Everything is idempotent - safe to run again. Nothing is pushed anywhere.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "hooks", "cc_hook.py").replace("\\", "/")
SETTINGS = pathlib.Path.home() / ".claude" / "settings.json"
EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse",
          "Notification", "Stop", "SessionEnd"]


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

    cmd = f'python "{HOOK}"'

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


def check_ahk():
    step("checking for AutoHotkey v2")
    for c in (os.path.expandvars(r"%LOCALAPPDATA%\Programs\AutoHotkey\v2\AutoHotkey64.exe"),
              r"C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe",
              os.path.expandvars(r"%PROGRAMFILES%\AutoHotkey\v2\AutoHotkey64.exe")):
        if os.path.exists(c):
            print("  found:", c)
            return
    print("  NOT found. Install it:  winget install AutoHotkey.AutoHotkey")
    print("  (the numpad keys won't work without it; the status LEDs still will.)")


def check_keyboard():
    step("checking the keyboard")
    try:
        import hid
    except Exception:
        print("  hidapi not importable yet; re-run after it installs.")
        return
    found = any(b"&MI_02#" in d["path"] for d in hid.enumerate(0x1EA7, 0x6199))
    print("  CTRL100 detected." if found else
          "  CTRL100 NOT detected - plug it in via USB (VID 1EA7 PID 6199).")


if __name__ == "__main__":
    install_dep()
    wire_hooks()
    check_ahk()
    check_keyboard()
    print("\nDone. Restart the Claude Code desktop app; the daemon auto-starts on")
    print("first session activity. Turn NumLock OFF to use the numpad console.")
