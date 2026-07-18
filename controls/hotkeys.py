"""
controls.hotkeys - the OS input layer, cross-platform.

Two responsibilities, both platform-specific, behind one small API so the daemon
stays OS-agnostic:

  * spawn() launches the numpad input layer for this OS - Windows: the AutoHotkey
    script (numpad.ahk); macOS: the CGEventTap layer (numpad_mac.py). Either one
    grabs the numpad keys and POSTs them to the daemon's /key endpoint.
  * passthrough() tells the daemon when to hand the keyboard back to normal typing
    and stop painting the LEDs. On Windows that is the live NumLock state. macOS
    has no readable NumLock, so the input layer owns a "console mode" toggle and
    pushes it to the daemon (POST /mode -> set_mode()); passthrough() reads that
    cached value.

The rest of the system doesn't care how keys arrive or how the mode is decided.
"""
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
AHK_SCRIPT = os.path.join(HERE, "numpad.ahk")
MAC_SCRIPT = os.path.join(HERE, "numpad_mac.py")
MAC_APP_BUNDLE = "com.anthropic.claudefordesktop"   # /Applications/Claude.app

if sys.platform == "win32":
    import ctypes
    _user32 = ctypes.WinDLL("user32")

# macOS/other: the input layer pushes the console-mode flag here via set_mode().
# Default False (passthrough) so an auto-started daemon never silently hijacks the
# numpad - the numpad types numbers until the user presses NumLock/Clear to opt into
# the console (matching the Windows "NumLock ON = numbers" default). The screen still
# shows status regardless; only the LEDs wait for the console to be switched on.
_console_mode = False


def passthrough():
    """True when the numpad is acting as a plain numpad (types numbers) and the
    console should hand the keyboard back and stop painting the LEDs."""
    if sys.platform == "win32":
        # NumLock ON = numpad types numbers = hand the keyboard back.
        return bool(_user32.GetKeyState(0x90) & 1)
    # macOS/other: hand back whenever console mode is off.
    return not _console_mode


def set_mode(console_on):
    """Set whether the console owns the numpad. Pushed by the macOS input layer
    through the daemon's POST /mode. No-op path on Windows, where NumLock is read
    directly and this cached flag is never consulted."""
    global _console_mode
    _console_mode = bool(console_on)


# --- macOS: focus the app + send a Cmd-shortcut ------------------------------
# On Windows the AHK layer does the jump/voice itself, so jump_to()/voice_toggle()
# are no-ops there. On macOS the input tap stays deliberately minimal (it only
# swallows keys + POSTs /key, never spawns anything - that is what froze input in
# an earlier build), so the DAEMON performs the app activation + keystroke here,
# in-process via Quartz (no osascript/System Events, hence no extra TCC prompt).

# char -> macOS virtual keycode for the digits we jump with + 'd' for voice.
_MAC_CHAR_KC = {"1": 18, "2": 19, "3": 20, "4": 21, "5": 23, "6": 22,
                "7": 26, "8": 28, "9": 25, "0": 29, "d": 2}

# Import pyobjc + build the event source ONCE at load, not per keypress, so the
# first jump isn't slowed by importing Quartz/AppKit. Absent/failed -> no-op jump.
if sys.platform == "darwin":
    try:
        import Quartz
        import AppKit
        _MAC_EVSRC = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        # warm up the Quartz paths at startup (their first calls cost ~80ms total)
        # so even the first jump is instant, not just the ones after.
        Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
        _we = Quartz.CGEventCreateKeyboardEvent(_MAC_EVSRC, 0, True)  # create only, not posted
        Quartz.CGEventSetFlags(_we, Quartz.kCGEventFlagMaskCommand)
    except Exception:
        Quartz = AppKit = _MAC_EVSRC = None
else:
    Quartz = AppKit = _MAC_EVSRC = None


def _frontmost_bundle():
    """Bundle id of the frontmost app, read from the window server so it's accurate
    from a background thread. NSWorkspace.frontmostApplication() caches its value
    without a run loop, so a daemon thread polling it sees a stale answer; the
    window-server list does not. Needs no extra permission - the owner PID and layer
    come back without Screen Recording (only window titles would need it)."""
    try:
        wins = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly
            | Quartz.kCGWindowListExcludeDesktopElements,
            Quartz.kCGNullWindowID)
        for w in wins:                         # front-to-back order
            if w.get("kCGWindowLayer", 1) == 0:  # 0 = a normal app window
                app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(
                    w.get("kCGWindowOwnerPID"))
                return app.bundleIdentifier() if app is not None else None
        return None
    except Exception:
        return None


def _mac_focus():
    """Bring Claude to the front, returning True once it's really frontmost.

    NSRunningApplication.activate() is silently ignored from a background process
    on recent macOS, so we go through LaunchServices (`open -b <bundle>`) and then
    wait for the app to really become frontmost - the equivalent of AutoHotkey's
    WinActivate + WinWaitActive. Returns fast when Claude is already frontmost.
    """
    if _frontmost_bundle() == MAC_APP_BUNDLE:
        return True
    try:
        subprocess.run(["open", "-b", MAC_APP_BUNDLE], timeout=2,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    deadline = time.time() + 1.0
    while time.time() < deadline:
        if _frontmost_bundle() == MAC_APP_BUNDLE:
            time.sleep(0.03)                   # let the window settle before typing
            return True
        time.sleep(0.02)
    return _frontmost_bundle() == MAC_APP_BUNDLE


def _mac_focus_and_key(char):
    if Quartz is None or AppKit is None:
        return
    kc = _MAC_CHAR_KC.get(char)
    if kc is None:
        return
    try:
        if not _mac_focus():
            return                             # couldn't focus Claude; don't send the shortcut elsewhere
        for is_down in (True, False):          # Cmd+<key> down then up
            e = Quartz.CGEventCreateKeyboardEvent(_MAC_EVSRC, kc, is_down)
            Quartz.CGEventSetFlags(e, Quartz.kCGEventFlagMaskCommand)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, e)
    except Exception as ex:
        print(f"[hotkeys] mac keystroke failed: {ex}", flush=True)


def jump_to(n):
    """Bring the agent app to the front and jump to session n (Cmd+<n>). No-op on
    Windows (the AHK layer already did it); on macOS the daemon drives it in a
    background thread so the HTTP handler returns immediately."""
    if sys.platform == "darwin":
        threading.Thread(target=_mac_focus_and_key, args=(str(n),), daemon=True).start()


def voice_toggle():
    """Bring the agent app to the front and toggle voice (Cmd+D). No-op on Windows."""
    if sys.platform == "darwin":
        threading.Thread(target=_mac_focus_and_key, args=("d",), daemon=True).start()


def _find_ahk():
    for c in (os.path.expandvars(r"%LOCALAPPDATA%\Programs\AutoHotkey\v2\AutoHotkey64.exe"),
              r"C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe",
              os.path.expandvars(r"%PROGRAMFILES%\AutoHotkey\v2\AutoHotkey64.exe")):
        if os.path.exists(c):
            return c
    return None


def _spawn_win():
    """#SingleInstance Force in the script makes this idempotent."""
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


def _spawn_mac():
    if not os.path.exists(MAC_SCRIPT):
        print("macOS input layer (controls/numpad_mac.py) not present; numpad keys "
              "won't work yet, but the LEDs/screen still run.")
        return
    try:
        # sys.executable is the daemon's own interpreter - the venv python that has
        # pyobjc - so the tap layer gets the right deps. Detach it from the daemon.
        subprocess.Popen([sys.executable, MAC_SCRIPT], start_new_session=True,
                         close_fds=True)
        print("macOS input layer launched.")
    except Exception as e:
        print(f"could not launch macOS input layer: {e}")


def spawn():
    """Launch the numpad input layer for this OS (idempotent where the layer
    enforces a single instance)."""
    if sys.platform == "win32":
        _spawn_win()
    elif sys.platform == "darwin":
        _spawn_mac()
    else:
        print(f"no numpad input layer for platform {sys.platform!r}; "
              "LEDs/screen still run.")
