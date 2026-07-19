"""
controls.numpad_mac - the macOS numpad input layer (pure-Python CGEventTap).

The mac counterpart of numpad.ahk. A Quartz event tap grabs the CTRL100 numpad
keys; while the console is switched on it swallows them and forwards them to the
daemon, and while it's off everything passes through and the numpad types numbers.

SAFETY (why this file is written the way it is): a modifying session event tap
freezes ALL keyboard + mouse input if its callback is slow or blocks. So the
callback here does the ABSOLUTE MINIMUM - decide swallow vs pass-through and drop
a message on a queue - and NEVER does HTTP, spawns a subprocess, or synthesizes
keys. A worker thread drains the queue and POSTs to the daemon; the daemon (which
has no event tap and so can't freeze input) performs the app focus + Cmd-shortcut.
Run with --seconds N during testing so the tap auto-releases even if something
goes wrong (no reboot needed).

macOS has no readable NumLock, so the NumLock/Clear key (keycode 71) is the mode
toggle: it flips console mode, is always swallowed, and is pushed to the daemon.

Console-mode key -> forwarded to the daemon, which acts on it:
  1-6  -> POST /key -> daemon focuses Claude + Cmd+<n> (jump to session)
  0    -> POST /key -> daemon focuses Claude + Cmd+D  (toggle voice)
  Enter-> passes through (sends the message)
  7 8 9 . / * - +  -> POST /key only (reserved / approvals)

Auto-launched by controls/hotkeys.spawn() with the daemon's venv python (has
pyobjc). Needs Accessibility (a modifying tap) + the daemon on 127.0.0.1:9333.
Test standalone:  python controls/numpad_mac.py --seconds 45
"""
import argparse
import json
import os
import queue
import socket
import sys
import threading
import time
import urllib.request

import Quartz
from Quartz import (
    CGEventTapCreate, CGEventGetIntegerValueField, CGEventTapEnable,
    CFMachPortCreateRunLoopSource, CFRunLoopAddSource, CFRunLoopGetCurrent,
    CFRunLoopRunInMode, kCFRunLoopDefaultMode,
    kCGSessionEventTap, kCGHeadInsertEventTap, kCGEventTapOptionDefault,
    kCGEventKeyDown, kCGEventKeyUp, kCGKeyboardEventKeycode,
)

HOST, PORT = "127.0.0.1", 9333
DAEMON = f"http://{HOST}:{PORT}"
LOCK_PORT = 9334

# macOS keycodes for the CTRL100 numpad (captured in Phase 0).
KC_NUMLOCK = 71                     # top-left NumLock/Clear key -> mode toggle
KC_ENTER = 76                       # numpad Enter -> pass through (send)
SESSION_KC = {83: "1", 84: "2", 85: "3", 86: "4", 87: "5", 88: "6"}
KC_MIC = 82                         # 0 -> voice
OTHER_KC = {89: "7", 91: "8", 92: "9", 65: ".", 75: "/", 67: "*", 78: "-", 69: "+"}
CONSUMED_KC = set(SESSION_KC) | {KC_MIC} | set(OTHER_KC)

console_mode = False                # default OFF (passthrough) - never hijack on start
_tap = None
_outq = queue.Queue(maxsize=256)    # (path, payload) messages for the worker thread


# ---- worker thread: the ONLY place that talks to the daemon (never the tap) ----

def _worker():
    while True:
        path, payload = _outq.get()
        try:
            req = urllib.request.Request(
                DAEMON + path, data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=0.5).read()
        except Exception:
            pass


def _enqueue(path, payload):
    try:
        _outq.put_nowait((path, payload))
    except queue.Full:
        pass                        # never block the tap callback


# ---- the event tap callback: minimal, non-blocking, crash-safe ----------------

def _callback(proxy, etype, event, refcon):
    try:
        # macOS disabled the tap (slow callback / secure input): re-enable it.
        if etype not in (kCGEventKeyDown, kCGEventKeyUp):
            if int(etype) in (int(Quartz.kCGEventTapDisabledByTimeout),
                              int(Quartz.kCGEventTapDisabledByUserInput)):
                CGEventTapEnable(_tap, True)
            return event

        kc = int(CGEventGetIntegerValueField(event, kCGKeyboardEventKeycode))
        down = (etype == kCGEventKeyDown)

        # NumLock/Clear: mode toggle. Always swallowed, in either mode.
        if kc == KC_NUMLOCK:
            if down:
                global console_mode
                console_mode = not console_mode
                _enqueue("/mode", {"console": console_mode})
                print(f"[numpad_mac] console {'ON' if console_mode else 'OFF'}",
                      flush=True)
            return None

        # Passthrough: everything types normally.
        if not console_mode:
            return event

        # Console mode: Enter still passes through so you can send the message.
        if kc == KC_ENTER:
            return event

        # Numpad keys we own -> forward to the daemon (which does the OS action).
        if kc in CONSUMED_KC:
            if down:
                if kc in SESSION_KC:
                    _enqueue("/key", {"key": SESSION_KC[kc]})
                elif kc == KC_MIC:
                    _enqueue("/key", {"key": "0"})
                else:
                    _enqueue("/key", {"key": OTHER_KC[kc]})
            return None             # swallow both down and up

        # Any other key (letters, main row, our own daemon-synthesized Cmd+n) passes
        # through untouched.
        return event
    except Exception:
        # Never let a callback error swallow input or stall the tap.
        return event


# ---- lifecycle: single instance, daemon watchdog, optional auto-exit ----------

def _single_instance_lock():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((HOST, LOCK_PORT))
    except OSError:
        print("[numpad_mac] another instance is already running; exiting.", flush=True)
        sys.exit(0)
    return s


def _daemon_watchdog():
    misses = 0
    was_down = False
    while True:
        time.sleep(5)
        try:
            socket.create_connection((HOST, PORT), timeout=0.3).close()
            if was_down:
                # The daemon came back after being unreachable - almost always a
                # restart (idle self-shutdown, crash, manual). A fresh daemon defaults
                # console mode to OFF (controls/hotkeys._console_mode) and can't query
                # us, so we (the authoritative owner of the toggle) re-push it; without
                # this the daemon would think the console is OFF while we keep swallowing
                # the numpad keys, wedging the numpad until the user double-presses
                # NumLock/Clear. One-shot on reconnect, so it never resets idle-shutdown.
                _enqueue("/mode", {"console": console_mode})
            was_down = False
            misses = 0
        except OSError:
            misses += 1
            was_down = True
        if misses >= 3:            # ~15s with no daemon -> don't leave an orphan tap
            print("[numpad_mac] daemon gone; exiting.", flush=True)
            os._exit(0)


def _auto_exit(seconds):
    time.sleep(seconds)
    print(f"[numpad_mac] auto-exit after {seconds}s (test safety).", flush=True)
    os._exit(0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=0,
                    help="force-exit after N seconds (test safety; 0 = run forever)")
    args = ap.parse_args()

    global _tap
    lock = _single_instance_lock()   # noqa: F841 - held for process lifetime

    mask = (1 << kCGEventKeyDown) | (1 << kCGEventKeyUp)
    _tap = CGEventTapCreate(kCGSessionEventTap, kCGHeadInsertEventTap,
                            kCGEventTapOptionDefault, mask, _callback, None)
    if not _tap:
        print("[numpad_mac] could not create the event tap - grant Accessibility to "
              "the app that runs the daemon (System Settings > Privacy & Security > "
              "Accessibility), then restart. Numpad keys won't work until then.",
              flush=True)
        sys.exit(3)

    src = CFMachPortCreateRunLoopSource(None, _tap, 0)
    CFRunLoopAddSource(CFRunLoopGetCurrent(), src, kCFRunLoopDefaultMode)
    CGEventTapEnable(_tap, True)

    threading.Thread(target=_worker, daemon=True).start()
    _enqueue("/mode", {"console": console_mode})   # sync initial mode
    threading.Thread(target=_daemon_watchdog, daemon=True).start()
    if args.seconds > 0:
        threading.Thread(target=_auto_exit, args=(args.seconds,), daemon=True).start()
    print(f"[numpad_mac] event tap live (console OFF). NumLock/Clear toggles the "
          f"console; 1-6 jump, 0 voice, Enter sends."
          + (f" auto-exit in {args.seconds}s." if args.seconds else ""), flush=True)

    while True:
        CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.5, False)


if __name__ == "__main__":
    main()
