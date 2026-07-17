# Numpad Agent Console

Turn a **FOCUS LAB CTRL100** keyboard's numpad into a live control surface for
the **Claude Code desktop app** — per-key status lights for your running
sessions, one-key jump-to-session, push-to-talk, and send — inspired by
OpenAI's *Codex Micro*, but open, and for Claude Code.

> Glance at the numpad to see which of your sessions is thinking / done / waiting,
> press a key to jump straight to it, and dictate + send without leaving the keyboard.

![demo](docs/demo.gif) <!-- optional: drop a short screen capture here -->

---

## What it does

With **NumLock off**, the numpad becomes an agent console:

| Key | Action |
|---|---|
| **1 – 6** | Live status LED for your 6 most-recent sessions (ordered like the app sidebar). Press to **jump to that session**. |
| **0** | Toggle voice recording (push-to-talk). |
| **Enter** | Send the current message. |

With **NumLock on**, it's just a normal numpad again — the tool completely gets
out of the way (keys type numbers, the keyboard shows its own lighting).

**Status colors** (only the session keys light up; the currently-focused session pulses):

| Color | Meaning |
|---|---|
| warm white | idle |
| blue | working / thinking |
| green | finished (unread) |
| amber | needs your input / approval |
| red | error |
| off | no session in that slot |

The LED order mirrors the app's session sidebar, which sorts by most-recent
message — so pressing **1** always jumps to the session at the top.

---

## Requirements

- A **FOCUS LAB CTRL100** keyboard (also sold as **Siukie CTRL100**), USB-wired.
- **Windows 10/11**.
- The **Claude Code desktop app**.
- **Python 3.9+** and **AutoHotkey v2** (`winget install AutoHotkey.AutoHotkey`).

## Install

```bat
git clone https://github.com/YunpengJing/numpad-agent-console.git
cd numpad-agent-console
python install.py
```

`install.py` installs the `hidapi` dependency, wires the hooks into
`~/.claude/settings.json` (backing up your existing file), and checks that
AutoHotkey and the keyboard are present. Then **restart the Claude Code app**.

That's it — the daemon and hotkey layer **auto-start** the first time a Claude
Code session does anything. Turn NumLock off and use the numpad.

To remove it later: `python uninstall.py` (restores your settings, then restart the app).

---

## How it works

```
Claude Code app ──hooks──►  cc_hook.py  ──HTTP──►  daemon.py  ──OpenRGB HID──►  keyboard LEDs
      ▲                                                 ▲
      │  Ctrl+N / Ctrl+D / Enter                        │  /key
      └──────────────  numpad.ahk  ◄────────────────────┘  (numpad keypresses)
```

- **`ctrl100_leds.py`** drives per-key RGB. The CTRL100 ships with closed
  firmware, but it implements the community **QMK "OpenRGB" direct-control
  protocol** on a vendor HID interface (usage page `0xFF59`). We put the board
  into its `OPENRGB_DIRECT` effect and stream colors; `GET_LED_INFO` even
  returns each LED's keycode, which is how the numpad→LED map was built. All
  writes are volatile — nothing is flashed to the keyboard.
- **`daemon.py`** is the brain: a tiny local HTTP server that receives Claude
  Code hook events, tracks each session's status, orders them newest-first to
  match the app sidebar, and paints the LEDs. It only drives the keyboard while
  NumLock is off.
- **`hooks/cc_hook.py`** bridges Claude Code's hooks to the daemon and
  auto-starts it. It fails open — if the daemon is down it never blocks the app.
- **`numpad.ahk`** is the NumLock-off hotkey layer: **1–6** bring the app to the
  front and send `Ctrl+<n>` (the app's jump-to-session shortcut); **0** sends
  `Ctrl+D` (voice); **Enter** passes through to send.

---

## Limitations (read this before you build on it)

- **Windows only.** It uses Windows HID, AutoHotkey, and Win32 window focus.
- **Claude Code desktop app only.** It relies on the app's session sidebar, its
  `Ctrl+<number>` jump-to-session and `Ctrl+D` voice shortcuts, and hooks.
- **This exact keyboard only.** The USB IDs (`1EA7:6199`) and the numpad→LED
  index map are specific to the CTRL100.
- **Session switching is best-effort.** The app has no API to activate a
  specific session, so we use its `Ctrl+<number>` shortcut + the sidebar order.
- Not implemented: approve/reject (`+`/`-`), the reasoning dial (`/` `*`),
  keys `7/8/9`. The daemon already models approvals (see `--enforce`), they're
  just not wired to keys in this build.

## Which firmware would be better (and why)

The hardest part of this project was that the CTRL100's firmware is closed: we
had to reverse-engineer its vendor lighting protocol and hard-code a
device-specific LED map, and the result only runs on Windows. If you're picking
hardware to build something like this, choose a board running **open firmware**.
Concretely, best to worst fit for this use case:

- **QMK + the OpenRGB module** — *best fit.* This is literally the protocol the
  CTRL100 turned out to speak. You get per-key direct control over raw HID
  (`GET_DEVICE_INFO` / `GET_LED_INFO` / `DIRECT_MODE_SET_LEDS`), it's
  **cross-platform** (Windows/macOS/Linux via `hidapi` — or just use the OpenRGB
  app), and `GET_LED_INFO` returns each LED's keycode so the LED→key map builds
  itself. `ctrl100_leds.py` would work almost unchanged.
- **QMK + the SignalRGB module (SRGBmods)** — same idea, different command set
  (`0xAA`-prefixed), per-key streaming. Fine alternative.
- **VIA / Vial** — excellent for *remapping* keys and macros, but standard VIA
  lighting is global-only (whole-board effect/color), so it can't show per-key
  status by itself. Good to combine with one of the modules above.
- **ZMK** — open and great for wireless, but host-driven per-key RGB over HID is
  less turnkey today; more work than QMK+OpenRGB.

Bottom line: a **QMK board with per-key RGB flashed with the OpenRGB (or
SignalRGB) module** would make this cross-platform and adaptable to any layout by
editing a config instead of reverse-engineering a black box. The status-board +
jump-to-session logic here is keyboard-agnostic; only `ctrl100_leds.py` is
CTRL100-specific.

## Tested environment

Everything here was reverse-engineered and verified on exactly this setup:

| | |
|---|---|
| Keyboard | FOCUS LAB CTRL100 (USB-wired), `VID 0x1EA7 PID 0x6199` |
| Lighting protocol | QMK OpenRGB direct, protocol v12; `OPENRGB_DIRECT` effect = index 42; 99 LEDs |
| OS | Windows 10 / 11 (developed on Windows 10 22H2) |
| Claude Code app | desktop app (developed on 1.20.x) |
| Python | 3.12.10 + `hidapi` |
| AutoHotkey | v2.0.26 |

Other CTRL100 firmware revisions may expose a different effect index or protocol
version — `daemon.py` assumes `OPENRGB_DIRECT = 42`; adjust `DIRECT_MODE` in
`ctrl100_leds.py` if your board differs (query `GET_DEVICE_INFO` to check).

## Adapting to another keyboard

Replace `ctrl100_leds.py` with a driver for your board exposing the same small
API (`enter_direct`, `set_key`, `clear`, `restore`) and update `KEY_LED` /
`SESSION_KEYS`. Everything above the lighting layer (the daemon, hooks, hotkeys)
stays the same. For a QMK/VIA board, drive it over raw HID or via OpenRGB.

---

## Files

| File | Purpose |
|---|---|
| `ctrl100_leds.py` | Per-key RGB driver (OpenRGB protocol over `0xFF59`). |
| `daemon.py` | Local HTTP daemon: session state + LED painting. |
| `hooks/cc_hook.py` | Claude Code hook bridge + daemon auto-start. |
| `numpad.ahk` | NumLock-off hotkey layer (AutoHotkey v2). |
| `install.py` / `uninstall.py` | Set up / remove the hooks. |
| `start.bat` | Optional manual start (auto-start usually handles it). |
| `test_lights.py` | Standalone LED smoke test. |

## License

MIT — see [LICENSE](LICENSE).

Not affiliated with Anthropic, OpenAI, FOCUS LAB, or Work Louder. "Codex Micro"
is referenced only as design inspiration.
