# Numpad Agent Console

Turn a **FOCUS LAB CTRL100** keyboard's numpad into a live control surface for
the **Claude Code desktop app** — per-key status lights for your running
sessions, one-key jump-to-session, push-to-talk, and send — inspired by
OpenAI's *Codex Micro*, but open, and for Claude Code.

> Glance at the numpad to see which of your sessions is thinking / done / waiting,
> press a key to jump straight to it, and dictate + send without leaving the keyboard.

<p align="center">
  <img src="docs/hero.jpg" width="500"
       alt="CTRL100 numpad running the console: the IPS screen lists two Claude Code sessions — 测试 (thinking, blue) and Agent keyboard interaction analysis (done, green) — and the matching session keys glow blue and green"><br>
  <sub><em>The screen lists your sessions; the session keys glow to match — blue = thinking, green = done.<br>(Keycaps pulled off the session keys here so the per-key status glow is visible.)</em></sub>
</p>

---

## What it does

The console has **two independent surfaces** — the numpad keys and the IPS
screen. Use either on its own or both together; each works whether or not the
other is present.

### The numpad — per-key status + hotkeys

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
| white | idle |
| blue | working / thinking |
| green | finished (unread) |
| amber | needs your input / approval |
| red | error |
| off | no session in that slot |

The LED order mirrors the app's session sidebar, which sorts by most-recent
message — so pressing **1** always jumps to the session at the top.

<p align="center">
  <img src="docs/layout.svg" width="360" alt="Numpad layout: session slots 1-6, command keys, and status colors"><br>
  <sub><em>Numpad layout — session slots 1–6, the command keys, and what each status color means.</em></sub>
</p>

### The screen — session panel (optional)

If your board has the built-in **2.79" IPS screen**, the console draws a live
panel on it: a titled list of your recent sessions, each with a colored status
dot and a text label (*thinking*, *needs you*, *done*, …) — the same information
as the keys, but spelled out and readable at a glance.

It's driven over a **separate USB device** (a reverse-engineered WinUSB image
protocol — RGB565 frames in 4 KB chunks) and needs three extra Python packages:
`Pillow`, `pyusb`, `libusb-package` (see [Requirements](#requirements)). Without
the screen — or without those packages — the numpad keeps working exactly the
same and the screen is simply left alone.

---

## Requirements

- A **FOCUS LAB CTRL100** keyboard (also sold as **Siukie CTRL100**), USB-wired.
- **Windows 10/11**.
- The **Claude Code desktop app**.
- **Python 3.9+** and **AutoHotkey v2** (`winget install AutoHotkey.AutoHotkey`).
- *Optional, for the IPS screen:* `Pillow`, `pyusb`, `libusb-package`
  (`install.py` installs these automatically; the LEDs don't need them).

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

## Updating

Pull the latest code, then restart the daemon:

```bat
git pull
```

`git pull` only updates the files on disk — the **already-running daemon keeps
running the old code** (and `cc_hook.py` won't respawn it while it still holds the
port), so you have to restart it:

- **reboot**, or
- kill the running `python` daemon — the next Claude Code session auto-starts a
  fresh one with the new code.

That's all for code-only updates: no `pip install`, no re-running `install.py`.
Only re-run `python install.py` (or `pip install -r requirements.txt`) when a
release note says the hooks, settings, or dependencies changed.

---

## How it works

```
Claude Code app ──hooks──►  cc_hook.py  ──HTTP──►  daemon.py  ──►  keyboard LEDs + screen
      ▲                                                 ▲
      │  Ctrl+N / Ctrl+D / Enter                        │  /key
      └───────────  controls/numpad.ahk  ◄──────────────┘  (numpad keypresses)
```

Internally the daemon is split into small, swappable layers, so you can add a new
**device**, wire **protocol**, or **agent** without touching the rest:

| Layer | Package | Responsibility |
|---|---|---|
| **source** | `sources/` | Turn one agent's events into neutral state. `claude_code.py` maps Claude Code hooks → session statuses — the only Claude-specific code. |
| **core** | `core/` | The neutral model, ignorant of USB and Claude. `state.py` is a thread-safe `SessionStore`; `palette.py` holds the status colors. |
| **protocol** | `protocols/` | Reusable wire protocols. `openrgb_hid.py` = QMK per-key RGB over vendor HID; `ubest_screen.py` = the IPS screen's WinUSB image protocol. Device specifics are injected, not baked in. |
| **device** | `devices/` | A board descriptor. `ctrl100.py` binds the protocols to the CTRL100's USB IDs, numpad→LED map, and screen size. |
| **sink** | `sinks/` | Render the neutral state onto hardware. `leds.py` paints the session keys; `screen.py` draws the status panel. |
| **controls** | `controls/` | The OS input layer. `hotkeys.py` launches the AHK layer and reads NumLock; `numpad.ahk` is that layer. |

`daemon.py` is just the orchestrator: it wires source → core → sinks, serves the
local HTTP API (`/hook`, `/key`, `/state`), and runs the render loops. It holds no
device, protocol, or agent specifics itself, and only drives the keyboard while
NumLock is off.

- The CTRL100 ships with **closed firmware**, but it implements the community
  **QMK "OpenRGB" direct-control protocol** on a vendor HID interface (usage page
  `0xFF59`). The daemon puts the board into its `OPENRGB_DIRECT` effect and
  streams colors; `GET_LED_INFO` even returns each LED's keycode, which is how the
  numpad→LED map was built. All writes are volatile — nothing is flashed.
- **`hooks/cc_hook.py`** bridges Claude Code's hooks to the daemon and
  auto-starts it. It fails open — if the daemon is down it never blocks the app.
- **`controls/numpad.ahk`** is the NumLock-off hotkey layer: **1–6** bring the app
  to the front and send `Ctrl+<n>` (the app's jump-to-session shortcut); **0**
  sends `Ctrl+D` (voice); **Enter** passes through to send.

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
  itself. `protocols/openrgb_hid.py` would work almost unchanged.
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
jump-to-session logic here is keyboard-agnostic; only `devices/ctrl100.py` is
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
version — the descriptor assumes `OPENRGB_DIRECT = 42`; adjust `DIRECT_MODE` in
`devices/ctrl100.py` if your board differs (query `GET_DEVICE_INFO` to check).

## Adapting to another keyboard

Copy `devices/ctrl100.py` to a descriptor for your board — its USB IDs, the
numpad→LED map (`KEY_LED`), which keys are session slots (`SESSION_KEYS`), the
`OPENRGB_DIRECT` effect index, and the screen size — then point the `import` at
the top of `daemon.py` to it. If your board speaks the same QMK OpenRGB protocol
you reuse `protocols/openrgb_hid.py` unchanged; otherwise add a protocol module
exposing the same small API (`enter_direct` / `set_led` / `clear` / `restore`).
Everything else — the core state, the source, the sinks, the hooks, the hotkeys —
stays the same. To drive a **different agent** instead of Claude Code, replace
`sources/claude_code.py` with one that maps your agent's events onto the same
`SessionStore`.

---

## Files

| Path | Purpose |
|---|---|
| `core/` | Neutral state model (`state.py`) + status palette (`palette.py`). |
| `protocols/` | Reusable wire protocols: `openrgb_hid.py` (per-key RGB), `ubest_screen.py` (IPS screen). |
| `devices/ctrl100.py` | CTRL100 descriptor: USB IDs, numpad→LED map, screen size. |
| `sources/claude_code.py` | Claude Code hooks → neutral session state. |
| `sinks/` | Renderers: `leds.py` (session keys), `screen.py` (status panel). |
| `controls/` | `hotkeys.py` (NumLock + AHK launch) + `numpad.ahk` (hotkey layer). |
| `daemon.py` | Orchestrator: wires the layers, HTTP API, render loops. |
| `hooks/cc_hook.py` | Claude Code hook bridge + daemon auto-start. |
| `install.py` / `uninstall.py` | Set up / remove the hooks. |
| `start.bat` | Optional manual start (auto-start usually handles it). |
| `test_lights.py` | Standalone LED smoke test. |

## License

MIT — see [LICENSE](LICENSE).

Not affiliated with Anthropic, OpenAI, FOCUS LAB, or Work Louder. "Codex Micro"
is referenced only as design inspiration.
