"""Token usage from the harness transcripts, through the seam
config/harness.toml defines (docs/reference/console-api.md, "Tokens"). For each
cousin every transcript under its <transcripts_dir> (its sessions and
their subagents) touched inside the series window is scanned
incrementally (a byte offset per file, remembered per server) and each
message's usage summed per UTC calendar day, once per message id: the
harness writes one line per content block, each repeating the usage.
Absent seam: unavailable, with the reason.

Every session is read, not only the one in use: a cousin that flips
daily starts a new session every day, so the current session alone would
fill the 14-day series with today only."""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cousin_lib.config import (MissingConfigError, expand_harness_path,
                               harness_config)

SERIES_DAYS = 14


def _seam(root):
    """(available, reason): the harness seam only."""
    try:
        cfg = harness_config(root)
    except MissingConfigError as err:
        return False, str(err)
    if cfg is None:
        return False, "config/harness.toml absent"
    if not cfg.get("transcripts_dir"):
        return False, "config/harness.toml has no transcripts_dir"
    return True, ""


# The kinds whose runner writes its own usage.db (the SDK's results,
# opencode's answers as the provider reported them, and what an embedded
# cousin's program reports), read from it only.
USAGE_DB_KINDS = ("sdk", "opencode", "embedded")
# The kinds whose usage needs no harness seam: those, and the tmux kind's
# own transcripts under its account's config dir.
OWN_USAGE_KINDS = USAGE_DB_KINDS + ("tmux",)


def _any_sdk(root):
    from cousin_lib.config import FrameworkConfig
    from cousin_lib.delivery import _runner_kind
    try:
        return any(_runner_kind(c.home) in OWN_USAGE_KINDS
                   for c in FrameworkConfig(root).list_cousins())
    except Exception:  # noqa: BLE001 - an unreadable fleet is "no such cousin"
        return False


def _pane_transcripts_dir(root, home):
    """Where a tmux-kind cousin's pane CLI keeps its transcripts: its
    account's config dir (a named claude-login), else the host's ~/.claude;
    projects/<the home, encoded as the harness names it>. None when the
    account cannot be read."""
    from cousin_lib import accounts
    try:
        account = accounts.for_cousin(home, root)
    except accounts.AccountsError:
        return None
    base = account.config_dir if account.config_dir is not None else Path.home() / ".claude"
    return expand_harness_path(str(Path(base) / "projects" / "{home_encoded}"), home)


def availability(root):
    """(available, reason): the harness seam, or any cousin whose usage
    needs none (OWN_USAGE_KINDS)."""
    ok, reason = _seam(root)
    if ok or _any_sdk(root):
        return True, ""
    return False, reason


def _usage_total(usage):
    total = 0
    output = 0
    for key in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                "cache_creation_input_tokens"):
        value = usage.get(key) or 0
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            total += int(value)
            if key == "output_tokens":
                output += int(value)
    # usage["cache_creation"] only splits cache_creation_input_tokens by
    # TTL; adding it too counted every cache write twice.
    return total, output


def _add_line(days, line, seen=None):
    if b'"usage"' not in line:
        return
    try:
        entry = json.loads(line)
    except ValueError:
        return
    if not isinstance(entry, dict):
        return
    ts = entry.get("timestamp") or ""
    day = ts[:10] if isinstance(ts, str) else ""
    if len(day) != 10:
        return
    message = entry.get("message")
    usage = message.get("usage") if isinstance(message, dict) else None
    if not isinstance(usage, dict):
        return
    if seen is not None:
        mid = message.get("id") or entry.get("requestId")
        if mid:
            if mid in seen:
                return
            seen.add(mid)
    total, output = _usage_total(usage)
    bucket = days.setdefault(day, {"total": 0, "output": 0, "read": 0, "creation": 0,
                                   "input": 0})
    bucket["total"] += total
    bucket["output"] += output
    for key, name in (("cache_read_input_tokens", "read"),
                      ("cache_creation_input_tokens", "creation"), ("input_tokens", "input")):
        value = usage.get(key) or 0
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            bucket[name] = bucket.get(name, 0) + int(value)


def _transcripts(root, home, since, base=None):
    if base is None:
        cfg = harness_config(root)
        base = expand_harness_path(cfg["transcripts_dir"], home)
    try:
        return [p for p in base.rglob("*.jsonl")
                if p.stat().st_mtime >= since]
    except OSError:
        return []


def _scan(entry, path):
    try:
        size = path.stat().st_size
    except OSError:
        return
    if size < entry["offset"]:
        entry.update(offset=0, days={}, seen=set())
    if size <= entry["offset"]:
        return
    try:
        with open(path, "rb") as fh:
            fh.seek(entry["offset"])
            chunk = fh.read(size - entry["offset"])
    except OSError:
        return
    cut = chunk.rfind(b"\n")
    if cut < 0:
        return
    data = chunk[:cut + 1]
    for line in data.splitlines():
        _add_line(entry["days"], line, entry["seen"])
    entry["offset"] += len(data)


def _day_buckets(server, home, *, days=SERIES_DAYS):
    """{day: {"total", "output", "read", "creation", "input"}} for one
    cousin. A cousin on one of USAGE_DB_KINDS is read from its
    usage.db ONLY: the SDK also writes the harness's local transcript for
    it, and scanning that too would count its turns
    twice; opencode writes none. Every other
    cousin: every transcript touched in the last `days` days, scanning only
    the bytes appended since the last call on this server. One thread scans
    at a time: a request and the event poller both come here, and two scans
    from one offset would count the new lines twice."""
    from cousin_lib import usage
    from cousin_lib.delivery import _runner_kind
    if _runner_kind(home) in USAGE_DB_KINDS:
        return {day: {"total": b["total"], "output": b["output"], "read": b["cache_read"],
                      "creation": b["cache_creation"], "input": b["input"],
                      "cost": b["cost_usd"]}
                for day, b in usage.day_totals(home, days=days).items()}
    base = None
    if _runner_kind(home) == "tmux":
        # the pane CLI's own transcripts, seam or no seam
        base = _pane_transcripts_dir(server.root, home)
        if base is None:
            return {}
    else:
        try:
            ok, _reason = _seam(server.root)
        except Exception:
            ok = False
        if not ok:
            return {}
    since = (datetime.now(timezone.utc) - timedelta(days=days + 1)).timestamp()
    paths = _transcripts(server.root, home, since, base)
    out = {}
    with server.state.setdefault("tokens_lock", threading.Lock()):
        files = server.state.setdefault("tokens", {}).setdefault(str(home), {})
        for path in paths:
            entry = files.setdefault(str(path), {"offset": 0, "days": {},
                                                 "seen": set()})
            _scan(entry, path)
            for day, bucket in entry["days"].items():
                agg = out.setdefault(day, {"total": 0, "output": 0, "read": 0, "creation": 0,
                                           "input": 0})
                for key in agg:
                    agg[key] += bucket.get(key, 0)
    return out


def day_totals(server, home, *, days=SERIES_DAYS):
    """{day: {"total", "output", "cost_usd"}} for one cousin (_day_buckets);
    cost_usd is None where the usage came from a transcript (no USD figure)."""
    return {day: {"total": b["total"], "output": b["output"], "cost_usd": b.get("cost")}
            for day, b in _day_buckets(server, home, days=days).items()}


def measures_cost(home):
    """True for a cousin whose runner writes usage.db, the one USD measure
    (cost_usd: what its model's side reported, an estimate on a login)."""
    from cousin_lib.delivery import _runner_kind
    return _runner_kind(home) in USAGE_DB_KINDS


def _rate(read, creation, inp):
    """cache_read / (cache_read + cache_creation + input), None with no
    cacheable input at all. A result that carried no usage adds nothing to
    either side: it is left out of the rate, never counted as a miss."""
    seen = read + creation + inp
    return read / seen if seen else None


def cache_days(server, home, *, days=SERIES_DAYS):
    """{day: {"read", "creation", "input", "rate"}}: the prompt-cache hit
    rate per day from the usage the model reported, measured not inferred."""
    return {day: {"read": b["read"], "creation": b["creation"], "input": b["input"],
                  "rate": _rate(b["read"], b["creation"], b["input"])}
            for day, b in _day_buckets(server, home, days=days).items()}


def cache(server, home, *, days=SERIES_DAYS):
    """The tokens view's cache block: the rate over the window and one row
    per day of it, oldest first (a day with no usage: zeros and rate None)."""
    per = cache_days(server, home, days=days)
    today = _today()
    rows = []
    for back in range(days - 1, -1, -1):
        day = (today - timedelta(days=back)).isoformat()
        b = per.get(day, {"read": 0, "creation": 0, "input": 0, "rate": None})
        rows.append(dict(b, day=day))
    return {"rate": _rate(sum(r["read"] for r in rows), sum(r["creation"] for r in rows),
                          sum(r["input"] for r in rows)),
            "days": rows}


def _today():
    return datetime.now(timezone.utc).date()


def series(server, home, *, days=SERIES_DAYS):
    """One row per day, oldest first: {"day", "total", "output",
    "cost_usd"}; cost_usd is the day's sum in USD (0.0 on a day with no
    usage), None for a cousin with no USD measure (measures_cost)."""
    totals = day_totals(server, home)
    measured = measures_cost(home)
    today = _today()
    out = []
    for back in range(days - 1, -1, -1):
        day = (today - timedelta(days=back)).isoformat()
        bucket = totals.get(day, {"total": 0, "output": 0, "cost_usd": 0.0})
        cost = bucket.get("cost_usd")
        out.append({"day": day, "total": bucket["total"],
                    "output": bucket["output"],
                    "cost_usd": (round(float(cost or 0.0), 6) if measured else None)})
    return out


def cap(home):
    """{"limit", "spent_today"} for one cousin: limit the [agent]
    daily_cost_cap_usd in force (runner/cost_cap.py), None when off or not
    read on the cousin's lane; spent_today the current UTC day's USD
    (usage.spent_today), None for a cousin with no USD measure."""
    from cousin_lib import agent_settings, usage
    from cousin_lib.delivery import _runner_kind
    from cousin_lib.runner import cost_cap
    lanes = agent_settings.SCHEMA[cost_cap.KEY]["lanes"]
    limit = cost_cap.limit_of(home) if _runner_kind(home) in lanes else 0.0
    spent = usage.spent_today(home) if measures_cost(home) or limit else None
    return {"limit": limit or None,
            "spent_today": None if spent is None else round(spent, 6)}


def today_total(server, home):
    ok, _reason = availability(server.root)
    if not ok:
        return 0
    return day_totals(server, home).get(_today().isoformat(),
                                        {"total": 0})["total"]
