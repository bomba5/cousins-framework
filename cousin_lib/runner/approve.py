"""The sdk runner's side of a policy.toml `ask` (docs/decisions.md,
"Approvals"): the PreToolUse policy callback hands an `ask` here, and the
call waits for the operator's answer before the CLI runs it.

One `Approver` per runner (an sdk session; a side session has its own).
`decide` does, in order:

1. a standing approval for this cousin, rule, tool and target lets the call
   run at once (`standing_used` in the audit log);
2. otherwise it opens an approval decision (approvals.request), moves the
   runner to `waiting_permission`, and polls the register every POLL_S on
   a worker thread until one of these ends the wait:
   - the answer: `once` and `remember` run the call (remember also left a
     standing approval, written by whoever answered); `deny` refuses it,
     with the operator's note in the reason;
   - the deadline (policy.toml `ask_timeout_s`, default 900 s): the call
     is denied with a reason that says so, and the approval is closed;
   - the runner's own `cancelled()` (a stop, a flip asked for): denied, the
     approval closed as cancelled;
   - the SDK cancelling the callback (an interrupt, the CLI gone): the
     approval is closed as cancelled and the cancellation goes on.

The CLI holds the call for as long as the callback takes, up to the hook
matcher's own timeout; hooks.build_hooks sets that timeout past
`ask_timeout_s` (HOOK_SLACK_S), so the deadline here always answers first
and the CLI never times the hook out on its own.

The CLI runs every PreToolUse callback that matches a call concurrently,
so the recorder (a job row for Agent, Task and a background Bash) cannot
see the answer by order: it awaits `outcome(tool_use_id)`, the same answer
this side settles, and records only a call that runs.

`pending()` is how the runner knows a wait is open: its idle clock does
not run, no chat is folded into the turn, and an SDK message does not move
`waiting_permission` back to `running` while one is (sdk.py)."""
import asyncio
import os
import threading
from pathlib import Path

from cousin_lib import approvals, decisions

POLL_S = 1.0
# where an approving answer must have come from (routes_decisions.py)
APPROVED_VIA = "the console"
# How much longer than ask_timeout_s the CLI gives the hook (build_hooks).
HOOK_SLACK_S = 60
# How long a settled outcome is kept for a recorder that has not read it yet.
OUTCOME_KEEP_S = 120


def denied(reason):
    return "deny", reason


# The Approver's own state is read and written on the runner's event loop
# only (pending() from the turn loop, the rest from hook callbacks), so it
# takes no lock; the state machine moves under the runner's lock.
class Approver:
    def __init__(self, home, *, root, stream, machine=None, lock=None,
                 cancelled=None, poll_s=POLL_S):
        self.home = home
        self.root = root
        # the register keys a cousin by its home directory's name, never by
        # cousin.toml's slug: the cousin can edit that file, and a slug it
        # set to another cousin's would reach that cousin's approvals
        self.slug = Path(home).name
        self.stream = stream
        self.machine = machine
        self.lock = lock
        # f() -> reason or None, run on a worker thread each poll
        self.cancelled = cancelled or (lambda: None)
        self.poll_s = poll_s
        self._waiting = 0
        self._outcomes = {}

    # -- what the runner reads ---------------------------------------------
    def pending(self):
        """How many calls wait on the operator now."""
        return self._waiting

    def outcome(self, tool_use_id):
        """The future the recorder awaits: True when the call runs."""
        loop = asyncio.get_running_loop()
        fut = self._outcomes.get(tool_use_id)
        if fut is None or fut.get_loop() is not loop:
            fut = self._outcomes[tool_use_id] = loop.create_future()
        return fut

    def _settle(self, tool_use_id, allowed):
        if not tool_use_id:
            return
        try:
            fut = self.outcome(tool_use_id)
        except RuntimeError:
            return
        if not fut.done():
            fut.set_result(bool(allowed))
        asyncio.get_running_loop().call_later(
            OUTCOME_KEEP_S, lambda: self._outcomes.pop(tool_use_id, None))

    # -- the state ----------------------------------------------------------
    def _to(self, state, detail, *, only_from):
        if self.machine is None:
            return
        lock = self.lock
        if lock is None:
            if self.machine.state == only_from:
                self.machine.to(state, detail)
            return
        with lock:
            if self.machine.state == only_from:
                self.machine.to(state, detail)

    # -- the wait -------------------------------------------------------------
    async def decide(self, payload, *, rule, reason, timeout_s, standing_days):
        """("allow", "") or ("deny", reason) for one `ask` call."""
        tool_use_id = payload.get("tool_use_id")
        allowed = False
        try:
            verdict = await self._decide(payload, rule=rule, reason=reason,
                                         timeout_s=timeout_s, standing_days=standing_days)
            allowed = verdict[0] == "allow"
            return verdict
        finally:
            self._settle(tool_use_id, allowed)

    async def _decide(self, payload, *, rule, reason, timeout_s, standing_days):
        tool_name, tool_input = payload.get("tool_name"), payload.get("tool_input")
        kind, target = approvals.target_of(tool_name, tool_input)
        sha = approvals.input_sha256(tool_input, tool_name)
        standing = await asyncio.to_thread(approvals.match_standing, self.root, self.slug,
                                           rule=rule, tool_name=tool_name, target=target,
                                           sha=sha)
        if standing is not None:
            await asyncio.to_thread(approvals.audit, self.root, self.slug, "standing_used",
                                    home=self.home, standing=standing["id"], tool=tool_name,
                                    rule=rule, target_kind=kind,
                                    target=approvals._cut(target, 320),
                                    match=standing["match"], pattern=standing["pattern"] or None)
            self.stream.append("approval", {"phase": "standing", "tool": tool_name,
                                            "rule": rule, "standing": standing["id"]})
            return "allow", ""
        row = await self._open_request(
            tool_name=tool_name, tool_input=tool_input, rule=rule, reason=reason,
            timeout_s=timeout_s, standing_days=standing_days,
            agent_id=payload.get("agent_id"), tool_use_id=payload.get("tool_use_id"))
        ident = row["id"]
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        # counted first, inside the try: whatever fails after this, the
        # finally uncounts it, so pending() never stays up (it holds chat
        # and stops the idle clock)
        self._waiting += 1
        try:
            self.stream.append("approval", {"phase": "asked", "id": ident, "tool": tool_name,
                                            "rule": rule, "timeout_s": timeout_s})
            self._to("waiting_permission", "approval #%d: %s" % (ident, tool_name),
                     only_from="running")
            while True:
                answered, why = await asyncio.to_thread(self._poll, ident)
                if answered is not None:
                    return self._answered(answered, reason)
                if why:
                    await asyncio.to_thread(approvals.close, self.root, row, event="cancelled",
                                            why=why, home=self.home)
                    self.stream.append("approval", {"phase": "cancelled", "id": ident,
                                                    "why": why})
                    return denied("%s: approval #%d was cancelled (%s), so the call is"
                                  " denied" % (reason, ident, why))
                if loop.time() >= deadline:
                    closed = await asyncio.to_thread(
                        approvals.close, self.root, row, event="timeout",
                        why="no answer within %d s" % timeout_s, home=self.home)
                    if not closed:
                        continue        # answered at the last moment: read it
                    self.stream.append("approval", {"phase": "timeout", "id": ident})
                    return denied(
                        "%s: the operator did not answer approval #%d within %d s, so the"
                        " call is denied. Do not retry it at once: say in chat what you"
                        " need it for, or go another way." % (reason, ident, timeout_s))
                await asyncio.sleep(min(self.poll_s, max(0.0, deadline - loop.time())))
        except asyncio.CancelledError:
            # the SDK cancelled the hook (an interrupt, a closing client):
            # close the request off the loop, never awaited, and go on
            loop.run_in_executor(None, lambda: approvals.close(
                self.root, row, event="cancelled", why="the turn was interrupted",
                home=self.home))
            self.stream.append("approval", {"phase": "cancelled", "id": ident,
                                            "why": "the turn was interrupted"})
            raise
        except Exception:
            # a store that failed mid-wait: the callback fails closed (a
            # deny), and nothing must stay open for the operator to answer
            await asyncio.to_thread(approvals.close, self.root, row, event="cancelled",
                                    why="the wait failed", home=self.home)
            raise
        finally:
            self._waiting -= 1
            if self._waiting == 0:
                self._to("running", "approval #%d settled" % ident,
                         only_from="waiting_permission")

    async def _open_request(self, **kw):
        """approvals.request on a worker thread. A cancel that lands while
        the thread works (the row may be committed before the await resumes)
        still closes the request: whichever of the thread and the cancel
        comes second closes it, so it is never left open for the operator."""
        lock = threading.Lock()
        state = {"row": None, "cancelled": False, "closed": False}

        def close(row):
            approvals.close(self.root, row, event="cancelled", why="the turn was interrupted",
                            home=self.home)

        def make():
            row = approvals.request(self.root, self.slug, self.home, pid=os.getpid(), **kw)
            with lock:
                state["row"] = row
                late = state["cancelled"] and not state["closed"]
                state["closed"] = state["closed"] or late
            if late:
                close(row)
            return row
        try:
            return await asyncio.get_running_loop().run_in_executor(None, make)
        except asyncio.CancelledError:
            with lock:
                state["cancelled"] = True
                row = state["row"] if not state["closed"] else None
                state["closed"] = state["closed"] or row is not None
            if row is not None:
                threading.Thread(target=close, args=(row,), daemon=True).start()
            raise

    def _poll(self, ident):
        """(answered row or None, cancel reason or None), on a worker
        thread. A row closed by someone else (the console's sweep) reads as
        a cancel."""
        row = decisions.show(ident, root=self.root)
        if row is None:
            return None, "the approval is gone from the register"
        if row["status"] == "answered":
            return row, None
        if row["status"] != "open":
            return None, row.get("closed_reason") or "withdrawn"
        return None, self.cancelled()

    def _answered(self, row, reason):
        option = row.get("answer_option")
        note = (row.get("answer") or "").strip()
        if note == decisions.option_text(row, option):
            note = ""
        self.stream.append("approval", {"phase": "answered", "id": row["id"],
                                        "option": option, "by": row.get("answered_by")})
        if option in ("once", "remember"):
            # defence in depth: the console is the one place that answers
            # an approval, under a logged-in user (decisions.answer); a row
            # that reads answered from anywhere else runs nothing
            if row.get("answered_via") != APPROVED_VIA:
                return denied("%s: approval #%d reads answered %r, but not in the console,"
                              " so the call is denied" % (reason, row["id"],
                                                          row.get("answered_via")))
            return "allow", ""
        said = " (%s)" % note if note else ""
        return denied("%s: the operator (%s) denied approval #%d%s"
                      % (reason, row.get("answered_by") or "operator", row["id"], said))
