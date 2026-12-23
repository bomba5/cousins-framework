"""cousin-export: one cousin as one file that installs itself.

The file (its members: bundle.py) carries the framework at the commit
this install runs, the cousin's home, and the few things a cousin has
outside its home: the agent CLI's memory folder, its pending schedules
and, for a machine with no install yet, the law, the harness settings
and the shared rules. `python3 <file>` on another machine lays all of it
down (bundle_boot.py, then import_home.py).

The source is only read. It may be live: the databases are copied with
VACUUM INTO, and in backup.py's order (the inbox, the event streams, the
other databases, then the rest), so a restored row is answered twice at
worst and never lost. A `.jsonl` is cut in the copy to its last whole
line. A file that goes away between the listing and the read is counted,
not an error.

What stays behind, and is always named in the manifest and the report:

- folders nobody needs to run the cousin (LEFT_OUT), with their sizes.
  cousin.toml `[export]` `include` and `exclude`, or the flags, change
  that;
- its secrets, by name, unless --with-secrets carries them encrypted: the
  home's `.secrets/`, files named like keys (SECRET_FILES), the credentials
  in `.mcp.json`, its Telegram bot token and its account's key file;
- the login. It belongs to the machine: the target uses its own;
- its skills. An approval is the operator's act on that install;
- the conversation the model has open (SESSION_FILES): the copy starts a
  new session from its state digest, as after any rollover.

The memory and the chat are carried as they are. A password someone once
typed in the chat is in the file, so the file is private: 0700.
"""
import argparse
import fnmatch
import getpass
import io
import json
import os
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from cousin_lib import accounts, backup, bundle, bundle_boot, version
from cousin_lib.bundle import BundleError
from cousin_lib.config import (CousinConfig, FrameworkConfig, MissingConfigError,
                               expand_harness_path, harness_config)
from cousin_lib.trace import traced_cli

# At the top of the home: work in progress, runtime files, old copies.
LEFT_OUT = ("run", "tmp", "scratch", "worktrees", "legacy", ".git")
# Anywhere in the home: rebuilt by the tool that made them.
LEFT_OUT_ANYWHERE = ("node_modules", "__pycache__", ".venv")
# Runtime files under data/ and the open conversation.
SESSION_FILES = ("data/sessions.db", "data/runner-session*.json", "data/rollover.json",
                 "data/runner-restart.json", "data/login-required.json")
RUNTIME = ("data/run", "data/*.pid", "data/*.lock", "*.db-wal", "*.db-shm", "*.db-journal")
SECRET_FILES = (".env", ".env.*", "*.pem", "*.key", "*.token", ".netrc", ".credentials.json",
                "credentials.json", "id_rsa", "id_ed25519", "id_ecdsa")
SECRET_DIR = ".secrets"
SQLITE_HEAD = b"SQLite format 3\x00"
WHOLE = 64 * 1024 * 1024        # a file up to this is read at once, so its size cannot move
BIG = 50 * 1000 * 1000          # a top-level folder over this is named in the report
FRESH_CONFIG = ("config/law.md", "config/harness.toml")


def _toml(home):
    return tomllib.loads((Path(home) / "cousin.toml").read_text())


def _match(rel, patterns):
    """`rel` is one of the patterns, lies under one, or matches it."""
    parts = rel.split("/")
    return any(fnmatch.fnmatchcase("/".join(parts[:i]), pattern.strip("/"))
               for pattern in patterns for i in range(1, len(parts) + 1))


def _named(rel, patterns):
    """The last part of `rel` matches one of the name patterns."""
    return any(fnmatch.fnmatchcase(rel.rsplit("/", 1)[-1], p) for p in patterns)


def _size(path):
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total


def patterns_of(home, include=(), exclude=()):
    """The home's own [export] lists with the flags added."""
    table = _toml(home).get("export") or {}
    lists = []
    for key, extra in (("include", include), ("exclude", exclude)):
        value = table.get(key) or []
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            raise BundleError("cousin.toml [export] %s must be a list of paths" % key)
        lists.append(list(value) + list(extra))
    return lists


def plan(home, *, include=(), exclude=()):
    """What an export of `home` takes, read from the disk and written
    nowhere: {"files": [relative path], "links": [...], "left_out":
    [{"path", "bytes", "why"}], "secrets": [relative path]}. `include`
    brings back a folder left out by default; `exclude` wins over it.
    Neither one ever moves a secret into the plain part."""
    home = Path(home)
    include, exclude = patterns_of(home, include, exclude)
    out = {"files": [], "links": [], "left_out": [], "secrets": []}

    def leave(rel, path, why, is_dir):
        out["left_out"].append({"path": rel, "why": why,
                                "bytes": _size(path) if is_dir else path.lstat().st_size})

    def why_not(rel, name, top):
        if _match(rel, exclude):
            return "excluded"
        if _match(rel, include):
            return None
        if (top and name in LEFT_OUT) or name in LEFT_OUT_ANYWHERE:
            return "default"
        if _match(rel, SESSION_FILES):
            return "session"
        return None

    def walk(folder, prefix):
        for entry in sorted(os.scandir(folder), key=lambda e: e.name):
            rel, path = prefix + entry.name, Path(entry.path)
            is_dir = entry.is_dir(follow_symlinks=False)
            if _match(rel, RUNTIME):
                continue
            if entry.name == SECRET_DIR and is_dir:
                out["secrets"] += sorted(
                    p.relative_to(home).as_posix() for p in path.rglob("*")
                    if p.is_file() and not p.is_symlink())
                continue
            why = why_not(rel, entry.name, not prefix)
            if why:
                leave(rel, path, why, is_dir)
            elif entry.is_symlink():
                target = os.path.normpath(os.path.join(os.path.dirname(rel),
                                                       os.readlink(entry.path)))
                if os.path.isabs(target) or target.split("/")[0] == "..":
                    leave(rel, path, "link out of the home", False)
                else:
                    out["links"].append(rel)
            elif is_dir:
                walk(entry.path, rel + "/")
            elif not stat.S_ISREG(entry.stat(follow_symlinks=False).st_mode):
                continue                                   # a socket, a pipe
            elif _named(rel, SECRET_FILES) and entry.stat().st_size:
                out["secrets"].append(rel)
            else:
                out["files"].append(rel)

    walk(home, "")
    return out


def _is_db(path):
    if path.suffix != ".db":
        return False
    with open(path, "rb") as fh:
        return fh.read(len(SQLITE_HEAD)) == SQLITE_HEAD


def _ordered(files):
    """backup.py's order: the inbox, the streams, the other databases, the rest."""
    def rank(rel):
        if rel == "data/" + backup.INBOX_DB:
            return 0
        if rel.startswith("data/stream/"):
            return 1
        return 2 if rel.endswith(".db") else 3
    return sorted(files, key=lambda rel: (rank(rel), rel))


def redact_mcp(text):
    """(text, names): .mcp.json with every credential in a server's env or
    headers emptied, and which ones. A value that only names a variable
    (`${X}`) is no secret and stays."""
    try:
        data = json.loads(text)
        servers = data["mcpServers"].items()
    except (ValueError, KeyError, TypeError, AttributeError):
        return text, []
    names = []
    for server, entry in servers:
        for table in ("env", "headers"):
            values = entry.get(table) if isinstance(entry, dict) else None
            for key, value in (values or {}).items() if isinstance(values, dict) else ():
                secret = accounts.credential_name(key.upper().replace("-", "_")) or \
                    key.lower() in ("authorization", "cookie")
                if secret and isinstance(value, str) and value and not value.startswith("${"):
                    values[key] = ""
                    names.append("%s: %s" % (server, key))
    return (json.dumps(data, indent=2) + "\n", names) if names else (text, [])


def outside_secrets(home, root):
    """{path relative to the root: file} of the cousin's secrets that the
    install keeps: its Telegram bot token and its account's key file."""
    data, out = _toml(home), {}
    token = (data.get("telegram") or {}).get("token_file")
    try:
        key = accounts.for_cousin(home, root).secret_file
    except accounts.AccountsError:
        key = None
    for path in ([Path(root) / token] if isinstance(token, str) and token else []) + \
            ([key] if key else []):
        path = Path(os.path.normpath(path))
        if path.is_file() and path.is_relative_to(root) and not path.is_relative_to(home):
            out[path.relative_to(root).as_posix()] = path
    return out


def _schedules(root, slug):
    path = Path(root) / "data" / "scheduled.db"
    if not path.is_file():
        return []
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
    try:
        rows = conn.execute("SELECT target_ts, prompt, created_at FROM scheduled_jobs"
                            " WHERE cousin = ? AND status = 'pending' ORDER BY target_ts",
                            (slug,)).fetchall()
    finally:
        conn.close()
    return [{"target_ts": t, "prompt": p, "created_at": c} for t, p, c in rows]


def _skills(root, slug):
    """The skills this cousin has here, by the name it loads them under:
    they are not carried."""
    base = Path(root) / "skills"
    return sorted("%s:%s" % (repo.name if folder == slug else folder, skill.parent.name)
                  for repo in (base.iterdir() if base.is_dir() else ())
                  for folder in (slug, "shared")
                  for skill in (repo / folder).glob("**/SKILL.md"))


def install_part(home, root, slug):
    """What install.json holds. `fresh` is used only by a machine that had
    no install: an existing one keeps its own law, settings and rules."""
    root, data = Path(root), _toml(home)
    fresh = {}
    for rel in FRESH_CONFIG:
        if (root / rel).is_file():
            fresh[rel] = (root / rel).read_text()
    for path in sorted((root / "shared").glob("*.md")):
        fresh["shared/" + path.name] = path.read_text()
    return {"schedules": _schedules(root, slug), "fresh": fresh,
            "account": (data.get("agent") or {}).get("account"),
            "plugins": (data.get("plugins") or {}).get("enabled") or [],
            "skills": _skills(root, slug), "user_home": str(Path.home())}


def _git(*argv):
    r = subprocess.run(["git", "-C", str(version.CHECKOUT), *argv], capture_output=True,
                       text=True, check=False)
    if r.returncode:
        raise BundleError("git %s failed: %s" % (argv[0], r.stderr.strip()[-300:]))
    return r.stdout.strip()


def framework_part(out):
    """`git bundle` of the running commit into `out`; what the manifest
    says about it. Local edits are not in a commit, so not in the file:
    `dirty` says there were some."""
    if not (version.CHECKOUT / ".git").exists():
        raise BundleError("the framework does not run from a git checkout (%s), so its code"
                          " cannot be put in the file" % version.CHECKOUT)
    commit = _git("rev-parse", "HEAD")
    _git("bundle", "create", "-q", str(out), "HEAD")
    try:
        origin = _git("remote", "get-url", "origin")
    except BundleError:
        origin = None
    if origin and "@" in origin.split("://", 1)[-1].split("/", 1)[0] and "://" in origin:
        origin = None                      # a credential in the URL stays here
    return {"version": version.version(), "commit": commit, "origin": origin,
            "dirty": bool(_git("status", "--porcelain", "--untracked-files=no"))}


class _Home:
    """Writes the home's tar.gz, one file at a time, and remembers each
    file's size and hash."""

    def __init__(self, home, tar, tmp):
        self.home, self.tar, self.tmp = Path(home), tar, Path(tmp)
        self.files, self.gone = {}, 0

    def _bytes(self, rel, data, source):
        import hashlib
        st = source.stat()
        info = tarfile.TarInfo(rel)
        info.size, info.mode, info.mtime = len(data), stat.S_IMODE(st.st_mode), int(st.st_mtime)
        self.tar.addfile(info, io.BytesIO(data))
        self.files[rel] = [len(data), hashlib.sha256(data).hexdigest()]

    def _copy(self, rel, copy, source):
        info = tarfile.TarInfo(rel)
        st = source.stat()
        info.size = copy.stat().st_size
        info.mode, info.mtime = stat.S_IMODE(st.st_mode), int(st.st_mtime)
        with open(copy, "rb") as fh:
            self.tar.addfile(info, fh)
        self.files[rel] = [info.size, bundle.sha256_file(copy)]

    def add(self, rel):
        source, copy = self.home / rel, self.tmp / "copy"
        try:
            if _is_db(source):
                backup._snapshot_db(source, copy)
                self._copy(rel, copy, source)
            elif rel.endswith(".jsonl"):
                backup._snapshot_stream(source, copy)
                self._copy(rel, copy, source)
            elif source.stat().st_size <= WHOLE:
                self._bytes(rel, source.read_bytes(), source)
            else:
                shutil.copyfile(source, copy)
                self._copy(rel, copy, source)
        except FileNotFoundError:
            self.gone += 1
        except (OSError, sqlite3.Error) as err:
            raise BundleError("cannot read %s: %s" % (source, err))
        finally:
            copy.unlink(missing_ok=True)

    def text(self, rel, text):
        self._bytes(rel, text.encode("utf-8"), self.home / rel)

    def link(self, rel):
        info = tarfile.TarInfo(rel)
        info.type, info.linkname = tarfile.SYMTYPE, os.readlink(self.home / rel)
        self.tar.addfile(info)


def secret_names(home, root, chosen):
    """Every secret an export of `home` meets, by name: files of the home,
    files the install keeps for it, credentials inside .mcp.json."""
    names = ["home/" + rel for rel in chosen["secrets"]]
    names += ["root/" + rel for rel in outside_secrets(home, root)]
    if ".mcp.json" in chosen["files"]:
        names += ["home/.mcp.json (%s)" % name
                  for name in redact_mcp((Path(home) / ".mcp.json").read_text())[1]]
    return names


def _harness_memory(home, root, out):
    """The agent CLI's memory folder as a tar.gz, or 0 when it has none."""
    template = (harness_config(root) or {}).get("auto_memory_dir")
    folder = expand_harness_path(template, home) if template else None
    if folder is None or not folder.is_dir():
        return 0
    files = [p for p in sorted(folder.rglob("*")) if p.is_file() and not p.is_symlink()]
    with tarfile.open(out, "w:gz") as tf:
        for path in files:
            tf.add(path, arcname=path.relative_to(folder).as_posix(), recursive=False)
    return len(files)


def default_name(slug, when):
    return "%s-%s-%s%s" % (slug, version.version(), when.strftime("%Y%m%dT%H%M%SZ"),
                           bundle.SUFFIX)


def export(home, root, out, *, include=(), exclude=(), passphrase=None, say=lambda line: None):
    """Write the file. `out` is a folder (the name is made: default_name)
    or the file's path; one that exists is refused. A passphrase carries
    the secrets, encrypted. Nothing is left behind on a failure. Returns
    {"path", "bytes", "manifest"}."""
    home, root = Path(os.path.abspath(home)), Path(os.path.abspath(root))
    config = CousinConfig.load(home)
    if passphrase is not None:
        bundle.check_passphrase(passphrase)
    when = datetime.now(timezone.utc)
    out = Path(os.path.abspath(out))
    path = out / default_name(config.slug, when) if out.is_dir() else out
    if path.is_relative_to(home):
        raise BundleError("write it outside the home: %s would end up in its own copy" % path)
    if path.exists():
        raise BundleError("%s exists" % path)
    if not path.parent.is_dir():
        raise BundleError("no folder %s" % path.parent)
    chosen = plan(home, include=include, exclude=exclude)
    with tempfile.TemporaryDirectory(prefix=".cousin-export-", dir=path.parent) as tmp:
        tmp = Path(tmp)
        say("framework")
        framework = framework_part(tmp / bundle.FRAMEWORK)
        say("home: %d files" % len(chosen["files"]))
        redacted, plain_mcp = [], None
        with tarfile.open(tmp / bundle.HOME, "w:gz", compresslevel=3) as tar:
            writer = _Home(home, tar, tmp)
            for rel in _ordered(chosen["files"]):
                if rel == ".mcp.json":
                    plain_mcp = (home / rel).read_text()
                    text, redacted = redact_mcp(plain_mcp)
                    writer.text(rel, text)
                else:
                    writer.add(rel)
            for rel in chosen["links"]:
                writer.link(rel)
        members = {"harness_memory": _harness_memory(home, root, tmp / bundle.HARNESS_MEMORY)}
        (tmp / bundle.INSTALL).write_text(json.dumps(install_part(home, root, config.slug)))
        outside = outside_secrets(home, root)
        names = secret_names(home, root, chosen)
        if passphrase is not None and names:
            say("secrets: %d, encrypted" % len(names))
            sealed = {"home/" + rel: home / rel for rel in chosen["secrets"]}
            sealed.update({"root/" + rel: p for rel, p in outside.items()})
            blobs = {name: (p.read_bytes(), 0o600) for name, p in sealed.items()}
            if redacted:
                blobs["home/.mcp.json"] = (plain_mcp.encode("utf-8"), 0o600)
            (tmp / bundle.SECRETS).write_bytes(
                bundle.encrypt(bundle.tar_bytes(blobs), passphrase))
        parts = [name for name in (bundle.FRAMEWORK, bundle.HOME, bundle.HARNESS_MEMORY,
                                   bundle.INSTALL, bundle.SECRETS) if (tmp / name).is_file()]
        manifest = {
            "format": bundle.FORMAT, "slug": config.slug, "name": config.name,
            "created_at": when.isoformat(timespec="seconds"),
            "source": {"host": socket.gethostname(), "home": str(home), "root": str(root)},
            "framework": framework, "files": writer.files, "gone": writer.gone,
            "harness_memory": members["harness_memory"],
            "left_out": chosen["left_out"],
            "secrets": {"carried": bundle.SECRETS in parts, "names": names},
            "sha256": {name: bundle.sha256_file(tmp / name) for name in parts}}
        say("file")
        staged = tmp / "file"
        with open(staged, "wb") as fh:
            fh.write(b"#!/usr/bin/env python3\n")
            with zipfile.ZipFile(fh, "w", zipfile.ZIP_STORED) as zf:
                zf.write(bundle_boot.__file__, bundle.MAIN)
                zf.writestr(bundle.MANIFEST, json.dumps(manifest))
                for name in parts:
                    zf.write(tmp / name, name)
        os.chmod(staged, 0o700)
        os.rename(staged, path)
    return {"path": str(path), "bytes": path.stat().st_size, "manifest": manifest}


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return "%d %s" % (n, unit) if unit == "B" else "%.1f %s" % (n, unit)
        n /= 1000.0


def report(manifest, skills=(), flags=False):
    """The lines that say what is large in the file and what is not in it.
    `flags` names the command's own options in them."""
    lines, top = [], {}
    for rel, entry in manifest["files"].items():
        name = rel.split("/", 1)[0]
        top[name] = top.get(name, 0) + entry[0]
    big = [(name, n) for name, n in sorted(top.items(), key=lambda kv: -kv[1])[:4] if n > BIG]
    if big:
        lines.append("largest in it: " + ", ".join("%s (%s)" % (name, human(n)) for name, n in big)
                     + ("; --exclude leaves one out" if flags else ""))
    left = [e for e in manifest["left_out"] if e["why"] != "session" and e["bytes"]]
    if left:
        lines.append("left out: " + ", ".join("%s (%s)" % (e["path"], human(e["bytes"]))
                                              for e in left))
    secrets = manifest["secrets"]
    if secrets["names"]:
        lines.append("secrets %s: %s" % ("carried, encrypted" if secrets["carried"]
                                         else "NOT in the file" + (
                                             " (--with-secrets carries them)" if flags else ""),
                                         ", ".join(secrets["names"])))
    if skills:
        lines.append("skills NOT in the file (approve them on the other install): "
                     + ", ".join(skills))
    if manifest["framework"]["dirty"]:
        lines.append("the framework here has local edits; the file has the commit %s without them"
                     % manifest["framework"]["commit"][:8])
    return lines


def _ask_passphrase():
    if not sys.stdin.isatty():
        raise BundleError("no terminal to ask for the passphrase: use --passphrase-file")
    first = bundle.check_passphrase(getpass.getpass("passphrase for the secrets: "))
    if getpass.getpass("again: ") != first:
        raise BundleError("the two passphrases differ")
    return first


@traced_cli("cousin-export")
def export_main(argv=None):
    """Exit 0 written (or listed), 1 it failed, 2 usage or refused."""
    parser = argparse.ArgumentParser(
        prog="cousin-export",
        description="write one cousin, with the framework, as one file that installs itself")
    parser.add_argument("slug")
    parser.add_argument("--root", help="the framework root (else FRAMEWORK_ROOT)")
    parser.add_argument("--out", default=".",
                        help="a folder, or the file to write (default: here)")
    parser.add_argument("--include", action="append", default=[], metavar="PATH",
                        help="carry a folder that is left out by default (legacy, .git, ...)")
    parser.add_argument("--exclude", action="append", default=[], metavar="PATH",
                        help="leave this path of the home out")
    parser.add_argument("--with-secrets", action="store_true",
                        help="carry the cousin's secrets, encrypted with a passphrase")
    parser.add_argument("--passphrase-file", metavar="FILE",
                        help="read the passphrase from FILE's first line instead of asking")
    parser.add_argument("--dry-run", action="store_true",
                        help="say what would be taken and left; write nothing")
    args = parser.parse_args(argv)
    try:
        root = FrameworkConfig.for_command(args.root).root
        home = root / "cousins" / args.slug
        if not (home / "cousin.toml").is_file():
            raise BundleError("no cousin %r under %s" % (args.slug, root / "cousins"))
        if args.passphrase_file and not args.with_secrets:
            raise BundleError("--passphrase-file goes with --with-secrets")
        if args.dry_run:
            chosen = plan(home, include=args.include, exclude=args.exclude)
            print("%d files, %s before compression" % (
                len(chosen["files"]),
                human(sum((home / rel).stat().st_size for rel in chosen["files"]))))
            fake = {"left_out": chosen["left_out"], "framework": {"dirty": False},
                    "files": {rel: [(home / rel).stat().st_size] for rel in chosen["files"]},
                    "secrets": {"carried": False, "names": secret_names(home, root, chosen)}}
            for line in report(fake, _skills(root, args.slug), flags=True):
                print(line)
            return 0
        passphrase = None
        if args.with_secrets:
            passphrase = bundle.read_passphrase_file(args.passphrase_file) \
                if args.passphrase_file else _ask_passphrase()
        started = time.monotonic()
        result = export(home, root, args.out, include=args.include, exclude=args.exclude,
                        passphrase=passphrase, say=lambda line: print("  " + line, flush=True))
    except (BundleError, MissingConfigError, tomllib.TOMLDecodeError) as err:
        print("cousin-export: %s" % err, file=sys.stderr)
        return 2
    except OSError as err:
        print("cousin-export: %s" % err, file=sys.stderr)
        return 1
    print("%s (%s, %.0f s)" % (result["path"], human(result["bytes"]),
                               time.monotonic() - started))
    for line in report(result["manifest"], _skills(root, args.slug), flags=True):
        print(line)
    print("on the other machine: python3 %s" % Path(result["path"]).name)
    print("the file holds this cousin's memory and chat: keep it private")
    return 0


if __name__ == "__main__":
    sys.exit(export_main())
