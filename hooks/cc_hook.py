#!/usr/bin/env python3
"""
cc_hook.py - Claude Code hook bridge to the CTRL100 daemon.

Configured for every hook event in settings.json. Reads the event JSON on stdin,
makes sure the daemon is running (auto-starts it in the background on the first
event so you never launch anything by hand), forwards the event, and for
PreToolUse translates the daemon's keyboard decision into permissionDecision.

Fails OPEN: if anything goes wrong it stays silent and lets Claude Code proceed.
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

HOST, PORT = "127.0.0.1", 9333
# this file lives in <repo>/hooks/, so the daemon is one level up
DAEMON_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAEMON = f"http://{HOST}:{PORT}/hook"
TIMEOUT = 620


def daemon_up():
    s = socket.socket()
    s.settimeout(0.3)
    try:
        s.connect((HOST, PORT))
        s.close()
        return True
    except OSError:
        return False


def ensure_daemon():
    """Start daemon.py detached in the background if it isn't already up.

    The interpreter is sys.executable - i.e. whatever python the hook command in
    settings.json invokes - so on macOS the installer wires the venv python (which
    has hidapi/pyusb/pyobjc) and the daemon inherits it.
    """
    if daemon_up():
        return
    try:
        log = open(os.path.join(DAEMON_DIR, "daemon.log"), "a")
        daemon_py = os.path.join(DAEMON_DIR, "daemon.py")
        if sys.platform == "win32":
            # pythonw.exe avoids a console window; DETACHED|NEW_GROUP fully detach.
            pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
            exe = pyw if os.path.exists(pyw) else sys.executable
            DETACHED, NEW_GROUP = 0x00000008, 0x00000200
            subprocess.Popen(
                [exe, daemon_py], cwd=DAEMON_DIR,
                stdout=log, stderr=subprocess.STDOUT,
                creationflags=DETACHED | NEW_GROUP, close_fds=True,
            )
        else:
            # POSIX (macOS/Linux): start_new_session detaches it into its own
            # process group so it outlives this short-lived hook process.
            subprocess.Popen(
                [sys.executable, daemon_py], cwd=DAEMON_DIR,
                stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True, close_fds=True,
            )
    except Exception:
        return
    for _ in range(25):          # wait up to ~5s for it to bind the port
        if daemon_up():
            return
        time.sleep(0.2)


def main():
    try:
        ev = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    name = ev.get("hook_event_name", "")
    ensure_daemon()
    try:
        req = urllib.request.Request(DAEMON, data=json.dumps(ev).encode(),
                                     headers={"Content-Type": "application/json"})
        resp = json.load(urllib.request.urlopen(req, timeout=TIMEOUT))
    except Exception:
        sys.exit(0)

    if name == "PreToolUse":
        out = {"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": resp.get("decision", "allow"),
            "permissionDecisionReason": "CTRL100 keyboard",
        }}
        print(json.dumps(out))
    sys.exit(0)


if __name__ == "__main__":
    main()
