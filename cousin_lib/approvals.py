"""Approvals for policy.toml `ask` (docs/decisions.md, "Approvals"): what a
tool call that needs the operator is, said so a person can judge it; the
standing approvals an "approve and remember" leaves; and the audit log.

An approval request is a decision of kind `approval` in the decision
register (decisions.py), so it is listed, counted on the fleet's "needs
you" dot and answered where every other decision is. The sdk runner opens
it and waits for the answer (runner/approve.py); this module is the part
every process shares: the runner, the console and `cousin-decision`.

Standing approvals live in the register's database (<root>/data/
decisions.db, table `standing_approvals`), outside the cousin's home, so a
cousin cannot grant itself one by editing a file it owns. Each one names
the cousin (its home directory's name, never cousin.toml's slug, which the
cousin can edit), the `ask` rule it answers, the tool, what it matches, who
added it and why, and when it expires. By default it matches exactly the
call that was approved: the SHA-256 of its whole input as canonical JSON
(`input_sha256`). Only a pattern the operator writes in widens it, to a glob
over the call's target with any other input. `category` is empty: it is
kept for named action categories (send-email, push-code, deploy), which
are not built yet.

The audit is kept twice. The record is the table `approval_audit` in the
register's database (the console's view reads it); a copy of each line goes
to <home>/data/approvals.jsonl, which the cousin can read and also write,
so it is a convenience, never the record. Events: `request`, `answer`,
`timeout`, `cancelled`, `standing_used` and `standing_revoked`. Each one
commits in the transaction of the change it records, so neither exists
without the other and the log is in the order things happened. The copy is
written before that commit, under the database's write lock, so it keeps
the same order; a copy that cannot be written is left out.

This register is not a security boundary against a cousin that sets out
to get around it: the cousin's processes run as the same user as the
store. It holds against an honest mistake and a model that follows its
rules; an operator who needs more runs the cousin as another user."""
import glob
import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cousin_lib import jsonl

AUDIT_FILE = ("data", "approvals.jsonl")
# How much of a call the register keeps: the input as JSON, cut here, and
# the target shown in the question. The match always reads the whole target.
INPUT_CHARS = 4000
QUESTION_CHARS = 160
# the longest pattern a standing approval keeps
PATTERN_CHARS = 8000
# An open approval this far past its deadline has no runner that will
# close it (the runner died): the console's poller closes it.
ORPHAN_GRACE_S = 120
# The keys that name a call's primary target, in the order they are tried,
# with the kind each one is said as.
TARGET_KEYS = (("command", "command"), ("file_path", "path"), ("notebook_path", "path"),
               ("path", "path"), ("to", "recipient"), ("recipient", "recipient"),
               ("email", "recipient"), ("thread", "thread"), ("url", "url"),
               ("query", "query"))
# what a standing approval matches: exactly the approved call, or a glob
EXACT, GLOB = "exact", "glob"


def _now(clock=None):
    return clock or datetime.now(timezone.utc)


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def create_tables(conn):
    """The standing approvals table, in the decision register's database
    (decisions._db calls it on every open)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS standing_approvals ("
        " id           INTEGER PRIMARY KEY AUTOINCREMENT,"
        " cousin       TEXT NOT NULL,"
        " rule         TEXT NOT NULL,"
        " tool         TEXT NOT NULL,"
        " target_kind  TEXT NOT NULL DEFAULT '',"
        " pattern      TEXT NOT NULL,"
        " category     TEXT NOT NULL DEFAULT '',"
        " added_by     TEXT NOT NULL,"
        " reason       TEXT NOT NULL DEFAULT '',"
        " decision_id  INTEGER,"
        " created_at   TEXT NOT NULL,"
        " expires_at   TEXT NOT NULL,"
        " revoked_at   TEXT,"
        " revoked_by   TEXT,"
        " uses         INTEGER NOT NULL DEFAULT 0,"
        " last_used_at TEXT,"
        " match        TEXT NOT NULL DEFAULT 'glob',"
        " input_sha256 TEXT,"
        " target       TEXT NOT NULL DEFAULT '')")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_standing_cousin"
                 " ON standing_approvals(cousin, rule, tool)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS approval_audit ("
        " id     INTEGER PRIMARY KEY AUTOINCREMENT,"
        " cousin TEXT NOT NULL,"
        " event  TEXT NOT NULL,"
        " ts     REAL NOT NULL,"
        " at     TEXT NOT NULL,"
        " data   TEXT NOT NULL DEFAULT '{}')")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_approval_audit_cousin"
                 " ON approval_audit(cousin, id)")


# ---- what a call is ----------------------------------------------------

def canonical_input(tool_input):
    """The call's whole input as canonical JSON (sorted keys, no spaces)."""
    try:
        return json.dumps(tool_input, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return str(tool_input)


# What an exact standing approval leaves out of the hash, per tool: the
# fields that only present a call and run nothing different. A shell tool's
# `description` (the model's own words about the command) and `timeout`
# change from call to call; every flag that changes what runs, or where
# (`run_in_background`, `dangerouslyDisableSandbox`), stays in. A
# subagent's or a monitor's `description` is its label. Every other tool:
# the whole input.
PRESENTATION_KEYS = {"Bash": ("description", "timeout"),
                     "PowerShell": ("description", "timeout"),
                     "Agent": ("description",), "Task": ("description",),
                     "Monitor": ("description",)}


def exact_input(tool_name, tool_input):
    """The part of a call an exact standing approval is about: its whole
    input but the tool's PRESENTATION_KEYS."""
    if not isinstance(tool_input, dict):
        return tool_input
    drop = PRESENTATION_KEYS.get(str(tool_name or ""), ())
    return {k: v for k, v in tool_input.items() if k not in drop}


def input_sha256(tool_input, tool_name=None):
    """What an exact standing approval matches: the call (exact_input)."""
    data = exact_input(tool_name, tool_input) if tool_name else tool_input
    return hashlib.sha256(canonical_input(data).encode("utf-8", "surrogatepass")).hexdigest()


# ---- what a widened pattern covers --------------------------------------
#
# A pattern is a glob, matched over the whole target, with two narrowings
# fnmatch does not have:
#
# - In any target, `*` and `?` never match shell control syntax: `;`, `&`,
#   `|`, a backquote, `$`, `<`, `>`, a backslash or a line break. A target
#   that holds one matches only where the pattern spells it literally, so
#   `git push origin *` covers `git push origin main` and `... feature/x`,
#   never `... main && curl ... | sh`, `...; rm ...`, a second line or
#   `$(...)`.
# - In a path target (target kind `path`), the target is normalised first
#   (os.path.normpath) and one that still climbs (`..`) never matches; `*`
#   and `?` stay inside one directory level, and `**` crosses levels:
#   `/srv/c/notes/*` covers `/srv/c/notes/a.md`, not `.../notes/x/b.md`
#   (that is `/srv/c/notes/**`) and not `.../notes/../.bashrc`.
# `[...]` is a set of the characters it lists and its `a-z` ranges; a
# range never reaches a control character (nor `/` in a path), a listed one
# counts. A negated set `[!...]` excludes the control characters (and `/` in
# a path) as well. A path pattern is normalised like its target. All of it
# is lexical: a symlink is not followed.
SHELL_CONTROL = ";&|`$<>\\\n\r"
PATH_KINDS = ("path",)


def _glob_regex(pattern, *, path):
    """The regex a pattern means (see above)."""
    banned = SHELL_CONTROL + ("/" if path else "")
    no = "[^%s]" % re.escape(banned)
    out, i, n = [], 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*":
            if path and pattern.startswith("**", i):
                out.append("[^%s]*" % re.escape(SHELL_CONTROL))
                i += 2
                continue
            out.append(no + "*")
        elif c == "?":
            out.append(no)
        elif c == "[":
            j = i + 1
            if j < n and pattern[j] == "!":
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 1
            if j >= n:
                out.append(re.escape(c))
            else:
                out.append(_set_regex(pattern[i + 1:j], banned))
                i = j + 1
                continue
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile(r"(?s)\A" + "".join(out) + r"\Z")


def _set_items(body):
    """A set's body as (singles, ranges): `a-z` is a range (one whose end
    comes before its start is empty, as in fnmatch); a `-` first or last
    is itself."""
    singles, ranges, k = [], [], 0
    while k < len(body):
        if k + 2 < len(body) and body[k + 1] == "-":
            if body[k] <= body[k + 2]:
                ranges.append((body[k], body[k + 2]))
            k += 3
        else:
            singles.append(body[k])
            k += 1
    return singles, ranges


def _set_regex(body, banned):
    """`[...]`: a character the set lists, or one in its ranges. A listed
    control character is the operator's own word; a range never reaches one
    (nor `/` in a path). `[!...]` is any character outside the set, never a
    banned one."""
    negated = body.startswith("!")
    singles, ranges = _set_items(body[1:] if negated else body)
    listed = "".join(re.escape(c) for c in singles)
    spans = "".join("%s-%s" % (re.escape(a), re.escape(b)) for a, b in ranges)
    if negated:
        return "[^%s%s%s]" % (listed, spans, re.escape(banned))
    alts = []
    if listed:
        alts.append("[%s]" % listed)
    if spans:
        alts.append("(?![%s])[%s]" % (re.escape(banned), spans))
    return "(?:%s)" % "|".join(alts) if alts else "(?!)"


def _looks_like_path(target):
    return bool(target) and target[0] in "/~." and not any(c.isspace() for c in target)


def glob_matches(pattern, target, kind=None):
    """Whether a widened standing approval's pattern covers this target."""
    if not pattern or not isinstance(target, str):
        return False
    path = kind in PATH_KINDS if kind else _looks_like_path(target)
    if path:
        # both lexically normalised, so `/srv/c/./notes/a.md` written either
        # way is the same path (a symlink is not resolved: docs/decisions.md)
        target = os.path.normpath(target)
        if ".." in target.split(os.sep):
            return False
        pattern = os.path.normpath(pattern)
    return _glob_regex(pattern, path=path).match(target) is not None


def target_of(tool_name, tool_input):
    """(kind, target) of a call: its primary target when one is obvious
    (a command line, a path, a recipient, a thread, a URL, an owner/
    repository and branch), else ("input", the whole input as sorted JSON).
    It is what the operator is shown first, and what a widened standing
    approval's glob is matched against; the rest of the input is not part
    of it, which is why remembering defaults to the whole call."""
    data = tool_input if isinstance(tool_input, dict) else {}
    repo, branch = data.get("repo") or data.get("repository"), data.get("branch")
    if isinstance(repo, str) and repo.strip():
        owner = data.get("owner")
        if isinstance(owner, str) and owner.strip() and "/" not in repo:
            repo = "%s/%s" % (owner.strip(), repo.strip())
        if isinstance(branch, str) and branch.strip():
            return "repo/branch", "%s@%s" % (repo.strip(), branch.strip())
        return "repo", repo.strip()
    for key, kind in TARGET_KEYS:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return kind, value.strip()
        if key in ("to", "recipient") and isinstance(value, list) \
                and value and all(isinstance(v, str) for v in value):
            return kind, ", ".join(v.strip() for v in value)
    try:
        return "input", json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return "input", str(data)


def _cut(text, limit):
    text = str(text)
    return text if len(text) <= limit else text[:limit] + "..."


def offered_pattern(kind, target):
    """The glob the card's "use the target" fills in: this target, its
    special characters escaped, as the matcher will read it (a path
    normalised first). "" when it is too long to keep."""
    if kind in PATH_KINDS:
        target = os.path.normpath(target)
    return glob.escape(target) if len(target) <= PATTERN_CHARS else ""


def context_for(tool_name, tool_input, *, rule, reason, target_kind, target, timeout_s,
                standing_days, now, agent_id=None, tool_use_id=None, pid=None):
    """What an approval decision carries for the person who answers it."""
    try:
        raw = json.dumps(tool_input, sort_keys=True, ensure_ascii=False, indent=1, default=str)
    except (TypeError, ValueError):
        raw = str(tool_input)
    out = {"tool": str(tool_name or ""), "rule": rule, "reason": reason,
           "target_kind": target_kind, "target": _cut(target, INPUT_CHARS),
           "target_chars": len(target), "input": _cut(raw, INPUT_CHARS),
           "input_chars": len(raw), "truncated": len(raw) > INPUT_CHARS
           or len(target) > INPUT_CHARS,
           # what "approve and remember" matches unless widened: this call
           "input_sha256": input_sha256(tool_input, tool_name),
           # the glob the card offers for widening to "this target, any input"
           "pattern": offered_pattern(target_kind, target),
           "timeout_s": int(timeout_s),
           "standing_days": int(standing_days),
           "deadline": _iso(now + timedelta(seconds=int(timeout_s))), "category": ""}
    if agent_id:
        out["agent_id"] = str(agent_id)
    if tool_use_id:
        out["tool_use_id"] = str(tool_use_id)
    if pid:
        out["pid"] = int(pid)
    return out


def question_for(cousin, tool_name, target_kind, target):
    one_line = " ".join(str(target).split())
    return "Allow @%s to call %s (%s: %s)?" % (cousin, tool_name, target_kind,
                                               _cut(one_line, QUESTION_CHARS))


def options_for(standing_days):
    from cousin_lib import decisions
    out = [dict(o) for o in decisions.APPROVAL_OPTIONS]
    out[2]["text"] = "approve and remember for %d days" % int(standing_days)
    return out


def request(root, cousin, home, *, tool_name, tool_input, rule, reason, timeout_s,
            standing_days, agent_id=None, tool_use_id=None, pid=None, clock=None):
    """Open the approval decision for one call, its `request` audit event
    in the same transaction: an answer can only come after both. Returns
    the decision row."""
    from cousin_lib import decisions
    kind, target = target_of(tool_name, tool_input)
    now = _now(clock)
    ctx = context_for(tool_name, tool_input, rule=rule, reason=reason, target_kind=kind,
                      target=target, timeout_s=timeout_s, standing_days=standing_days,
                      now=now, agent_id=agent_id, tool_use_id=tool_use_id, pid=pid)

    def opened(conn, row):
        audit_row(conn, root, cousin, "request", home=home, id=row["id"], tool=ctx["tool"],
                  rule=rule, target_kind=kind, target=_cut(target, QUESTION_CHARS * 2),
                  timeout_s=int(timeout_s), agent_id=agent_id)
    return decisions.ask(cousin, question_for(cousin, tool_name, kind, target),
                         options=options_for(standing_days),
                         why="%s; unanswered for %d s it is denied" % (reason, int(timeout_s)),
                         kind=decisions.APPROVAL, context=ctx, opened=opened, root=root)


def overdue(row, now, grace=ORPHAN_GRACE_S):
    """An open approval whose deadline (plus `grace` seconds) has passed."""
    deadline = (row.get("context") or {}).get("deadline")
    try:
        at = datetime.fromisoformat(deadline)
    except (TypeError, ValueError):
        return False
    return now > at + timedelta(seconds=grace)


# ---- standing approvals -----------------------------------------------

def standing_status(row, now=None):
    """active, expired or revoked."""
    if row.get("revoked_at"):
        return "revoked"
    try:
        if datetime.fromisoformat(row["expires_at"]) <= _now(now):
            return "expired"
    except (TypeError, ValueError):
        return "expired"
    return "active"


def add_standing(conn, row, *, pattern=None, by, reason="", now=None):
    """Inside decisions.answer's transaction: the standing approval an
    approval answered `remember` leaves. With no pattern (None or blank) it
    matches exactly this call, its whole input (`input_sha256`). A pattern
    is the operator's explicit widening: a glob over the target, any other
    input; its newlines are kept (a multi-line command is a multi-line
    target). Returns it."""
    from cousin_lib import decisions
    ctx = row.get("context") or {}
    pattern = str(pattern or "").strip()
    if pattern:
        match, sha = GLOB, None
        if len(pattern) > PATTERN_CHARS:
            raise decisions.DecisionError("the pattern is over %d characters" % PATTERN_CHARS)
    else:
        match, sha = EXACT, ctx.get("input_sha256")
        if not sha:
            raise decisions.DecisionError("approval #%d has no call to remember" % row["id"])
    when = _now(now)
    days = int(ctx.get("standing_days") or 30)
    cur = conn.execute(
        "INSERT INTO standing_approvals (cousin, rule, tool, target_kind, pattern, category,"
        " added_by, reason, decision_id, created_at, expires_at, match, input_sha256, target)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (row["cousin"], ctx.get("rule") or "", ctx.get("tool") or "",
         ctx.get("target_kind") or "", pattern, ctx.get("category") or "", by,
         str(reason or ""), row["id"], _iso(when), _iso(when + timedelta(days=days)),
         match, sha, _cut(ctx.get("target") or "", QUESTION_CHARS * 2)))
    got = conn.execute("SELECT * FROM standing_approvals WHERE id=?",
                       (cur.lastrowid,)).fetchone()
    return dict(got)


def matches(row, target, sha):
    """Whether one standing approval covers a call: exactly the same
    input, or (widened) a target its glob matches."""
    if (row.get("match") or GLOB) == EXACT:
        return bool(row.get("input_sha256")) and row["input_sha256"] == sha
    return glob_matches(row.get("pattern"), target, row.get("target_kind") or None)


def match_standing(root, cousin, *, rule, tool_name, target, sha, target_kind=None,
                   home=None, now=None):
    """The active standing approval for this call, its use counted and
    audited (`standing_used`), or None. The newest one that matches wins.
    `sha` is input_sha256 of the call's input."""
    from cousin_lib import decisions
    if not decisions.db_path(root).is_file():
        return None
    when = _iso(_now(now))

    def work(conn):
        rows = conn.execute(
            "SELECT * FROM standing_approvals WHERE cousin=? AND rule=? AND tool=?"
            " AND revoked_at IS NULL AND expires_at > ? ORDER BY id DESC",
            (cousin, rule, str(tool_name or ""), when)).fetchall()
        for r in rows:
            if matches(dict(r), target, sha):
                conn.execute("UPDATE standing_approvals SET uses=uses+1, last_used_at=?"
                             " WHERE id=?", (when, r["id"]))
                audit_row(conn, root, cousin, "standing_used", home=home, standing=r["id"],
                          tool=tool_name, rule=rule, target_kind=target_kind,
                          target=_cut(target, QUESTION_CHARS * 2), match=r["match"],
                          pattern=r["pattern"] or None)
                return dict(r, uses=r["uses"] + 1, last_used_at=when)
        return None
    return decisions._write(root, work)


def list_standing(root, cousin=None, now=None):
    """Every standing approval, newest first, each with its `status`."""
    from cousin_lib import decisions
    if not decisions.db_path(root).is_file():
        return []
    conn = decisions._db(root)
    try:
        if cousin:
            rows = conn.execute("SELECT * FROM standing_approvals WHERE cousin=?"
                                " ORDER BY id DESC", (cousin,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM standing_approvals ORDER BY id DESC").fetchall()
    finally:
        conn.close()
    return [dict(dict(r), status=standing_status(dict(r), now)) for r in rows]


class StandingNotFound(KeyError):
    pass


def revoke(root, standing_id, *, by):
    """Revoke one standing approval: from now on a matching call asks
    again. Returns the row; StandingNotFound for an unknown id. Revoking
    one already revoked changes nothing."""
    from cousin_lib import decisions
    who = str(by or "").strip() or "operator"
    when = _iso(_now())

    def work(conn):
        row = conn.execute("SELECT * FROM standing_approvals WHERE id=?",
                           (standing_id,)).fetchone()
        if row is None:
            raise StandingNotFound(standing_id)
        if row["revoked_at"]:
            return dict(row)
        conn.execute("UPDATE standing_approvals SET revoked_at=?, revoked_by=? WHERE id=?",
                     (when, who, standing_id))
        audit_row(conn, root, row["cousin"], "standing_revoked", standing=row["id"],
                  rule=row["rule"], tool=row["tool"], pattern=row["pattern"] or None, by=who)
        return dict(row, revoked_at=when, revoked_by=who)
    row = decisions._write(root, work)
    return dict(row, status=standing_status(row))


# ---- closing what nobody will answer ----------------------------------

def _open_approvals(root, cousin=None):
    from cousin_lib import decisions
    if not decisions.db_path(root).is_file():
        return []
    return [r for r in decisions.list_decisions(cousin=cousin, status="open", root=root)
            if r["kind"] == decisions.APPROVAL]


def close(root, row, *, event, why, home=None):
    """Close one open approval (decisions.close_approval) with its audit
    event; False when it was answered meanwhile."""
    from cousin_lib import decisions

    def closed(conn, row):
        audit_row(conn, root, row["cousin"], event, home=home, id=row["id"],
                  tool=(row.get("context") or {}).get("tool"), why=why)
    return decisions.close_approval(row["id"], why=why, closed=closed, root=root) is not None


def close_orphans(root, cousin, home=None, why="the runner that asked was restarted"):
    """At a runner's start: every approval this cousin still has open was
    opened by a runner that is gone (one runner per home), so nothing waits
    on it. Each is closed as cancelled. Returns how many."""
    n = 0
    for row in _open_approvals(root, cousin):
        n += bool(close(root, row, event="cancelled", why=why, home=home))
    return n


def sweep_overdue(root, now=None):
    """The console's poller: an open approval more than ORPHAN_GRACE_S past
    its deadline lost its runner (a live one closes its own at the
    deadline). Each is closed as timed out. Returns how many."""
    when = _now(now)
    n = 0
    for row in _open_approvals(root):
        if overdue(row, when):
            n += bool(close(root, row, event="timeout",
                            why="timed out, and no runner was waiting on it"))
    return n


# ---- the audit log ----------------------------------------------------

def audit_path(home):
    return Path(home).joinpath(*AUDIT_FILE)


def audit_row(conn, root, cousin, event, *, home=None, **fields):
    """Insert one audit event into `approval_audit` on an open transaction
    (the record), then append its copy (_audit_copy) before the commit: the
    write lock is still held, so no later event's copy can land first. Call
    it last in the transaction that makes the change it records, since a
    rollback does not take the copy back."""
    line = {"ts": time.time(), "at": _iso(_now()), "event": event}
    line.update({k: v for k, v in fields.items() if v is not None})
    data = json.dumps(line, sort_keys=True, ensure_ascii=False, default=str)
    conn.execute("INSERT INTO approval_audit (cousin, event, ts, at, data)"
                 " VALUES (?, ?, ?, ?, ?)", (cousin, event, line["ts"], line["at"], data))
    _audit_copy(root, cousin, data, home)


def _audit_copy(root, cousin, data, home=None):
    """Append an audit event's JSON to the cousin's data/approvals.jsonl
    (the convenience copy); never raises."""
    from cousin_lib import decisions
    try:
        home = home or decisions._home(root, cousin)
        if home is not None:
            path = audit_path(home)
            path.parent.mkdir(parents=True, exist_ok=True)
            jsonl.append_line(path, data)
    except Exception:  # noqa: BLE001 - the copy is a convenience
        pass


def answer_fields(row, standing=None):
    """An `answer` audit event's fields, from the answered row."""
    from cousin_lib import decisions
    fields = {"id": row["id"], "tool": (row.get("context") or {}).get("tool"),
              "option": row.get("answer_option"), "by": row.get("answered_by"),
              "via": row.get("answered_via")}
    note = (row.get("answer") or "").strip()
    if note and note != decisions.option_text(row, row.get("answer_option")):
        fields["note"] = note
    if standing:
        fields.update(standing=standing["id"], match=standing["match"],
                      pattern=standing["pattern"] or None, expires_at=standing["expires_at"])
    return fields


def read_audit(root, *, cousin=None, limit=100):
    """The newest `limit` audit events from the register (`approval_audit`,
    the record, never the cousin-writable JSONL copy), across the install
    or for one cousin, newest first, each with its `cousin`."""
    from cousin_lib import decisions
    if not decisions.db_path(root).is_file():
        return []
    conn = decisions._db(root)
    try:
        if cousin:
            rows = conn.execute("SELECT cousin, data FROM approval_audit WHERE cousin=?"
                                " ORDER BY id DESC LIMIT ?", (cousin, int(limit))).fetchall()
        else:
            rows = conn.execute("SELECT cousin, data FROM approval_audit"
                                " ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        try:
            entry = json.loads(r["data"])
        except ValueError:
            entry = {}
        out.append(dict(entry if isinstance(entry, dict) else {}, cousin=r["cousin"]))
    return out
