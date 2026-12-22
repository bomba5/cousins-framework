"""Usage limits: what an account's windows last said, for every cousin on it.

The agent CLI tells a runner about its account's usage windows as it
works (a RateLimitEvent). The window belongs to the account, not to the
cousin that happened to hear of it, so the runner notes it here:
`<root>/data/limits.json`, one entry per account and window, written
under data/limits.json.lock:

    {"<account>": {"<window>": {
        "status": "allowed" | "allowed_warning" | "rejected",
        "overage": <a rejection the overage absorbed: turns still run>,
        "utilization": <0-1, the last number seen>, "utilization_at": ts,
        "resets_at": ts | null, "model": <of the turn that heard it>,
        "at": ts, "told": <ts of the notice to the operator>}}}

The CLI gives a number only while it warns. An event without one says
nothing about how much is used, so the last number stays until the window
resets.

A window that stops turns is told once, by the first cousin that meets it
(`observe`'s `tell`, `notice`): one chat message per account, window and
reset, however many cousins wait on it. Only the `sdk` kind reports here:
`tmux` learns of a limit without its window or reset time, and `opencode`
retries by itself."""
import contextlib
import fcntl
import json
import os
import time
from datetime import datetime
from pathlib import Path

PATH = ("data", "limits.json")
# a window with no reset time cannot say when it is a new one: its notice
# holds for this long, and the window for as long after its last event
UNDATED_S = 6 * 3600
# how long to wait for the file's lock: a holder writes a chat row at most
# (sqlite waits 5 s for its own); one that hangs must not hold a runner's stop
LOCK_WAIT_S = 6.0
_NUMBERS = ("at", "resets_at", "utilization", "utilization_at", "told")
# the windows that hold every model of the account; any other may be one
# model's own, so a cousin on another model can still be answered
WHOLE_ACCOUNT = {"five_hour": "5-hour", "seven_day": "7-day"}


def _path(root):
    return Path(root).joinpath(*PATH)


def _sound(row):
    return isinstance(row, dict) and row.get("at") is not None and all(
        row.get(k) is None or type(row[k]) in (int, float) for k in _NUMBERS)


def _read(root):
    try:
        data = json.loads(_path(root).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {name: {w: row for w, row in windows.items() if _sound(row)}
            for name, windows in data.items() if isinstance(windows, dict)}


def _write(root, data):
    path = _path(root)
    tmp = path.with_name("%s.%d.tmp" % (path.name, os.getpid()))
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    os.replace(tmp, path)


@contextlib.contextmanager
def _locked(root):
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a") as f:
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("%s is held by another process" % f.name) from None
                time.sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _over(row, now):
    """The window has reset: what it said holds no more."""
    until = row.get("resets_at")
    if until is None:
        return now - row["at"] >= UNDATED_S
    return until <= now


def stops(row):
    """The window refuses turns now (a rejection no overage absorbed)."""
    return row.get("status") == "rejected" and not row.get("overage")


def observe(root, account, *, window, status, resets_at=None, utilization=None,
            overage=False, model=None, at=None, tell=None):
    """Note one event. The first stop of a window calls `tell(row)`; it
    counts as told only when that returned, so a notice that failed is
    tried again by the next cousin the window stops. True when it told."""
    at = time.time() if at is None else at
    window = window or "limit"
    with _locked(root):
        data = {name: {w: r for w, r in windows.items() if not _over(r, at)}
                for name, windows in _read(root).items()}
        windows = data.setdefault(account, {})
        row = windows.get(window)
        if resets_at is not None and resets_at <= at:
            return False                # an event of a window already gone
        if row is not None and resets_at is None:
            resets_at = row.get("resets_at")    # it does not say: the window we know
        elif row is not None and row.get("resets_at") not in (None, resets_at):
            if at < row.get("at", 0):
                return False            # the reset moved since this event
            row = None
        row = dict(row or {})
        if row.get("told") and row.get("resets_at") is None and at - row["told"] >= UNDATED_S:
            row["told"] = None          # that notice was about an earlier window
        if at >= row.get("at", 0):      # two runners' events can cross
            row.update(status=status, overage=bool(overage), resets_at=resets_at,
                       model=model, at=at)
            if utilization is not None:
                row.update(utilization=utilization, utilization_at=at)
        told = False
        try:
            if tell is not None and stops(row) and not row.get("told"):
                tell(row)
                row["told"] = at
                told = True
        finally:
            windows[window] = row
            _write(root, {name: w for name, w in data.items() if w})
        return told


def view(root, now=None):
    """{account: [window]} for the console: the windows that have not reset,
    the ones that stop turns first."""
    now = time.time() if now is None else now
    out = {}
    for name, windows in _read(root).items():
        rows = [{"type": w, "stopped": stops(r), "whole_account": w in WHOLE_ACCOUNT,
                 **{k: r.get(k) for k in ("status", "overage", "utilization",
                                          "utilization_at", "resets_at", "model", "at")}}
                for w, r in windows.items() if not _over(r, now)]
        if rows:
            out[name] = sorted(rows, key=lambda r: (not r["stopped"], r["type"]))
    return out


def notice(account, window, row):
    """The one message about a window that stops turns."""
    until = row.get("resets_at")
    resets = ("It resets %s." % datetime.fromtimestamp(until).astimezone().strftime(
        "%Y-%m-%d %H:%M %Z") if until else "The reset time is not known.")
    whole = WHOLE_ACCOUNT.get(window)
    if whole:
        return ("Account %s has reached its %s usage limit. %s Every cousin on this account"
                " waits until then. Messages are kept and answered after the reset."
                % (account, whole, resets))
    return ("Account %s has reached a usage limit (%s)%s. %s The cousins it stops wait until"
            " then. Messages to them are kept and answered after the reset. A cousin on"
            " another model may still answer."
            % (account, str(window).replace("_", " "),
               " on %s" % row["model"] if row.get("model") else "", resets))


def tell_operator(home, slug, account, window, row):
    """`notice` as one row on this cousin's chat with its operator; without
    an [operator] name there is nobody to tell."""
    from cousin_lib.accounts import operator_row
    from cousin_lib.config import CousinConfig
    operator = CousinConfig.load(Path(home)).operator_name
    if operator:
        operator_row(home, operator, slug, notice(account, window, row), user="cousin-runner")
