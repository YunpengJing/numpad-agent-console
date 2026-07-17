"""
daemon.py - the brain of the CTRL100 agent keyboard.

Receives Claude Code hook events over HTTP, tracks per-session state, paints the
numpad status LEDs (via ctrl100_leds), and handles blocking tool approvals that
are answered by pressing +/- on the keyboard.

Endpoints (all on 127.0.0.1):
  POST /hook   Claude Code hook events. For a permission request it BLOCKS the
               response until the user presses +/- (or it times out), then returns
               {"decision": "allow"|"deny"}.
  POST /key    a numpad keypress from the AHK layer: {"key": "1".."6"|"+"|"-"|...}
  GET  /state  JSON snapshot (debugging)

Run:  python daemon.py         (add --no-leds to run without the keyboard attached)
"""
import argparse
import ctypes
import json
import math
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import ctrl100_leds as L

HERE = os.path.dirname(os.path.abspath(__file__))

HOST, PORT = "127.0.0.1", 9333
APPROVAL_TIMEOUT = 600         # seconds Claude Code waits on a hook

_user32 = ctypes.WinDLL("user32")


def numlock_on():
    """True when NumLock is ON (numpad typing numbers). When ON we hand the
    keyboard back to its normal effect and stay out of the way entirely."""
    return bool(_user32.GetKeyState(0x90) & 1)


AHK_SCRIPT = os.path.join(HERE, "numpad.ahk")


def _find_ahk():
    for c in (os.path.expandvars(r"%LOCALAPPDATA%\Programs\AutoHotkey\v2\AutoHotkey64.exe"),
              r"C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe",
              os.path.expandvars(r"%PROGRAMFILES%\AutoHotkey\v2\AutoHotkey64.exe")):
        if os.path.exists(c):
            return c
    return None


def _spawn_ahk():
    """Launch the hotkey layer. #SingleInstance Force makes this idempotent."""
    import subprocess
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

# ---- session status model -------------------------------------------------
EMPTY, IDLE, THINKING, WAIT_APPROVAL, WAIT_INPUT, DONE, ERROR = (
    "empty", "idle", "thinking", "wait_approval", "wait_input", "done", "error")

STATUS_COLOR = {
    EMPTY: L.BLACK, IDLE: L.WHITE, THINKING: L.BLUE,
    WAIT_APPROVAL: L.AMBER, WAIT_INPUT: L.AMBER, DONE: L.GREEN, ERROR: L.RED,
}
PULSE = {THINKING, WAIT_APPROVAL, WAIT_INPUT}     # statuses that breathe

# tools that never need keyboard approval (read-only) -> auto-allowed silently
AUTO_ALLOW = {"Read", "Grep", "Glob", "NotebookRead", "TodoWrite", "Task",
              "WebFetch", "WebSearch", "BashOutput", "ToolSearch"}


class Pending:
    def __init__(self):
        self.event = threading.Event()
        self.decision = "deny"     # default-safe if it times out


class Brain:
    def __init__(self, leds, auto_allow_all=False):
        self.leds = leds
        self.auto_allow_all = auto_allow_all   # never block (watch-only mode)
        self.lock = threading.RLock()
        # sessions ordered newest-first, mirroring the app sidebar:
        #   order[0] = sidebar #1 = numpad key 1 = Ctrl+1, and so on.
        self.sess = {}       # sid -> {"status", "cwd", "pending"}
        self.order = []      # sids, newest first
        self.selected = None # selected sid (survives reordering)

    def _touch(self, sid, cwd=None):
        """Return the session record, creating it at the top if new."""
        if sid not in self.sess:
            self.sess[sid] = {"status": IDLE, "cwd": cwd, "pending": None}
            self.order.insert(0, sid)
        if cwd:
            self.sess[sid]["cwd"] = cwd
        return self.sess[sid]

    def _bump(self, sid):
        """Move a session to the top, mirroring the app sidebar's sort-by-recency:
        whenever a session gets a new message it jumps to position 1."""
        if sid in self.order:
            self.order.remove(sid)
        self.order.insert(0, sid)

    # -- hook handling ------------------------------------------------------
    def on_hook(self, ev):
        """Update state from a Claude Code hook event. Returns a Pending if this
        call must block for an approval, else None."""
        name = ev.get("hook_event_name", "")
        sid = ev.get("session_id") or "unknown"
        with self.lock:
            s = self._touch(sid, ev.get("cwd"))

            if name == "SessionStart":
                s["status"] = IDLE
            elif name == "UserPromptSubmit":
                s["status"] = THINKING
                self.selected = sid          # sending a message = you're focused here
                                             # -> this session pulses (follows it across reorders)
            elif name == "PreToolUse":
                tool = ev.get("tool_name", "")
                p = Pending()
                if self.auto_allow_all or tool in AUTO_ALLOW:
                    s["status"] = THINKING
                    p.decision = "allow"
                    p.event.set()            # resolves instantly, no wait
                else:
                    s["status"] = WAIT_APPROVAL
                    s["pending"] = p
                return p
            elif name in ("Notification",):
                msg = (ev.get("message") or "") + (ev.get("matcher") or "")
                if "permission" in msg.lower() or ev.get("permission_request"):
                    s["status"] = WAIT_APPROVAL
                else:
                    s["status"] = WAIT_INPUT
            elif name == "PermissionRequest":
                s["status"] = WAIT_APPROVAL
                p = Pending()
                s["pending"] = p
                return p
            elif name in ("Stop",):
                s["status"] = DONE
            elif name in ("StopFailure",):
                s["status"] = ERROR
            elif name in ("SessionEnd",):
                self.sess.pop(sid, None)
                if sid in self.order:
                    self.order.remove(sid)
                if self.selected == sid:
                    self.selected = None
                return None
            # message-boundary events reorder the session to the top, exactly
            # like the app sidebar's sort-by-recency (last-message-time).
            if name in ("SessionStart", "UserPromptSubmit", "Stop", "StopFailure"):
                self._bump(sid)
            return None

    # -- keypress handling --------------------------------------------------
    def on_key(self, key):
        with self.lock:
            if key in ("1", "2", "3", "4", "5", "6"):
                i = int(key) - 1
                if i < len(self.order):
                    sid = self.order[i]
                    self.selected = sid                 # the app jump (Ctrl+N) is
                    if self.sess[sid]["status"] == DONE:  # done by AHK; here we
                        self.sess[sid]["status"] = IDLE   # select + mark read
            elif key == "+":
                self._resolve("allow")
            elif key == "-":
                self._resolve("deny")
            elif key == ".":
                self._jump_waiting()
        return {"ok": True}

    def _resolve(self, decision):
        sid = self.selected
        if sid is None or self.sess.get(sid, {}).get("pending") is None:
            waits = [x for x in self.order if self.sess[x].get("pending")]
            if len(waits) == 1:
                sid = waits[0]
        s = self.sess.get(sid) if sid else None
        if s and s.get("pending"):
            p = s["pending"]
            p.decision = decision
            p.event.set()
            s["pending"] = None
            s["status"] = THINKING if decision == "allow" else IDLE

    def _jump_waiting(self):
        waits = [x for x in self.order
                 if self.sess[x]["status"] in (WAIT_APPROVAL, WAIT_INPUT)]
        if waits:
            self.selected = waits[0]

    # -- rendering ----------------------------------------------------------
    def render(self, frame):
        """Status colour lives ONLY on the 6 session keys, ordered newest-first
        to mirror the app sidebar (key 1 = sidebar #1). The selected session
        pulses; command keys are never status-lit."""
        if not self.leds:
            return
        with self.lock:
            for i, key in enumerate(L.SESSION_KEYS):
                sid = self.order[i] if i < len(self.order) else None
                if sid is None:
                    self.leds.set_key(key, L.BLACK)
                    continue
                st = self.sess[sid]["status"]
                base = STATUS_COLOR[st]
                if sid == self.selected and st != EMPTY:
                    f = 0.1 + 0.9 * (0.5 + 0.5 * math.sin(frame * 0.25))
                    col = tuple(int(c * f) for c in base)
                else:
                    col = base
                self.leds.set_key(key, col)


def make_handler(brain):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/state":
                with brain.lock:
                    slots = []
                    for i in range(6):
                        sid = brain.order[i] if i < len(brain.order) else None
                        slots.append(None if sid is None else
                                     {"sid": sid[:8], "status": brain.sess[sid]["status"],
                                      "sel": sid == brain.selected})
                    snap = {"slots": slots, "selected": brain.selected}
                self._json(200, snap)
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(n) if n else b"{}"
            try:
                ev = json.loads(raw or b"{}")
            except Exception:
                ev = {}
            if self.path == "/hook":
                pending = brain.on_hook(ev)
                if pending is not None:
                    got = pending.event.wait(APPROVAL_TIMEOUT)
                    decision = pending.decision if got else "deny"
                    self._json(200, {"decision": decision})
                else:
                    self._json(200, {"ok": True})
            elif self.path == "/key":
                self._json(200, brain.on_key(ev.get("key", "")))
            else:
                self._json(404, {"error": "not found"})
    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-leds", action="store_true")
    ap.add_argument("--enforce", action="store_true",
                    help="also gate tool approvals on +/- keypress "
                         "(default: lights only, never blocks anything)")
    args = ap.parse_args()

    leds = None
    if not args.no_leds:
        leds = L.Ctrl100().open()
        print("keyboard connected.")

    brain = Brain(leds, auto_allow_all=not args.enforce)
    _spawn_ahk()   # auto-launch the numpad hotkey layer (idempotent)

    # animator thread - only drives the LEDs while NumLock is OFF (console layer).
    # When NumLock is ON the numpad types numbers and we release the keyboard to
    # its own firmware effect; state keeps tracking in the background regardless.
    stop = threading.Event()

    def animate():
        frame = 0
        painting = False           # are we currently in direct mode / painting?
        while not stop.is_set():
            if numlock_on():
                if painting:
                    leds.restore()
                    painting = False
            else:
                if not painting:
                    leds.enter_direct()
                    leds.clear()
                    painting = True
                brain.render(frame)
                frame += 1
            time.sleep(1 / 20.0)
    if leds:
        threading.Thread(target=animate, daemon=True).start()

    srv = ThreadingHTTPServer((HOST, PORT), make_handler(brain))
    print(f"daemon listening on http://{HOST}:{PORT}  (POST /hook, POST /key, GET /state)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        if leds:
            time.sleep(0.1)
            leds.restore()
            leds.close()
        print("stopped, keyboard restored.")


if __name__ == "__main__":
    main()
