"""The program inside an exported cousin's file (cousin_lib/export_home.py).

It is copied into the file as `__main__.py`, so `python3 <file>` runs it:
stdlib only, and nothing here may import cousin_lib, which the target
machine does not have yet. It lays the framework down when the root has
none, then hands the whole file to that install's own `cousin-import`,
which does the rest (cousin_lib/import_home.py).
"""
import sys

if sys.version_info < (3, 11):
    sys.exit("this file needs python 3.11 or newer; this is %d.%d" % sys.version_info[:2])

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

DEFAULT_ROOT = "~/cousins-framework"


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
        os.rename(tree, root)
    try:
        environment(root)
    except SystemExit:
        shutil.rmtree(root, ignore_errors=True)
        raise


def environment(root):
    venv, target = root / ".venv", "%s[mcp,sdk]" % root
    uv = shutil.which("uv")
    if uv:
        run([uv, "venv", "-q", "--python", sys.executable, venv], "environment (uv)")
        run([uv, "pip", "install", "-q", "--python", venv / "bin" / "python", "-e", target],
            "packages")
    else:
        run([sys.executable, "-m", "venv", venv], "environment")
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
        args, rest = parser.parse_known_args(argv)
        if args.list:
            print(json.dumps(manifest, indent=2, sort_keys=True))
            return 0
        root = Path(os.path.abspath(os.path.expanduser(args.root)))
        fresh = not root.exists() or not any(root.iterdir())
        if fresh:
            if root.exists():
                root.rmdir()
            lay_down(archive, manifest, root)
    command = importer(root)
    if command is None:
        fail("%s has no cousin-import: not a framework install, or one older than this file"
             " (it needs 4.29.0 or newer)" % root)
    argv = [str(command), str(me), "--root", str(root)] + (["--fresh"] if fresh else []) + rest
    sys.stdout.flush()
    os.execv(argv[0], argv)


if __name__ == "__main__":
    sys.exit(main())
