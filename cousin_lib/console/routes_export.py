"""Console routes for moving a cousin: write its file, look into one, take
one in (docs/operations.md, "Move a cousin").

What each calls, never re-implements: export_home.export, whose file goes
to a directory checked as a backup's is (routes_system.check_backup_dest),
and import_home.import_file, which leaves the cousin held; `start` asks
the supervisor for it as the start button does. Both run as long
operations (kinds "export" and "import"), and the first also as a row in
the jobs store. A passphrase lives in the request and the operation's
thread only: never in an op's params, a stage, a job or an error."""
from __future__ import annotations

import os

from cousin_lib import bundle
from cousin_lib.console import router
from cousin_lib.console._common import cousin_home
from cousin_lib.spawn import _SLUG_RE as SLUG


def _err(status, message):
    from cousin_lib.console.app import HttpError
    return HttpError(status, message)


def _passphrase(body):
    value = body.get("passphrase")
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise _err(400, "the passphrase must be text")
    return value


def _paths(body, name):
    value = body.get(name) or []
    if not isinstance(value, list) or len(value) > 100 or \
            not all(isinstance(v, str) and v.strip() for v in value):
        raise _err(400, "%s must be a list of paths in the home" % name)
    return [v.strip() for v in value]


def _export_work(root, home, slug, dest, include, exclude, passphrase):
    def work(op):
        from cousin_lib import export_home, jobs
        from cousin_lib.console.longop import OpError
        with jobs.track_job("export", "export %s" % slug, description="into %s" % dest,
                            spawned_by=slug) as job:
            last = []

            def say(line):
                if last:
                    op.stage(last.pop(), "done")
                name = line.split(":")[0]
                last.append(name)
                op.stage(name, "running", line.partition(": ")[2] or None)
            try:
                result = export_home.export(home, root, dest, include=include, exclude=exclude,
                                            passphrase=passphrase, say=say)
            except bundle.BundleError as err:
                raise OpError(str(err))
            for name in last:
                op.stage(name, "done", result["path"])
            job.summary = result["path"]
        from cousin_lib.export_home import _skills, report
        return {"ok": True, "path": result["path"], "bytes": result["bytes"],
                "report": report(result["manifest"], _skills(root, slug))}
    return work


def _look(path):
    """What a file says about itself, for the page: no hash is checked yet."""
    import json
    import zipfile
    if not isinstance(path, str) or not os.path.isabs(path) or "\x00" in path:
        raise _err(400, "the file must be an absolute path on this machine")
    if not os.path.isfile(path):
        raise _err(404, "no file %s" % path)
    try:
        with zipfile.ZipFile(path) as zf:
            manifest = json.loads(zf.read(bundle.MANIFEST))
        if not SLUG.match(manifest["slug"]):
            raise ValueError("slug")
        return {"slug": manifest["slug"], "name": manifest["name"],
                "created_at": manifest["created_at"], "host": manifest["source"]["host"],
                "version": manifest["framework"]["version"],
                "secrets": bool(manifest["secrets"]["carried"]),
                "missing_secrets": [] if manifest["secrets"]["carried"]
                else list(manifest["secrets"]["names"]),
                "bytes": os.path.getsize(path)}
    except (OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile):
        raise _err(400, "%s is not an exported cousin" % path)


def _import_work(root, path, passphrase, start):
    def work(op):
        from cousin_lib import accounts, import_home
        from cousin_lib.config import MissingConfigError
        from cousin_lib.console.longop import OpError
        op.stage("import", "running")
        try:
            result = import_home.import_file(path, root, passphrase=passphrase)
        except (bundle.BundleError, MissingConfigError, accounts.AccountsError) as err:
            raise OpError(str(err))
        op.stage("import", "done", result["home"])
        state = "held"
        if start:
            op.stage("start", "running")
            state = import_home._start(result, root)
            op.stage("start", "failed" if state.startswith("NOT") else "done", state)
        return {"ok": True, "slug": result["slug"], "home": result["home"], "state": state,
                "notes": result["notes"], "skills": result["skills"]}
    return work


def register():
    from cousin_lib.console import longop

    @router.route("POST", "/api/cousins/{slug}/export")
    def export_cousin(req, slug):
        from cousin_lib.console.routes_system import check_backup_dest
        home = cousin_home(req.server, slug)
        passphrase = _passphrase(req.body)
        include, exclude = _paths(req.body, "include"), _paths(req.body, "exclude")
        try:
            dest = check_backup_dest(req.server.root, req.body.get("dest"))
            if passphrase is not None:
                bundle.check_passphrase(passphrase)
        except (ValueError, bundle.BundleError) as err:
            raise _err(400, str(err))
        return longop.start_response(
            req.server, slug, "export",
            _export_work(req.server.root, home, slug, dest, include, exclude, passphrase),
            params={"dest": dest, "secrets": passphrase is not None})

    @router.route("POST", "/api/system/import/look")
    def look(req):
        out = _look(req.body.get("file"))
        out["exists"] = (req.server.root / "cousins" / out["slug"]).exists()
        return 200, dict(out, ok=True)

    @router.route("POST", "/api/system/import")
    def import_cousin(req):
        about, start = _look(req.body.get("file")), req.body.get("start", False)
        if not isinstance(start, bool):
            raise _err(400, "start must be true or false")
        if (req.server.root / "cousins" / about["slug"]).exists():
            raise _err(409, "this install already has a cousin %r" % about["slug"])
        return longop.start_response(
            req.server, about["slug"], "import",
            _import_work(req.server.root, req.body["file"], _passphrase(req.body), start),
            params={"file": req.body["file"], "start": start})

    @router.route("GET", "/api/system/import/{slug}/op")
    def import_op(req, slug):
        op = longop.status(req.server, slug)
        return 200, {"ok": True, "op": op if op and op["kind"] == "import" else None}


register()
