"""The durable inbox: the store is the bus.

docs/reference/runners.md, "What a runner is". A producer
inserts a row here and pokes the runner; nothing needs to be running
for the insert to succeed, and a row survives any process dying
between put and claim.

A turn is NOT 1:1 with a row: a message folded
into a running turn is closed by that turn's one result, so the runner
calls `done` for every row the turn consumed.
"""
import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from cousin_lib.delivery import Item
from cousin_lib.runner.base import LOOK_WAIT_S, priority
from cousin_lib.sqlite_util import add_columns, wal

QUEUED, CLAIMED, DONE = "queued", "claimed", "done"

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS inbox ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " thread_id TEXT NOT NULL,"
    " source TEXT NOT NULL,"
    " sender TEXT NOT NULL DEFAULT '',"
    " body TEXT NOT NULL,"
    " attachments_json TEXT NOT NULL DEFAULT '[]',"
    " context TEXT NOT NULL DEFAULT '',"
    " message_id INTEGER,"
    " priority INTEGER NOT NULL DEFAULT 3,"
    " state TEXT NOT NULL DEFAULT 'queued',"
    " outcome TEXT,"
    " detail TEXT NOT NULL DEFAULT '',"
    " claimant TEXT NOT NULL DEFAULT '',"
    " created_at REAL NOT NULL,"
    " claimed_at REAL,"
    " done_at REAL)"
)
_COLUMNS = ["id", "thread_id", "source", "sender", "body", "attachments_json",
            "context", "message_id", "priority", "state", "outcome", "detail",
            "claimant", "created_at", "claimed_at", "done_at", "quote"]


# A thread id's kind in SQL: the text before the first colon, or the whole
# id for a bare kind ("schedule", "system"); delivery.parse_thread's rule.
_KIND_SQL = ("CASE WHEN instr(thread_id, ':') > 0"
             " THEN substr(thread_id, 1, instr(thread_id, ':') - 1) ELSE thread_id END")


def _row(cur_row):
    row = dict(zip(_COLUMNS, cur_row))
    row["attachments"] = json.loads(row.pop("attachments_json") or "[]")
    row["quote"] = row["quote"] or ""
    return row


class Inbox:
    def __init__(self, home):
        self.home = Path(home)
        self.path = self.home / "data" / "inbox.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as conn:
            conn.execute(_SCHEMA)
            # a producer's idempotency key (delivery.keyed): one row per key
            # seen_at: when the model had the row (seen), not when it was claimed
            add_columns(conn, "inbox", {"dedup_key": "TEXT", "quote": "TEXT",
                                        "seen_at": "REAL"})
            conn.execute("CREATE INDEX IF NOT EXISTS inbox_claim"
                         " ON inbox(state, priority, id)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS inbox_dedup"
                         " ON inbox(dedup_key) WHERE dedup_key IS NOT NULL")

    @contextmanager
    def _db(self, wait_s=None):
        """Every call opens its own connection and closes it on the way
        out (the codebase's `_db()` convention, cousin_lib/jobs.py): an
        `sqlite3.Connection` used bare as `with conn:` only guards the
        transaction, it never closes the fd, and a suite that opens one
        per call would otherwise leak one per call. `wait_s`: how long a
        write waits for another writer before "database is locked"."""
        conn = sqlite3.connect(self.path, timeout=30 if wait_s is None else wait_s,
                               isolation_level=None)
        wal(conn)
        try:
            yield conn
        finally:
            conn.close()

    def put(self, item, *, rank=None, key=None):
        """Queue `item`; its priority is base.priority's for its source and
        thread unless `rank` is given (a lower rank is claimed first: the
        kind switch's notice goes ahead of every row queued before it).
        With a `key` (delivery.keyed) a row already put under it is
        returned instead, whatever its state: nothing new is queued."""
        if not isinstance(item, Item):
            raise TypeError("put() takes a delivery.Item")
        with self._db() as conn:
            try:
                cur = conn.execute(
                    "INSERT INTO inbox (thread_id, source, sender, body,"
                    " attachments_json, context, message_id, priority, state,"
                    " created_at, dedup_key, quote) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (item.thread_id, item.source, item.sender, item.body,
                     json.dumps(list(item.attachments)), item.context,
                     item.message_id,
                     priority(item.source, item.thread_id) if rank is None else int(rank),
                     QUEUED, time.time(), key, item.quote or None))
            except sqlite3.IntegrityError:
                row = conn.execute("SELECT id FROM inbox WHERE dedup_key=?", (key,)).fetchone()
                if key is None or row is None:
                    raise
                return row[0]
            return cur.lastrowid

    def keyed_id(self, key):
        """The id of the row put under `key`, or None."""
        with self._db() as conn:
            row = conn.execute("SELECT id FROM inbox WHERE dedup_key=?", (key,)).fetchone()
        return row[0] if row else None

    def claim(self, *, limit=1, claimant="", kinds=None, exclude_kinds=(), source=None,
              thread=None, wait_s=None):
        """Oldest first within priority. BEGIN IMMEDIATE takes the write
        lock before the select, so two runners (or a runner and a test)
        never claim the same row. `kinds`: only rows whose
        thread is of one of these kinds, `()` claiming nothing;
        `exclude_kinds`: never a row of these kinds. A side session claims
        its kinds, the primary everything but them. `source`: only rows of
        this source (a live turn's fold takes chat). `thread`: only rows of
        this one thread. A look that finds
        nothing takes no write lock: a runner looks several times a second,
        and a reader never waits for another process's write."""
        claimant = claimant or "pid:%d" % os.getpid()
        where, params = "state=?", [QUEUED]
        if kinds is not None:
            kinds = tuple(kinds)
            if not kinds:
                return []
            where += " AND %s IN (%s)" % (_KIND_SQL, ",".join("?" * len(kinds)))
            params += kinds
        if exclude_kinds:
            exclude_kinds = tuple(exclude_kinds)
            where += " AND %s NOT IN (%s)" % (_KIND_SQL, ",".join("?" * len(exclude_kinds)))
            params += exclude_kinds
        if source is not None:
            where += " AND source=?"
            params.append(source)
        if thread is not None:
            where += " AND thread_id=?"
            params.append(thread)
        with self._db(wait_s) as conn:
            if conn.execute("SELECT 1 FROM inbox WHERE %s LIMIT 1" % where,
                            params).fetchone() is None:
                return []
            conn.execute("BEGIN IMMEDIATE")
            try:
                ids = [r[0] for r in conn.execute(
                    "SELECT id FROM inbox WHERE %s ORDER BY priority, id"
                    " LIMIT ?" % where, (*params, limit))]
                if not ids:
                    conn.execute("COMMIT")
                    return []
                marks = ",".join("?" * len(ids))
                conn.execute(
                    "UPDATE inbox SET state=?, claimant=?, claimed_at=?"
                    " WHERE id IN (%s)" % marks,
                    [CLAIMED, claimant, time.time(), *ids])
                rows = conn.execute(
                    "SELECT %s FROM inbox WHERE id IN (%s) ORDER BY priority, id"
                    % (",".join(_COLUMNS), marks), ids).fetchall()
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return [_row(r) for r in rows]

    def claim_id(self, inbox_id, *, claimant="", wait_s=None):
        """Claim THIS row if it is still queued; None otherwise. For a
        runner that must run a known row next (the rollover's digest),
        whatever its priority relative to the queue."""
        with self._db(wait_s) as conn:
            cur = conn.execute("UPDATE inbox SET state=?, claimant=?, claimed_at=?"
                               " WHERE id=? AND state=?",
                               (CLAIMED, claimant, time.time(), inbox_id, QUEUED))
            if cur.rowcount != 1:
                return None
        return self.get(inbox_id)

    def replace_body(self, inbox_id, body):
        """Replace a QUEUED row's body; False when it was claimed meanwhile."""
        with self._db() as conn:
            cur = conn.execute("UPDATE inbox SET body=? WHERE id=? AND state=?",
                               (body, inbox_id, QUEUED))
            return cur.rowcount == 1

    def open_rows(self, source):
        """The queued or claimed rows of one source, oldest first."""
        with self._db() as conn:
            rows = conn.execute("SELECT %s FROM inbox WHERE source=? AND state IN (?, ?)"
                                " ORDER BY id" % ", ".join(_COLUMNS),
                                (source, QUEUED, CLAIMED)).fetchall()
        return [_row(r) for r in rows]

    def delivered(self, *, kind, source, limit):
        """The newest `limit` rows on threads of `kind` from `source` that
        closed as delivered (the model was given them), newest first."""
        from cousin_lib.delivery import DELIVERED
        with self._db() as conn:
            rows = conn.execute("SELECT %s FROM inbox WHERE %s = ? AND source = ?"
                                " AND state = ? AND outcome = ? ORDER BY id DESC LIMIT ?"
                                % (", ".join(_COLUMNS), _KIND_SQL),
                                (kind, source, DONE, DELIVERED, int(limit))).fetchall()
        return [_row(r) for r in rows]

    def done(self, inbox_id, outcome, detail="", *, wait_s=None):
        with self._db(wait_s) as conn:
            conn.execute(
                "UPDATE inbox SET state=?, outcome=?, detail=?, done_at=?"
                " WHERE id=?", (DONE, outcome, detail, time.time(), inbox_id))

    def seen(self, inbox_ids):
        """The model has these rows now. A row folded into a running turn is
        claimed at once and handed over only when the running step is over;
        the chat shows the difference (reading). The first time counts, and
        a row that is back in the queue meanwhile waits again. A mark lost
        to a store another process holds costs the chat a time, never the
        turn."""
        now = time.time()
        try:
            with self._db(LOOK_WAIT_S) as conn:
                conn.executemany("UPDATE inbox SET seen_at=?"
                                 " WHERE id=? AND seen_at IS NULL AND state!=?",
                                 [(now, inbox_id, QUEUED) for inbox_id in inbox_ids])
        except sqlite3.OperationalError:
            pass

    def reading(self, user, *, limit=20):
        """{chat message id: {"state", "at"}} for the newest `limit` chat
        rows on `user`'s own thread: `waiting` since it was put, `seen`
        when the model got it, `failed` when it was closed without the
        model having it. A row closed by a runner that never says when
        counts as seen from its claim."""
        with self._db() as conn:
            rows = conn.execute(
                "SELECT message_id, state, outcome, created_at, claimed_at, done_at, seen_at"
                " FROM (SELECT * FROM inbox ORDER BY id DESC LIMIT 500)"
                " WHERE source='chat' AND message_id IS NOT NULL"
                " AND lower(thread_id) IN (?, ?) ORDER BY id DESC LIMIT ?",
                ("operator:" + user.lower(), "person:" + user.lower(), limit)).fetchall()
        out = {}
        for message_id, state, outcome, created, claimed, done, seen in rows:
            if seen is not None:
                now = {"state": "seen", "at": seen}
            elif state != DONE:
                now = {"state": "waiting", "at": created}
            elif outcome == "failed":
                now = {"state": "failed", "at": done}
            else:
                now = {"state": "seen", "at": claimed or done}
            out.setdefault(message_id, now)
        return out

    def done_if_queued(self, inbox_id, outcome, detail="", *, body):
        """Close a row only while it is still queued with exactly `body`;
        False otherwise. A close decided on a snapshot (a duplicate
        rollover row) must not land on a row claimed or rewritten since."""
        with self._db() as conn:
            cur = conn.execute(
                "UPDATE inbox SET state=?, outcome=?, detail=?, done_at=?"
                " WHERE id=? AND state=? AND body=?",
                (DONE, outcome, detail, time.time(), inbox_id, QUEUED, body))
            return cur.rowcount == 1

    def done_if_open(self, inbox_id, outcome, detail=""):
        """Close a row that is queued or claimed (never one already done);
        False otherwise. A claimed row closed here is out of requeue_stale's
        reach, so no later start runs it."""
        with self._db() as conn:
            cur = conn.execute(
                "UPDATE inbox SET state=?, outcome=?, detail=?, done_at=?"
                " WHERE id=? AND state IN (?, ?)",
                (DONE, outcome, detail, time.time(), inbox_id, QUEUED, CLAIMED))
            return cur.rowcount == 1

    def requeue(self, inbox_id, *, wait_s=None):
        """Return one row to queued, clearing claim and outcome. Idempotent:
        a missing id is a no-op. Used to undo a claim without going through
        `done`, e.g. when a runner re-dispatches a row into a fresh turn."""
        with self._db(wait_s) as conn:
            conn.execute(
                "UPDATE inbox SET state=?, outcome=NULL, claimant='',"
                " claimed_at=NULL, done_at=NULL, seen_at=NULL WHERE id=?",
                (QUEUED, inbox_id))

    def requeue_claimant(self, claimant):
        """Every row still claimed by `claimant` back to queued (a
        side session that gave up). Returns how many."""
        with self._db() as conn:
            cur = conn.execute(
                "UPDATE inbox SET state=?, claimant='', claimed_at=NULL, seen_at=NULL"
                " WHERE state=? AND claimant=?", (QUEUED, CLAIMED, claimant))
            return cur.rowcount

    def close_recorded(self, claimant=None):
        """Close every claimed row whose claimant's stream already holds the
        result that names it: a runner records a turn's result, then closes
        its rows, and one that ended in between left them claimed. Requeued,
        they would run their turn again. Only for a runner whose claimant is
        its stream's name, before its rows are requeued, and only once it is
        gone: every runner on the home, or the one `claimant` names (a side
        session that gave up). Returns the ids closed."""
        from cousin_lib.delivery import DELIVERED, FAILED
        from cousin_lib.runner import stream
        with self._db() as conn:
            claimed = conn.execute("SELECT id, claimant FROM inbox WHERE state=?",
                                   (CLAIMED,)).fetchall()
        by_claimant = {}
        for inbox_id, name in claimed:
            if name and claimant in (None, name):
                by_claimant.setdefault(name, []).append(inbox_id)
        closed = []
        for name, ids in sorted(by_claimant.items()):
            if "/" in name or name.startswith("."):
                continue
            found = stream.results_naming(stream.path_for(self.home, name), ids)
            for inbox_id in ids:
                event = found.get(inbox_id)
                if event is None:
                    continue
                p = event.get("payload") or {}
                outcome = FAILED if p.get("is_error") and not p.get("interrupted") else DELIVERED
                # written now or raised, never kept (RunnerInbox.done): the
                # caller requeues what is still claimed next
                Inbox.done(self, inbox_id, outcome, "closed at restart: the turn's result was"
                           " recorded (stream %s seq %s)" % (name, event.get("seq")))
                closed.append(inbox_id)
        return closed

    def requeue_stale(self, older_than_s):
        cutoff = time.time() - float(older_than_s)
        with self._db() as conn:
            cur = conn.execute(
                "UPDATE inbox SET state=?, claimant='', claimed_at=NULL, seen_at=NULL"
                " WHERE state=? AND claimed_at IS NOT NULL AND claimed_at <= ?",
                (QUEUED, CLAIMED, cutoff))
            return cur.rowcount

    def pending(self):
        with self._db() as conn:
            return conn.execute("SELECT COUNT(*) FROM inbox WHERE state=?",
                                (QUEUED,)).fetchone()[0]

    def unfinished(self):
        """Count of rows not yet done: queued or claimed."""
        with self._db() as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM inbox WHERE state IN (?,?)",
                (QUEUED, CLAIMED)).fetchone()[0]

    def get(self, inbox_id):
        with self._db() as conn:
            r = conn.execute("SELECT %s FROM inbox WHERE id=?"
                             % ",".join(_COLUMNS), (inbox_id,)).fetchone()
        return _row(r) if r else None


class RunnerInbox(Inbox):
    """The inbox in the hands of the runner that claims from it. The rows
    it closes or puts back are its own, so a store another writer holds
    never fails the turn over them: the write is kept and tried again
    before the next claim, until it lands, and through a wait that makes no
    claim (try_settle). Meanwhile the row stays claimed, which nobody else
    takes. A process that dies first leaves what every start repairs:
    close_recorded, then requeue_stale."""

    def __init__(self, home, busy):
        super().__init__(home)
        self._busy = busy           # the runner's StoreBusy: it says the episode
        self._owed = {}             # row id -> the write still to land
        self._owed_lock = threading.RLock()

    def done(self, inbox_id, outcome, detail=""):
        self._land(inbox_id, lambda wait_s: Inbox.done(self, inbox_id, outcome, detail,
                                                       wait_s=wait_s))

    def requeue(self, inbox_id):
        self._land(inbox_id, lambda wait_s: Inbox.requeue(self, inbox_id, wait_s=wait_s))

    def claim(self, **kw):
        self.settle()
        return super().claim(**kw)

    def _land(self, inbox_id, write):
        with self._owed_lock:
            # known busy: this one does not wait again, a turn may close many
            wait_s = 0 if self._owed else LOOK_WAIT_S
            self._owed.pop(inbox_id, None)      # the later write is the one that counts
            try:
                write(wait_s)
            except Exception as exc:  # noqa: BLE001 - only a busy store is waited out
                if not self._busy.failed(exc):
                    raise
                self._owed[inbox_id] = write

    def settle(self, *, wait_s=LOOK_WAIT_S):
        """Land the writes still owed; raises the store's own error while
        it is still held."""
        with self._owed_lock:
            for inbox_id, write in list(self._owed.items()):
                del self._owed[inbox_id]
                try:
                    write(wait_s)
                except Exception as exc:
                    if self._busy.is_busy(exc):
                        self._owed[inbox_id] = write
                    raise
                self._busy.claimed()

    def owes(self):
        """Whether a write is still to land."""
        return bool(self._owed)

    def last_try(self):
        """At a stop: what is still owed lands now or is left to the next
        start's repair. Never raises."""
        self.try_settle(wait_s=5.0)

    def try_settle(self, *, wait_s=LOOK_WAIT_S):
        """`settle` for a caller with nothing to do about a store still
        held: a stop, or a wait that makes no claim (a login, a usage
        limit), which can last for hours. Never raises."""
        try:
            self.settle(wait_s=wait_s)
        except Exception as exc:  # noqa: BLE001 - the stop, or the wait, goes on
            if not self._busy.failed(exc):
                self._busy.stream.append("error", {"error": "inbox: %s: %s"
                                                   % (type(exc).__name__, exc)})
