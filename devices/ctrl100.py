"""
devices.ctrl100 - descriptor for the FOCUS LAB CTRL100 (aka Siukie CTRL100).

Binds the reusable protocols to this board's specifics: USB IDs, the numpad
LED->key map (from GET_LED_INFO), the OPENRGB_DIRECT effect index, and the
screen size. To support another keyboard, copy this file and adjust.
"""
from protocols.openrgb_hid import OpenRgbHid
from protocols.ubest_screen import UbestScreen

NAME = "FOCUS LAB CTRL100"

# --- per-key RGB (OpenRGB HID protocol) ---
LED_VID, LED_PID = 0x1EA7, 0x6199
LED_COUNT = 99
DIRECT_MODE = 42          # OPENRGB_DIRECT effect index (= RGB_MATRIX_EFFECT_MAX - 1)

# numpad key -> LED index (discovered via GET_LED_INFO keycodes)
KEY_LED = {
    "numlock": 30, "/": 31, "*": 32, "-": 33,
    "7": 49, "8": 50, "9": 51, "+": 52,
    "4": 67, "5": 68, "6": 69,
    "1": 83, "2": 84, "3": 85, "enter": 86,
    "0": 97, ".": 98,
}
SESSION_KEYS = ["1", "2", "3", "4", "5", "6"]   # numpad keys used as session slots

# --- IPS screen (UBEST WinUSB protocol) ---
SCREEN_VID, SCREEN_PID = 0x5542, 0x0016
SCREEN_W, SCREEN_H = 428, 142


def make_leds():
    return OpenRgbHid(LED_VID, LED_PID, DIRECT_MODE, LED_COUNT)


def make_screen():
    return UbestScreen(SCREEN_VID, SCREEN_PID)
