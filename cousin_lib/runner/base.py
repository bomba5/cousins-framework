"""The runner contract every runner is written against.

docs/reference/runners.md, "What a runner is". The Protocol below is
the locked interface; every runner kind implements
it (`FakeRunner`, `SdkRunner`, `OpencodeRunner`, `TmuxRunner`) and one
contract suite tests them.
"""
import sqlite3
import time
from dataclasses import dataclass
from typing import Iterator, Protocol

from cousin_lib.delivery import Item, parse_thread


# A live turn's look at the inbox runs on the path that reads the model's
# messages. It waits this long for a store another writer holds, then
# leaves it alone for the pause, so the messages keep moving: the SDK
# buffers 100 of them, and a full buffer stops its hooks.
LOOK_WAIT_S = 1.0
LOOK_PAUSE_S = 2.0


class StoreBusy:
    """A store another writer holds: sqlite's "database is locked" or
    "busy", after the connection's own busy timeout (a saturated disk can
    hold a write that long). It is transient, not the runner failing: the
    runner goes on and tries again, and the stream says it once per
    episode (`system` `store_busy`, ongoing) and once when a write gets
    through (with how long it took), never `errored` every backoff."""

    def __init__(self, stream):
        self.stream = stream
        self.since = None
        self.failed_at = 0.0

    @staticmethod
    def is_busy(exc):
        text = str(exc).lower()
        return isinstance(exc, sqlite3.OperationalError) and ("locked" in text or "busy" in text)

    def failed(self, exc):
        """True when `exc` is a busy store, said in the stream the first
        time; False for any other failure, which stays the caller's."""
        if not self.is_busy(exc):
            return False
        self.failed_at = time.monotonic()
        if self.since is None:
            self.since = time.monotonic()
            self.stream.append("system", {"subtype": "store_busy", "ongoing": True,
                                          "error": "%s: %s" % (type(exc).__name__, exc)})
        return True

    def pausing(self):
        """True for LOOK_PAUSE_S after a failure: a live turn does not
        look now."""
        return self.since is not None and time.monotonic() - self.failed_at < LOOK_PAUSE_S

    def claimed(self):
        """A write got through, or nothing waits for the store any more:
        the episode, if one ran, ends. A look that found nothing took no
        lock, so it says nothing about the store."""
        if self.since is not None:
            self.stream.append("system", {"subtype": "store_busy", "ongoing": False,
                                          "seconds": round(time.monotonic() - self.since, 1)})
            self.since = None


class RunnerError(Exception):
    pass


@dataclass(frozen=True)
class Receipt:
    inbox_id: int
    outcome: str


# Lower claims first. Chat ranks by whom it is from: an operator or a
# person is claimed ahead of a meeting, a peer after it (spec, "The store
# is the bus"). A flip's handoff goes ahead of everything. The rank is
# only the order of claims at a turn boundary; what folds into a live
# turn is FOLDED_KINDS below.
SOURCE_PRIORITY = {
    "flip": 0,
    "interrupt": 0,   # the out-of-process interrupt, ahead of everything
    "chat": 3,        # the peer case; operator/person chat is 1, below
    "outbox": 3,      # how a message to an external peer ended, as a peer's would
    "reaction": 1,
    "hook": 1,
    "boot": 1,
    "decision": 1,    # the operator's answer from the decision register: operator chat's rank
    "meeting": 2,
    "schedule": 4,
    "job": 4,         # a job's close notice the cousin asked for (jobs.notify_owner)
    "loop": 5,
    "propose": 6,     # a memory proposal (extract.propose_turn) waits behind everything
}


# The chat-surface kinds: the threads `reply` answers, the ones the chat
# server recalls memory for, and the chat that ranks first at a boundary.
SURFACE_KINDS = ("operator", "person")

# The chat a runner writes into the turn already running. A peer folds
# like an operator: a turn has no length bound, and a coordinator's
# STOP that waits for the turn to end arrives after the work it meant to
# stop. What does NOT fold, and why:
# - meeting rows: a meeting line is the cousin's turn in a round, answered
#   once with `meeting say`; folded into someone else's turn it would be
#   answered late or mixed into an unrelated answer;
# - loop and schedule rows: the cousin's own timers, which nobody is
#   waiting on; a heartbeat written into an operator's turn only derails it;
# - system rows (flip, interrupt, reaction, hook, boot, propose): a flip
#   is a turn of its own (the handoff), an interrupt has its own path
#   (`_take_interrupts`), the rest are bookkeeping for the boundary.
# A channel (cousin_lib/channel.py) folds too: a tool's live line, someone
# talking with the cousin through it (a player in a game), who waits on the
# answer as an operator does.
# Only `source == "chat"` folds, so a reaction on an operator thread waits.
# A live turn claims by these two (`Inbox.claim`'s kinds and source): a row
# that waits for the next turn is never taken and handed back at every poll,
# which cost two commits each time for as long as the turn ran.
FOLDED_KINDS = SURFACE_KINDS + ("peer", "channel")
FOLDED_SOURCE = "chat"

# The interrupt a process without the runner object asks for
# (the console's interrupt route, and any process that enqueues one; not
# cousin-watch): an inbox row the fold never takes, and that
# SdkRunner._take_interrupts() takes during a live turn (gated by the
# class attribute `takes_interrupts`), closing it `delivered`; claimed at
# a turn boundary with no live turn running, it is closed `failed` with
# NO_TURN and never runs as a turn.
INTERRUPT = "interrupt"
# The session a runner is (runner/sessions.py): the primary holds the
# generation; a side session is named by the thread kind it answers.
PRIMARY = "primary"
NO_TURN = "no turn was running"


def folds_into_turn(source, thread_id):
    """True for an item a runner writes into the turn already running
    (operator, person or peer chat), False for one that waits for the
    next turn. Every runner folds by this one rule, and only while the turn
    is live: never once an interrupt is requested, never after the
    turn's result was read (spec, "The store is the bus")."""
    kind, _ = parse_thread(thread_id)
    return source == FOLDED_SOURCE and kind in FOLDED_KINDS


def priority(source, thread_id):
    kind, _ = parse_thread(thread_id)
    if source == "chat" and kind in SURFACE_KINDS + ("channel",):
        return 1
    return SOURCE_PRIORITY.get(source, 3)


class Runner(Protocol):
    def start(self) -> None: ...
    def stop(self, *, timeout: float = 30.0) -> None: ...
    def state(self) -> str: ...
    def enqueue(self, item: Item) -> Receipt: ...
    def interrupt(self) -> bool: ...
    def rollover(self, reason: str) -> dict: ...
    def events(self, after: int | None = None) -> Iterator[dict]: ...
    def unsupported(self) -> list[str]: ...
    # Optional: plugin_items() -> list[str], the contract items a
    # plugin meets. Each shipped runner answers both from class attributes
    # UNSUPPORTED and PLUGIN_ITEMS, which runner/contract_table.py reads
    # without building a runner.
