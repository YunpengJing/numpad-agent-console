"""
sinks.leds - render the session state onto a keyboard's per-key RGB.

Codex Micro-aligned: only the session keys light up (by status color); the
selected session pulses; everything else is dark. Device-agnostic above the
protocol - give it any OpenRGB-style proto + a device descriptor.
"""
import math

from core import state as S
from core import palette as P


class LedSink:
    def __init__(self, proto, device):
        self.leds = proto
        self.keys = device.SESSION_KEYS
        self.key_led = device.KEY_LED

    def enter(self):
        self.leds.enter_direct()
        self.leds.clear()

    def restore(self):
        self.leds.restore()

    def render(self, store, frame):
        rows, _ = store.rows(limit=len(self.keys))
        for i, key in enumerate(self.keys):
            if i < len(rows):
                _name, status, selected = rows[i]
                base = P.STATUS_COLOR.get(status, (150, 150, 150))
                if selected and status != S.EMPTY:
                    # deep, clearly visible breathe (10%..100%), ~1.3s period
                    f = 0.1 + 0.9 * (0.5 + 0.5 * math.sin(frame * 0.25))
                    col = tuple(int(c * f) for c in base)
                else:
                    col = base
                self.leds.set_led(self.key_led[key], col)
            else:
                self.leds.set_led(self.key_led[key], P.BLACK)
