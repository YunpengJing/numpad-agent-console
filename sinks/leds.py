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
    def __init__(self, proto, device, breathe=True):
        self.leds = proto
        self.keys = device.SESSION_KEYS
        self.key_led = device.KEY_LED
        # breathe=False makes the selected key a *static* brighter color instead of
        # pulsing every frame. On macOS the per-frame writes that pulsing needs
        # (~20 Hz to the CTRL100's vendor interface) collide with the keyboard's own
        # USB input and knock the board off the bus; with breathing off, set_led's
        # dedup means we only write on a real state/selection change (idle + typing
        # produce zero writes). Windows keeps the pulse.
        self.breathe = breathe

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
                sel = selected and status != S.EMPTY
                if self.breathe:
                    if sel:
                        # deep, clearly visible breathe (10%..100%), ~1.3s period
                        f = 0.1 + 0.9 * (0.5 + 0.5 * math.sin(frame * 0.25))
                        col = tuple(int(c * f) for c in base)
                    else:
                        col = base
                else:
                    # static: selected full, others dimmed - no per-frame writes
                    if status == S.EMPTY or sel:
                        col = base
                    else:
                        col = tuple(int(c * 0.45) for c in base)
                self.leds.set_led(self.key_led[key], col)
            else:
                self.leds.set_led(self.key_led[key], P.BLACK)
