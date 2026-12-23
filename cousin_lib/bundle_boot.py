"""The program inside an exported cousin's file (cousin_lib/export_home.py).

It is copied into the file as `__main__.py`, so `python3 <file>` runs it:
stdlib only, and nothing here may import cousin_lib, which the target
machine does not have yet. It lays the framework down when the root has
none, then hands the whole file to that install's own `cousin-import`,
which does the rest (cousin_lib/import_home.py).

Nothing is laid down from a damaged file: every hash is checked first. A
root it made carries the mark FIRST until a cousin is in, so a run that
stopped (a wrong passphrase, Ctrl-C in the package install) is finished by
the same command.
"""
import sys
import tarfile

if not hasattr(tarfile, "data_filter"):            # it came with 3.11.4 and 3.12
    sys.exit("this file needs python 3.11.4 or newer; this is %d.%d.%d" % sys.version_info[:3])

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

DEFAULT_ROOT = "~/cousins-framework"
FIRST = ".git/cousin-first-import"                 # bundle.FIRST


def fail(message):
    print("cousin bundle: %s" % message, file=sys.stderr)
    raise SystemExit(2)


def run(argv, what, **kw):
    print("  %s" % what, flush=True)
    try:
        subprocess.run([str(a) for a in argv], check=True, **kw)
    except FileNotFoundError:
        fail("%s: %s is not installed" % (what, argv[0]))
    except subprocess.CalledProcessError as err:
        fail("%s failed (exit %d)" % (what, err.returncode))


def importer(root):
    """The install's own cousin-import, or None. `root` is where its
    cousins/ and config/ are; the environment sits beside them."""
    for env in (".venv", "venv"):
        path = root / env / "bin" / "cousin-import"
        if path.is_file():
            return path
    return None


def check(archive, manifest):
    """Every part's hash, before anything is written."""
    for name, want in manifest["sha256"].items():
        digest = hashlib.sha256()
        try:
            with archive.open(name) as fh:
                for block in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(block)
        except (KeyError, zipfile.BadZipFile):
            digest = None
        if digest is None or digest.hexdigest() != want:
            fail("%s in the file is damaged: copy the file again" % name)


def lay_down(archive, manifest, root):
    """A checkout of the exported commit at `root`, with its own
    environment. Built beside `root` and renamed, so a failure leaves
    nothing where the install would be."""
    fw = manifest["framework"]
    if not shutil.which("git"):
        fail("git is needed to lay down the framework")
    root.parent.mkdir(parents=True, exist_ok=True)
    print("framework %s into %s" % (fw["version"], root), flush=True)
    with tempfile.TemporaryDirectory(prefix=".cousin-bundle-", dir=root.parent) as tmp:
        tmp = Path(tmp)
        bundle = tmp / "framework.bundle"
        with archive.open("framework.bundle") as src, open(bundle, "wb") as dst:
            shutil.copyfileobj(src, dst)
        tree = tmp / "tree"
        run(["git", "init", "-q", tree], "new checkout")
        run(["git", "-C", tree, "fetch", "-q", bundle, "HEAD"], "code from the file")
        run(["git", "-C", tree, "-c", "advice.detachedHead=false", "checkout", "-q",
             fw["commit"]], "commit %s" % fw["commit"][:8])
        if fw.get("origin"):
            run(["git", "-C", tree, "remote", "add", "origin", fw["origin"]],
                "origin for later upgrades")
        (tree / FIRST).write_text(fw["commit"])
        os.rename(tree, root)
    try:
        environment(root)
    except BaseException:                          # Ctrl-C too
        shutil.rmtree(root, ignore_errors=True)
        raise


def head(root):
    done = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True,
                          text=True, check=False)
    return done.stdout.strip() if done.returncode == 0 else None


def untouched(root):
    """An install this program laid down, with no cousin in it yet and
    still at a commit it was given (4.29.0 left the mark empty): no
    person's work."""
    try:
        given = (root / FIRST).read_text().split()
    except OSError:
        return False
    return (not given or head(root) in given) and not any((root / "cousins").glob("*/cousin.toml"))


def refresh(archive, manifest, root):
    """Bring an untouched install to the file's commit (a standby's waits
    for its promote), and finish a package install that stopped. Any other
    one is its operator's to upgrade. The mark names both commits until the
    packages are in too. They go into the environment that is there: when
    they cannot be had, the old ones still work."""
    commit, was, mark = manifest["framework"]["commit"], head(root), root / FIRST
    if was != commit:
        with tempfile.TemporaryDirectory(prefix=".cousin-bundle-", dir=root.parent) as tmp:
            bundle = Path(tmp) / "framework.bundle"
            with archive.open("framework.bundle") as src, open(bundle, "wb") as dst:
                shutil.copyfileobj(src, dst)
            run(["git", "-C", root, "fetch", "-q", bundle, "HEAD"], "code from the file")
            mark.write_text("%s %s" % (was, commit))
            run(["git", "-C", root, "-c", "advice.detachedHead=false", "checkout", "-q", commit],
                "commit %s" % commit[:8])
    elif importer(root) and len(mark.read_text().split()) < 2:
        print("  %s is current" % root)
        return
    environment(root, keep=importer(root) is not None)
    mark.write_text(commit)


def environment(root, keep=False):
    venv, target = root / ".venv", "%s[mcp,sdk]" % root
    # ssh runs a command without the login shell's PATH
    uv = shutil.which("uv") or shutil.which("uv", path=os.path.expanduser("~/.local/bin"))
    if uv:
        if not keep:
            run([uv, "venv", "-q", "--clear", "--python", sys.executable, venv], "environment (uv)")
        run([uv, "pip", "install", "-q", "--python", venv / "bin" / "python", "-e", target],
            "packages")
    else:
        if not keep:
            run([sys.executable, "-m", "venv", "--clear", venv], "environment")
        run([venv / "bin" / "python", "-m", "pip", "install", "-q", "-e", target], "packages")


def main(argv=None):
    me = Path(sys.argv[0]).resolve()
    with zipfile.ZipFile(me) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        parser = argparse.ArgumentParser(
            prog=me.name,
            description="Install the cousin %s (exported %s, framework %s) on this machine."
                        % (manifest["name"], manifest["created_at"],
                           manifest["framework"]["version"]),
            epilog="Any other option goes to cousin-import: --start, --passphrase-file,"
                   " --no-schedules.")
        parser.add_argument("--root", default=DEFAULT_ROOT,
                            help="the framework root: an existing install, or a new"
                                 " directory (default %s)" % DEFAULT_ROOT)
        parser.add_argument("--list", action="store_true",
                            help="say what is in the file and install nothing")
        parser.add_argument("--framework-only", action="store_true", help=argparse.SUPPRESS)
        args, rest = parser.parse_known_args(argv)
        if args.list:
            print(json.dumps(manifest, indent=2, sort_keys=True))
            return 0
        root = Path(os.path.abspath(os.path.expanduser(args.root)))
        check(archive, manifest)
        if not root.exists() or not any(root.iterdir()):
            if root.exists():
                root.rmdir()
            lay_down(archive, manifest, root)
        elif untouched(root):
            try:
                refresh(archive, manifest, root)       # a standby's, or one that did not finish
            except SystemExit:
                if args.framework_only or importer(root) is None:
                    raise
                print("  %s stays as it is" % root)     # an import can still go in: it checks
        elif args.framework_only:
            print("  %s is in use: upgrade it there (cousin-upgrade)" % root)
        if args.framework_only:
            return 0
    command = importer(root)
    if command is None:
        fail("%s has no cousin-import: not a framework install, or one older than this file"
             " (it needs 4.29.0 or newer)" % root)
    argv = [str(command), str(me), "--root", str(root)] + rest
    sys.stdout.flush()
    os.execv(argv[0], argv)


if __name__ == "__main__":
    sys.exit(main())
