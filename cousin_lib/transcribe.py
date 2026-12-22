"""Speech to text through the [transcribe] provider in config/media.toml.

Off until configured, like every media kind: no section, no url, no
request. The provider is any server that takes the OpenAI
transcription request, a multipart POST with `file`, `model`,
`language`, `prompt` and `response_format=json`, and answers
`{"text": ...}`:
OpenAI's /v1/audio/transcriptions, or whisper.cpp's whisper-server
(/inference, run with --convert so it takes Telegram's ogg), or a
local shim in front of a speech-to-text engine. The audio
goes to that url and nowhere else; a plain-text answer is taken as the
text.

A speaker may have languages of their own (the console's Settings page,
kept in their preferences): one is sent as `language`, several as
`languages`, a comma-separated list the provider picks from. That field
is not OpenAI's: a provider has to know it.
"""
import json
import re
import urllib.error
import urllib.request
import uuid

from cousin_lib import console_prefs
from cousin_lib.config import FrameworkConfig
from cousin_lib.keyed_http import urlopen
from cousin_lib.media import MediaError, NoProviderConfigured, _read_key, load_provider

KIND = "transcribe"
_DEFAULT_TIMEOUT_S = 300
PREF = "speech_languages"       # the key in a user's preferences
MAX_LANGUAGES = 8
_LANGUAGE = re.compile(r"^[a-z]{2,3}$")


def check_languages(value):
    """A list of language codes (ISO 639: `it`, `en`), lower-cased, each
    once, in the order given; [] is none set. ValueError says what is
    wrong with anything else."""
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError("languages must be a list of language codes")
    out = list(dict.fromkeys(v.strip().lower() for v in value))
    for code in out:
        if not _LANGUAGE.match(code):
            raise ValueError("%r is not a language code of 2 or 3 letters" % code[:20])
    if len(out) > MAX_LANGUAGES:
        raise ValueError("at most %d languages" % MAX_LANGUAGES)
    return out


def languages_in(prefs):
    """The languages kept in one user's preferences; [] when there are
    none or a hand edit broke them."""
    try:
        return check_languages(prefs.get(PREF) or [])
    except ValueError:
        return []


def languages_of(root, user):
    """The languages the console user `user` speaks (None: the shared
    preferences of open mode); [] when none are set."""
    try:
        return languages_in(console_prefs.read(root, user))
    except ValueError:      # a name no preferences file can have
        return []


def languages_of_thread(name):
    """The languages of the console user a chat thread is named for
    (`Ana` and `ana` are one thread; a login spelled exactly like the
    thread comes first), for the Telegram bridge, which knows a thread
    and no login. A file left by a login that is gone is nobody's. With
    no users file the shared preferences are everyone's."""
    from cousin_lib.server.storage import normalize_chat_user
    try:
        root = FrameworkConfig.from_env().root
    except Exception:  # noqa: BLE001 - no root, no preferences
        return []
    try:
        users = json.loads((root / "config" / "console-users.json").read_text())
    except FileNotFoundError:
        return languages_of(root, None)
    except (OSError, ValueError):
        return []
    if not isinstance(users, dict):
        return []
    same = [user for user in sorted(users)
            if normalize_chat_user(user) == normalize_chat_user(name)]
    return languages_of(root, name if name in same else same[0]) if same else []


def _multipart(fields, filename, payload):
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                      % (boundary, name, value)).encode())
    parts.append(("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\n"
                  "Content-Type: application/octet-stream\r\n\r\n"
                  % (boundary, filename)).encode())
    parts.append(payload)
    parts.append(("\r\n--%s--\r\n" % boundary).encode())
    return b"".join(parts), "multipart/form-data; boundary=%s" % boundary


def _text_of(body):
    """The transcript in a provider answer: the JSON `text`, else the
    body itself."""
    raw = body.decode("utf-8", "replace").strip()
    try:
        data = json.loads(raw)
    except ValueError:
        return raw
    if isinstance(data, dict) and isinstance(data.get("text"), str):
        return data["text"].strip()
    raise MediaError("the transcription answer has no text field")


def transcribe(payload, filename, *, slug=None, languages=None):
    """The text spoken in `payload` (audio bytes; `filename` carries the
    format, e.g. voice/file_7.oga). `slug` is the cousin it is for, which
    fills a per-cousin key_file; without it the calling cousin is read
    from the environment. `languages` are the speaker's own and replace
    the config's `language`. Raises NoProviderConfigured when [transcribe]
    is off and MediaError when the provider fails."""
    provider = load_provider(KIND)
    if provider is None:
        raise NoProviderConfigured(
            "no transcribe provider configured; declare [transcribe] in"
            " config/media.toml to turn voice into text")
    fields = {"response_format": "json"}
    if provider.get("model"):
        fields["model"] = provider["model"]
    if languages and len(languages) > 1:
        fields["languages"] = ",".join(languages)
    elif languages or provider.get("language"):
        fields["language"] = languages[0] if languages else provider["language"]
    if provider.get("prompt"):
        fields["prompt"] = provider["prompt"]
    body, content_type = _multipart(fields, filename.rsplit("/", 1)[-1] or "audio", payload)
    request = urllib.request.Request(provider["url"], data=body,
                                     headers={"Content-Type": content_type})
    key = _read_key(provider, slug)
    if key:
        request.add_header("Authorization", "Bearer %s" % key)
    timeout = provider.get("timeout_s") or _DEFAULT_TIMEOUT_S
    try:
        with urlopen(request, timeout=timeout) as resp:
            answer = resp.read()
    except urllib.error.HTTPError as err:
        with err:
            detail = err.read(300).decode("utf-8", "replace").strip()
        raise MediaError("transcribe provider %s failed: HTTP %d %s"
                         % (provider["url"], err.code, detail))
    except (urllib.error.URLError, OSError) as err:
        raise MediaError("transcribe provider %s failed: %s" % (provider["url"], err))
    return _text_of(answer)
