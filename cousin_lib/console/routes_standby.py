"""Console routes for standbys (docs/operations.md, "A standby"): the
cousins here that have one on another machine, and the mirrors other
machines keep here.

What each calls, never re-implements: standby.setup, sync, handover and
off for the first; for the second the program that keeps the mirrors
(~/cousins-standby/standby.py), run as a person would run it. A sync, a
handover and a promote are long operations."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from cousin_lib import standby
from cousin_lib.console import router
from cousin_lib.console._common import cousin_home


def _err(status, message):
    from cousin_lib.console.app import HttpError
    return HttpError(status, message)


def folder():
    return Path.home() / "cousins-standby"


def _table(body):
    return {key: body[key] for key in ("target", *standby.DEFAULTS) if body.get(key) is not None}


def _has_one(home):
    try:
        conf = standby.settings(home)
    except standby.StandbyError as err:
        raise _err(409, str(err))
    if conf is None:
        raise _err(409, "%s has no standby" % home.name)


def _work(what, stage):
    """A long operation around one standby call: a StandbyError is its
    error, in its own words."""
    def work(op):
        from cousin_lib.console.longop import OpError
        op.stage(stage, "running")
        try:
            result = what()
        except (standby.StandbyError, OSError) as err:
            raise OpError(str(err))
        op.stage(stage, "done", result.get("warning"))
        return result
    return work


def _handover(home, root):
    def work(op):
        from cousin_lib.console.longop import OpError
        last = []

        def say(line):
            if last:
                op.stage(last.pop(), "done")
            last.append(line)
            op.stage(line, "running")
        try:
            said = standby.handover(home, root, say=say)
        except (standby.StandbyError, OSError) as err:
            raise OpError(str(err))
        warning = standby.not_started(said)
        for name in last:
            op.stage(name, "done", warning)
        return {"ok": True, "said": said, "warning": warning}
    return work


def mirrors():
    program = folder() / standby.PROGRAM
    if not program.is_file():
        return []
    done = subprocess.run([sys.executable, str(program), "list", "--json"], capture_output=True,
                          text=True, timeout=60, check=False)
    if done.returncode:
        raise _err(500, done.stderr.strip()[-300:] or "standby.py failed")
    return json.loads(done.stdout)


def _promote(slug, root, force):
    def work(op):
        from cousin_lib.console.longop import OpError
        op.stage("promote", "running")
        argv = [sys.executable, str(folder() / standby.PROGRAM), "promote", slug, "--root", str(root)]
        try:
            done = subprocess.run(argv + (["--force"] if force else []), capture_output=True,
                                  text=True, timeout=standby.PREPARE_S, check=False)
        except subprocess.TimeoutExpired:
            raise OpError("not finished after %d minutes; it goes on, and the list says when it is"
                          " done" % (standby.PREPARE_S // 60))
        if done.returncode:
            said = done.stderr.strip().splitlines()
            raise OpError(said[-1] if said else "exit %d" % done.returncode)
        warning = standby.not_started(done.stdout)
        op.stage("promote", "done", warning)
        return {"ok": True, "said": done.stdout.strip().splitlines(), "warning": warning}
    return work


def register():
    from cousin_lib.console import longop

    @router.route("GET", "/api/cousins/{slug}/standby")
    def get_standby(req, slug):
        home, conf, error = cousin_home(req.server, slug), None, None
        try:
            conf = standby.settings(home)
        except standby.StandbyError as err:
            error = str(err)
        return 200, {"ok": True, "settings": conf, "error": error, "status": standby.status(home)}

    @router.route("POST", "/api/cousins/{slug}/standby")
    def set_standby(req, slug):
        home, table = cousin_home(req.server, slug), _table(req.body)
        replace = req.body.get("replace", False)
        if not isinstance(replace, bool):
            raise _err(400, "replace must be true or false")
        try:
            standby.check(table)
        except standby.StandbyError as err:
            raise _err(400, str(err))
        return longop.start_response(
            req.server, slug, "standby",
            _work(lambda: standby.setup(home, req.server.root, table, replace=replace), "first sync"),
            params={"target": table["target"]})

    @router.route("POST", "/api/cousins/{slug}/standby/sync")
    def sync_now(req, slug):
        home = cousin_home(req.server, slug)
        _has_one(home)
        return longop.start_response(req.server, slug, "standby",
                                     _work(lambda: standby.sync(home, req.server.root), "sync"))

    @router.route("POST", "/api/cousins/{slug}/standby/handover")
    def hand_over(req, slug):
        home = cousin_home(req.server, slug)
        _has_one(home)
        if req.body.get("confirm") != slug:
            raise _err(400, "type the cousin's slug to confirm: it stops here and starts there")
        return longop.start_response(req.server, slug, "handover",
                                     _handover(home, req.server.root))

    @router.route("POST", "/api/cousins/{slug}/standby/off")
    def turn_off(req, slug):
        home = cousin_home(req.server, slug)
        _has_one(home)
        return 200, {"ok": True, "mirror": standby.off(home)}

    @router.route("GET", "/api/system/standbys")
    def list_mirrors(req):
        return 200, {"ok": True, "folder": str(folder()), "mirrors": mirrors()}

    @router.route("POST", "/api/system/standbys/{slug}/promote")
    def promote(req, slug):
        from cousin_lib import supervisor
        force = req.body.get("force", False)
        if not isinstance(force, bool):
            raise _err(400, "force must be true or false")
        if slug not in [row["slug"] for row in mirrors()]:
            raise _err(404, "no mirror of %s in %s" % (slug, folder()))
        home = req.server.root / "cousins" / slug
        if home.exists() and not supervisor.is_held(home):
            raise _err(409, "this install has a cousin %r that is not stopped" % slug)
        return longop.start_response(req.server, slug, "promote",
                                     _promote(slug, req.server.root, force), params={"force": force})

    @router.route("GET", "/api/system/standbys/{slug}/op")
    def promote_op(req, slug):
        op = longop.status(req.server, slug)
        return 200, {"ok": True, "op": op if op and op["kind"] == "promote" else None}


register()
