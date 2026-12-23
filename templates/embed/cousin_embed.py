#!/usr/bin/env python3
"""Run a cousin inside your own program.

The cousin lives on the console machine: its memory, its messages, its
tools. This file is the other half: it takes the cousin's turns from the
console, hands them to a model your program runs, and sends the result
back. It only calls out, so the program may sit behind any router.

As a library, with a model of your own:

    from cousin_embed import Cousin
    def answered(text, turn):      # what the cousin said to your program, turn by turn
        print(turn.thread, text)
    cousin = Cousin("https://console.example:8600", token, "greenhouse", state="cousin.json",
                    on_answer=answered)
    cousin.run(MyBrain())          # until stop is set; see `Brain`
    cousin.say("the pump on bed 3 stopped", sender="pump watch")   # from any thread

As a program, with Claude through the Agent SDK (pip install claude-agent-sdk)
on this machine's own login:

    python3 cousin_embed.py --queen URL --token-file cousin.token --app greenhouse

Standard library only; `AgentSdkBrain` needs the Agent SDK. Python 3.11 or later.
The protocol is in docs/reference/hive-api.md, "Embedded cousins".
"""
import argparse
import asyncio
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

PROTOCOL = 1
RETRY_S = (1, 2, 5, 10, 20, 30)     # a console that restarts is back within a minute
HELD_S = 120                        # over the lease (90 s) a program that crashed leaves behind
EVENT_CHARS = 100_000               # one event's text; the console refuses a body over 1 MiB


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The key goes to the address it was given for and nowhere else."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_WEB = urllib.request.build_opener(_NoRedirect)


class Refused(Exception):
    """The console said no, and asking again changes nothing (an ended key,
    a wrong name, another program that holds the cousin)."""

    def __init__(self, status, payload):
        self.status, self.payload = status, payload if isinstance(payload, dict) else {}
        super().__init__(self.payload.get("error") or "HTTP %s" % status)


class Lost(Exception):
    """The cousin is no longer ours: open it again."""


class Away(Exception):
    """The console or the cousin's runner did not answer: try again."""


class TurnOver(Exception):
    """The turn ended on the other side (an interrupt, a restart)."""


class Brain:
    """What `Cousin.run` needs from your program. Subclass it, or pass any
    object with these methods. All are called from the thread of `run`,
    except `interrupt`, which comes from another."""

    # the id of the model session, 1 to 128 of A-Z a-z 0-9 . _ : -; None when
    # it cannot be resumed
    session = None

    def start(self, boot, session=None):
        """Begin a model session with `boot["system"]` as its system prompt
        and `boot["tools"]` as its tools (name, description, input_schema),
        or go on with `session`, one you named before. Raise when it is gone,
        or when the model cannot be started now: the turn's messages wait."""
        raise NotImplementedError

    def ask(self, content, turn):
        """Put `content` (Messages API content blocks) to the model and run
        it to the end. A tool of the cousin's goes through `turn.tool(name,
        args)`; what the model writes goes to `turn.text(...)`. Between two
        steps, `turn.messages()` gives what was said to the cousin meanwhile.
        Returns a dict, every key optional, each for this `ask` alone: usage
        (input_tokens, output_tokens, cache_read_input_tokens,
        cache_creation_input_tokens), cost_usd, turns (the model's own steps),
        context_percent (0 to 100, how full the context is: it is what starts
        a new generation), is_error with error, and retry when nothing was
        asked at all."""
        raise NotImplementedError

    def interrupt(self):
        """Stop the running `ask`; it should return soon after. Called once
        a turn at most, and only while `ask` runs."""

    def close(self):
        """The program is done with the cousin."""


class Turn:
    """One turn, as `Brain.ask` sees it."""

    def __init__(self, cousin, data):
        self._cousin = cousin
        self.id, self.kind = data["id"], data.get("kind")
        self.content, self.fresh = data["content"], bool(data.get("fresh"))
        self.system, self.generation = data.get("system"), data.get("generation")
        self.thread, self.sender = data.get("thread"), data.get("sender")
        self.lines = [data["message"]] if data.get("message") else []   # what `say` returned
        self.error = None
        self.interrupted = threading.Event()
        self.over = threading.Event()
        self._lock = threading.Lock()
        self._waiting, self._seen = [], []
        self._wrote, self._between, self._asked_to_stop = "", False, False
        self._asking = self._told = self._closing = False

    def tool(self, name, args):
        """Run one of the cousin's tools on the console: (text, is_error)."""
        self.step()
        out = self._cousin._call("tool", turn=self.id, name=name, args=args, call=uuid.uuid4().hex,
                                 patient=True)
        return out["text"], bool(out["is_error"])

    def may(self, name, args):
        """Whether the cousin's policy lets it use a tool of your program's
        own: (allowed, reason). Ask before you run it."""
        out = self._cousin._call("may", name=name, args=args, patient=True)
        return bool(out["allow"]), out.get("reason") or ""

    def event(self, kind, **fields):
        """Show one thing on the console: text, thinking, tool (id, name,
        input) or tool_result (id, text, is_error). The text after the last
        tool is the turn's answer (`Cousin`'s on_answer). Never fails a turn."""
        if kind == "tool":
            self.step()
        if kind == "text" and (fields.get("text") or "").strip():
            with self._lock:
                self._wrote = fields["text"] if self._between or not self._wrote \
                    else self._wrote + fields["text"]
                self._between = False
        if isinstance(fields.get("text"), str):
            fields["text"] = fields["text"][:EVENT_CHARS]
        try:
            out = self._cousin._call("event", turn=self.id, events=[dict(fields, kind=kind)])
        except (Away, Refused, TurnOver):
            return
        if out.get("interrupt"):
            self.interrupted.set()

    def step(self):
        """The model used a tool: what it writes next starts the answer anew.
        `tool` and `event("tool", ...)` say so themselves."""
        self._between = True

    def text(self, text):
        """What the model wrote: `event("text", text=text)`."""
        self.event("text", text=text)

    def _ask(self, brain, content):
        """`brain.ask`, unless the turn was already stopped."""
        with self._lock:
            if self.interrupted.is_set():
                return {}
            self._asking = True
        try:
            return dict(brain.ask(content, self) or {})
        finally:
            with self._lock:
                self._asking = False

    def _stop(self):
        """The turn must stop. True for the one caller that tells the brain."""
        with self._lock:
            self.interrupted.set()
            tell = self._asking and not self._told
            self._told = self._told or tell
        return tell

    def _answer(self):
        with self._lock:
            wrote, self._wrote, self._between = self._wrote.strip(), "", False
        return wrote

    def messages(self):
        """The messages that landed in this turn since the last look, as
        lists of content blocks. Taking one is a promise to show it to the
        model in this turn."""
        with self._lock:
            taken, self._waiting = self._waiting, []
            self._take(taken)
        return [m["content"] for m in taken]

    def _take(self, taken):
        self._seen += [m["id"] for m in taken]
        self.lines += [m["id"] for m in taken]

    def texts(self):
        """`messages`, for a model that takes only text between two steps:
        each one's text; a message with a picture waits for `messages`."""
        with self._lock:
            taken = [m for m in self._waiting if all(b.get("type") == "text" for b in m["content"])]
            self._waiting = [m for m in self._waiting if m not in taken]
            self._take(taken)
        return ["\n".join(b["text"] for b in m["content"]) for m in taken]

    def _put(self, messages):
        with self._lock:
            known = set(self._seen) | {m["id"] for m in self._waiting}
            self._waiting += [m for m in messages if m["id"] not in known]

    def seen(self):
        with self._lock:
            return list(self._seen)


class Cousin:
    """The cousin, from the app's side. `state` is a file for the two ids
    that let a restarted program go on where it was. `on_answer(text, turn)`
    is called, on the thread of `run`, at the end of every turn on one of
    the app's own threads (`say`): `turn.thread` says which, `turn.lines`
    holds what `say` returned for the lines it answers, and `text` is the
    answer: "" when the cousin wrote nothing, None when the turn failed
    (`turn.error`) or was interrupted. A turn whose messages went back to
    the inbox is not reported: it comes again."""

    def __init__(self, queen, token, app, *, state=None, tool_prefix="", folds=True,
                 on_answer=None, log=None):
        self.queen, self.app = queen.rstrip("/"), app
        self._token, self._prefix, self._folds = token.strip(), tool_prefix, folds
        self._state = Path(state) if state else None
        self._on_answer = on_answer
        self._log = log or (lambda line: print("cousin: %s" % line, file=sys.stderr, flush=True))
        saved = self._read_state()
        self._instance = saved.get("instance") or uuid.uuid4().hex
        self._session = saved.get("session")
        self._lease = self._guard = self._turn_now = None

    # -- the wire ---------------------------------------------------------------
    def _post(self, verb, body, timeout):
        request = urllib.request.Request(
            "%s/hive/embed/%s" % (self.queen, verb), data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self._token})
        try:
            with _WEB.open(request, timeout=timeout) as answer:
                return json.loads(answer.read())
        except urllib.error.HTTPError as err:
            try:
                payload = json.loads(err.read())
            except (OSError, ValueError):
                payload = {}
            if 300 <= err.code < 400:
                raise Refused(err.code, {"error": "%s sends this program on to %s: give it the"
                              " console's own address" % (self.queen, err.headers.get("Location"))}) \
                    from None
            if err.code == 410:
                raise Lost(payload.get("error") or "the lease is over") from None
            if err.code == 409 and isinstance(payload, dict) and payload.get("over"):
                raise TurnOver(payload.get("error")) from None
            if err.code >= 500 or err.code == 429:
                raise Away(payload.get("error") or "HTTP %d" % err.code) from None
            raise Refused(err.code, payload) from None
        except (OSError, ValueError) as err:      # no route, a reset, a cut answer
            raise Away("%s: %s" % (type(err).__name__, err)) from None

    def _call(self, verb, *, patient=False, wait=0.0, **body):
        """One call under the lease. `patient`: a call whose answer matters
        is asked again (the console never runs it twice)."""
        body.update(lease=self._lease)
        if wait:
            body["wait"] = wait
        tries = len(RETRY_S) if patient else 0
        for n in range(tries + 1):
            try:
                return self._post(verb, body, timeout=wait + (610.0 if verb == "tool" else 30.0))
            except Away:
                if n == tries:
                    raise
                time.sleep(RETRY_S[n])

    def _read_state(self):
        try:
            data = json.loads(self._state.read_text()) if self._state else {}
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _keep(self, session):
        """Remember the model session, and the id this program opens with."""
        self._session = session
        if not self._state:
            return
        self._state.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._state.with_name(self._state.name + ".tmp")
        tmp.write_text(json.dumps({"instance": self._instance, "session": session}))
        os.replace(tmp, self._state)

    def _hold_state(self):
        """Hold the state file: two programs on one file would take the
        cousin from each other for ever."""
        if not self._state or self._guard:
            return
        try:
            import fcntl
        except ImportError:                      # not on this system: nothing holds it
            return
        self._state.parent.mkdir(parents=True, exist_ok=True)
        guard = open(self._state.with_name(self._state.name + ".lock"), "w")
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            guard.close()
            raise Refused(409, {"error": "another program here already runs this cousin (%s is held)"
                                % guard.name}) from None
        self._guard = guard

    # -- running it ------------------------------------------------------------------
    def say(self, text, *, sender=None, room=None, id=None):
        """A line of the app's own to the cousin; its answer comes to
        `on_answer`. `room` keeps conversations apart: each is a thread of
        its own. Returns the line's number (`turn.lines`). `id` makes it safe
        to send twice. Raises `Away` when the cousin is not connected now
        (send it again later), `Refused` for a line that cannot be."""
        if not self._lease:
            raise Away("the cousin is not connected")
        try:
            return self._call("say", text=text, sender=sender, room=room, id=id or uuid.uuid4().hex,
                              patient=True)["id"]
        except Lost as err:                      # it is being opened again
            raise Away(str(err)) from None

    @property
    def connected(self):
        return self._lease is not None

    def run(self, brain, stop=None):
        """Take the cousin and run its turns until `stop` is set. Comes back
        from a restart of either side by itself; raises `Refused` when the
        console says no for good. A turn cut by `stop` is answered when the
        program is back: its message goes back to the cousin's inbox."""
        stop, over = stop or threading.Event(), threading.Event()
        self._hold_state()
        self._keep(self._session)            # the instance is on file before it is used
        threading.Thread(target=self._on_stop, args=(brain, stop, over), daemon=True).start()
        tries = 0
        try:
            while not stop.is_set():
                try:
                    self._open(brain, stop)
                    if stop.is_set():
                        break
                    self._log("connected as %s" % self.app)
                    tries = 0
                    while not stop.is_set():
                        data = self._call("next", wait=10.0)["turn"]
                        if data and self._turn(brain, Turn(self, data)):
                            stop.wait(RETRY_S[-1])       # the model could not be asked: not at once
                except Lost as err:
                    self._lease = None
                    if stop.is_set():
                        break
                    self._log("%s; opening again" % err)
                    stop.wait(1.0)
                except Away as err:
                    self._log("%s; trying again" % err)
                    stop.wait(RETRY_S[min(tries, len(RETRY_S) - 1)])
                    tries += 1
        finally:
            over.set()
            self._give_back()
            if self._guard:
                self._guard.close()
                self._guard = None
            brain.close()

    def _give_back(self):
        if self._lease:
            try:
                self._call("close")
            except (Away, Lost, Refused):
                pass
            self._lease = None

    def _on_stop(self, brain, stop, over):
        """`run` may be inside a long wait or a long turn: end both."""
        while not stop.wait(0.5):
            if over.is_set():
                return
        turn = self._turn_now
        self._give_back()
        if turn is not None and not turn.over.is_set() and turn._stop():
            self._interrupt(brain)

    def _open(self, brain, stop):
        """Take the cousin; go on with the last model session when both sides
        still have it."""
        for session in dict.fromkeys((self._session, None)):
            self._boot = self._take(session, stop)
            if self._boot is None:
                return
            self._lease = self._boot["lease"]
            if not self._boot["resume"]:
                return                           # the first turn starts a new session
            ready = threading.Event()
            threading.Thread(target=self._keep_lease, args=(self._lease, ready), daemon=True).start()
            try:
                brain.start(self._boot, session=session)
                return
            except Exception as err:  # noqa: BLE001 - gone here: a new one starts
                self._log("the model session could not be resumed (%s: %s)"
                          % (type(err).__name__, err))
            finally:
                ready.set()

    def _take(self, session, stop):
        """`open`. A program that crashed still holds the cousin until its
        lease ends: that is waited out. One that is heard from is alive."""
        began = time.monotonic()
        while not stop.is_set():
            try:
                return self._post("open", {
                    "protocol": PROTOCOL, "app": self.app, "instance": self._instance,
                    "session": session, "tool_prefix": self._prefix, "folds": self._folds},
                    timeout=60.0)
            except Refused as err:
                silent, waited = err.payload.get("silent_s"), time.monotonic() - began
                if err.status != 409 or silent is None or waited > HELD_S or silent < waited - 1.0:
                    raise
                if waited < 1.0:
                    self._log("%s; waiting for it to let go" % err)
                stop.wait(3.0)
        return None

    def _keep_lease(self, lease, ready):
        """A model may take minutes to load, and any call keeps the lease."""
        while not ready.wait(self._boot["lease_seconds"] / 4):
            try:
                self._post("watch", {"lease": lease, "turn": 0}, timeout=30.0)
            except (Away, TurnOver):
                continue
            except (Lost, Refused):
                return

    def _turn(self, brain, turn):
        """Run one turn. True when the model could not be asked at all."""
        self._turn_now = turn
        threading.Thread(target=self._watch, args=(brain, turn), daemon=True).start()
        total, out, answers, more = {}, {}, [], None
        try:
            try:
                if turn.fresh and not self._start(brain, turn):
                    return not turn.interrupted.is_set()
                content = turn.content
                while True:
                    out = turn._ask(brain, content)
                    self._add(total, out)
                    said = turn._answer()
                    if said and not (more and answers):      # what a reminder brings is no answer
                        answers.append(said)
                    late = [] if out.get("is_error") or turn.interrupted.is_set() else turn.messages()
                    if late:                     # said while the model was finishing
                        content = [block for message in late for block in message]
                        continue
                    answer = self._done(brain, turn, dict(out, **total))
                    more = answer.get("more")
                    if not more:
                        failed = out.get("is_error") or turn.interrupted.is_set()
                        turn.error = str(out.get("error") or "the turn failed") \
                            if out.get("is_error") else None
                        if not out.get("retry"):
                            self._answered(turn, None if failed else "\n\n".join(answers))
                        return bool(out.get("retry"))
                    content = more
            except (Lost, Away, TurnOver):
                raise
            except Exception as err:  # noqa: BLE001 - the brain's failure is the turn's, said there
                self._log("the turn failed: %s: %s" % (type(err).__name__, err))
                turn.error = "%s: %s" % (type(err).__name__, err)
                self._done(brain, turn, dict(total, is_error=True, error=turn.error))
                self._answered(turn, None)
        except TurnOver:                         # ended over there
            if turn._asked_to_stop:              # by an interrupt; else its messages come again
                self._answered(turn, None)
        finally:
            turn.over.set()
        return False

    def _start(self, brain, turn):
        """The new model session of a fresh turn. False when it could not be
        started: nothing was asked, so the messages go back and wait."""
        try:
            brain.start(dict(self._boot, system=turn.system, generation=turn.generation))
            return True
        except Exception as err:  # noqa: BLE001 - said on the console, tried again later
            why = "the model could not be started: %s: %s" % (type(err).__name__, err)
            self._log(why)
            self._done(None, turn, {"is_error": True, "retry": True, "error": why})
            if turn.interrupted.is_set():        # then it does not come again
                self._answered(turn, None)
            return False

    def _answered(self, turn, text):
        """The answer to the app's own lines. Its failure is the app's."""
        own = "channel:" + self.app
        if self._on_answer is None or not ((turn.thread or "") + "/").startswith(own + "/"):
            return
        try:
            self._on_answer(text, turn)
        except Exception as err:  # noqa: BLE001 - the cousin goes on
            self._log("on_answer: %s: %s" % (type(err).__name__, err))

    def _done(self, brain, turn, result):
        session = getattr(brain, "session", None)
        if session != self._session:
            self._keep(session)
        turn._closing = True                     # `watch` may hear of this end before we do
        answer = self._call("done", turn=turn.id, seen=turn.seen(), session=session,
                            call=uuid.uuid4().hex, patient=True,
                            **{k: result[k] for k in ("is_error", "error", "retry", "usage", "cost_usd",
                                                      "context_percent", "turns") if k in result})
        turn._closing = bool(answer.get("ok"))
        return answer

    @staticmethod
    def _add(total, out):
        """One turn may ask the model more than once: its sums are reported."""
        for key in ("cost_usd", "turns"):
            if isinstance(out.get(key), (int, float)):
                total[key] = total.get(key, 0) + out[key]
        if isinstance(out.get("usage"), dict):
            spent = total.setdefault("usage", {})
            for key, value in out["usage"].items():
                if isinstance(value, int) and not isinstance(value, bool):
                    spent[key] = spent.get(key, 0) + value

    def _watch(self, brain, turn):
        """Beside the turn: keeps the lease alive, brings interrupts and messages."""
        while not turn.over.is_set():
            try:
                out = self._call("watch", turn=turn.id, seen=turn.seen(), wait=10.0)
            except Away:
                turn.over.wait(2.0)
                continue
            except (Lost, Refused, TurnOver):
                out = {"over": True}
            if out.get("over"):                  # over there; by our own `done`, or nothing more counts
                if not turn.over.is_set() and not turn._closing and turn._stop():
                    self._interrupt(brain)
                return
            turn._put(out.get("messages") or [])
            if out.get("interrupt"):             # comes again each second until the turn ends
                turn._asked_to_stop = True
                if turn._stop():
                    self._interrupt(brain)

    def _interrupt(self, brain):
        try:
            brain.interrupt()
        except Exception as err:  # noqa: BLE001 - the turn's own end says what happened
            self._log("interrupt: %s: %s" % (type(err).__name__, err))


class AgentSdkBrain(Brain):
    """The reference brain: Claude through the Agent SDK, on this machine's
    own login (or ANTHROPIC_API_KEY). `tools` are Claude Code's built-in
    tools to allow here (none by default: the cousin then acts through its
    own tools only), `servers` your program's MCP servers, and `options`
    anything else for ClaudeAgentOptions; hooks among them run beside the
    ones that ask the cousin's policy, never instead."""

    PREFIX = "mcp__cousin__"
    OURS = {"system_prompt": "the cousin's own", "resume": "the cousin's own",
            "tools": "tools=", "mcp_servers": "servers=", "cwd": "cwd="}

    def __init__(self, *, tools=(), servers=None, cwd=None, options=None):
        for key in set(options or {}) & set(self.OURS):
            raise ValueError("options cannot set %s (%s)" % (key, self.OURS[key]))
        import claude_agent_sdk
        self.sdk = claude_agent_sdk
        self.tools, self.servers = list(tools), dict(servers or {})
        self.cwd, self.options = cwd, dict(options or {})
        self.session, self._client, self._turn, self._cost = None, None, None, 0.0
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, name="agent-sdk", daemon=True).start()

    def _run(self, work):
        return asyncio.run_coroutine_threadsafe(work, self._loop).result()

    def start(self, boot, session=None):
        self._run(self._start(boot, session))

    async def _start(self, boot, session):
        await self._disconnect()
        sdk = self.sdk

        def make(name):
            async def handler(args):
                text, failed = await asyncio.to_thread(self._turn.tool, name, args)
                return {"content": [{"type": "text", "text": text}], "is_error": failed}
            return handler
        own = sdk.create_sdk_mcp_server("cousin", version="1.0.0", tools=[
            sdk.tool(t["name"], t["description"], t["input_schema"])(make(t["name"]))
            for t in boot["tools"]])
        options = dict(dict(
            system_prompt=boot["system"], model=boot.get("model"), effort=boot.get("effort"),
            tools=self.tools, mcp_servers=dict(self.servers, cousin=own), resume=session,
            permission_mode="bypassPermissions", setting_sources=[],
            settings=json.dumps({"disableClaudeAiConnectors": True})),
            **{k: v for k, v in self.options.items() if k != "hooks"})
        hooks = {"PreToolUse": [sdk.HookMatcher(hooks=[self._before])],
                 "PostToolUse": [sdk.HookMatcher(hooks=[self._after])]}
        for event, matchers in (self.options.get("hooks") or {}).items():
            hooks[event] = hooks.get(event, []) + list(matchers)
        options["hooks"] = hooks
        if self.cwd:
            options["cwd"] = str(self.cwd)
        client = sdk.ClaudeSDKClient(sdk.ClaudeAgentOptions(**options))
        await client.connect()
        self._client, self.session, self._cost = client, session, 0.0

    async def _before(self, payload, _id, _context):
        """The cousin's policy decides on this machine's tools too. No answer
        from the console is a no."""
        name = payload.get("tool_name") or ""
        if name.startswith(self.PREFIX):
            return {}                            # decided on the console, where it runs
        try:
            allowed, reason = await asyncio.to_thread(self._turn.may, name,
                                                      payload.get("tool_input") or {})
        except Exception as err:  # noqa: BLE001 - fail closed
            allowed, reason = False, "the console could not be asked: %s" % err
        if allowed:
            return {}
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": "denied by policy: " + reason}}

    async def _after(self, _payload, _id, _context):
        """What was said to the cousin meanwhile reaches the model between
        two steps. A picture waits for the end of the turn: a hook carries text."""
        turn = self._turn
        if turn.over.is_set():
            return {}
        texts = turn.texts()
        if not texts:
            return {}
        return {"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                       "additionalContext": "\n\n".join(texts)}}

    def ask(self, content, turn):
        self._turn = turn                        # kept after it: a late tool is still asked about
        return self._run(self._ask(content, turn))

    async def _ask(self, content, turn):
        sdk, own = self.sdk, set()

        async def message():
            yield {"type": "user", "message": {"role": "user", "content": content},
                   "parent_tool_use_id": None}

        async def show(kind, **fields):
            await asyncio.to_thread(turn.event, kind, **fields)
        await self._client.query(message())
        if turn.interrupted.is_set():            # it came before there was a query to stop
            await self._client.interrupt()
        login = None
        async for msg in self._client.receive_response():
            if isinstance(msg, sdk.AssistantMessage):
                if getattr(msg, "error", None) == "authentication_failed":
                    login = "this machine is not logged in to Claude: run `claude` and log in"
                if msg.parent_tool_use_id:
                    continue                     # a subagent's own steps
                for block in msg.content:
                    if isinstance(block, sdk.TextBlock):
                        await show("text", text=block.text)
                    elif isinstance(block, sdk.ThinkingBlock):
                        await show("thinking", text=block.thinking)
                    elif isinstance(block, sdk.ToolUseBlock):
                        if block.name.startswith(self.PREFIX):
                            own.add(block.id)    # the console shows those itself
                            turn.step()
                        else:
                            await show("tool", id=block.id, name=block.name, input=block.input)
            elif isinstance(msg, sdk.UserMessage) and isinstance(msg.content, list) \
                    and not msg.parent_tool_use_id:
                for block in msg.content:
                    if isinstance(block, sdk.ToolResultBlock) and block.tool_use_id not in own:
                        text = block.content if isinstance(block.content, str) else "\n".join(
                            b.get("text") or "" for b in block.content or [] if isinstance(b, dict))
                        await show("tool_result", id=block.tool_use_id, text=text,
                                   is_error=bool(block.is_error))
            elif isinstance(msg, sdk.ResultMessage):
                return await self._result(msg, login)
        return {"is_error": True, "error": "the session ended with no result"}

    async def _result(self, msg, login):
        self.session = msg.session_id or self.session
        cost = msg.total_cost_usd or 0.0         # the client's running total
        out = {"usage": msg.usage or {}, "turns": msg.num_turns,
               "cost_usd": max(0.0, cost - self._cost)}
        self._cost = max(self._cost, cost)
        if login or msg.is_error:
            # refused before the model did anything: the messages can wait
            busy = msg.api_error_status in (401, 403, 429, 529) and msg.num_turns <= 1
            out.update(is_error=True, retry=bool(login) or busy, error=login or str(
                msg.result or "; ".join(msg.errors or []) or msg.subtype))
            return out
        try:
            use = await asyncio.wait_for(self._client.get_context_usage(), 5.0)
            out["context_percent"] = float(use["percentage"])
        except Exception:  # noqa: BLE001 - no reading, no rollover by itself
            pass
        return out

    def interrupt(self):
        if self._client is not None:
            asyncio.run_coroutine_threadsafe(self._client.interrupt(), self._loop)

    async def _disconnect(self):
        client, self._client = self._client, None
        if client is not None:
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001 - it is going away
                pass

    def close(self):
        self._run(self._disconnect())
        self._loop.call_soon_threadsafe(self._loop.stop)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="cousin_embed.py", description="Run a cousin here, on this machine's Claude login.")
    parser.add_argument("--queen", required=True, help="the console's address, as this machine reaches it")
    parser.add_argument("--token-file", required=True, metavar="PATH",
                        help="a file with the cousin's key (only you should be able to read it)")
    parser.add_argument("--app", required=True, help="a name for this program: a-z, 0-9 and -")
    parser.add_argument("--state", metavar="PATH", help="where to keep the session's id"
                        " (default: the token file's name with .state.json)")
    parser.add_argument("--tools", default="", help="Claude Code's own tools to allow on this"
                        " machine, comma separated (e.g. Read,Bash); none by default")
    args = parser.parse_args(argv)
    try:
        token = Path(args.token_file).read_text().strip()
        brain = AgentSdkBrain(tools=[t.strip() for t in args.tools.split(",") if t.strip()])
    except OSError as err:
        print("cousin_embed: %s" % err, file=sys.stderr)
        return 2
    except ImportError:
        print("cousin_embed: the Agent SDK is missing: pip install claude-agent-sdk", file=sys.stderr)
        return 2
    cousin = Cousin(args.queen, token, args.app, tool_prefix=AgentSdkBrain.PREFIX,
                    state=args.state or args.token_file + ".state.json")
    stop = threading.Event()
    import signal
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    try:
        cousin.run(brain, stop)
    except Refused as err:
        print("cousin_embed: %s" % err, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
