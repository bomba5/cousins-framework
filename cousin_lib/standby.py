"""cousin-standby: a second machine that can take a cousin over.

A cousin with a `[standby]` table in its cousin.toml has a mirror on
another machine, kept over ssh with the host's own keys:

    [standby]
    target = "ana@shelf"             # an ssh destination
    folder = "~/cousins-standby"     # where the mirrors are kept there
    root = "~/cousins-framework"     # the install a promote puts it into
    every_minutes = 15
    secrets = false                  # true: its secrets are kept there too
    best_effort = false              # true: that machine is not always on

The loops daemon syncs it (loops.schedule_standby): what changed since
the last sync, read as an export reads it (export_home.py: databases by
VACUUM INTO, the inbox first), so the mirror is always one consistent
moment. The other side is standby_mirror.py, one stdlib file that this
module copies there and keeps current. The mirror is files, not a
cousin, so nothing there can start by accident.

Two ways it becomes the live one, both a person's act:

- `cousin-standby handover <slug>` here, for planned work: stop, a last
  sync, promote there. Nothing is lost.
- `python3 ~/cousins-standby/standby.py promote <slug>` there, when this
  machine is gone. What happened after the last sync is lost.

The fence: a promoted mirror says so. This side asks at every sync and
at every start of the runner (`fence`), and then holds the cousin here and
says so on its chat. While a promote is not finished a start is only put
off: it may fail there yet, and then this copy is the only one.
`setup` never does: a mirror promoted earlier is refused, or set aside
with `--replace`, because the cousin may have come home since.
The gap that stays: when this machine lives but cannot reach the other
one, it cannot know. That is why a promote asks for --force while the
last sync is young.
"""
import argparse
import contextlib
import fcntl
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from cousin_lib import atomic, bundle, bundle_boot, export_home, standby_mirror, version
from cousin_lib.bundle import BundleError
from cousin_lib.config import CousinConfig, FrameworkConfig, MissingConfigError
from cousin_lib.trace import traced_cli

DEFAULTS = {"folder": "~/cousins-standby", "root": "~/cousins-framework", "every_minutes": 15,
            "secrets": False, "best_effort": False}
MINUTES = (5, 10080)
PROGRAM = "standby.py"
STATUS = "run/standby.json"        # this side's last sync and what the other side said
SENT = "run/standby-sent.json"     # each file as it was when it was last read
CONNECT_S = 8
STATE_S = 900
SYNC_S = 3600
VERIFY_EVERY = 86400               # seconds between two full readings of the mirror
PREPARE_S = 900
FENCE_S = 12
AWAY_S = 7 * 86400                 # `best_effort`: a copy older than this is a fault all the same
# user@host, a host, or a name from ~/.ssh/config: never an option
_TARGET = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@:\[\]-]*\Z")
_PATH = re.compile(r"(~(?=/|\Z)|/)[^\x00-\x1f]*\Z")            # no ~bob: that is a name there
PROMOTING_AGAIN = 60               # seconds until a sync asks again about an unfinished promote
# ssh's words for a machine that is not there, or went away in the middle. Any
# other failure is Unreachable only: a key refused, a port closed, no banner
_AWAY = re.compile(
    r"^ssh: Could not resolve hostname |^Timeout, server |^Connection to .* closed by remote host"
    r"|^Connection to UNKNOWN port 65535 timed out"     # no answer behind a jump host
    r"|(connect to host .*|connect failed|Read from remote host .*|send disconnect|Connection to .*): "
    r"(No route to host|Network is unreachable|Host is down|(Connection|Operation) timed out"
    r"|Broken pipe|Connection reset)", re.M)


class StandbyError(Exception):
    """One line for the person or the health row."""


class Unreachable(StandbyError):
    """ssh got no answer: nothing is known about the other side."""


class Away(Unreachable):
    """No machine answered: it is off, asleep or not on the network."""


class Promoted(StandbyError):
    """The mirror was promoted: this copy must not run."""

    def __init__(self, slug, info):
        self.info = info
        super().__init__("the standby of %s was promoted on %s at %s: the cousin lives there now,"
                         " and this copy stays stopped" % (slug, info["host"], info["at"]))


class Promoting(StandbyError):
    """A promote began there and is not finished: this copy must not
    start. One that runs goes on until the answer is known."""

    def __init__(self, slug, info):
        super().__init__("the standby of %s is being promoted on %s, since %s: this copy waits until"
                         " that is over. If it was cut off there, run it again: standby.py promote %s"
                         % (slug, info["host"], info["at"], slug))


def _promoted(slug, state):
    """Promoted, Promoting or None, by what the mirror's state says."""
    info = state.get("promoted")
    return info and (Promoted if info["done"] else Promoting)(slug, info)


def settings(home):
    """The [standby] table with its defaults, or None when there is none.
    StandbyError when it cannot be used."""
    import tomllib
    try:
        table = tomllib.loads((Path(home) / "cousin.toml").read_text()).get("standby")
    except (OSError, tomllib.TOMLDecodeError) as err:
        raise StandbyError("cannot read cousin.toml: %s" % err)
    return None if table is None else check(table)


def check(table):
    if not isinstance(table, dict):
        raise StandbyError("[standby] must be a table")
    unknown = sorted(set(table) - set(DEFAULTS) - {"target"})
    if unknown:
        raise StandbyError("[standby] has no key %r" % unknown[0])
    conf = dict(DEFAULTS, **table)
    if not isinstance(conf.get("target"), str) or not _TARGET.match(conf["target"]):
        raise StandbyError("[standby] target must be an ssh destination, such as \"ana@shelf\"")
    for key in ("folder", "root"):
        if not isinstance(conf[key], str) or not _PATH.match(conf[key]):
            raise StandbyError("[standby] %s must be an absolute path there, or start with ~/" % key)
        conf[key] = conf[key].rstrip("/") or "/"
    if conf["folder"] == conf["root"] or conf["folder"].startswith(conf["root"] + "/"):
        raise StandbyError("[standby] folder must not lie inside root")
    every = conf["every_minutes"]
    if isinstance(every, bool) or not isinstance(every, int) or not \
            MINUTES[0] <= every <= MINUTES[1]:
        raise StandbyError("[standby] every_minutes must be a number from %d to %d" % MINUTES)
    for key in ("secrets", "best_effort"):
        if not isinstance(conf[key], bool):
            raise StandbyError("[standby] %s must be true or false" % key)
    return conf


# ------------------------------------------------------------ the other side

def there(path):
    """A path of the other machine for its shell: ~/ is its home."""
    if path == "~":
        return '"$HOME"'
    return '"$HOME"/' + shlex.quote(path[2:]) if path.startswith("~/") else shlex.quote(path)


def ssh(conf, command, *, stdin=None, timeout=90):
    """Run `command` there. Unreachable when ssh itself failed, Away when
    that was because no machine answered. A command over its time is not
    Away: ssh gives up on a dead link after about 75 s."""
    argv = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=%d" % CONNECT_S,
            "-o", "LogLevel=INFO",             # QUIET in ~/.ssh/config would hide why
            "-o", "ControlPath=none",          # a shared connection hangs once that machine slept
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4", "--",
            conf["target"], command]
    try:
        done = subprocess.run(argv, stdin=stdin or subprocess.DEVNULL, capture_output=True,
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise Unreachable("%s did not answer within %d s" % (conf["target"], timeout))
    except FileNotFoundError:
        raise StandbyError("ssh is not installed here")
    if done.returncode == 255:
        said = done.stderr.decode("utf-8", "replace").strip()
        raise (Away if _AWAY.search(said) else Unreachable)("cannot reach %s: %s" % (
            conf["target"], said.splitlines()[-1] if said else "ssh failed"))
    return done


def call(conf, *args, stdin=None, timeout=90):
    """One command of standby.py there; its JSON answer."""
    command = "python3 %s %s" % (there(conf["folder"] + "/" + PROGRAM),
                                 " ".join(shlex.quote(a) for a in args))
    done = ssh(conf, command, stdin=stdin, timeout=timeout)
    if done.returncode:
        said = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise StandbyError("%s: %s" % (conf["target"], said[-1] if said else
                                       "exit %d" % done.returncode))
    try:
        return json.loads(done.stdout.decode("utf-8").strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise StandbyError("%s gave no answer this version reads" % conf["target"])


def install_program(conf):
    folder, program = there(conf["folder"]), there(conf["folder"] + "/" + PROGRAM)
    with open(standby_mirror.__file__, "rb") as fh:
        done = ssh(conf, "umask 077 && mkdir -p %s && cat > %s.new && mv %s.new %s"
                   % (folder, program, program, program), stdin=fh)
    if done.returncode:
        raise StandbyError("cannot write into %s on %s: %s" % (
            conf["folder"], conf["target"], done.stderr.decode("utf-8", "replace").strip()[-300:]))


def remote_state(conf, slug, verify=False):
    """What the mirror holds. The program there is put in place, or
    brought to this version, first."""
    ask = ["state", slug, "--root", conf["root"]] + (["--verify"] if verify else [])
    ours = bundle.sha256_file(standby_mirror.__file__)
    has = ssh(conf, "test -f %s" % there(conf["folder"] + "/" + PROGRAM))
    if has.returncode:
        install_program(conf)
    state = call(conf, *ask, timeout=STATE_S)
    if state.get("program") != ours:
        install_program(conf)
        state = call(conf, *ask, timeout=STATE_S)
    return state


# ------------------------------------------------------------ a sync

def _read(path):
    try:
        value = json.loads(Path(path).read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def status(home):
    """This side's last sync: {} when there was none."""
    return _read(Path(home) / STATUS)


@contextlib.contextmanager
def _locked(home):
    path = Path(home) / "run" / "standby.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise StandbyError("another sync of this cousin is running")
        yield


def _stamp(path):
    """A file's size, times and mode, its write-ahead log's too: unchanged
    means the last reading still holds."""
    out = []
    for p in (path, Path(str(path) + "-wal")):
        try:
            st = p.stat()
            out += [st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino, st.st_mode]
        except OSError:
            out += [0] * 5
    return out


def _mode(stamp):
    return stamp[4] & 0o755 | 0o600              # what unpacking a tar leaves of a mode


class _Changed(export_home._Home):
    """Packs only what the mirror lacks. A file that has not been touched
    since the last sync is not even read."""

    def __init__(self, home, tar, tmp, have, sent):
        super().__init__(home, tar, tmp)
        self.have, self.sent, self.stamps, self.modes, self.packed = have, sent, {}, {}, 0

    def known(self, rel, entry):
        if self.have.get(rel) == entry:
            return True
        self.packed += 1
        return False

    def add(self, rel):
        stamp = _stamp(self.home / rel)            # before the read: a later write shows
        was = self.sent.get(rel)
        if was and was[0] == stamp and was[1] == self.have.get(rel):
            self.files[rel] = was[1]
        else:
            super().add(rel)
        if rel in self.files:
            self.stamps[rel] = [stamp, self.files[rel]]
            self.modes[rel] = _mode(stamp)

    def text(self, rel, text):
        stamp = _stamp(self.home / rel)
        super().text(rel, text)
        if rel in self.files:
            self.modes[rel] = _mode(stamp)


def _framework(tmp, theirs, parts, sums):
    """The framework's part, made only when the commit there is another."""
    if theirs.get("commit") and theirs["commit"] == export_home.framework_commit() and \
            "framework.bundle" in parts:
        sums["framework.bundle"] = parts["framework.bundle"]
        return dict(theirs)
    return export_home.framework_part(tmp / bundle.FRAMEWORK)


def pack(home, root, conf, state, out, tmp):
    """Write what the mirror lacks into the zip `out`. Returns (manifest,
    the stamps to remember, files packed)."""
    config, parts, sums = CousinConfig.load(home), state.get("parts") or {}, {}
    chosen = export_home.plan(home, root)
    framework = _framework(tmp, state.get("framework") or {}, parts, sums)
    with tarfile.open(tmp / bundle.HOME, "w:gz", compresslevel=3) as tar:
        writer = _Changed(home, tar, tmp, state.get("files") or {},
                          _read(home / SENT).get("files") or {})
        export_home.write_home(writer, chosen)
    memory = export_home._harness_memory(home, root, tmp / bundle.HARNESS_MEMORY)
    (tmp / bundle.INSTALL).write_text(json.dumps(
        export_home.install_part(home, root, config.slug), sort_keys=True))
    (tmp / standby_mirror.BOOT).write_bytes(Path(bundle_boot.__file__).read_bytes())
    names = export_home.secret_names(home, root, chosen)
    if conf["secrets"] and names:
        (tmp / bundle.PLAIN_SECRETS).write_bytes(
            bundle.tar_bytes(export_home.secret_blobs(home, root, chosen)))
    new = []
    for name in standby_mirror.PARTS:
        if (tmp / name).is_file():
            sums[name] = bundle.sha256_file(tmp / name)
            if parts.get(name) != sums[name]:
                new.append(name)
    manifest = {
        "format": bundle.FORMAT, "slug": config.slug, "name": config.name,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": {"host": socket.gethostname(), "home": str(home), "root": str(root)},
        "framework": framework, "files": writer.files, "modes": writer.modes, "links": chosen["links"], "dirs": chosen["dirs"],
        "parts": sums, "gone": chosen["gone"] + writer.gone, "harness_memory": memory, "left_out": chosen["left_out"],
        "secrets": {"carried": bundle.PLAIN_SECRETS in sums, "plain": True, "names": names},
        "standby": {"root": conf["root"], "every_minutes": conf["every_minutes"]}}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr(bundle.MANIFEST, json.dumps(manifest))
        zf.write(tmp / bundle.HOME, bundle.HOME)
        for name in new:
            zf.write(tmp / name, name)
    return manifest, writer.stamps, writer.packed


def _no_worker(home):
    if CousinConfig.load(home).type == "worker":
        raise StandbyError("%s is a worker, and a worker has no standby: it has no start that could"
                           " ask the other machine. Move it with cousin-export" % Path(home).name)


def sync(home, root, *, step=True):
    """Bring the mirror up to date. Returns the new status; every outcome
    is written to run/standby.json. Raises StandbyError, whatever went
    wrong; Promoted holds the cousin here first (`step`)."""
    home, root = Path(os.path.abspath(home)), Path(os.path.abspath(root))
    conf = settings(home)
    if conf is None:
        raise StandbyError("%s has no [standby] (cousin-standby setup)" % home.name)
    started, was = time.time(), status(home)
    if (was.get("target"), was.get("folder", conf["folder"])) != (conf["target"], conf["folder"]):
        was = {}                       # of another mirror: this one has no copy yet
    with _locked(home):
        for left in (home / "run").glob("standby-*/"):    # a killed sync's, secrets and all
            shutil.rmtree(left, ignore_errors=True)
        try:
            _no_worker(home)
            out = _sync(home, root, conf, started, was)
        except Exception as err:  # noqa: BLE001 - a locked database too: on record, and its turn waits
            tried, said = started, str(err)
            if isinstance(err, Promoting):
                tried -= 60 * conf["every_minutes"] - PROMOTING_AGAIN
            elif not isinstance(err, (StandbyError, BundleError, OSError)):
                said = "%s: %s" % (type(err).__name__, err)
            atomic.write_text(home / STATUS, json.dumps(dict(
                was, target=conf["target"], folder=conf["folder"], tried_at=tried, ok=False, error=said,
                promoted=err.info if isinstance(err, Promoted) else None)))
            if isinstance(err, Promoted) and step:
                step_down(home, root, err)
            if isinstance(err, StandbyError):
                raise
            raise StandbyError(said) from err
    return out


def _sync(home, root, conf, started, last):
    slug = CousinConfig.load(home).slug
    verify = started - (last.get("verified_at") or 0) >= VERIFY_EVERY
    state = remote_state(conf, slug, verify)
    promoted = _promoted(slug, state["state"])
    if promoted:
        raise promoted
    with tempfile.TemporaryDirectory(prefix="standby-", dir=home / "run") as tmp:
        tmp = Path(tmp)
        manifest, stamps, packed = pack(home, root, conf, state, tmp / "sync.zip", tmp)
        size = (tmp / "sync.zip").stat().st_size
        with open(tmp / "sync.zip", "rb") as fh:
            call(conf, "receive", slug, stdin=fh, timeout=SYNC_S)
    atomic.write_text(home / SENT, json.dumps({"files": stamps}))
    install, warning = state.get("install") or {}, None
    if install.get("version") != manifest["framework"]["version"] or install.get("pending") or \
            (state.get("framework") or {}).get("commit") != manifest["framework"]["commit"]:
        try:
            install = call(conf, "prepare", slug, timeout=PREPARE_S)
        except StandbyError as err:
            warning = "the framework there is not ready: %s" % err
    warning = warning or _install_warning(install, manifest)
    out = {"target": conf["target"], "folder": conf["folder"], "host": state["host"], "tried_at": started,
           "synced_at": started, "ok": True, "error": None, "warning": warning,
           "verified_at": started if verify else last["verified_at"],
           "seconds": round(time.time() - started, 1), "files": packed, "bytes": size,
           "total_files": len(manifest["files"]), "install": install, "promoted": None,
           "secrets": manifest["secrets"]["carried"],
           "missing_secrets": [] if manifest["secrets"]["carried"] else manifest["secrets"]["names"]}
    atomic.write_text(home / STATUS, json.dumps(out))
    return out


def _install_warning(install, manifest):
    from cousin_lib.import_home import numbers
    theirs, ours = install.get("version"), manifest["framework"]["version"]
    if theirs is None or theirs == "?":
        return "%s there is not an install a promote can use" % install.get("root")
    if numbers(theirs) < numbers(ours) or numbers(theirs)[0] != numbers(ours)[0]:
        return ("the install in %s there runs %s and the cousin %s: a promote would be refused"
                " until it is upgraded (cousin-upgrade)" % (install["root"], theirs, ours))
    return None


# ------------------------------------------------------------ the fence

def fence(home):
    """The runner asks before it starts: None, or the Promoted or Promoting
    that says why this copy must not run. A standby that cannot be reached
    is None: it cannot be known, and a network fault must not stop a
    cousin."""
    slug = Path(home).name
    try:
        conf = settings(home)
        if conf is None:
            return None
        state = call(conf, "state", slug, "--brief", timeout=FENCE_S)["state"]
    except (StandbyError, KeyError):
        return None
    return _promoted(slug, state)


def step_down(home, root, err):
    """Stop this copy, and say so once on its chat. Without a `root` it is
    the runner's own start that asks: held is enough."""
    from cousin_lib import supervisor
    from cousin_lib.accounts import operator_row
    if supervisor.is_held(home):
        return
    by = "its standby was promoted"
    try:
        if root is None:
            supervisor.hold(home, by)
        else:
            supervisor.request(root, "stop", slug=home.name, wait=False, by=by)
    except supervisor.SupervisorUnavailable:
        supervisor.hold(home, by)
    config = CousinConfig.load(home)
    if config.operator_name:
        operator_row(home, config.operator_name, config.slug, str(err)[0].upper() + str(err)[1:]
                     + ". To run it here again, stop it there first.", user="cousin-standby")


def due(home, now):
    """A sync is due: `every_minutes` after the last try. A cousin whose
    standby was promoted has none."""
    conf, last = settings(home), status(home)
    if conf is None or last.get("promoted"):
        return False
    return now - (last.get("tried_at") or 0) >= 60 * conf["every_minutes"]


def fault(home, err, now):
    """What a failed sync tells health: its text. None when the other
    machine is Away and `best_effort` says it may be, until the copy
    there is AWAY_S old."""
    if isinstance(err, Away):
        try:
            conf = settings(home) or DEFAULTS
        except StandbyError:
            conf = DEFAULTS
        if conf["best_effort"] and now - (status(home).get("synced_at") or 0) < AWAY_S:
            return None
    return str(err) or type(err).__name__


# ------------------------------------------------------------ the commands

def _make_room(home, conf, replace):
    """A mirror that a sync would refuse, or step the cousin here down for:
    say so, or set it aside there (`replace`; refused there while the
    cousin it became may run). What was set aside, or None."""
    slug = CousinConfig.load(home).slug
    state, why = remote_state(conf, slug)["state"], None
    source = state.get("source") or {}
    if state.get("promoted"):
        why = "the mirror of %s on %s was promoted at %s" % (slug, conf["target"],
                                                             state["promoted"]["at"])
    elif source and (source["host"], source["home"]) != (socket.gethostname(), str(home)):
        why = "the mirror there is of the cousin on %s in %s" % (source["host"], source["home"])
    if why is None:
        return None
    if not replace:
        raise StandbyError("%s. If this is the live %s now, set that mirror aside with --replace"
                           % (why, slug))
    return call(conf, "retire", slug)["aside"]


def _has_table(text):
    """A [standby] is in this cousin.toml, one that cannot be used too:
    setup puts that right."""
    import tomllib
    try:
        table = tomllib.loads(text).get("standby")
    except tomllib.TOMLDecodeError as err:
        raise StandbyError("cannot read cousin.toml: %s" % err)
    if not isinstance(table, (dict, type(None))):
        raise StandbyError("[standby] must be a table")
    return table is not None


def setup(home, root, table, *, replace=False):
    """Write [standby] and do the first sync. When that fails the table
    and the status go back to what they were. Never steps the cousin
    down."""
    from cousin_lib.console import toml_edit
    home = Path(os.path.abspath(home))
    before, was = (home / "cousin.toml").read_text(), _read(home / STATUS)
    conf, present = check(table), _has_table(before)
    _no_worker(home)
    aside = _make_room(home, conf, replace)
    changes = [("standby", "target", conf["target"])]
    changes += [("standby", key, conf[key] if conf[key] != default else None)
                for key, default in DEFAULTS.items()]
    toml_edit.write_file_keys(home / "cousin.toml", [c for c in changes if c[2] is not None],
                              remove_tables=["standby"] if present else [])
    try:
        return dict(sync(home, root, step=False), aside=aside)
    except StandbyError:
        atomic.write_text(home / "cousin.toml", before)
        if was:
            atomic.write_text(home / STATUS, json.dumps(was))
        else:
            (home / STATUS).unlink(missing_ok=True)
        raise


def off(home):
    """Take [standby] away; the mirror there stays until someone deletes it."""
    from cousin_lib.console import toml_edit
    conf = settings(home)
    if conf is None:
        raise StandbyError("%s has no [standby]" % Path(home).name)
    toml_edit.write_file_keys(Path(home) / "cousin.toml", [], remove_tables=["standby"])
    for name in (STATUS, SENT):
        (Path(home) / name).unlink(missing_ok=True)
    return "%s:%s/%s" % (conf["target"], conf["folder"], Path(home).name)


def _stop(home, root):
    """Stop it for a handover. True when a supervisor did it, False when
    there is none and it did not run."""
    from cousin_lib import delivery, supervisor
    by = "a handover to its standby"
    try:
        answer = supervisor.request(root, "stop", slug=home.name, by=by, timeout=90)
    except supervisor.SupervisorAbsent:
        if delivery.is_alive(home):
            raise StandbyError("it runs without a supervisor: stop it first")
        if not supervisor.is_held(home):
            supervisor.hold(home, by)
        return False
    if not answer.get("ok"):
        raise StandbyError("cannot stop it: %s" % answer.get("error"))
    return True


def _start_again(home, root):
    """After a handover that failed. What became of the cousin here, as it is."""
    from cousin_lib import delivery, supervisor
    slug = home.name
    try:
        answer = supervisor.request(root, "start", slug=slug, timeout=30)
    except supervisor.SupervisorAbsent:
        if delivery.is_alive(home):
            return "%s runs here as before" % slug
        supervisor.release(home)
        return "%s starts here with the supervisor, which is not running" % slug
    except supervisor.SupervisorUnavailable as err:
        return "whether %s runs here is not known: %s" % (slug, err)
    if not answer.get("ok"):
        return "and %s does NOT run here: %s" % (slug, answer.get("error"))
    return "%s runs here as before" % slug


def handover(home, root, say=lambda line: None):
    """Planned: sync while it runs, stop it, sync the rest, promote there.
    Whatever fails after the stop starts it here again, unless it is, or
    may be, promoted there: then it stays stopped."""
    from cousin_lib import supervisor
    home, root = Path(home), Path(root)
    slug, ran = home.name, not supervisor.is_held(home)
    say("sync")
    first = sync(home, root)
    if first.get("warning"):
        raise StandbyError(first["warning"])
    try:
        say("stop")
        _stop(home, root)
        say("last sync")
        sync(home, root)
        say("promote there")
        said, failed = _promote_there(settings(home), slug)
    except (_MaybeThere, Promoted, Promoting):
        raise
    except (Exception, KeyboardInterrupt) as err:  # noqa: BLE001 - it is stopped: start it again
        said, failed = None, str(err) or type(err).__name__
    if failed is None:
        return said
    raise StandbyError("%s; %s" % (failed, _start_again(home, root) if ran else
                                   "%s stays stopped here, as it was" % slug))


def not_started(said):
    """The promote's last word when the cousin is in there and nobody runs."""
    from cousin_lib.import_home import NOT_STARTED
    last = (said.strip().splitlines() or [""])[-1]
    return last if last.startswith(NOT_STARTED) else None


class _MaybeThere(StandbyError):
    """The cousin is promoted there, or may be: it must not start here."""


def _promote_there(conf, slug):
    """(what the promote said, None), or (None, why nothing was promoted).
    After a failure the mirror itself is asked: an ssh that broke says
    nothing about the promote, which goes on without it."""
    command = "python3 %s promote %s --force" % (there(conf["folder"] + "/" + PROGRAM), slug)
    try:
        done = ssh(conf, command, timeout=PREPARE_S)
        if done.returncode == 0:
            return done.stdout.decode("utf-8", "replace").strip(), None
        said = done.stderr.decode("utf-8", "replace").strip().splitlines()
        why = "the promote failed there: %s" % (said[-1] if said else "exit %d" % done.returncode)
    except (Unreachable, KeyboardInterrupt) as err:
        why = str(err) or "interrupted"
    try:
        promoted = _promoted(slug, remote_state(conf, slug)["state"])
    except StandbyError:                       # not reachable, or its lock is held: it may be at it
        raise _MaybeThere("%s. Whether it was promoted is not known, so %s stays stopped here. Look"
                          " there (standby.py list), or start it here: the start asks the standby"
                          " first" % (why, slug))
    if isinstance(promoted, Promoted):
        return ("%s, but the promote was finished there. Look there that it runs: its words are in"
                " %s/%s/%s" % (why, conf["folder"], slug, standby_mirror.LOG)), None
    if promoted:
        raise _MaybeThere("%s. The promote there is not finished, so %s stays stopped here. Look"
                          " there (standby.py list) and run it again: standby.py promote %s"
                          % (why, slug, slug))
    return None, why


def _when(ts):
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else "never"


def lines(home):
    """What `status` prints for one cousin."""
    slug = Path(home).name
    try:
        conf = settings(home)
    except StandbyError as err:
        return ["%s: %s" % (slug, err)]
    if conf is None:
        return []
    last = status(home)
    out = ["%s: on %s every %d min, last synced %s%s" % (
        slug, conf["target"], conf["every_minutes"], _when(last.get("synced_at")),
        "" if last.get("ok") or not last else " (the last try failed)")]
    if last.get("ok"):
        out.append("  %d of %d files, %s, %.0f s" % (
            last["files"], last["total_files"], export_home.human(last["bytes"]), last["seconds"]))
    for key in ("error", "warning"):
        if last.get(key):
            out.append("  %s: %s" % (key, last[key]))
    if last.get("missing_secrets"):
        out.append("  not kept there: %s" % ", ".join(last["missing_secrets"]))
    return out


@traced_cli("cousin-standby")
def standby_main(argv=None):
    """Exit 0 done, 1 it failed, 2 usage or refused."""
    parser = argparse.ArgumentParser(
        prog="cousin-standby", description="keep a copy of a cousin on another machine, ready to"
                                           " take over")
    parser.add_argument("--root", help="the framework root (else FRAMEWORK_ROOT)")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("setup", help="name the machine and do the first sync")
    p.add_argument("slug")
    p.add_argument("target", help="an ssh destination this host can log in to without a password")
    p.add_argument("--folder", default=DEFAULTS["folder"], help="where the mirror is kept there")
    p.add_argument("--install", default=DEFAULTS["root"], metavar="ROOT",
                   help="the framework root there that a promote puts the cousin into")
    p.add_argument("--every", type=int, default=DEFAULTS["every_minutes"], metavar="MINUTES")
    p.add_argument("--secrets", action="store_true",
                   help="keep its secrets there too, readable by that account")
    p.add_argument("--best-effort", action="store_true",
                   help="that machine is not always on: not reaching it is no fault until the copy"
                        " is a week old")
    p.add_argument("--replace", action="store_true",
                   help="the mirror there was promoted earlier and the cousin lives here again:"
                        " set that mirror aside")
    for name, text in (("sync", "bring the mirror up to date now"),
                       ("handover", "stop the cousin here and promote its standby"),
                       ("off", "stop syncing; the mirror there stays")):
        sub.add_parser(name, help=text).add_argument("slug")
    sub.add_parser("status", help="each cousin's standby").add_argument("slug", nargs="?")
    args = parser.parse_args(argv)
    try:
        root = FrameworkConfig.for_command(args.root).root
        if args.command == "status":
            homes = [root / "cousins" / args.slug] if args.slug else sorted(
                p.parent for p in (root / "cousins").glob("*/cousin.toml"))
            out = [line for home in homes for line in lines(home)]
            print("\n".join(out) or "no standby")
            return 0
        home = root / "cousins" / args.slug
        if not (home / "cousin.toml").is_file():
            raise MissingConfigError("no cousin %r under %s" % (args.slug, root / "cousins"))
        if args.command == "off":
            print("no more syncs; the mirror stays in %s until you delete it" % off(home))
            return 0
        if args.command == "handover":
            said = handover(home, root, say=lambda line: print("  " + line, flush=True))
            why = not_started(said)
            print(said.removesuffix(why or "").rstrip())
            print("%s is stopped here and lives there%s" % (
                args.slug, ", but it does not run there. " + why if why else ""))
            return 0
        if args.command == "setup":
            aside = setup(home, root, {
                "target": args.target, "folder": args.folder, "root": args.install,
                "every_minutes": args.every, "secrets": args.secrets,
                "best_effort": args.best_effort}, replace=args.replace)["aside"]
            if aside:
                print("the mirror that was there is kept in %s" % aside)
        else:
            sync(home, root)
        print("\n".join(lines(home)))
        return 0
    except MissingConfigError as err:
        print("cousin-standby: %s" % err, file=sys.stderr)
        return 2
    except StandbyError as err:
        print("cousin-standby: %s" % err, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(standby_main())
