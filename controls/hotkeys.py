"""
controls.hotkeys - the OS input layer.

Launches the AutoHotkey numpad layer (which grabs the numpad only while NumLock
is off and POSTs keypresses to the daemon) and reads the live NumLock state,
which decides when the console owns the keyboard vs. hands it back to typing.

Windows-specific; the rest of the system doesn't care how keys arrive.
"""
import ctypes
import os
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
AHK_SCRIPT = os.path.join(HERE, "numpad.ahk")

_user32 = ctypes.WinDLL("user32")


def numlock_on():
    """True when NumLock is ON (numpad types numbers). When ON the console hands
    the keyboard back to its normal firmware effect and stays out of the way."""
    return bool(_user32.GetKeyState(0x90) & 1)


def _find_ahk():
    for c in (os.path.expandvars(r"%LOCALAPPDATA%\Programs\AutoHotkey\v2\AutoHotkey64.exe"),
              r"C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe",
              os.path.expandvars(r"%PROGRAMFILES%\AutoHotkey\v2\AutoHotkey64.exe")):
        if os.path.exists(c):
            return c
    return None


def spawn_ahk():
    """Launch the hotkey layer. #SingleInstance Force makes this idempotent."""
    exe = _find_ahk()
    if not exe:
        print("AutoHotkey v2 not found; hotkey layer not started (keys won't work).")
        return
    try:
        subprocess.Popen([exe, AHK_SCRIPT],
                         creationflags=0x00000008 | 0x00000200, close_fds=True)
        print("hotkey layer launched.")
    except Exception as e:
        print(f"could not launch hotkey layer: {e}")
