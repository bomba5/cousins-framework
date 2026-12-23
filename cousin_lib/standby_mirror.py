"""The program on a standby machine: it keeps mirrors, and promotes one.

cousin_lib/standby.py copies this file there as `standby.py`, beside one
folder per cousin, and calls it over ssh. Stdlib only, and nothing here
may import cousin_lib: until a promote that machine may hold no working
install.

    python3 standby.py list                 the mirrors kept here
    python3 standby.py promote <slug>       turn one into the live cousin

A mirror is files, never a cousin: nothing here can start by accident.

    <slug>/home/                 the cousin's home, as an export takes it
    <slug>/{framework.bundle, install.json, harness-memory.tar.gz,
            secrets.tar.gz, boot.py}      the file's other parts
    <slug>/manifest.json         what the mirror holds, each file's hash
    <slug>/state.json            when it was synced, from where; promoted?
    <slug>/promote.log           what the last promote said

A sync sends what changed. It is unpacked and checked beside the mirror
(`incoming/`), marked complete (READY), then moved in file by file. A
crash before READY leaves the mirror as it was; one after it is finished
by the next command, whichever it is.

promote builds the exported cousin's own file from the mirror and runs
it, so there is one way in (import_home.py). It writes `promoted` into
state.json first of all: the original asks for that at each start and each
sync, and does not start while it is there. Only a sync that came whole
and was cut while it moved in is finished before that. The import runs in
a process of its own session (`import`) and promote itself takes no
hang-up, so a terminal that closes or an ssh that breaks does not stop it
half way. `promoted` has `done` once the cousin is
in, which the home itself says (IMPORTING). It is taken back only when no
home was left. One that was killed stays unfinished, and the next promote
takes it up.
"""
import sys
import tarfile

if not hasattr(tarfile, "data_filter"):            # it came with 3.11.4 and 3.12
    sys.exit("standby.py needs python 3.11.4 or newer; this is %d.%d.%d" % sys.version_info[:3])

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import select
import shutil
import signal
import socket
import stat
import subprocess
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

FOLDER = Path(__file__).resolve().parent
SLUG = re.compile(r"[a-z][a-z0-9-]{1,31}\Z")
HOME, MANIFEST, STATE, READY = "home", "manifest.json", "state.json", "READY"
LOG, REPLACED = "promote.log", ".replaced"
HELD = "run/held"             # supervisor.HELD: the cousin there is stopped
IMPORTING = "run/importing"   # import_home.IMPORTING: that home is not whole yet
NOT_STARTED = "NOT started"   # import_home.NOT_STARTED: how that line of its words begins
FIRST = ".git/cousin-first-import"           # bundle.FIRST
BOOT = "boot.py"
# a part's name in the mirror, and in the file a promote builds
PARTS = {"framework.bundle": "framework.bundle", "install.json": "install.json",
         "harness-memory.tar.gz": "harness-memory.tar.gz", "secrets.tar.gz": "secrets.tar.gz",
         BOOT: "__main__.py"}
QUIET_AT_LEAST = 300          # seconds without a sync before a promote needs no --force
SILENT_S = 120                # a sync that sends nothing for so long is over


class MirrorError(Exception):
    """Said to the caller in one line; the mirror is as it was."""


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return default
    except ValueError as err:
        raise MirrorError("%s is damaged: %s" % (path, err))


def write_json(path, value):
    tmp = Path(str(path) + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(value, fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def inside(name):
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise MirrorError("refused: %r leaves its folder" % name)
    return name


def mirror(slug):
    if not SLUG.match(slug or ""):
        raise MirrorError("refused: slug %r" % (slug,))
    return FOLDER / slug


@contextlib.contextmanager
def locked(slug, create=False):
    """One command at a time per mirror; an interrupted sync is settled
    first. Yields (the mirror's folder, the lock file)."""
    folder = mirror(slug)
    if create:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    elif not folder.is_dir():
        raise MirrorError("no mirror of %s here" % slug)
    with open(folder / "lock", "a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise MirrorError("another command is working on the mirror of %s" % slug)
        settle(folder)
        yield folder, fh


def settle(folder):
    """Finish or clear away what a killed command left."""
    incoming = folder / "incoming"
    if (incoming / READY).exists():
        apply(folder)
    elif incoming.exists():
        shutil.rmtree(incoming)
    (folder / "incoming.zip").unlink(missing_ok=True)
    for left in folder.glob("*.pyz*"):                  # it holds the whole cousin
        left.unlink()


def _clear(path, root):
    """Make room for a file at `path`: no folder there, no file above it."""
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    for parent in path.parents:
        if parent == root:
            break
        if parent.is_symlink() or parent.is_file():
            parent.unlink()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)


def apply(folder):
    """Move a complete `incoming/` into the mirror. Each step can run
    again: what was moved is no longer in incoming/. The manifest goes
    last, so until then the next command does the rest."""
    incoming = folder / "incoming"
    manifest = read_json(incoming / MANIFEST)
    if manifest is not None:                            # else all of it is in already
        move_in(folder, incoming, manifest)
    shutil.rmtree(incoming)


def move_in(folder, incoming, manifest):
    home = folder / HOME
    home.mkdir(mode=0o700, exist_ok=True)
    source = incoming / HOME
    for path in sorted(source.rglob("*")) if source.is_dir() else ():
        if path.is_dir() and not path.is_symlink():
            continue
        target = home / path.relative_to(source)
        _clear(target, home)
        os.replace(path, target)
    wanted = set(manifest["files"]) | set(manifest["links"])
    for path in sorted(home.rglob("*"), reverse=True):
        if path.is_dir() and not path.is_symlink():
            with contextlib.suppress(OSError):
                path.rmdir()                            # only an empty one goes
        elif path.relative_to(home).as_posix() not in wanted:
            path.unlink()
    for rel in manifest["dirs"]:                        # the home's own empty ones stay
        (home / rel).mkdir(mode=0o755, parents=True, exist_ok=True)
    for rel, mode in manifest["modes"].items():
        if stat.S_IMODE((home / rel).stat().st_mode) != mode:
            (home / rel).chmod(mode)
    for name in PARTS:
        if (incoming / name).is_file():
            os.replace(incoming / name, folder / name)
        elif name not in manifest["parts"]:
            (folder / name).unlink(missing_ok=True)
    for name in (STATE, MANIFEST):
        if (incoming / name).exists():
            os.replace(incoming / name, folder / name)


# ------------------------------------------------------------ for the original

def cmd_state(args):
    """What the mirror holds, for the sender to compare with. A file that
    is gone or has another size is not in the answer, so the next sync
    brings it; `--verify` reads every file for that. A promoted mirror
    answers without the lock, which a promote holds until it is done:
    the original asks this at its start."""
    folder, manifest = mirror(args.slug), {}
    state = judged(read_json(folder / STATE) or {}, args.slug)
    brief = args.brief or bool(state.get("promoted"))
    if not brief and folder.is_dir():
        with locked(args.slug) as (folder, _lock):
            state, manifest = read_json(folder / STATE) or {}, read_json(folder / MANIFEST) or {}
            manifest["files"] = {
                rel: entry for rel, entry in (manifest.get("files") or {}).items()
                if intact(folder / HOME / rel, entry, args.verify)}
            manifest["parts"] = {
                name: want for name, want in (manifest.get("parts") or {}).items()
                if (folder / name).is_file() and (not args.verify or sha256(folder / name) == want)}
    out = {"program": sha256(__file__), "host": socket.gethostname(), "state": state}
    if not brief:
        out.update({key: manifest.get(key) or {} for key in ("files", "parts", "framework")},
                   install=install_there(args.root))
    print(json.dumps(out))


def intact(path, entry, read):
    return path.is_file() and path.stat().st_size == entry[0] and \
        (not read or sha256(path) == entry[1])


def install_there(root):
    """The framework a promote would use: {"root", "version", "pending"};
    version is null when the root is empty or missing, "?" when it is
    something else; pending: its packages were not brought to it yet
    (bundle_boot.refresh)."""
    root = Path(os.path.expanduser(root))
    if not root.exists() or not any(root.iterdir()):
        return {"root": str(root), "version": None}
    try:
        text = (root / "pyproject.toml").read_text()
        found = re.search(r'(?m)^version = "([^"]+)"', text)
    except OSError:
        found = None
    if found and any((root / env / "bin" / "cousin-import").is_file() for env in (".venv", "venv")):
        with contextlib.suppress(OSError):
            return {"root": str(root), "version": found.group(1),
                    "pending": len((root / FIRST).read_text().split()) > 1}
        return {"root": str(root), "version": found.group(1), "pending": False}
    return {"root": str(root), "version": "?"}


def arrive(out):
    """stdin into `out`. A machine that dies or falls asleep in the middle
    never closes it, and sshd notices only hours later. Until then the
    lock would keep a promote out."""
    fd = sys.stdin.fileno()
    while select.select([fd], [], [], SILENT_S)[0]:
        data = os.read(fd, 1 << 20)
        if not data:
            return
        out.write(data)
    raise MirrorError("the sync stopped: nothing came for %g s" % SILENT_S)


def cmd_receive(args):
    """Take one sync from stdin: a zip of what changed."""
    with locked(args.slug, create=True) as (folder, _lock):
        packed, incoming = folder / "incoming.zip", folder / "incoming"
        try:
            with open(os.open(packed, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as fh:
                arrive(fh)
            incoming.mkdir(mode=0o700)
            unpack(folder, packed, incoming)
        except (OSError, zipfile.BadZipFile, tarfile.TarError, KeyError, EOFError,
                ValueError) as err:
            shutil.rmtree(incoming, ignore_errors=True)
            raise MirrorError("the sync did not arrive whole: %s: %s" % (type(err).__name__, err))
        except MirrorError:
            shutil.rmtree(incoming, ignore_errors=True)
            raise
        finally:
            packed.unlink(missing_ok=True)
        (incoming / READY).touch()
        apply(folder)
        state = read_json(folder / STATE)
    print(json.dumps({"ok": True, "synced_at": state["synced_at"]}))


def unpack(folder, packed, incoming):
    old_state = read_json(folder / STATE) or {}
    if old_state.get("promoted"):
        raise MirrorError("it was promoted here at %s: this mirror takes no more syncs"
                          % old_state["promoted"]["at"])
    with zipfile.ZipFile(packed) as zf:
        manifest = json.loads(zf.read(MANIFEST))
        source, known = manifest["source"], old_state.get("source")
        if known and any(known[k] != source[k] for k in ("host", "home")):
            raise MirrorError("this mirror is of the cousin on %s in %s, not of the one on %s in %s"
                              % (known["host"], known["home"], source["host"], source["home"]))
        for name in zf.namelist():
            if name in PARTS:
                with zf.open(name) as src, open(incoming / name, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                os.chmod(incoming / name, 0o600)
        with zf.open("home.tar.gz") as fh, tarfile.open(fileobj=fh, mode="r:gz") as tf:
            for info in tf:
                inside(info.name)
                tf.extract(info, incoming / HOME, filter="data")
    for name, want in manifest["parts"].items():
        path = incoming / name if (incoming / name).is_file() else folder / name
        if name not in PARTS or not path.is_file() or sha256(path) != want:
            raise MirrorError("%s did not arrive whole" % name)
    for rel, (size, want) in manifest["files"].items():
        inside(rel)
        new, old = incoming / HOME / rel, folder / HOME / rel
        if new.is_file():
            if sha256(new) != want:
                raise MirrorError("%s did not arrive whole" % rel)
        elif not old.is_file() or old.stat().st_size != size:
            raise MirrorError("the mirror has no %s, and the sync did not bring it" % rel)
    if set(manifest["modes"]) != set(manifest["files"]):
        raise MirrorError("the sync did not bring every file's mode")
    for rel in manifest["dirs"]:
        inside(rel)
    write_json(incoming / MANIFEST, manifest)
    write_json(incoming / STATE, {"synced_at": now_iso(), "synced_ts": time.time(),
                                  "source": manifest["source"], "name": manifest["name"],
                                  "version": manifest["framework"]["version"],
                                  "root": manifest["standby"]["root"],
                                  "every_minutes": manifest["standby"]["every_minutes"]})


def cmd_prepare(args):
    """Lay the framework down where a promote will want it, so a promote
    needs no network."""
    with locked(args.slug) as (folder, _lock):
        state, manifest = read_json(folder / STATE), read_json(folder / MANIFEST)
        if not manifest:
            raise MirrorError("nothing was synced here yet")
        path = build(folder, manifest, folder / "prepare.pyz", home=False)
        try:
            done = subprocess.run([sys.executable, str(path), "--framework-only", "--root",
                                   state["root"]], capture_output=True, text=True, check=False)
        finally:
            path.unlink(missing_ok=True)
        if done.returncode:
            raise MirrorError((done.stderr.strip() or done.stdout.strip())[-600:])
    print(json.dumps(install_there(state["root"])))


def cmd_retire(args):
    """Set a mirror aside, for a new one of the same name: `cousin-standby
    setup --replace`, when the cousin lives on the first machine again. Never
    while the cousin that this mirror became may still run here."""
    with locked(args.slug) as (folder, _lock):
        promoted = (read_json(folder / STATE) or {}).get("promoted")
        home = cousin_home(promoted["root"], args.slug) if promoted else None
        if home and home.exists() and not (home / HELD).exists():
            raise MirrorError("%s is not stopped here (cousin-supervisor stop %s): its mirror stays"
                              % (home, args.slug))
        aside = FOLDER / REPLACED / (args.slug + time.strftime("-%Y%m%dT%H%M%S"))
        aside.parent.mkdir(mode=0o700, exist_ok=True)
        os.rename(folder, aside)
    print(json.dumps({"aside": str(aside)}))


# ------------------------------------------------------------ for a person

def build(folder, manifest, path, *, home=True):
    """The exported cousin's file from the mirror; without `home` only the
    framework part of it."""
    parts = {n: folder / n for n in PARTS if n in manifest["parts"]}
    if not home:
        parts = {n: parts[n] for n in ("framework.bundle", BOOT)}
    tar_path = Path(str(path) + ".home")
    try:
        sums = {}
        if home:
            with tarfile.open(tar_path, "w:gz", compresslevel=1) as tf:
                for rel in sorted({*manifest["files"], *manifest["links"], *manifest["dirs"]}):
                    tf.add(folder / HOME / rel, arcname=rel, recursive=False)
            sums["home.tar.gz"] = sha256(tar_path)
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o700), "wb") as fh, \
                zipfile.ZipFile(fh, "w", zipfile.ZIP_STORED) as zf:
            for name, source in parts.items():
                zf.write(source, PARTS[name])
                if name != BOOT:
                    sums[name] = manifest["parts"][name]
            if home:
                zf.write(tar_path, "home.tar.gz")
            zf.writestr(MANIFEST, json.dumps(dict(
                {k: v for k, v in manifest.items() if k not in ("parts", "links", "dirs", "modes")},
                sha256=sums)))
    finally:
        tar_path.unlink(missing_ok=True)
    return path


def verify(folder, manifest):
    """Every file's hash: a mirror sits for months before it is needed."""
    bad = [rel for rel, (_size, want) in manifest["files"].items()
           if not (folder / HOME / rel).is_file() or sha256(folder / HOME / rel) != want]
    bad += [name for name, want in manifest["parts"].items()
            if not (folder / name).is_file() or sha256(folder / name) != want]
    if bad:
        raise MirrorError("the mirror is damaged: %d file(s), %s first" % (len(bad), bad[0]))


def ago(seconds):
    seconds = max(0, int(seconds))
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            n = seconds // size
            return "%d %s%s" % (n, unit, "" if n == 1 else "s")
    return "%d seconds" % seconds


def cousin_home(root, slug):
    return Path(root) / "cousins" / slug


def inode(home):
    try:
        return home.stat().st_ino
    except OSError:
        return None


def judged(state, slug):
    """The state, with an unfinished promote called done when its cousin is
    in: only the word of it is missing (a machine that went down in that
    moment)."""
    promoted = state.get("promoted")
    if promoted and not promoted["done"] and left_behind(promoted, slug) == "whole":
        return dict(state, promoted=dict(promoted, done=True))
    return state


def left_behind(promoted, slug):
    """What a promote's import left: None when no home of its own, "half"
    when it stopped on the way, "whole" when the cousin is in. The import
    takes IMPORTING away as its last step, so a "whole" one stays that,
    whoever stops or starts it later."""
    home = cousin_home(promoted["root"], slug)
    if inode(home) in (None, promoted["was"]):
        return None
    return "half" if (home / IMPORTING).exists() else "whole"


def take_back(folder, state):
    """Nothing came of this promote: the original may start again."""
    write_json(folder / STATE, {key: value for key, value in state.items() if key != "promoted"})


def cmd_promote(args):
    # a terminal that closes ends nothing, from the first step on. A handler
    # and not SIG_IGN: what is started here would inherit that
    signal.signal(signal.SIGHUP, lambda *_: None)
    with locked(args.slug) as (folder, lock):
        state = judged(read_json(folder / STATE) or {}, args.slug)
        manifest, promoted = read_json(folder / MANIFEST), state.get("promoted")
        if not manifest:
            raise MirrorError("no mirror of %s here" % args.slug)
        if promoted and promoted["done"]:
            raise MirrorError("it was promoted here already, at %s, into %s. If it does not run:"
                              " cousin-spawn %s --start" % (promoted["at"], promoted["root"],
                                                            args.slug))
        age = time.time() - state["synced_ts"]
        if not args.force and not promoted and \
                age < max(QUIET_AT_LEAST, 2 * 60 * state["every_minutes"]):
            raise MirrorError(
                "the original on %s synced %s ago, so it is probably alive, and two live copies"
                " both answer. On that machine: cousin-standby handover %s. If it is gone for"
                " good: promote %s --force" % (state["source"]["host"], ago(age), args.slug,
                                               args.slug))
        root = os.path.abspath(os.path.expanduser(args.root or state["root"]))
        # first of all: the original must find this at its next start or
        # sync, and reading and packing the mirror takes a while
        write_json(folder / STATE, dict(state, promoted={
            "at": now_iso(), "root": root, "host": socket.gethostname(), "done": False,
            "was": inode(cousin_home(root, args.slug))}))
        try:
            verify(folder, manifest)
            build(folder, manifest, folder / ("%s.pyz" % args.slug))
        except BaseException:                           # Ctrl-C too
            take_back(folder, state)
            raise
        with open(folder / LOG, "wb") as log:
            # the lock goes along: it is held until the import is over, whoever dies
            fd = lock.fileno()
            worker = subprocess.Popen([sys.executable, __file__, "import", args.slug, "--lock", str(fd)],
                                      stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.PIPE,
                                      start_new_session=True, pass_fds=(fd,))
        try:
            follow(worker, folder / LOG)
        except KeyboardInterrupt:
            raise MirrorError("the promote goes on without this terminal: its words are in %s"
                              % (folder / LOG))
        said = worker.stderr.read().decode("utf-8", "replace").strip()
        if worker.returncode:
            raise MirrorError(said.splitlines()[-1].removeprefix("standby: ") if said else
                              "the promote was stopped (exit %d): run it again" % worker.returncode)
        words = (folder / LOG).read_text(errors="replace").splitlines()
    tell("%s was last synced %s ago; what the original did after that is not in it\n"
         % (state["name"], ago(age)))
    last = [line for line in words if line.startswith(NOT_STARTED)]
    if not last and (cousin_home(root, args.slug) / HELD).exists():      # the import died before it
        last = ["%s: the import ended before that. To start it on %s: cousin-spawn %s --start"
                % (NOT_STARTED, socket.gethostname(), args.slug)]
    for line in last:                                   # the last word: it is in, and nobody runs
        tell(line + "\n")


def tell(text):
    """To whoever reads. One that went away (an ssh that broke) ends the
    saying, not the work."""
    try:
        print(text, end="", flush=True)
    except OSError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def follow(worker, log):
    """Say what the worker says until it is over."""
    with open(log, errors="replace") as fh:
        over = False
        while not over:
            over = worker.poll() is not None
            tell(fh.read())
            if not over:
                time.sleep(0.1)


def cmd_import(args):
    """promote's second half, in its own session: run the file, then write
    down how it ended, by what it left and not by its exit code alone."""
    folder = mirror(args.slug)
    state = read_json(folder / STATE)
    promoted, path = state["promoted"], folder / ("%s.pyz" % args.slug)
    with tempfile.TemporaryFile() as err:
        code = subprocess.run([sys.executable, str(path), "--root", promoted["root"], "--promoted"],
                              stdin=subprocess.DEVNULL, stderr=err, check=False,
                              pass_fds=(args.lock,)).returncode
        err.seek(0)
        said = err.read().decode("utf-8", "replace").strip()
    path.unlink(missing_ok=True)
    print(said, flush=True)
    left = left_behind(promoted, args.slug)
    if code == 0 or left == "whole":
        write_json(folder / STATE, dict(state, promoted=dict(promoted, done=True)))
        return
    why = said.splitlines()[-1] if said else "exit %d" % code
    if left == "half":
        raise MirrorError("the import stopped half way, run the promote again: %s" % why)
    take_back(folder, state)
    raise MirrorError("the import failed, nothing was promoted: %s" % why)


def cmd_list(args):
    rows = []
    for folder in sorted(p for p in FOLDER.iterdir() if p.is_dir() and SLUG.match(p.name)):
        try:
            state = read_json(folder / STATE)
        except MirrorError as err:               # one bad mirror never hides the rest
            rows.append({"slug": folder.name, "error": str(err)})
            continue
        if state:
            rows.append(dict(judged(state, folder.name), slug=folder.name))
    if args.json:
        print(json.dumps(rows))
        return
    for row in rows:
        if "error" in row:
            print("%s: %s" % (row["slug"], row["error"]))
            continue
        promoted = row.get("promoted")
        if promoted and promoted["done"] and \
                (cousin_home(promoted["root"], row["slug"]) / HELD).exists():
            promoted = dict(promoted, at=promoted["at"] + ", and it is stopped now")
        print("%s: %s, framework %s, from %s, synced %s ago%s" % (
            row["slug"], row["name"], row["version"], row["source"]["host"],
            ago(time.time() - row["synced_ts"]),
            "" if not promoted else ", PROMOTED at %s" % promoted["at"] if promoted["done"] else
            ", a promote began at %s and is not finished" % promoted["at"]))
    if not rows:
        print("no mirror here")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="standby.py", description="mirrors of cousins that run"
                                     " on another machine, and how to bring one up here")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("list", help="the mirrors kept here")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("promote", help="turn a mirror into the live cousin: the original is gone")
    p.add_argument("slug")
    p.add_argument("--force", action="store_true",
                   help="though the original synced a moment ago: you know it is stopped")
    p.add_argument("--root", help="the framework root (else what the original's settings say)")
    # called by the original, over ssh, and `import` by promote
    for name in ("state", "receive", "prepare", "retire", "import"):
        p = sub.add_parser(name)
        p.add_argument("slug")
        if name == "import":
            p.add_argument("--lock", type=int, required=True)
        if name == "state":
            p.add_argument("--brief", action="store_true")
            p.add_argument("--verify", action="store_true")
            p.add_argument("--root", default="~/cousins-framework")
    args = parser.parse_args(argv)
    try:
        {"list": cmd_list, "promote": cmd_promote, "state": cmd_state, "receive": cmd_receive,
         "prepare": cmd_prepare, "retire": cmd_retire, "import": cmd_import}[args.command](args)
    except (MirrorError, OSError) as err:
        print("standby: %s" % err, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
