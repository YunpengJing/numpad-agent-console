"""
protocols.openrgb_hid - QMK "OpenRGB" per-key direct-control protocol over the
vendor HID interface (usage page 0xFF59).

Reusable across any keyboard whose firmware includes the OpenRGB module (the
CTRL100 and many QMK boards). Device specifics - VID/PID, the OPENRGB_DIRECT
effect index, LED count - are passed in by the caller (see devices/).
All writes are volatile; nothing is flashed. restore() returns the board to a
normal firmware effect.
"""
try:
    import hid
    _HAVE_HID = True
except Exception:
    _HAVE_HID = False

USAGE_PAGE, USAGE = 0xFF59, 0x60
_SET_MODE, _SET_SINGLE_LED, _SET_LEDS = 0x07, 0x08, 0x09


class OpenRgbHid:
    def __init__(self, vid, pid, direct_mode, led_count):
        self.vid = vid
        self.pid = pid
        self.direct_mode = direct_mode
        self.led_count = led_count
        self.dev = None
        self._last = {}          # index -> last color; only changed LEDs are written

    def open(self):
        if not _HAVE_HID:
            raise RuntimeError("hidapi not installed; keyboard LEDs unavailable")
        # The OpenRGB vendor collection is identified by usage page 0xFF59.
        # Prefer the exact (page, usage) match, but fall back to the vendor
        # interface by device path (&MI_02#) and then to any 0xFF59 collection,
        # so a firmware that reports a different usage still connects. The old
        # driver matched only the MI_02 path and never read the usage at all.
        cands = [d for d in hid.enumerate(self.vid, self.pid)
                 if d.get("usage_page") == USAGE_PAGE]
        info = (next((d for d in cands if d.get("usage") == USAGE), None)
                or next((d for d in cands if b"&MI_02#" in d.get("path", b"")), None)
                or (cands[0] if cands else None))
        if not info:
            raise RuntimeError(
                f"OpenRGB HID interface (usage page 0x{USAGE_PAGE:04X}) not found "
                f"on {self.vid:04x}:{self.pid:04x}")
        self.dev = hid.device()
        self.dev.open_path(info["path"])
        self.dev.set_nonblocking(1)   # SET_* don't ack; never block key scanning
        return self

    @property
    def connected(self):
        return self.dev is not None

    def mark_disconnected(self):
        """Drop a dead handle after an unplug so the caller can reopen()."""
        try:
            if self.dev:
                self.dev.close()
        except Exception:
            pass
        self.dev = None

    def reopen(self):
        """Re-acquire the device after a replug. Returns True on success."""
        self.mark_disconnected()
        try:
            self.open()
            return True
        except Exception:
            self.dev = None
            return False

    def _write(self, payload):
        if self.dev is None:          # disconnected: no-op instead of crashing
            return
        pkt = [0x00] + list(payload)
        pkt += [0x00] * (65 - len(pkt))
        n = self.dev.write(pkt)
        if n is not None and n < 0:   # hidapi can return -1 on a dead handle
            raise OSError("hid write failed (device disconnected)")

    def enter_direct(self):
        self._last = {}
        self._write([_SET_MODE, 0, 0, 0xFF, self.direct_mode, 0, 0])

    def restore(self, mode=30, h=0, s=255, v=254, speed=127):
        self._last = {}
        self._write([_SET_MODE, h, s, v, mode, speed, 0])

    def set_led(self, index, color):
        if self._last.get(index) == color:
            return                       # unchanged -> skip the HID write
        self._last[index] = color
        r, g, b = color
        self._write([_SET_SINGLE_LED, index, r, g, b])

    def fill(self, color):
        r, g, b = color
        i = 0
        while i < self.led_count:
            n = min(20, self.led_count - i)
            self._write([_SET_LEDS, i, n] + [r, g, b] * n)
            i += n
        self._last = {}

    def clear(self):
        self.fill((0, 0, 0))

    def close(self):
        if self.dev:
            self.dev.close()
            self.dev = None
