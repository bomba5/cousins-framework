"""Side sessions on the opencode lane (runner/sessions.py says what a side
session is and keeps the set of them).

Each session is an `opencode serve` of its own on the cousin's one account:
the same login, session store, model and shell home, with its own rendered
config, policy file and pidfile beside the primary's, and its own MCP
server, which is how a tool call finds the turn it belongs to. Two servers
on one store is opencode's own normal use (two terminals), and it was
measured on 1.18.31: both answer at the same time, and each reports only
its own sessions' events.
"""
from cousin_lib import boot
from cousin_lib.runner import wake
from cousin_lib.runner.base import RunnerError
from cousin_lib.runner.opencode import OpencodeRunner
from cousin_lib.runner.sessions import Sessions, Side


class OpencodeSideSession(Side, OpencodeRunner):
    """A side session on opencode. `primary` is the runner it stands
    beside: it holds the account, clears what an earlier run left there and
    exports the skills, so this one starts its server after it."""

    holds_account = False

    def __init__(self, home, *, primary, **kw):
        self.primary = primary
        self._digest_for = None      # the inbox id whose prompt carries the side digest
        super().__init__(home, **kw)

    def _boot(self):
        while not self.primary.booted.wait(self.poll_s):
            if self._stop.is_set():
                return False
        return super()._boot()

    def _export_skills(self):
        """The primary's export: a fresh one would take the files away
        under the primary's server."""
        self._skill_paths, self._skills = self.primary._skill_paths, self.primary._skills

    def _start_fresh(self, *, with_digest):
        self._digest_due = True      # first, even when the read below fails
        self._generation = boot.read_generation(self.home)
        self.stream.append("system", {"subtype": "fresh", "digest": "side",
                                      "session": self.kind})

    def _propose(self, store, bodies, at):
        pass

    def _boundary(self, row):
        try:
            why = self._why_reset()
            if why is None or (not self._stop.is_set() and self._reset(why)):
                return True
            self.inbox.requeue(row["id"])
        except Exception as exc:  # noqa: BLE001 - a claimed row is never stranded
            self._not_run(row, exc)
        return False

    def _reset(self, why):
        """A new opencode session on the same server. One that opencode does
        not make leaves the old one serving, tried again at the next turn.
        False when a stop won the race."""
        old = self.opencode_session
        with self._lock:
            if self.machine.state != "idle":
                return False
            self.machine.to("rolling_over", why.splitlines()[0][:120])
        said = {"reason": why, "session": self.kind}
        try:
            self.stream.append("rollover", dict(said, phase="start", session_id=old))
            try:
                self._system = self._compose_system()
                self._new_session(boot.read_generation(self.home))
            except Exception as exc:  # noqa: BLE001 - the old session still answers
                self.opencode_session = old
                self.stream.append("rollover", dict(said, phase="failed", old_session=old,
                                                    error="%s: %s" % (type(exc).__name__, exc)))
                return True
            self.hysteresis.rolled_over()
            self._reset_due = None
            self._start_fresh(with_digest=True)
            self.stream.append("rollover", dict(said, phase="done", old_session=old))
            return True
        finally:
            with self._lock:
                if self.machine.state == "rolling_over":
                    self.machine.to("idle", "side session reset")

    def _beside(self, row):
        beside = super()._beside(row)
        if row["id"] != self._digest_for:
            return beside
        return "\n\n".join(t for t in (self._side_digest(), beside or row["context"]) if t)

    def _turn(self, first):
        self._digest_for = first["id"] if self._digest_due else None
        ok = super()._turn(first)
        if ok:
            self._digest_due = False
        return ok


class OpencodeSessions(Sessions):
    """The primary OpencodeRunner and its side sessions."""

    kind = "opencode"
    PRIMARY_RUNNER, SIDE_RUNNER = OpencodeRunner, OpencodeSideSession
    FACTORY = "server_factory"

    def _build_side(self, kind):
        return self.SIDE_RUNNER(self.home, kind=kind, primary=self.primary,
                                primary_activity=self.primary.activity,
                                **self._factory(kind), **self._kw)
