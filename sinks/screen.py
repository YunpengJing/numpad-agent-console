"""
sinks.screen - render the session state as a panel image and push it to a display.

Draws a title + one row per session (colored dot, name, status) and hands the
RGB565 frame to the screen protocol. Full-frame only (the firmware needs it);
the daemon throttles how often this is called.
"""
import struct

from core import palette as P

try:
    from PIL import Image, ImageDraw, ImageFont
    _HAVE_PIL = True
except Exception:
    _HAVE_PIL = False


def _font(sz):
    # A CJK-capable font FIRST so Chinese titles render, and only fall back to a
    # Latin-only face if none is found (that face would draw CJK as boxes). Order:
    # Windows (Microsoft YaHei), then macOS CJK faces - PingFang is absent on some
    # macOS installs, so Hiragino Sans GB / STHeiti / Songti / Arial Unicode back it
    # up before the Latin-only Helvetica - then common Linux CJK fonts.
    for p in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyh.ttf",
              r"C:\Windows\Fonts\segoeui.ttf",
              "/System/Library/Fonts/PingFang.ttc",
              "/System/Library/Fonts/Hiragino Sans GB.ttc",
              "/System/Library/Fonts/STHeiti Medium.ttc",
              "/System/Library/Fonts/STHeiti Light.ttc",
              "/System/Library/Fonts/Supplemental/Songti.ttc",
              "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
              "/Library/Fonts/Arial Unicode.ttf",
              "/System/Library/Fonts/Helvetica.ttc",
              "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
              "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(p, sz)
        except Exception:
            pass
    return ImageFont.load_default()


class ScreenSink:
    def __init__(self, proto, w, h):
        self.screen = proto
        self.w, self.h = w, h

    @property
    def ok(self):
        return _HAVE_PIL and self.screen.ok

    @property
    def can_run(self):
        """Render + USB deps present (the device itself may be absent right now)."""
        return _HAVE_PIL and self.screen.deps_ok

    def push(self, store, limit=4):
        if not self.ok:
            return
        try:
            rows, total = store.rows(limit=limit)
            frame = self._rgb565(self._panel(rows, total))   # PIL work on live titles
        except Exception as e:
            print(f"[screen] render error: {e}", flush=True)
            return
        self.screen.push_frame(frame, self.w, self.h)         # USB layer guards itself

    def _panel(self, rows, total):
        W, H = self.w, self.h
        im = Image.new("RGB", (W, H), (18, 21, 26))
        d = ImageDraw.Draw(im)
        d.text((16, 9), "Claude Code", font=_font(21), fill=(244, 246, 248))
        cnt = f"{total} session" + ("s" if total != 1 else "")
        d.text((W - 16, 14), cnt, font=_font(13), fill=(139, 147, 161), anchor="ra")
        d.line((16, 40, W - 16, 40), fill=(42, 47, 56), width=1)
        nf, lf = _font(16), _font(13)
        y = 50
        if not rows:
            d.text((16, 58), "no active sessions", font=_font(15), fill=(90, 97, 110))
        for name, status, _selected in rows:
            color = P.STATUS_COLOR_SCREEN.get(status, (150, 150, 150))
            label = P.STATUS_LABEL.get(status, status)
            d.ellipse((18, y + 4, 32, y + 18), fill=color)
            label_w = d.textlength(label, font=lf) if label else 0
            name_max = (W - 16 - label_w - 14) - 44
            disp = name
            if d.textlength(disp, font=nf) > name_max:
                while disp and d.textlength(disp + "…", font=nf) > name_max:
                    disp = disp[:-1]
                disp += "…"
            d.text((44, y), disp, font=nf, fill=(220, 224, 230))
            d.text((W - 16, y + 1), label, font=lf, fill=color, anchor="ra")
            y += 23
        return im

    def _rgb565(self, img):
        img = img.convert("RGB").resize((self.w, self.h))
        px = img.load()
        body = bytearray()
        for y in range(self.h):
            for x in range(self.w):
                r, g, b = px[x, y]
                body += struct.pack("<H", ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3))
        return bytes(body)
