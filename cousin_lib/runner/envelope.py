"""The envelope: an inbox item as the model reads it.

Header, then the line that quotes the message this one replies to (if
any), then the body verbatim, then any context in a block that says it
is not the sender's words. The header names the thread so the
model knows whom it answers (spec, "Threads"); with side sessions off
every thread shares one session, so the name is the only routing cue.
"""
import base64
import re
from datetime import datetime, timezone
from pathlib import Path

_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".gif": "image/gif", ".webp": "image/webp"}
CONTEXT_MARK = "--- context (not the sender's words) ---"
# The API refuses an image over 5 MB, and base64 grows a file by 4/3. A
# larger file (a phone photo) is handed over by path for the model's Read
# tool, which downsizes it; the core has no image library to do it here.
INLINE_IMAGE_MAX_BYTES = 3_700_000
# A row that waited this long in the inbox says so (`waited_note`).
WAITED_S = 600


def _image_type(path):
    """Return the media type if path has an image suffix and is a file, else None."""
    path = Path(str(path))
    media = _IMAGE_TYPES.get(path.suffix.lower())
    return media if media and path.is_file() else None


def _too_big(path):
    try:
        return Path(str(path)).stat().st_size > INLINE_IMAGE_MAX_BYTES
    except OSError:
        return False


def _read_marker(path):
    return "[image attached, too large to inline -> Read %s]" % path


def _span(seconds):
    minutes = int(seconds // 60)
    if minutes < 60:
        return "%d min" % minutes
    hours, minutes = divmod(minutes, 60)
    return "%d h %d min" % (hours, minutes) if hours < 48 else "%d days" % (hours // 24)


def waited_note(row):
    """What a claimed inbox row says when it waited, else "": the header's
    time is when the row is read, so a message that lay there through a
    usage limit, a stop or a long turn would read as just sent, and a
    schedule as on time. Its own line under the body, never in the context
    block: that one is recall, and a row that has it gets no other."""
    created, claimed = row.get("created_at"), row.get("claimed_at")
    if not created or not claimed or claimed - created < WAITED_S:
        return ""
    return ("[runner] this waited %s in the inbox: it came in at %s, so what it says may be"
            " out of date." % (_span(claimed - created), datetime.fromtimestamp(
                created, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")))


def row_note(row):
    """The runner's own lines on a claimed row, for `Item.note`: the daily
    cost cap's (cost_cap.admit puts it on the row), then how long it waited."""
    return "\n".join(n for n in (row.get("note"), waited_note(row)) if n)


def _header(item, now):
    now = now or datetime.now(timezone.utc)
    return "[%s] %s from %s at %s" % (
        item.thread_id, item.source, item.sender or "unknown",
        now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))


# _header's shape: what every row's text, and so its replay, starts with
_HEADER = re.compile(r"\[[^\]\n]+\] \S+ from [^\n]* at \d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC")


def is_envelope(text):
    """Whether `text` starts with an envelope's header line, as a row's
    replay does and none of the prompts the CLI writes itself (a stop
    hook's feedback, a task notification, an interrupt note)."""
    first = (text or "").lstrip().split("\n", 1)[0].strip()
    return bool(_HEADER.fullmatch(first))


def _text(item, now):
    parts = [_header(item, now), *([item.quote] if item.quote else []), "", item.body]
    if item.note:
        parts += ["", item.note]
    if item.context:
        parts += ["", CONTEXT_MARK, item.context]
    return "\n".join(parts)


def _attachment_blocks(item):
    blocks = []
    for raw in item.attachments:
        path = Path(str(raw))
        media = _image_type(path)
        if media and _too_big(path):
            blocks.append({"type": "text", "text": _read_marker(path)})
        elif media:
            data = base64.b64encode(path.read_bytes()).decode("ascii")
            blocks.append({"type": "image",
                           "source": {"type": "base64", "media_type": media,
                                      "data": data}})
        else:
            blocks.append({"type": "text", "text": "[attachment: %s]" % path.name})
    return blocks


def file_parts(item):
    """The item's images as opencode `file` parts, a data URL each, sent
    beside `render`'s text, which names every one. An image too large to
    inline is only in the text, by its path, and so is one that cannot be
    read any more. A model without image input gets opencode's own line
    saying so in its place."""
    parts = []
    for raw in item.attachments:
        path = Path(str(raw))
        media = _image_type(path)
        if not media or _too_big(path):
            continue
        try:
            data = base64.b64encode(path.read_bytes()).decode("ascii")
        except OSError:
            continue
        parts.append({"type": "file", "mime": media, "filename": path.name,
                      "url": "data:%s;base64,%s" % (media, data)})
    return parts


def render(item, *, now=None):
    text = _text(item, now)
    names = [_read_marker(a) if _image_type(a) and _too_big(a)
             else "[image: %s]" % Path(str(a)).name if _image_type(a)
             else "[attachment: %s]" % Path(str(a)).name for a in item.attachments]
    return text + ("\n" + "\n".join(names) if names else "")


def render_message(item, *, now=None):
    return {"type": "user",
            "message": {"role": "user",
                        "content": [{"type": "text", "text": _text(item, now)},
                                    *_attachment_blocks(item)]}}
