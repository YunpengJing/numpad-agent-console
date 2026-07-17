"""
test_lights.py - standalone LED smoke test for the CTRL100 numpad.
No daemon, no hooks - just verifies per-key RGB works.

Run:  python test_lights.py
"""
import sys
import time

import hid

VID, PID = 0x1EA7, 0x6199

info = next((d for d in hid.enumerate(VID, PID) if b"&MI_02#" in d["path"]), None)
if not info:
    print("CTRL100 MI_02 interface not found - is the keyboard plugged in via USB?")
    sys.exit(1)

dev = hid.device()
try:
    dev.open_path(info["path"])
except Exception as e:
    print("Could not open the device (a daemon may be holding it).")
    print("Close any running python.exe / pythonw.exe in Task Manager, then retry.")
    print("error:", e)
    sys.exit(1)


def send(payload):
    dev.write([0x00] + payload + [0x00] * (65 - 1 - len(payload)))
    dev.read(65, 20)


# numpad key -> LED index (from GET_LED_INFO keycode map)
KEY = {"1": 83, "2": 84, "3": 85, "4": 67, "5": 68, "6": 69,
       "7": 49, "8": 50, "9": 51, "+": 52, "-": 33, "enter": 86,
       "0": 97, ".": 98, "/": 31, "*": 32, "numlock": 30}

# enter OPENRGB_DIRECT mode (effect 42) and clear the board
send([0x07, 0, 0, 0xFF, 42, 0, 0])
time.sleep(0.2)
i = 0
while i < 99:
    n = min(20, 99 - i)
    send([0x09, i, n] + [0, 0, 0] * n)
    i += n

print("Lighting numpad: 1 blue, 2 amber, 3 green, 4 warm-white, + green, - red. 15s...")
demo = {"1": (0, 0, 255), "2": (255, 150, 0), "3": (0, 255, 0),
        "4": (255, 205, 100), "+": (0, 255, 0), "-": (255, 0, 0)}
for k, c in demo.items():
    send([0x08, KEY[k], c[0], c[1], c[2]])

time.sleep(15)

send([0x07, 0, 0xFF, 0xFE, 30, 0x7F, 0])   # restore the firmware's own effect
dev.close()
print("done - keyboard restored.")
