"""The chat API as library calls: one implementation of what
`/api/send`, `/api/<slug>_reply`, `/api/history`, `/api/search`,
`/api/archive` and `/api/reactions` do (docs/reference/chat-api.md),
over a cousin home's `data/chat.db`.

No cousin runs a chat server of its own (2.0.0): the console, the
Telegram bridge, `cousin-chat` and `cousin-reply` call these functions
in-process, over the cousin's own store (spec, "The store is the bus":
the console serves chat as a projection of a store it does not own). The
same API over HTTP is what a hive node's chat server answers, which the
console proxies to.

Each call takes the request's parameters as a plain mapping (query
parameters: the first value of each, as strings) and returns the JSON
body of a 200, or raises BadRequest, whose message is the 400 body's
`error` (TooLarge, a BadRequest, is a 413; a send whose delivery failed
raises NotDelivered, a 503). The seams a send and a reaction need (delivery, the reaction
notice) are passed in: `make_deliver` and `make_notify` build them.
"""
import base64
import binascii
import json
import re
import sqlite3
import uuid
from pathlib import Path

from cousin_lib import chat_hooks, delivery
from cousin_lib import transcribe as speech
from cousin_lib.crashpoint import crashpoint
from cousin_lib.server.inbound import divert_login_code
from cousin_lib.server.storage import ChatStore, decode_data_uri, normalize_chat_user, save_data_uri


class BadRequest(ValueError):
    """A client error: its message is the 400 body's `error`."""


class TooLarge(BadRequest):
    """A client error of size: its message is the 413 body's `error`."""


class NotDelivered(Exception):
    """The cousin's inbox did not take the message, so its runner would
    never see it: nothing is kept (the row is removed again) and the
    sender has to know (a 503 over HTTP) and send it again."""


def not_delivered(config):
    """The NotDelivered for a send whose delivery failed: the lane
    refusal for a cousin with no runner kind, else the inbox's failure."""
    if not isinstance(delivery.backend_for(config.home), delivery.InboxBackend):
        why = delivery.lane_refusal(config.home)
    else:
        why = "its inbox did not take it"
    return NotDelivered("%s: not delivered: %s; nothing was kept, send it again"
                        % (config.slug, why))


def drop_undelivered(home, message_id, attachments=()):
    """Remove a stored row nobody will see, with the files saved for it."""
    _with_store(home, lambda store: store.delete_message(message_id))
    for path in attachments:
        try:
            Path(path).unlink()
        except (OSError, TypeError, ValueError):
            pass


def db_path(home):
    return Path(home) / "data" / "chat.db"


def _with_store(home, fn):
    """fn(store) on a connection opened for this call and closed after it."""
    store = ChatStore(db_path(home))
    try:
        return fn(store)
    finally:
        store.close()


def _int(query, name):
    raw = query.get(name)
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise BadRequest("%s must be an integer" % name)


def history(home, query):
    user = query.get("user")
    if not user:
        raise BadRequest("user is required")
    since, before, limit = _int(query, "since"), _int(query, "before"), _int(query, "limit")
    changed = _int(query, "changed")
    if changed is not None:
        return _with_store(home, lambda store: store.changes(
            user, changed=changed, limit=limit or 500,
            archived=query.get("archived") or "0"))
    return _with_store(home, lambda store: store.history(
        user, since=since, before=before, limit=limit or 200,
        archived=query.get("archived") or "0"))


def search(home, query):
    q = query.get("q")
    if not q:
        raise BadRequest("q is required")
    hits = _with_store(home, lambda store: store.search(
        q, user=query.get("user"), archived=query.get("archived") or "0"))
    return {"messages": hits}


def archive(home, body):
    user = body.get("user")
    keep = body.get("keep", 0)
    if not user:
        raise BadRequest("user is required")
    if not isinstance(keep, int) or isinstance(keep, bool) or keep < 0:
        raise BadRequest("keep must be a non-negative integer")
    archived = _with_store(home, lambda store: store.archive(user, keep=keep))
    return {"ok": True, "archived": archived}


def react(home, body, *, notify=None):
    """Apply a reaction; an added or bumped one tells the cousin through
    `notify(text)` (the `[fw-reaction]` line)."""
    message_id = body.get("message_id")
    user = body.get("user")
    emoji = body.get("emoji")
    action = body.get("action")
    if not isinstance(message_id, int) or isinstance(message_id, bool):
        raise BadRequest("message_id must be an integer")
    if not user or not emoji:
        raise BadRequest("user and emoji are required")
    if action not in ("tap", "remove"):
        raise BadRequest("action must be 'tap' or 'remove'")
    out = _with_store(home, lambda store: store.react(
        message_id, user=user, emoji=emoji, action=action))
    if out["op"] in ("added", "bumped") and notify is not None:
        mine = next(r for r in out["reactions"]
                    if r["user"] == user and r["emoji"] == emoji)
        notify("[fw-reaction] msg-id=%d emoji=%s user=%s tap_count=%d op=%s"
               % (message_id, emoji, user, mine["tap_count"], out["op"]))
    return out


# One message carries at most this many pictures, and one voice message
# of at most this many bytes (decoded).
MAX_IMAGES = 10
MAX_AUDIO_BYTES = 15 * 1024 * 1024

# What a message saved under <home>/chat/inbound/ is named: <id>.<ext>
# for its first picture, <id>.<n>.<ext> for picture n (from 2), and
# <id>.voice.<ext> for its voice message. Every one matches the glob
# "<id>.*", and inbound_files() lists them in that order.
INBOUND_NAME = re.compile(r"^(\d+)(?:\.([2-9]|[1-9]\d+)|\.(voice))?\.([A-Za-z0-9]+)$")


def inbound_order(name):
    """(message id, place) for a file name in chat/inbound/, else None:
    the first picture is place 1, picture n is n, the voice file last."""
    m = INBOUND_NAME.match(name)
    if not m:
        return None
    return int(m.group(1)), (MAX_IMAGES + 1 if m.group(3) else int(m.group(2) or 1))


def inbound_files(home, message_id):
    """The paths saved for one inbound message, pictures in their order
    and then the voice file."""
    found = []
    for path in (Path(home) / "chat" / "inbound").glob("%d.*" % message_id):
        order = inbound_order(path.name)
        if order and order[0] == message_id and path.is_file():
            found.append((order[1], str(path)))
    return [path for _, path in sorted(found)]


def _attachment(home, message_id, image, place=1):
    """The delivered attachment for an inbound data: image, saved as
    <home>/chat/inbound/<id>.<ext> (the first picture) or <id>.<n>.<ext>
    (picture n): the file's path (the runner's envelope reads it as an
    image block)."""
    name = str(message_id) if place == 1 else "%d.%d" % (message_id, place)
    path = save_data_uri(home, image, folder="inbound", name=name)
    return str(path) if path is not None else "[image attached, decode failed]"


# A voice message: data:audio/<type>[;params];base64,<payload>, a type a
# browser's recorder makes, saved under the extension it names.
_AUDIO_URI = re.compile(r"data:audio/([A-Za-z0-9.+-]+)((?:;(?!base64,)[^;,]*)*);base64,(.*)$",
                        re.S)
_AUDIO_EXT = {"webm": "webm", "ogg": "ogg", "opus": "ogg", "mp4": "m4a", "m4a": "m4a",
              "x-m4a": "m4a", "mpeg": "mp3", "mp3": "mp3", "wav": "wav", "x-wav": "wav",
              "wave": "wav", "vnd.wave": "wav"}


def decode_audio(audio):
    """(bytes, ext) for a voice message's data:audio URI. A URI that does
    not parse, names another type or does not decode is BadRequest; one
    over MAX_AUDIO_BYTES is TooLarge, checked before it is decoded."""
    m = _AUDIO_URI.match(audio) if isinstance(audio, str) else None
    ext = m and _AUDIO_EXT.get(m.group(1).lower())
    if not ext:
        raise BadRequest("audio must be a data:audio/<webm|ogg|mp4|mpeg|wav>;base64 URI")
    payload = m.group(3)
    if len(payload) // 4 * 3 > MAX_AUDIO_BYTES + 3:
        raise TooLarge("audio is over %d MB" % (MAX_AUDIO_BYTES // (1024 * 1024)))
    try:
        data = base64.b64decode(payload, validate=True)
    except (ValueError, binascii.Error):
        data = b""
    if not data:
        raise BadRequest("audio is not a decodable data:audio/...;base64 URI")
    if len(data) > MAX_AUDIO_BYTES:
        raise TooLarge("audio is over %d MB" % (MAX_AUDIO_BYTES // (1024 * 1024)))
    return data, ext


def _voice_line(config, data, ext, languages):
    """The line a voice message is delivered and stored as: its
    transcript, or why there is none. Never nothing: the message goes
    through either way, its audio file attached."""
    spoken = {"languages": languages} if languages else {}
    try:
        text = speech.transcribe(data, "voice.%s" % ext, slug=config.slug, **spoken).strip()
        if not text:
            raise speech.MediaError("nothing was heard")
    except speech.NoProviderConfigured:
        reason = "no transcribe provider configured"
    except Exception as err:  # noqa: BLE001 - told in the message, never fatal
        reason = (str(err).strip().splitlines() or [type(err).__name__])[0][:200]
    else:
        return "[voice message] %s" % text
    return "[voice message, not transcribed: %s]" % reason


def _voice_file(home, message_id, data, ext):
    """Save a voice message as <home>/chat/inbound/<id>.voice.<ext>."""
    folder = Path(home) / "chat" / "inbound"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("%d.voice.%s" % (message_id, ext))
    path.write_bytes(data)
    return str(path)


def _pictures(body):
    """The message's pictures: `images` (a list of 1 to MAX_IMAGES), or
    the one `image`, or none. Both at once is refused."""
    image, images = body.get("image"), body.get("images")
    if image is not None and images is not None:
        raise BadRequest("send image or images, not both")
    if images is None:
        if image is not None and not isinstance(image, str):
            raise BadRequest("image must be a data:image/...;base64 URI")
        return [image] if image else []
    if (not isinstance(images, list) or not 1 <= len(images) <= MAX_IMAGES
            or not all(isinstance(i, str) for i in images)):
        raise BadRequest("images must be a list of 1 to %d data:image/...;base64 URIs"
                         % MAX_IMAGES)
    return images


QUOTE_CHARS = 600


def _same_chat(config, row, target, thread):
    """Whether the sender of `row` may quote `target`: it is in their own
    chat, or they are the operator and it is a peer cousin's (the console
    shows those too). Never another person's."""
    if target["chat_user"] == row["chat_user"]:
        return True
    return (delivery.parse_thread(thread)[0] == "operator"
            and delivery.parse_thread(
                delivery.thread_for_chat(config, target["chat_user"]))[0] == "peer")


def quoted(config, message_id, thread):
    """The envelope line for the message that row `message_id` replies to,
    "" when it replies to none. The words are the stored message's, never
    the client's `reply_to` text, and only of a chat the sender sees
    (_same_chat). Never raises: a message without its quote is still a
    message."""
    def rows(store):
        row = store.message(message_id)
        ref = json.loads((row or {}).get("reply_to") or "null")
        return row, store.message(int(ref["id"])) if isinstance(ref, dict) else None
    try:
        row, target = _with_store(config.home, rows)
        if target is None or not _same_chat(config, row, target, thread):
            return ""
        words = " ".join((target["message"] or "").split()) or "(no text)"
        if len(words) > QUOTE_CHARS:
            words = words[:QUOTE_CHARS].rstrip() + "..."
        return '[in reply to #%d from %s at %s UTC: "%s"]' % (
            target["id"], " ".join(str(target["user"]).split()),
            target["timestamp"][:16].replace("T", " "), words)
    except Exception:  # noqa: BLE001 - whatever the client sent as reply_to
        return ""


def deliver_stored(config, row_id, deliver, *, user, message, key, attachments=()):
    """Deliver a stored inbound row and mark it delivered. The row was
    stored `pending`: a process killed before the mark leaves it so, and
    `redeliver_pending` (the loops daemon) puts it again. Every put of a
    row runs under one key (`key`, else `chat:<id>`), so a put that
    happened before the kill and the one after it are one inbox row. The
    row's key is its `delivery_key` (new_key, or a producer's own).
    Returns the outcome; a FAILED row stays pending for the caller to drop."""
    crashpoint("chat.stored")
    with delivery.keyed(key):
        outcome = deliver(user=user, message=message, message_id=row_id,
                          attachments=attachments)
    if outcome != delivery.FAILED:
        crashpoint("chat.put")
        try:
            _with_store(config.home, lambda store: store.mark_delivered(row_id))
        except sqlite3.Error:
            pass    # delivered: the row stays pending, and the sweep's put is a no-op
    return outcome


def new_key():
    """A stored row's delivery key: random, so a chat.db restored or
    rebuilt on its own (its ids starting over) can never name an inbox
    row of another message."""
    return "chat:%s" % uuid.uuid4().hex


# Past Inbox's 30 s busy timeout, with room: a put still waiting on the
# lock is never taken for a dead one.
REDELIVER_AFTER_S = 120.0


def redeliver_pending(config, *, older_than_s=REDELIVER_AFTER_S, now=None, failed=None):
    """Put again every inbound row of this home still `pending` after
    `older_than_s`: the process that stored it died before its put
    returned (deliver_stored). Under the row's own key, so a put that did
    land is the same inbox row. The message reaches the cousin; the chat
    hooks and the correction capture that run after a delivery are not
    run for it. Returns the ids put; a row the inbox did not take stays
    pending, tried again next time, and its id goes into `failed` (a
    list, when given): never dropped, never quiet."""
    from datetime import datetime, timedelta, timezone
    if not db_path(config.home).exists():
        return []
    at = now or datetime.now(timezone.utc)
    cutoff = (at - timedelta(seconds=older_than_s)).isoformat()
    rows = _with_store(config.home, lambda store: store.pending_rows(cutoff))
    deliver = make_deliver(config)
    done = []
    for row in rows:
        attachments = ([row["attachment_path"]] if row.get("attachment_path") else
                       inbound_files(config.home, row["id"]))
        outcome = deliver_stored(config, row["id"], deliver, user=row["user"],
                                 message=row["message"], attachments=attachments,
                                 key=row.get("delivery_key") or "chat:%d" % row["id"])
        if outcome != delivery.FAILED:
            done.append(row["id"])
        elif failed is not None:
            failed.append(row["id"])
    return done


def send(config, body, *, deliver=None, key=None, languages=None):
    """One inbound chat message: divert a login code, store the row,
    deliver it (`deliver(user=, message=, message_id=, attachments=)`),
    then fire the chat hooks. A delivery that failed removes the row again, fires
    nothing and raises NotDelivered: the sender learns the cousin will
    not see it, and a send again leaves one row, not two. A runner
    recalls in its own prompt hook, so the delivered
    item carries no recall line. The row is stored `pending` and the put
    runs under `key` (else new_key()): deliver_stored. A `key` a stored
    row already carries (a peer's retry after a crash) delivers that row,
    never a second one.

    Pictures come as `image` (one) or `images` (a list), a voice message
    as `audio`. The voice is transcribed before the row is stored: the
    row and the delivered message are the typed text, if any, then
    `[voice message] <transcript>` (or why it was not transcribed).
    `languages` are the ones the sender speaks, when they set any."""
    user = body.get("user")
    message = body.get("message") or ""
    pictures = _pictures(body)
    audio = body.get("audio")
    # A picture or a voice message with no caption is a message, as it is on reply.
    if not user or not (message or pictures or audio):
        raise BadRequest("user and a non-empty message or an image are required")
    voice = decode_audio(audio) if audio is not None else None
    # without a caption the pictures are the whole message: one that does
    # not decode would deliver nothing, so refuse it before storing
    if not message and voice is None and not all(decode_data_uri(p)[0] for p in pictures):
        raise BadRequest("image is not a decodable data:image/...;base64 URI")
    home = config.home
    # a login code is text: a caption-less picture or a voice message is never one
    diverted = divert_login_code(config, user, message) if message and voice is None else None
    if diverted is not None:
        row = _with_store(home, lambda store: store.add_message(
            chat_user=normalize_chat_user(user), user=user, message=diverted,
            msg_type="user"))
        return {"ok": True, "id": row["id"], "timestamp": row["timestamp"], "diverted": True}
    reply_to = body.get("reply_to")
    row = key and _with_store(home, lambda store: store.by_delivery_key(key))
    key = key or new_key()
    if voice is not None:
        # a retried key keeps the row's text: no second transcription
        if row:
            message = row["message"]
        else:
            line = _voice_line(config, *voice, languages)
            message = "%s\n%s" % (message, line) if message else line
    if not row:
        row = _with_store(home, lambda store: store.add_message(
            chat_user=normalize_chat_user(user), user=user, message=message, msg_type="user",
            reply_to=json.dumps(reply_to) if reply_to is not None else None,
            pending=deliver is not None, delivery_key=key))
    attachments = [_attachment(home, row["id"], picture, place)
                   for place, picture in enumerate(pictures, 1) if picture]
    if voice is not None:
        attachments.append(_voice_file(home, row["id"], *voice))
    if deliver is not None:
        outcome = deliver_stored(config, row["id"], deliver, user=user, message=message,
                                 attachments=attachments, key=key)
        if outcome == delivery.FAILED:
            # the runner will never see it: keep nothing, fire nothing
            drop_undelivered(home, row["id"], [a for a in attachments if a.startswith("/")])
            raise not_delivered(config)
    chat_hooks.on_message(home, user=user, message=message, message_id=row["id"],
                          slug=config.slug, deliver=deliver)
    return {"ok": True, "id": row["id"], "timestamp": row["timestamp"]}


def reply(config, body):
    """The cousin's own outbound (`/api/<slug>_reply`): one row stored
    under the recipient's thread, never delivered back to the cousin.
    `message` or an attachment (`{"kind", "path"}`, a file already staged
    under the home's chat/ folder), and `reply_to_user`, which has no
    default. Every caller runs in the cousin's own context (cousin-reply,
    the media `chat` commands, the runner's reply tool), so this is an
    in-process write, not a request to a server."""
    message = body.get("message") or ""
    reply_to_user = body.get("reply_to_user")
    attachment = body.get("attachment") or {}
    kind = attachment.get("kind")
    path = attachment.get("path")
    # A caption-less attachment is a valid reply: message OR attachment.
    if not message and not (kind and path):
        raise BadRequest("a reply needs a non-empty message or an attachment")
    if not reply_to_user:
        raise BadRequest("reply_to_user is required: there is no default recipient")
    reply_to = body.get("reply_to")
    row = _with_store(config.home, lambda store: store.add_message(
        chat_user=normalize_chat_user(reply_to_user), user=config.name,
        message=message, msg_type=config.slug,
        reply_to=json.dumps(reply_to) if reply_to is not None else None,
        reply_to_user=reply_to_user, attachment_kind=kind, attachment_path=path))
    return {"ok": True, "id": row["id"], "timestamp": row["timestamp"]}


def make_deliver(config):
    """The `deliver` seam handed to send(): a chat item on the sender's
    thread (a hook's inject: line on `system`), through delivery.deliver
    without waiting."""
    def deliver(*, user, message, message_id, attachments=()):
        source = "hook" if user == chat_hooks.HOOK_SENDER else "chat"
        thread = (delivery.thread_id("system") if source == "hook"
                  else delivery.thread_for_chat(config, user))
        quote = quoted(config, message_id, thread) if source == "chat" else ""
        item = delivery.Item(thread_id=thread, source=source, sender=user, body=message,
                             attachments=tuple(attachments), message_id=message_id,
                             quote=quote)
        return delivery.deliver(config.home, item, wait=False)
    return deliver


def make_notify(config):
    """The `notify` seam for a reaction: a `reaction` item on `system`."""
    def notify(text):
        item = delivery.Item(thread_id=delivery.thread_id("system"), source="reaction",
                             body=text)
        return delivery.deliver(config.home, item, wait=False)
    return notify
