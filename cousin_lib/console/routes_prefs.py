"""Per-user console preferences (docs/reference/console-api.md,
"Preferences"). Three today: the sidebar groups, {groups, assignments},
the chat read marks routes_unread keeps under `chat_read`, and the
languages this user speaks in a voice message, `speech_languages`. They
live on the server, one file per console user under data/console-prefs/
(console_prefs.py), and every browser that user logs in from reads the
same.

Open mode (no users file) stores under one shared name."""
from __future__ import annotations

import json
import os
import tempfile
import threading

from cousin_lib import console_prefs, transcribe
from cousin_lib.console import router
from cousin_lib.console.app import HttpError

MAX_BYTES = 64 * 1024
# One console process writes these files; the lock keeps two writers of
# one user's file (a sidebar save, a read mark) from dropping a change.
_LOCK = threading.Lock()


def _path(server, user):
    try:
        return console_prefs.path(server.root, user)
    except ValueError as err:
        raise HttpError(400, str(err))


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read(server, user):
    """This user's preferences, {} before the first save."""
    return console_prefs.read_file(_path(server, user))


def update(server, user, fn):
    """fn(prefs) on this user's preferences, under the lock; the file is
    written only when fn changed them. Returns what fn returns."""
    path = _path(server, user)
    with _LOCK:
        prefs = console_prefs.read_file(path)
        before = json.dumps(prefs, sort_keys=True)
        result = fn(prefs)
        if json.dumps(prefs, sort_keys=True) != before:
            _write(path, prefs)
    return result


def validate_sidebar(value):
    """{groups: [{id, name, collapsed}], assignments: {slug: group id}};
    at least one group, unique ids. Returns the normalised value."""
    if not isinstance(value, dict):
        raise HttpError(400, "sidebar must be an object")
    groups, assignments = value.get("groups"), value.get("assignments", {})
    if not isinstance(groups, list) or not groups:
        raise HttpError(400, "sidebar.groups must be a non-empty list")
    out, seen = [], set()
    for g in groups:
        if not isinstance(g, dict) or not isinstance(g.get("id"), str) \
                or not g["id"] or not isinstance(g.get("name"), str):
            raise HttpError(400, "each group needs a string id and name")
        if g["id"] in seen:
            raise HttpError(400, "duplicate group id %r" % g["id"])
        seen.add(g["id"])
        out.append({"id": g["id"], "name": g["name"],
                    "collapsed": bool(g.get("collapsed", False))})
    if not isinstance(assignments, dict) or not all(
            isinstance(k, str) and isinstance(v, str)
            for k, v in assignments.items()):
        raise HttpError(400, "sidebar.assignments must map slug to group id")
    return {"groups": out, "assignments": dict(assignments)}


def register():
    @router.route("GET", "/api/prefs/sidebar")
    def get_sidebar(req):
        return 200, {"sidebar": read(req.server, req.user).get("sidebar")}

    @router.route("POST", "/api/prefs/sidebar")
    def set_sidebar(req):
        if len(req.raw_body) > MAX_BYTES:
            raise HttpError(413, "sidebar preferences over %d bytes"
                            % MAX_BYTES)
        sidebar = validate_sidebar(req.json().get("sidebar"))
        def put(prefs):
            prefs["sidebar"] = sidebar
        update(req.server, req.user, put)
        return 200, {"ok": True, "sidebar": sidebar}

    @router.route("GET", "/api/prefs/speech")
    def get_speech(req):
        prefs = read(req.server, req.user)
        return 200, {"languages": transcribe.languages_in(prefs)}

    @router.route("POST", "/api/prefs/speech")
    def set_speech(req):
        try:
            languages = transcribe.check_languages(req.json().get("languages"))
        except ValueError as err:
            raise HttpError(400, str(err))
        def put(prefs):
            if languages:
                prefs[transcribe.PREF] = languages
            else:
                prefs.pop(transcribe.PREF, None)
        update(req.server, req.user, put)
        return 200, {"ok": True, "languages": languages}


register()
