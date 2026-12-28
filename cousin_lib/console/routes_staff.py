"""The staff register's routes over cousin_lib.staff (docs/staff.md;
docs/reference/console-api.md for the shapes): teams, grades, medals.

Who may write: a team and who is on it is a way to group the sidebar, so
those routes are as open as the rest of the console. A grade, a medal and
everything about one is the operator's word, so those want a logged-in
user, also on a console with no users configured: anything on the machine
could answer for "nobody" there, a cousin included.

Every write emits a staff-change event."""
from __future__ import annotations

import base64
import binascii

from cousin_lib import staff
from cousin_lib.console import router
from cousin_lib.console.app import HttpError
from cousin_lib.console.routes_prefs import validate_sidebar
from cousin_lib.console.static import RawResponse

# base64 is a third larger than the picture, plus the JSON around it
BODY_MAX_BYTES = staff.PICTURE_MAX_BYTES * 4 // 3 + 4096


def _person(req):
    if req.user is None:
        raise HttpError(403, "a logged-in console user is required for grades and medals: add"
                             " one with `cousin-console adduser <name>`, then log in")
    return req.user


def _call(req, fn, *args, **kw):
    """fn(..., root) with a refusal as its HTTP answer."""
    try:
        return fn(*args, root=req.server.root, **kw)
    except staff.NotFound as err:
        raise HttpError(404, str(err))
    except staff.StaffError as err:
        raise HttpError(400, str(err))


def _done(req, op, **more):
    req.server.emit("staff-change", {"op": op})
    return 200, dict({"ok": True}, **more)


def _number(raw):
    if not (raw.isascii() and raw.isdigit() and len(raw) < 10):
        raise HttpError(404, "nothing is numbered %r" % raw)
    return int(raw)


def register():
    @router.route("GET", "/api/staff")
    def read(req):
        return 200, dict(_call(req, staff.register), signs=list(staff.SIGNS),
                         writable=bool(req.user))

    @router.route("POST", "/api/staff/people/{slug}")
    def person(req, slug):
        changes = dict(req.body)
        if set(changes) - {"team", "lead"}:
            _person(req)
        _call(req, staff.set_person, slug, changes)
        return _done(req, "person")

    @router.route("POST", "/api/staff/catalog/{kind}")
    def add(req, kind):
        if kind != "team":
            _person(req)
        return _done(req, "add", id=_call(req, staff.save_entry, kind, dict(req.body)))

    @router.route("POST", "/api/staff/catalog/{kind}/{ident}")
    def change(req, kind, ident):
        if kind != "team":
            _person(req)
        _call(req, staff.save_entry, kind, dict(req.body), ident)
        return _done(req, "change", id=ident)

    @router.route("DELETE", "/api/staff/catalog/{kind}/{ident}")
    def remove(req, kind, ident):
        if kind != "team":
            _person(req)
        _call(req, staff.delete_entry, kind, ident)
        return _done(req, "remove")

    @router.route("POST", "/api/staff/order/{kind}")
    def order(req, kind):
        if kind != "team":
            _person(req)
        _call(req, staff.reorder, kind, req.body.get("ids"))
        return _done(req, "order")

    @router.route("POST", "/api/staff/adopt-groups")
    def adopt(req):
        sidebar = validate_sidebar(req.body.get("sidebar"))
        did = _call(req, staff.adopt_groups, sidebar["groups"], sidebar["assignments"])
        return _done(req, "adopt", adopted=did) if did else (200, {"ok": True, "adopted": False})

    @router.route("POST", "/api/staff/catalog/{kind}/{ident}/picture")
    def set_picture(req, kind, ident):
        _person(req)
        if len(req.raw_body) > BODY_MAX_BYTES:
            raise HttpError(413, "a picture is at most %d MB"
                                 % (staff.PICTURE_MAX_BYTES // 1024 ** 2))
        raw = req.body.get("data")
        try:
            data = None if raw is None else base64.b64decode(raw, validate=True)
        except (TypeError, ValueError, binascii.Error):
            raise HttpError(400, "data must be the picture in base64, or null to remove it")
        return _done(req, "picture", picture=_call(req, staff.set_picture, kind, ident, data))

    @router.route("GET", "/api/staff/pictures/{name}")
    def get_picture(req, name):
        ctype, data = _call(req, staff.picture, name)
        return 200, RawResponse([("Content-Type", ctype), ("Content-Length", str(len(data))),
                                 ("Cache-Control", "private, max-age=31536000, immutable"),
                                 ("X-Content-Type-Options", "nosniff")], data)

    @router.route("POST", "/api/staff/awards")
    def award(req):
        user, body = _person(req), req.body
        nomination = body.get("nomination")
        if nomination is not None and (isinstance(nomination, bool) or not isinstance(nomination, int)
                                       or not 0 < nomination < 2 ** 63):
            raise HttpError(400, "nomination must be its number")
        row = _call(req, staff.award, body.get("cousin"), body.get("medal"),
                    body.get("motivation"), user, nomination)
        return _done(req, "award", award=row)

    @router.route("DELETE", "/api/staff/awards/{ident}")
    def take_back(req, ident):
        user = _person(req)
        _call(req, staff.take_back, _number(ident), user)
        return _done(req, "take-back")

    @router.route("POST", "/api/staff/nominations/{ident}/decline")
    def decline(req, ident):
        user = _person(req)
        _call(req, staff.decline, _number(ident), user)
        return _done(req, "decline")


register()
