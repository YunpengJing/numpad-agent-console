"""
daemon.py - the orchestrator. Wires the four layers together and serves the
local HTTP API; it contains no device, protocol, or agent specifics itself.

  source   sources.claude_code   hook events  -> neutral state updates
  state    core.state            the neutral SessionStore (single source of truth)
  sinks    sinks.leds / .screen  render state onto the keyboard LEDs / IPS screen
  controls controls.hotkeys      the numpad input layer + mode gating (AHK/NumLock
                                 on Windows, CGEventTap/pushed mode on macOS)

Swap devices via devices/, protocols via protocols/, the agent via sources/ -
none of that touches this file.

Endpoints (127.0.0.1):
  POST /hook   Claude Code hook events. A mutating PreToolUse BLOCKS the response
               until +/- is pressed (only with --enforce), then returns
               {"decision": "allow"|"deny"}. Default mode never blocks.
  POST /key    a numpad keypress from the input layer: {"key": "1".."6"|"+"|"-"|"."}
  POST /mode   macOS input layer pushes the console-mode toggle: {"console": bool}
               (Windows reads NumLock directly and never calls this)
  GET  /state  JSON snapshot (debugging)

Run:  python daemon.py            (--no-leds to run headless; --enforce to gate)
"""
import argparse
import json
import socket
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
LOCK_PORT = 9332             # exclusive single-instance lock (a duplicate daemon exits)
APPROVAL_TIMEOUT = 600       # seconds Claude Code waits on a blocking hook
SCREEN_MIN_INTERVAL = 2.0    # rate-limit full-frame screen uploads
IDLE_SHUTDOWN = 1800         # exit after this many idle seconds, releasing the hardware
# macOS only: briefly pause LED writes right after a keypress. Physical key input
# (the keyboard's iface 0, OS-owned) concurrent with our LED writes (iface 2) can
# stress the CTRL100's USB/firmware on macOS until it drops off the bus; skipping
# writes for a moment around each press avoids that contention. Windows is fine and
# never consults this.
INPUT_LED_PAUSE = 0.25
_last_input = 0.0


def _mark_input():
    global _last_input
    _last_input = time.time()


def _acquire_singleton():
    """Exclusive single-instance lock so cc_hook can never run two daemons at once
    (two daemons both painting the LEDs = HID write contention -> input lag). A
    plain TCP socket binds exclusively on Windows (SO_REUSEADDR is off by default,
    unlike the HTTP server), and since nothing ever connects to it there's no
    TIME_WAIT to block a quick restart. Return the socket (hold it for the process
    lifetime) or None if another daemon already holds the lock."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((HOST, LOCK_PORT))
        s.listen(1)
        return s
    except OSError:
        return None


def on_key(store, key):
    _mark_input()
    if key in device.SESSION_KEYS:
        store.select_slot(device.SESSION_KEYS.index(key))   # slot = position in the device's key list
        hotkeys.jump_to(key)          # macOS: focus app + Cmd+<n>; Windows: no-op (AHK did it)
    elif key == "0":
        hotkeys.voice_toggle()        # macOS: focus app + Cmd+D; Windows: no-op (AHK did it)
    elif key == "+":
        store.resolve("allow")
    elif key == "-":
        store.resolve("deny")
    elif key == ".":
        store.jump_waiting()
    return {"ok": True}


def make_handler(store, source, activity):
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
            activity["t"] = time.time()   # any POST is activity; hold off idle shutdown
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
            elif self.path == "/mode":
                # macOS input layer pushes the console-mode toggle here (no
                # readable NumLock on macOS). {"console": true|false}
                _mark_input()   # NumLock is a keypress too - pause LEDs briefly
                hotkeys.set_mode(bool(ev.get("console", True)))
                self._json(200, {"ok": True, "console": not hotkeys.passthrough()})
            else:
                self._json(404, {"error": "not found"})
    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-leds", action="store_true")
    ap.add_argument("--no-input", action="store_true",
                    help="don't auto-launch the numpad input layer "
                         "(LEDs/screen only; useful for testing the tap separately)")
    ap.add_argument("--enforce", action="store_true",
                    help="also gate tool approvals on +/- keypress "
                         "(default: lights only, never blocks anything)")
    ap.add_argument("--idle-timeout", type=int, default=IDLE_SHUTDOWN,
                    help="exit after N idle seconds (no hook/key activity), releasing "
                         "the keyboard + screen; auto-restarts on the next Claude Code "
                         "activity. 0 = run forever.")
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(line_buffering=True)   # keep daemon.log live under pythonw
    except Exception:
        pass

    lock = _acquire_singleton()   # noqa: F841 - held for the process lifetime
    if lock is None:
        print("another daemon is already running; exiting.", flush=True)
        return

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
    # No pulsing (breathe=False) on either OS: the per-frame LED writes a pulse needs
    # (~20 Hz to the vendor interface) contend with the keyboard's own key scanning on
    # the CTRL100's shared MCU - on macOS it drops the board off the USB bus, on Windows
    # it causes occasional typing stutter. A static brighter selected key writes only on
    # a real state/selection change, so idle + typing produce zero writes. See LedSink.
    led_sink = LedSink(leds, device, breathe=False) if leds is not None else None
    if not args.no_input:
        hotkeys.spawn()   # auto-launch the numpad input layer for this OS (idempotent)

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
    # unplug, and drives the keys only while the console owns the numpad. When it
    # doesn't (Windows: NumLock ON; macOS: console mode off) we release the keyboard
    # to its own firmware effect; state keeps tracking in the background regardless.
    # hotkeys.passthrough() hides the OS difference behind one call.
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
                if hotkeys.passthrough():
                    if painting:
                        led_sink.restore()
                        painting = False
                else:
                    if not painting:
                        led_sink.enter()
                        painting = True
                    # macOS: hold off writing LEDs for a moment right after a
                    # keypress so our iface-2 writes don't collide with the
                    # keyboard's own USB input and knock the CTRL100 off the bus.
                    if sys.platform == "darwin" and (time.time() - _last_input) < INPUT_LED_PAUSE:
                        pass
                    else:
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

    # app-store sync - pull the authoritative sidebar order + titles from the Claude
    # desktop app's own session store (needs a python that can read it; see README).
    def app_sync():
        while not stop.is_set():
            try:
                source.sync_from_app_store()
            except Exception as e:
                print(f"[appsync] {e}", flush=True)
            stop.wait(2.0)
    try:
        source.sync_from_app_store()          # order is right from the first paint
    except Exception as e:
        print(f"[appsync] {e}", flush=True)
    threading.Thread(target=app_sync, daemon=True).start()

    activity = {"t": time.time()}
    srv = ThreadingHTTPServer((HOST, PORT), make_handler(store, source, activity))
    print(f"daemon listening on http://{HOST}:{PORT}  (POST /hook, POST /key, POST /mode, GET /state)")

    # idle self-shutdown: when Claude Code isn't being used (no hook/key traffic for
    # a while), release the keyboard + screen and exit instead of hogging them
    # forever. cc_hook restarts the daemon on the next session activity.
    def idle_shutdown():
        if args.idle_timeout <= 0:
            return
        interval = min(30, max(1, args.idle_timeout))
        while not stop.wait(interval):
            if time.time() - activity["t"] > args.idle_timeout:
                print(f"idle {args.idle_timeout}s with no activity; releasing the hardware "
                      f"and exiting (auto-restarts on next Claude Code activity).", flush=True)
                srv.shutdown()          # unblocks serve_forever -> finally does the cleanup
                return
    threading.Thread(target=idle_shutdown, daemon=True).start()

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
