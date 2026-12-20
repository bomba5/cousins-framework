"""Media generation: a provider seam that is off until configured.

docs/media.md is the contract. The rule that shapes the module:
media generates nothing and reaches no network until a provider is
declared in config/media.toml, and a request goes to the declared
provider or nowhere - never a silent reroute to a vendor the operator
did not choose. The framework names no vendor; a provider fronts a
documented wire contract.
"""
import base64
import hashlib
import json
import re
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from cousin_lib.config import CousinConfig, FrameworkConfig, MissingConfigError
from cousin_lib.jobs import track_job

_KIND_EXT = {"image": "png", "voice": "mp3", "video": "mp4"}
_KIND_SUBDIR = {"image": "images", "voice": "audio", "video": "video"}
# A named alternative provider: [<kind>.providers.<name>] in media.toml.
PROVIDER_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
# The one placeholder a key_file may hold: the calling cousin's slug, so
# each cousin sends its own key to a provider that keeps one per caller.
COUSIN_PLACEHOLDER = "{cousin}"


class MediaError(Exception):
    """A configured provider could not serve; the message names it."""


class NoProviderConfigured(Exception):
    """The kind is unconfigured. Off is a refusal, not a default."""


def _media_config():
    """(root, the parsed media.toml), or (None, {}) when there is none."""
    try:
        root = FrameworkConfig.from_env().root
    except Exception:
        return None, {}
    try:
        return root, tomllib.loads((root / "config" / "media.toml").read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return root, {}


def provider_names(kind):
    """The named alternatives declared for a kind ([<kind>.providers.<name>]
    with a url), sorted. The default ([<kind>] itself) is not among them."""
    _root, config = _media_config()
    section = config.get(kind)
    named = section.get("providers") if isinstance(section, dict) else None
    if not isinstance(named, dict):
        return []
    return sorted(n for n, t in named.items()
                  if PROVIDER_NAME.match(n) and isinstance(t, dict) and t.get("url"))


def load_provider(kind, name=None):
    """The provider config for one kind, or None if unconfigured. None
    means off: the caller refuses before any socket work. `name` picks a
    named alternative ([<kind>.providers.<name>]); a name that is not
    declared raises NoProviderConfigured, never a fall back to the
    default."""
    root, config = _media_config()
    if root is None:
        return None
    section = config.get(kind)
    if not isinstance(section, dict):
        section = {}
    if name is not None:
        named = section.get("providers")
        table = named.get(name) if isinstance(named, dict) else None
        if not PROVIDER_NAME.match(str(name)) or not isinstance(table, dict) \
                or not table.get("url"):
            raise NoProviderConfigured(
                "no %s provider named %r in config/media.toml (named: %s)"
                % (kind, name, ", ".join(provider_names(kind)) or "none"))
        section = dict(table, _name=name)
    elif not section.get("url"):
        return None
    else:
        section = {k: v for k, v in section.items() if k != "providers"}
        section["_name"] = "default"
    section["_root"] = root
    return section


def key_path(provider, slug=None):
    """The key file a call reads, its `{cousin}` filled with the calling
    cousin's slug (from the environment when not given); None when the
    provider names no key_file, or names a per-cousin one and no cousin
    is calling."""
    key_file = provider.get("key_file")
    if not key_file:
        return None
    if COUSIN_PLACEHOLDER in key_file:
        if slug is None:
            try:
                slug = CousinConfig.from_env().slug
            except Exception:
                return None
        key_file = key_file.replace(COUSIN_PLACEHOLDER, slug)
    return provider["_root"] / key_file


def _read_key(provider, slug=None):
    path = key_path(provider, slug)
    if path is None:
        return None
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _same_origin(a, b):
    pa, pb = urllib.parse.urlsplit(a), urllib.parse.urlsplit(b)
    return (pa.scheme, pa.netloc) == (pb.scheme, pb.netloc)


def _asset(kind, provider, body, content_type, key):
    """The asset bytes from a provider's answer. Bytes are the asset as they
    come; a JSON answer is read the way the OpenAI images API answers
    ({"data": [{"b64_json": ...}]} or {"data": [{"url": ...}]}, the url
    fetched with the same key only when it is on the provider's own
    origin). Any other JSON is an error naming the provider."""
    if not content_type.split(";")[0].strip().lower() == "application/json":
        return body
    url = provider["url"]
    try:
        doc = json.loads(body)
        item = doc["data"][0]
    except (ValueError, KeyError, IndexError, TypeError):
        raise MediaError("%s provider at %s answered JSON without data[0] (want the asset"
                         " bytes, or data[0].b64_json or data[0].url)" % (kind, url))
    if isinstance(item, dict) and item.get("b64_json"):
        try:
            return base64.b64decode(item["b64_json"], validate=True)
        except (ValueError, TypeError) as err:
            raise MediaError("%s provider at %s sent b64_json that does not decode: %s"
                             % (kind, url, err))
    asset_url = item.get("url") if isinstance(item, dict) else None
    if not isinstance(asset_url, str) or not asset_url:
        raise MediaError("%s provider at %s answered data[0] with neither b64_json nor url"
                         % (kind, url))
    asset_url = urllib.parse.urljoin(url, asset_url)
    if urllib.parse.urlsplit(asset_url).scheme not in ("http", "https"):
        raise MediaError("%s provider at %s answered a url that is not http(s)" % (kind, url))
    request = urllib.request.Request(asset_url)
    if key and _same_origin(asset_url, url):
        request.add_header("Authorization", "Bearer %s" % key)
    try:
        with urllib.request.urlopen(request, timeout=provider.get("timeout_s", 120)) as resp:
            return resp.read()
    except Exception as err:
        raise MediaError("%s provider at %s: fetching its result failed: %s (no reroute)"
                         % (kind, url, err))


def _http_error_text(err):
    """A short reason from an HTTP error's body (a provider's JSON error or
    text), so a refusal says why. Never longer than a line."""
    try:
        text = err.read(600).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - the status alone still says something
        return ""
    try:
        doc = json.loads(text)
        detail = doc.get("error") or doc.get("detail") or doc.get("message") or text
        if isinstance(detail, dict):
            detail = detail.get("message") or json.dumps(detail)
        text = str(detail)
    except (ValueError, AttributeError):
        pass
    text = " ".join(text.split())
    return (": " + text[:200]) if text else ""


def generate(kind, prompt, *, home=None, provider_name=None, **params):
    """Generate an asset of `kind` from `prompt` and return its path
    under the cousin's home. Refuses if the kind is unconfigured;
    fails loudly, naming the provider, if it is configured but the
    request does not succeed - it never reroutes. `provider_name` picks a
    named alternative instead of the kind's default."""
    provider = load_provider(kind, provider_name)
    if provider is None:
        raise NoProviderConfigured(
            "no %s provider configured; declare [%s] in"
            " config/media.toml before generating %s"
            % (kind, kind, kind))
    body = {"model": provider.get("model", ""), "prompt": prompt}
    body.update(params)
    request = urllib.request.Request(
        provider["url"], data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    key = _read_key(provider)
    if key:
        request.add_header("Authorization", "Bearer %s" % key)
    try:
        with urllib.request.urlopen(
                request, timeout=provider.get("timeout_s", 120)) as resp:
            body = resp.read()
            content_type = resp.headers.get("Content-Type") or ""
    except urllib.error.HTTPError as err:
        raise MediaError(
            "%s provider at %s did not serve: %s%s (no reroute)"
            % (kind, provider["url"], err, _http_error_text(err)))
    except Exception as err:
        raise MediaError(
            "%s provider at %s did not serve: %s (no reroute)"
            % (kind, provider["url"], err))
    asset = _asset(kind, provider, body, content_type, key)
    return _write_asset(kind, asset, home=home)


def generate_tracked(kind, prompt, *, home=None, provider_name=None, **params):
    """generate() recorded as a `media` job in the jobs store: running
    while the provider works, then done with the asset path or failed
    with the error. An unconfigured kind (or an unknown named provider) is
    refused before a row is made - a refusal before any work is not a
    job."""
    provider = load_provider(kind, provider_name)
    if provider is None:
        return generate(kind, prompt, home=home, provider_name=provider_name, **params)
    title = "%s: %s" % (kind, " ".join(str(prompt).split())[:80])
    with track_job("media", title, description=str(prompt)[:500]) as job:
        job.log("request: %s via %s provider %s (model %s)%s" % (
            kind, provider.get("_name"), provider.get("url"), provider.get("model") or "-",
            " params %s" % json.dumps(params, sort_keys=True)
            if params else ""))
        path = generate(kind, prompt, home=home, provider_name=provider_name, **params)
        job.log("saved %s (%d bytes)" % (path, Path(path).stat().st_size))
        job.summary = str(path)
        # the render as an artifact of its job (#284): a claim can name
        # artifact:<id>, and `why` reaches the job and its prompt. A
        # private row: its path stays with its owner (the id, sha256 and
        # job are what provenance needs), never a shared row naming a home
        try:
            from cousin_lib import artifacts
            from cousin_lib.config import CousinConfig
            from cousin_lib.jobs import get_job
            owner = (get_job(job.job_id) or {}).get("spawned_by") or ""
            owner_home = Path(home) if home else CousinConfig.from_env().home
            row = artifacts.add(str(path), created_by=owner, job_id=job.job_id,
                                private=True, label="%s render" % kind, home=owner_home)
            job.log("artifact #%s" % row["id"])
        except Exception as err:  # noqa: BLE001 - the render stands without its row
            job.log("artifact not recorded: %s" % err)
    return path


def _post_reply(config, *, user, message, attachment):
    """Store a generated asset as a reply on the cousin's own chat
    surface (chat_api.reply, in this process: the same path cousin-reply
    uses). The bytes stay on disk; the reply carries the path."""
    from cousin_lib.server import chat_api
    chat_api.reply(config, {"message": message, "reply_to_user": user,
                            "attachment": attachment})


def _run_cli(kind, argv):
    """Shared entry point for the three media CLIs: gen writes a file,
    chat generates and posts. Exit codes: 0 ok, 2 unconfigured or
    usage, 3 filtered caption, 4 provider error."""
    import argparse
    import sys

    parser = argparse.ArgumentParser(prog="cousin-%s" % kind)
    sub = parser.add_subparsers(dest="cmd", required=True)
    provider_help = ("a named provider from [%s.providers.<name>] in config/media.toml"
                     " (default: the [%s] provider)" % (kind, kind))
    g = sub.add_parser("gen")
    g.add_argument("prompt")
    g.add_argument("--provider", help=provider_help)
    c = sub.add_parser("chat")
    c.add_argument("prompt")
    c.add_argument("--user", required=True)
    c.add_argument("--caption", default="")
    c.add_argument("--provider", help=provider_help)
    args = parser.parse_args(argv)
    try:
        # the root a typed command finds (the checkout it runs in, too),
        # exported for load_provider and the job tracking under it
        FrameworkConfig.for_command()
        return _dispatch(kind, args)
    except MissingConfigError as err:
        print("cousin-%s: %s" % (kind, err), file=sys.stderr)
        return 2


def _dispatch(kind, args):
    import sys

    from cousin_lib.outbound_filter import FilterBlocked, OutboundPolicy

    config = caption = None
    if args.cmd == "chat":
        config = CousinConfig.from_env()
        caption = args.caption
        # The caption is outbound: it crosses the same filter every
        # outbound surface does, BEFORE anything is generated, so a
        # blocked caption leaves no file and no job row. dest_slug is
        # empty - the recipient is a person, not a cousin - so only the
        # always-active terms apply.
        if caption:
            policy = OutboundPolicy.load(FrameworkConfig.from_env().root)
            try:
                policy.check(caption, from_slug=config.slug, dest_slug="",
                             surface="media", context="media caption")
            except FilterBlocked as err:
                print("cousin-%s: %s" % (kind, err), file=sys.stderr)
                return 3
    try:
        path = generate_tracked(kind, args.prompt, provider_name=args.provider)
    except NoProviderConfigured as err:
        print("cousin-%s: %s" % (kind, err), file=sys.stderr)
        return 2
    except MediaError as err:
        print("cousin-%s: %s" % (kind, err), file=sys.stderr)
        return 4
    if args.cmd == "gen":
        print(str(path))
        return 0
    _post_reply(config, user=args.user, message=caption,
                attachment={"kind": kind, "path": str(path)})
    print("posted %s to %s" % (path.name, args.user))
    return 0


def image_main(argv=None):
    return _run_cli("image", argv)


def voice_main(argv=None):
    return _run_cli("voice", argv)


def video_main(argv=None):
    return _run_cli("video", argv)


def _write_asset(kind, data, *, home=None):
    home = Path(home) if home else CousinConfig.from_env().home
    slug = CousinConfig.from_env().slug
    out_dir = home / "chat" / _KIND_SUBDIR[kind]
    out_dir.mkdir(parents=True, exist_ok=True)
    name = "%s_%d_%s.%s" % (
        slug, int(time.time()),
        hashlib.sha256(data).hexdigest()[:8], _KIND_EXT[kind])
    path = out_dir / name
    path.write_bytes(data)
    return path
