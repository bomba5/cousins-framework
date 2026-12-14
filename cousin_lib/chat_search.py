"""Search over a cousin's own chat history: the `chat` collection of
`cousin-memory search` and the memory tool's `search` (docs/memory.md,
"Chat history").

What is indexed, all of it from the cousin's own home:

- every row of `data/chat.db` (both directions, archived rows too: the
  archive hides a thread from the console's view, it does not make the
  cousin forget it), one document per message;
- the inbox rows (`data/inbox.db`) that chat.db does not hold: the
  prompts of loop, schedule, meeting and channel turns, a decision's
  answers, job and outbox notices. A chat row's own inbox copy is left
  out (it is the chat.db row), and so are the boot packet, the flip's
  notes, the interrupt rows, and the reaction and hook notices (a
  reaction names the person who reacted on the `system` thread). An
  inbox body that repeats on its thread (a loop's prompt, every day) is
  one document, the newest.

The index is SQLite FTS5 in `data/chat-search.db`, a shadow of the two
stores kept current incrementally (`sync`): chat.db's change log
(`chat_rev`, the per-row `rev` and the `chat_gone` tombstones, #316) says
which rows changed or went since the last pass, and an inbox row is taken
once it is done (by its `done_at`, read again over a slack window since a
row is stamped before its write commits). Every search syncs first, and
the loops daemon's index refresh syncs every home every 5 minutes. A
chat.db or an inbox.db that is not the one indexed (a new file, a counter
that went back, a row the index remembers that changed or went without a
tombstone, a row count that does not match) is indexed again from the
start.

Which thread a chat.db row is on. The operator's thread is the one whose
key is the cousin's `[operator] name`, as a delivery decides. A thread is
a peer's only when the inbox copies of its messages were delivered on a
`peer:` thread, and on nothing else: never from the registry alone, so a
cousin spawned later under a person's name does not turn that person's
history into a peer's. Everything else is a person's.

Privacy (docs/memory.md, "Who sees which thread"). Every hit belongs to a
thread, and what a search may return depends on the live turn's threads,
its audiences: a hit is returned only when EVERY audience may see it.

| audience                          | may see                                    |
|-----------------------------------|--------------------------------------------|
| operator, loop, schedule, system  | every thread but person: and channel: ones; every thread with `[chat_search] operator_sees_persons = true` |
| peer, meeting                     | every thread but person: and channel: ones |
| person:X                          | person:X only                              |
| channel:N                         | channel:N only                             |
| NO_TURN, or an id that does not parse | nothing                                |

Private by default: the operator and the people a cousin talks with keep
their threads from each other unless the cousin's cousin.toml opts in.
Where the runner runs, a search outside a live turn fails closed: the
caller (runner/tools.chat_audiences, the CLI's cli_audiences) passes the
threads the runner holds, else the last turn's, else NO_TURN. No audience
at all is the operator's view, for a process with no runner on the home
(the operator's shell) and the console (which passes see_persons=True: it
has no per-user permissions). A refused hit is never counted or named, a
read around a message the turn may not see answers as for one that does
not exist, and nothing a search returns is computed from a refused
message: the ranking's statistics are taken over the visible messages
only.

Ranking, over the visible messages only: the messages holding every word
of the query and those holding any of them, the newest CANDIDATES of each
for operator and person threads and again for every other thread (so a
flood of loop rows cannot crowd an operator's message out). Each scores
the mean of the share of the query's words it holds and a BM25 computed
here over the visible messages, times a weight: operator and person
threads 1, every other thread 0.5 (down-ranked, never removed), and twice
that for a message holding the whole query as written. Hits carry their
rank, not their score.

Scope: one home, the one given. Nothing here reads another cousin's
home, and the CLI refuses a `--home` that is not the caller's own.
"""
import hashlib
import math
import re
import sqlite3
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

from cousin_lib.sqlite_util import wal

INDEX = ("data", "chat-search.db")
SCHEMA_VERSION = "2"

SNIPPET_CHARS = 200
TOP_DEFAULT = 5
TOP_MAX = 20
AROUND_DEFAULT = 3
AROUND_MAX = 10
AROUND_MESSAGE_CHARS = 600
# what one indexed document keeps of a long body: the snippet and the
# read-around are cut far below it, and the index stays bounded
BODY_CAP = 20000
# the newest matches taken per kind of match and weight group
CANDIDATES = 500
# an inbox row is stamped done before its write commits: each pass reads
# again the rows done this long before the newest it took
INBOX_SLACK_S = 120.0
# inbox chat copies read again behind the newest one taken (put order)
COPY_SLACK = 200

FULL_WEIGHT_KINDS = ("operator", "person")
DOWN_WEIGHT = 0.5
PHRASE_WEIGHT = 2.0
_K1, _B = 1.2, 0.75

SEE_ALL = ("operator", "loop", "schedule", "system")
OWN_ONLY = ("person", "channel")
HOUSE_ONLY = ("peer", "meeting")
# the audience of a search made where a runner runs but no turn is live:
# it sees nothing
NO_TURN = "(no live turn)"

# The inbox sources a search reads. Left out: boot (the boot packet quotes
# the memory), flip, propose, interrupt and skill (the framework's own
# bookkeeping), reaction and hook (system-thread notices that name the
# person who reacted or wrote). A `chat` row with a chat.db row is that
# row's copy.
INBOX_SOURCES = ("chat", "loop", "schedule", "meeting", "decision", "job", "outbox")

_CHAT, _INBOX = "chat", "inbox"


class NotFound(LookupError):
    """No such message, or none this turn may read (never told apart)."""


def index_path(home):
    return Path(home).joinpath(*INDEX)


def _ro(path):
    """A read-only connection: a search never creates nor changes a store."""
    uri = "file:%s?mode=ro" % urllib.parse.quote(str(path))
    return sqlite3.connect(uri, uri=True, timeout=5.0)


# ------------------------------------------------------------- the index

_SCHEMA = (
    "CREATE VIRTUAL TABLE chat_fts USING fts5("
    " body, tkey UNINDEXED, sender UNINDEXED, ts UNINDEXED,"
    " archived UNINDEXED, tokenize = 'unicode61 remove_diacritics 2')",
    "CREATE TABLE chat_keys (tkey TEXT PRIMARY KEY)",
    # an inbox body already indexed on its thread: one document per body
    "CREATE TABLE inbox_bodies (tkey TEXT NOT NULL, digest TEXT NOT NULL,"
    " ref INTEGER NOT NULL, PRIMARY KEY (tkey, digest))",
    # the threads the inbox copies of a chat user's messages went on
    "CREATE TABLE chat_user_threads (chat_user TEXT NOT NULL, thread TEXT NOT NULL,"
    " PRIMARY KEY (chat_user, thread))",
)


def _open_index(home):
    """The index, its schema made (and made again when its version is not
    this module's: the index is a cache of the stores, nothing is lost)."""
    path = index_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10.0, isolation_level=None)
    wal(conn)
    conn.execute("CREATE TABLE IF NOT EXISTS chat_meta (key TEXT PRIMARY KEY, value TEXT)")
    row = conn.execute("SELECT value FROM chat_meta WHERE key='version'").fetchone()
    if row is None or row[0] != SCHEMA_VERSION:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT value FROM chat_meta WHERE key='version'").fetchone()
        if row is None or row[0] != SCHEMA_VERSION:
            for table in ("chat_fts", "chat_keys", "inbox_bodies", "chat_user_threads"):
                conn.execute("DROP TABLE IF EXISTS %s" % table)
            conn.execute("DELETE FROM chat_meta")
            for statement in _SCHEMA:
                conn.execute(statement)
            conn.execute("INSERT INTO chat_meta VALUES ('version', ?)", (SCHEMA_VERSION,))
        conn.execute("COMMIT")
    return conn


def _meta(conn, key):
    row = conn.execute("SELECT value FROM chat_meta WHERE key=?", (key,)).fetchone()
    return None if row is None else row[0]


def _set_meta(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO chat_meta VALUES (?, ?)", (key, str(value)))


def _drop_meta(conn, *keys):
    conn.execute("DELETE FROM chat_meta WHERE key IN (%s)" % ",".join("?" * len(keys)), keys)


# A document's rowid: a chat.db row's id doubled, an inbox row's doubled
# plus one, so both id spaces share one table.
def _rowid(source, ref):
    return int(ref) * 2 + (1 if source == _INBOX else 0)


def _put(conn, source, ref, tkey, sender, ts, body, archived=0):
    """Index one message; 1 when the index changed, 0 when it held it as
    it is already (a row read again is never a change)."""
    rowid = _rowid(source, ref)
    body = (body or "")[:BODY_CAP]
    doc = (body, tkey, sender or "", ts or "", 1 if archived else 0)
    held = conn.execute("SELECT body, tkey, sender, ts, archived FROM chat_fts WHERE rowid=?",
                        (rowid,)).fetchone()
    if held is not None and tuple(held) == doc:
        return 0
    conn.execute("DELETE FROM chat_fts WHERE rowid=?", (rowid,))
    conn.execute("INSERT INTO chat_fts (rowid, body, tkey, sender, ts, archived)"
                 " VALUES (?, ?, ?, ?, ?, ?)", (rowid, *doc))
    conn.execute("INSERT OR IGNORE INTO chat_keys VALUES (?)", (tkey,))
    return 1


def _chat_rev(path):
    """chat.db's change counter, migrating a store from before the change
    log once (the way every chat writer opens it)."""
    src = _ro(path)
    try:
        return src, src.execute("SELECT n FROM chat_rev").fetchone()[0]
    except (sqlite3.OperationalError, TypeError):
        src.close()
    from cousin_lib.server.storage import ChatStore
    ChatStore(path).close()
    src = _ro(path)
    row = src.execute("SELECT n FROM chat_rev").fetchone()
    return src, (row[0] if row else 0)


def _reset_chat(conn):
    conn.execute("DELETE FROM chat_fts WHERE rowid % 2 = 0")
    conn.execute("DELETE FROM chat_user_threads")
    _drop_meta(conn, "chat_rev", "chat_store", "chat_mark", "copy_mark")


def _same_chat_store(conn, src, store):
    """Is this the chat.db the index was built from? Its file and first row
    (a new file can be given the inode an old one had), and the newest row
    the index took: still there with the time it had, or deleted with a
    tombstone."""
    if _meta(conn, "chat_store") != store:
        return False
    mark = _meta(conn, "chat_mark")
    if not mark:
        return True
    mid, _, ts = mark.partition("@")
    row = src.execute("SELECT timestamp FROM messages WHERE id=?", (int(mid),)).fetchone()
    if row is not None:
        return row[0] == ts
    return src.execute("SELECT 1 FROM chat_gone WHERE id=?", (int(mid),)).fetchone() is not None


def _sync_chat(conn, home, report):
    path = Path(home) / "data" / "chat.db"
    last = _meta(conn, "chat_rev")
    if not path.exists():
        if last is not None:
            _reset_chat(conn)
            report["rebuilt"] = True
        return
    st = path.stat()
    src, rev = _chat_rev(path)
    try:
        first = src.execute("SELECT id, timestamp FROM messages ORDER BY id LIMIT 1").fetchone()
        store = "%d:%d:%s" % (st.st_dev, st.st_ino, "%s@%s" % first if first else "")
        cols = "id, chat_user, user, message, timestamp, archived"
        full = last is None or int(last) > rev or not _same_chat_store(conn, src, store)
        for attempt in (0, 1):
            if full:
                # first pass, or another store at that path (restored,
                # rebuilt: its ids and its counter start over)
                _reset_chat(conn)
                rows = src.execute("SELECT %s FROM messages ORDER BY id" % cols).fetchall()
                gone = []
                report["rebuilt"] = report["rebuilt"] or last is not None
            else:
                rows = src.execute("SELECT %s FROM messages WHERE rev > ? ORDER BY id" % cols,
                                   (int(last),)).fetchall()
                gone = [r[0] for r in src.execute("SELECT id FROM chat_gone WHERE rev > ?",
                                                  (int(last),))]
            for message_id in gone:
                conn.execute("DELETE FROM chat_fts WHERE rowid=?", (_rowid(_CHAT, message_id),))
            for mid, chat_user, user, message, timestamp, archived in rows:
                report["chat"] += _put(conn, _CHAT, mid, "c:" + chat_user, user, timestamp,
                                       message, archived)
            report["gone"] += len(gone)
            # every row once: a count that differs means rows changed
            # behind the change log (a store restored in place)
            held = conn.execute("SELECT COUNT(*) FROM chat_fts WHERE rowid % 2 = 0").fetchone()[0]
            count = src.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            if held == count or full:
                break
            full, last = True, last
        newest = src.execute("SELECT id, timestamp FROM messages ORDER BY id DESC"
                             " LIMIT 1").fetchone()
    finally:
        src.close()
    _set_meta(conn, "chat_rev", rev)
    _set_meta(conn, "chat_store", store)
    if newest:
        _set_meta(conn, "chat_mark", "%s@%s" % newest)
    else:
        _drop_meta(conn, "chat_mark")


def _iso(epoch):
    try:
        return datetime.fromtimestamp(float(epoch), timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def _inbox_where():
    marks = ",".join("?" * len(INBOX_SOURCES))
    return ("state='done' AND source IN (%s)"
            " AND NOT (source='chat' AND message_id IS NOT NULL)" % marks)


def _reset_inbox(conn):
    conn.execute("DELETE FROM chat_fts WHERE rowid % 2 = 1")
    conn.execute("DELETE FROM inbox_bodies")
    conn.execute("DELETE FROM chat_user_threads")
    _drop_meta(conn, "inbox_done", "inbox_mark", "copy_mark")


def _same_inbox(conn, src):
    """Is this the inbox the index read? The newest row it saw is still
    there, put at the same time."""
    mark = _meta(conn, "inbox_mark")
    if not mark:
        return True
    iid, _, created = mark.partition("@")
    row = src.execute("SELECT created_at FROM inbox WHERE id=?", (int(iid),)).fetchone()
    return row is not None and repr(float(row[0])) == created


def _put_inbox(conn, iid, thread_id, sender, created_at, body):
    """One inbox row, a body its thread already holds being one document:
    the newest row's."""
    tkey = "i:" + thread_id
    digest = hashlib.sha256((body or "")[:BODY_CAP].encode("utf-8", "replace")).hexdigest()
    held = conn.execute("SELECT ref FROM inbox_bodies WHERE tkey=? AND digest=?",
                        (tkey, digest)).fetchone()
    if held is not None and held[0] > iid:
        return 0
    if held is not None and held[0] != iid:
        conn.execute("DELETE FROM chat_fts WHERE rowid=?", (_rowid(_INBOX, held[0]),))
    conn.execute("INSERT OR REPLACE INTO inbox_bodies VALUES (?, ?, ?)", (tkey, digest, iid))
    return _put(conn, _INBOX, iid, tkey, sender, _iso(created_at), body)


def _sync_inbox(conn, home, report):
    path = Path(home) / "data" / "inbox.db"
    if not path.exists():
        if _meta(conn, "inbox_mark") is not None:
            _reset_inbox(conn)
        return
    src = _ro(path)
    try:
        try:
            if not _same_inbox(conn, src):
                _reset_inbox(conn)
                report["rebuilt"] = True
            last = float(_meta(conn, "inbox_done") or 0)
            rows = src.execute(
                "SELECT id, thread_id, sender, body, created_at, done_at FROM inbox"
                " WHERE %s AND done_at >= ? ORDER BY done_at, id" % _inbox_where(),
                (*INBOX_SOURCES, last - INBOX_SLACK_S)).fetchall()
            copy_mark = int(_meta(conn, "copy_mark") or 0)
            copies = src.execute(
                "SELECT id, message_id, thread_id FROM inbox WHERE source='chat'"
                " AND message_id IS NOT NULL AND id > ? ORDER BY id",
                (copy_mark - COPY_SLACK,)).fetchall()
            newest = src.execute("SELECT id, created_at FROM inbox ORDER BY id DESC"
                                 " LIMIT 1").fetchone()
        except sqlite3.OperationalError as err:
            if "no such table" in str(err) or "no such column" in str(err):
                return              # an inbox from before its schema: nothing to read
            raise
    finally:
        src.close()
    for iid, thread_id, sender, body, created_at, done_at in rows:
        report["inbox"] += _put_inbox(conn, iid, thread_id, sender, created_at, body)
        last = max(last, float(done_at or 0))
    _learn_threads(conn, home, copies)
    if copies:
        copy_mark = max(copy_mark, copies[-1][0])
    _set_meta(conn, "inbox_done", repr(last))
    _set_meta(conn, "copy_mark", copy_mark)
    if newest:
        _set_meta(conn, "inbox_mark", "%d@%r" % (newest[0], float(newest[1])))


def _learn_threads(conn, home, copies):
    """Record the thread each inbox copy of a chat.db row was delivered on,
    under that row's chat user: the evidence a peer's thread rests on."""
    if not copies:
        return
    path = Path(home) / "data" / "chat.db"
    if not path.exists():
        return
    by_id = {}
    src = _ro(path)
    try:
        ids = sorted({c[1] for c in copies})
        for at in range(0, len(ids), 500):
            chunk = ids[at:at + 500]
            for mid, chat_user in src.execute(
                    "SELECT id, chat_user FROM messages WHERE id IN (%s)"
                    % ",".join("?" * len(chunk)), chunk):
                by_id[mid] = chat_user
    except sqlite3.OperationalError:
        return
    finally:
        src.close()
    for _iid, message_id, thread_id in copies:
        if message_id in by_id:
            conn.execute("INSERT OR IGNORE INTO chat_user_threads VALUES (?, ?)",
                         (by_id[message_id], thread_id))


def sync(home, *, full=False):
    """Bring the index level with chat.db and the inbox, reading only what
    changed since the last pass (`full`: everything again). One pass at a
    time per home (the index's write lock). Returns what it did:
    {"chat": messages (re)indexed, "gone": messages removed, "inbox": inbox
    rows indexed, "rebuilt": True when a side started over}."""
    home = Path(home)
    if full:
        index_path(home).unlink(missing_ok=True)
        for suffix in ("-wal", "-shm"):
            Path(str(index_path(home)) + suffix).unlink(missing_ok=True)
    report = {"chat": 0, "gone": 0, "inbox": 0, "rebuilt": False}
    conn = _open_index(home)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            _sync_chat(conn, home, report)
            _sync_inbox(conn, home, report)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    return report


def has_history(home):
    """A store to index, or an index already there."""
    data = Path(home) / "data"
    return any(p.exists() for p in (data / "chat.db", data / "inbox.db", index_path(home)))


def refresh(home):
    """The loops daemon's pass: sync, and say so only when something
    changed (None otherwise). A home with no chat at all is left alone:
    no index file is made for it."""
    home = Path(home)
    if not has_history(home):
        return None
    report = sync(home)
    if report["chat"] or report["gone"] or report["inbox"] or report["rebuilt"]:
        return report
    return None


# --------------------------------------------------------------- privacy

def _split(thread):
    kind, _, key = str(thread or "").partition(":")
    return kind, key


def _norm(key):
    from cousin_lib.server.storage import normalize_chat_user
    return normalize_chat_user(key)


def _valid(thread):
    from cousin_lib.delivery import DeliveryError, parse_thread
    try:
        parse_thread(thread)
    except DeliveryError:
        return False
    return True


def operator_sees_persons(home):
    """`[chat_search] operator_sees_persons` in the cousin's cousin.toml:
    False (person: and channel: threads private) when absent; a value that
    is not a boolean is an error, never a guess."""
    import tomllib
    try:
        data = tomllib.loads((Path(home) / "cousin.toml").read_text())
    except FileNotFoundError:
        return False
    value = (data.get("chat_search") or {}).get("operator_sees_persons", False)
    if not isinstance(value, bool):
        raise ValueError("[chat_search] operator_sees_persons in %s must be true or false,"
                         " not %r" % (Path(home) / "cousin.toml", value))
    return value


def _rule(kind, see_persons):
    """What an audience of `kind` sees: "all", "house" (no person: or
    channel: thread), "own" (its own thread), or None (nothing)."""
    if kind in SEE_ALL:
        return "all" if see_persons else "house"
    if kind in HOUSE_ONLY:
        return "house"
    if kind in OWN_ONLY:
        return "own"
    return None


def visible(thread, audiences, see_persons=False):
    """May a hit on `thread` be returned to a turn whose live threads are
    `audiences`? The table in the module docstring: every audience must
    agree, so a turn that folds two people's messages sees neither one's
    thread, and an operator's turn that folds in a person's sees that
    person's only with `see_persons`. No audience at all is the operator's
    view outside any turn; NO_TURN sees nothing."""
    kind, key = _split(thread)
    for audience in tuple(audiences) or ("system",):
        if not _valid(audience):
            return False
        akind, akey = _split(audience)
        rule = _rule(akind, see_persons)
        if rule == "own":
            if kind != akind or _norm(key) != _norm(akey):
                return False
        elif rule == "house":
            if kind in OWN_ONLY:
                return False
        elif rule != "all":
            return False                # a kind this table does not know: nothing
    return True


def scope_line(audiences, see_persons=False):
    """One line saying what a turn on `audiences` may see, or None when it
    sees every thread."""
    audiences = tuple(audiences)
    if NO_TURN in audiences:
        return ("scope: nothing (no turn is live and the runner holds no message: a chat"
                " search answers to the turn it runs in)")
    live = ", ".join(audiences) or "no thread (outside any turn)"
    if not all(_valid(a) for a in audiences):
        return "scope: nothing (the live turn is on %s, which does not parse)" % live
    rules = [_rule(_split(a)[0], see_persons) for a in audiences or ("system",)]
    if all(r == "all" for r in rules):
        return None
    own = {(_split(a)[0], _norm(_split(a)[1])) for a in audiences if _split(a)[0] in OWN_ONLY}
    if len(own) > 1 or (own and "house" in rules):
        return ("scope: nothing (the live turn is on %s: a person's or a channel's thread"
                " is searched only in its own turn)" % live)
    if own:
        kind, key = next(iter(own))
        return ("scope: %s:%s only (the live turn is on %s; no other thread is searched)"
                % (kind, key, live))
    why = (" (private by default: [chat_search] operator_sees_persons opens them"
           " to the operator's turns)" if any(_split(a)[0] in SEE_ALL for a in audiences)
           or not audiences else "")
    return "scope: no person: or channel: threads (the live turn is on %s)%s" % (live, why)


def claimed_threads(home):
    """The threads of the inbox rows a runner holds right now (claimed, not
    yet done): the live turn as a process outside the runner sees it (the
    CLI, the tmux lane's stdio tools). () when nothing is claimed or the
    inbox cannot be read."""
    path = Path(home) / "data" / "inbox.db"
    if not path.exists():
        return ()
    try:
        src = _ro(path)
        try:
            rows = src.execute("SELECT DISTINCT thread_id FROM inbox WHERE state='claimed'"
                               " ORDER BY thread_id").fetchall()
        finally:
            src.close()
    except sqlite3.Error:
        return ()
    return tuple(r[0] for r in rows)


def cli_audiences(home):
    """The audiences of a search from a process that is not the runner
    (the CLI, and through it the tmux lane's tools): the threads the
    runner holds now and the tmux pane's live turn; with neither, NO_TURN
    while a runner runs for the home (a background job of a turn that
    ended: it fails closed), and () (the operator's view) only when none
    does."""
    threads = list(claimed_threads(home))
    try:
        from cousin_lib.runner import tmux_turn
        active, live = tmux_turn.live(home)
        if active:
            threads += [t for t in live if t not in threads]
    except Exception:  # noqa: BLE001 - no pane turn: the inbox says it all
        pass
    if threads:
        return tuple(threads)
    from cousin_lib.runner.main import is_running
    return (NO_TURN,) if is_running(home) else ()


def _resolver(conn, home):
    """thread(tkey) for this home: an inbox row's thread as stored; a
    chat.db thread the operator's when its key is the `[operator] name`,
    a peer's when every inbox copy of its messages went on one peer
    thread, else a person's (never the registry alone)."""
    try:
        from cousin_lib.config import CousinConfig
        operator = CousinConfig.load(Path(home)).operator_name
    except Exception:  # noqa: BLE001 - no config: nobody is the operator
        operator = None
    seen = {}
    for chat_user, thread in conn.execute("SELECT chat_user, thread FROM chat_user_threads"):
        seen.setdefault(chat_user, set()).add(thread)
    cache = {}

    def thread(tkey):
        if tkey not in cache:
            source, _, key = tkey.partition(":")
            threads = seen.get(key, set())
            peers = {t for t in threads if _split(t)[0] == "peer"}
            if source == "i":
                cache[tkey] = key
            elif operator and _norm(key) == _norm(operator):
                cache[tkey] = "operator:%s" % operator
            elif peers and peers == threads and len(peers) == 1:
                cache[tkey] = next(iter(peers))
            else:
                cache[tkey] = "person:%s" % key
        return cache[tkey]
    return thread


# ---------------------------------------------------------------- search

def _tokens(query, limit=32):
    found = re.findall(r"\w+", str(query or ""))
    return found if limit is None else found[:limit]


def _fold(text):
    import unicodedata
    text = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in text if not unicodedata.combining(c)).casefold()


def snippet(body, query, width=SNIPPET_CHARS):
    """About `width` characters of `body` around the first place it holds
    the query (as written, else its longest word), whitespace folded, with
    `...` where it was cut."""
    text = " ".join(str(body or "").split())
    if len(text) <= width:
        return text
    folded = _fold(text)
    at = -1
    if len(folded) == len(text):
        phrase = " ".join(_fold(query).split())
        at = folded.find(phrase) if phrase else -1
        if at < 0:
            for word in sorted(_tokens(_fold(query)), key=len, reverse=True):
                at = folded.find(word)
                if at >= 0:
                    break
    start = max(0, min(len(text) - width, (at if at > 0 else 0) - width // 3))
    piece = text[start:start + width]
    return ("..." if start > 0 else "") + piece + ("..." if start + width < len(text) else "")


def _weight(thread):
    return 1.0 if _split(thread)[0] in FULL_WEIGHT_KINDS else DOWN_WEIGHT


def _query_error(err):
    """A MATCH the index refused (a query it cannot parse) is no hits; a
    locked or broken index is an error the caller sees."""
    text = str(err).lower()
    return "fts5: syntax error" in text or "malformed match" in text \
        or "unterminated string" in text


def _run(conn, sql, params):
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError as err:
        if _query_error(err):
            return []
        raise


def _candidates(conn, words, keys):
    """The newest CANDIDATES messages on `keys` holding every word, and the
    newest holding any, one list without repeats."""
    if not keys:
        return []
    marks = ",".join("?" * len(keys))
    out, seen = [], set()
    queries = [" ".join(words), " OR ".join(words)] if len(words) > 1 else [words[0]]
    for match in queries:
        for row in _run(conn,
                        "SELECT rowid, tkey, sender, ts, archived, body FROM chat_fts"
                        " WHERE chat_fts MATCH ? AND tkey IN (%s) ORDER BY rowid DESC LIMIT ?"
                        % marks, (match, *keys, CANDIDATES)):
            if row[0] not in seen:
                seen.add(row[0])
                out.append(row)
    return out


def _count(conn, match, keys):
    marks = ",".join("?" * len(keys))
    if match is None:
        sql, params = "SELECT COUNT(*) FROM chat_fts WHERE tkey IN (%s)" % marks, keys
    else:
        sql = "SELECT COUNT(*) FROM chat_fts WHERE chat_fts MATCH ? AND tkey IN (%s)" % marks
        params = (match, *keys)
    rows = _run(conn, sql, tuple(params))
    return rows[0][0] if rows else 0


def search(home, query, *, top=TOP_DEFAULT, audiences=(), root=None, sync_first=True,
           see_persons=None):
    """(hits, scope): the best `top` (at most TOP_MAX) messages for `query`
    that every audience may see, best first. A hit is {"collection":
    "chat", "rank", "id" (a chat.db message id, or "inbox:<id>"), "thread",
    "sender", "time", "snippet", "archived"}. `scope` is scope_line's
    line, None when the turn sees every thread. `see_persons`: whether an
    operator-level turn (and a search outside any turn) sees person: and
    channel: threads; None reads operator_sees_persons, the console passes
    True. `root` is accepted for the callers' symmetry; nothing reads it."""
    del root
    home = Path(home)
    top = max(1, min(TOP_MAX, int(top or TOP_DEFAULT)))
    audiences = tuple(audiences or ())
    if see_persons is None:
        see_persons = operator_sees_persons(home)
    scope = scope_line(audiences, see_persons)
    if sync_first:
        sync(home)
    tokens = _tokens(query)
    if not tokens or not index_path(home).exists():
        return [], scope
    words = ['"%s"' % t for t in tokens]
    conn = _open_index(home)
    try:
        thread_of = _resolver(conn, home)
        keys = [k for (k,) in conn.execute("SELECT tkey FROM chat_keys")
                if visible(thread_of(k), audiences, see_persons)]
        if not keys:
            return [], scope
        full = [k for k in keys if _weight(thread_of(k)) == 1.0]
        down = [k for k in keys if _weight(thread_of(k)) != 1.0]
        rows = _candidates(conn, words, full) + _candidates(conn, words, down)
        # the statistics BM25 takes, over the visible messages only
        total = _count(conn, None, keys) or 1
        df = {_fold(t): _count(conn, w, keys) for t, w in zip(tokens, words)}
    finally:
        conn.close()
    wanted = set(df)
    phrase = " ".join(_fold(query).split())
    docs = []
    for rowid, tkey, sender, ts, archived, body in rows:
        folded = " ".join(_fold(body).split())
        terms = _tokens(folded, limit=None)
        docs.append((rowid, tkey, sender, ts, archived, body, folded, terms))
    avg = (sum(len(d[7]) for d in docs) / len(docs)) if docs else 1.0
    scored = []
    for rowid, tkey, sender, ts, archived, body, folded, terms in docs:
        counts = {}
        for term in terms:
            if term in wanted:
                counts[term] = counts.get(term, 0) + 1
        bm25 = 0.0
        for term, tf in counts.items():
            idf = math.log(1 + (total - df[term] + 0.5) / (df[term] + 0.5))
            bm25 += idf * tf * (_K1 + 1) / (tf + _K1 * (1 - _B + _B * len(terms) / (avg or 1.0)))
        scored.append([len(counts) / len(wanted), bm25, rowid, tkey, sender, ts, archived,
                       body, folded])
    best = max([s[1] for s in scored] or [0.0])
    hits = []
    for coverage, bm25, rowid, tkey, sender, ts, archived, body, folded in scored:
        thread = thread_of(tkey)
        score = (coverage + (bm25 / best if best > 0 else 0.0)) / 2 * _weight(thread)
        if len(tokens) > 1 and phrase and phrase in folded:
            score *= PHRASE_WEIGHT
        ref = rowid // 2
        hits.append((score, rowid, {
            "collection": "chat", "id": "inbox:%d" % ref if rowid % 2 else ref,
            "thread": thread, "sender": sender, "time": ts,
            "snippet": snippet(body, query), "archived": bool(archived)}))
    hits.sort(key=lambda h: (-h[0], -h[1]))
    out = []
    for rank, (_score, _rowid, hit) in enumerate(hits[:top], 1):
        out.append(dict(hit, rank=rank))
    return out, scope


def _cut(text, cap=AROUND_MESSAGE_CHARS):
    text = str(text or "").rstrip()
    return text if len(text) <= cap else text[:cap] + "... [%d more chars]" % (len(text) - cap)


def around(home, ref, *, context=AROUND_DEFAULT, audiences=(), root=None, see_persons=None):
    """The message `ref` names (a chat.db id, or "inbox:<id>") with up to
    `context` (at most AROUND_MAX) messages before and after it on the
    same thread, each cut at AROUND_MESSAGE_CHARS. Read from the stores
    as they are now, not from the index. NotFound for no such message and
    for one the audiences may not see, alike. `see_persons` as in search."""
    del root
    home = Path(home)
    context = max(0, min(AROUND_MAX, int(AROUND_DEFAULT if context is None else context)))
    audiences = tuple(audiences or ())
    text = str(ref).strip()
    m = re.fullmatch(r"(?:(inbox|chat):)?#?(\d+)", text)
    if not m:
        raise NotFound("not a message id: %r (a chat hit's id: 57 or inbox:12)" % text)
    source, number = m.group(1) or _CHAT, int(m.group(2))
    if see_persons is None:
        see_persons = operator_sees_persons(home)
    sync(home)                      # the thread a chat row is on rests on the index
    conn = _open_index(home)
    try:
        thread_of = _resolver(conn, home)
    finally:
        conn.close()
    if source == _CHAT:
        out = _around_chat(home, number, context, thread_of)
    else:
        out = _around_inbox(home, number, context)
    if out is None or not visible(out["thread"], audiences, see_persons):
        raise NotFound("no message %s that this turn may read" % text)
    return out


def _message(source, ref, sender, ts, body, archived=False):
    return {"id": "inbox:%d" % ref if source == _INBOX else ref, "sender": sender or "",
            "time": ts or "", "text": _cut(body), "archived": bool(archived)}


def _around_chat(home, number, context, thread_of):
    path = Path(home) / "data" / "chat.db"
    if not path.exists():
        return None
    src = _ro(path)
    try:
        cols = "id, user, timestamp, message, archived"
        row = src.execute("SELECT chat_user, %s FROM messages WHERE id=?" % cols,
                          (number,)).fetchone()
        if row is None:
            return None
        chat_user = row[0]
        before = src.execute("SELECT %s FROM messages WHERE chat_user=? AND id<? ORDER BY id DESC"
                             " LIMIT ?" % cols, (chat_user, number, context)).fetchall()
        after = src.execute("SELECT %s FROM messages WHERE chat_user=? AND id>? ORDER BY id"
                            " LIMIT ?" % cols, (chat_user, number, context)).fetchall()
    finally:
        src.close()
    rows = list(reversed(before)) + [row[1:]] + list(after)
    return {"thread": thread_of("c:" + chat_user), "anchor": number,
            "messages": [_message(_CHAT, *r) for r in rows]}


def _around_inbox(home, number, context):
    path = Path(home) / "data" / "inbox.db"
    if not path.exists():
        return None
    where = _inbox_where()
    src = _ro(path)
    try:
        cols = "id, sender, created_at, body"
        row = src.execute("SELECT thread_id, %s FROM inbox WHERE id=? AND %s" % (cols, where),
                          (number, *INBOX_SOURCES)).fetchone()
        if row is None:
            return None
        thread = row[0]
        before = src.execute("SELECT %s FROM inbox WHERE thread_id=? AND id<? AND %s"
                             " ORDER BY id DESC LIMIT ?" % (cols, where),
                             (thread, number, *INBOX_SOURCES, context)).fetchall()
        after = src.execute("SELECT %s FROM inbox WHERE thread_id=? AND id>? AND %s"
                            " ORDER BY id LIMIT ?" % (cols, where),
                            (thread, number, *INBOX_SOURCES, context)).fetchall()
    except sqlite3.OperationalError as err:
        if "no such table" in str(err) or "no such column" in str(err):
            return None
        raise
    finally:
        src.close()
    rows = list(reversed(before)) + [row[1:]] + list(after)
    return {"thread": thread, "anchor": "inbox:%d" % number,
            "messages": [_message(_INBOX, r[0], r[1], _iso(r[2]), r[3]) for r in rows]}


# ---------------------------------------------------------------- output

def _when(ts):
    return str(ts or "")[:16].replace("T", " ")


def format_hits(hits, scope=None):
    lines = []
    if scope:
        lines.append(scope)
    if not hits:
        lines.append("no matches in the chat history")
        return "\n".join(lines)
    for hit in hits:
        lines.append("%d. %s #%s %s %s%s" % (
            hit["rank"], hit["thread"], hit["id"], _when(hit["time"]),
            hit["sender"] or "-", " (archived)" if hit.get("archived") else ""))
        lines.append("   %s" % hit["snippet"])
    lines.append("read around a hit: around=<its id> (the CLI: --around <its id>)")
    return "\n".join(lines)


def format_around(out):
    lines = ["%s, around #%s:" % (out["thread"], out["anchor"])]
    for msg in out["messages"]:
        mark = ">" if msg["id"] == out["anchor"] else " "
        lines.append("%s #%s %s %s%s:" % (mark, msg["id"], _when(msg["time"]),
                                          msg["sender"] or "-",
                                          " (archived)" if msg.get("archived") else ""))
        for line in msg["text"].splitlines() or [""]:
            lines.append("    %s" % line)
    return "\n".join(lines)


def search_text(home, query, *, top=TOP_DEFAULT, audiences=(), root=None, as_json=False):
    import json
    hits, scope = search(home, query, top=top, audiences=audiences, root=root)
    if as_json:
        return json.dumps(hits)
    return format_hits(hits, scope)


def around_text(home, ref, *, context=AROUND_DEFAULT, audiences=(), root=None, as_json=False):
    import json
    out = around(home, ref, context=context, audiences=audiences, root=root)
    return json.dumps(out) if as_json else format_around(out)
