"""EmbeddedRunner: a regular cousin whose model runs inside an app.

Everything that makes it a cousin is here, on the console machine: the
home, the inbox, memory, the framework's tools, the generations. The app
holds the model. It reaches this runner through the queen with a hive
token (`embed_door`), and it only ever calls out:

  open    take the cousin: the lease, the system prompt, the tools, the model
  next    wait for a turn (long poll)
  tool    run one of the cousin's tools, here, against the live turn
  may     ask policy.toml about a tool of the app's own before running it
  event   what the model wrote and which of the app's tools it used
  watch   wait for an interrupt or a message that landed in the turn
  done    the turn is over: usage, context use, the error if it failed
  say     a line of the app's own (channel:<app>, or channel:<app>/<room>)
  close   give the cousin back

The rules a caller may rely on:

- One app at a time. The lease lasts as long as the app is heard from
  (`lease_s`); a second app is refused while it does.
- A turn's rows close with its result, as on every lane. A turn that was
  cut puts them back, and they say so when they come again. Only an app
  lost with a turn `next` had handed it counts: the second time they fail,
  so a message that kills the app cannot do it for ever. A handoff that does
  it twice becomes an emergency one. A turn no app took is given back as it
  was. A person's interrupt closes them, whatever comes after.
- `next` hands the same turn again until the app has said something about
  it, and `tool` answers a call id it already ran with the same result: a
  lost answer never runs anything twice.
- A turn's text answers the turn's own thread. A line of the app's folds
  only into a turn of its thread, so the app always knows whom it answers.
- The model session is the app's. The runner keeps its id: an app that
  comes back with it goes on where it was, any other gets a new session
  that starts with the state digest.

docs/reference/runners.md, "The embedded kind"; the wire is in
docs/reference/hive-api.md, "Embedded cousins".
"""
import json
import re
import threading
import time
import tomllib
import unicodedata
import uuid
from pathlib import Path

from cousin_lib import boot, channel, recording, session, usage
from cousin_lib.delivery import DELIVERED, FAILED, QUEUED, Item, thread_id
from cousin_lib.runner import contract, cost_cap, envelope, hooks, restart_note, tools, wake
from cousin_lib.runner import rollover as _rollover
from cousin_lib.runner.base import (FOLDED_KINDS, FOLDED_SOURCE, INTERRUPT, LOOK_WAIT_S, NO_TURN,
                                    Receipt, StoreBusy)
from cousin_lib.runner.embed_door import Door, Refused
from cousin_lib.runner.inbox import RunnerInbox
from cousin_lib.runner.policy import Policy
from cousin_lib.runner.state import StateMachine
from cousin_lib.runner.stream import EventStream
from cousin_lib.runner.turn import Turn

LANE = "embedded"
# The protocols this runner speaks, the newest first. A new field, verb or
# kind is no new protocol: each side ignores what it does not know. A new
# number means an older app would misbehave, and the old one stays served
# for a while (docs/reference/hive-api.md, "Embedded cousins").
PROTOCOLS = (1,)
TEXT_CHARS = 2000              # a tool result's bound on the stream (the opencode lane's)
THINKING_CHARS = 8000
REPLY, SEND = "reply", "send"
_PREFIX = re.compile(r"^[A-Za-z0-9_-]{0,40}$")
_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
ID_FORM = "1 to 128 of A-Z, a-z, 0-9 and . _ : -"
# A model session that is resumed holds the cut as "[Request interrupted by
# user]", and a cousin that takes it for a person's stop does not go on.
BEGUN = ("[runner] this message was already being answered when its turn was cut, by a restart, a"
         " lost connection or a limit. No person stopped you: finish it. What you did then stands,"
         " so check before you do it again.")
LOSSES = 2                     # a row an app was lost with this often is not given to one again
TOO_LARGE = "[an image is attached, too large to send to the app: %s]"

# Added after the contract: what is different for a cousin inside an app.
APP_NOTE = """# Where you run

You run inside an app, `{app}`, which holds your model. Your home is on
the console machine, and the framework's tools above act there: a file
path you give them is a path on that machine. Tools the app gives you
beside them are the app's own and act where the app runs.

A line on `channel:{app}`, or on `channel:{app}/<room>` for one room of it,
comes from the app. In a turn on such a thread your text is the answer: the
app gives it to whoever spoke there. Write only what they should read, and
do not use `{reply}` for it."""


def _agent_table(home):
    try:
        return tomllib.loads((Path(home) / "cousin.toml").read_text()).get("agent") or {}
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _count(value):
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):      # JSON has 1e999
        return 0


def _amount(value):
    """A number the app reported, or None: never a guess."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value \
            or value in (float("inf"), float("-inf")) or value < 0:
        return None
    return float(value)


def _session_id(body):
    """The model session a call names, or None. One this page cannot keep is
    refused: dropped in silence, it could never be resumed."""
    named = body.get("session")
    if named is not None and (not isinstance(named, str) or not _ID.match(named)):
        raise Refused(400, "session must be " + ID_FORM)
    return named


def _seen_ids(body):
    seen = body.get("seen")
    if seen is None:
        return []
    if not isinstance(seen, list) or any(isinstance(i, bool) or not isinstance(i, (int, float))
                                         for i in seen):
        raise Refused(400, "seen must be a list of message numbers, as watch gave them")
    return seen


class _Lease:
    """The app that holds the cousin."""

    def __init__(self, app, instance, *, folds, prefix):
        self.id = uuid.uuid4().hex
        self.app, self.instance, self.folds, self.prefix = app, instance, folds, prefix
        self.since = time.time()
        self.seen = time.monotonic()


class _Live:
    """The turn the app is running."""

    def __init__(self, number, row, content, *, handoff=False, fresh=False):
        self.id, self.row, self.content = number, row, content
        self.handoff, self.fresh = handoff, fresh
        self.folded = {}         # row id -> (row, content): handed to the app mid-turn
        self.seen = set()        # the folded rows the app says it has
        self.handed = set()      # those `watch` gave it, whether it says so or not
        self.shown = set()       # the rows the chat shows as seen
        self.calls = {}          # call id -> [Event, (text, is_error)]
        self.open_tools = {}     # the app's own tools still running: id -> (name, input)
        self.replied = hooks.ReplyLedger()
        self.gated = False       # sent back once for a missing reply
        self.more = (None, None) # that `done`'s call id, and what it was answered
        self.told = (None, 0.0)  # what `watch` last handed out, and when
        self.taken = None        # when the app got it: from then on a model may have it
        self.acked = False       # the app has spoken about this turn
        self.worked = False      # a tool ran in it
        self.marked = set()      # the rows that were first given to a model in this turn
        self.interrupt = None    # when a person's interrupt was asked
        self.done = None         # the app's own end of it
        self.late = None         # its `done` for a turn the runner's stop had cut
        # (kind, why), a turn ended without the app: stop, closed, lost, interrupted, stuck
        self.cut = None
        self.over = False
        self.active = time.monotonic()

    def rows(self):
        """The rows the model has: the first, and those the app confirmed."""
        first = [self.row] if self.row is not None else []
        return first + [r for i, (r, _) in self.folded.items() if i in self.seen]

    def unseen(self):
        return [r for i, (r, _) in self.folded.items() if i not in self.seen]


class EmbeddedRunner:
    kind = LANE
    UNSUPPORTED = ()
    PLUGIN_ITEMS = ()
    poll_s = 0.2
    # an app not heard from for this long has lost the cousin
    lease_s = 90.0
    # the longest a `next` or `watch` is held
    wait_max_s = 25.0
    # what a `watch` already handed out, and the app has not acted on, comes again after this
    watch_again_s = 1.0
    # how long an interrupted turn waits for the app to end it
    interrupt_grace_s = 15.0
    # how long a runner that stops waits for the app's last word on the turn it cut
    stop_grace_s = 2.0
    # a handoff the model cannot be asked for is asked again for this long
    handoff_again_s = 3600.0
    # a turn in which nothing happens (no event, no tool) for this long is stuck
    idle_timeout_s = 3600.0

    def __init__(self, home, *, policy=None, registry=None, handoff_deadline_s=None,
                 recorder=None):
        self.home = Path(home).absolute()
        from cousin_lib.runner.main import export_environment, root_for
        export_environment(self.home, overwrite=False)
        self.root = root_for(self.home)
        agent = _agent_table(self.home)
        self.model, self.effort = agent.get("model"), agent.get("effort")
        self.reply_gate = agent.get("reply_gate", True) is not False
        self.peer_gate = agent.get("peer_gate", True) is not False
        self.rollover_at_percent = _rollover.percent_limit(agent)
        self.policy = policy if policy is not None else Policy.load(self.home)
        self.session_id = "embedded-" + uuid.uuid4().hex[:8]   # the stream's, the claimant
        self.stream = EventStream(self.home, self.session_id)
        self._store_busy = StoreBusy(self.stream)
        self.inbox = RunnerInbox(self.home, self._store_busy)
        self.machine = StateMachine(on_change=self._on_state)
        self.turn = Turn()
        if registry is None:
            registry, notice = tools.resolve_registry(self.home, self.root)
            if notice is not None:
                self.stream.append("policy", notice)
        tools.check_registry(registry)
        self.registry = registry
        slug, name = self._identity()
        self.tool_context = tools.ToolContext(home=self.home, slug=slug, name=name, root=self.root,
                                              turn=self.turn, policy=self.policy,
                                              stream=self.stream, registry=registry)
        self.handoff_box = _rollover.HandoffBox()
        self.tool_context.on_handoff = self.handoff_box.set
        self.handoff_deadline_s = float(handoff_deadline_s or _rollover.HANDOFF_DEADLINE_S)
        self.hysteresis = _rollover.Hysteresis()
        self.recorder = recorder or (lambda payload: recording.handle(
            payload, self.home, self.root, slug=slug))
        self.fatal = None
        self._usage_client, self._spent = uuid.uuid4().hex, 0.0
        self._stop = threading.Event()
        self._thread = None
        self._cv = threading.Condition(threading.RLock())
        self._lease = None
        self._live = self._last = None      # the turn, and the one before it
        self._turns = 0
        on_file = self._read_session()
        # the open rows a model was given: row id -> how often an app was lost with it
        self._given = self._given_on_file(on_file)
        self._refused = {}             # a handoff's row -> since when no model could be asked
        self._had_session = bool(on_file.get("session_id"))
        # the app's model session: the id to come back with, None until one is named
        self._session = on_file.get("session_id") if on_file.get("lane") == LANE else None
        self._fresh = self._session is None     # the next turn starts a new model session
        self._begun = False                     # that session's start hooks and digest are done
        self._owed = False                      # its digest's turn failed: the next one carries it
        self._digest_id = on_file.get("digest")
        self._door = Door(self.home, self._serve)

    def _identity(self):
        from cousin_lib.config import CousinConfig
        try:
            cfg = CousinConfig.load(self.home)
            return cfg.slug, cfg.name
        except Exception:  # noqa: BLE001 - a thin toml still runs; the dir names it
            return self.home.name, self.home.name.capitalize()

    def _on_state(self, old, new, detail):
        self.stream.append("state", {"from": old, "to": new, "detail": detail})

    def _error(self, what, exc=None):
        self.stream.append("error", {"error": what if exc is None else "%s: %s: %s"
                                     % (what, type(exc).__name__, exc)})

    # -- Runner protocol -----------------------------------------------------
    def start(self):
        if self._thread is not None:
            return
        # a runner that died: what it had given to a model says so by itself
        restart_note.clear(self.home)
        for row_id in list(self._given):
            row = self.inbox.get(row_id)
            if row is None or row["state"] == "done":
                del self._given[row_id]
        self._door.start()
        self._thread = threading.Thread(target=self._main, name="embedded-runner", daemon=True)
        self._thread.start()

    def stop(self, *, timeout=30.0):
        if self.machine.state == "stopped":
            return
        self._stop.set()
        with self._cv:
            self._cv.notify_all()
        wake.poke(self.home)
        if self._thread is not None:
            self._thread.join(timeout)
        self._door.stop()
        self.turn.end()
        with self._cv:
            if self.machine.state != "stopped":
                self.machine.to("stopped")

    def state(self):
        return self.machine.state

    def enqueue(self, item):
        if not isinstance(item, Item):
            raise TypeError("enqueue() takes a delivery.Item")
        inbox_id = self.inbox.put(item)
        wake.poke(self.home)
        return Receipt(inbox_id=inbox_id, outcome=QUEUED)

    def interrupt(self):
        with self._cv:
            live = self._live
            if self.machine.state != "running" or live is None or live.over:
                return False
            live.interrupt = live.interrupt or time.monotonic()
            self._cv.notify_all()
        return True

    def rollover(self, reason):
        """One `flip` row, claimed at the next turn boundary; waits for it.
        With no app there is nobody to write the handoff: the row waits in
        the inbox and this says so at once."""
        if self.worker_alive() and not self._app_here():
            _rollover.put_once(self.inbox, self.home, reason)
            return {"ok": False, "reason": "no app holds this cousin: the rollover is queued and"
                                           " runs when the app is back"}
        return _rollover.request(self.inbox, self.home, reason, alive=self.worker_alive,
                                 timeout=self.handoff_deadline_s + _rollover.WAIT_SLACK_S)

    def events(self, after=None):
        return self.stream.tail(after=after)

    def unsupported(self):
        return list(self.UNSUPPORTED)

    def plugin_items(self):
        return list(self.PLUGIN_ITEMS)

    def worker_alive(self):
        return self._thread is not None and self._thread.is_alive()

    # -- the app's calls (the door's threads) ----------------------------------
    def _serve(self, verb, body):
        if verb == "status":
            return self.app_status()
        if self._stop.is_set() and verb in ("open", "next", "say"):     # a live turn may still end
            raise Refused(503, "the cousin's runner is stopping")
        if verb == "open":
            return self._do_open(body)
        with self._cv:
            lease = self._holder(body)
        return getattr(self, "_do_" + verb)(lease, body)

    def app_status(self):
        """What the console shows: who holds the cousin, and since when."""
        with self._cv:
            lease, live = self._lease, self._live
            out = {"connected": lease is not None, "state": self.machine.state,
                   "turn": live.id if live is not None and not live.over else None,
                   "session": self._session}
            if lease is not None:
                out.update(app=lease.app, since=lease.since,
                           silent_s=round(time.monotonic() - lease.seen, 1))
        out["waiting"] = self.inbox.pending()
        return out

    def _holder(self, body):
        """The lease this call names, touched. 410 tells the app to open again."""
        lease = self._lease
        if lease is None or body.get("lease") != lease.id:
            raise Refused(410, "this lease is over: open again")
        lease.seen = time.monotonic()
        return lease

    def _turn_of(self, body):
        """The live turn this call names; 409 for one that is over."""
        live = self._live
        if live is None or live.over or live.done is not None or live.cut is not None \
                or body.get("turn") != live.id:
            raise Refused(409, "that turn is over", over=True)
        self._spoke(live)
        return live

    @staticmethod
    def _spoke(live):
        """The app spoke about the turn, so it has it, also when it never
        asked `next` for it. Under _cv."""
        live.acked = True
        if live.taken is None:
            live.taken = live.active = time.monotonic()

    @staticmethod
    def _closed_rows(live):
        """Its messages do not come again: the app ended the turn, or a
        person's interrupt or a limit did. Under _cv."""
        return live.done is not None or \
            (live.cut is not None and live.cut[0] in ("interrupted", "stuck"))

    def _take_session(self, named):
        """The app names its model session, in a turn of it: kept, so it can
        come back to it. From here on it exists. Under _cv."""
        if named is None:
            return
        self._fresh = False
        if named != self._session:
            self._session, self._had_session = named, True
            self._save_session()

    def _do_open(self, body):
        app, instance = body.get("app"), body.get("instance")
        protocol = body.get("protocol", 1)
        if protocol not in PROTOCOLS:
            raise Refused(426, "this console speaks protocol %s and the app %s: take the console's"
                               " own copy of the program" % (", ".join(map(str, PROTOCOLS)), protocol),
                          protocols=list(PROTOCOLS))
        if not isinstance(app, str) or not channel.NAME.match(app):
            raise Refused(400, "app must be 1-32 of a-z, 0-9 and -, starting with a letter or digit")
        if not isinstance(instance, str) or not _ID.match(instance):
            raise Refused(400, "instance must be an id of the app's own, the same at every open: "
                          + ID_FORM)
        prefix = body.get("tool_prefix", "")
        if not isinstance(prefix, str) or not _PREFIX.match(prefix):
            raise Refused(400, "tool_prefix must be at most 40 of A-Z, a-z, 0-9, _ and -")
        wanted = _session_id(body)
        with self._cv:
            held = self._lease
            if held is not None and held.instance != instance:
                silent = time.monotonic() - held.seen
                raise Refused(409, "%s already holds this cousin (heard from %d s ago)"
                              % (held.app, silent), app=held.app, silent_s=round(silent, 1))
            live = self._live
            if live is not None and not live.over and live.done is None:
                self._lose(live, "the app opened again in the middle of the turn")
            resume = wanted is not None and wanted == self._session and not self._fresh
            if not resume:
                self._session = None                       # the session it had is gone
                if not self._fresh:
                    self._fresh, self._begun = True, False
            lease = self._lease = _Lease(app, instance, folds=body.get("folds") is True,
                                         prefix=prefix)
            self.stream.append("system", {"subtype": "app", "app": app, "connected": True,
                                          "resumed": resume})
            self._cv.notify_all()
        wake.poke(self.home)
        return {"protocol": protocol, "lease": lease.id, "slug": self.tool_context.slug,
                "name": self.tool_context.name, "resume": resume, "system": self._system(lease),
                "tools": [{"name": d["name"], "description": d["description"],
                           "input_schema": d["inputSchema"]}
                          for d in tools.tool_definitions(self.registry)],
                "model": self.model, "effort": self.effort,
                "generation": boot.read_generation(self.home), "lease_seconds": self.lease_s,
                "wait_seconds": self.wait_max_s}

    def _system(self, lease):
        """The composed system prompt, the tools named as this app names them."""
        from cousin_lib.runner import prompt

        def named(name):
            return lease.prefix + name
        text = prompt.compose_system_prompt(self.home, root=self.root, registry=self.registry,
                                            tool_name=named, runner="the embedded runner",
                                            call_form=True, skill_hint=False, shell_tool=False,
                                            other_servers=None)
        return "%s\n\n%s\n" % (text.rstrip(), APP_NOTE.format(app=lease.app, reply=named(REPLY)))

    def _wait_s(self, body):
        return min(_amount(body.get("wait")) or 0.0, self.wait_max_s)

    def _hold(self, lease, until):
        """One slice of a long poll, the app counted as heard from. Under _cv."""
        self._cv.wait(max(0.0, min(until - time.monotonic(), 1.0)))
        if self._lease is not lease:
            raise Refused(410, "this lease is over: open again")
        lease.seen = time.monotonic()

    def _do_next(self, lease, body):
        until = time.monotonic() + self._wait_s(body)
        with self._cv:
            while True:
                live = self._live
                if live is not None and not live.over and live.done is None and live.cut is None:
                    if live.acked:
                        raise Refused(409, "turn %d is still open: end it with done" % live.id,
                                      turn=live.id)
                    if live.taken is None:
                        live.taken = live.active = time.monotonic()
                    return {"turn": self._turn_payload(lease, live)}
                if self._stop.is_set():
                    raise Refused(503, "the cousin's runner is stopping")
                if time.monotonic() >= until:
                    return {"turn": None}
                self._hold(lease, until)

    def _turn_payload(self, lease, live):
        row = live.row or {}
        out = {"id": live.id, "kind": "handoff" if live.handoff else "message",
               "message": row.get("id"), "content": live.content, "thread": row.get("thread_id"),
               "source": row.get("source"), "sender": row.get("sender"), "fresh": live.fresh,
               "generation": boot.read_generation(self.home)}
        if live.fresh:
            out["system"] = self._system(lease)     # a new session reads the files as they are now
        return out

    def _do_watch(self, lease, body):
        """Until an interrupt, a message for this turn, or the wait is over.
        A message is handed again until the app names it in `seen`."""
        until, seen = time.monotonic() + self._wait_s(body), _seen_ids(body)
        with self._cv:
            while True:
                live = self._live
                if live is None or live.over or live.done is not None or live.cut is not None \
                        or live.id != body.get("turn"):
                    return {"over": True, "interrupt": False, "messages": []}
                self._spoke(live)
                self._see(live, seen)
                waiting = [{"id": i, "thread": r["thread_id"], "content": c}
                           for i, (r, c) in live.folded.items() if i not in live.seen]
                now, news = time.monotonic(), (bool(live.interrupt), [m["id"] for m in waiting])
                again = live.told[1] + self.watch_again_s if news == live.told[0] else now
                if any(news) and now >= again or now >= until:
                    live.told = (news, now)
                    live.handed.update(m["id"] for m in waiting)
                    return {"over": False, "interrupt": news[0], "messages": waiting}
                self._hold(lease, min(until, again) if any(news) else until)

    def _see(self, live, seen):
        for i in seen:
            if i in live.folded and i not in live.seen:
                live.seen.add(i)
                live.replied.prompted(live.folded[i][0]["thread_id"])

    def _do_tool(self, lease, body):
        name, args, call = body.get("name"), body.get("args"), body.get("call")
        if not isinstance(name, str) or not name or not isinstance(call, str) or not _ID.match(call):
            raise Refused(400, "tool needs name, and call: an id of this one call, " + ID_FORM)
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise Refused(400, "args must be an object")
        named = _session_id(body)
        with self._cv:
            live = self._turn_of(body)
            self._take_session(named)
            entry = live.calls.get(call)
            mine = entry is None
            if mine:
                entry = live.calls[call] = [threading.Event(), None]
                live.active, live.worked = time.monotonic(), True
        if not mine:
            # the same call again: its answer was lost on the way. Never run twice.
            while not entry[0].wait(1.0):
                with self._cv:
                    self._holder(body)
            return {"text": entry[1][0], "is_error": entry[1][1]}
        try:
            entry[1] = self._run_tool(live, name, args, call)
        except BaseException as exc:
            entry[1] = ("%s: %s" % (type(exc).__name__, exc), True)
            raise
        finally:
            entry[0].set()
            with self._cv:
                live.active = lease.seen = time.monotonic()
        return {"text": entry[1][0], "is_error": entry[1][1]}

    def _run_tool(self, live, name, args, call):
        full = contract.sdk_tool_name(name)
        self.stream.append("tool", {"id": call, "name": full, "input": args})
        decision, reason = self.policy.decide(full, args)
        if decision != "allow":
            text, is_error = "denied by policy: " + reason, True
            self.stream.append("policy", {"tool": full, "decision": "deny", "reason": reason})
        else:
            self._record("PreToolUse", full, args, call)
            text, is_error = tools.call(self.tool_context, name, args)
            text = "" if text is None else str(text)
            self._record("PostToolUseFailure" if is_error else "PostToolUse", full, args, call,
                         text)
        self.stream.append("tool_result", {"tool_use_id": call, "is_error": is_error,
                                           "text": text[:TEXT_CHARS]})
        if not is_error:
            with self._cv:
                if name == REPLY:
                    live.replied.note(args)
                elif name == SEND:
                    live.replied.note_send(args)
        return text, is_error

    def _do_may(self, lease, body):
        """policy.toml on a tool of the app's own, asked before it runs."""
        name, args = body.get("name"), body.get("args") or {}
        if not isinstance(name, str) or not name or not isinstance(args, dict):
            raise Refused(400, "may needs name, and args as an object")
        decision, reason = self.policy.decide(name, args)
        if decision != "allow":
            self.stream.append("policy", {"tool": name, "decision": "deny", "reason": reason})
        return {"allow": decision == "allow", "reason": reason}

    def _do_event(self, lease, body):
        named, events = _session_id(body), body.get("events") or []
        if not isinstance(events, list):
            raise Refused(400, "events must be a list")
        with self._cv:
            live = self._turn_of(body)
            self._take_session(named)
            live.active = time.monotonic()
        for event in events:
            if isinstance(event, dict):
                self._on_event(live, event)
        return {"ok": True, "interrupt": bool(live.interrupt)}

    def _on_event(self, live, event):
        kind, text = event.get("kind"), str(event.get("text") or "")
        if kind == "text" and text:
            self.stream.append("text", {"text": text})
        elif kind == "thinking" and text:
            payload = {"length": len(text), "text": text[:THINKING_CHARS]}
            if len(text) > THINKING_CHARS:
                payload["truncated"] = True
            self.stream.append("thinking", payload)
        elif kind == "tool" and event.get("name"):
            call, name = str(event.get("id") or uuid.uuid4().hex), str(event["name"])
            args = event.get("input") if isinstance(event.get("input"), dict) else {}
            with self._cv:
                live.open_tools[call], live.worked = (name, args), True
            self.stream.append("tool", {"id": call, "name": name, "input": args})
            self._record("PreToolUse", name, args, call)
        elif kind == "tool_result":
            call, failed = str(event.get("id") or ""), event.get("is_error") is True
            with self._cv:
                name, args = live.open_tools.pop(call, (None, None))
            self.stream.append("tool_result", {"tool_use_id": call, "is_error": failed,
                                               "text": text[:TEXT_CHARS]})
            if name is not None:
                self._record("PostToolUseFailure" if failed else "PostToolUse", name, args, call,
                             text)

    def _do_done(self, lease, body):
        """The turn is over, unless somebody still waits for an answer: then
        `more` is what to put to the model, once, in the same session."""
        named, seen, call = _session_id(body), _seen_ids(body), body.get("call")
        if call is not None and (not isinstance(call, str) or not _ID.match(call)):
            raise Refused(400, "call must be an id of this one call, " + ID_FORM)
        with self._cv:
            live, last = self._live, self._last
            if last is not None and body.get("turn") == last.id and self._closed_rows(last):
                return {"ok": True}                 # late, or its answer was lost: the next turn began
            if live is not None and body.get("turn") == live.id \
                    and (live.over or live.done is not None or live.cut is not None):
                if live.done is None and live.cut[0] == "stop":
                    if live.late is None and not live.over:
                        self._take_session(named)
                        live.late = body
                        self._cv.notify_all()
                    raise Refused(409, "the runner's stop cut that turn: its messages come again",
                                  over=True)
                if live.done is None and not live.handoff \
                        and live.cut[0] in ("interrupted", "stuck"):
                    self._take_session(named)       # ended here first: its session goes on
                if self._closed_rows(live):
                    return {"ok": True}             # as it asks
            live = self._turn_of(body)
            self._take_session(named)
            if call is not None and call == live.more[0]:
                return {"ok": False, "more": live.more[1]}      # the same: that answer was lost
            self._see(live, seen)
            missing = [] if body.get("is_error") is True else self._unanswered(live)
            if missing:
                live.gated = True
                for event in hooks.gate_events(missing):
                    self.stream.append("gate", event)
                text = "[runner] " + hooks.reply_gate_reason(missing)
                live.more = (call, [{"type": "text", "text": text}])
                return {"ok": False, "more": live.more[1]}
            live.done = body
            if not (body.get("is_error") is True and body.get("retry") is True):
                self._fresh = False                 # the model was asked: its session exists
            self._cv.notify_all()
        return {"ok": True}

    def _unanswered(self, live):
        """The threads still owed an answer (the reply and peer gates),
        asked once a turn. Under _cv."""
        if live.gated or live.handoff or live.interrupt or self._stop.is_set() \
                or not (self.reply_gate or self.peer_gate):
            return []
        threads = list(dict.fromkeys(r["thread_id"] for r in live.rows()))
        return live.replied.unanswered(threads, humans=self.reply_gate, peers=self.peer_gate)

    def _do_say(self, lease, body):
        text, sender, key = body.get("text"), body.get("sender"), body.get("id")
        room = body.get("room")
        if not isinstance(text, str) or not text.strip() or len(text) > channel.MAX_BODY:
            raise Refused(400, "text must be 1 to %d characters" % channel.MAX_BODY)
        if sender is not None and (not isinstance(sender, str) or len(sender) > 64 or any(
                unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in sender)):
            raise Refused(400, "sender must be a name of at most 64 characters, on one line and"
                               " with no control characters")
        if key is not None and (not isinstance(key, str) or not _ID.match(key)):
            raise Refused(400, "id must be " + ID_FORM)
        if room is not None and (not isinstance(room, str) or not channel.NAME.match(room)):
            raise Refused(400, "room must be 1-32 of a-z, 0-9 and -, starting with a letter or digit")
        thread = thread_id("channel", lease.app if room is None else "%s/%s" % (lease.app, room))
        row = self.inbox.put(Item(thread, "chat", text.strip(),
                                  sender=(sender or "").strip() or lease.app),
                             key="embed:%s:%s" % (lease.app, key) if key else None)
        wake.poke(self.home)
        return {"ok": True, "id": row}

    def _do_close(self, lease, body):
        with self._cv:
            live = self._live
            if live is not None and not live.over and live.done is None:
                live.cut = live.cut or ("closed", "the app closed in the middle of the turn")
            self._gone(lease, "closed")
        return {"ok": True}

    def _gone(self, lease, why):
        """Under _cv."""
        if self._lease is lease:
            self._lease = None
            self.stream.append("system", {"subtype": "app", "app": lease.app, "connected": False,
                                          "why": why})
            self._cv.notify_all()

    # -- the model session on file ---------------------------------------------
    def _session_path(self):
        return self.home / "data" / "runner-session.json"

    def _read_session(self):
        try:
            d = json.loads(self._session_path().read_text())
        except (OSError, ValueError):
            return {}
        return d if isinstance(d, dict) else {}

    @staticmethod
    def _given_on_file(on_file):
        given = on_file.get("given") if on_file.get("lane") == LANE else None
        return {int(i): _count(n) for i, n in given.items() if i.isdecimal()} \
            if isinstance(given, dict) else {}

    def _save_session(self):
        path = self._session_path()
        with self._cv:                      # the door's threads write it too
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps({"session_id": self._session, "lane": LANE,
                                           "generation": boot.read_generation(self.home),
                                           "digest": self._digest_id, "given": self._given,
                                           "updated": time.time()}))
                tmp.replace(path)
            except OSError as exc:       # the next start begins a new session, that is all
                self._error("runner-session.json", exc)

    # -- the loop ----------------------------------------------------------------
    def _app_here(self):
        """An app holds the cousin. A lease nobody spoke for in `lease_s` ends here."""
        with self._cv:
            lease = self._lease
            if lease is not None and time.monotonic() - lease.seen > self.lease_s:
                self._gone(lease, "not heard from for %d s" % self.lease_s)
            return self._lease is not None

    def _main(self):
        try:
            with wake.listen(self.home, self._error) as listener:
                while not self._stop.is_set():
                    try:
                        if not self._step(listener):
                            listener.wait(self.poll_s)
                    except Exception as exc:  # noqa: BLE001 - never a silent death
                        if self._store_busy.failed(exc):
                            time.sleep(1.0)       # another writer holds the store: again
                            continue
                        self._recover(exc)
                        time.sleep(0.2)
        finally:
            self.inbox.last_try()

    def _step(self, listener):
        """One look at the inbox; True when it did something."""
        if not self._app_here():
            # nobody to run a turn: rows wait, unclaimed, for the app. An
            # interrupt has nothing to interrupt whoever is here.
            for row in self.inbox.open_rows(INTERRUPT):
                if row["state"] == "queued" and self.inbox.claim_id(
                        row["id"], claimant=self.session_id) is not None:
                    self.inbox.done(row["id"], FAILED, NO_TURN)
            return False
        if self._fresh and not self._begun:
            self._begin_session()
            return True
        rows = self.inbox.claim(limit=1, claimant=self.session_id)
        self._store_busy.claimed()
        if not rows:
            return False
        row = rows[0]
        if row["source"] == INTERRUPT:
            self.inbox.done(row["id"], FAILED, NO_TURN)
        elif row["source"] == "flip":
            self._rollover_row(row)
        else:
            row = cost_cap.admit(self.home, row, inbox=self.inbox, stream=self.stream,
                                 root=self.root)
            if row is not None:
                self._turn(row)
        return True

    def _recover(self, exc):
        message = "%s: %s" % (type(exc).__name__, exc)
        with self._cv:
            live = self._live
            if live is not None and not live.over:
                live.cut, live.over = live.cut or ("stuck", message), True
                self._cv.notify_all()
            if self.machine.state in ("idle", "running", "rolling_over"):
                self.machine.to("errored", message)
        for row in live.rows() + live.unseen() if live is not None else ():
            try:                            # none may stay claimed until the next start
                now = self.inbox.get(row["id"])
                if now is not None and now["state"] == "claimed" \
                        and now["claimant"] == self.session_id:
                    self._close_row(row, FAILED, message)
            except Exception as err:  # noqa: BLE001 - the others still get their end
                self._error("a message could not be closed", err)
        self.turn.end()
        self._error(message)
        with self._cv:
            if self.machine.state == "errored":
                self.machine.to("idle", "recovered")

    def _begin_session(self):
        """A new model session: the start hooks, then the digest as its first
        message when there is state to carry (the sdk lane's rule)."""
        self._begun, self._owed = True, False
        for what, step in (("generation start", lambda: boot.mark_generation_start(self.home)),
                           ("start hooks", lambda: session.run_phase(self.home, "start"))):
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - the session runs on without it
                self._error(what, exc)
        with_digest = self._had_session or (self.home / "STATUS.md").exists() \
            or (self.home / "data" / "handoff.md").exists()
        self.stream.append("system", {"subtype": "fresh", "digest": with_digest})
        if with_digest:
            self._put_digest(boot.read_generation(self.home))

    def _put_digest(self, generation):
        """Queue the digest row and claim nothing: it ranks first. One that
        still waits from an earlier start is superseded, never read twice."""
        try:
            old = self.inbox.get(self._digest_id) if self._digest_id else None
            if old is not None:
                self.inbox.done_if_queued(old["id"], DELIVERED, "a newer digest took its place",
                                          body=old["body"])
            self._digest_id = self.inbox.put(Item("system", "boot", self._digest(generation),
                                                  sender="runner"), rank=0)
        except Exception as exc:  # noqa: BLE001 - the session runs on without one
            self._digest_id = None
            self._error("the digest row could not be stored", exc)
        self._save_session()                    # a restart finds the row and supersedes it
        return self._digest_id

    def _digest(self, generation):
        from cousin_lib.runner import prompt
        slug = self.tool_context.slug
        try:
            return prompt.state_digest(self.home, root=self.root, slug=slug,
                                       generation=generation)["text"]
        except Exception as exc:  # noqa: BLE001 - degraded, never none
            return _rollover.degraded_digest(self.home, slug=slug, generation=generation,
                                             error="%s: %s" % (type(exc).__name__, exc))

    # -- turns ---------------------------------------------------------------------
    def _content(self, row):
        """The row as the model reads it, in the Messages API's content blocks."""
        if row["id"] in self._given:
            row = dict(row, note="\n".join(n for n in (row.get("note"), BEGUN) if n))
        item = Item(row["thread_id"], row["source"], row["body"], sender=row["sender"],
                    attachments=tuple(row["attachments"]), context=row["context"],
                    message_id=row["message_id"], note=envelope.row_note(row),
                    quote=row.get("quote") or "")
        blocks = []
        for block in envelope.render_message(item)["message"]["content"]:
            text = block.get("text") or ""
            if text.startswith("[image attached, too large"):       # its path is on this machine
                block = {"type": "text", "text": TOO_LARGE % Path(text[:-1].split()[-1]).name}
            blocks.append(block)
        return blocks

    def _offer(self, row, content, *, handoff=False):
        with self._cv:
            self._turns += 1
            self._last, live = self._live, _Live(self._turns, row, content, handoff=handoff,
                                                 fresh=self._fresh)
            self._live = live
            if row is not None:
                self._mark(live, row)
        return live

    def _mark(self, live, row):
        """On file before the app has it: a runner that dies in the turn
        leaves word that the row was given to a model. Under _cv."""
        if row["id"] not in self._given:
            self._given[row["id"]] = 0
            live.marked.add(row["id"])
            self._save_session()

    def _turn(self, first):
        try:
            content = self._content(first)
        except Exception as exc:  # noqa: BLE001 - a broken attachment fails its own row only
            self.inbox.done(first["id"], FAILED, "could not be rendered: %s: %s"
                            % (type(exc).__name__, exc))
            self._error("a message could not be rendered", exc)
            return
        if self._owed and self._fresh:
            content = [{"type": "text", "text": self._digest(boot.read_generation(self.home))}] \
                + content
        self.turn.begin(first)
        with self._cv:
            self.machine.to("running", "turn")
            live = self._offer(first, content)
            self._cv.notify_all()
        self.stream.append("turn_start", {"inbox_ids": [first["id"]], "bodies": [first["body"]],
                                          "thread_id": first["thread_id"]})
        self._drive(live)
        self._settle(live)

    @staticmethod
    def _lose(live, why):
        """The app went away without a word. Only a turn it had taken is a
        loss; one it never saw is given back. Under _cv."""
        live.cut = live.cut or ("closed" if live.taken is None else "lost", why)

    def _drive(self, live, within=None):
        """Until the app ends the turn, or it is cut: `live.done` or `live.cut`.
        A runner that stops cuts it at once (`watch` says `over`, and the app
        stops its model), then waits a moment for the app's word on what it
        spent and which session it was. After a person's interrupt it waits
        for the end of the turn instead. The limits (`within`, for all of it)
        run from when the app took the turn: before that it may be loading
        its model."""
        stop_at = None
        while True:
            now = time.monotonic()
            with self._cv:
                if live.done is not None or live.cut is not None:
                    break
                if self._stop.is_set():
                    stop_at = stop_at or now + self.stop_grace_s
                    if live.interrupt is None or now >= stop_at:
                        live.cut = ("stop", "the runner stopped")
                        break
                elif not self._app_here():
                    self._lose(live, "the app was lost in the middle of the turn")
                    break
                elif live.interrupt and now - live.interrupt > self.interrupt_grace_s:
                    live.cut = ("interrupted", "the app did not end the interrupted turn")
                    if live.taken is not None:
                        self._fresh = False         # it had the turn: its session exists
                    break
                elif within is not None and live.taken is not None and now - live.taken >= within:
                    live.cut = ("stuck", "no answer within %d s" % within)
                    break
                elif live.taken is not None and now - live.active > self.idle_timeout_s \
                        and all(e[0].is_set() for e in live.calls.values()):
                    live.cut = ("stuck", "nothing happened in the turn for %d s"
                                % self.idle_timeout_s)
                    break
            if not live.handoff:
                self._take_interrupts(live)
                self._fold(live)
                self._show_seen(live)
            with self._cv:
                if live.done is None and live.cut is None:
                    self._cv.wait(self.poll_s)
        with self._cv:
            self._cv.notify_all()
            if live.cut is not None and live.cut[0] == "stop" and live.taken is not None \
                    and not live.handoff:
                while live.late is None and self._lease is not None and time.monotonic() < stop_at:
                    self._cv.wait(max(0.0, min(stop_at - time.monotonic(), self.poll_s)))
            live.over = True
            self._cv.notify_all()
        self._close_open_tools(live)

    def _show_seen(self, live):
        """The chat's *seen*: once the app has the row, not when it is offered."""
        with self._cv:
            new = [] if live.taken is None else \
                [row["id"] for row in live.rows() if row["id"] not in live.shown]
            live.shown.update(new)
        if new:
            self.inbox.seen(new)

    def _take_interrupts(self, live):
        """The console's interrupt rows, on their own path (FakeRunner's rule)."""
        if self._store_busy.pausing():
            return
        try:
            for row in self.inbox.open_rows(INTERRUPT):
                if row["state"] != "queued" or self.inbox.claim_id(
                        row["id"], claimant=self.session_id, wait_s=LOOK_WAIT_S) is None:
                    continue
                with self._cv:
                    already = live.interrupt is not None
                    live.interrupt = live.interrupt or time.monotonic()
                    self._cv.notify_all()
                self.inbox.done(row["id"], DELIVERED, "the live turn was already being interrupted"
                                if already else "interrupted the live turn")
        except Exception as exc:  # noqa: BLE001 - only a busy store is waited out
            if not self._store_busy.failed(exc):
                raise

    def _fold(self, live):
        """Chat that lands while the turn is live goes to the app at once, if
        the app can take it; what the app never confirms goes back. A channel's
        line joins a turn of its own thread only: the turn's text answers that
        thread, and no other."""
        with self._cv:
            if live.interrupt or live.done is not None or live.cut is not None \
                    or self._lease is None or not self._lease.folds or not live.acked:
                return
        if self._store_busy.pausing():
            return
        try:
            look = dict(limit=10, claimant=self.session_id, source=FOLDED_SOURCE, wait_s=LOOK_WAIT_S)
            rows = self.inbox.claim(kinds=[k for k in FOLDED_KINDS if k != "channel"], **look)
            if live.row["thread_id"].startswith("channel:"):
                rows += self.inbox.claim(thread=live.row["thread_id"], **look)
        except Exception as exc:  # noqa: BLE001 - only a busy store is waited out
            if self._store_busy.failed(exc):
                return
            raise
        for row in rows:
            try:
                content = self._content(row)
            except Exception as exc:  # noqa: BLE001 - its own row only
                self.inbox.done(row["id"], FAILED, "could not be rendered: %s: %s"
                                % (type(exc).__name__, exc))
                continue
            with self._cv:
                late = live.interrupt or live.done is not None or live.cut is not None
                if not late:
                    live.folded[row["id"]] = (row, content)
                    self._mark(live, row)
                    self.turn.add(row)
                    self._cv.notify_all()
            if late:
                self.inbox.requeue(row["id"])

    def _settle(self, live):
        """The turn's result on the stream, then its rows, by what ended it.
        A person's interrupt closes what the model had, also when the app or
        the runner went away before the turn was over."""
        done, (cut, why) = live.done or live.late or {}, live.cut or (None, None)
        person = live.interrupt is not None and cut != "stuck"
        interrupted = person or cut in ("stop", "closed")
        lost = cut == "lost" and not person
        failed = lost or cut == "stuck" or (not interrupted and done.get("is_error") is True)
        retry = failed and cut is None and done.get("retry") is True
        error = None
        if failed:
            error = why or str(done.get("error") or "the app's turn failed")[:TEXT_CHARS]
        closing, back = live.rows(), live.unseen()
        with self._cv:
            for row in back:                    # never confirmed: only a cut turn's may be begun
                if row["id"] in live.marked and not (cut and row["id"] in live.handed):
                    self._given.pop(row["id"], None)
            if not person and (lost or retry or cut in ("stop", "closed")):
                closing, back = self._again(live, closing, lost=lost, retry=retry), \
                    closing + back
                back = [row for row in back if row not in closing]
            for row in closing:
                self._given.pop(row["id"], None)
                if self._fresh and row["id"] == self._digest_id:
                    self._owed = True           # no session that goes on has read it
            self._owed = self._owed and self._fresh
            self._save_session()
        if failed:
            with self._cv:
                if self.machine.state == "running":
                    self.machine.to("errored", error)
            self._error(error)
        payload = {"inbox_ids": [r["id"] for r in closing], "requeued": [r["id"] for r in back],
                   "interrupted": interrupted, "is_error": failed, "session_id": self._session,
                   "usage": self._usage(done), "total_cost_usd": _amount(done.get("cost_usd")),
                   "num_turns": _count(done.get("turns"))}
        if error:
            payload["error"] = error
        try:
            self.stream.append("result", payload)     # before the rows: a reader finds it
        finally:
            detail = error if failed else "turn %s" % (self._session or self.session_id)
            for row in closing:
                self._close_row(row, FAILED if failed else DELIVERED, detail)
            for row in back:
                self.inbox.requeue(row["id"])
        self._record_usage(done)
        self.turn.end()
        with self._cv:
            if self.machine.state in ("running", "errored"):
                self.machine.to("idle", "recovered" if failed else "turn done")
        if not failed and not interrupted:
            self._pressure(done)

    def _again(self, live, rows, *, lost, retry):
        """The model had `rows` in a turn that was cut: they go back. Returns
        those that do not, because an app was lost with them before. Under _cv."""
        if lost:
            for row in rows:
                self._given[row["id"]] = self._given.get(row["id"], 0) + 1
            return [row for row in rows if self._given[row["id"]] >= LOSSES]
        if live.taken is None or (retry and not live.worked):
            for row_id in live.marked:          # it did nothing with them yet
                self._given.pop(row_id, None)
        return []

    def _close_row(self, row, outcome, detail):
        """One row's end. A detail the store refuses costs the detail only:
        the rows after it still get theirs."""
        try:
            self.inbox.done(row["id"], outcome, detail)
        except Exception as exc:  # noqa: BLE001 - the row must not stay claimed
            self._error("a message's result could not be written", exc)
            self.inbox.done(row["id"], outcome, "its result could not be written: %s"
                            % type(exc).__name__)

    @staticmethod
    def _usage(done):
        spent = done.get("usage")
        if not isinstance(spent, dict):
            return None
        return {k: _count(spent.get(k)) for k in (
            "input_tokens", "output_tokens", "cache_read_input_tokens",
            "cache_creation_input_tokens")}

    def _record_usage(self, done):
        """The app's own numbers, in usage.db: what the cost cap and the
        console's spend read. A failure is an event, never the turn's."""
        spent, cost = self._usage(done), _amount(done.get("cost_usd"))
        if spent is None and cost is None:
            return
        self._spent += cost or 0.0
        row = usage.record(self.home, client_id=self._usage_client,
                           session_id=self._session or "", lane=LANE,
                           result={"usage": spent or {}, "total_cost_usd": self._spent})
        self.stream.append("usage", {k: row[k] for k in ("cost_usd", "estimate", "total", "error")
                                     if k in row})

    def _pressure(self, done):
        percent = _amount(done.get("context_percent"))
        if percent is None:
            return
        measured = {"percentage": percent}
        try:
            if self.hysteresis.allow(measured, self.rollover_at_percent) \
                    and _rollover.pressure_due(measured, self.rollover_at_percent):
                why = "context pressure %d%%" % int(percent)
                row, joined = _rollover.put_once(self.inbox, self.home, why)
                self.stream.append("rollover", {"phase": "coalesced" if joined else "requested",
                                                "reason": why, "inbox_id": row})
        except Exception as exc:  # noqa: BLE001 - the trigger must never fail a turn
            self._error("rollover trigger", exc)

    def _record(self, event, name, args, call, text=None, *, interrupt=False):
        """One tool call to the recording library, as the sdk lane's hooks do."""
        payload = {"hook_event_name": event, "tool_name": name, "tool_input": dict(args),
                   "tool_use_id": call, "session_id": self._session or self.session_id,
                   "cwd": str(self.home)}
        if event == "PostToolUse":
            payload["tool_response"] = text
        elif event == "PostToolUseFailure":
            payload.update(error=text, is_interrupt=interrupt)
        try:
            self.recorder(payload)
        except Exception as exc:  # noqa: BLE001 - a recorder never fails the turn
            self.stream.append("hook", {"event": event, "error": "%s: %s"
                                        % (type(exc).__name__, exc)})

    def _close_open_tools(self, live):
        """An app's tool the turn ended on is closed as cut, never left open."""
        with self._cv:
            cut, live.open_tools = live.open_tools, {}
        for call, (name, args) in cut.items():
            text = "the turn ended while the call was running; its result was not seen"
            self.stream.append("tool_result", {"tool_use_id": call, "is_error": True, "text": text})
            self._record("PostToolUseFailure", name, args, call, text, interrupt=True)

    # -- the rollover ------------------------------------------------------------------
    def _rollover_row(self, row):
        """At a turn boundary, the opencode lane's sequence: the handoff asked
        in the old session, end hooks, archive, the generation, start hooks,
        the digest first in a new session. The new session is the app's to
        make, at its next turn (`fresh`), so nothing can fail there."""
        reason, generation, old = row["body"] or "rollover", boot.read_generation(self.home), \
            self._session
        with self._cv:
            if self.machine.state != "idle":        # stop() won the race: the row waits
                self.inbox.requeue(row["id"])
                return
            self.machine.to("rolling_over", reason.splitlines()[0][:120])
        self.stream.append("rollover", {"phase": "start", "reason": reason, "session_id": old})
        try:
            handoff = self._ask_handoff(row, reason)
            if handoff is None:
                self.inbox.requeue(row["id"])       # asked again when the app is back
                self.stream.append("rollover", {"phase": "requeued", "reason": reason})
                with self._cv:
                    if self.machine.state == "rolling_over":
                        self.machine.to("idle", "the rollover waits for the app")
                return
            session.run_phase(self.home, "end")
            _rollover.archive_generation(self.home, generation)
        except Exception as exc:  # noqa: BLE001 - a failed rollover must not wedge the runner
            self.hysteresis.rolled_over()           # no new request at every turn over it
            detail = {"reason": reason, "error": "%s: %s" % (type(exc).__name__, exc),
                      "generation": generation, "old_session": old}
            self._end_rollover(row, FAILED, detail, "failed")
            return
        problems = []
        try:
            generation = boot.bump_generation(self.home)
        except Exception as exc:  # noqa: BLE001 - named in the detail
            problems.append("generation not moved: %s: %s" % (type(exc).__name__, exc))
        self.hysteresis.rolled_over()
        with self._cv:
            self._session, self._had_session = None, True
            self._fresh = self._begun = True
            self._owed = False
        self._save_session()
        try:
            session.run_phase(self.home, "start")
        except Exception as exc:  # noqa: BLE001 - named in the detail
            problems.append("start hooks: %s: %s" % (type(exc).__name__, exc))
        detail = {"reason": reason, "handoff": handoff, "generation": generation,
                  "old_session": old, "digest": "built" if self._put_digest(generation) else "none"}
        if problems:
            detail["problems"] = problems
        self._end_rollover(row, DELIVERED, detail, "done")

    def _end_rollover(self, row, outcome, detail, phase):
        with self._cv:
            if self.machine.state == "rolling_over":
                if outcome == FAILED:
                    self.machine.to("errored", "rollover failed: " + detail["error"])
                self.machine.to("idle", "recovered" if outcome == FAILED else "rolled over")
        with self._cv:
            self._refused.pop(row["id"], None)
            if self._given.pop(row["id"], None) is not None:
                self._save_session()
        self.inbox.done(row["id"], outcome, json.dumps(detail))
        for other in self.inbox.open_rows("flip"):   # a plain duplicate gets this answer
            if other["id"] != row["id"] and other["state"] == "queued" \
                    and not _rollover.is_bequest(other["body"]):
                self.inbox.done_if_queued(other["id"], outcome, json.dumps(
                    dict(detail, coalesced_into=row["id"])), body=other["body"])
        self.stream.append("rollover", dict(detail, phase=phase))

    def _ask_handoff(self, row, reason):
        """'clean' when the model called the handoff tool, 'emergency' when it
        did not (the file is then written from what is known here), 'none'
        when there is no session to ask, None when the app or the runner went
        away: the rollover then waits. Not for ever, because nothing else
        runs before it: an app lost in it twice, or a model that could not be
        asked in `handoff_again_s`, makes it an emergency one. One that no
        app took waits: such an app takes nothing else either."""
        if self._fresh:
            return "none"
        self.handoff_box.summary = None
        text = _rollover.handoff_request_text(reason)
        with self._cv:
            live = self._offer(None, [{"type": "text", "text": text}], handoff=True)
            self._cv.notify_all()
        self._drive(live, within=self.handoff_deadline_s)
        self._record_usage(live.done or {})
        if self.handoff_box.summary is not None:
            self.stream.append("rollover", {"phase": "handoff", "handoff": "clean"})
            return "clean"
        done, (cut, why) = live.done or {}, live.cut or (None, None)
        if cut in ("stop", "closed"):
            return None
        if cut == "lost":
            with self._cv:
                times = self._given[row["id"]] = self._given.get(row["id"], 0) + 1
                self._save_session()
            if times < LOSSES:
                return None
        elif done.get("is_error") is True and done.get("retry") is True:
            now = time.monotonic()
            if now - self._refused.setdefault(row["id"], now) < self.handoff_again_s:
                return None
        why = why or done.get("error") or "the model finished its turn without calling handoff"
        _rollover.write_emergency_handoff(
            self.home, name=self.tool_context.name, reason=str(why)[:TEXT_CHARS],
            tail=self._last_words(), operator=_rollover.safe_operator_messages(self.inbox, self.home))
        self.stream.append("rollover", {"phase": "handoff", "handoff": "emergency", "why": why})
        return "emergency"

    def _last_words(self, chars=2000):
        """The session's last text, from the stream: what an emergency handoff quotes."""
        words = ""
        for event in self.stream.tail():
            if event["kind"] == "text":
                words = (words + "\n" + str(event["payload"].get("text") or ""))[-chars:]
        return words.strip()
