"""Chat routes (docs/reference/console-api.md, "Chat").

Every route names the cousin. A runner cousin (cousin.toml `[agent]
runner`, its home on this machine) is answered by the console itself,
over the cousin's `chat.db`, through server/chat_api.py: a send
delivers through `delivery.deliver` (the cousin's inbox) and a reaction
tells the cousin the same way. Any other cousin is forwarded upstream,
by the `host`/`port` resolved from the registry on that call, to the
routes in docs/reference/chat-api.md: that is a hive node's own chat
server. No cousin on this machine runs a chat server of its own
(2.0.0), so a local cousin with no runner kind has no upstream to
answer. The console stores no message: the only files
it touches under a cousin home are the inbox and the generated-media
folders (`chat/images`, `chat/audio`, `chat/video`), served read-only,
and the attachment annotation on history rows is one directory listing
per request plus a check of each row's attachment_path, a projection
and not a store.

Error mapping: `400 {"error": "bad slug"}` before any lookup, `404`
unknown cousin, `502 {"ok": false, "error": ...}` when the server is
unreachable, has no port, or answers non-JSON; any JSON answer from the
server passes through with its status (an upstream `400` keeps its
body).

The request object the handlers read is the server's: `req.root` (the
framework root, a path or a FrameworkConfig; absent means
`FRAMEWORK_ROOT`), `req.query` (a mapping of the first value per query
parameter) and `req.body` (the parsed JSON object; the server has
already turned malformed JSON into its 400).
"""
from __future__ import annotations

import email.utils
import json
import pathlib
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request

from cousin_lib import keyed_http, transcribe
from cousin_lib.config import FrameworkConfig
from cousin_lib.console import router
from cousin_lib.server import chat_api
from cousin_lib.console.sse import Stream
from cousin_lib.console.static import RawResponse  # noqa: F401 - re-exported

SLUG_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
_INBOX_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
# An inbound message's files (chat_api.INBOUND_NAME): its pictures,
# <id>.<ext> and <id>.<n>.<ext>, and its voice message, <id>.voice.<ext>.
_INBOX_NAME_RE = re.compile(r"^(\d+)(?:\.([2-9]|[1-9]\d+))?\.(png|jpg|jpeg|gif|webp)$")
_VOICE_NAME_RE = re.compile(r"^(\d+)\.voice\.(webm|ogg|m4a|mp3|wav)$")
# Generated media lands under <home>/chat/<folder>/ (docs/media.md,
# "Storage"); the row's attachment_path names the file. Each folder
# holds one display kind, and only these suffixes are served from it.
_MEDIA_FOLDERS = {"images": "image", "audio": "audio", "video": "video"}
_MEDIA_TYPES = {
    "image": dict(_INBOX_TYPES),
    "audio": {".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".oga": "audio/ogg",
              ".opus": "audio/ogg", ".wav": "audio/wav", ".m4a": "audio/mp4",
              ".webm": "audio/webm"},
    "video": {".mp4": "video/mp4", ".webm": "video/webm",
              ".mov": "video/quicktime", ".m4v": "video/mp4"},
}
# The stored kind vocabulary ('image' | 'voice' | 'video') mapped to
# the display one the view renders by.
_DISPLAY_KIND = {"image": "image", "voice": "audio", "audio": "audio",
                 "video": "video"}
_MEDIA_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,200}$")
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_READ_TIMEOUT = 5.0
_SEND_TIMEOUT = 15.0   # an image can be megabytes
# A voice message is transcribed inside the send: past the transcribe
# provider's default timeout (300 s), with room.
_SEND_AUDIO_TIMEOUT = 330.0


class RouteError(Exception):
    """A refused request: carries the (status, body) pair to return."""

    def __init__(self, status, body):
        super().__init__(status, body)
        self.status, self.body = status, body


def framework(req):
    root = getattr(req, "root", None)
    if isinstance(root, FrameworkConfig):
        return root
    return FrameworkConfig.resolve(str(root) if root else None)


def find_cousin(req, slug):
    """The cousin's CousinConfig, or a RouteError (400 bad slug, 404
    unknown)."""
    if not slug or not SLUG_RE.match(slug):
        raise RouteError(400, {"ok": False, "error": "bad slug"})
    for cousin in framework(req).list_cousins():
        if cousin.slug == slug:
            return cousin
    # A remote node the console's queen knows (hive on): its chat
    # server is where it last checked in from.
    from cousin_lib.console import hive as console_hive
    remote, refusal = console_hive.find_remote(
        getattr(req, "server", None), slug)
    if remote is not None:
        return remote
    if refusal is not None:
        raise RouteError(refusal[0], {"ok": False, "error": refusal[1]})
    raise RouteError(404, {"ok": False, "error": "unknown cousin"})


def _upstream(cousin, path, *, query=None, body=None, timeout=_READ_TIMEOUT):
    """(status, json) from the cousin's server. Anything that is not a
    JSON answer from a reachable server is a 502 here."""
    if not cousin.chat_port:
        raise RouteError(502, {"ok": False,
                               "error": "cousin has no chat port configured"})
    host = cousin.chat_host or "127.0.0.1"
    url = "http://%s:%d%s" % (host, cousin.chat_port, path)
    if query:
        url += "?" + urllib.parse.urlencode(
            {k: v for k, v in query.items() if v is not None})
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    token = getattr(cousin, "auth_token", None)
    if token:
        # A remote node answers a non-loopback caller only with its
        # own hive token; the console, as its queen, holds it.
        headers["Authorization"] = "Bearer %s" % token
    request = urllib.request.Request(
        url, data=data, method="POST" if data is not None else "GET",
        headers=headers)
    try:
        with keyed_http.urlopen(request, timeout=timeout) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as err:
        status, raw = err.code, err.read()
    except (urllib.error.URLError, OSError) as err:
        raise RouteError(502, {"ok": False,
                               "error": "chat server unreachable: %s"
                                        % getattr(err, "reason", err)})
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise RouteError(502, {"ok": False,
                               "error": "chat server answered non-JSON"})
    return status, parsed


SEND_RETRY_WAITS_S = (1.0, 2.0)


def retried_send(send, *, unreachable, sleep=time.sleep):
    """A send to a remote node, tried again after 1 s and 2 s when it got
    no answer (`unreachable(err)` says which exceptions those are) or a
    5xx. The caller puts one `msg_id` in the body for all the tries: the
    node keeps one row per msg_id, so a try that did land is answered as
    a duplicate, never stored twice. Returns send()'s (status, body), or
    raises the last no-answer error."""
    waits = list(SEND_RETRY_WAITS_S)
    while True:
        try:
            status, body = send()
        except Exception as err:  # noqa: BLE001 - re-raised unless retried
            if not unreachable(err) or not waits:
                raise
        else:
            if status < 500 or not waits:
                return status, body
        sleep(waits.pop(0))


def serves_locally(cousin):
    """True for a runner cousin whose home is on this machine: the console
    answers its chat routes over chat.db instead of proxying (a remote
    node has no home here and is always proxied)."""
    home = getattr(cousin, "home", None)
    if home is None:
        return False
    from cousin_lib import delivery
    return isinstance(delivery.backend_for(home), delivery.InboxBackend)


def _local(fn, *args, **kw):
    """(status, body) from a chat_api call: its 200, the 400 the chat
    server would have answered, or a 503 for a message its cousin's inbox
    did not take (nothing kept)."""
    try:
        return 200, fn(*args, **kw)
    except chat_api.TooLarge as err:
        return 413, {"error": str(err)}
    except chat_api.BadRequest as err:
        return 400, {"error": str(err)}
    except chat_api.NotDelivered as err:
        return 503, {"ok": False, "error": str(err), "stored": False}


def _require(mapping, *keys):
    missing = [k for k in keys if not mapping.get(k)]
    if missing:
        raise RouteError(400, {"ok": False,
                               "error": "%s required" % " and ".join(missing)})


def _inbox_files(cousin):
    """{message id: [(file name, display kind), ...]} for the cousin's
    inbox, one listing: each message's pictures in order, then its voice
    file."""
    inbox = cousin.home / "chat" / "inbound"
    found = {}
    try:
        for entry in inbox.iterdir():
            if _INBOX_NAME_RE.match(entry.name):
                kind = "image"
            elif _VOICE_NAME_RE.match(entry.name):
                kind = "audio"
            else:
                continue
            if entry.is_file():
                mid, place = chat_api.inbound_order(entry.name)
                found.setdefault(mid, []).append((place, entry.name, kind))
    except OSError:
        pass
    return {mid: [(name, kind) for _, name, kind in sorted(files)]
            for mid, files in found.items()}


def _media_file(cousin, stored):
    """(folder, name) for a row's attachment_path when it names a
    servable file directly inside one of the media folders, else None."""
    if not stored or not isinstance(stored, str):
        return None
    try:
        candidate = pathlib.Path(stored).resolve()
        chat = (cousin.home / "chat").resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    folder = candidate.parent.name
    kind = _MEDIA_FOLDERS.get(folder)
    if (kind is None or candidate.parent.parent != chat
            or not _MEDIA_NAME_RE.match(candidate.name)
            or candidate.suffix.lower() not in _MEDIA_TYPES[kind]
            or not candidate.is_file()):
        return None
    return folder, candidate.name


def _reading(cousin, user):
    """Which of `user`'s newest messages the cousin's model has, by message
    id (Inbox.reading); {} when its inbox does not answer: the history is
    not held back for it."""
    from cousin_lib.runner.inbox import Inbox
    try:
        return {str(k): v for k, v in Inbox(cousin.home).reading(user).items()}
    except (OSError, sqlite3.Error):
        return {}


def _annotate(cousin, messages):
    """Project each row's attachment as `{"url", "kind"}`: the inbox
    files named by the message id (its pictures, then its voice
    message), else the row's attachment_path when it sits in a media
    folder. `kind` is the display kind: image, video or audio (a stored
    'voice' is audio). A message with several inbox files gets them all
    as `attachments`, in order, and the first as `attachment`."""
    if getattr(cousin, "home", None) is None:
        return messages  # a remote node: no files on this machine
    files = _inbox_files(cousin)
    for msg in messages:
        names = files.get(msg.get("id"))
        if names:
            found = [{"url": "/api/chat/inbound/%s/%s" % (cousin.slug, name), "kind": kind}
                     for name, kind in names]
            msg["attachment"] = found[0]
            if len(found) > 1:
                msg["attachments"] = found
            continue
        found = _media_file(cousin, msg.get("attachment_path"))
        if found:
            folder, fname = found
            kind = (_DISPLAY_KIND.get(msg.get("attachment_kind") or "")
                    or _MEDIA_FOLDERS[folder])
            msg["attachment"] = {
                "url": "/api/chat/media/%s/%s/%s"
                       % (cousin.slug, folder, urllib.parse.quote(fname)),
                "kind": kind}
    return messages


def _byte_range(header, size):
    """(start, end) inclusive for a single `bytes=` range the file can
    satisfy, None for no usable header, or "unsatisfiable"."""
    if not header:
        return None
    m = _RANGE_RE.match(header.strip())
    if not m or (not m.group(1) and not m.group(2)):
        return None
    if m.group(1):
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else size - 1
    else:
        length = int(m.group(2))
        if length == 0:
            return "unsatisfiable"
        start, end = max(0, size - length), size - 1
    end = min(end, size - 1)
    if start >= size or start > end:
        return "unsatisfiable"
    return start, end


_CHUNK = 64 * 1024


def _file_chunks(path, start, length):
    """The file's bytes from `start`, `length` of them, 64 KiB at a time,
    so a 7 MB clip never sits whole in memory (#314)."""
    with open(path, "rb") as fh:
        fh.seek(start)
        while length > 0:
            block = fh.read(min(_CHUNK, length))
            if not block:
                return
            length -= len(block)
            yield block


def _not_modified(headers, etag, mtime):
    """The client's copy is current: If-None-Match names this ETag, or,
    without it, If-Modified-Since is at or after the file's mtime."""
    inm = headers.get("If-None-Match")
    if inm is not None:
        return inm.strip() == "*" or etag in [t.strip() for t in inm.split(",")]
    ims = headers.get("If-Modified-Since")
    if ims:
        try:
            return int(mtime) <= email.utils.parsedate_to_datetime(ims).timestamp()
        except (TypeError, ValueError, IndexError, OverflowError):
            return False
    return False


def _file_response(req, path, ctype, ranged):
    """Stream a media file with validators: an ETag and Last-Modified, a
    304 for a copy the client already has, and (ranged) one `bytes=`
    range, honouring If-Range."""
    st = path.stat()
    size = st.st_size
    etag = '"%x-%x"' % (size, st.st_mtime_ns)
    common = [("Cache-Control", "private, max-age=3600"),
              ("ETag", etag),
              ("Last-Modified", email.utils.formatdate(st.st_mtime, usegmt=True))]
    if ranged:
        common.append(("Accept-Ranges", "bytes"))
    headers = getattr(req, "headers", None) or {}
    if _not_modified(headers, etag, st.st_mtime):
        return 304, RawResponse(common, b"")
    wanted = _byte_range(headers.get("Range"), size) if ranged else None
    if_range = headers.get("If-Range")
    if wanted is not None and if_range and if_range.strip() != etag:
        wanted = None   # the client's partial copy is stale: send it whole
    if wanted == "unsatisfiable":
        return 416, RawResponse([
            ("Content-Range", "bytes */%d" % size),
            ("Content-Length", "0")], b"")
    if wanted is None:
        status, start, length, extra = 200, 0, size, []
    else:
        start, end = wanted
        status, length = 206, end - start + 1
        extra = [("Content-Range", "bytes %d-%d/%d" % (start, end, size))]
    stream = Stream(_file_chunks(path, start, length),
                    headers=common + extra + [("Content-Length", str(length))])
    stream.content_type = ctype
    return status, stream


def guarded(fn):
    """Turn a RouteError raised inside a handler into its (status, body)."""
    def wrapper(req, **kw):
        try:
            return fn(req, **kw)
        except RouteError as err:
            return err.status, err.body
    wrapper.__name__ = fn.__name__
    return wrapper


def register():
    @router.route("GET", "/api/messages")
    @guarded
    def messages(req):
        q = req.query
        _require(q, "cousin", "user")
        cousin = find_cousin(req, q.get("cousin"))
        query = {"user": q.get("user"), "since": q.get("since"),
                 "before": q.get("before"), "changed": q.get("changed"),
                 "limit": q.get("limit") or "200",
                 "archived": q.get("archived") or "0"}
        if serves_locally(cousin):
            status, body = _local(chat_api.history, cousin.home,
                                  {k: v for k, v in query.items() if v is not None})
        else:
            status, body = _upstream(cousin, "/api/history", query=query)
        if status == 200 and isinstance(body, dict):
            _annotate(cousin, body.get("messages") or [])
            body["cousin"] = cousin.slug
            if serves_locally(cousin):
                body["reading"] = _reading(cousin, q.get("user"))
        return status, body

    @router.route("GET", "/api/search")
    @guarded
    def search(req):
        q = req.query
        _require(q, "cousin")
        cousin = find_cousin(req, q.get("cousin"))
        query = {"q": q.get("q"), "user": q.get("user"),
                 "archived": q.get("archived") or "0"}
        if serves_locally(cousin):
            status, body = _local(chat_api.search, cousin.home,
                                  {k: v for k, v in query.items() if v is not None})
        else:
            status, body = _upstream(cousin, "/api/search", query=query)
        if status == 200 and isinstance(body, dict):
            _annotate(cousin, body.get("messages") or [])
            body["cousin"] = cousin.slug
        return status, body

    @router.route("POST", "/api/chat/send")
    @guarded
    def send(req):
        b = req.body
        _require(b, "cousin", "user")
        cousin = find_cousin(req, b.get("cousin"))
        forward = {"user": b.get("user"), "message": b.get("message")}
        for key in ("image", "images", "audio", "reply_to"):
            if b.get(key) is not None:
                forward[key] = b[key]
        if serves_locally(cousin):
            # who speaks is who is logged in, whatever thread they write on
            spoken = (transcribe.languages_of(framework(req).root, getattr(req, "user", None))
                      if "audio" in forward else None)
            # no recall context: a runner recalls in its own prompt hook
            return _local(chat_api.send, cousin, forward,
                          deliver=chat_api.make_deliver(cousin), languages=spoken)
        import uuid
        forward["msg_id"] = "console-" + uuid.uuid4().hex
        timeout = _SEND_AUDIO_TIMEOUT if "audio" in forward else _SEND_TIMEOUT
        return retried_send(
            lambda: _upstream(cousin, "/api/send", body=forward, timeout=timeout),
            unreachable=lambda err: isinstance(err, RouteError) and err.status == 502)

    @router.route("POST", "/api/chat/archive")
    @guarded
    def archive(req):
        b = req.body
        _require(b, "cousin", "user")
        cousin = find_cousin(req, b.get("cousin"))
        forward = {"user": b.get("user"), "keep": b.get("keep", 0)}
        if serves_locally(cousin):
            return _local(chat_api.archive, cousin.home, forward)
        return _upstream(cousin, "/api/archive", body=forward)

    @router.route("POST", "/api/chat/reactions")
    @guarded
    def reactions(req):
        b = req.body
        _require(b, "cousin")
        cousin = find_cousin(req, b.get("cousin"))
        forward = {"message_id": b.get("message_id"), "user": b.get("user"),
                   "emoji": b.get("emoji"), "action": b.get("action") or "tap"}
        if serves_locally(cousin):
            return _local(chat_api.react, cousin.home, forward,
                          notify=chat_api.make_notify(cousin))
        return _upstream(cousin, "/api/reactions", body=forward)

    @router.route("GET", "/api/chat/inbound/{slug}/{name}")
    @guarded
    def inbound(req, slug, name):
        cousin = find_cousin(req, slug)
        name = urllib.parse.unquote(name)
        voice = _VOICE_NAME_RE.match(name)
        if cousin.home is None or not (voice or _INBOX_NAME_RE.match(name)):
            raise RouteError(404, {"error": "not found"})
        inbox = (cousin.home / "chat" / "inbound").resolve()
        candidate = (inbox / name).resolve()
        if candidate.parent != inbox or not candidate.is_file():
            raise RouteError(404, {"error": "not found"})
        if voice:
            # a voice message plays with seeking: ranged, as generated audio
            return _file_response(req, candidate,
                                  _MEDIA_TYPES["audio"][candidate.suffix.lower()], ranged=True)
        return _file_response(req, candidate, _INBOX_TYPES[candidate.suffix.lower()],
                              ranged=False)

    @router.route("GET", "/api/chat/media/{slug}/{folder}/{name}")
    @guarded
    def media(req, slug, folder, name):
        cousin = find_cousin(req, slug)
        name = urllib.parse.unquote(name)
        kind = _MEDIA_FOLDERS.get(folder)
        if (cousin.home is None or kind is None
                or not _MEDIA_NAME_RE.match(name)):
            raise RouteError(404, {"error": "not found"})
        base = (cousin.home / "chat" / folder).resolve()
        candidate = (base / name).resolve()
        ctype = _MEDIA_TYPES[kind].get(candidate.suffix.lower())
        if (ctype is None or candidate.parent != base
                or not candidate.is_file()):
            raise RouteError(404, {"error": "not found"})
        return _file_response(req, candidate, ctype, ranged=True)

register()
