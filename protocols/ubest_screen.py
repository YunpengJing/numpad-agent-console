"""
protocols.ubest_screen - UBEST screen WinUSB bulk image protocol.

Uploads an RGB565 frame in 4096-byte chunks (the firmware only *renders* at that
chunk size; larger uploads ACK but never display) with a per-chunk commit + ACK.
Reverse-engineered from paulwing/focus_screen_flash. Reusable for any UBEST
"Ctrl 100 screen"-class display; the caller passes VID/PID and frame size.

Optional deps: pyusb, libusb_package. Missing deps or absent device -> ok=False,
push is a no-op.
"""
import struct

_CHUNK = 4096
_MAGIC = bytes.fromhex("aabbccdd")

try:
    import usb.core
    import usb.util
    import libusb_package
    _HAVE = True
except Exception:
    _HAVE = False


class UbestScreen:
    def __init__(self, vid, pid):
        self.vid = vid
        self.pid = pid
        self.dev = None
        self.ok = False
        self.deps_ok = _HAVE       # pyusb + libusb present (device may be absent)

    def reopen(self):
        """Re-acquire the screen after a replug. Returns True on success."""
        try:
            self.close()
        except Exception:
            pass
        self.dev = None
        self.ok = False
        self.open()
        return self.ok

    def present(self):
        """Cheap bus check (enumerate only, no open/claim): is the device still
        plugged in? Lets the daemon notice an unplug even when it isn't pushing
        frames. On a transient enumerate error assume still-present (avoid a
        needless repaint)."""
        if not _HAVE:
            return False
        try:
            return usb.core.find(idVendor=self.vid, idProduct=self.pid,
                                 backend=libusb_package.get_libusb1_backend()) is not None
        except Exception:
            return True

    def mark_disconnected(self):
        """Drop a dead handle after an unplug so the daemon reopen()s it."""
        try:
            self.close()
        except Exception:
            pass
        self.dev = None
        self.ok = False

    def open(self):
        if not _HAVE:
            return self
        try:
            self.dev = usb.core.find(idVendor=self.vid, idProduct=self.pid,
                                     backend=libusb_package.get_libusb1_backend())
            if self.dev is None:
                return self
            # macOS libusb is stricter than Windows WinUSB and wants the device
            # configured before an interface can be claimed. Harmless on Windows
            # (already configured); tolerate the call failing if it's set.
            try:
                self.dev.set_configuration()
            except Exception:
                pass
            try:
                usb.util.claim_interface(self.dev, 0)
            except Exception:
                # recover an interface orphaned by a previous hard-killed instance
                try:
                    self.dev.reset()
                except Exception:
                    pass
                usb.util.claim_interface(self.dev, 0)
            self.ok = True
        except Exception:
            self.dev = None
        return self

    def push_frame(self, rgb565, w, h):
        """rgb565: bytes of w*h*2 little-endian pixels. Uploads a full frame."""
        if not self.ok:
            return
        data = struct.pack(">2sHHHB", b"WQ", w, h, 1, 0) + rgb565
        total = len(data)
        try:
            off = 0
            while off < total:
                c = data[off:off + _CHUNK]
                p = bytearray(_MAGIC) + struct.pack(">I", 1) + struct.pack("<I", total) \
                    + struct.pack("<I", off) + struct.pack("<H", len(c)) + c
                self.dev.write(0x01, bytes(p), timeout=1000)
                cks = (sum(struct.pack("<I", total)) + sum(struct.pack("<I", off)) + 0x02) & 0xFFFF
                q = bytearray(_MAGIC) + struct.pack(">I", 2) + struct.pack("<I", total) \
                    + struct.pack("<I", off) + b"\x00\x00" + struct.pack("<H", cks) + b"\x0d\x0a"
                self.dev.write(0x01, bytes(q), timeout=1000)
                try:
                    self.dev.read(0x81, 64, timeout=400)   # ACK - required to "stick"
                except Exception:
                    pass
                off += len(c)
        except Exception as e:
            print(f"[screen] push error: {e} (will reconnect)", flush=True)
            self.ok = False        # drop the dead handle; the daemon reopens it

    def close(self):
        if self.dev:
            try:
                usb.util.release_interface(self.dev, 0)
            except Exception:
                pass
            self.dev = None
