"""
sources.claude_code - turn Claude Code hook events into neutral state updates.

The only Claude-specific piece of the system: it maps hook events to statuses,
reads the session title from the transcript, and decides which tool calls block
for approval. Swap this module to drive the same devices from another agent.
"""
import json
import os
import sys

from core import state as S

# read-only tools never need a keyboard approval - auto-allowed silently
AUTO_ALLOW = {"Read", "Grep", "Glob", "NotebookRead", "TodoWrite", "Task",
              "WebFetch", "WebSearch", "BashOutput", "ToolSearch"}


# --- Claude desktop app session store (the authoritative sidebar order) --------
# The app keeps one JSON per session with the fields we need: `cliSessionId` (==
# our hook session_id), `lastActivityAt` (the sidebar's sort key), `title`, and
# `isArchived`. Reading it is the only way to match the sidebar exactly instead of
# guessing from transcript timestamps. NOTE: the sandboxed Windows Store python is
# denied access to this folder, so the daemon must run on a normal python.
def _app_sessions_dir():
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        return os.path.join(base, "Claude", "claude-code-sessions") if base else None
    if sys.platform == "darwin":
        return os.path.expanduser(
            "~/Library/Application Support/Claude/claude-code-sessions")
    return None


def read_app_sessions():
    """Sessions from the app store, newest-first by lastActivityAt. Returns None if
    the store can't be read (absent, or a sandboxed interpreter) so the caller can
    fall back; else a list of {cli, title, activity, cwd, archived}."""
    d = _app_sessions_dir()
    if not d or not os.path.isdir(d):
        return None
    out = []
    for root, _dirs, files in os.walk(d):
        for fn in files:
            if not (fn.startswith("local_") and fn.endswith(".json")):
                continue
            try:
                with open(os.path.join(root, fn), encoding="utf-8") as f:
                    j = json.load(f)
            except Exception:
                continue
            cli = j.get("cliSessionId")
            if not cli:
                continue
            out.append({"cli": cli, "title": j.get("title"),
                        "activity": j.get("lastActivityAt") or 0,
                        "cwd": j.get("cwd"), "archived": bool(j.get("isArchived"))})
    out.sort(key=lambda s: s["activity"], reverse=True)
    return out


def read_title(path, tail_bytes=200_000):
    """The session's display title from its transcript - the user's customTitle
    if set, else the AI-generated aiTitle (exactly what the app sidebar shows).
    Reads only the tail so it stays fast on multi-MB transcripts."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            data = f.read().decode("utf-8", "replace")
    except Exception:
        return None
    custom = ai = None
    for line in data.splitlines():
        if '"custom-title"' in line:
            try:
                v = json.loads(line).get("customTitle")
                if v:
                    custom = v
            except Exception:
                pass
        elif '"ai-title"' in line:
            try:
                v = json.loads(line).get("aiTitle")
                if v:
                    ai = v
            except Exception:
                pass
    return custom or ai


_INTERRUPT_PREFIX = "[Request interrupted"


def _iter_text(content):
    """Yield every text string inside a message's content (blocks + nested
    tool_result content)."""
    if isinstance(content, str):
        yield content
    elif isinstance(content, list):
        for b in content:
            if isinstance(b, dict):
                if isinstance(b.get("text"), str):
                    yield b["text"]
                if isinstance(b.get("content"), (list, str)):
                    yield from _iter_text(b["content"])


def last_turn_interrupted(path, tail_bytes=200_000):
    """True if the transcript's most recent *message* is a user interrupt marker
    ('[Request interrupted by user]'). ESC fires no Stop hook, so this is the
    only reliable signal that a turn was cancelled. Trailing metadata records
    (custom-title / ai-title / mode / last-prompt) are skipped; a live tool call
    shows a tool_use block as the last message, so this never false-fires."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            data = f.read().decode("utf-8", "replace")
    except Exception:
        return False
    for line in reversed(data.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue                      # metadata or a tail-truncated first line
        if obj.get("type") not in ("user", "assistant"):
            continue                      # skip title/mode/last-prompt records
        msg = obj.get("message") or {}
        for txt in _iter_text(msg.get("content")):
            if txt.lstrip().startswith(_INTERRUPT_PREFIX):
                return True
        return False                      # last real message wasn't an interrupt
    return False


class ClaudeCodeSource:
    def __init__(self, store, auto_allow_all=True):
        self.store = store
        self.auto_allow_all = auto_allow_all
        self._tpath = {}                  # sid -> transcript_path (for reconcile)

    def handle(self, ev):
        """Apply a hook event. Returns a Pending if the call must block for an
        approval (PreToolUse of a mutating tool / PermissionRequest), else None."""
        name = ev.get("hook_event_name", "")
        sid = ev.get("session_id") or "unknown"
        tp = ev.get("transcript_path")
        if tp:
            self._tpath[sid] = tp
        # Order + titles are supplied authoritatively by sync_from_app_store(); the
        # hook just ensures the session exists and drives its live status.
        s = self.store.touch(sid, ev.get("cwd"))

        # resolve a friendly name: real transcript title, else folder-hash
        title = read_title(ev["transcript_path"]) if ev.get("transcript_path") else None
        if title:
            self.store.touch(sid, name=title)
        elif s["name"] == sid[:8]:
            base = os.path.basename(str(s.get("cwd") or "").rstrip("/\\"))
            self.store.touch(sid, name=(f"{base}-{sid[:6]}" if base else sid[:8]))

        if name == "SessionStart":
            self.store.set_status(sid, S.IDLE)
        elif name == "UserPromptSubmit":
            self.store.set_status(sid, S.THINKING)
            self.store.set_selected(sid)          # you're focused on what you just sent
        elif name == "PreToolUse":
            tool = ev.get("tool_name", "")
            p = S.Pending()
            if self.auto_allow_all or tool in AUTO_ALLOW:
                self.store.set_status(sid, S.THINKING)
                p.decision = "allow"
                p.event.set()
            else:
                self.store.set_status(sid, S.WAIT_APPROVAL)
                self.store.set_pending(sid, p)
            return p
        elif name == "Notification":
            msg = (ev.get("message") or "") + (ev.get("matcher") or "")
            self.store.set_status(sid, S.WAIT_APPROVAL
                                  if ("permission" in msg.lower() or ev.get("permission_request"))
                                  else S.WAIT_INPUT)
        elif name == "PermissionRequest":
            self.store.set_status(sid, S.WAIT_APPROVAL)
            p = S.Pending()
            self.store.set_pending(sid, p)
            return p
        elif name == "Stop":
            self.store.set_status(sid, S.DONE)
        elif name == "StopFailure":
            self.store.set_status(sid, S.ERROR)
        elif name == "SessionEnd":
            self._tpath.pop(sid, None)
            # Don't remove: the session stays in the app sidebar until archived;
            # sync_from_app_store() reconciles membership against the app store.
            return None

        return None

    def sync_from_app_store(self, limit=12):
        """Pull the authoritative session list + order + titles from the Claude
        desktop app's own store, so the display matches the sidebar exactly. Status
        still comes from hooks. No-op if the store can't be read (falls back to the
        hook-driven set). `limit` tracks a few more than the sinks show so a session
        crossing the visible boundary doesn't flicker."""
        apps = read_app_sessions()
        if apps is None:
            return
        keep = set()
        for a in [x for x in apps if not x["archived"]][:limit]:
            self.store.touch(a["cli"], cwd=a.get("cwd"),
                             name=a.get("title"), activity=a["activity"])
            keep.add(a["cli"])
        self.store.retain(keep)

    def reconcile(self):
        """Recover sessions stuck in THINKING after an ESC interrupt (which fires
        no Stop hook). If the transcript's last message is an interrupt marker,
        the turn was cancelled -> return the session to idle. Cheap: only touches
        sessions the store still believes are thinking."""
        for sid in self.store.sids_with_status(S.THINKING):
            path = self._tpath.get(sid)
            if path and last_turn_interrupted(path):
                self.store.set_status(sid, S.IDLE)
