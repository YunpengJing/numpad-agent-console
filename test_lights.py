"""
test_lights.py - standalone LED smoke test for the CTRL100 numpad (Windows + macOS).
No daemon, no hooks - just verifies per-key RGB works, through the same shared
protocol the daemon uses (so it picks the right HID interface on either OS).

Run:  python test_lights.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devices.ctrl100 as device

try:
    leds = device.make_leds().open()
except Exception as e:
    print("Could not open the CTRL100 LED interface:", e)
    print("- is the keyboard plugged in via USB (VID 1EA7 PID 6199)?")
    print("- is the daemon already holding it? stop it and retry.")
    if sys.platform == "darwin":
        print("- grant Input Monitoring to this terminal/app in System Settings"
              " > Privacy & Security > Input Monitoring.")
    sys.exit(1)

leds.enter_direct()
leds.clear()

print("Lighting session keys: 1 blue, 2 amber, 3 green, 4 warm-white, 5 blue, 6 red. 15s...")
demo = {"1": (0, 0, 255), "2": (255, 150, 0), "3": (0, 255, 0),
        "4": (255, 205, 100), "5": (0, 120, 255), "6": (255, 0, 0)}
for k, c in demo.items():
    leds.set_led(device.KEY_LED[k], c)

time.sleep(15)

leds.restore()          # back to the firmware's own effect
leds.close()
print("done - keyboard restored.")
