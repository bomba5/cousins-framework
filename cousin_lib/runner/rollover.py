"""Rollover (spec, "Continuous extraction and rollover").

A generation ends on context pressure, or at the operator's daily
cadence (`max_age`: the loops daemon's `flip_at` today, later the
supervisor's clock). Either way it is ONE inbox row with
source `flip`: priority 0, claimed only at a turn boundary, never folded
into a live turn, durable (a runner that dies mid-rollover finishes it,
the journal below keeping a written handoff from being asked twice
at its next start), and coalesced (one pending per home). The handoff
is one awaited, structured tool call (tools.handoff); past the deadline
the runner writes an emergency handoff from the session store's tail,
marked degraded, and the generation still ends."""
import asyncio
import collections
import json
import math
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from cousin_lib import atomic, memory_rubric
from cousin_lib.delivery import Item
from cousin_lib.runner import wake
from cousin_lib.runner.base import RunnerError

HANDOFF_DEADLINE_S = 300.0      # flip.HANDOFF_DEADLINE_SECONDS
WAIT_SLACK_S = 60.0
ROLLOVER_AT_PERCENT = 80.0
COMPACT_MARGIN_TOKENS = 10_000  # roll over this far before the CLI would compact
HYSTERESIS_POINTS = 10.0
HYSTERESIS_TURNS = 5
BEQUEST_CHARS = 120             # a reason longer than this, or multi-line, is a bequest
REFUSAL_ROLLOVERS = 2           # rollovers a stopped reply asks for, at most this many ...
REFUSAL_WINDOW_S = 3600.0       # ... in this time


def is_bequest(reason):
    """A bequest is never coalesced away: the same test
    handoff_request_text uses to quote a reason whole."""
    reason = str(reason or "")
    return "\n" in reason.strip() or len(reason.strip()) > BEQUEST_CHARS


def threshold(context_usage, percent=ROLLOVER_AT_PERCENT):
    """The PERCENTAGE at which pressure is due (and from which hysteresis
    counts back): `percent`."""
    return float(percent)


def percent_limit(agent):
    """cousin.toml [agent] rollover_at_percent, or the default. A bad value
    is configuration (RunnerError, exit 2), as in token_limit; so are a
    boolean, nan and inf, which float() takes."""
    value = agent.get("rollover_at_percent", ROLLOVER_AT_PERCENT)
    try:
        percent = float("nan" if isinstance(value, bool) else value)
    except (TypeError, ValueError, OverflowError):
        percent = math.nan
    if not math.isfinite(percent):
        raise RunnerError("cousin.toml [agent] rollover_at_percent must be a number,"
                          " not %.80r" % (value,))
    return percent


def token_limit(agent):
    """cousin.toml [agent] rollover_at_tokens, None when unset. Anything but
    a whole number over 0 is configuration (RunnerError, exit 2): a limit
    nobody applies is worse than a runner that does not start."""
    value = agent.get("rollover_at_tokens")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise RunnerError("cousin.toml [agent] rollover_at_tokens must be a whole number"
                          " of tokens, not %r" % (value,))
    return value


def _token_limits(u, tokens):
    """The limits in tokens a reading is held against: `tokens`, when set,
    and COMPACT_MARGIN_TOKENS before the CLI's own autocompact threshold,
    when it reports one."""
    limits = [float(tokens)] if tokens else []
    try:
        if u.get("autoCompactThreshold"):
            limits.append(float(u["autoCompactThreshold"]) - COMPACT_MARGIN_TOKENS)
    except (TypeError, ValueError):
        pass
    return limits


def pressure_due(context_usage, percent=ROLLOVER_AT_PERCENT, tokens=None):
    """Due at `percent`, at `tokens` used (when set: `rollover_at_tokens`),
    or once the context is within COMPACT_MARGIN_TOKENS of the CLI's own
    autocompact threshold, when it reports one; whichever is first. The
    percentage is the CLI's, of the window it counts against, which is not
    always the model's: a limit that has to hold is one in tokens."""
    u = context_usage or {}
    try:
        if float(u["percentage"]) >= threshold(u, percent):
            return True
    except (KeyError, TypeError, ValueError):
        pass
    try:
        limits, total = _token_limits(u, tokens), u.get("totalTokens")
        return bool(limits) and total is not None and float(total) >= min(limits)
    except (TypeError, ValueError):
        return False


def pressure_reason(context_usage):
    """The rollover reason for a pressure reading: the percentage and, when
    the reading has them, the tokens it stands for. A percentage alone hides
    the window it is of."""
    u = context_usage or {}
    try:
        said = "context pressure %d%%" % int(u["percentage"])
    except (KeyError, TypeError, ValueError):
        try:
            return "context pressure {:,} tokens".format(int(u["totalTokens"]))
        except (KeyError, TypeError, ValueError):
            return "context pressure"
    try:
        return "{}, {:,} of {:,} tokens".format(said, int(u["totalTokens"]), int(u["maxTokens"]))
    except (KeyError, TypeError, ValueError):
        return said


class Hysteresis:
    """After a rollover, pressure may not fire again until the percentage
    drops below the threshold minus HYSTERESIS_POINTS (and, with a limit in
    tokens, the tokens below it by the same share; a reading without a
    percentage is held to its limits in tokens alone), or HYSTERESIS_TURNS
    turns have passed, whichever first. Without it a session that starts
    at 91% (a digest can be large) would roll over after every turn. It
    lives in memory: a restarted runner starts armed, which costs at most
    one early rollover and is harmless."""

    def __init__(self):
        self.armed = True
        self.turns = 0

    def rolled_over(self):
        self.armed, self.turns = False, 0

    def allow(self, context_usage, percent=ROLLOVER_AT_PERCENT, tokens=None):
        """Call once per completed turn. True when pressure may fire."""
        if self.armed:
            return True
        self.turns += 1
        u = context_usage or {}
        try:
            limits = [float(tokens)] if tokens else []
            if u.get("percentage") is not None:
                low = float(u["percentage"]) < threshold(u, percent) - HYSTERESIS_POINTS
            else:
                limits = _token_limits(u, tokens)
                low = bool(limits)
            if low and limits:
                low = float(u["totalTokens"]) < min(limits) * (1 - HYSTERESIS_POINTS / 100)
        except (KeyError, TypeError, ValueError):
            low = False
        if low or self.turns >= HYSTERESIS_TURNS:
            self.armed = True
        return self.armed


def moves_session(notice):
    """Whether a `model_refusal_fallback` notice says the whole session is on
    another model now. Scope `local` is a subagent's one answer."""
    return (notice.get("scope") or "session") == "session" \
        and (notice.get("direction") or "retry") == "retry"


def stops_session(notice):
    """Whether a `model_refusal_no_fallback` notice is about the session's
    own reply. Scope `local` is a subagent's."""
    return (notice.get("scope") or "session") == "session"


def stopped_reply(subtype, notice):
    """Whether a system message says that the safety filter stopped the
    session's own reply, another model taking over or not."""
    if subtype == "model_refusal_fallback":
        return moves_session(notice)
    return subtype == "model_refusal_no_fallback" and stops_session(notice)


class RefusalFallback:
    """A session a stopped reply has spoiled, in one of two ways.

    Moved off the cousin's own model. When the safety
    filter stops a reply, the CLI retries it on a fallback model and keeps
    the whole session there (its `model_refusal_fallback` notice,
    `moves_session`). An account without an allowance for that model then fails
    every turn, and any other cousin goes on as another model until its
    next rollover. Only a new session starts on the own model with the
    stopped reply out of its context: the same session put back on it is
    stopped again.

    Or stopped with no fallback model (`model_refusal_no_fallback`,
    `stops_session`): the turn ends in an error, and so does every later one
    in that session, whatever it asks, after a restart too.

    So the end of the turn asks for a rollover, at most REFUSAL_ROLLOVERS
    in REFUSAL_WINDOW_S: a digest that itself trips the filter must not
    make new sessions without end. Past that the session stays where it
    is, and a turn that ends after the window asks again. A limit of the
    fallback model's alone holds neither (`wait_s`). In memory: a
    restarted runner resumes on the own model, and starts at zero."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._model = None              # the model the last init named
        self._own = None                # the one it named before the switch
        self._asked = collections.deque()   # when a rollover was asked for
        self.model = None               # the fallback model, while the session is on it
        self.failing = False            # the last turn on it ended in an error
        self.reply_stopped = False      # this turn's reply was, whoever took over
        self._stopped = False           # and nobody did
        self._pending = self._held = self._go = False

    def init(self, model):
        """Every init: the model this CLI turn runs on. The own model again
        (a reconnect, a resume, a switch back) ends the watch."""
        if self.model is not None and model and model == self._own:
            self._clear()
        self._model = model or self._model

    def noticed(self, data):
        """The CLI's `model_refusal_fallback` notice."""
        data = data or {}
        if not moves_session(data):
            return
        self.reply_stopped = True
        if self.model is None:
            self._own = self._model or data.get("original_model")
        self.model = " ".join(str(data.get("fallback_model") or "another model").split())[:40]

    def stopped(self, data):
        """The CLI's `model_refusal_no_fallback` notice."""
        if stops_session(data or {}):
            self.reply_stopped = self._stopped = True

    def forget_turn(self):
        """A turn that turn_done never sees is over (no result came, or it was
        the handoff's): what the filter did in it says nothing about the next."""
        self.reply_stopped = self._stopped = False

    def turn_done(self, failed):
        """Once per result: (reason, None) when a rollover is due, (None,
        seconds) the first time the limit holds one back, else (None, None).
        `failed` is None for a turn that says nothing about its model."""
        stopped = self._stopped and bool(failed)
        self.forget_turn()
        if self.model is None and not stopped:
            if failed is False:
                self._held = False      # it answers again: a later hold is news
            return None, None
        if failed is not None and self.model is not None:
            self.failing = bool(failed)
        if self._pending:
            return None, None
        now = self._clock()
        while self._asked and now - self._asked[0] >= REFUSAL_WINDOW_S:
            self._asked.popleft()
        if len(self._asked) >= REFUSAL_ROLLOVERS:
            said, self._held = self._held, True
            return None, (None if said else REFUSAL_WINDOW_S - (now - self._asked[0]))
        return self._ask(now), None

    def overdue(self):
        """The reason for a rollover the limit held back, once it may be asked
        for; else None. Asked before a row's turn: a session that answers
        nothing would only lose that row."""
        if not self._held or (self.model is not None and not self.failing) or self.next_in_s():
            return None
        return self._ask(self._clock())

    def _ask(self, now):
        self._asked.append(now)
        self._pending, self._held, self._go = True, False, True
        if self.model is None:
            return "the safety filter stopped a reply, and would stop every later one here"
        return "the safety filter stopped a reply and moved this session to %s" % self.model

    @property
    def starting(self):
        """A rollover was asked for and has not run yet."""
        return self._pending

    @property
    def held(self):
        """The limit holds the next rollover back."""
        return self._held

    def next_in_s(self):
        """The seconds until the limit lets the next rollover be asked for."""
        return max(0.0, REFUSAL_WINDOW_S - (self._clock() - self._asked[0])) if self._asked else 0.0

    def unasked(self):
        """The request turn_done just gave was not stored: no rollover ran,
        so its slot is free again and the next turn's end asks."""
        if self._pending:
            self._asked.pop()
        self._pending = self._go = False

    def wait_s(self):
        """How long a limit of the fallback model's alone holds the next
        claim: not at all once a rollover off that model was asked for (its
        handoff turn runs on the own model), until the next may be asked for
        when one was held back, else to the limit's own end. Each request
        passes one claim only: were its row gone, the rows behind it would
        run into the same limit without a pause."""
        if self._go:
            self._go = False
            return 0.0
        if self._held:
            return self.next_in_s()
        return float("inf")

    def rolled_over(self, *, kept=False):
        """A rollover ended: a new session, or the old one `kept` (the new
        one could not start), which may ask again."""
        self._pending = self._go = False
        if not kept:
            self._clear()

    def _clear(self):
        self.model = self._own = None
        self.failing = self._pending = self._held = self._go = False


def unanswered_text(starting, next_in_s=0.0):
    """What the chat says after a message whose reply the safety filter
    stopped, when no other model answered it either: nothing else tells its
    sender, and it is not sent again."""
    if starting:
        return ("The model's safety filter stopped the reply to this, so a new session starts"
                " now. The message is not sent again: if you still need the answer, ask once"
                " more, best in other words.")
    return ("The model's safety filter stopped the reply to this, and the limit of %d new"
            " sessions an hour is used up. The next one starts with the first message after %d"
            " minutes, or now with the flip button. This message is not sent again."
            % (REFUSAL_ROLLOVERS, max(1, math.ceil(next_in_s / 60))))


def handoff_request_text(reason):
    """The handoff request: the reason, the ask, then the memory rubric's
    handoff form (memory_rubric.HANDOFF, static). Every lane sends it."""
    reason = str(reason or "rollover").strip()
    ask = ("Call the `handoff` tool now, exactly once, with position, next_action and"
           " status, plus learned (a list of objects, each with topic and fact) when you"
           " have it. The next"
           " generation starts from what you write; nothing else is needed from you"
           " in this turn.")
    if is_bequest(reason):                       # a bequest: quoted whole, answered in the tool
        text = ("Your generation is ending. The framework's request, verbatim:\n\n%s\n\n"
                "Answer it through the handoff tool (what it asks you to write goes in"
                " `position`). %s" % (reason, ask))
    else:
        text = "Your generation is ending (%s). %s" % (reason, ask)
    return text + "\n\n" + memory_rubric.HANDOFF


class HandoffBox:
    """The handoff tool's summary, carried from the tool's worker thread
    to the runner's loop: `set` from any thread, `await wait()` on the
    loop. The runner awaits it; it never polls a file."""

    def __init__(self):
        self.summary = None
        self._loop = None
        self._event = None

    def arm(self, loop, *, keep=False):
        if not keep:
            self.summary = None
        self._loop, self._event = loop, asyncio.Event()
        if self.summary is not None:
            self._event.set()

    def set(self, summary):
        self.summary = summary
        loop, event = self._loop, self._event
        if loop is not None and event is not None:
            loop.call_soon_threadsafe(event.set)

    async def wait(self, timeout):
        try:
            await asyncio.wait_for(self._event.wait(), timeout)
        except asyncio.TimeoutError:
            return None
        return self.summary

    def disarm(self):
        self._loop = self._event = None


# The operator's own last words, quoted verbatim in an emergency handoff
# (the memory rubric's "verbatim" rule, kept by the framework when the
# model wrote no handoff). Newest first, one paragraph each, sized by
# boot.handoff_room: when the digest gives the handoff block its full cap,
# the newest quote is in it (cut with a note when it is long), and the
# older ones follow while they fit. The file holds the same quotes; an
# active-state layer cut in an overflow can show less.
OPERATOR_MESSAGES = 3           # the newest operator chat messages quoted
REASON_CHARS = 300              # the reason line, so a long error never crowds the quotes
OPERATOR_SCAN = 50              # delivered operator-thread chat rows read to find them
TAIL_CHARS = 2000               # the session's last assistant words


def operator_messages(inbox, home, *, keep=OPERATOR_MESSAGES):
    """The operator's last `keep` chat messages the model was given,
    oldest first, each {"thread", "at", "body"}, from the INBOX STORE:
    rows on the operator's own thread, source `chat`, sent by the
    operator `cousin.toml` names, closed as delivered. The body is the
    row's body as stored, never the transcript's text, so a line inside
    another message (a person's, a context block, a tool's output) that
    looks like an operator header is never taken for the operator's
    words. No operator configured means no quotes."""
    from cousin_lib.config import CousinConfig
    from cousin_lib.delivery import parse_thread
    from cousin_lib.server.storage import normalize_chat_user
    operator = CousinConfig.load(Path(home)).operator_name
    if not operator or not keep:
        return []
    want = normalize_chat_user(operator)
    found = []
    for row in inbox.delivered(kind="operator", source="chat", limit=OPERATOR_SCAN):
        _kind, key = parse_thread(row["thread_id"])
        body = str(row.get("body") or "")
        if normalize_chat_user(key) != want or normalize_chat_user(row.get("sender")) != want \
                or not body.strip():
            continue
        at = datetime.fromtimestamp(row["created_at"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        found.append({"thread": row["thread_id"], "at": at, "body": body.strip("\n")})
        if len(found) >= keep:
            break
    return list(reversed(found))


def _quote(m, body):
    head = "%s%s:" % (m["thread"], " at %s" % m["at"] if m.get("at") else "")
    return "\n".join([head] + ["> %s" % line if line else ">" for line in body.split("\n")])


def _cut_quote(m, limit):
    """The longest head of the message's body whose quote, with a note of
    what was left out, is at most `limit` characters (a search: each line
    adds its "> ", so the length is not linear in the cut). A limit too
    small for any of it quotes only the note."""
    body = m["body"]

    def para(keep):
        return _quote(m, body[:keep].rstrip("\n") + ("\n" if keep else "")
                      + "[... %d more characters not quoted]" % (len(body) - keep))
    lo, hi = 0, len(body)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(para(mid)) <= limit:
            lo = mid
        else:
            hi = mid - 1
    return para(lo)


def quote_operator(messages, *, room):
    """The messages (oldest first, as operator_messages gives them) as
    quote paragraphs, NEWEST first, within `room` characters of
    paragraphs (boot.handoff_room: each costs its length plus 2). The
    newest is always there, cut with a note when it does not fit whole;
    an older one only whole, and the first that does not fit ends the
    list, so a cut by the digest can only lose the oldest."""
    out, used = [], 0
    for m in reversed(list(messages)):
        para = _quote(m, m["body"])
        if used + len(para) + 2 <= room:
            out.append(para)
            used += len(para) + 2
            continue
        if not out:                          # the newest: cut to fit, with a note
            out.append(_cut_quote(m, room - 2))
        break
    return out


def safe_operator_messages(inbox, home):
    """operator_messages, or [] when the store or the config cannot be
    read: the emergency handoff is written whatever happens here."""
    try:
        return operator_messages(inbox, home)
    except Exception:  # noqa: BLE001 - a fallback never fails the fallback
        return []


def write_emergency_handoff(home, *, name, reason, tail, operator=()):
    """The framework's emergency handoff, marked degraded, from the session
    store's tail: a real signal loss, never the normal flow. `operator`
    (operator_messages' list) is quoted verbatim ahead of the tail: the
    model wrote no handoff, so the operator's own words are what the
    next generation must not lose."""
    from cousin_lib import boot
    path = Path(home) / "data" / "handoff.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    reason = " ".join(str(reason).split())
    if len(reason) > REASON_CHARS:
        reason = reason[:REASON_CHARS - 3] + "..."
    lead = [
        "\n".join(["# EMERGENCY HANDOFF (framework-generated)",
                   "degraded_state: true",
                   "reason: %s" % reason,
                   "generated_at: %s" % datetime.now(timezone.utc).isoformat(),
                   "cousin: %s" % name]),
        "## The operator's last messages (verbatim, newest first)",
        "Already delivered to the last generation, which may or may not have acted on"
        " them: context to check against STATUS.md, not new requests.",
    ]
    quoted = quote_operator(operator, room=boot.handoff_room(lead)) or \
        ["(none found in the session)"]
    atomic.write_text(path, "\n\n".join(lead + quoted + [
        "## Observed activity (session store tail)\n"
        + (tail[-TAIL_CHARS:] if tail else "(no transcript)")]) + "\n")
    return path


# The rollover's own record across a kill (#286): written when the handoff
# is done, removed when the row closes. A runner that dies in between
# finds it at its next start, for the same flip row, and goes on from
# there: no second handoff on a session that already handed off, no fresh
# session and boot of its own before the rollover makes the real one.
JOURNAL = ("data", "rollover.json")


def journal_path(home):
    return Path(home).joinpath(*JOURNAL)


def read_journal(home):
    """The journal's dict, or None (missing, unreadable, not an object)."""
    try:
        data = json.loads(journal_path(home).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_journal(home, row_id, old_session, generation, handoff):
    path = journal_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"row": row_id, "phase": "handed_off",
                               "old_session": old_session, "generation": generation,
                               "handoff": handoff, "ts": time.time()}))
    tmp.replace(path)


def advance_journal(home, phase, **fields):
    """Move the journal to a later phase ("bumped", "digest_queued"),
    keeping what it holds. No journal, nothing written."""
    data = read_journal(home)
    if data is None:
        return
    data.update(fields, phase=phase, ts=time.time())
    path = journal_path(home)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def clear_journal(home):
    try:
        journal_path(home).unlink()
    except FileNotFoundError:
        pass


def archive_generation(home, generation):
    arch = Path(home) / "data" / "generations" / ("gen-%04d" % generation)
    arch.mkdir(parents=True, exist_ok=True)
    for src in (Path(home) / "STATUS.md", Path(home) / "data" / "handoff.md"):
        if src.exists():
            shutil.copyfile(src, arch / src.name)
    return arch


def put_once(inbox, home, reason):
    """(inbox_id, coalesced). A PLAIN reason joins any pending rollover
    (one per home). A BEQUEST is never coalesced away: it replaces
    the body of a QUEUED plain row, and gets its own row when the pending
    one is already running or is itself a bequest."""
    from cousin_lib import memory
    reason = str(reason or "rollover")
    pending = inbox.open_rows("flip")
    if pending and not is_bequest(reason):
        memory.record_event(home, "framework", "framework:rollover",
                            "rollover request coalesced into inbox row %d (%s)"
                            % (pending[0]["id"], reason[:80]), "rollover")
        return pending[0]["id"], True
    if pending and is_bequest(reason):
        for row in pending:
            if row["state"] == "queued" and not is_bequest(row["body"]) \
                    and inbox.replace_body(row["id"], reason):
                memory.record_event(home, "framework", "framework:rollover",
                                    "a bequest replaced the queued rollover in row %d" % row["id"],
                                    "rollover")
                return row["id"], True
    return inbox.put(Item(thread_id="system", source="flip", body=reason,
                          sender="runner")), False


def degraded_digest(home, *, slug, generation, error):
    """The digest when prompt.state_digest failed: the last handoff
    verbatim, marked degraded. Never "no digest": the new session must not
    start blind because a layer builder raised."""
    try:
        handoff = (Path(home) / "data" / "handoff.md").read_text()
    except Exception as exc:  # noqa: BLE001 - OSError, or bytes that are not UTF-8
        handoff = "(no readable handoff on disk: %s: %s)" % (type(exc).__name__, exc)
    return ("STATE DIGEST FOR COUSIN: %s\nGeneration: %d\nDEGRADED: the digest could not be"
            " built (%s); the last handoff follows verbatim.\n\n%s\n"
            % (slug, generation, error, handoff[:8000]))


def wait_for_row(inbox, inbox_id, timeout, *, alive=None):
    """The rollover's answer from its row. `alive()`, when given, ends the
    wait early if the runner is gone: the row stays queued (durable) and
    the next start finishes it."""
    deadline = time.monotonic() + float(timeout)
    while True:
        row = inbox.get(inbox_id)
        if row and row["state"] == "done":
            try:
                detail = json.loads(row["detail"] or "{}")
            except ValueError:
                detail = {"detail": row["detail"]}
            ok = row["outcome"] == "delivered"
            out = {"ok": ok, "inbox_id": inbox_id,
                   "reason": (None if ok else detail.get("error")) or detail.get("reason")
                   or row["detail"] or row["outcome"]}
            out.update({k: v for k, v in detail.items() if k not in out})
            return out
        if alive is not None and not alive():
            return {"ok": False, "inbox_id": inbox_id,
                    "reason": "runner not running; rollover queued as inbox row %d" % inbox_id}
        if time.monotonic() >= deadline:
            return {"ok": False, "inbox_id": inbox_id,
                    "reason": "rollover still running after %.0fs" % float(timeout)}
        time.sleep(0.1)


def request(inbox, home, reason, *, alive, timeout):
    """Put (or join) the pending `flip` row and wait for its answer.
    `alive` is a callable: the runner's worker in-process,
    `runner.main.is_running(home)` from another process (flip.py)."""
    inbox_id, coalesced = put_once(inbox, home, reason)
    wake.poke(home)
    out = wait_for_row(inbox, inbox_id, timeout, alive=alive)
    out["coalesced"] = coalesced
    return out
