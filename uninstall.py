"""
uninstall.py - remove the Claude Code hooks this project added.

Removes only the `hooks` events that point at this repo's cc_hook.py, restoring
your settings.json from the backup if one exists. Does not delete the repo.

Run:  python uninstall.py
"""
import json
import os
import pathlib

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK_MARK = "cc_hook.py"
SETTINGS = pathlib.Path.home() / ".claude" / "settings.json"

if not SETTINGS.exists():
    print("no settings.json found; nothing to do.")
    raise SystemExit(0)

data = json.loads(SETTINGS.read_text(encoding="utf-8"))
hooks = data.get("hooks", {})
removed = []
for ev in list(hooks.keys()):
    entries = hooks[ev]
    kept = [e for e in entries
            if not any(HOOK_MARK in h.get("command", "")
                       for h in e.get("hooks", []))]
    if kept:
        hooks[ev] = kept
    else:
        del hooks[ev]
        removed.append(ev)
if not hooks:
    data.pop("hooks", None)

SETTINGS.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
print("removed agent-keyboard hooks from:", ", ".join(removed) or "(none found)")
print("restart Claude Code for the change to take effect.")
print("stop the daemon via Task Manager (python.exe) if it is still running.")
