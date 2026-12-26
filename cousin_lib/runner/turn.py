"""The live turn: which threads the model is answering right now.

`reply` routes by it (spec, "Features as in-process tools"): one live
thread means a reply with no destination goes there; two (an operator
message folded into a running turn) means the destination
must be named. The runner owns the writes; tool handlers only read.
"""
import threading
import time


class Turn:
    def __init__(self):
        self._lock = threading.Lock()
        self._rows = []
        self._active = False
        self._started = None
        self._last = ()

    def begin(self, row):
        with self._lock:
            self._last = ()
            self._rows = [dict(row)]
            self._active = True
            self._started = time.time()

    def add(self, row):
        with self._lock:
            if not self._active:
                raise RuntimeError("no turn is running")
            self._rows.append(dict(row))

    def end(self):
        with self._lock:
            # the ended turn's threads, until the next begin: what a tool
            # call after the result (a background subagent's) answers to
            self._last = tuple(dict.fromkeys(r["thread_id"] for r in self._rows))
            self._rows = []
            self._active = False
            self._started = None

    def snapshot(self):
        """(active, threads) read under one lock: two property reads can
        straddle a begin or an end and disagree."""
        active, threads, _started = self.live()
        return active, threads

    def live(self):
        """(active, threads, started) read under one lock: started is the
        epoch second the turn began, stamped by begin itself, so a turn
        seen as active always carries its own start, never None and never
        the previous turn's."""
        with self._lock:
            out = []
            for r in self._rows:
                if r["thread_id"] not in out:
                    out.append(r["thread_id"])
            return self._active, tuple(out), self._started

    def activity(self, state):
        """What a session is doing now, for another session's digest: its
        machine `state`, the KINDS of the threads its live turn answers
        (never a key, a sender or a body) and when that turn started (epoch
        seconds), None when no turn is live."""
        active, threads, started = self.live()
        kinds = []
        for thread in threads if active else ():
            kind = thread.partition(":")[0]
            if kind not in kinds:
                kinds.append(kind)
        return {"state": state, "thread_kinds": kinds, "since": started if active else None}

    @property
    def last_threads(self):
        """The threads of the turn that ended last, () once another began
        (or before any ended)."""
        with self._lock:
            return self._last

    @property
    def active(self):
        with self._lock:
            return self._active

    @property
    def threads(self):
        with self._lock:
            out = []
            for r in self._rows:
                if r["thread_id"] not in out:
                    out.append(r["thread_id"])
            return tuple(out)

    @property
    def inbox_ids(self):
        with self._lock:
            return tuple(r["id"] for r in self._rows)

    @property
    def bodies(self):
        """The live rows' bodies, oldest first: the newest is what the
        model was just handed (the prompt hook searches it)."""
        with self._lock:
            return tuple(r.get("body") or "" for r in self._rows)

    @property
    def origin(self):
        with self._lock:
            return self._rows[0]["thread_id"] if self._rows else None

    @property
    def senders(self):
        with self._lock:
            out = {}
            for r in self._rows:
                out.setdefault(r["thread_id"], r.get("sender") or "")
            return out
