"""
ctrl100_leds.py - Per-key RGB controller for the FOCUS LAB CTRL100 keyboard.

Speaks the QMK OpenRGB direct-control protocol over the vendor 0xFF59 HID
channel (interface MI_02). Reverse-engineered and verified on 2026-07-16.

Protocol (first byte = command, no prefix; write = [0x00 report-id] + payload):
    1 GET_PROTOCOL_VERSION   3 GET_DEVICE_INFO   5 GET_LED_INFO
    7 SET_MODE               8 SET_SINGLE_LED    9 SET_LEDS
Direct mode = rgb_matrix effect index 42 (OPENRGB_DIRECT, = EFFECT_MAX-1).
Colours written to the direct buffer render every frame while in that mode.
All writes are volatile (never call save); a power cycle restores the firmware
effect. exit()/restore() also returns the board to its normal effect.
"""
import hid

VID, PID = 0x1EA7, 0x6199
DIRECT_MODE = 42          # OPENRGB_DIRECT effect index
LED_COUNT = 99

# command ids
_SET_MODE = 0x07
_SET_SINGLE_LED = 0x08
_SET_LEDS = 0x09

# numpad physical key -> LED index (from GET_LED_INFO keycode map)
KEY_LED = {
    "numlock": 30, "/": 31, "*": 32, "-": 33,
    "7": 49, "8": 50, "9": 51, "+": 52,
    "4": 67, "5": 68, "6": 69,
    "1": 83, "2": 84, "3": 85, "enter": 86,
    "0": 97, ".": 98,
}

# common colours (R, G, B) - maxed for brightness, tuned with user
BLACK = (0, 0, 0)
WHITE = (255, 205, 100)   # warm cream white (user-picked)
BLUE = (0, 0, 255)        # deep pure blue
GREEN = (0, 255, 0)       # pure green
AMBER = (255, 150, 0)     # kept as-is
RED = (255, 0, 0)
CYAN = (0, 255, 255)
PURPLE = (210, 0, 255)
DIM = (0, 0, 0)


class Ctrl100:
    def __init__(self):
        self.dev = None
        self._last = {}      # index -> last-sent color, so we only write changes

    def open(self):
        info = None
        for d in hid.enumerate(VID, PID):
            if b"&MI_02#" in d["path"] or "&MI_02#" in d["path"].decode(errors="replace"):
                info = d
                break
        if not info:
            raise RuntimeError("CTRL100 0xFF59 (MI_02) interface not found - keyboard on USB?")
        self.dev = hid.device()
        self.dev.open_path(info["path"])
        self.dev.set_nonblocking(1)   # never block on reads
        return self

    def _write(self, payload):
        # write-only: SET_* commands don't ack, so we must NOT wait for a read
        # (a blocking read here starves the keyboard's key scanning -> input lag)
        pkt = [0x00] + list(payload)
        pkt += [0x00] * (65 - len(pkt))
        self.dev.write(pkt)

    def enter_direct(self):
        """Switch rgb_matrix into the OPENRGB_DIRECT effect so writes render."""
        self._last = {}
        self._write([_SET_MODE, 0, 0, 0xFF, DIRECT_MODE, 0, 0])

    def restore(self, mode=30, h=0, s=255, v=254, speed=127):
        """Return to a normal firmware effect (default: the board's usual one)."""
        self._last = {}
        self._write([_SET_MODE, h, s, v, mode, speed, 0])

    def set_led(self, index, color):
        if self._last.get(index) == color:
            return                       # unchanged -> skip the HID write
        self._last[index] = color
        r, g, b = color
        self._write([_SET_SINGLE_LED, index, r, g, b])

    def set_leds(self, index_color):
        """index_color: dict {led_index: (r,g,b)}. Batches into <=20-LED runs."""
        # write individually for correctness/simplicity (17 keys is cheap)
        for idx, col in index_color.items():
            self.set_led(idx, col)

    def set_key(self, key, color):
        self.set_led(KEY_LED[key], color)

    def fill(self, color):
        r, g, b = color
        i = 0
        while i < LED_COUNT:
            n = min(20, LED_COUNT - i)
            self._write([_SET_LEDS, i, n] + [r, g, b] * n)
            i += n
        self._last = {}      # board changed outside the per-key cache; re-sync next time

    def clear(self):
        self.fill(BLACK)

    def close(self):
        if self.dev:
            self.dev.close()
            self.dev = None

    def __enter__(self):
        return self.open()

    def __exit__(self, *a):
        self.close()


# By default the non-session keys stay DARK - the numpad is mostly off, and a
# lit key always means something. approve/reject glow only when an approval is
# pending (handled in the daemon). Keep this empty for the clean look.
CONSOLE_STATIC = {}
SESSION_KEYS = ["1", "2", "3", "4", "5", "6"]


if __name__ == "__main__":
    import time
    with Ctrl100() as kb:
        kb.enter_direct()
        kb.clear()
        # paint the static console
        for k, c in CONSOLE_STATIC.items():
            kb.set_key(k, c)
        # demo session states: 1=thinking 2=waiting 3=done 4=idle 5=error 6=empty
        demo = {"1": BLUE, "2": AMBER, "3": GREEN, "4": WHITE, "5": RED, "6": BLACK}
        for k, c in demo.items():
            kb.set_key(k, c)
        print("Agent console painted on numpad. Holding 20s...")
        time.sleep(20)
        kb.restore()
        print("restored.")
