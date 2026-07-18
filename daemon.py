"""
daemon.py - the orchestrator. Wires the four layers together and serves the
local HTTP API; it contains no device, protocol, or agent specifics itself.

  source   sources.claude_code   hook events  -> neutral state updates
  state    core.state            the neutral SessionStore (single source of truth)
  sinks    sinks.leds / .screen  render state onto the keyboard LEDs / IPS screen
  controls controls.hotkeys      the AHK numpad layer + NumLock gating

Swap devices via devices/, protocols via protocols/, the agent via sources/ -
none of that touches this file.

Endpoints (127.0.0.1):
  POST /hook   Claude Code hook events. A mutating PreToolUse BLOCKS the response
               until +/- is pressed (only with --enforce), then returns
               {"decision": "allow"|"deny"}. Default mode never blocks.
  POST /key    a numpad keypress from the AHK layer: {"key": "1".."6"|"+"|"-"|"."}
  GET  /state  JSON snapshot (debugging)

Run:  python daemon.py            (--no-leds to run headless; --enforce to gate)
"""
import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import devices.ctrl100 as device
from controls import hotkeys
from core.state import SessionStore
from sinks.leds import LedSink
from sinks.screen import ScreenSink
from sources.claude_code import ClaudeCodeSource

HOST, PORT = "127.0.0.1", 9333
APPROVAL_TIMEOUT = 600       # seconds Claude Code waits on a blocking hook
SCREEN_MIN_INTERVAL = 2.0    # rate-limit full-frame screen uploads


def on_key(store, key):
    if key in device.SESSION_KEYS:
        store.select_slot(device.SESSION_KEYS.index(key))   # slot = position in the device's key list
    elif key == "+":
        store.resolve("allow")
    elif key == "-":
        store.resolve("deny")
    elif key == ".":
        store.jump_waiting()
    return {"ok": True}


def make_handler(store, source):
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
                self._json(200, store.snapshot())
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
                pending = source.handle(ev)
                if pending is not None:
                    got = pending.event.wait(APPROVAL_TIMEOUT)
                    self._json(200, {"decision": pending.decision if got else "deny"})
                else:
                    self._json(200, {"ok": True})
            elif self.path == "/key":
                self._json(200, on_key(store, ev.get("key", "")))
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

    store = SessionStore()
    source = ClaudeCodeSource(store, auto_allow_all=not args.enforce)

    # -- keyboard LEDs (optional) ------------------------------------------
    led_sink = None
    if not args.no_leds:
        try:
            led_sink = LedSink(device.make_leds().open(), device)
            print("keyboard connected.")
        except Exception as e:
            print(f"keyboard LEDs not available ({e}); running without them.")
    hotkeys.spawn_ahk()   # auto-launch the numpad hotkey layer (idempotent)

    # -- IPS screen (optional) ---------------------------------------------
    screen_sink = ScreenSink(device.make_screen().open(), device.SCREEN_W, device.SCREEN_H)
    if screen_sink.ok:
        print("screen connected.")
    else:
        print("screen not available (no device or missing Pillow/pyusb); running without it.")

    stop = threading.Event()

    # LED animator - drives the keys only while NumLock is OFF (console layer).
    # When NumLock is ON the numpad types numbers and we release the keyboard to
    # its own firmware effect; state keeps tracking in the background regardless.
    def animate():
        frame = 0
        painting = False
        while not stop.is_set():
            try:
                if hotkeys.numlock_on():
                    if painting:
                        led_sink.restore()
                        painting = False
                else:
                    if not painting:
                        led_sink.enter()
                        painting = True
                    led_sink.render(store, frame)
                    frame += 1
            except Exception as e:
                # a transient HID error (unplug, sleep/resume, interface grabbed)
                # must not kill the loop; drop to not-painting and retry next tick
                painting = False
                print(f"[leds] {e}", flush=True)
                time.sleep(0.5)
            time.sleep(1 / 20.0)
    anim_t = None
    if led_sink:
        anim_t = threading.Thread(target=animate, daemon=True)
        anim_t.start()

    # screen updater - repaint on change only (the ~1.6s upload plus the throttle
    # keep the rate sane). Keyed on (name, status) rows so pure selection changes,
    # which the panel doesn't show, don't trigger a needless upload.
    def screen_loop():
        last = None
        while not stop.is_set():
            store.dirty.wait(timeout=5)
            store.dirty.clear()
            time.sleep(0.4)             # let a burst of events settle
            store.dirty.clear()
            rows, total = store.rows(limit=4)
            key = (tuple((n, s) for n, s, _ in rows), total)
            if key != last:
                screen_sink.push(store, limit=4)
                last = key
                time.sleep(SCREEN_MIN_INTERVAL)
    if screen_sink.ok:
        store.dirty.set()               # paint once on startup
        threading.Thread(target=screen_loop, daemon=True).start()

    # interrupt watchdog - an ESC interrupt fires no Stop hook, so a "thinking"
    # session would stay lit forever; reconcile it against the transcript.
    def watchdog():
        while not stop.is_set():
            time.sleep(2.0)
            try:
                source.reconcile()
            except Exception as e:
                print(f"[watchdog] {e}", flush=True)
    threading.Thread(target=watchdog, daemon=True).start()

    srv = ThreadingHTTPServer((HOST, PORT), make_handler(store, source))
    print(f"daemon listening on http://{HOST}:{PORT}  (POST /hook, POST /key, GET /state)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        if anim_t:
            anim_t.join(timeout=1.0)   # let the animator finish its cycle before we close the device
        if led_sink:
            led_sink.restore()
            led_sink.leds.close()
        if screen_sink.ok:
            screen_sink.screen.close()
        print("stopped, keyboard restored.")


if __name__ == "__main__":
    main()
