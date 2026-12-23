"""cousin-import: a cousin's exported file (export_home.py) into an install.

The bundle's own program (bundle_boot.py) calls this once it has laid the
framework down; on a machine that has an install already, `cousin-import
<file>` is the same step by hand.

Order: everything is checked first (the format, the version, every hash,
that no cousin has the slug), then unpacked beside the homes, made to fit
this machine, held, and only then renamed into place. A failure before
that leaves nothing; one just after it takes the home away again.

What is made to fit:

- `.mcp.json` and `.claude/settings*.json`: the old home and root become
  the new ones, then the framework writes its own entries afresh;
- the chat's attachment paths;
- `[agent] account`, when this install has no account of that name: the
  key goes, and the cousin runs on this machine's own login;
- `[telegram] enabled` becomes false: one bot has one reader;
- the inbox: rows still waiting are closed, because the original, which
  may be running, answers them;
- pending schedules: added to this install's, past ones named and dropped.

The cousin is HELD (`run/held`) until someone starts it. The original may
still be running, and two live copies of one cousin both answer, both fire
their loops and both write memories the other never sees. --start is for
the person who knows it is not.

A notice says it was moved, from where and when: paths and hosts it
remembers may be wrong here. It is read before any message (NOTICE_RANK,
as a kind switch's is) and kept as a memory entry, so the next sessions
know it too."""
import argparse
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

from cousin_lib import accounts, atomic, bundle, version
from cousin_lib.bundle import BundleError
from cousin_lib.config import (CousinConfig, FrameworkConfig, MissingConfigError,
                               expand_harness_path, harness_config)
from cousin_lib.trace import traced_cli

NOT_CARRIED = "not carried over: this is a copy, and the original answers it"
BY = "cousin-import"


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
    whole path is meant: /srv/cf never touches /srv/cf2."""
    new = {old.rstrip("/"): new.rstrip("/") for old, new in pairs if old != new}
    if not new:
        return text
    olds = "|".join(re.escape(old) for old in sorted(new, key=len, reverse=True))
    return re.sub("(%s)(?![A-Za-z0-9._-])" % olds, lambda m: new[m.group(1)], text)


def _fit_files(home, pairs):
    for rel in (".mcp.json", ".claude/settings.json", ".claude/settings.local.json"):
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


def _fit_toml(home, root, notes):
    from cousin_lib.console import toml_edit
    import tomllib
    data = tomllib.loads((home / "cousin.toml").read_text())
    changes, account = [], (data.get("agent") or {}).get("account")
    if account and account != accounts.HOST and account not in accounts.load(root):
        changes.append(("agent", "account", None))
        notes.append("it ran on the account %r, which this install does not have: it will run on"
                     " this machine's own login" % account)
    if (data.get("telegram") or {}).get("enabled"):
        changes.append(("telegram", "enabled", False))
        notes.append("Telegram is switched off here: one bot has one reader")
    if changes:
        toml_edit.write_keys(home, changes)


def _plugins(home, root, notes):
    from cousin_lib import plugins
    wanted, _problem = plugins.cousin_enabled(home)
    known, _problems = plugins.load(root)
    missing = [name for name in wanted if name not in known]
    if missing:
        notes.append("plugins it uses and this install does not have: " + ", ".join(missing))


def secret_files(archive, passphrase):
    """{path in the file: bytes} of the decrypted secrets."""
    import tarfile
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


def place_secrets(files, home, root, pairs):
    """Write the secrets: the home's over what is there, the install's
    only where it has none of that name. Returns (written, kept)."""
    written, kept = [], []
    for name, data in sorted(files.items()):
        where, rel = name.split("/", 1)
        path = (home if where == "home" else Path(root)) / rel
        if where == "root" and path.exists():
            kept.append(rel)
            continue
        if rel == ".mcp.json" and where == "home":
            data = moved(data.decode("utf-8"), pairs).encode("utf-8")
        _write_secret(path, data)
        written.append(rel)
    return written, kept


def _fresh_config(root, part, target_home):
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
        atomic.write_text(path, text)
        written.append(rel)
    return written


def _schedules(rows, slug, notes):
    """Add the pending one-shots to this install's. FRAMEWORK_ROOT is set
    (for_command, or the caller's)."""
    from cousin_lib import schedule
    now, past = time.time(), []
    conn = schedule._db()
    try:
        with conn:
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


def notice(manifest, home, root, notes):
    source = manifest["source"]
    lines = ["You were moved. This is a copy of you, exported on %s at %s and imported on %s."
             % (source["host"], manifest["created_at"], socket.gethostname()),
             "Your home was %s and is now %s; the framework root was %s and is now %s."
             % (source["home"], home, source["root"], root),
             "Paths, hosts and services you remember may not hold here: check before you act on"
             " one. What happened to the original after the export is not in your memory."]
    lines += ["- " + note for note in notes]
    return "\n".join(lines)


def import_file(path, root, *, fresh=False, passphrase=None, schedules=True,
                say=lambda line: None):
    """Install the file's cousin under `root`, held. Returns {"slug",
    "home", "manifest", "notes", "skills", "schedules", "secrets"}."""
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
        if not _SLUG_RE.match(slug or ""):
            raise BundleError("refused: slug %r" % (slug,))
        home = root / "cousins" / slug
        if home.exists() or home.is_symlink():
            raise BundleError("%s exists: this install already has a cousin %r" % (home, slug))
        part, notes = json.loads(archive.read(bundle.INSTALL)), []
        secrets = manifest["secrets"]
        files = secret_files(archive, passphrase) \
            if secrets["carried"] and passphrase is not None else {}
        source = manifest["source"]
        pairs = [(source["home"], str(home)), (source["root"], str(root))]
        home.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".import-%s-" % slug, dir=home.parent) as tmp:
            staged = Path(tmp) / "home"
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
                _fresh_config(root, part, str(Path.home()))
            _fit_files(staged, pairs)
            _fit_chat(staged, source["home"], str(home))
            closed = _close_waiting(staged)
            if closed:
                notes.append("%d message(s) were still waiting in the original's inbox; they are"
                             " closed here" % closed)
            _fit_toml(staged, root, notes)
            _plugins(staged, root, notes)
            supervisor.hold(staged, BY)
            os.rename(staged, home)
        try:
            place_secrets({n: d for n, d in files.items() if n.startswith("home/")},
                          home, root, pairs)
            apply_project_settings(home, root=root, kind=_settings_kind(home))
            refresh_mcp_json(home, root=root, slug=slug)
            if manifest["harness_memory"]:
                _harness_memory(archive, home, root)
            told = notice(manifest, home, root, notes)
            Inbox(home).put(Item(thread_id="system", source="boot", sender="framework",
                                 body=told), rank=NOTICE_RANK)
            framework_event(home, "moved", told)
        except Exception as err:
            shutil.rmtree(home, ignore_errors=True)
            raise BundleError("import failed, home removed: %s: %s" % (type(err).__name__, err))
        _written, kept = place_secrets({n: d for n, d in files.items() if n.startswith("root/")},
                                       home, root, pairs)
        if kept:
            notes.append("already on this install and kept as they were: " + ", ".join(kept))
        if secrets["names"] and not files:
            notes.append("secrets %s: %s" % (
                "are in the file and were not unpacked (cousin-import FILE --secrets-only)"
                if secrets["carried"] else "it had there and does not have here",
                ", ".join(secrets["names"])))
        added = _schedules(part["schedules"], slug, notes) if schedules else 0
        if numbers(manifest["framework"]["version"]) < numbers(version.version()):
            notes.append("it is from framework %s: `cousin-upgrade --apply-homes` brings its tool"
                         " registry to %s" % (manifest["framework"]["version"], version.version()))
    return {"slug": slug, "home": str(home), "manifest": manifest, "notes": notes,
            "skills": part["skills"], "schedules": added, "secrets": bool(files)}


def _harness_memory(archive, home, root):
    template = (harness_config(root) or {}).get("auto_memory_dir")
    folder = expand_harness_path(template, home) if template else None
    if folder is None or (folder.is_dir() and any(folder.iterdir())):
        return
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with archive.open(bundle.HARNESS_MEMORY) as fh:
        bundle.extract(fh, folder)


def import_secrets(path, root, passphrase):
    """--secrets-only: the secrets of the file into the cousin it was
    imported as. Returns (written, kept)."""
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
        # the registry entries this install wrote are newer than the file's
        files.pop("home/.mcp.json", None)
        return place_secrets(files, home, root,
                             [(source["home"], str(home)), (source["root"], str(root))])


def _passphrase(args, carried):
    if args.passphrase_file:
        return bundle.read_passphrase_file(args.passphrase_file)
    if carried and sys.stdin.isatty():
        return getpass.getpass("passphrase for the secrets (empty: leave them packed): ") or None
    return None


def _start(result, root):
    """Start it now when this root's supervisor runs; else take the hold
    away, so the supervisor's own start brings it up."""
    from cousin_lib import spawn, supervisor
    home = Path(result["home"])
    try:
        spawn.start_cousin(home, root=root)
        return "started"
    except spawn.NoSupervisor:
        supervisor.release(home)
        return "it starts with the supervisor, which is not running yet"
    except spawn.SpawnError as err:
        return "NOT started: %s" % err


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
    parser.add_argument("--fresh", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        root = FrameworkConfig.for_command(args.root).root
        archive, manifest = open_bundle(args.file)
        archive.close()
        passphrase = _passphrase(args, manifest["secrets"]["carried"])
        if args.secrets_only:
            if passphrase is None:
                raise BundleError("--secrets-only needs the passphrase")
            written, kept = import_secrets(args.file, root, passphrase)
            print("secrets written: %s" % (", ".join(written) or "none"))
            if kept:
                print("already there, kept: %s" % ", ".join(kept))
            return 0
        result = import_file(args.file, root, fresh=args.fresh, passphrase=passphrase,
                             schedules=not args.no_schedules,
                             say=lambda line: print("  " + line, flush=True))
    except (BundleError, MissingConfigError, accounts.AccountsError) as err:
        print("cousin-import: %s" % err, file=sys.stderr)
        return 2
    except (OSError, sqlite3.Error) as err:
        print("cousin-import: %s" % err, file=sys.stderr)
        return 1
    source = manifest["source"]
    print("%s is in %s (exported on %s, %s)"
          % (manifest["name"], result["home"], source["host"], manifest["created_at"]))
    for note in result["notes"]:
        print("- " + note)
    if result["skills"]:
        print("- skills to approve here: " + ", ".join(result["skills"]))
    if args.start:
        print(_start(result, root))
    else:
        print("it is held: the original on %s may still be running, and two live copies both"
              " answer. When that one is stopped:\n  cousin-spawn %s --start"
              % (source["host"], result["slug"]))
    if args.fresh:
        print("this is a new install. Next, in %s:\n"
              "  claude auth login                      (this machine's own login)\n"
              "  .venv/bin/cousin-console adduser NAME\n"
              "  .venv/bin/cousin-supervisor run        (docs/install.md has the systemd unit)"
              % root)
    return 0


if __name__ == "__main__":
    sys.exit(import_main())
