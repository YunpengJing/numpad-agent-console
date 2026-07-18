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
import sys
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

    try:
        sys.stdout.reconfigure(line_buffering=True)   # keep daemon.log live under pythonw
    except Exception:
        pass

    store = SessionStore()
    source = ClaudeCodeSource(store, auto_allow_all=not args.enforce)

    # -- keyboard LEDs (optional) ------------------------------------------
    # Construct the sink even if the board isn't plugged in yet: the animate loop
    # (re)connects on its own, so hot-plugging the keyboard just works.
    leds = None if args.no_leds else device.make_leds()
    if leds is not None:
        try:
            leds.open()
            print("keyboard connected.")
        except Exception as e:
            print(f"keyboard not connected yet ({e}); will attach when plugged in.")
    led_sink = LedSink(leds, device) if leds is not None else None
    hotkeys.spawn_ahk()   # auto-launch the numpad hotkey layer (idempotent)

    # -- IPS screen (optional) ---------------------------------------------
    screen_sink = ScreenSink(device.make_screen().open(), device.SCREEN_W, device.SCREEN_H)
    if screen_sink.ok:
        print("screen connected.")
    elif screen_sink.can_run:
        print("screen not connected yet; will attach when plugged in.")
    else:
        print("screen support off (missing Pillow/pyusb).")

    stop = threading.Event()

    # LED animator - self-healing: (re)connects the keyboard on plug-in / after an
    # unplug, and drives the keys only while NumLock is OFF (console layer). When
    # NumLock is ON we release the keyboard to its own firmware effect; state keeps
    # tracking in the background regardless.
    def animate():
        frame = 0
        painting = False
        next_retry = 0.0
        while not stop.is_set():
            try:
                if not leds.connected:
                    painting = False
                    now = time.time()
                    if now >= next_retry:           # throttle reconnect attempts
                        next_retry = now + 2.0
                        if leds.reopen():
                            print("[leds] connected", flush=True)
                    time.sleep(0.2)
                    continue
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
                # unplug / sleep-resume / interface grabbed: drop the dead handle
                # so the reconnect path above re-acquires it (e.g. after a Mac<->PC swap)
                painting = False
                leds.mark_disconnected()
                print(f"[leds] {e} (will reconnect)", flush=True)
                time.sleep(0.3)
            time.sleep(1 / 20.0)
    anim_t = None
    if led_sink:
        anim_t = threading.Thread(target=animate, daemon=True)
        anim_t.start()

    # screen updater - self-healing too: reconnects on plug-in / after unplug, then
    # repaints on change only (the ~1.6s upload plus the throttle keep the rate sane).
    def screen_loop():
        last = None
        next_retry = 0.0
        while not stop.is_set():
            store.dirty.wait(timeout=5)
            store.dirty.clear()
            time.sleep(0.4)             # let a burst of events settle
            store.dirty.clear()
            # notice an unplug that happened while idle: the screen only pushes on
            # a content change, so without this a replug (e.g. back from a Mac) would
            # leave a stale frame until the next state change. Cheap bus check, no push.
            if screen_sink.screen.ok and not screen_sink.screen.present():
                screen_sink.screen.mark_disconnected()
            if not screen_sink.screen.ok:
                now = time.time()
                if now >= next_retry:           # throttle reconnect attempts
                    next_retry = now + 3.0
                    if screen_sink.screen.reopen():
                        print("[screen] connected", flush=True)
                        last = None             # force a repaint
                if not screen_sink.screen.ok:
                    continue
            rows, total = store.rows(limit=4)
            key = (tuple((n, s) for n, s, _ in rows), total)
            if key != last:
                screen_sink.push(store, limit=4)
                last = key
                time.sleep(SCREEN_MIN_INTERVAL)
    if screen_sink.can_run:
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
