"""Decision register routes over cousin_lib.decisions (docs/decisions.md;
docs/reference/console-api.md for the shapes): the list (filtered,
searched and paged by its query), the operator's answer, and a manual
retry of what answers still owe. Withdrawing is the asking cousin's act,
so it has no route here. The list only reads: the console's event poller
retries what is owed (decisions.redeliver), one pass at a time. An answer
and a retry emit a decisions-refresh event.

Approvals (docs/decisions.md, "Approvals") are decisions too, answered by
the same route (with `pattern` for `remember`); the standing approvals
they leave and the audit log are listed by GET /api/approvals, and one is
revoked by POST /api/approvals/standing/{id}/revoke. An approval is
answered only under a logged-in user: in an install with no console users
the answer route refuses it (an approval lets a tool call run)."""
from __future__ import annotations

from cousin_lib import approvals, decisions
from cousin_lib.console import router
from cousin_lib.console.app import HttpError


def _id(raw):
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise HttpError(404, "decision #%s not found" % raw)


def _text(body, key):
    value = body.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise HttpError(400, "%s must be a string" % key)
    return value


def _number(req, key, least):
    """A whole number of the query, or None when it is absent."""
    raw = req.query.get(key)
    if not raw:
        return None
    # nine digits are plenty, and int() itself refuses a few thousand
    if not (raw.isascii() and raw.isdigit() and len(raw) < 10) or int(raw) < least:
        raise HttpError(400, "%s must be a whole number, %d or more" % (key, least))
    return int(raw)


def register():
    @router.route("GET", "/api/decisions")
    def list_decisions(req):
        status = req.query.get("status") or None
        if status not in (None,) + decisions.STATUSES:
            raise HttpError(400, "status must be one of %s" % "|".join(decisions.STATUSES))
        limit, offset = _number(req, "limit", 1), _number(req, "offset", 0)
        root = req.server.root
        # approvals are answered only under a logged-in user
        answerable = bool(req.user)
        if not decisions.db_path(root).is_file():
            # a read creates no store
            return 200, {"decisions": [], "total": 0, "open": 0, "owed": 0,
                         "approvals_answerable": answerable}
        rows = decisions.list_decisions(cousin=req.query.get("cousin") or None, status=status,
                                        match=req.query.get("q"), root=root)
        if req.query.get("owed") == "1":
            rows = [r for r in rows if decisions.owes(r)]
        first = offset or 0
        page = rows[first:] if limit is None else rows[first:first + limit]
        return 200, dict(decisions.counts(root), decisions=page, total=len(rows),
                         approvals_answerable=answerable)

    @router.route("POST", "/api/decisions/redeliver")
    def redeliver(req):
        root = req.server.root
        # the manual retry: what was marked undeliverable is tried again too
        tried = (decisions.redeliver(retry_gone=True, root=root)
                 if decisions.db_path(root).is_file() else [])
        req.server.emit("decisions-refresh", {"op": "redeliver"})
        return 200, {"ok": True, "tried": tried}

    @router.route("POST", "/api/decisions/{decision_id}/answer")
    def answer(req, decision_id):
        ident = _id(decision_id)
        body = req.body if isinstance(req.body, dict) else {}
        option, text = _text(body, "option"), _text(body, "answer")
        pattern = _text(body, "pattern")
        try:
            # an approval needs a logged-in user (decisions.APPROVAL_AUTH_REFUSAL):
            # with no console users, req.user is None and nobody is authenticated
            row = decisions.answer(ident, answer=text, option=option,
                                   user=req.user or "operator", via="the console",
                                   pattern=pattern, authenticated=bool(req.user),
                                   root=req.server.root)
        except decisions.DecisionNotFound as err:
            raise HttpError(404, str(err))
        except decisions.DecisionError as err:
            raise HttpError(400, str(err))
        req.server.emit("decisions-refresh", {"id": ident, "op": "answer"})
        return 200, {"ok": True, "decision": row}

    @router.route("GET", "/api/approvals")
    def list_approvals(req):
        root = req.server.root
        try:
            limit = max(1, min(500, int(req.query.get("limit") or 100)))
        except ValueError:
            raise HttpError(400, "limit must be a number")
        cousin = req.query.get("cousin") or None
        return 200, {"standing": approvals.list_standing(root, cousin=cousin),
                     "audit": approvals.read_audit(root, cousin=cousin, limit=limit)}

    @router.route("POST", "/api/approvals/standing/{standing_id}/revoke")
    def revoke(req, standing_id):
        try:
            ident = int(standing_id)
        except (TypeError, ValueError):
            raise HttpError(404, "standing approval #%s not found" % standing_id)
        if not decisions.db_path(req.server.root).is_file():
            raise HttpError(404, "standing approval #%d not found" % ident)
        try:
            row = approvals.revoke(req.server.root, ident, by=req.user or "operator")
        except approvals.StandingNotFound:
            raise HttpError(404, "standing approval #%d not found" % ident)
        req.server.emit("decisions-refresh", {"op": "revoke", "standing": ident})
        return 200, {"ok": True, "standing": row}


register()
