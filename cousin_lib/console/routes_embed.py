"""Console routes for an embedded cousin's app (docs/reference/runners.md,
"The embedded kind"): who holds the cousin, the key an app opens it with,
and the program that runs one.

The key is a hive token of scope `embed` (hive.EMBED_SCOPE), so an app
needs the console to be the queen (config/hive.toml). It is answered once,
when it is made, and by no other route."""
from __future__ import annotations

from pathlib import Path

from cousin_lib import hive as hive_lib
from cousin_lib.console import hive, router
from cousin_lib.console._common import cousin_home
from cousin_lib.console.sse import Stream

PROGRAM = "cousin_embed.py"


def _err(status, message):
    from cousin_lib.console.app import HttpError
    return HttpError(status, message)


def _home(req, slug):
    from cousin_lib.runner import embed_door
    home = cousin_home(req.server, slug)
    if not embed_door.is_embedded(home):
        raise _err(409, "%s is not an embedded cousin ([agent] runner)" % slug)
    return home


def _queen(server):
    cfg = hive.settings(server)
    if cfg is None:
        raise _err(409, "the hive is off: apps reach a cousin through it (config/hive.toml)")
    return cfg["public_url"]


def register():
    @router.route("GET", "/api/cousins/{slug}/embed")
    def state(req, slug):
        from cousin_lib.runner import embed_door
        home = _home(req, slug)
        cfg = hive.settings(req.server)
        status, app = embed_door.ask(home, embed_door.STATUS, timeout=5.0)
        return 200, {"hive": cfg is not None, "queen": cfg["public_url"] if cfg else None,
                     "key": hive.store(req.server).embed_key(slug) if cfg else False,
                     "app": app if status == 200 else None}

    @router.route("POST", "/api/cousins/{slug}/embed/key")
    def make_key(req, slug):
        _home(req, slug)
        queen, store = _queen(req.server), hive.store(req.server)
        if store.embed_key(slug):
            if req.body.get("replace") is not True:
                raise _err(409, "%s already has a key; send replace to end it and make another"
                           % slug)
            store.drop_embed_key(slug)
        try:
            key = store.mint_token(slug, scope=(hive_lib.EMBED_SCOPE,))
        except ValueError as err:
            raise _err(409, str(err))
        return 201, {"ok": True, "slug": slug, "key": key, "queen": queen,
                     "command": "python3 %s --queen %s --token-file cousin.token --app my-app"
                                % (PROGRAM, queen)}

    @router.route("DELETE", "/api/cousins/{slug}/embed/key")
    def drop_key(req, slug):
        _home(req, slug)
        _queen(req.server)
        if not hive.store(req.server).drop_embed_key(slug):
            raise _err(404, "%s has no key" % slug)
        return 200, {"ok": True, "slug": slug}

    @router.route("GET", "/api/embed/client")
    def program(req):
        # the console's own release's, so both ends speak one protocol
        folders = (Path(hive_lib.__file__).resolve().parents[1], req.server.root)
        found = [p for p in (f / "templates" / "embed" / PROGRAM for f in folders) if p.is_file()]
        if not found:
            raise _err(404, "%s is not in this install" % PROGRAM)
        data = found[0].read_bytes()
        stream = Stream(iter([data]), headers=[
            ("Content-Length", str(len(data))),
            ("Content-Disposition", 'attachment; filename="%s"' % PROGRAM),
            ("X-Content-Type-Options", "nosniff"), ("Cache-Control", "no-store")])
        stream.content_type = "text/x-python; charset=utf-8"
        return 200, stream


register()
