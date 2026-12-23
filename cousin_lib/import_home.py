"""cousin-import: a cousin's exported file (export_home.py) into an install.

The bundle's own program (bundle_boot.py) calls this once it has laid the
framework down; on a machine that has an install already, `cousin-import
<file>` is the same step by hand.

Order: everything is checked first (the format, the version, every hash,
the passphrase, that no cousin has the slug), then unpacked beside the
homes, made to fit this machine, held, and only then renamed into place.
A failure at any step undoes all of it (_Undo), so the same command can
be run again.

An install that the file itself laid down (bundle_boot.py) carries a mark,
bundle.FIRST, until a cousin is in: as long as it is there, an import also
brings the law, the harness settings and the shared rules.

What is made to fit:

- `.mcp.json`, `.claude/settings*.json` and `cousin.toml`: the old home and
  root become the new ones, then the framework writes its own entries
  afresh; a path in cousin.toml that is not on this machine is named;
- the chat's attachment paths;
- `[agent] account`, when this install has no account of that name: the
  key goes, and the cousin runs on this machine's own login;
- `[telegram] enabled` becomes false: one bot has one reader;
- the inbox: rows still waiting are closed, because the original, which
  may be running, answers them;
- `[standby]` goes: that mirror is the original's, not this copy's;
- pending schedules: added to this install's, past ones named and dropped.

A promote of a standby (standby_mirror.py) is the one import where the
original is gone: its waiting rows are kept, Telegram stays on when its
token came along, and it starts (`promoted`). An old held home of the same
name, as after a planned move and back, is set aside under data/replaced/
(`replace`), never deleted.

Any other cousin is HELD (`run/held`) until someone starts it, a worker's
loops too. The original may
still be running, and two live copies of one cousin both answer, both fire
their loops and both write memories the other never sees. --start is for
the person who knows it is not.

A notice says it was moved, from where and when: paths and hosts it
remembers may be wrong here. It is read before any message (NOTICE_RANK,
as a kind switch's is) and kept as a memory entry, so the next sessions
know it too."""
import argparse
import contextlib
import fcntl
import getpass
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from cousin_lib import accounts, atomic, bundle, export_secrets, version
from cousin_lib.bundle import BundleError
from cousin_lib.config import (CousinConfig, FrameworkConfig, MissingConfigError,
                               expand_harness_path, harness_config)
from cousin_lib.trace import traced_cli

NOT_CARRIED = "not carried over: this is a copy, and the original answers it"
BY = "cousin-import"
IMPORTING = "run/importing"    # in the home until all of it is in (standby_mirror.IMPORTING)
NOT_STARTED = "NOT started"    # how _start's line begins when nobody runs (standby.not_started)


class ImportFailed(BundleError):
    """It was allowed and went wrong: exit 1, not 2."""


class _Undo:
    """What to take back when a step fails, the last one first. A step
    adds its own before it writes."""

    def __init__(self):
        self._steps = []

    def add(self, step, *args):
        self._steps.append((step, args))

    def run(self):
        """Every step, whatever another one does; what could not be undone."""
        left = []
        while self._steps:
            step, args = self._steps.pop()
            try:
                step(*args)
            except (FileNotFoundError, NotADirectoryError):
                pass                                       # it was never written
            except OSError as err:
                left.append(str(err))
        return left


def _take_away(home, inode):
    """Undo the move of the staged home, and of no other one: a cousin that
    came up under the same name meanwhile is not ours. It is moved away
    first: a kill in the middle leaves no half home under that name."""
    if home.stat().st_ino == inode:
        gone = Path(tempfile.mkdtemp(prefix=".import-%s-" % home.name, dir=home.parent))
        try:
            os.rename(home, gone / "home")
        finally:
            shutil.rmtree(gone)


@contextlib.contextmanager
def _staging(home):
    """A folder beside the homes to unpack in. It is locked while its import
    runs, so what a killed one left is told apart and cleared here."""
    prefix = ".import-%s-" % home.name
    for left in home.parent.glob(prefix + "*"):
        with contextlib.suppress(OSError), _dir_lock(left):
            shutil.rmtree(left)
    with tempfile.TemporaryDirectory(prefix=prefix, dir=home.parent) as tmp, _dir_lock(tmp):
        yield Path(tmp)


@contextlib.contextmanager
def _dir_lock(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def numbers(text):
    """(major, minor, patch) of a version, or BundleError."""
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", str(text))
    if not m:
        raise BundleError("cannot compare version %r" % (text,))
    return tuple(int(part) for part in m.groups())


def open_bundle(path):
    """(ZipFile, manifest), checked: the format, and each member's hash."""
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as err:
        raise BundleError("%s is not an exported cousin: %s" % (path, err))
    try:
        manifest = json.loads(archive.read(bundle.MANIFEST))
        if manifest["format"] != bundle.FORMAT:
            raise BundleError("the file has format %s; this version reads %d"
                              % (manifest["format"], bundle.FORMAT))
        import hashlib
        for name, want in manifest["sha256"].items():
            digest = hashlib.sha256()
            with archive.open(name) as fh:
                for block in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(block)
            if digest.hexdigest() != want:
                raise BundleError("%s in the file is damaged" % name)
        if bundle.HOME not in manifest["sha256"] or bundle.INSTALL not in manifest["sha256"]:
            raise BundleError("the file has no home in it")
    except (KeyError, TypeError, ValueError, zipfile.BadZipFile) as err:
        archive.close()
        raise BundleError("%s is not an exported cousin: %s" % (path, err))
    except BundleError:
        archive.close()
        raise
    return archive, manifest


def check_version(manifest):
    theirs, ours = numbers(manifest["framework"]["version"]), numbers(version.version())
    if theirs[0] != ours[0]:
        raise BundleError("the file is from framework %s and this is %s: another major version"
                          % (manifest["framework"]["version"], version.version()))
    if theirs > ours:
        raise BundleError("the file is from framework %s and this is %s: upgrade this install"
                          " first (cousin-upgrade)"
                          % (manifest["framework"]["version"], version.version()))


def moved(text, pairs):
    """`text` with each old path replaced by its new one, only where the
    whole path is meant: /srv/cf touches neither /srv/cf2 nor /mnt/srv/cf."""
    new = {old.rstrip("/"): new.rstrip("/") for old, new in pairs if old != new}
    if not new:
        return text
    olds = "|".join(re.escape(old) for old in sorted(new, key=len, reverse=True))
    return re.sub("(?<![A-Za-z0-9._~}-])(%s)(?![A-Za-z0-9._-])" % olds,
                  lambda m: new[m.group(1)], text)


def _fit_files(home, pairs):
    for rel in export_secrets.EMPTIED + ("cousin.toml",):
        path = home / rel
        if path.is_file():
            text = path.read_text()
            new = moved(text, pairs)
            if new != text:
                atomic.write_text(path, new)


def _fit_chat(home, old_home, new_home):
    db = home / "data" / "chat.db"
    if not db.is_file() or old_home == new_home:
        return 0
    prefix = old_home.rstrip("/") + "/"
    conn = sqlite3.connect(db, timeout=5)
    try:
        with conn:
            return conn.execute(
                "UPDATE messages SET attachment_path = ? || substr(attachment_path, ?)"
                " WHERE substr(attachment_path, 1, ?) = ?",
                (new_home.rstrip("/") + "/", len(prefix) + 1, len(prefix), prefix)).rowcount
    except sqlite3.OperationalError:
        return 0                       # a chat file from before attachments
    finally:
        conn.close()


def _close_waiting(home):
    db = home / "data" / "inbox.db"
    if not db.is_file():
        return 0
    conn = sqlite3.connect(db, timeout=5)
    try:
        with conn:
            return conn.execute(
                "UPDATE inbox SET state = 'done', outcome = 'failed', detail = ?, done_at = ?"
                " WHERE state IN ('queued', 'claimed')", (NOT_CARRIED, time.time())).rowcount
    finally:
        conn.close()


def _fit_toml(home, root, notes, promoted=False, token=False):
    from cousin_lib.console import toml_edit
    import tomllib
    data = tomllib.loads((home / "cousin.toml").read_text())
    changes, account = [], (data.get("agent") or {}).get("account")
    if account and account != accounts.HOST and account not in accounts.load(root):
        changes.append(("agent", "account", None))
        notes.append("it ran on the account %r, which this install does not have: it will run on"
                     " this machine's own login" % account)
    if (data.get("telegram") or {}).get("enabled") and not (promoted and token):
        changes.append(("telegram", "enabled", False))
        notes.append("Telegram is switched off here: " + (
            "its token is not on this machine" if promoted else "one bot has one reader"))
    drop = ["standby"] if "standby" in data else []
    if drop:
        notes.append("it has no standby of its own here ([standby] was the original's)")
    if changes or drop:
        toml_edit.write_file_keys(home / "cousin.toml", changes, remove_tables=drop)


def _absent_paths(home, notes):
    """Name the keys of cousin.toml whose value starts with a path this
    machine does not have (a loop's `monitor`): nobody else will."""
    import tomllib
    found = []

    def walk(value, where):
        if isinstance(value, dict):
            for key, child in value.items():
                if key != "prompt":                        # `/compact` is no path
                    walk(child, "%s.%s" % (where, key) if where else key)
        elif isinstance(value, list):
            for n, child in enumerate(value):
                walk(child, "%s %d" % (where, n + 1))
        elif isinstance(value, str) and value.startswith(("/", "~/")) and \
                not os.path.exists(os.path.expanduser(value.split()[0])):
            found.append(where)
    walk(tomllib.loads((home / "cousin.toml").read_text()), "")
    if found:
        notes.append("cousin.toml names paths that are not on this machine: " + ", ".join(found))


def _plugins(home, root, notes):
    from cousin_lib import plugins
    wanted, _problem = plugins.cousin_enabled(home)
    known, _problems = plugins.load(root)
    missing = [name for name in wanted if name not in known]
    if missing:
        notes.append("plugins it uses and this install does not have: " + ", ".join(missing))


def secret_files(archive, passphrase):
    """{path in the file: bytes} of the secrets, decrypted."""
    import tarfile
    if bundle.PLAIN_SECRETS in archive.namelist():
        blob = archive.read(bundle.PLAIN_SECRETS)
    else:
        blob = bundle.decrypt(archive.read(bundle.SECRETS), passphrase)
    out = {}
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
        for info in tf:
            path = bundle.check_member(info.name)
            if not info.isfile() or path.parts[0] not in ("home", "root") or len(path.parts) < 2:
                raise BundleError("refused: %r among the secrets" % info.name)
            out[info.name] = tf.extractfile(info).read()
    return out


def _write_secret(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    os.chmod(path, 0o600)


def _settings(home):
    """{name in the file: which of EMPTIED it is here}: by its own path and,
    when that is a link or lies under one, by where it leads."""
    return {"home/" + name: rel for rel in export_secrets.EMPTIED
            for name in (rel, export_secrets.inside(home, home / rel)) if name}


def place_secrets(files, home, root, pairs, undo=None):
    """Write the secrets: the home's over what is there, the install's
    only where it has none of that name. Returns (written, kept)."""
    written, kept, settings = [], [], _settings(home)
    for name, data in sorted(files.items()):
        where, rel = name.split("/", 1)
        path = (home if where == "home" else Path(root)) / rel
        if where == "root" and os.path.lexists(path):
            kept.append(rel)
            continue
        if name in settings:
            data = moved(data.decode("utf-8"), pairs).encode("utf-8")
        if undo and where == "root":
            undo.add(os.unlink, path)
        _write_secret(path, data)
        written.append(rel)
    return written, kept


def _refill(files, home, pairs, names):
    """--secrets-only on the settings that came with their credentials
    emptied: each one back in its place, and nothing else touched, because
    the file here is newer. Takes them out of `files`. One that stayed
    behind as a whole (`names`, the manifest's, has it with nothing after
    it) is written as a whole: what is here is only what the import made,
    and it is set aside. Returns (filled, what has no place any more)."""
    filled, gone = [], []
    for name, rel in _settings(home).items():
        blob, path = files.get(name), home / name.split("/", 1)[1]
        if blob is None or not path.is_file():
            continue
        if name in names:
            os.replace(path, path.with_name(path.name + ".before-secrets"))
            continue
        try:
            now = json.loads(path.read_text())
            plain = json.loads(moved(blob.decode("utf-8"), pairs))
        except ValueError:
            continue                       # not ours to repair: the whole file is written
        del files[name]
        now, put, missing = export_secrets.fill(now, plain)
        if put:
            atomic.write_text(path, json.dumps(now, indent=2) + "\n")
            os.chmod(path, 0o600)
        filled += ["%s (%s)" % (rel, name) for name in put]
        gone += ["%s (%s)" % (rel, name) for name in missing]
    return filled, gone


def _fresh_config(root, part, target_home, undo):
    """The law, the harness settings and the shared rules, for a machine
    that had no install. Never over a file that is there."""
    written = []
    for rel, text in sorted(part["fresh"].items()):
        path = Path(root).joinpath(*bundle.check_member(rel).parts)
        if path.exists():
            continue
        if rel == "config/harness.toml":
            text = moved(text, [(part["user_home"], target_home)])
        path.parent.mkdir(parents=True, exist_ok=True)
        undo.add(os.unlink, path)
        atomic.write_text(path, text)
        written.append(rel)
    return written


def _schedules(rows, slug, notes, replace=False):
    """Add the pending one-shots to this install's. FRAMEWORK_ROOT is set
    (for_command, or the caller's). `replace`: the old home's own, which
    waited here while it was stopped, are cancelled: they are in the file
    too, or were done where it lived since."""
    from cousin_lib import schedule
    now, past = time.time(), []
    conn = schedule._db()
    try:
        with conn:
            if replace:
                conn.execute("UPDATE scheduled_jobs SET status = 'cancelled' WHERE cousin = ?"
                             " AND status = 'pending'", (slug,))
            for row in rows:
                if row["target_ts"] <= now:
                    past.append(row)
                    continue
                conn.execute("INSERT INTO scheduled_jobs (cousin, target_ts, prompt, created_at)"
                             " VALUES (?, ?, ?, ?)",
                             (slug, row["target_ts"], row["prompt"], row["created_at"]))
    finally:
        conn.close()
    if past:
        notes.append("%d schedule(s) were due before this import and are dropped: %s"
                     % (len(past), "; ".join(row["prompt"][:60] for row in past)))
    return len(rows) - len(past)


def notice(manifest, home, root, notes, promoted=False):
    source = manifest["source"]
    first = ("You were moved. This is a copy of you, exported on %s at %s and imported on %s."
             if not promoted else
             "You were moved. Your standby was promoted: your home on %s was last synced at %s,"
             " and you run on %s from now on.")
    lines = [first % (source["host"], manifest["created_at"], socket.gethostname()),
             "Your home was %s and is now %s; the framework root was %s and is now %s."
             % (source["home"], home, source["root"], root),
             "Paths, hosts and services you remember may not hold here: check before you act on"
             " one. What happened to the original after %s is not in your memory."
             % ("that sync" if promoted else "the export")]
    if promoted:
        lines.append("A message you had answered after the sync may come a second time.")
    lines += ["- " + note for note in notes]
    return "\n".join(lines)


def set_aside(home, root, undo):
    """Move an old home out of the way, to data/replaced/<slug>-<time>:
    a held one only, a cousin that may run is never touched. Its new path."""
    from cousin_lib import delivery, supervisor
    if home.is_symlink() or not supervisor.is_held(home) or delivery.is_alive(home):
        raise BundleError("%s exists and is not stopped (cousin-supervisor stop %s): nothing was"
                          " replaced" % (home, home.name))
    aside = Path(root) / "data" / "replaced" / (home.name + time.strftime("-%Y%m%dT%H%M%S"))
    aside.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    undo.add(os.rename, aside, home)
    os.rename(home, aside)
    return aside


def import_file(path, root, *, passphrase=None, schedules=True, promoted=False, replace=False,
                say=lambda line: None):
    """Install the file's cousin under `root`, held, or leave nothing
    behind. Returns {"slug", "home", "manifest", "notes", "skills",
    "schedules", "secrets", "fresh"}."""
    undo = _Undo()
    try:
        return _import_file(path, root, undo, passphrase, schedules, promoted, replace, say)
    except BaseException as err:                       # Ctrl-C too
        left = undo.run()
        if not isinstance(err, Exception) or isinstance(err, BundleError) and not left:
            raise
        kind = BundleError if isinstance(err, BundleError) else ImportFailed
        raise kind("the import failed and was undone%s: %s" % (
            ", but for: " + "; ".join(left) if left else "",
            err if isinstance(err, BundleError) else "%s: %s" % (type(err).__name__, err)))


def _import_file(path, root, undo, passphrase, schedules, promoted, replace, say):
    from cousin_lib import supervisor
    from cousin_lib.delivery import Item
    from cousin_lib.harness_settings import apply_project_settings
    from cousin_lib.mcp_server import refresh_mcp_json
    from cousin_lib.runner.inbox import Inbox
    from cousin_lib.migrate import NOTICE_RANK
    from cousin_lib.spawn import _SLUG_RE, _settings_kind, framework_event
    root = Path(os.path.abspath(root))
    archive, manifest = open_bundle(path)
    with archive:
        check_version(manifest)
        slug = manifest["slug"]
        if not isinstance(slug, str) or not _SLUG_RE.match(slug):
            raise BundleError("refused: slug %r" % (slug,))
        home = root / "cousins" / slug
        there, aside = home.exists() or home.is_symlink(), None
        if there and not replace:
            raise BundleError("%s exists: this install already has a cousin %r" % (home, slug))
        part, notes = json.loads(archive.read(bundle.INSTALL)), []
        secrets = manifest["secrets"]
        files = secret_files(archive, passphrase) if secrets["carried"] and (
            passphrase is not None or bundle.PLAIN_SECRETS in archive.namelist()) else {}
        source = manifest["source"]
        pairs = [(source["home"], str(home)), (source["root"], str(root))]
        home.parent.mkdir(parents=True, exist_ok=True)
        first = root / bundle.FIRST
        fresh = first.exists()
        with _staging(home) as tmp:
            staged = tmp / "home"
            staged.mkdir(mode=0o700)
            say("home")
            with archive.open(bundle.HOME) as fh:
                bundle.extract(fh, staged)
            absent = [rel for rel in manifest["files"] if not (staged / rel).is_file()]
            if absent:
                raise BundleError("the home in the file lacks %d of its files (%s, ...)"
                                  % (len(absent), absent[0]))
            if CousinConfig.load(staged).slug != slug:
                raise BundleError("the home in the file is another cousin's")
            if fresh:
                _fresh_config(root, part, str(Path.home()), undo)
            _fit_files(staged, pairs)
            _fit_chat(staged, source["home"], str(home))
            closed = 0 if promoted else _close_waiting(staged)
            if closed:
                notes.append("%d message(s) were still waiting in the original's inbox; they are"
                             " closed here" % closed)
            _fit_toml(staged, root, notes, promoted, _has_token(staged, root, files))
            _plugins(staged, root, notes)
            supervisor.hold(staged, BY)
            (staged / IMPORTING).touch()
            if there:
                aside = set_aside(home, root, undo)
                notes.append("the old home that was here is kept in %s" % aside)
            undo.add(_take_away, home, staged.stat().st_ino)
            os.rename(staged, home)
        place_secrets({n: d for n, d in files.items() if n.startswith("home/")}, home, root, pairs)
        apply_project_settings(home, root=root, kind=_settings_kind(home))
        refresh_mcp_json(home, root=root, slug=slug)
        _absent_paths(home, notes)
        if manifest["harness_memory"]:
            _harness_memory(archive, home, root, undo, notes, aside)
        told = notice(manifest, home, root, notes, promoted)
        Inbox(home).put(Item(thread_id="system", source="boot", sender="framework", body=told),
                        rank=NOTICE_RANK)
        framework_event(home, "moved", told)
        _written, kept = place_secrets({n: d for n, d in files.items() if n.startswith("root/")},
                                       home, root, pairs, undo)
        if kept:
            notes.append("already on this install and kept as they were: " + ", ".join(kept))
        if secrets["names"] and not files:
            notes.append("secrets %s: %s" % (
                "are in the file and were not unpacked (cousin-import FILE --secrets-only)"
                if secrets["carried"] else "it had there and does not have here",
                ", ".join(secrets["names"])))
        if numbers(manifest["framework"]["version"]) < numbers(version.version()):
            notes.append("it is from framework %s: `cousin-upgrade --apply-homes` brings its tool"
                         " registry to %s" % (manifest["framework"]["version"], version.version()))
        # last, and in one transaction: nothing after it can fail
        added = _schedules(part["schedules"] if schedules else [], slug, notes, there)
        if fresh:
            first.unlink(missing_ok=True)
        (home / IMPORTING).unlink(missing_ok=True)     # from here on it is in, whatever comes
    return {"slug": slug, "home": str(home), "manifest": manifest, "notes": notes,
            "skills": part["skills"], "schedules": added, "secrets": bool(files), "fresh": fresh}


def _has_token(home, root, files):
    """Its Telegram token is here, or comes with the secrets."""
    import tomllib
    data = tomllib.loads((home / "cousin.toml").read_text())
    rel = (data.get("telegram") or {}).get("token_file")
    return isinstance(rel, str) and bool(rel) and (
        "root/" + rel in files or (Path(root) / rel).is_file())


def _harness_memory(archive, home, root, undo, notes, aside=None):
    template = (harness_config(root) or {}).get("auto_memory_dir")
    folder = expand_harness_path(template, home) if template else None
    if folder is None:
        notes.append("the agent CLI's own memory was not unpacked: config/harness.toml names no"
                     " auto_memory_dir")
        return
    if folder.is_dir() and any(folder.iterdir()):
        if aside is None:
            notes.append("the agent CLI's own memory was not unpacked: %s has files already"
                         % folder)
            return
        old = aside / "agent-cli-memory"               # the old home's own: kept with it
        undo.add(shutil.move, old, folder)
        shutil.move(folder, old)
    undo.add(shutil.rmtree, folder)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with archive.open(bundle.HARNESS_MEMORY) as fh:
        bundle.extract(fh, folder)


def import_secrets(path, root, passphrase):
    """--secrets-only: the secrets of the file into the cousin it was
    imported as. Returns (written, kept, what has no place any more)."""
    from cousin_lib.harness_settings import apply_project_settings
    from cousin_lib.spawn import _settings_kind
    root = Path(os.path.abspath(root))
    archive, manifest = open_bundle(path)
    with archive:
        home = root / "cousins" / manifest["slug"]
        if not (home / "cousin.toml").is_file():
            raise BundleError("no cousin %r here: import the file first" % manifest["slug"])
        if not manifest["secrets"]["carried"]:
            raise BundleError("the file carries no secrets")
        source = manifest["source"]
        files = secret_files(archive, passphrase)
        pairs = [(source["home"], str(home)), (source["root"], str(root))]
        filled, gone = _refill(files, home, pairs, manifest["secrets"]["names"])
        whole = {rel for name, rel in _settings(home).items() if name in files}
        written, kept = place_secrets(files, home, root, pairs)
        if ".claude/settings.json" in whole:               # this install's own goes into it
            apply_project_settings(home, root=root, kind=_settings_kind(home))
        return written + filled, kept, gone


def _passphrase(args, carried):
    if args.passphrase_file:
        return bundle.read_passphrase_file(args.passphrase_file)
    if carried and sys.stdin.isatty():
        return getpass.getpass("passphrase for the secrets (empty: leave them packed): ") or None
    return None


def _start(result, root):
    """Start it now when this root's supervisor runs; else take the hold
    away, so the supervisor's own start brings it up. One line; it begins
    with NOT_STARTED while nobody runs."""
    from cousin_lib import spawn, supervisor
    home = Path(result["home"])
    try:
        spawn.start_cousin(home, root=root)
        return "its loops run with cousin-loops" if spawn.is_worker(home) else "started"
    except spawn.NoSupervisor:
        supervisor.release(home)
        return ("%s yet: it starts with the supervisor, which is not running on %s"
                " (cousin-supervisor run)" % (NOT_STARTED, socket.gethostname()))
    except spawn.SpawnError as err:
        return "%s: %s. To try again on %s: cousin-spawn %s --start" % (
            NOT_STARTED, err, socket.gethostname(), home.name)


@traced_cli("cousin-import")
def import_main(argv=None):
    """Exit 0 imported, 1 it failed, 2 usage or refused."""
    parser = argparse.ArgumentParser(
        prog="cousin-import", description="install an exported cousin (cousin-export) here")
    parser.add_argument("file")
    parser.add_argument("--root", help="the framework root (else FRAMEWORK_ROOT)")
    parser.add_argument("--start", action="store_true",
                        help="start it: the original is stopped, or gone")
    parser.add_argument("--no-schedules", action="store_true",
                        help="leave its pending schedules out")
    parser.add_argument("--passphrase-file", metavar="FILE",
                        help="unpack the secrets with the passphrase on FILE's first line")
    parser.add_argument("--secrets-only", action="store_true",
                        help="unpack the file's secrets into the cousin already imported")
    parser.add_argument("--replace", action="store_true",
                        help="a stopped cousin of that name is here: set its home aside, under"
                             " data/replaced/, and take this one")
    parser.add_argument("--promoted", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        root = FrameworkConfig.for_command(args.root).root
        archive, manifest = open_bundle(args.file)
        archive.close()
        passphrase = _passphrase(args, manifest["secrets"]["carried"]
                                 and not manifest["secrets"].get("plain"))
        if args.secrets_only:
            if passphrase is None:
                raise BundleError("--secrets-only needs the passphrase")
            written, kept, gone = import_secrets(args.file, root, passphrase)
            print("secrets written: %s" % (", ".join(written) or "none"))
            if gone:
                print("NOT written, their place is gone: %s" % ", ".join(gone))
            if kept:
                print("already there, kept: %s" % ", ".join(kept))
            return 0
        result = import_file(args.file, root, passphrase=passphrase,
                             schedules=not args.no_schedules, promoted=args.promoted,
                             replace=args.replace or args.promoted,
                             say=lambda line: print("  " + line, flush=True))
    except (BundleError, MissingConfigError, accounts.AccountsError) as err:
        print("cousin-import: %s" % err, file=sys.stderr)
        return 1 if isinstance(err, ImportFailed) else 2
    except (OSError, sqlite3.Error) as err:
        print("cousin-import: %s" % err, file=sys.stderr)
        return 1
    source = manifest["source"]
    print("%s is in %s (%s on %s, %s)"
          % (manifest["name"], result["home"], "synced" if args.promoted else "exported",
             source["host"], manifest["created_at"]))
    for note in result["notes"]:
        print("- " + note)
    if result["skills"]:
        print("- skills to approve here: " + ", ".join(result["skills"]))
    if args.start or args.promoted:
        print(_start(result, root))
    else:
        print("it is held: the original on %s may still be running, and two live copies both"
              " answer. When that one is stopped:\n  cousin-spawn %s --start"
              % (source["host"], result["slug"]))
    if result["fresh"]:
        print("this is a new install. Next, in %s:\n"
              "  claude auth login                      (this machine's own login)\n"
              "  .venv/bin/cousin-console adduser NAME\n"
              "  .venv/bin/cousin-supervisor run        (docs/install.md has the systemd unit)"
              % root)
    return 0


if __name__ == "__main__":
    sys.exit(import_main())
