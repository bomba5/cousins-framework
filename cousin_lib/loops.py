"""The loops daemon: recurring work with one owner.

docs/reference/loops.md is the contract. The structural rule everything
here serves: ONE process owns scheduler state. Requests (manual
fires, edits, timed flips) are rows in a shared store with visible
status - pending, done, failed, expired - because the source's worst
bugs were writes nobody read, living in whichever process happened to
take the call.
"""
import json
import os
import re
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

from cousin_lib import jsonl
from cousin_lib.config import (CousinConfig, FrameworkConfig,
                               MissingConfigError, default_flip_at,
                               flip_time, parse_flip_at)
from cousin_lib.sqlite_util import wal

REQUEST_TTL_SECONDS = 600
READY_SUFFIX = ".ready"
_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_SCHEDULE_FORMS = ("interval_seconds", "daily_at", "cron")


def _db():
    path = FrameworkConfig.from_env().root / "data" / "loop-requests.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=5)
    con.row_factory = sqlite3.Row
    wal(con)
    con.execute(
        "CREATE TABLE IF NOT EXISTS requests ("
        " id          INTEGER PRIMARY KEY AUTOINCREMENT,"
        " ts          REAL NOT NULL,"
        " kind        TEXT NOT NULL,"
        " cousin      TEXT NOT NULL,"
        " payload     TEXT,"
        " ttl_seconds INTEGER NOT NULL,"
        " status      TEXT NOT NULL DEFAULT 'pending',"
        " consumed_at REAL,"
        " reason      TEXT)"
    )
    con.commit()
    return con


def submit_request(kind, *, cousin, payload=None,
                   ttl_seconds=REQUEST_TTL_SECONDS):
    """Write a request row; any process may call this. Returns the id.
    The daemon consumes on its next tick; the row's status is visible
    from the moment it exists."""
    con = _db()
    try:
        cur = con.execute(
            "INSERT INTO requests (ts, kind, cousin, payload,"
            " ttl_seconds) VALUES (?, ?, ?, ?, ?)",
            (time.time(), kind, cousin,
             json.dumps(payload or {}), ttl_seconds),
        )
        con.commit()
        return cur.lastrowid
    finally:
        con.close()


def list_requests(*, status=None, limit=100):
    con = _db()
    try:
        where, args = "1=1", []
        if status:
            where, args = "status=?", [status]
        rows = con.execute(
            "SELECT * FROM requests WHERE %s ORDER BY id DESC LIMIT ?"
            % where, args + [limit]).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def _finish_request(con, request_id, status, reason=""):
    con.execute(
        "UPDATE requests SET status=?, consumed_at=?, reason=?"
        " WHERE id=?",
        (status, time.time(), reason, request_id))
    con.commit()


def expire_stale_requests(*, now=None):
    """Mark over-TTL pending requests expired. An expired request is a
    LOUD symptom - it means the daemon missed ticks - never a silent
    drop; any reader may run this, so the symptom surfaces even while
    the daemon is down."""
    now = now or time.time()
    con = _db()
    try:
        cur = con.execute(
            "UPDATE requests SET status='expired', consumed_at=?,"
            " reason='daemon missed ticks: request outlived its TTL'"
            " WHERE status='pending' AND ts + ttl_seconds < ?",
            (now, now))
        con.commit()
        return cur.rowcount
    finally:
        con.close()


def cancel_request(request_id):
    """Mark a PENDING request cancelled; True when a row changed. A
    cancelled row is consumed by nobody and reported like any other
    terminal status - the console's flip/cancel and any CLI use this."""
    con = _db()
    try:
        cur = con.execute(
            "UPDATE requests SET status='cancelled', consumed_at=?,"
            " reason='cancelled by request' WHERE id=? AND status='pending'",
            (time.time(), request_id))
        con.commit()
        return cur.rowcount > 0
    finally:
        con.close()


def _state_path():
    return FrameworkConfig.from_env().root / "data" / "loops-state.json"


def _fires_path():
    return FrameworkConfig.from_env().root / "data" / "loops-fires.jsonl"


def _log_fire(slug, name, now):
    """One line per delivered fire, appended at the same point the tick
    commits last_fires. The console's drift view reads this series; a
    failed append is reported by the caller, never fatal to the tick."""
    path = _fires_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    jsonl.append_line(path, json.dumps({"ts": now, "cousin": slug, "loop": name}))


def _health(report, key, ok, error=None):
    """One result for the health record (cousin_lib.health): the daemon
    folds report["health"] into data/health.json after each tick."""
    report.setdefault("health", []).append((key, bool(ok), None if ok else str(error)))


def read_fires(*, limit=None):
    """The fire log as dicts, oldest first; unparsable lines skipped.
    limit keeps the newest N."""
    try:
        lines = _fires_path().read_text().splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and "ts" in row:
            rows.append(row)
    if limit:
        rows = rows[-limit:]
    return rows


def _load_state():
    try:
        return json.loads(_state_path().read_text())
    except (OSError, ValueError):
        return {"last_tick": None, "last_beat": {}, "last_fires": {}}


def _save_state(state):
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(path)


def daemon_status(*, tick_interval=30, now=None):
    """The loud-absence contract: every reader of loop state calls
    this and shows the message when ok is false. A daemon that never
    ran and a daemon that stopped are both named, with age."""
    now = now or time.time()
    last_tick = _load_state().get("last_tick")
    if last_tick is None:
        return {"ok": False,
                "message": "loops daemon has never run"}
    age = now - last_tick
    if age > 3 * tick_interval:
        return {"ok": False, "last_tick": last_tick,
                "message": "loops daemon down (last tick %ds ago)"
                           % int(age)}
    return {"ok": True, "last_tick": last_tick, "message": "ok"}


def load_cousin_loops(home, *, include_disabled=False):
    """([loops], [errors]). A malformed cousin.toml or invalid loop is
    a reported error NAMING its source - an earlier version returned
    an empty list on any parse error, which silently disabled every
    loop the cousin had. The daemon wants only enabled loops; a viewer
    (the console's loops editor) asks for the disabled ones too."""
    import tomllib
    try:
        data = tomllib.loads((Path(home) / "cousin.toml").read_text())
    except (OSError, tomllib.TOMLDecodeError) as err:
        return [], ["cousin.toml unreadable at %s: %s" % (home, err)]
    raw = data.get("loops", [])
    if isinstance(raw, dict):
        raw = [raw]
    loops, errors = [], []
    for entry in raw:
        name = entry.get("name", "")
        if not _NAME_RE.match(name or ""):
            errors.append("loop with invalid name %r in %s"
                          % (name, home))
            continue
        forms = [f for f in _SCHEDULE_FORMS if f in entry]
        if len(forms) != 1:
            errors.append(
                "loop %r in %s must have exactly one schedule form,"
                " has %r" % (name, home, forms))
            continue
        if not (entry.get("prompt") or "").strip():
            errors.append("loop %r in %s has an empty prompt"
                          % (name, home))
            continue
        if forms[0] == "cron" and cron_error(entry["cron"]):
            errors.append("loop %r in %s: cron %r: %s"
                          % (name, home, entry["cron"], cron_error(entry["cron"])))
            continue
        monitor_err = monitor_config_error(entry, home)
        if monitor_err:
            errors.append("loop %r in %s: %s" % (name, home, monitor_err))
            continue
        if not entry.get("enabled", True) and not include_disabled:
            continue  # truthiness, by spec
        loops.append(entry)
    return loops, errors


_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def validate_loops(entries, home=None):
    """Every reason a [[loops]] array would be refused, each naming its
    index: the name pattern and uniqueness, exactly one schedule form,
    a non-empty prompt, days a list of three-letter weekdays, a monitor
    and its timeout (with `home`, the monitor's file too:
    monitor_config_error). Empty list means valid."""
    if not isinstance(entries, list):
        return ["loops must be a list"]
    errors, seen = [], set()
    for idx, entry in enumerate(entries):
        tag = "loops[%d]" % idx
        if not isinstance(entry, dict):
            errors.append("%s: not a table" % tag)
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not _NAME_RE.match(name):
            errors.append("%s: invalid name %r" % (tag, name))
        elif name in seen:
            errors.append("%s: duplicate name %r" % (tag, name))
        seen.add(name)
        forms = [f for f in _SCHEDULE_FORMS if f in entry]
        if len(forms) != 1:
            errors.append("%s: exactly one schedule form required, has %r"
                          % (tag, forms))
        elif forms[0] == "interval_seconds":
            iv = entry["interval_seconds"]
            if isinstance(iv, bool) or not isinstance(iv, int) or iv <= 0:
                errors.append("%s: interval_seconds must be a positive"
                              " integer" % tag)
        elif not isinstance(entry[forms[0]], str) or not entry[forms[0]]:
            errors.append("%s: %s must be a non-empty string"
                          % (tag, forms[0]))
        elif forms[0] == "cron" and cron_error(entry["cron"]):
            errors.append("%s: cron %r: %s" % (tag, entry["cron"],
                                               cron_error(entry["cron"])))
        prompt = entry.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            errors.append("%s: empty prompt" % tag)
        days = entry.get("days")
        if days is not None:
            if (not isinstance(days, list)
                    or any(not isinstance(d, str)
                           or d.lower()[:3] not in _WEEKDAYS
                           or len(d) != 3 for d in days)):
                errors.append("%s: days must be a list of three-letter"
                              " weekdays" % tag)
        monitor_err = monitor_config_error(entry, home)
        if monitor_err:
            errors.append("%s: %s" % (tag, monitor_err))
    return errors


def _toml_string(value):
    # A JSON string literal is a valid TOML basic string for every
    # character json.dumps emits with ensure_ascii off.
    return json.dumps(value, ensure_ascii=False)


def _render_loop(entry):
    lines = ["[[loops]]", "name = %s" % _toml_string(entry["name"])]
    for form in _SCHEDULE_FORMS:
        if form in entry:
            value = entry[form]
            lines.append("%s = %s" % (form, value if form == "interval_seconds"
                                      else _toml_string(value)))
    if entry.get("days") is not None:
        lines.append("days = [%s]" % ", ".join(
            _toml_string(d.lower()) for d in entry["days"]))
    lines.append("prompt = %s" % _toml_string(entry["prompt"]))
    lines.append("enabled = %s"
                 % ("true" if entry.get("enabled", True) else "false"))
    if entry.get("monitor"):
        lines.append("monitor = %s" % _toml_string(entry["monitor"]))
    if entry.get("monitor_timeout") is not None:
        lines.append("monitor_timeout = %d" % entry["monitor_timeout"])
    if entry.get("hidden"):
        lines.append("hidden = true")
    return "\n".join(lines) + "\n"


def _strip_loops_tables(text):
    """Remove every [[loops]] table from a cousin.toml text; the other
    tables keep their lines and order."""
    out, skipping = [], False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("[[loops]]"):
            skipping = True
            continue
        if skipping and stripped.startswith("["):
            skipping = False
        if not skipping:
            out.append(line)
    return "".join(out)


def _normalized(entries):
    norm = []
    for e in entries:
        item = {"name": e["name"], "prompt": e["prompt"],
                "enabled": bool(e.get("enabled", True))}
        for form in _SCHEDULE_FORMS:
            if form in e:
                item[form] = e[form]
        if e.get("days") is not None:
            item["days"] = [d.lower() for d in e["days"]]
        if e.get("monitor"):
            item["monitor"] = e["monitor"]
        if e.get("monitor_timeout") is not None:
            item["monitor_timeout"] = e["monitor_timeout"]
        if e.get("hidden"):
            item["hidden"] = True
        norm.append(item)
    return norm


def save_cousin_loops(home, entries):
    """Replace the whole [[loops]] array of <home>/cousin.toml: validate
    (ValueError naming the index), render, re-parse the new text and
    check it round-trips, then rename into place. Returns the
    normalized entries as the file now holds them."""
    import os
    import tomllib
    errors = validate_loops(entries, home) or _new_monitor_refusals(home, entries)
    if errors:
        raise ValueError("; ".join(errors))
    path = Path(home) / "cousin.toml"
    text = path.read_text()
    kept = _strip_loops_tables(text).rstrip("\n")
    wanted = _normalized(entries)
    rendered = "\n\n".join(_render_loop(e) for e in wanted)
    new_text = kept + "\n" + ("\n" + rendered if rendered else "")
    parsed = tomllib.loads(new_text)
    if _normalized(parsed.get("loops", [])) != wanted:
        raise ValueError("loops did not round-trip through TOML")
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(new_text)
    os.replace(tmp, path)
    return wanted


# (name, minimum, maximum) of the five cron fields, in order
_CRON_FIELDS = (("minute", 0, 59), ("hour", 0, 23), ("day of month", 1, 31),
                ("month", 1, 12), ("day of week", 0, 7))


def _parse_cron_field(field, minimum, maximum):
    """The values one cron field names. ValueError for anything else: a
    word (names like `mon` are not understood), a value outside
    minimum..maximum, a step below 1, an empty part."""
    values = set()
    for part in field.split(","):
        step = 1
        if "/" in part:
            part, step_s = part.split("/", 1)
            step = int(step_s)
            if step < 1:
                raise ValueError("step %d is below 1" % step)
        if part == "*":
            lo, hi = minimum, maximum
        elif "-" in part:
            lo_s, hi_s = part.split("-", 1)
            lo, hi = int(lo_s), int(hi_s)
        else:
            lo = hi = int(part)
        if not minimum <= lo <= hi <= maximum:
            raise ValueError("%s is outside %d-%d" % (part, minimum, maximum))
        values.update(range(lo, hi + 1, step))
    return values


def cron_error(expr):
    """Why the five-field cron `expr` cannot be read, or None. The daemon
    matches with the same parser, so an expression this passes never
    raises in a tick."""
    if not isinstance(expr, str):
        return "not a string"
    fields = expr.split()
    if len(fields) != len(_CRON_FIELDS):
        return "%d fields, cron has 5" % len(fields)
    for text, (name, lo, hi) in zip(fields, _CRON_FIELDS):
        try:
            _parse_cron_field(text, lo, hi)
        except ValueError as err:
            return "%s %r: %s" % (name, text, err)
    return None


def cron_matches(expr, when):
    """Five-field cron. Day-of-month and day-of-week combine with OR
    when both are restricted, as in real cron - a DELIBERATE
    divergence from the source implementation, which ANDed them;
    there are no installed compatibility constraints and
    least-surprise wins while that is true."""
    minute, hour, dom, month, dow = expr.split()
    if when.minute not in _parse_cron_field(minute, 0, 59):
        return False
    if when.hour not in _parse_cron_field(hour, 0, 23):
        return False
    if when.month not in _parse_cron_field(month, 1, 12):
        return False
    dom_set = _parse_cron_field(dom, 1, 31)
    dow_set = {d % 7 for d in _parse_cron_field(dow, 0, 7)}
    dom_restricted = dom != "*"
    dow_restricted = dow != "*"
    dom_ok = when.day in dom_set
    dow_ok = (when.weekday() + 1) % 7 in dow_set
    if dom_restricted and dow_restricted:
        return dom_ok or dow_ok
    return dom_ok and dow_ok


_BEAT_FILES = ("CLAUDE.md", "STATUS.md", "MEMORY.md")
_BEAT_INLINE_CAP = 6000


def _beat_entry(name, path, text):
    """What the beat says about one changed file. STATUS.md: its live
    `## Open loops` section only (status_sections), never the history
    above or below it, cut at _BEAT_INLINE_CAP with a note. CLAUDE.md
    and MEMORY.md: a pointer, never the body: the identity file is in
    the system prompt already, and MEMORY.md is append-only history."""
    from cousin_lib import status_sections
    if name == "STATUS.md":
        section = status_sections.open_loops_section(text)
        if not section:
            return ("--- STATUS.md changed (%s): it has no `## Open loops` section;"
                    " read the file if you need it ---" % path)
        if len(section) > _BEAT_INLINE_CAP:
            section = (section[:_BEAT_INLINE_CAP]
                       + "\n[... cut at %d characters: read %s for the rest]"
                       % (_BEAT_INLINE_CAP, path))
        return ("--- STATUS.md changed since the last heartbeat (%s); its open loops now ---\n%s\n"
                "--- end STATUS.md open loops ---" % (path, section.rstrip()))
    return ("--- %s changed since the last heartbeat (%s, %d characters):"
            " read it if you need what changed ---" % (name, path, len(text)))


def _compose_beat(home, now, *, only_changes=False):
    """(prompt, commit) for the context beat, or (None, None) when
    composition fails, or, with `only_changes` (the scheduled beat), when
    no identity file changed: a beat that says "nothing changed" was most
    of a quiet cousin's spend (meeting 11 C), and the next tick looks
    again. A manual fire is always delivered. The mtime state is captured here but WRITTEN
    only by commit() - which the tick calls after delivery succeeded.
    The source wrote state before injecting; a failed inject lost the
    delta and the next beat reported 'no changes' over real ones.

    A changed STATUS.md is shown as its live open loops only; a changed
    CLAUDE.md or MEMORY.md as a pointer (_beat_entry)."""
    home = Path(home)
    state_path = home / "data" / "heartbeat-mtimes.json"
    try:
        seen = json.loads(state_path.read_text())
    except (OSError, ValueError):
        seen = {}
    changed, current = [], {}
    for name in _BEAT_FILES:
        path = home / name
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        current[name] = mtime
        if seen.get(name) != mtime:
            changed.append(_beat_entry(name, path, path.read_text(errors="replace")))
    if changed:
        delta = "What changed since the last heartbeat:\n\n" + "\n\n".join(changed)
    elif only_changes:
        return None, None
    else:
        delta = ("No identity files changed since the last heartbeat;"
                 " use cousin-memory search for anything older.")
    prompt = (
        "Context heartbeat. %s\n\nThen run cousin-memory activity"
        " \"<brief current state>\" to checkpoint; cousin-memory"
        " decide only if something non-trivial changed. Finally emit"
        " one line 'Heartbeat at HH:MM'." % delta)

    def commit():
        state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(current))
        tmp.replace(state_path)

    return prompt, commit


def _loop_due(loop, last_fire, now):
    when = datetime.fromtimestamp(now)
    if "cron" in loop:
        minute_start = when.replace(second=0, microsecond=0).timestamp()
        return cron_matches(loop["cron"], when) \
            and last_fire < minute_start
    if "daily_at" in loop:
        try:
            hour, minute = map(int, loop["daily_at"].split(":"))
        except ValueError:
            return False
        days = [d[:3].lower() for d in loop.get("days", [])]
        if days and when.strftime("%a").lower() not in days:
            return False
        target = when.replace(hour=hour, minute=minute, second=0,
                              microsecond=0).timestamp()
        last_day = datetime.fromtimestamp(last_fire).date() \
            if last_fire else None
        # Late is better than skipped: no staleness window, one
        # fire per calendar day.
        return now >= target and last_day != when.date()
    interval = int(loop.get("interval_seconds") or 0)
    return interval > 0 and (now - last_fire) >= interval


def next_due(loop, last_fire, *, now=None, horizon_days=8):
    """The next time the daemon's own due logic would fire this loop:
    interval loops from the last fire (now, when never fired); daily_at
    and cron by scanning forward minute by minute. 0 when nothing within
    the horizon."""
    now = now or time.time()
    if "interval_seconds" in loop:
        interval = int(loop.get("interval_seconds") or 0)
        if interval <= 0:
            return 0
        if not last_fire:
            return int(now)
        return int(max(now, last_fire + interval))
    when = datetime.fromtimestamp(now).replace(second=0, microsecond=0)
    step = 60
    for minute in range(0, horizon_days * 24 * 60):
        candidate = when.timestamp() + minute * step
        if candidate < now - step:
            continue
        if "cron" in loop:
            try:
                if cron_matches(loop["cron"],
                                datetime.fromtimestamp(candidate)):
                    return int(candidate)
            except (ValueError, IndexError):
                return 0
        elif "daily_at" in loop:
            if _loop_due(loop, last_fire, candidate):
                return int(candidate)
    return 0


# Monitor-mode loops: a loop with `monitor` runs a script in the cousin's
# home when it is due, and wakes the model only when the script's stdout
# differs from what it printed at the last fire that did wake it.
MONITOR_TIMEOUT = 60             # seconds, unless the loop sets monitor_timeout
MONITOR_TIMEOUT_MAX = 600
MONITOR_GRACE = 5                # seconds the output may stay open after the script exits
MONITOR_STUCK = 30               # past timeout + grace + this, a run in flight is an error
MONITOR_KEEP_BYTES = 65536       # stdout kept for the next diff (the hash covers all of it)
MONITOR_STATE_CHARS = 65536      # the kept output, JSON-encoded, in loops-state.json
MONITOR_STDERR_CHARS = 300       # of stderr, in the error of a failed run
MONITOR_DIFF_CHARS = 4000
MONITOR_OUTPUT_CHARS = 8000
MONITOR_RESULT_TTL = 600         # a finished run not handled by then is dropped
MONITOR_RETRY_SECONDS = 300      # after a failed run: min(interval, this)
MONITOR_HEADING = "MONITOR CHANGE DETECTED"
# What the script's environment carries over from the daemon's: never the
# rest, so a token the daemon holds does not reach a script the cousin wrote.
MONITOR_ENV_KEEP = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE",
                    "TZ", "TMPDIR", "FRAMEWORK_ROOT")


def _monitor_shape_error(value):
    """Why a monitor value is not a relative path that stays in the home,
    read as text alone, or None."""
    if not isinstance(value, str) or not value:
        return "monitor must be a non-empty path"
    if "\0" in value or any(ch.isspace() for ch in value):
        return ("monitor %r is a file path, never a command line:"
                " no spaces, no arguments" % value)
    if os.path.isabs(value) or value.startswith("~"):
        return "monitor %r must be relative to the cousin home" % value
    norm = os.path.normpath(value)
    if norm == ".":
        return "monitor %r is not a file" % value
    if norm == ".." or norm.startswith(".." + os.sep):
        return "monitor %r escapes the cousin home" % value
    return None


def _monitor_target(home, value):
    """(resolved path, None) for a monitor value that names a place in the
    cousin home, symlinks followed, else (None, why). The path need not
    exist."""
    why = _monitor_shape_error(value)
    if why:
        return None, why
    try:
        base = Path(home).resolve()
        real = (base / value).resolve()
    except (OSError, RuntimeError) as err:
        return None, "monitor %r: %s" % (value, err)
    if base not in real.parents:
        return None, "monitor %r escapes the cousin home" % value
    return real, None


def _policy_refusal(home, value):
    """Why the cousin's policy.toml forbids a monitor, or None. A monitor
    runs a program for the cousin outside its session's PreToolUse hook,
    so a policy that would not let it run that path through Bash (Bash in
    deny_tools or ask, or a deny_bash_patterns match) forbids it here too;
    a policy.toml that cannot be read forbids it (fail closed)."""
    from cousin_lib.runner import policy as policy_mod
    try:
        rules = policy_mod.Policy.load(home)
    except policy_mod.PolicyError as err:
        return "monitor refused: %s" % err
    verdict, reason = rules.decide("Bash", {"command": value})
    if verdict != "allow":
        return ("monitor refused: the cousin's %s does not let it run commands"
                " (%s)" % (policy_mod.FILE, reason))
    return None


def monitor_config_error(entry, home=None):
    """Why a loop's `monitor` / `monitor_timeout` cannot be used, or None.
    The path is relative to the home and must stay in it (symlinks
    resolved). Only that is a config error. A file that is missing, not a
    regular file or not executable, and a policy.toml that does not let the
    cousin run it, are reported by each run (run_monitor), so the loop stays
    loaded and visible and a save never drops it; save_cousin_loops refuses
    a NEW monitor the policy refuses (_new_monitor_refusals). Without
    `home` only the shape."""
    if "monitor" not in entry:
        if "monitor_timeout" in entry:
            return "monitor_timeout without a monitor"
        return None
    value = entry.get("monitor")
    timeout = entry.get("monitor_timeout")
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, int)
                                or not 1 <= timeout <= MONITOR_TIMEOUT_MAX):
        return "monitor_timeout must be a whole number of seconds from 1 to %d" \
            % MONITOR_TIMEOUT_MAX
    if home is None:
        return _monitor_shape_error(value)
    _real, why = _monitor_target(home, value)
    return why


def _new_monitor_refusals(home, entries):
    """For save_cousin_loops: an error per entry that brings a monitor
    the file does not hold yet (a new loop's, or a changed path) and that
    the cousin's policy.toml refuses. A monitor already on file is kept as
    it is, refused or not: an unrelated edit never drops or rewrites it,
    and each run reports the refusal."""
    import tomllib
    try:
        on_file = tomllib.loads((Path(home) / "cousin.toml").read_text()).get("loops", [])
    except (OSError, tomllib.TOMLDecodeError):
        on_file = []
    if isinstance(on_file, dict):
        on_file = [on_file]
    known = {e.get("monitor") for e in on_file if isinstance(e, dict)}
    errors = []
    for idx, entry in enumerate(entries):
        value = entry.get("monitor") if isinstance(entry, dict) else None
        if not value or value in known:
            continue
        why = _policy_refusal(home, value)
        if why:
            errors.append("loops[%d]: %s" % (idx, why))
    return errors


def _exited(proc):
    """True once the script has exited, WITHOUT reaping it: until
    proc.wait() its pid, and so its process group id, cannot be reused, so
    killing the group stays safe."""
    if not hasattr(os, "waitid"):
        return proc.poll() is not None
    try:
        return os.waitid(os.P_PID, proc.pid,
                         os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
    except ChildProcessError:
        return True


def _kill_group(proc):
    import signal
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass


def run_monitor(home, loop):
    """Run a loop's monitor script once, with no arguments and no shell, in
    the cousin home, stdin closed, a small environment (MONITOR_ENV_KEEP
    plus COUSIN_HOME and COUSIN_LOOP). One thread reads stdout and stderr
    with select against a deadline, so nothing here can block: past the
    loop's timeout, or MONITOR_GRACE after the script exited with its output
    still held open (a child that left its process group), the run ends.
    The group is killed before the script is reaped. Returns {"ok": True,
    "hash", "output", "truncated"} (sha256 over every stdout byte, exactly
    as printed; `output` the first MONITOR_KEEP_BYTES decoded) or {"ok":
    False, "error"}: a path or a policy.toml that refuses it (checked
    before anything runs), a missing or refused file, a start that failed,
    a timeout, output left open, a non-zero exit."""
    import hashlib
    import selectors
    import subprocess

    value = loop.get("monitor")
    real, why = _monitor_target(home, value)
    if why:
        return {"ok": False, "error": why}
    why = _policy_refusal(home, value)
    if why:
        return {"ok": False, "error": why}      # the script never runs
    if not real.exists():
        return {"ok": False, "error": "monitor %r: no such file in %s" % (value, home)}
    if not real.is_file():
        return {"ok": False, "error": "monitor %r is not a regular file" % value}
    if not os.access(real, os.X_OK):
        return {"ok": False, "error": "monitor %r is not executable (chmod +x it)" % value}
    timeout = loop.get("monitor_timeout") or MONITOR_TIMEOUT
    env = {k: os.environ[k] for k in MONITOR_ENV_KEEP if k in os.environ}
    env.update(COUSIN_HOME=str(home), COUSIN_LOOP=str(loop.get("name", "")))
    try:
        proc = subprocess.Popen([str(real)], cwd=str(home), env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=True)
    except OSError as err:
        return {"ok": False, "error": "monitor %r did not start: %s" % (value, err)}
    digest = hashlib.sha256()
    kept, errs, total = bytearray(), bytearray(), 0
    sel = selectors.DefaultSelector()
    out_fd = proc.stdout.fileno()
    sel.register(out_fd, selectors.EVENT_READ)
    sel.register(proc.stderr.fileno(), selectors.EVENT_READ)
    deadline = time.monotonic() + timeout
    exited_at, failure = None, None
    try:
        while True:
            now = time.monotonic()
            if exited_at is None and _exited(proc):
                exited_at = now
            if exited_at is not None and not sel.get_map():
                break
            if exited_at is None and now >= deadline:
                failure = "monitor %r timed out after %ds" % (value, timeout)
                break
            if exited_at is not None and now >= exited_at + MONITOR_GRACE:
                failure = ("monitor %r exited but its output stayed open (a child"
                           " outside its process group holds it)" % value)
                break
            if not sel.get_map():
                time.sleep(0.05)        # output closed, the script still runs
                continue
            for key, _mask in sel.select(timeout=0.2):
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    sel.unregister(key.fd)
                elif key.fd == out_fd:
                    digest.update(chunk)
                    total += len(chunk)
                    if len(kept) < MONITOR_KEEP_BYTES:
                        kept.extend(chunk[:MONITOR_KEEP_BYTES - len(kept)])
                elif len(errs) < 4096:
                    errs.extend(chunk[:4096 - len(errs)])
    finally:
        _kill_group(proc)       # the pid is still reserved: not reaped yet
        sel.close()
        for pipe in (proc.stdout, proc.stderr):
            try:
                pipe.close()    # no other thread reads it: this never blocks
            except OSError:
                pass
        rc = proc.wait()
    if failure:
        return {"ok": False, "error": failure}
    if rc != 0:
        tail = errs.decode("utf-8", "replace").strip()[-MONITOR_STDERR_CHARS:]
        return {"ok": False, "error": "monitor %r exited %d%s"
                % (value, rc, (": " + " ".join(tail.split())) if tail else "")}
    return {"ok": True, "hash": digest.hexdigest(),
            "output": bytes(kept).decode("utf-8", "replace"),
            "truncated": total > MONITOR_KEEP_BYTES}


def _cut(text, limit, what):
    if len(text) <= limit:
        return text
    return text[:limit] + "\n[... %s cut at %d characters]" % (what, limit)


def _fit_state(text):
    """(text, cut): the longest start of `text` whose JSON encoding (ASCII,
    as the state file writes it) fits MONITOR_STATE_CHARS. Non-ASCII text
    grows up to twelvefold there."""
    if len(json.dumps(text)) <= MONITOR_STATE_CHARS:
        return text, False
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(json.dumps(text[:mid])) <= MONITOR_STATE_CHARS:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo], True


def _monitor_block(loop, stored, out):
    """The block a changed run adds after the loop's prompt."""
    import difflib
    if stored.get("hash") is None:
        head = ("First run of the monitor script %s: there is no earlier output"
                " to compare." % loop["monitor"])
        diff = None
    else:
        head = ("The output of the monitor script %s changed since the last time"
                " this loop woke you." % loop["monitor"])
        diff = "\n".join(difflib.unified_diff(
            (stored.get("output") or "").splitlines(), out["output"].splitlines(),
            fromfile="previous output", tofile="current output", lineterm=""))
        if stored.get("truncated") or out["truncated"]:
            head += " The output is too long to keep whole; the diff covers only its start."
    parts = [MONITOR_HEADING, head]
    if diff is not None:
        parts += ["--- diff against the previous output ---",
                  _cut(diff, MONITOR_DIFF_CHARS, "diff")]
    parts += ["--- current output ---",
              _cut(out["output"].rstrip("\n"), MONITOR_OUTPUT_CHARS, "output"),
              "--- end of monitor output ---"]
    return "\n".join(parts)


# Runs in flight and finished, keyed "slug|loop". The daemon runs each
# script on a thread of its own, so a slow script never holds the tick;
# its result is handled by the first tick after it ends. Each record
# carries the monitor and timeout it ran with: a result for another
# configuration is never judged against this one.
_monitor_runs = {"lock": threading.Lock(), "inflight": {}, "done": {}}


def _monitor_conf(loop):
    return [loop.get("monitor"), loop.get("monitor_timeout") or MONITOR_TIMEOUT]


def _monitor_run_result(home, loop, key, now, *, background):
    """The finished run for `key`, or None while one runs (one is started
    when none is in flight). Without `background` the run happens here. A
    run still in flight past its timeout + MONITOR_GRACE + MONITOR_STUCK is
    given up on and returned as an error; its late result is dropped."""
    runs, conf = _monitor_runs, _monitor_conf(loop)
    with runs["lock"]:
        done = runs["done"].pop(key, None)
        if (done is not None and done["conf"] == conf
                and now - done["finished"] <= MONITOR_RESULT_TTL):
            return done
        run = runs["inflight"].get(key)
        if run is not None and run["conf"] == conf:
            age = now - run["started"]
            if age <= conf[1] + MONITOR_GRACE + MONITOR_STUCK:
                return None
            del runs["inflight"][key]
            return {"ok": False, "conf": conf, "finished": now,
                    "error": "monitor %r still running %ds after it started (timeout %ds);"
                             " given up" % (conf[0], age, conf[1])}
        token = object()
        runs["inflight"][key] = {"token": token, "started": now, "conf": conf}

    def work():
        out = None
        try:
            out = run_monitor(home, loop)
        except Exception as err:  # noqa: BLE001 - a run never stops the loops
            out = {"ok": False, "error": "%s: %s" % (type(err).__name__, err)}
        finally:
            # whatever happened, the run is no longer in flight
            if out is None:
                out = {"ok": False, "error": "monitor %r: the run ended without a result"
                       % conf[0]}
            out["finished"] = now if not background else time.time()
            out["conf"] = conf
            with runs["lock"]:
                current = runs["inflight"].get(key)
                if current is not None and current["token"] is token:
                    del runs["inflight"][key]
                    runs["done"][key] = out

    if not background:
        work()
        with runs["lock"]:
            return runs["done"].pop(key, None)
    threading.Thread(target=work, name="monitor " + key, daemon=True).start()
    return None


def _monitor_waiting(key, loop, now):
    """True when a finished run for `key`, run with this loop's monitor and
    timeout, waits to be handled. One for another configuration, or older
    than MONITOR_RESULT_TTL (its cousin went down meanwhile), is dropped,
    and the loop's own schedule decides again."""
    with _monitor_runs["lock"]:
        done = _monitor_runs["done"].get(key)
        if done is not None and (done["conf"] != _monitor_conf(loop)
                                 or now - done["finished"] > MONITOR_RESULT_TTL):
            del _monitor_runs["done"][key]
            done = None
        return done is not None


def _drop_runs(slug, loops):
    """Forget finished runs of this cousin's loops that are no longer
    enabled monitor loops (removed, disabled, or without a monitor now)."""
    live = {"%s|%s" % (slug, loop["name"]) for loop in loops if loop.get("monitor")}
    with _monitor_runs["lock"]:
        for key in [k for k in _monitor_runs["done"]
                    if k.startswith(slug + "|") and k not in live]:
            del _monitor_runs["done"][key]


def _prune_monitor_state(state, slug, home):
    """Forget the stored output of a loop that is gone or has no monitor
    any more (a disabled one keeps it), so the state file does not keep
    it for ever. Only when the cousin's loops all load."""
    stored = state.get("monitor") or {}
    mine = [k for k in stored if k.startswith(slug + "|")]
    if not mine:
        return
    loops, errors = load_cousin_loops(home, include_disabled=True)
    if errors:
        return
    keep = {"%s|%s" % (slug, loop["name"]) for loop in loops if loop.get("monitor")}
    for key in mine:
        if key not in keep:
            del stored[key]


def _prune_gone_cousins(state, slugs):
    """Forget the monitor state of cousins that no longer exist."""
    stored = state.get("monitor") or {}
    for key in [k for k in stored if k.partition("|")[0] not in slugs]:
        del stored[key]


def _last_run(state, key):
    """When the loop last ran: its last fire, or a monitor run that woke
    nobody because nothing changed. The due check counts from this, so an
    unchanged monitor runs again at its next due time, not at every tick."""
    checked = ((state.get("monitor") or {}).get(key) or {}).get("checked") or 0
    return max(state["last_fires"].get(key, 0) or 0, checked)


def _monitor_held(state, key, now):
    """True while a failed monitor run waits out its retry backoff."""
    retry_at = ((state.get("monitor") or {}).get(key) or {}).get("retry_at") or 0
    return now < retry_at


def _monitor_due(loop, state, key, now):
    """The due check of a monitor loop: a finished run waiting to be
    handled, or the loop's schedule, unless a failed run's backoff holds it."""
    if _monitor_waiting(key, loop, now):
        return True
    return _loop_due(loop, _last_run(state, key), now) and not _monitor_held(state, key, now)


def _monitor_gate(key, home, loop, state, now, report, *, background):
    """For a due monitor loop: None when nothing is delivered this tick (the
    run is still going, the output did not change, or the run failed),
    else (text, commit): the loop's prompt with the change block, and the
    commit that stores the new hash and output, which the caller runs only
    once the delivery is stored. A failure never counts as a change and
    leaves the stored hash alone; it does not use up the loop's slot
    either: the loop stays due and is tried again after
    min(interval, MONITOR_RETRY_SECONDS)."""
    out = _monitor_run_result(home, loop, key, now, background=background)
    if out is None:
        return None
    stored = state.setdefault("monitor", {}).setdefault(key, {})
    if not out["ok"]:
        interval = int(loop.get("interval_seconds") or 0)
        stored["retry_at"] = now + (min(interval, MONITOR_RETRY_SECONDS) if interval
                                    else MONITOR_RETRY_SECONDS)
        stored["last"] = {"result": "error", "ts": now, "error": out["error"]}
        report["errors"].append("loop %s: monitor failed, not fired: %s" % (key, out["error"]))
        report.setdefault("monitored", []).append((key, "error"))
        _health(report, "monitor:" + key, False, out["error"])
        return None
    _health(report, "monitor:" + key, True)
    stored.pop("retry_at", None)
    if stored.get("hash") == out["hash"]:
        stored["checked"] = now
        stored["last"] = {"result": "no_change", "ts": now}
        report.setdefault("monitored", []).append((key, "no_change"))
        return None
    text = "%s\n\n%s" % (loop["prompt"], _monitor_block(loop, stored, out))

    def commit():
        output, cut = _fit_state(out["output"])
        stored.update(hash=out["hash"], output=output, truncated=out["truncated"] or cut,
                      changed_at=now, checked=now,
                      last={"result": "changed", "ts": now})
        report.setdefault("monitored", []).append((key, "changed"))

    return text, commit


def _fire_worker_loops(config, state, now, report, *, monitor_background=False):
    """A worker cousin has no session and no beats; a due loop runs
    the worker command template from host configuration as a tracked
    background job. The EXIT CODE lands in the job row (the jobs
    module's detached runner writes it back), so a worker failing
    every firing looks failed everywhere loop state is shown - the
    source marked fires successful before the subprocess ran. With no
    worker-cmd configured the loop STAYS DUE and the error names the
    remediation. Returns the errors loading the cousin's loops."""
    import shlex

    from cousin_lib import jobs

    root = FrameworkConfig.from_env().root
    home = root / "cousins" / config.slug
    loops, errors = load_cousin_loops(home)
    report["errors"].extend(errors)
    _prune_monitor_state(state, config.slug, home)
    _drop_runs(config.slug, loops)
    try:
        template = (root / "config" / "worker-cmd").read_text().strip()
    except OSError:
        template = ""
    for loop in loops:
        key = "%s|%s" % (config.slug, loop["name"])
        monitored = bool(loop.get("monitor"))
        if not (_monitor_due(loop, state, key, now) if monitored
                else _loop_due(loop, state["last_fires"].get(key, 0), now)):
            _health(report, "loop:" + key, True)
            continue
        if not template:
            report["errors"].append(
                "worker loop %s due but no worker command configured;"
                " write config/worker-cmd (loop stays due)" % key)
            _health(report, "loop:" + key, False, report["errors"][-1])
            continue
        prompt, monitor_commit = loop["prompt"], None
        if monitored:
            gate = _monitor_gate(key, home, loop, state, now, report,
                                 background=monitor_background)
            if gate is None:
                _health(report, "loop:" + key, True)
                continue
            prompt, monitor_commit = gate
        cmd = [part.replace("{prompt}", prompt)
                   .replace("{home}", str(home))
               for part in shlex.split(template)]
        job_id = jobs.register_job(
            kind="other", title="worker %s" % key,
            spawned_by=config.slug, command=" ".join(cmd))
        log_path = jobs._default_log_path(job_id)
        jobs.set_log_path(job_id, str(log_path))
        jobs.record_spawn(job_id, jobs._spawn_tracked(cmd, log_path, job_id))
        # The RUN is the firing; the rc arrives in the job row when
        # the detached runner finishes.
        if monitor_commit is not None:
            monitor_commit()
        state["last_fires"][key] = now
        report["fired"].append(key)
        _health(report, "loop:" + key, True)
        try:
            _log_fire(config.slug, loop["name"], now)
        except OSError as err:
            report["errors"].append("fire log: %s" % err)
    return errors


def _consume_requests(state, deliver, errors):
    """Fire requests (the console's fire button, `cousin-loops fire`,
    a ready file asking for the beat). Returns ["#id: reason"] for each
    request this call ended failed."""
    failed = []
    con = _db()
    try:
        # POSITIVE filter: this consumer claims only the kinds it
        # actually handles - "mine only if proven", never "mine unless
        # proven otherwise". A negative filter (the first fix here)
        # merely narrowed the kind-eating bug to every kind not yet
        # invented; with the positive form, an unknown kind is
        # invisible to every consumer until one is taught about it,
        # and its TTL expires it loudly.
        rows = con.execute(
            "SELECT * FROM requests WHERE status='pending'"
            " AND kind IN ('fire') ORDER BY id").fetchall()
        for row in rows:
            payload = json.loads(row["payload"] or "{}")
            slug = row["cousin"]
            home = FrameworkConfig.from_env().root / "cousins" / slug
            loops, errs = load_cousin_loops(home)
            errors.extend(errs)
            commit = None
            if payload.get("loop") == "context-heartbeat":
                # The canonical beat by name: the daemon's own
                # composition, its delta committed after delivery like
                # the scheduled beat (the console's fire button and the
                # ready-file trigger both ask for it this way).
                text, commit = _compose_beat(home, time.time())
                if not text:
                    _finish_request(con, row["id"], "failed",
                                    "heartbeat composition failed")
                    failed.append("#%d: heartbeat composition failed"
                                  % row["id"])
                    continue
            else:
                target = next(
                    (l for l in loops
                     if l["name"] == payload.get("loop")), None)
                if target is None:
                    _finish_request(con, row["id"], "failed",
                                    "no such loop %r"
                                    % payload.get("loop"))
                    failed.append("#%d: no such loop %r"
                                  % (row["id"], payload.get("loop")))
                    continue
                text = ("[Framework scheduler: manual fire]\n\n"
                        "### %s\n%s" % (target["name"], target["prompt"]))
            ok = deliver(slug, text)
            if ok and commit is not None:
                commit()
                state["last_beat"][slug] = time.time()
            _finish_request(con, row["id"],
                            "done" if ok else "failed",
                            "" if ok else "delivery failed")
            if not ok:
                failed.append("#%d: delivery failed for %s"
                              % (row["id"], slug))
    finally:
        con.close()
    return failed


_WARN_LADDER = (
    (300, "wrap up tool calls - flip in 5 minutes"),
    (60, "finalize your handoff now - flip in 1 minute"),
    (30, "write data/handoff.md - flip in 30 seconds"),
)


def _walk_timed_flips(state, deliver, do_flip, now, report):
    """Timed flips live in the request store - which is what makes
    them actually fire: the source scheduled them in one process and
    walked an always-empty dict in the other. Warnings at T-5m/1m/30s,
    fire at T-0, done/failed on the row."""
    con = _db()
    try:
        rows = con.execute(
            "SELECT * FROM requests WHERE status='pending'"
            " AND kind='flip' ORDER BY id").fetchall()
        for row in rows:
            payload = json.loads(row["payload"] or "{}")
            fire_at = float(payload.get("fire_at", 0))
            slug = row["cousin"]
            if now < fire_at:
                warns = state.setdefault("timed_warns", {}) \
                    .setdefault(str(row["id"]), [])
                for threshold, text in _WARN_LADDER:
                    key = str(threshold)
                    if key not in warns and fire_at - now <= threshold:
                        deliver(slug, "[cousin-flip] %s" % text)
                        warns.append(key)
                continue
            result = do_flip(slug)
            if result.get("ok"):
                _finish_request(con, row["id"], "done")
            else:
                _finish_request(con, row["id"], "failed",
                                result.get("error", "flip failed"))
            state.get("timed_warns", {}).pop(str(row["id"]), None)
            report["flips"].append(slug)
    finally:
        con.close()


def _snapshot_moved(home, root):
    """True when the session on file recorded a prompt snapshot that is
    not what a start would serve now (a new rule, a law line, a registry
    change): an idle generation is flipped anyway, or the edit never
    reaches it (#33, #280). A session with no record (another kind, an
    old file) is not moved."""
    try:
        recorded = json.loads((Path(home) / "data" / "runner-session.json").read_text()).get(
            "snapshot")
    except (OSError, ValueError, AttributeError):
        return False
    if not recorded:
        return False
    from cousin_lib.runner import snapshot
    now = snapshot.fingerprint(home, root)
    return now is not None and now != recorded


def _fire_daily_flips(state, do_flip, is_alive, now, report):
    """flip_at drivers: late-once per day, and AT MOST ONE flip per
    tick - the tick cadence is the stagger that keeps boot packets
    from assembling simultaneously. A stopped cousin is skipped and
    its day marked done: a flip starts the agent, so flipping a
    cousin the operator stopped would undo the stop.

    The point is that a session is at most a day old, so the flip ends
    a session that started before today's flip time (late when the
    daemon was down at it). A session that started at or after it
    (a cousin spawned or started since), or none at all, is younger
    than the flip point: its day is marked done, not flipped seconds
    after its first turn (boot.generation_started). An idle generation
    (upkeep.generation_idle: nothing but upkeep rows since it started)
    keeps its session too: the flip would cost a handoff and a boot and
    carry nothing (#280), unless its recorded prompt snapshot moved, so a
    new rule still reaches it. It is reported in `idle_flips` and printed
    by the daemon, and flips at the first daily point after it works."""
    from cousin_lib import boot, upkeep
    if report["flips"]:
        return  # a timed flip already used this tick's slot
    when = datetime.fromtimestamp(now)
    framework = FrameworkConfig.from_env()
    for config in framework.list_cousins():
        try:
            at = flip_time(config, framework.root)
        except MissingConfigError as err:
            report["errors"].append(str(err))
            continue
        if not at:
            continue        # a worker, or an explicit flip_at = "never"
        hour, minute = parse_flip_at(at, "flip_at for %s" % config.slug)
        target = when.replace(hour=hour, minute=minute, second=0,
                              microsecond=0).timestamp()
        last = state.setdefault("last_flips", {}).get(config.slug)
        if now >= target and last != str(when.date()):
            started = boot.generation_started(config.home)
            if (started is None or started >= target
                    or not is_alive(config.slug)):
                state["last_flips"][config.slug] = str(when.date())
                continue
            if (upkeep.generation_idle(config.home, started)
                    and not _snapshot_moved(config.home, framework.root)):
                state["last_flips"][config.slug] = str(when.date())
                report.setdefault("idle_flips", []).append(config.slug)
                continue
            result = do_flip(config.slug)
            state["last_flips"][config.slug] = str(when.date())
            report["flips"].append(config.slug)
            if not result.get("ok"):
                report["errors"].append(
                    "daily flip failed for %s: %s"
                    % (config.slug, result.get("error", "?")))
            return  # one per tick


def _remove_ready(path, report, why):
    try:
        path.unlink()
    except OSError as err:
        report["errors"].append("cannot remove %s: %s" % (path, err))
        return
    report["errors"].append("%s removed: %s" % (path, why))


def _fire_ready_files(slug, home, loops, state, deliver, now, report):
    """Trigger files: every <home>/<name>.ready is a request to fire
    now. A name matching a [[loops]] entry delivers that loop's prompt
    (an extra fire that leaves the schedule alone, like a manual
    fire); "context-heartbeat" delivers the daemon's own beat
    composition and commits its delta; a name ending in "-message"
    delivers the file's contents as a literal line. Anything else is
    removed with a report line and never delivered.

    The file is the dedup state, and it commits after delivery like
    everything else: a failed delivery leaves the file where it is,
    reported once (not once per tick), and the next tick tries again.
    An earlier version ran this as a separate watcher process with
    its own tmux path and its own seen-set; here it is a tick step, so
    there is exactly one owner of delivery and one liveness gate."""
    home = Path(home)
    try:
        entries = sorted(p for p in home.iterdir()
                         if p.is_file() and p.name.endswith(READY_SUFFIX))
    except OSError as err:
        report["errors"].append(
            "%s: cannot list ready files: %s" % (slug, err))
        return
    reported = state.setdefault("ready_reported", {})
    by_name = {loop["name"]: loop for loop in loops}
    for path in entries:
        name = path.name[:-len(READY_SUFFIX)]
        key = "%s|%s" % (slug, name)
        commit = None
        if name in by_name:
            text = ("[Framework scheduler: ready-file trigger]\n\n"
                    "### %s\n%s" % (name, by_name[name]["prompt"]))
        elif name == "context-heartbeat":
            text, commit = _compose_beat(home, now)
            if not text:
                report["errors"].append(
                    "%s: heartbeat composition failed; file stays"
                    % path)
                continue
        elif name.endswith("-message"):
            try:
                text = path.read_text(errors="replace").strip()
            except OSError as err:
                report["errors"].append(
                    "%s: unreadable, file stays: %s" % (path, err))
                continue
            if not text:
                _remove_ready(path, report, "empty message")
                continue
        else:
            _remove_ready(path, report,
                          "unknown trigger name %r for %s" % (name, slug))
            continue
        if deliver(slug, text):
            _health(report, "delivery:" + slug, True)
            if commit is not None:
                commit()
                state["last_beat"][slug] = now
            try:
                path.unlink()
            except OSError as err:
                report["errors"].append(
                    "%s delivered but cannot remove the file: %s"
                    % (path, err))
            reported.pop(key, None)
            report["ready"].append(key)
        else:
            _health(report, "delivery:" + slug, False,
                    "delivery failed for %s; the file stays" % path)
            if key not in reported:
                reported[key] = now
                report["errors"].append(
                    "delivery failed for %s; the file stays" % path)


class _CousinNotAlive(Exception):
    """A one-shot whose cousin is down: held pending, not an error."""


def _fire_one_shots(deliver, is_alive, now, report):
    """Tick step 4: fire due one-shots from the scheduler store
    (cousin_lib.schedule) through the daemon's own delivery seam.
    schedule.tick owns the store semantics - mark fired only after
    delivery returned, per-job isolation - and this adapter only maps
    the daemon's seam onto it: the provenance prefix, the liveness
    gate (a down cousin keeps its job pending until it returns), and a
    False delivery counted as the failure it is."""
    from cousin_lib import schedule

    def deliver_one(slug, prompt):
        if not is_alive(slug):
            raise _CousinNotAlive(slug)
        if not deliver(slug, "[cousin-schedule] %s" % prompt):
            raise RuntimeError("delivery failed for %s" % slug)

    def on_error(job_id, err):
        if isinstance(err, _CousinNotAlive):
            return
        report["errors"].append(
            "scheduled job #%d kept pending: %s" % (job_id, err))

    report["scheduled"] = schedule.tick(
        now_ts=int(now), deliver=deliver_one, on_error=on_error)


# Every cousin's memory index is kept level with its sources by the
# daemon, by default: a cousin that never searches still has a fresh
# index, and a search never pays for a big catch-up. A home is checked
# at most this often; the work runs on one background thread, one home
# at a time, so the embedding service is never hit by several homes at
# once and the tick never waits on it.
INDEX_REFRESH_SECONDS = 300

_index_worker = {"thread": None, "queue": [], "last": {}, "done": []}


def _refresh_one(home):
    """One home's pass: the memory indexes, then the chat history's
    (chat_search.refresh). What either did, or None when both were
    current; a chat index that fails is its own error, never the memory
    pass's."""
    from cousin_lib import chat_search, memory_search
    if not (Path(home) / "cousin.toml").is_file():
        return None         # dismissed while it was queued: a pass would make the home again
    out = memory_search.refresh_if_stale(home)
    try:
        chat = chat_search.refresh(home)
    except Exception as err:  # noqa: BLE001 - reported on the home's health row
        chat = {"error": "chat index: %s" % err}
    if chat is None:
        return out
    out = dict(out or {})
    if "error" in chat:
        out["error"] = chat["error"]
    else:
        out["chat"] = chat
    return out


def schedule_index_refresh(now, report, *, homes, refresh=_refresh_one,
                           every=INDEX_REFRESH_SECONDS, background=True):
    """Queue each home not checked in `every` seconds and make sure one
    worker drains the queue. Results of finished passes land in
    report["indexed"] on the next tick."""
    import threading

    state = _index_worker
    report.setdefault("indexed", [])
    while state["done"]:
        report["indexed"].append(state["done"].pop(0))
    for slug, home in homes:
        if now - state["last"].get(slug, 0) < every:
            continue
        state["last"][slug] = now
        if (slug, home) not in state["queue"]:
            state["queue"].append((slug, home))

    def drain():
        while state["queue"]:
            slug, home = state["queue"].pop(0)
            try:
                out = refresh(home)
            except Exception as err:  # noqa: BLE001 - one home never stops the rest
                out = {"error": str(err)}
            if out:
                state["done"].append((slug, out))

    if not background:
        drain()
        while state["done"]:
            report["indexed"].append(state["done"].pop(0))
        return
    thread = state["thread"]
    if state["queue"] and (thread is None or not thread.is_alive()):
        state["thread"] = threading.Thread(
            target=drain, name="index-refresh", daemon=True)
        state["thread"].start()


# Dreaming (dreaming.py): a cousin whose [agent] dreaming is on gets a pass
# when one is due. One worker runs one pass at a time, each in a child
# process of its own (a pass scrubs auth variables, process-wide), so the
# tick never waits on a model.
_dream_worker = {"thread": None, "queue": [], "inflight": set(), "done": []}


def _dream_one(home, root, trigger):
    from cousin_lib import dreaming
    return dreaming.run_child(home, root, trigger)


def schedule_dreams(now, report, *, homes, root, run=_dream_one, background=True):
    """Queue each home a pass is due for (dreaming.due) and make sure one
    worker drains the queue. Finished passes land in report["dreamed"] on
    the next tick, as (slug, verdict)."""
    import threading
    from datetime import datetime
    from cousin_lib import dreaming

    state = _dream_worker
    report.setdefault("dreamed", [])
    while state["done"]:
        report["dreamed"].append(state["done"].pop(0))
    when = datetime.fromtimestamp(now).astimezone()
    for slug, home in homes:
        if slug in state["inflight"]:
            continue
        try:
            trigger = dreaming.due(home, when)
        except Exception as err:  # noqa: BLE001 - one home never stops the rest
            report["errors"].append("dreaming %s: %s" % (slug, err))
            _health(report, "dream-due:" + slug, False, err)
            continue
        _health(report, "dream-due:" + slug, True)
        if trigger:
            state["inflight"].add(slug)
            state["queue"].append((slug, home, trigger))

    def drain():
        while state["queue"]:
            slug, home, trigger = state["queue"].pop(0)
            try:
                out = run(home, root, trigger)
            except Exception as err:  # noqa: BLE001 - one pass never stops the rest
                out = {"result": "error", "error": str(err)}
            finally:
                state["inflight"].discard(slug)
            state["done"].append((slug, out))

    if not background:
        drain()
        while state["done"]:
            report["dreamed"].append(state["done"].pop(0))
        return
    thread = state["thread"]
    if state["queue"] and (thread is None or not thread.is_alive()):
        state["thread"] = threading.Thread(target=drain, name="dreaming", daemon=True)
        state["thread"].start()


# Skills (skills_check.py): every skills_check.CHECK_EVERY seconds, every
# approved skill is checked for staleness in a thread of its own (a run
# may fetch, within its time budget); the run's summary lands in
# report["skills_checked"] on the next tick.
_skills_worker = {"thread": None, "done": []}


def schedule_skills_check(now, report, *, root, run=None, background=True):
    """Start a staleness run when one is due (skills_check.due) and none is
    running; report finished ones."""
    import threading
    from cousin_lib import skills_check

    state = _skills_worker
    report.setdefault("skills_checked", [])
    while state["done"]:
        report["skills_checked"].append(state["done"].pop(0))
    thread = state["thread"]
    if thread is not None and thread.is_alive():
        return
    if not skills_check.due(root, now=now) or skills_check.running(root):
        return
    run = run or (lambda: skills_check.check_all(root))

    def work():
        try:
            out = run()
        except Exception as err:  # noqa: BLE001 - a run never stops the loops
            out = {"error": "%s: %s" % (type(err).__name__, err)}
        state["done"].append(out)

    if not background:
        work()
        while state["done"]:
            report["skills_checked"].append(state["done"].pop(0))
        return
    state["thread"] = threading.Thread(target=work, name="skills-check", daemon=True)
    state["thread"].start()


# Standbys (standby.py): a cousin with a [standby] table is synced to its
# other machine every `every_minutes`, one at a time, in a thread: a sync
# reads databases and waits on ssh. A sync's outcome lands in
# report["standbys"] on the next tick, as (slug, error or None).
_standby_worker = {"thread": None, "queue": [], "inflight": set(), "done": []}


def _sync_one(home, root):
    from cousin_lib import standby
    return standby.sync(home, root)


def schedule_standby(now, report, *, homes, root, run=_sync_one, background=True):
    """Queue each home whose sync is due and make sure one worker drains
    the queue."""
    import threading
    from cousin_lib import standby

    state = _standby_worker
    report.setdefault("standbys", [])
    while state["done"]:
        report["standbys"].append(state["done"].pop(0))
    for slug, home in homes:
        if slug in state["inflight"]:
            continue
        try:
            is_due = standby.due(home, now)
        except standby.StandbyError as err:        # a [standby] that cannot be used
            report["standbys"].append((slug, str(err)))
            continue
        if is_due:
            state["inflight"].add(slug)
            state["queue"].append((slug, home))

    def drain():
        while state["queue"]:
            slug, home = state["queue"].pop(0)
            error = None
            try:
                run(home, root)
            except standby.Promoted:
                pass                   # it is held and its operator told: no fault to repeat
            except Exception as err:  # noqa: BLE001 - one sync never stops the rest
                error = standby.fault(home, err, time.time())
            finally:
                state["inflight"].discard(slug)
            state["done"].append((slug, error))

    if not background:
        drain()
        while state["done"]:
            report["standbys"].append(state["done"].pop(0))
        return
    thread = state["thread"]
    if state["queue"] and (thread is None or not thread.is_alive()):
        state["thread"] = threading.Thread(target=drain, name="standby", daemon=True)
        state["thread"].start()


DREAM_OK = ("done", "no_change", "budget")


def dream_outcome(out):
    """(ok, error) for a finished pass's verdict: done, no_change and
    budget (a result, not a fault) are ok; error, lost, or anything
    else is a failure, its error the pass's own."""
    out = out if isinstance(out, dict) else {}
    result = out.get("result")
    if result in DREAM_OK:
        return True, None
    return False, out.get("error") or "pass ended %s" % (result or "without a verdict")


def _default_do_flip(slug, reason="flip"):
    from cousin_lib.flip import flip
    return flip(slug, reason=reason)


def daily_flip(do_flip):
    """The daily cadence's flip: the default one says `max_age` (the model
    reads it in its handoff request); an injected one is used as given."""
    if do_flip is _default_do_flip:
        return lambda slug: _default_do_flip(slug, reason="max_age")
    return do_flip


def timed_flip(do_flip):
    if do_flip is _default_do_flip:
        return lambda slug: _default_do_flip(slug, reason="timed flip")
    return do_flip


def _keep_distilled(slug, home, report):
    """Keep the distilled floor level with raw: distill when raw was
    written after the last run. A stat per raw file per tick; the
    distill itself is well under a second. Without it the floor only
    moved at a start or a flip, and the console's memory view said
    "raw has entries newer than the distilled views" nearly always."""
    try:
        from cousin_lib import distill
        if distill.distill_if_behind(home):
            report["distilled"].append(slug)
    except Exception as err:  # noqa: BLE001 - never costs the tick
        report["errors"].append("distill failed for %s: %s" % (slug, err))
        _health(report, "distill:" + slug, False, err)
        return
    _health(report, "distill:" + slug, True)


UPKEEP_CHECK_SECONDS = 3600


def _check_upkeep(slug, home, state, now, report):
    """A cousin with [agent] upkeep_alarm_percent set: hourly, its last 7
    days' upkeep plus own schedules against the alarm, as the health row
    `upkeep:<slug>` (#288). Off (0) checks nothing and keeps no row."""
    last = state.setdefault("last_upkeep", {}).get(slug, 0)
    if now - last < UPKEEP_CHECK_SECONDS:
        return
    state["last_upkeep"][slug] = now
    try:
        from cousin_lib import upkeep
        result = upkeep.alarm(home, now=now)
    except Exception as err:  # noqa: BLE001 - never costs the tick
        report["errors"].append("upkeep check failed for %s: %s" % (slug, err))
        return
    if result is not None:
        _health(report, "upkeep:" + slug, result[0], result[1])
        return
    # the alarm is off: a row it left failing says ok once, or it would
    # read failing for the week health keeps a row
    try:
        from cousin_lib import health
        row = health.read(FrameworkConfig.from_env().root).get("upkeep:" + slug)
    except Exception:  # noqa: BLE001 - never costs the tick
        return
    if row and row.get("state") == "failing":
        _health(report, "upkeep:" + slug, True, None)


def tick(*, deliver, is_alive, now=None, do_flip=_default_do_flip,
         index_refresh=False, dreams=False, skills=False, standbys=False,
         monitor_background=False):
    """One scheduler tick, per docs/reference/loops.md: per-cousin
    exception isolation, liveness gate, coalesced delivery,
    commit-after-delivery, request consumption, one-shot firing
    (_fire_one_shots), persist. Returns a report.

    report["health"] is [(key, ok, error)], one result per component
    the tick ran (cousin_lib.health folds it into data/health.json):
    `cousin:<slug>` the cousin's walk (an exception, or loops that do
    not load), `loop:<slug>|<name>` a loop's due check (a worker's: its
    firing), `delivery:<slug>` a delivery to the cousin, `distill:<slug>`,
    `monitor:<slug>|<name>` a monitor loop's script run (a failure
    fails), `requests`, `schedules`, `index-refresh` and `index:<slug>`,
    `dream-due:<slug>` and `dreaming:<slug>` (a finished pass: error or
    lost fails, done, no_change and budget are ok), `skills-check` (a
    staleness run of the approved skills, skills_check.py),
    `standby:<slug>` (a sync to its other machine, standby.py), `outbox`,
    `meetings`, `chat-redelivery`.

    A loop with `monitor` runs its script first (_monitor_gate) and is
    delivered only when the script's output changed; with
    `monitor_background` (the daemon) the script runs on a thread and its
    result is handled by a later tick, so the tick never waits on it."""
    now = now or time.time()
    state = _load_state()
    report = {"fired": [], "errors": [], "requests": 0, "flips": [],
              "idle_flips": [], "ready": [], "scheduled": 0, "distilled": [],
              "health": []}
    # Expire first: the first tick after downtime must not fire a timed
    # flip or a manual fire that outlived its TTL (it never fires late).
    expire_stale_requests(now=now)
    _walk_timed_flips(state, deliver, timed_flip(do_flip), now, report)
    _fire_daily_flips(state, daily_flip(do_flip), is_alive, now, report)
    _prune_gone_cousins(state, {c.slug for c in FrameworkConfig.from_env().list_cousins()})
    for config in FrameworkConfig.from_env().list_cousins():
        walk_errors = []
        try:
            slug = config.slug
            if config.type == "worker":
                from cousin_lib import supervisor
                if supervisor.is_held(config.home):    # an imported copy, not started yet
                    continue
                walk_errors += _fire_worker_loops(
                    config, state, now, report, monitor_background=monitor_background)
                continue
            home = FrameworkConfig.from_env().root / "cousins" / slug
            _keep_distilled(slug, home, report)
            _check_upkeep(slug, home, state, now, report)
            if not is_alive(slug):
                continue
            loops, errors = load_cousin_loops(home)
            report["errors"].extend(errors)
            walk_errors += errors
            _prune_monitor_state(state, slug, home)
            _drop_runs(slug, loops)
            # Trigger files first: each is its own delivery, so its
            # removal maps one-to-one onto a delivery that succeeded.
            _fire_ready_files(slug, home, loops, state, deliver, now,
                              report)
            # The beat first, then loops - one coalesced delivery.
            sections = []
            beat_commit = None
            interval = config.heartbeat_seconds
            last_beat = state["last_beat"].get(slug, 0)
            if interval > 0 and (now - last_beat) >= interval:
                beat_prompt, beat_commit = _compose_beat(home, now, only_changes=True)
                if beat_prompt:
                    sections.append(("context-heartbeat", beat_prompt))
                    # a change waits for its delivery: not quiet even if
                    # this delivery fails
                    state.get("beat_checked", {}).pop(slug, None)
                else:
                    # due, nothing changed: no beat, so last_beat stays; the
                    # console reads this as quiet, not as due now (#305)
                    state.setdefault("beat_checked", {})[slug] = now
            due, monitor_commits = [], []
            for loop in loops:
                key = "%s|%s" % (slug, loop["name"])
                monitored = bool(loop.get("monitor"))
                try:
                    # a finished monitor run is handled whether or not the
                    # loop is still due: it was due when the run started
                    is_due = (_monitor_due(loop, state, key, now) if monitored
                              else _loop_due(loop, state["last_fires"].get(key, 0), now))
                    gate = None
                    if is_due and monitored:
                        gate = _monitor_gate(key, home, loop, state, now, report,
                                             background=monitor_background)
                except Exception as err:  # noqa: BLE001 - one loop never stops the rest
                    report["errors"].append("loop %s: %s" % (key, err))
                    _health(report, "loop:" + key, False, err)
                    continue
                _health(report, "loop:" + key, True)
                if not is_due or (monitored and gate is None):
                    continue
                due.append(loop)
                if monitored:
                    sections.append((loop["name"], gate[0]))
                    monitor_commits.append(gate[1])
                else:
                    sections.append((loop["name"], loop["prompt"]))
            if not sections:
                continue
            if len(sections) == 1:
                text = sections[0][1]
            else:
                text = ("[Framework scheduler: %d loops due this tick"
                        " - handle in order]\n\n" % len(sections)
                        + "\n\n".join("### %s\n%s" % (name, prompt)
                                      for name, prompt in sections))
            # Commit-after-delivery: a failed injection leaves the
            # beat's delta unconsumed and every due loop still due.
            if deliver(slug, text):
                _health(report, "delivery:" + slug, True)
                if beat_commit is not None:
                    beat_commit()
                    state["last_beat"][slug] = now
                for commit in monitor_commits:
                    commit()
                for loop in due:
                    key = "%s|%s" % (slug, loop["name"])
                    state["last_fires"][key] = now
                    report["fired"].append(key)
                    try:
                        _log_fire(slug, loop["name"], now)
                    except OSError as err:
                        report["errors"].append("fire log: %s" % err)
            else:
                report["errors"].append(
                    "delivery failed for %s; loops stay due" % slug)
                _health(report, "delivery:" + slug, False,
                        report["errors"][-1])
        except Exception as err:
            # Per-cousin isolation: one flaky cousin never starves
            # the rest of the walk.
            report["errors"].append("%s: %s" % (config.slug, err))
            walk_errors.append("%s: %s" % (type(err).__name__, err))
        finally:
            _health(report, "cousin:" + config.slug, not walk_errors,
                    walk_errors[0] if walk_errors else None)
    failed = _consume_requests(state, deliver, report["errors"])
    _health(report, "requests", not failed, "; ".join(failed or ()))
    try:
        _fire_one_shots(deliver, is_alive, now, report)
    except Exception as err:
        # A broken scheduler store never costs the loops their tick.
        report["errors"].append("one-shots: %s" % err)
        _health(report, "schedules", False, err)
    else:
        kept = [e for e in report["errors"] if e.startswith("scheduled job #")]
        _health(report, "schedules", not kept, kept[0] if kept else None)
    if index_refresh:
        try:
            root = FrameworkConfig.from_env().root
            schedule_index_refresh(now, report, homes=[
                (c.slug, root / "cousins" / c.slug)
                for c in FrameworkConfig.from_env().list_cousins()
                if c.type != "worker"])
        except Exception as err:
            report["errors"].append("index refresh: %s" % err)
            _health(report, "index-refresh", False, err)
        else:
            _health(report, "index-refresh", True)
        for slug, out in report.get("indexed", []):
            error = out.get("error") if isinstance(out, dict) else None
            _health(report, "index:" + slug, not error, error)
    if dreams:
        try:
            root = FrameworkConfig.from_env().root
            schedule_dreams(now, report, root=root, homes=[
                (c.slug, root / "cousins" / c.slug)
                for c in FrameworkConfig.from_env().list_cousins()
                if c.type != "worker"])
        except Exception as err:
            report["errors"].append("dreaming: %s" % err)
            _health(report, "dreaming", False, err)
        else:
            _health(report, "dreaming", True)
        for slug, out in report.get("dreamed", []):
            _health(report, "dreaming:" + slug, *dream_outcome(out))
    if skills:
        try:
            schedule_skills_check(now, report, root=FrameworkConfig.from_env().root)
        except Exception as err:
            report["errors"].append("skills check: %s" % err)
            _health(report, "skills-check", False, err)
        else:
            failed = [out.get("error") for out in report.get("skills_checked", [])
                      if isinstance(out, dict) and out.get("error")]
            _health(report, "skills-check", not failed, failed[0] if failed else None)
    if standbys:
        try:
            root = FrameworkConfig.from_env().root
            schedule_standby(now, report, root=root, homes=[
                (c.slug, root / "cousins" / c.slug)
                for c in FrameworkConfig.from_env().list_cousins()
                if c.type != "worker"])
        except Exception as err:
            report["errors"].append("standby: %s" % err)
            _health(report, "standby", False, err)
        for slug, error in report.get("standbys", []):
            _health(report, "standby:" + slug, not error, error)
    try:
        from cousin_lib import outbox
        # its own clock, never the tick's start: the outbox's deadline and
        # pass budget have to see the time a slow send actually took
        report["outbox"] = outbox.drain(FrameworkConfig.from_env().root)
    except Exception as err:
        # A broken outbox never costs the loops their tick.
        report["errors"].append("outbox: %s" % err)
        _health(report, "outbox", False, err)
    else:
        _health(report, "outbox", True)
    try:
        report["redelivered"] = _redeliver_chat(report)
    except Exception as err:
        # A broken chat store never costs the loops their tick.
        report["errors"].append("chat redelivery: %s" % err)
        _health(report, "chat-redelivery", False, err)
    else:
        failed = [e for e in report["errors"] if e.startswith("chat redelivery")]
        _health(report, "chat-redelivery", not failed, failed[0] if failed else None)
    try:
        from cousin_lib import meetings
        report["meetings"] = meetings.tick(deliver=deliver, now=now)
    except Exception as err:
        # A broken meetings store never costs the loops their tick.
        report["errors"].append("meetings: %s" % err)
        _health(report, "meetings", False, err)
    else:
        _health(report, "meetings", True)
    state["last_tick"] = now
    _save_state(state)
    return report


def _redeliver_chat(report):
    """Every runner cousin's inbound chat rows still waiting for their
    inbox put (chat_api.redeliver_pending): the console or a bridge died
    between storing a message and handing it over. [(slug, [ids])] of the
    rows put; one cousin's broken store is an error, never the walk's end,
    and so is a row its inbox did not take (it stays pending, tried again
    every tick, and `chat-redelivery` fails until it lands)."""
    from cousin_lib.server import chat_api
    out = []
    for config in FrameworkConfig.from_env().list_cousins():
        if config.type == "worker":
            continue
        failed = []
        try:
            ids = chat_api.redeliver_pending(config, failed=failed)
        except Exception as err:  # noqa: BLE001 - per-cousin isolation
            report["errors"].append("chat redelivery: %s: %s" % (config.slug, err))
            continue
        if failed:
            report["errors"].append("chat redelivery: %s: chat rows %s still pending: the"
                                    " inbox did not take them" % (config.slug, failed))
        if ids:
            out.append((config.slug, ids))
    return out


def _default_is_alive(slug):
    """Liveness for a tmux cousin = its chat server answers on its port
    (a lingering pane with a dead server must not receive fires); for a
    runner cousin, delivery.is_alive reads the runner's lock instead and
    never opens the port."""
    import socket

    from cousin_lib import delivery

    def _chat_port_open():
        try:
            config = CousinConfig.load(
                FrameworkConfig.from_env().root / "cousins" / slug)
            with socket.create_connection(
                    ("127.0.0.1", config.require_chat_port()),
                    timeout=1.5):
                return True
        except Exception:
            return False

    home = FrameworkConfig.from_env().root / "cousins" / slug
    return delivery.is_alive(home, fallback=_chat_port_open)


def _default_deliver(slug, text):
    from cousin_lib import delivery

    home = FrameworkConfig.from_env().root / "cousins" / slug
    item = delivery.Item(thread_id=delivery.thread_id("loop", "daemon"),
                         source="loop", body=text)
    # Anything the deliverer does not accept (skipped at a menu, failed,
    # or a queued row for a tmux cousin) is not a delivery: the caller
    # keeps the beat or prompt due. A runner cousin is not waited on: the
    # durable inbox put is the acceptance, and a tick must not block on
    # a turn.
    wait = not isinstance(delivery.backend_for(home), delivery.InboxBackend)
    return delivery.accepted(delivery.deliver(home, item, wait=wait), home)


LOCK_HELD_EXIT = 5    # `run`: another loops daemon holds <root>/run/loops.lock (busy)


class LoopsLockHeld(Exception):
    """Another loops daemon runs on this root: `run` exits LOCK_HELD_EXIT,
    busy, not 2 (configuration), so a supervisor waits for the holder."""


def _fd_path(fd):
    """The path an open fd names (/proc/self/fd), or None where there is
    no /proc to ask."""
    import os
    try:
        return os.readlink("/proc/self/fd/%d" % fd)
    except OSError:
        return None


def hold_loops_lock(root):
    """One clock per root: an exclusive, non-blocking flock on
    <root>/run/loops.lock, held until the returned descriptor is closed
    (the kernel drops it when the process dies, even on SIGKILL). Two
    daemons on one root would each fire every due one-shot, heartbeat,
    [[loops]] entry and daily flip: nothing else claims them. Raises
    LoopsLockHeld when another process holds it.

    flock locks are shared across fork: a worker loop's job runs through
    jobs._spawn_tracked, which forks twice (no exec) from inside this
    process, and the job-runner child would otherwise inherit our copy
    of the fd and keep the lock held after we exit - no clock, until the
    job ends. os.register_at_fork closes our copy in every child forked
    from here on. Once registered, a handler is never unregistered, so a
    process that calls this more than once (every test in one interpreter,
    a daemon that re-acquires after losing the lock) accumulates one
    handler per call; the fd number a stale handler names can be reused
    for something unrelated by the time a later, unrelated fork runs it,
    and closing that would be a bug of its own, not a fix. Each handler
    therefore checks the fd is still open on the same file (device and
    inode) it locked before closing it, and, where /proc/self/fd says,
    at the same path: a deleted lock file's inode can be recycled for a
    new file (a later temporary root, in a test run) that a reused fd
    number then names, and device and inode alone would close it."""
    import fcntl
    import os
    path = Path(root) / "run" / "loops.lock"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        raise LoopsLockHeld("another loops daemon holds %s" % path)
    identity = os.fstat(fd)
    ident_key = (identity.st_dev, identity.st_ino)
    ident_path = _fd_path(fd)

    def _close_in_child():
        try:
            st = os.fstat(fd)
        except OSError:
            return    # already closed: nothing to do
        if (st.st_dev, st.st_ino) != ident_key:
            return    # the fd number was reused for something else; not ours
        if ident_path is not None and _fd_path(fd) != ident_path:
            return    # a recycled inode under another path: not ours either
        try:
            os.close(fd)
        except OSError:
            pass

    os.register_at_fork(after_in_child=_close_in_child)
    return fd


def _record_health(results):
    """Fold one tick's results into data/health.json; a health write
    that fails is a line on stderr, never the tick's failure."""
    import sys
    try:
        from cousin_lib import health
        health.record(FrameworkConfig.from_env().root, results)
    except Exception as err:  # noqa: BLE001 - the record never costs a tick
        print("cousin-loops: health record: %s" % err, file=sys.stderr)


def loops_main(argv=None):
    """cousin-loops: run the daemon, or inspect its state. Exit codes:
    status returns 0 healthy / 1 down-or-never-run, everything else
    0 ok / 2 usage, and `run` exits LOCK_HELD_EXIT (5, busy) when another
    loops daemon holds the root's lock."""
    import argparse
    import os
    import sys

    parser = argparse.ArgumentParser(prog="cousin-loops")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--interval", type=float, default=30.0)
    p.add_argument("--ticks", type=int, default=0,
                   help="run N ticks then exit (0 = forever)")
    sub.add_parser("status")
    sub.add_parser("requests")
    sub.add_parser("flips", help="each cousin's daily flip time and"
                                 " where it comes from")
    p = sub.add_parser("fire")
    p.add_argument("slug")
    p.add_argument("loop")
    args = parser.parse_args(argv)
    try:
        FrameworkConfig.for_command()
    except MissingConfigError as err:
        print("cousin-loops: %s" % err, file=sys.stderr)
        return 2
    if args.cmd == "status":
        status = daemon_status()
        print(status["message"])
        return 0 if status["ok"] else 1
    if args.cmd == "flips":
        framework = FrameworkConfig.from_env()
        default = default_flip_at(framework.root)
        print("install default: %s" % (default or "never"))
        for config in framework.list_cousins():
            try:
                at = flip_time(config, framework.root)
            except MissingConfigError as err:
                print("  %-12s ERROR  %s" % (config.slug, err))
                continue
            if config.type == "worker":
                source = "worker, never flips"
            elif config.flip_at is not None:
                source = "its own cousin.toml"
            else:
                source = "install default"
            print("  %-12s %-6s %s"
                  % (config.slug, at or "never", source))
        return 0
    if args.cmd == "requests":
        rows = list_requests()
        if not rows:
            print("(no requests)")
        for row in rows:
            print("#%d %-8s %-6s %s %s"
                  % (row["id"], row["status"], row["kind"],
                     row["cousin"], row["payload"]))
        return 0
    if args.cmd == "fire":
        request_id = submit_request(
            "fire", cousin=args.slug, payload={"loop": args.loop})
        print("request #%d pending; the daemon consumes it on its"
              " next tick" % request_id)
        return 0
    # run: the one clock of this root, for as long as it runs
    root = FrameworkConfig.from_env().root
    try:
        lock_fd = hold_loops_lock(root)
    except LoopsLockHeld as err:
        print("cousin-loops: %s" % err, file=sys.stderr)
        return LOCK_HELD_EXIT
    from cousin_lib import version
    version.announce(root, "loops")         # cousin-upgrade's restart check
    try:
        count = 0
        while True:
            try:
                report = tick(deliver=_default_deliver,
                              is_alive=_default_is_alive, index_refresh=True,
                              dreams=True, skills=True, standbys=True,
                              monitor_background=True)
            except Exception as err:
                # The tick's own failure is the one the daemon dies of:
                # on record before the supervisor restarts it.
                _record_health([("tick", False, "%s: %s"
                                 % (type(err).__name__, err))])
                raise
            _record_health(report["health"] + [("tick", True, None)])
            for slug, out in report.get("indexed", []):
                print("cousin-loops: index %s: %s" % (slug, out),
                      file=sys.stderr)
            for slug, out in report.get("dreamed", []):
                print("cousin-loops: dreaming %s: %s" % (slug, json.dumps(out)),
                      file=sys.stderr)
            for slug in report.get("idle_flips", []):
                print("cousin-loops: daily flip skipped for %s: idle since its"
                      " generation started" % slug, file=sys.stderr)
            for error in report["errors"]:
                print("cousin-loops: %s" % error, file=sys.stderr)
            count += 1
            if args.ticks and count >= args.ticks:
                return 0
            time.sleep(args.interval)
    finally:
        os.close(lock_fd)


if __name__ == "__main__":  # `python -m cousin_lib.loops`: how cousin-supervisor starts it
    import sys
    sys.exit(loops_main())
