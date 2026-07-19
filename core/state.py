"""
core.state - the neutral agent-state model.

Knows nothing about Claude Code, USB, or any device. Sources push updates into
it; sinks read it to render. This is the seam that lets you swap the agent
(source) and the hardware (sink) independently.
"""
import threading
import time

# session statuses
EMPTY, IDLE, THINKING, WAIT_APPROVAL, WAIT_INPUT, DONE, ERROR = (
    "empty", "idle", "thinking", "wait_approval", "wait_input", "done", "error")


class Pending:
    """A blocked approval waiting for a keypress. `event` is set when resolved;
    `decision` is 'allow' or 'deny' (defaults to deny if it ever times out)."""
    def __init__(self):
        self.event = threading.Event()
        self.decision = "deny"


class SessionStore:
    """Thread-safe store of sessions, ordered newest-first (sidebar-style)."""

    def __init__(self):
        self.lock = threading.RLock()
        self.sess = {}        # sid -> {"status", "cwd", "pending", "name", "activity"}
        self.order = []       # sids, kept sorted by "activity" (newest-first == slot 1)
        self.selected = None  # selected sid (survives reordering)
        self.dirty = threading.Event()   # set whenever a renderer should repaint

    # -- source-driven updates ---------------------------------------------
    def touch(self, sid, cwd=None, name=None, activity=None):
        """Create/refresh a session. `activity` is a recency timestamp (e.g. the
        transcript's mtime) that orders sessions newest-first like the app sidebar -
        restart-proof, unlike the old arrival order which a daemon restart scrambled."""
        with self.lock:
            if sid not in self.sess:
                self.sess[sid] = {"status": IDLE, "cwd": cwd, "pending": None,
                                  "name": name or sid[:8], "activity": activity or 0.0}
                self.order.append(sid)
            if cwd:
                self.sess[sid]["cwd"] = cwd
            if name:
                self.sess[sid]["name"] = name
            if activity is not None:
                self.sess[sid]["activity"] = max(self.sess[sid].get("activity", 0.0), activity)
            self._resort()
            self.dirty.set()
            return self.sess[sid]

    def _resort(self):
        """Order newest-first by last-activity timestamp (mirrors the app sidebar)."""
        self.order.sort(key=lambda s: self.sess[s].get("activity", 0.0), reverse=True)

    def bump(self, sid, activity=None):
        """Refresh a session's recency. Sources with a real timestamp pass it as
        `activity` (e.g. transcript mtime); otherwise 'now' moves it to the top."""
        with self.lock:
            if sid in self.sess:
                self.sess[sid]["activity"] = (activity if activity is not None
                                              else time.time())
                self._resort()
                self.dirty.set()

    def set_status(self, sid, status):
        with self.lock:
            if sid in self.sess:
                self.sess[sid]["status"] = status
                self.dirty.set()

    def set_pending(self, sid, pending):
        with self.lock:
            if sid in self.sess:
                self.sess[sid]["pending"] = pending

    def set_selected(self, sid):
        with self.lock:
            self.selected = sid
            self.dirty.set()

    def remove(self, sid):
        with self.lock:
            self.sess.pop(sid, None)
            if sid in self.order:
                self.order.remove(sid)
            if self.selected == sid:
                self.selected = None
            self.dirty.set()

    def retain(self, keep):
        """Drop every session whose sid is not in `keep` - keeps the store matching
        an authoritative membership list (the app store's non-archived sessions)."""
        with self.lock:
            for sid in [s for s in self.order if s not in keep]:
                self.sess.pop(sid, None)
                self.order.remove(sid)
                if self.selected == sid:
                    self.selected = None
            self.dirty.set()

    # -- input-driven transitions (called by the /key handler) -------------
    def select_slot(self, i):
        """Select the i-th session (0-based) and mark a finished one as read."""
        with self.lock:
            if i < len(self.order):
                sid = self.order[i]
                self.selected = sid
                if self.sess[sid]["status"] == DONE:
                    self.sess[sid]["status"] = IDLE
                self.dirty.set()
                return sid
        return None

    def resolve(self, decision):
        """Answer the pending approval on the selected (or single waiting) session."""
        with self.lock:
            sid = self.selected
            if sid is None or self.sess.get(sid, {}).get("pending") is None:
                waits = [x for x in self.order if self.sess[x].get("pending")]
                if len(waits) == 1:
                    sid = waits[0]
            s = self.sess.get(sid) if sid else None
            if s and s.get("pending"):
                p = s["pending"]
                p.decision = decision
                p.event.set()
                s["pending"] = None
                s["status"] = THINKING if decision == "allow" else IDLE
                self.dirty.set()

    def jump_waiting(self):
        with self.lock:
            waits = [x for x in self.order
                     if self.sess[x]["status"] in (WAIT_APPROVAL, WAIT_INPUT)]
            if waits:
                self.selected = waits[0]
                self.dirty.set()

    # -- accessors -----------------------------------------------------------
    def sids_with_status(self, status):
        """Session ids currently in `status` (newest-first). Lets a source
        reconcile specific sessions against its own ground truth."""
        with self.lock:
            return [s for s in self.order if self.sess[s]["status"] == status]

    # -- accessors for sinks -----------------------------------------------
    def rows(self, limit=6):
        """(name, status, is_selected) newest-first, plus the total count."""
        with self.lock:
            out = [(self.sess[s].get("name", s[:8]), self.sess[s]["status"],
                    s == self.selected)
                   for s in self.order[:limit]]
            return out, len(self.order)

    def snapshot(self):
        with self.lock:
            slots = []
            for i in range(6):
                sid = self.order[i] if i < len(self.order) else None
                slots.append(None if sid is None else
                             {"sid": sid[:8], "status": self.sess[sid]["status"],
                              "sel": sid == self.selected})
            return {"slots": slots, "selected": self.selected}
