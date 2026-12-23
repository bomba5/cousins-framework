"""Search over a cousin's memory and notes: keyword always, semantic
when an embedding service is configured.

The keyword leg is SQLite FTS5 with BM25. The semantic leg embeds
files, in overlapping chunks, through an HTTP embedding service
declared in <root>/config/embedding.toml (url, model, timeout_s - the
endpoint accepts {"model", "prompt"} and returns {"embedding": [...]};
front any service with that contract). Results merge by
reciprocal-rank fusion, and every hit carries the semantic leg's
cosine as "similarity" (None when only the keyword leg found it): the
fused score is rank-based and cannot be compared against a cosine
threshold, so a caller that wants "relevant enough" reads similarity.

Recall is usage-weighted (cousin_lib.reinforce): every search records
the files it surfaced, and a file's fused score is multiplied by
(1 + bonus), a bounded, decaying nudge for what keeps being recalled.
Reinforcement is fail-open; it can never take a search down with it.

Collections: `memory` (<home>/memory), `notes` (<home>/notes) and
`harness`, the agent harness's own auto-memory directory for this
cousin, declared in <root>/config/harness.toml and included only when
that directory exists. The `chat` collection of the CLI and the memory
tool is not here: cousin_lib.chat_search keeps it, scoped by the live
turn's threads. Without a framework root there is no config/
and so no harness collection and no semantic leg.

The vector index (<home>/memory/embeddings.json) is incremental and
self-healing: every search re-embeds only new or changed chunks,
reuses the rest, drops what is gone, keeps a prior vector when the
service fails mid-pass (stale beats invisible), treats an empty index
over non-empty sources as stale, and is written atomically.

Within one process a search keeps what it read for the next one (the
runner looks memory up on every turn): the stored vectors with their
norms, each raw file parsed, each source read and chunked. Each piece
is keyed on the stat of the file it came from and read again when that
changes; what is written to disk is as before.

The degrade contract: soft-degrade is silent ONLY when nothing was
promised. No embedding config -> keyword, silently - the install
never claimed semantic search. Configured but unreachable or broken
-> keyword PLUS a notice on the result, never silently: a quietly
dead semantic leg leaves someone believing they have semantic recall
until the belief costs them a lookup.

Context comes from COUSIN_HOME and fails loud: a search that silently
reads nothing teaches its caller that memory is empty, which is worse
than an error.
"""
import collections
import fcntl
import gzip
import array
import hashlib
import heapq
import json
import math
import operator
import os
import random
import re
import sqlite3
import threading
import time
import tomllib
import urllib.request
import zlib
from pathlib import Path

from cousin_lib import reinforce
from cousin_lib.config import (FrameworkConfig, MissingConfigError,
                               expand_harness_path, harness_config)
from cousin_lib.sqlite_util import wal
from cousin_lib import jsonl

_EMBED_CAP_CHARS = 6000
_RRF_K = 60
_SNIPPET_CHARS = 160
# search() asks each leg for this many candidates, not just `top`: a
# hit ranked just past `top` in BOTH legs would out-score a
# single-leg hit once RRF sums the two, but only if fusion ever saw
# it. _fuse still cuts the fused result to `top`.
FUSION_DEPTH_MIN = 20
FUSION_DEPTH_FACTOR = 4
_DEFAULTS = {"chunk_chars": 2000, "chunk_overlap": 200}
_RECALL_DEFAULTS = {"min_chars": 24, "min_score": 0.45, "top": 3}
_TRASH_DIR = ".trash"
# A long refresh saves what it has every this many embedded chunks, so
# a pass that dies (a recall past its budget, a killed server) leaves
# its work behind instead of starting the next one from zero.
_CHECKPOINT_CHUNKS = 32


def _home():
    home = os.environ.get("COUSIN_HOME")
    if not home:
        raise MissingConfigError(
            "COUSIN_HOME is not set; refusing to search without a"
            " cousin context"
        )
    return Path(home)


def _root():
    """The framework root when one is declared, else None: without a
    root there is no config/ to read, and the module behaves as an
    install that promised nothing (keyword only, own files only).

    Declared means FrameworkConfig.resolve(): FRAMEWORK_ROOT, or else
    the root the cousin's own home names (<root>/cousins/<slug> with a
    <root>/config). Without the second, a shell that exported only
    COUSIN_HOME quietly lost the semantic leg the install configured
    (found by a clean-machine install test)."""
    try:
        return FrameworkConfig.resolve().root
    except MissingConfigError:
        return None


def _fts_path(home):
    return home / "memory" / "fts_index.db"


def _index_path(home):
    """The vector store: SQLite, one row per chunk, the vector a
    float32 blob.

    It was a single JSON object, read and parsed in full on every
    search. Measured on a real home: 31.6 MB and 1283 ms
    per query, against the 938 ms embedding call the index exists to
    serve, and growing with the memory. Same data, same access pattern
    (every vector is scored), but unpacking binary beats parsing text
    by an order of magnitude, and a row can be written without
    rewriting the file.
    """
    return home / "memory" / "vectors.db"


def _legacy_index_path(home):
    return home / "memory" / "embeddings.json"


def _pack(vector):
    return array.array("f", vector).tobytes()


def _unpack(blob):
    out = array.array("f")
    out.frombytes(blob)
    return out.tolist()


# ------------------------------------------------------- in-process cache
# The runner recalls on every turn, on worker threads of one long-lived
# process, and each lookup read the whole store again: every raw file
# parsed (four times a lookup) and chunked (twice), every stored vector
# unpacked (twice) and both norms worked out again for every pair.
# Measured on a real home of 6,191 chunks: 4.5 to 5.6 s a lookup against
# the runner's 4 s recall budget, and 48 of 77 turns went without
# recall. A home's reads are kept here and used again while the files
# they came from are unchanged: the same stat, taken BEFORE the read, so
# a write that lands during a read shows at the next lookup. Only memory
# changes: the files, the indexes and their format are what they were.
#
# One lock guards it all, for the runner's threads. What a lookup gets
# out of it is shared: nobody may change it. A runner serves one home;
# the cap keeps a process that searches many (the console, the loops)
# from holding every cousin's vectors.
_CACHE_HOMES = 2
_CACHE_LOCK = threading.RLock()
_CACHES = collections.OrderedDict()     # str(home): _HomeCache


class _HomeCache:
    """One home's cached reads, each replaced whole under _CACHE_LOCK."""

    __slots__ = ("raw_files", "raw", "texts", "chunks", "index")

    def __init__(self):
        self.raw_files = {}  # str(path): (sig, mtime, [(key, text, fingerprint)])
        self.raw = None      # (each raw file read with its sig, the rows)
        self.texts = {}      # str(path): (sig, collection, rel, text)
        self.chunks = None   # (each input of _chunks with its sig, its dict)
        self.index = None    # (store sig, or None once stale, _VectorIndex)


def _home_cache(home):
    """`home`'s cache, made on first use; past _CACHE_HOMES the least
    recently used home's goes. Call with _CACHE_LOCK held."""
    name = str(Path(home))
    cache = _CACHES.pop(name, None) or _HomeCache()
    _CACHES[name] = cache
    while len(_CACHES) > _CACHE_HOMES:
        _CACHES.popitem(last=False)
    return cache


def _file_stat(path):
    try:
        return os.stat(path)
    except OSError:
        return None


def _sig(st):
    """What makes a file the one read before: the same file, size and
    times (an os.stat result; None for no file)."""
    if st is None:
        return None
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns,
            st.st_ctime_ns)


# ---------------------------------------------------------------- sources

def _harness_dir(home, root):
    """The harness auto-memory directory for this cousin, when
    config/harness.toml names one and it exists."""
    if root is None:
        return None
    harness = harness_config(root)
    template = (harness or {}).get("auto_memory_dir")
    if not template:
        return None
    path = expand_harness_path(template, home)
    return path if path.is_dir() else None


def _sources(home, root=None):
    """(collection, path, relpath) for every indexable file. relpath is
    relative to the collection's base directory, so the index key
    "<collection>:<relpath>" stays valid when a home moves; index
    artifacts are excluded by suffix."""
    if root is None:
        root = _root()
    bases = [("memory", home / "memory"), ("notes", home / "notes")]
    harness = _harness_dir(home, root)
    if harness is not None:
        bases.append(("harness", harness))
    imported = _imported(home) if harness is not None else {}
    out = []
    for collection, base in bases:
        if base.is_dir():
            for path in sorted(base.rglob("*.md")):
                rel = path.relative_to(base)
                # The memory trash (cousin_lib.memory_trash) keeps
                # removed files for restore; removed is not recalled.
                if _TRASH_DIR in rel.parts:
                    continue
                if collection == "harness" and _imported_current(path, imported):
                    continue
                out.append((collection, path, rel.as_posix()))
    return out


def _imported(home):
    """{name: sha256 of the source copied} from memory_import's manifest;
    {} when nothing was imported."""
    from cousin_lib import memory_import
    return {name: (row or {}).get("source")
            for name, row in memory_import.load_manifest(home).items()
            if isinstance(row, dict)}


def _imported_current(path, imported):
    """True when a harness file's imported copy is current: one memory is
    one hit, found as the copy. A file changed since the import stays
    searchable here until it is imported again. Hashed only for the
    names the manifest holds."""
    if path.name not in imported:
        return False
    from cousin_lib import memory_import
    text = _read(path)
    return text is not None and memory_import.sha256(text) == imported[path.name]


# The raw store is JSONL, one entry per line, and it is where
# `cousin-memory decide` and `remember`, the flip's transcript miner,
# the jobs ledger and framework events all write. It was not indexed
# at all: `_sources` collects `*.md`, so an entry reached recall only
# through `distill`, which keeps one truncated line per topic and caps
# each file. Measured on a real home: 904 entries over
# 789 topics survived as 139 lines, so 82% of topics could not be
# found. Entries are indexed one per entry, not one per day file: a
# day file mixes unrelated topics, which is a bad unit for BM25 and a
# worse one for an embedding.
_RAW_FIELDS = ("topic", "content", "cite", "source", "truth_level")


def _raw_files(home):
    """The raw store's files, hot days first then the monthly
    archives raw_fold leaves behind."""
    base = Path(home) / "memory" / "raw"
    if not base.is_dir():
        return []
    return (sorted(base.glob("*.jsonl"))
            + sorted((base / "archive").glob("*.jsonl.gz")))


def _raw_entries(home):
    """(collection, key, body, mtime) per raw entry.

    `key` is the real file path with the entry's line appended, so
    every entry is a distinct hit (hits merge by path) while still
    naming the file it lives in. A line that is not JSON is skipped,
    never fatal: one bad write must not cost the entries around it.

    The same entry is indexed once however many files hold it:
    raw_fold keeps a month in both `<YYYY-MM>-digest.jsonl` and
    `archive/<YYYY-MM>.jsonl.gz` (measured on a real home: 149 of
    149 entries identical), and indexing both returns one memory as
    two hits. Files are walked hot-first, so the copy that survives is
    the readable one.

    A file is parsed again only when its stat changed (_raw_state).
    """
    with _CACHE_LOCK:
        return list(_raw_state(_home_cache(home), home)[1])


def _raw_state(cache, home):
    """(signature, rows) of the raw store: the rows _raw_entries returns
    and, as their signature, every file they were read from with its
    stat. Only a file whose stat changed since `cache` read it is parsed
    again, so a turn's new entry costs one day file, not the store. A
    file that cannot be read is skipped, as ever, and tried again next
    time. Call with _CACHE_LOCK held."""
    parsed = {}
    for path in _raw_files(home):
        st = _file_stat(path)
        if st is None:
            continue
        held = cache.raw_files.get(str(path))
        if held is not None and held[0] == _sig(st):
            parsed[str(path)] = held
            continue
        rows = _read_raw_file(path)
        if rows is not None:
            parsed[str(path)] = (_sig(st), st.st_mtime, rows)
    cache.raw_files = parsed
    signature = tuple((name, held[0]) for name, held in parsed.items())
    if cache.raw is None or cache.raw[0] != signature:
        out = []
        seen = set()
        for _s, mtime, rows in parsed.values():
            for key, text, fingerprint in rows:
                if fingerprint in seen:
                    continue
                seen.add(fingerprint)
                out.append(("raw", key, text, mtime))
        cache.raw = (signature, out)
    return cache.raw


def _read_raw_file(path):
    """[(key, text, fingerprint)] for each line of one raw file that
    holds an entry, or None when the file cannot be read."""
    try:
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", errors="replace") as fh:
            lines = fh.readlines()
    except (OSError, EOFError, zlib.error):
        return None
    rows = []
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        body = "\n".join(
            str(entry[f]) for f in _RAW_FIELDS if entry.get(f))
        if not body:
            continue
        when = str(entry.get("timestamp", ""))[:19]
        text = "%s\n%s" % (when, body) if when else body
        # Dedupe on the memory, not on its metadata: a digest twin
        # carries the same topic and content under a different
        # source, id, entry count and first/last timestamps.
        same = "%s\n%s" % (entry.get("topic", ""),
                           entry.get("content", ""))
        fingerprint = hashlib.sha256(
            same.encode("utf-8", "replace")).digest()
        rows.append(("%s#%d" % (path, number), text, fingerprint))
    return rows


def _read(path):
    try:
        return path.read_text(errors="replace")
    except OSError:
        return None


def _source_text(collection, path, rel):
    """The text both legs index for a source: the file's text, except that
    a memory_import copy (memory/imported/auto/*.md) is indexed as the
    original it was rendered from. The copy's provenance lines would
    otherwise shift every chunk window and re-embed every chunk, and a
    replay would measure that noise as a lost memory."""
    body = _read(path)
    if body is None or collection != "memory":
        return body
    from cousin_lib import memory_import
    if rel.startswith("/".join(memory_import.TARGET[1:]) + "/"):
        return memory_import.original_text(body)
    return body


# ------------------------------------------------------------ keyword leg

def build_index(home=None, root=None):
    """(Re)build the FTS index over the current sources. Returns the
    number of files indexed. `root` as in _sources: None discovers it,
    a path is used as given."""
    home = Path(home) if home else _home()
    db_path = _fts_path(home)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = wal(sqlite3.connect(db_path))
    try:
        conn.execute("DROP TABLE IF EXISTS memory_fts")
        conn.execute(
            "CREATE VIRTUAL TABLE memory_fts USING fts5("
            " collection, path, body)"
        )
        count = 0
        latest = 0.0
        for collection, path, rel in _sources(home, root):
            body = _source_text(collection, path, rel)
            if body is None:
                continue
            conn.execute(
                "INSERT INTO memory_fts (collection, path, body)"
                " VALUES (?, ?, ?)",
                (collection, str(path), body),
            )
            latest = max(latest, path.stat().st_mtime)
            count += 1
        for collection, key, body, mtime in _raw_entries(home):
            conn.execute(
                "INSERT INTO memory_fts (collection, path, body)"
                " VALUES (?, ?, ?)",
                (collection, key, body),
            )
            latest = max(latest, mtime)
            count += 1
        conn.execute("DROP TABLE IF EXISTS index_meta")
        conn.execute("CREATE TABLE index_meta (built_at REAL,"
                     " source_mtime REAL, files INTEGER)")
        conn.execute("INSERT INTO index_meta VALUES (?, ?, ?)",
                     (time.time(), latest, count))
        conn.commit()
        return count
    finally:
        conn.close()


def _index_stale(home, root=None):
    """The index is stale when any source is newer than the newest
    source at build time, or when the file counts differ (a deleted
    file also invalidates)."""
    db_path = _fts_path(home)
    if not db_path.exists():
        return True
    conn = wal(sqlite3.connect(db_path))
    try:
        row = conn.execute(
            "SELECT source_mtime, files FROM index_meta").fetchone()
    except sqlite3.OperationalError:
        return True
    finally:
        conn.close()
    if not row:
        return True
    built_mtime, built_files = row
    sources = _sources(home, root)
    raw = _raw_entries(home)
    if len(sources) + len(raw) != built_files:
        return True
    if any(p.stat().st_mtime > built_mtime for _, p, _r in sources):
        return True
    return any(m > built_mtime for _c, _k, _b, m in raw)


def index_stale(home, root=None):
    """Either index behind its sources: the keyword index by its own
    rule, the vector index when a source is newer than the store, when
    a chunk has no vector in it for its current text, or when it is
    missing (all only while an embedding service is configured)."""
    home = Path(home)
    if _index_stale(home, root):
        return True
    config = _embedding_config(root)
    if config in (None, "broken"):
        return False
    try:
        built = _index_path(home).stat().st_mtime
    except OSError:
        return True
    return any(p.stat().st_mtime > built for _, p, _r in _sources(home, root)) \
        or _unembedded(home, config, root)


def _unembedded(home, config, root=None):
    """Some chunk has no vector for its current text: a search embedded up
    to its budget, the service was down, or another pass held the lock. A
    recall embeds nothing, so only the daemon's next look finds it."""
    try:
        conn = sqlite3.connect(_index_path(home))
        try:
            held = dict(conn.execute(
                "SELECT key, text_hash FROM vectors WHERE vector IS NOT NULL"))
        finally:
            conn.close()
    except sqlite3.Error:
        return True                    # no store a lookup can read: rebuild it
    return any(held.get(key) != _text_hash(text)
               for key, (_c, _p, text) in _chunks(home, config, root).items())


def refresh_if_stale(home, root=None):
    """Bring both indexes level with the sources, embedding only what
    changed; the unattended counterpart of the refresh a search does.
    Returns what it did, or None when both were fresh. Never waits on a
    pass another process holds: that pass is doing this work already.
    Stops when the service is down: the next look tries again."""
    home = Path(home)
    if not index_stale(home, root):
        return None
    report = {"files": None, "embedded": 0, "failed": 0, "busy": False}
    if _index_stale(home, root):
        report["files"] = build_index(home, root)
    config = _embedding_config(root)
    if config not in (None, "broken"):
        out = ensure_index(home, config, root=root, wait=False, stop_when_down=True)
        report.update(embedded=out["embedded"], failed=out["failed"],
                      busy=out["busy"])
    return report


def _sanitize(query, max_tokens=32):
    """Make a natural-language query safe for FTS5 MATCH. FTS5 treats
    -, /, ', ( as query syntax; a raw cousin question used to error,
    and the keyword leg swallowed it silently - a search that never
    errors and never matches is the worst version. Reduce to quoted
    alphanumeric tokens OR-joined."""
    tokens = re.findall(r"[A-Za-z0-9_]+", query)[:max_tokens]
    if not tokens:
        return ""
    return " OR ".join('"%s"' % t for t in tokens)


def _keyword_search(query, home, top, collection=None, root=None, catch_up=True):
    if not _fts_path(home).exists() or catch_up and _index_stale(home, root):
        build_index(home, root)
    match = _sanitize(query)
    if not match:
        return []
    sql = ("SELECT collection, path, bm25(memory_fts) AS score,"
           " snippet(memory_fts, 2, '[', ']', '...', 12)"
           " FROM memory_fts WHERE memory_fts MATCH ?")
    params = [match]
    if collection:
        sql += " AND collection = ?"
        params.append(collection)
    sql += " ORDER BY score LIMIT ?"
    params.append(top)
    conn = wal(sqlite3.connect(_fts_path(home)))
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()
    return [
        {"collection": c, "path": p, "score": s, "snippet": snip,
         "chunk": 0, "similarity": None}
        for c, p, s, snip in rows
    ]


# ----------------------------------------------------------- semantic leg

def _embedding_config(root=None):
    """The semantic leg's declaration: <root>/config/embedding.toml
    with url, model, timeout_s and the optional chunk_chars,
    chunk_overlap and [recall] keys (defaults filled in). None when
    absent (nothing promised); the string 'broken' when present but
    unparsable (promised and not delivered - the caller must notice,
    not shrug)."""
    if root is None:
        root = _root()
    if root is None:
        return None
    path = Path(root) / "config" / "embedding.toml"
    if not path.exists():
        return None
    try:
        config = tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return "broken"
    if not config.get("url"):
        return "broken"
    for key, default in _DEFAULTS.items():
        config.setdefault(key, default)
    recall = dict(_RECALL_DEFAULTS)
    recall.update(config.get("recall") or {})
    config["recall"] = recall
    return config


def _embed(text, config):
    body = {
        "model": config.get("model", ""),
        "prompt": text[:_EMBED_CAP_CHARS],
    }
    # [options] passes through to the service as is: for Ollama,
    # num_thread caps the cores one embedding takes (it uses them all
    # by default, which on a CPU-only host is the whole machine).
    if config.get("options"):
        body["options"] = dict(config["options"])
    payload = json.dumps(body).encode()
    request = urllib.request.Request(
        config["url"], data=payload,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(
            request, timeout=config.get("timeout_s", 10)) as response:
        return json.loads(response.read())["embedding"]


def _norm(vector):
    return math.sqrt(sum(map(operator.mul, vector, vector)))


def _cosine_normed(a, norm_a, b, norm_b):
    """_cosine with each vector's norm given (_norm), so scoring one
    query against every stored vector works each norm out once, not
    once per pair. The same arithmetic to the last bit: map makes the
    products zip did and sum() adds them in the same order.
    math.sumprod adds in extended precision, so it can differ in the
    last bit, and it measured 2.7 times slower than this on the Xeon the
    runner was timed on."""
    dot = sum(map(operator.mul, a, b))
    norm = norm_a * norm_b
    return dot / norm if norm else 0.0


def _cosine(a, b):
    return _cosine_normed(a, _norm(a), b, _norm(b))


def _chunk_text(body, *, size=2000, overlap=200):
    """Split a body into overlapping chunks of `size` chars. Overlap keeps
    a sentence that straddles a boundary findable in one piece. A short
    body is one chunk; an empty body is none; the step is always
    positive so a careless overlap cannot stall.

    A tail that would be mostly overlap (fewer new chars than the
    overlap) joins the chunk before it instead, so the last chunk
    runs up to size + overlap - 1 chars: such fragments carried little
    text of their own and ranked erratically."""
    if not body:
        return []
    if len(body) <= size:
        return [body]
    step = max(1, size - overlap)
    shared = size - step            # what two neighbours actually share
    chunks = []
    start = 0
    while True:
        end = start + size
        if end >= len(body) or len(body) - end < shared:
            chunks.append(body[start:])
            return chunks
        chunks.append(body[start:end])
        start += step


def _text_hash(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def _chunks(home, config, root=None):
    """Every embeddable chunk as {key: (collection, path, text)} with
    key "<collection>:<relpath>#<chunk>".

    Built again only when an input changed: the chunk sizes, the list
    of sources, a source's stat or the raw store's (_raw_state); and a
    source whose stat is unchanged is not read again. The dict is a
    copy, its values are shared."""
    size = int(config.get("chunk_chars", _DEFAULTS["chunk_chars"]))
    overlap = int(config.get("chunk_overlap", _DEFAULTS["chunk_overlap"]))
    listed = _sources(home, root)
    with _CACHE_LOCK:
        cache = _home_cache(home)
        raw_signature, raw = _raw_state(cache, home)
        sources = [(collection, path, rel, _sig(_file_stat(path)))
                   for collection, path, rel in listed]
        signature = (size, overlap, raw_signature,
                     tuple((c, str(p), r, s) for c, p, r, s in sources))
        if cache.chunks is not None and cache.chunks[0] == signature:
            return dict(cache.chunks[1])
        out = {}
        texts = {}
        for collection, path, rel, sig in sources:
            held = cache.texts.get(str(path))
            if sig is not None and held is not None \
                    and held[:3] == (sig, collection, rel):
                body = held[3]
            else:
                body = _source_text(collection, path, rel)
            if body is None:
                continue
            if sig is not None:
                texts[str(path)] = (sig, collection, rel, body)
            for i, text in enumerate(_chunk_text(body, size=size,
                                                 overlap=overlap)):
                out["%s:%s#%d" % (collection, rel, i)] = (collection, path,
                                                           text)
        cache.texts = texts
        for collection, key, body, _mtime in raw:
            # An entry is its own chunk when it fits, which is the usual
            # case (median 881 chars against a 2000-char window); a long
            # one still splits rather than being truncated.
            for i, text in enumerate(_chunk_text(body, size=size,
                                                 overlap=overlap)):
                out["%s:%s#%d" % (collection, key, i)] = (collection,
                                                          Path(key), text)
        cache.chunks = (signature, out)
        return dict(out)


def _migrate_legacy_index(home):
    """Import a JSON index written before the store was SQLite, then
    remove it, so the migration happens once and nothing reads two
    stores. A JSON file that will not parse is left where it is: it is
    evidence, and the caller rebuilds from the sources anyway."""
    legacy = _legacy_index_path(home)
    try:
        data = json.loads(legacy.read_text())
    except OSError:
        return None
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    _write_index_atomic(home, data)
    legacy.unlink(missing_ok=True)
    return _load_index(home)


def _load_index(home):
    """Every stored chunk as {key: {mtime, text_hash, vector}}, or None
    when there is no readable store. A vector that was never embedded
    (the embed failed and there was no prior one) comes back without a
    `vector` key, which is how the next pass tells known-but-unembedded
    from new."""
    path = _index_path(home)
    if not path.exists():
        return _migrate_legacy_index(home)
    rows = _index_rows(path)
    if rows is None:
        return None
    out = {}
    for key, mtime, text_hash, blob in rows:
        entry = {"mtime": mtime, "text_hash": text_hash}
        if blob:
            entry["vector"] = _unpack(blob)
        out[key] = entry
    return out


def _index_rows(path):
    """Every row of the store at `path` as (key, mtime, text_hash,
    vector blob), or None when it cannot be read."""
    try:
        conn = sqlite3.connect(path)
        try:
            return conn.execute(
                "SELECT key, mtime, text_hash, vector FROM vectors"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return None


class _VectorIndex:
    """The store as the semantic leg reads it. `entries` as _load_index
    gives them, except that each vector is a float32 array: the store's
    own bytes, so the same numbers _unpack gives, in a quarter of a
    list's memory. `norms`: a vector's norm by key, worked out the first
    time a lookup scores it; `signs`: its _signs, likewise. Shared between
    threads: entries never change once built, and norms and signs only
    gain keys, under _CACHE_LOCK."""

    __slots__ = ("entries", "norms", "signs")

    def __init__(self, entries, norms=None, signs=None):
        self.entries = entries
        self.norms = {} if norms is None else norms
        self.signs = {} if signs is None else signs


def _index_from_rows(rows, previous=None):
    """A _VectorIndex of `rows`. A row whose vector bytes `previous`
    holds already keeps that vector and its norm, so a store rewritten
    for one new chunk is unpacked for one row, not every row."""
    held = previous.entries if previous is not None else {}
    held_norms = previous.norms if previous is not None else {}
    held_signs = previous.signs if previous is not None else {}
    entries = {}
    norms = {}
    signs = {}
    for key, mtime, text_hash, blob in rows:
        entry = {"mtime": mtime, "text_hash": text_hash}
        if blob:
            prior = (held.get(key) or {}).get("vector")
            if isinstance(prior, array.array) and prior.tobytes() == blob:
                entry["vector"] = prior
                if key in held_norms:
                    norms[key] = held_norms[key]
                if key in held_signs:
                    signs[key] = held_signs[key]
            else:
                entry["vector"] = array.array("f")
                entry["vector"].frombytes(blob)
        entries[key] = entry
    return _VectorIndex(entries, norms, signs)


def _index_sig(path):
    """The store's stat and its WAL's, or None when there is no store. In
    WAL mode a commit lands in <store>-wal and reaches the store itself
    at a checkpoint, so the store's own stat would miss it."""
    st = _file_stat(path)
    if st is None:
        return None
    return _sig(st), _sig(_file_stat(str(path) + "-wal"))


def _cached_index(home):
    """The store as a _VectorIndex, read from the disk again only when
    the store or its WAL changed since this process read it, or after
    this process wrote it (_forget_index); None when there is no
    readable store, as _load_index. A reread unpacks only the rows whose
    bytes changed."""
    home = Path(home)
    path = _index_path(home)
    with _CACHE_LOCK:
        cache = _home_cache(home)
        sig = _index_sig(path)
        if sig is not None:
            held_sig, held = cache.index or (None, None)
            if held is not None and held_sig == sig:
                return held
            rows = _index_rows(path)
            if rows is None:
                cache.index = None
                return None
            loaded = _index_from_rows(rows, held)
            cache.index = (sig, loaded)
            return loaded
        cache.index = None
    # No store: _load_index migrates a legacy JSON one or says there is
    # none. Once in a home's life, so not cached, and outside the lock:
    # the migration writes.
    loaded = _load_index(home)
    return None if loaded is None else _VectorIndex(loaded)


def _index_norms(index, keys):
    """index.norms, holding the norm of each of `keys` (keys of `index`
    with a vector): only the ones not there yet are worked out."""
    with _CACHE_LOCK:
        for key in keys:
            if key not in index.norms:
                index.norms[key] = _norm(index.entries[key]["vector"])
        return index.norms


def _signs(vector):
    """One bit per number of `vector`, set when it is negative: the top
    bit of each float32's last byte. Two vectors that point the same way
    differ in few bits, and an int compares them all at once."""
    return int(array.array("f", vector).tobytes()[3::4].translate(_SIGN), 2)


def _nearest(query_vector, index, rows, count):
    """The `count` of `rows` (each with its key first) whose vectors agree
    with the query's in the most signs."""
    query = _signs(query_vector)
    with _CACHE_LOCK:
        for row in rows:
            if row[0] not in index.signs:
                index.signs[row[0]] = _signs(row[-1])
        away = [(query ^ index.signs[row[0]]).bit_count() for row in rows]
    return [rows[i] for i in heapq.nsmallest(count, range(len(rows)), key=away.__getitem__)]


def _forget_index(home):
    """Mark `home`'s cached store stale: this process wrote it. The next
    read goes to the disk even when the write left every stat as it
    was, and still keeps the vectors whose bytes did not change."""
    with _CACHE_LOCK:
        cache = _CACHES.get(str(Path(home)))
        if cache is not None and cache.index is not None:
            cache.index = (None, cache.index[1])


_VECTORS_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS vectors ("
    " key TEXT PRIMARY KEY, mtime REAL, text_hash TEXT, vector BLOB)"
)


def _write_index_atomic(home, index):
    """Replace the store's contents with `index`, in one transaction:
    a reader never sees a half-written index and a crash mid-write
    leaves the previous contents intact. Keys absent from `index` are
    gone, which is what the JSON write did by rewriting the file. This
    process's cached copy is marked stale however the write ends."""
    try:
        _write_index(home, index)
    finally:
        _forget_index(home)


def _write_index(home, index):
    path = _index_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = wal(sqlite3.connect(path))
        conn.execute(_VECTORS_SCHEMA)
    except sqlite3.DatabaseError:
        # Not a database, or one too damaged to open: the index is a
        # cache of what the sources say, so replace it rather than
        # refuse. Nothing is lost that a refresh cannot recompute.
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - never fail on the way out
            pass
        path.unlink(missing_ok=True)
        conn = wal(sqlite3.connect(path))
    try:
        with conn:
            conn.execute(_VECTORS_SCHEMA)
            conn.execute("DELETE FROM vectors WHERE key NOT IN (%s)"
                         % ",".join("?" * len(index)) if index
                         else "DELETE FROM vectors", tuple(index))
            conn.executemany(
                "INSERT OR REPLACE INTO vectors"
                " (key, mtime, text_hash, vector) VALUES (?, ?, ?, ?)",
                [(key, entry.get("mtime"), entry.get("text_hash"),
                  _pack(entry["vector"]) if entry.get("vector") else None)
                 for key, entry in index.items()])
    finally:
        conn.close()


def _lock_path(home):
    return Path(home) / "memory" / ".embeddings.lock"


# A foreground pass (a search) embeds at most this many chunks and
# leaves the rest to the loops daemon. A search must never pay for a
# whole backfill: with the raw store indexed a cousin has thousands of
# chunks, and a first query against an unembedded store can sit
# over three minutes with the embedding service pinned.
FOREGROUND_BUDGET = 24
# A recall scores this many chunks, the nearest by _signs. Every one of
# 11,000 took 1 s on a quiet host and 3 s on a busy one. For 75 real
# messages over four homes, 300 gave the same first three as all of them.
RECALL_SCORED = 1000
_SIGN = bytes(48 + (byte >> 7) for byte in range(256))      # a byte's top bit as "0" or "1"


def ensure_index(home, config, *, force=False, root=None, wait=True,
                 budget=None, stop_when_down=False):
    """Bring <home>/memory/embeddings.json up to date, embedding only
    what changed, and report what the pass did:

      {"embedded": chunks embedded this pass,
       "reused": chunks whose stored vector was kept,
       "dropped": stored keys whose chunk no longer exists,
       "failed": chunks the service could not embed,
       "stale_reason": why any work was needed, or None,
       "busy": True when another pass held the index and this one
               did nothing (only with wait=False),
       "incomplete": True when the pass stopped at its budget, or at a
               service that is down (stop_when_down), with work left,
               so a caller knows the index is still behind,
       "ranked": current chunks the store holds a vector for whose
               stored text_hash still matches, i.e. what the semantic
               leg ranks on current text; a carried-over or failed
               chunk keeps its old vector and does NOT count
               (None when busy),
       "total": current chunks in the corpus (None when busy)}

    One pass per home at a time, under an flock on
    memory/.embeddings.lock: concurrent searches each re-embedding the
    same chunks is a thundering herd on the embedding service (one
    recall thread per operator message, 19 at once, put the service at
    18 s a request and every recall past its budget). With
    wait=False a held lock returns at once with busy=True and the
    caller searches the index as it stands; wait=True queues behind it.

    A chunk is unchanged when its text hash matches the stored one; an
    mtime bump alone is not a change. A failed embed keeps the prior
    vector when there is one (stale beats invisible) and stores nothing
    otherwise, so a dead service never poisons the index with empty
    vectors. The file is rewritten only when something changed, and
    every _CHECKPOINT_CHUNKS embeddings along the way. stop_when_down:
    after a failed embed one word is tried, and when that fails too the
    pass ends, instead of waiting timeout_s for every chunk."""
    home = Path(home)
    lock_path = _lock_path(home)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX
                        | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            return {"embedded": 0, "reused": 0, "dropped": 0,
                    "failed": 0, "stale_reason": None, "busy": True,
                    "incomplete": True, "ranked": None, "total": None}
        try:
            return _refresh_index(home, config, force=force, root=root,
                                  budget=budget, stop_when_down=stop_when_down)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _answers(config):
    try:
        _embed("ok", config)
        return True
    except Exception:  # noqa: BLE001 - whatever is wrong, it does not embed
        return False


def _refresh_index(home, config, *, force, root, budget=None, stop_when_down=False):
    chunks = _chunks(home, config, root)
    # The cached store: what _load_index would read, shared, so `old`
    # and its entries are only ever read here.
    old = None if force else _cached_index(home)
    old = None if old is None else old.entries
    missing = old is None
    if force:
        reason = "forced"
    elif missing:
        reason = "no index"
    elif not old and chunks:
        reason = "empty index over %d source chunk(s)" % len(chunks)
    else:
        reason = None
    old = old or {}

    index = {}
    digests = {}
    embedded = reused = failed = 0
    fresh = 0
    incomplete = down = False
    todo = list(chunks.items())
    if stop_when_down:
        # a chunk that takes the service down ends the pass: in one fixed
        # order it would keep everything after it out for good
        random.shuffle(todo)
    for key, (_collection, path, text) in todo:
        if down or budget is not None and embedded >= budget:
            # Out of budget, or no service: carry every key not reached, so
            # a bounded pass adds what it paid for and never drops the rest.
            incomplete = True
            for rest, entry in old.items():
                index.setdefault(rest, entry)
            break
        digest = digests[key] = _text_hash(text)
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        prev = old.get(key)
        if (prev and prev.get("vector")
                and prev.get("text_hash") == digest):
            reused += 1
            index[key] = {"mtime": mtime, "vector": prev["vector"],
                          "text_hash": digest}
            continue
        fresh += 1
        try:
            vector = _embed(text, config)
            if not vector:
                raise ValueError("no vector in the answer")
        except Exception:
            failed += 1
            if prev and prev.get("vector"):
                index[key] = prev
            down = stop_when_down and not _answers(config)
            continue
        embedded += 1
        index[key] = {"mtime": mtime, "vector": vector,
                      "text_hash": digest}
        if embedded % _CHECKPOINT_CHUNKS == 0:
            # Everything embedded so far, and the prior entry for every
            # key not reached yet: a pass that dies here loses nothing
            # it already paid for.
            partial = dict(old)
            partial.update(index)
            _write_index_atomic(home, partial)
    dropped = 0 if incomplete else len(set(old) - set(chunks))
    if reason is None and (fresh or dropped):
        reason = "%d new or changed chunk(s), %d gone" % (fresh, dropped)
    if missing or embedded or dropped or index != old:
        _write_index_atomic(home, index)       # not for a chunk that only failed again
    # What the semantic leg can rank against ON CURRENT TEXT. A vector
    # alone is not enough: the budget break carries old entries over
    # untouched, and a failed embed keeps the prior vector, so a chunk
    # whose text changed still holds a vector for text that is gone.
    # Counting those would report 30 of 30 while 6 were stale. Same
    # predicate `reused` uses above.
    ranked = sum(1 for key, (_c, _p, text) in chunks.items()
                 if (index.get(key) or {}).get("vector")
                 and (index.get(key) or {}).get("text_hash")
                 == (digests.get(key) or _text_hash(text)))
    return {"embedded": embedded, "reused": reused, "dropped": dropped,
            "failed": failed, "stale_reason": reason, "busy": False,
            "incomplete": incomplete, "ranked": ranked,
            "total": len(chunks)}


def _first_line(text):
    for line in text.strip().splitlines():
        line = line.strip()
        if line:
            return line[:_SNIPPET_CHARS]
    return ""


def _semantic_search(query, home, top, config, collection=None, root=None,
                     catch_up=True):
    """Embed the query, bring the index up to date, cosine-rank every
    chunk and keep the best chunk per file. The query is embedded
    FIRST: a dead service fails once here instead of once per file,
    and the failure raises to the caller, which degrades WITH a
    notice - the contract forbids this leg dying quietly. Returns
    (hits, failed) where failed counts chunks the pass could not
    embed. The vectors, their norms and the chunks come from this
    process's cache (_cached_index, _chunks): a lookup over an unchanged
    memory reads neither the store nor a raw file again, and scores
    each chunk with one dot product. catch_up=False, a recall: the index
    is ranked as it stands, and of a large one only the RECALL_SCORED
    chunks nearest by _signs are scored."""
    query_vector = _embed(query, config)
    report = ensure_index(home, config, wait=False, root=root,
                          budget=FOREGROUND_BUDGET) if catch_up else {"failed": 0}
    index = _cached_index(home) or _VectorIndex({})
    chunks = _chunks(home, config, root)
    scored = []
    for key, (coll, path, text) in chunks.items():
        if collection and coll != collection:
            continue
        entry = index.entries.get(key)
        if not entry or not entry.get("vector"):
            continue
        scored.append((key, coll, path, text, entry["vector"]))
    if not catch_up and len(scored) > RECALL_SCORED:
        scored = _nearest(query_vector, index, scored, RECALL_SCORED)
    norms = _index_norms(index, [row[0] for row in scored])
    query_norm = _norm(query_vector)
    best = {}
    for key, coll, path, text, vector in scored:
        score = _cosine_normed(query_vector, query_norm, vector, norms[key])
        chunk = int(key.rsplit("#", 1)[1])
        current = best.get(str(path))
        if current is None or score > current["score"]:
            best[str(path)] = {
                "path": str(path), "collection": coll, "score": score,
                "snippet": _first_line(text), "chunk": chunk,
                "similarity": score,
            }
    hits = sorted(best.values(), key=lambda h: h["score"], reverse=True)
    return hits[:top], report


# ----------------------------------------------------------------- fusion

def _fuse(keyword_hits, semantic_hits, top, bonuses=None):
    """Reciprocal-rank fusion by path: order-based, so the two legs'
    incomparable score scales never fight each other. The keyword
    snippet (with its match markers) wins when both legs found the
    file; the chunk and the similarity come from the semantic leg,
    which knows them. bonuses is {path: usage bonus}; each fused
    score is multiplied by (1 + bonus) before ranking, so a file that
    keeps being recalled is nudged up, never carried past a better
    match (the cap is reinforce.MAX_BONUS). A keyword-only search is
    a fusion with an empty semantic leg: one score scale everywhere,
    higher is better."""
    scores = {}
    byname = {}
    chunk_of = {}
    similarity_of = {}
    for hits in (keyword_hits, semantic_hits):
        for rank, hit in enumerate(hits):
            scores[hit["path"]] = scores.get(hit["path"], 0.0) \
                + 1.0 / (_RRF_K + rank)
            byname.setdefault(hit["path"], hit)
    for hit in semantic_hits:
        chunk_of[hit["path"]] = hit["chunk"]
        similarity_of[hit["path"]] = hit.get("similarity")
    for path, bonus in (bonuses or {}).items():
        if path in scores:
            scores[path] *= 1.0 + bonus
    ranked = sorted(scores, key=scores.get, reverse=True)[:top]
    out = []
    for path in ranked:
        hit = dict(byname[path])
        hit["score"] = scores[path]
        hit["chunk"] = chunk_of.get(path, hit.get("chunk", 0))
        hit["similarity"] = similarity_of.get(path, hit.get("similarity"))
        out.append(hit)
    return out


# The collections a cousin writes ON PURPOSE as durable topic files,
# best first. Raw entries are short and dense, so BM25's length
# normalisation ranks them above a long curated file that mentions the
# term once: measured on a real home, indexing the raw store took curated
# files from 13 of 45 top-three slots to 2. One slot is reserved so the
# summary a cousin wrote cannot be crowded out of its own search.
_CURATED = ("memory", "harness")


def _curated_floor(ranked, top, query, home, root=None, catch_up=True):
    """Keep one curated hit in the result when the ranking would drop
    every one of them.

    The curated hit is FETCHED, not hoped for: widening the pool does
    not reach it, because a flood of short entries can fill any pool
    (measured: a long topic file that names the term once ranked below
    ten entries that are almost entirely the term). One extra keyword
    query per collection, and only when the floor actually applies.

    The reserved slot is the LAST, so the best match is never
    displaced, and nothing is reserved when there is only one slot or
    when no curated file matches at all.
    """
    if top < 2 or any(h["collection"] in _CURATED for h in ranked):
        return ranked
    have = {h["path"] for h in ranked}
    for collection in _CURATED:
        for hit in _keyword_search(query, home, 1, collection, root, catch_up):
            if hit["path"] not in have:
                return ranked[:top - 1] + [hit]
    return ranked


def _bonuses(home, *legs):
    """{path: usage bonus} for every path any leg surfaced. Fail-open:
    a broken reinforcement store means no bonus, never no search."""
    out = {}
    for hits in legs:
        for hit in hits:
            if hit["path"] in out:
                continue
            try:
                out[hit["path"]] = reinforce.bonus(home, hit["path"])
            except Exception:
                out[hit["path"]] = 0.0
    return out


def _record(home, query, hits):
    """Record what this search surfaced. Fail-open, same reason."""
    if not hits:
        return
    try:
        reinforce.record(home, [hit["path"] for hit in hits], query=query)
    except Exception:
        pass


def search(query, *, top=5, home=None, collection=None, root=None, record=True,
           catch_up=True):
    """Ranked hits plus the degrade notice: (hits, notice). Each hit is
    {"path", "collection", "score", "snippet", "chunk", "similarity"}.
    collection limits both legs to one of memory, notes, harness.
    notice is None whenever the result honors everything the install's
    configuration promised, and a human-readable explanation whenever
    the semantic leg was promised and could not fully serve. Every
    return that carries hits applies the usage bonus and records the
    surfaced paths, the keyword-only ones included, unless record=False
    (a recall or a replay is not a search the cousin made, and must not
    reinforce what it measures). catch_up=False searches both indexes as
    they stand, and embeds nothing but the query: a recall has seconds,
    and the loops daemon keeps the indexes level. `root`: None
    discovers the framework root (the CLI, the tmux lane); a path is
    used as given and the environment is never read (the runner).
    The chat history is not one of these collections: it is searched by
    cousin_lib.chat_search, which takes the live turn's threads, and a
    call naming `chat` here is refused rather than searched unscoped."""
    if collection == "chat":
        raise ValueError("the chat collection is searched by chat_search.search,"
                         " with the live turn's threads")
    home = Path(home) if home else _home()
    if collection in (None, "raw"):
        from cousin_lib import memory
        memory.try_backfill(home)   # decisions only the old log holds reach raw first
    depth = max(FUSION_DEPTH_MIN, FUSION_DEPTH_FACTOR * top)
    keyword_hits = _keyword_search(query, home, depth, collection, root, catch_up)
    config = _embedding_config(root)
    semantic_hits = []
    notice = None
    if config == "broken":
        notice = ("embedding config exists but is unusable; keyword-only"
                  " results (fix or remove config/embedding.toml)")
    elif config is not None:
        try:
            semantic_hits, report = _semantic_search(
                query, home, depth, config, collection, root, catch_up)
        except Exception as err:
            notice = ("embedding service unreachable (%s); keyword-only"
                      " results" % err)
        else:
            failed = report["failed"]
            if report.get("busy"):
                notice = ("another search is refreshing the index; ranked"
                          " by meaning against the index as it stands")
            elif report.get("incomplete"):
                # A bounded foreground pass leaves the rest to the
                # daemon. Without this the hits come back looking like
                # a complete result over the whole corpus.
                notice = ("the index is still catching up; %s of %s"
                          " chunk(s) ranked by meaning on current text,"
                          " the rest keyword-only or ranked on text that"
                          " has since changed, until the refresh"
                          " finishes"
                          % (report.get("ranked"), report.get("total")))
                if failed:
                    notice += (" (embedding service also failed for %d"
                               " chunk(s))" % failed)
            elif failed:
                notice = ("embedding service failed for %d chunk(s);"
                          " prior vectors kept where available, new"
                          " text unranked by meaning" % failed)
    # An explicit collection filter is never overridden: the caller
    # asked for one collection and gets one.
    # Bonuses are computed from each leg's first `top` entries only
    # (what a leg reaches without the fusion depth): the depth-widened
    # lists feed _fuse's rank sums so a hit strong in both legs can
    # still be found, but a bonus must never let a path a leg ranks
    # below `top` (a low keyword-only or semantic-only rank) outrank
    # a path that was already within `top` on its own merit -
    # that would carry it past a better match, which _fuse's contract
    # forbids.
    hits = _fuse(keyword_hits, semantic_hits, top,
                 _bonuses(home, keyword_hits[:top], semantic_hits[:top]))
    if collection is None:
        hits = _curated_floor(hits, top, query, home, root, catch_up)
    if record:
        _record(home, query, hits)
    return hits, notice


def format_results(hits):
    if not hits:
        return "no matches"
    lines = []
    for i, hit in enumerate(hits, 1):
        lines.append("%d. [%.3f] [%s] %s" % (i, hit["score"],
                                              hit["collection"], hit["path"]))
        lines.append("   %s" % hit["snippet"].replace("\n", " "))
    return "\n".join(lines)


def print_results(hits):
    print(format_results(hits))


# ------------------------------------------------------- proactive recall
# The gates and the line the runner's UserPromptSubmit hook adds
# (runner/hooks.py default_recall).

RECALL_PREFIX = "[fw-recall] possibly relevant from your memory: "
RECALL_SUFFIX = " - cousin-memory search for details; ignore if not."
# the same pointer for a lane whose cousin reaches memory through the
# memory tool, not the CLI (the runner's hooks)
RECALL_SUFFIX_TOOL = " - the memory tool's search has the details; ignore if not."


def recall_thresholds(root=None):
    """The [recall] table of config/embedding.toml, defaults when the
    seam is absent or unusable. Returns (thresholds, configured):
    configured says whether a semantic leg was promised, which decides
    how a hit qualifies."""
    config = _embedding_config(root)
    if isinstance(config, dict):
        return config["recall"], True
    return dict(_RECALL_DEFAULTS), config is not None


def _hit_title(path):
    """The file's first markdown heading, else its stem."""
    try:
        for line in path.read_text(errors="replace").splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                title = stripped.lstrip("#").strip()
                if title:
                    return title
    except OSError:
        pass
    return path.stem


def raw_entry(key):
    """The raw entry a `raw` hit names ("<file>#<line>", the key
    _raw_entries gives it), or None when the line is gone or unreadable."""
    path, _, number = str(key).rpartition("#")
    try:
        wanted = int(number)
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt", errors="replace") as fh:
            for n, line in enumerate(fh, 1):
                if n == wanted:
                    entry = json.loads(line)
                    return entry if isinstance(entry, dict) else None
    except (OSError, ValueError, EOFError, zlib.error):
        return None
    return None


def _hit_name(hit, entry=None):
    """What a recall line calls a hit: a raw entry by its topic (its
    file stem is only a date), a file by its first heading. `entry`: the
    raw entry when the caller has already read it."""
    if hit.get("collection") == "raw":
        entry = entry or raw_entry(hit["path"]) or {}
        topic = str(entry.get("topic") or "").strip()
        if topic:
            from cousin_lib.memory import qualifiers
            held = qualifiers(entry)
            return "%s [%s]" % (topic, held) if held else topic
    return _hit_title(Path(hit["path"]))


def _hit_relpath(home, hit, root=None):
    """<relpath> inside the hit's collection: memory/ and notes/ live
    under the home; the harness collection is wherever config/harness.toml
    put it. A path outside every known base falls back to its name."""
    path = Path(hit["path"])
    collection = hit.get("collection") or ""
    bases = [home / collection] if collection in ("memory", "notes") else []
    if collection == "harness":
        try:
            base_root = root if root is not None else FrameworkConfig.resolve().root
            template = (harness_config(base_root) or {}).get("auto_memory_dir")
            if template:
                bases.append(expand_harness_path(template, home))
        except MissingConfigError:
            pass
    for base in bases:
        try:
            return path.relative_to(base).as_posix()
        except ValueError:
            continue
    return path.name


def recall_entries(home, text, *, config=None, root=None):
    """recall_hits' entries alone."""
    return recall_hits(home, text, config=config, root=root)[0]


def recall_hits(home, text, *, config=None, root=None):
    """(entries, items) for proactive recall: `entries` the hits that
    qualify, each rendered as 'Title (collection:relpath)'; `items` the
    same hits for a reader (recall_item). Both [] when a gate says no.
    The gates:
    `[memory] proactive_recall` (config, the cousin's CousinConfig,
    loaded from `home` when not given), `[recall] min_chars` and `top`,
    and how a hit qualifies: with the embedding seam configured by its
    semantic similarity against `[recall] min_score`; without it nothing
    qualifies unless the cousin opted in with `[memory]
    recall_keyword_only = true`, in which case every keyword hit does."""
    if config is None:
        from cousin_lib.config import CousinConfig
        config = CousinConfig.load(home)
    home = Path(home)
    if not config.proactive_recall:
        return [], []
    thresholds, configured = recall_thresholds(root)
    if not configured and not config.recall_keyword_only:
        # no semantic leg: a keyword match on an OR-joined query is too
        # loose to interrupt with; the cousin opts in per install
        _receipt(home, text, gate="no semantic leg and keyword-only recall is off")
        return [], []
    if len(text.strip()) < int(thresholds["min_chars"]):
        _receipt(home, text, gate="shorter than [recall] min_chars")
        return [], []
    # as they stand: embedding what was written since the last lookup, one
    # piece at a time, took recall past the runner's RECALL_BUDGET_S. With no
    # service the keyword index is all there is, and cheap to bring level.
    hits, _notice = search(text, top=int(thresholds["top"]), home=home, root=root,
                           catch_up=not configured)
    kept, returned, excluded, items = [], [], [], []
    for hit in hits:
        row = _receipt_row(home, hit, root)
        if configured:
            similarity = hit.get("similarity")
            if similarity is None or similarity < float(thresholds["min_score"]):
                excluded.append(dict(row, reason="similarity %s below [recall] min_score %s"
                                     % ("none" if similarity is None else round(similarity, 3),
                                        thresholds["min_score"])))
                continue
        returned.append(row)
        entry = raw_entry(hit["path"]) if hit.get("collection") == "raw" else None
        kept.append("%s (%s:%s%s)" % (_hit_name(hit, entry), hit.get("collection"),
                                      _hit_relpath(home, hit, root), _hit_id(entry)))
        items.append(recall_item(home, hit, root))
    _receipt(home, text, returned=returned, excluded=excluded)
    return kept, items


def _hit_id(entry):
    """", id <entry id>" for a raw hit's entry (what derived_from stores
    and `why` takes), else ""."""
    if not entry:
        return ""
    from cousin_lib.memory import entry_id
    return ", id " + entry_id(entry)


def _home_rel(home, path, collection, inside):
    """`path` relative to the home, the way the console's file routes take
    it: resolved, then as written (a symlinked home resolves elsewhere),
    then `inside` (the path within its collection) under the
    collection's own directory. Never `inside` alone: the console would
    look for it at the home's top and miss."""
    try:
        return path.resolve().relative_to(home.resolve()).as_posix()
    except (ValueError, OSError):
        pass
    try:
        return path.absolute().relative_to(home.absolute()).as_posix()
    except ValueError:
        pass
    under = {"raw": "memory/raw", "memory": "memory", "notes": "notes"}.get(collection)
    return "%s/%s" % (under, inside) if under else inside


def recall_item(home, hit, root=None):
    """One recalled hit for a reader (the reasoning pane): `name`,
    `collection`, `rel` the way the console's memory search gives it
    (home-relative; a raw hit `memory/raw/<file>#<line>`; a harness hit
    relative to the harness directory, with `layer: "harness"`), and
    `similarity` when the semantic leg scored it. A raw hit adds its
    `level`."""
    home = Path(home)
    collection = hit.get("collection")
    path, _, line = str(hit["path"]).rpartition("#") if collection == "raw" \
        else (str(hit["path"]), "", "")
    item = {"name": _hit_name(hit), "collection": collection}
    if collection == "harness":
        item["rel"] = _hit_relpath(home, hit, root)
        item["layer"] = "harness"
    else:
        inside = _hit_relpath(home, dict(hit, path=path), root)
        item["rel"] = _home_rel(home, Path(path), collection, inside) + ("#" + line if line else "")
    if hit.get("similarity") is not None:
        item["similarity"] = round(float(hit["similarity"]), 4)
    if collection == "raw":
        entry = raw_entry(hit["path"]) or {}
        if entry.get("scope"):
            item["scope"] = entry["scope"]
        if entry.get("valid_to"):
            from cousin_lib.memory import expired
            item["valid_to"] = entry["valid_to"]
            item["expired"] = expired(entry)
        if entry.get("truth_level"):
            from cousin_lib.memory import normalize_level
            item["level"] = normalize_level(entry.get("truth_level"))
    return item


# Proactive recall's read receipt: for every prompt it ran on, what it
# returned and what it left out, and why. A recall that surfaced the wrong
# claim, or hid the right one, is diagnosable after the fact instead of
# invisible. data/recall-receipts.jsonl, rotated to .1 past RECEIPT_BYTES.
RECEIPT_BYTES = 2 * 1024 * 1024
RECEIPT_QUERY_CHARS = 200


def receipts_path(home):
    return Path(home) / "data" / "recall-receipts.jsonl"


def _receipt_row(home, hit, root):
    row = {"name": _hit_name(hit), "collection": hit.get("collection"),
           "path": _hit_relpath(home, hit, root)}
    if hit.get("similarity") is not None:
        row["similarity"] = round(float(hit["similarity"]), 4)
    if hit.get("collection") == "raw":
        entry = raw_entry(hit["path"])
        if entry:
            from cousin_lib.memory import entry_id
            row["id"] = entry_id(entry)
    return row


def _receipt(home, text, *, gate=None, returned=(), excluded=()):
    """Append one receipt; a receipt that cannot be written never costs
    the recall."""
    record = {"ts": time.time(), "query": " ".join(str(text or "").split())[:RECEIPT_QUERY_CHARS],
              "returned": list(returned), "excluded": list(excluded)}
    if gate:
        record["gate"] = gate
    path = receipts_path(home)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > RECEIPT_BYTES:
            os.replace(path, path.with_name(path.name + ".1"))
        jsonl.append_line(path, json.dumps(record, ensure_ascii=False))
    except OSError:
        pass


def receipts(home, *, last=20):
    """The newest `last` receipts, newest first."""
    try:
        lines = receipts_path(home).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in reversed(lines[-last:]):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def recall_line(entries, suffix=RECALL_SUFFIX):
    """The one-line '[fw-recall] ...' text for `entries`, or None when
    there are none. Single-line by construction (the delivery paste
    cannot carry a newline). `suffix` says where the details are: the
    CLI (RECALL_SUFFIX) or, for a lane that reaches memory through the
    tool, the memory tool (RECALL_SUFFIX_TOOL)."""
    if not entries:
        return None
    return " ".join((RECALL_PREFIX + "; ".join(entries) + suffix).split())


def recall_context(home, text, *, config=None, root=None):
    """The '[fw-recall] ...' line for `text`, or None: recall_entries'
    gates, rendered by recall_line."""
    return recall_line(recall_entries(home, text, config=config, root=root))
