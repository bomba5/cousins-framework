"""The door an app reaches an embedded cousin's runner through.

An embedded cousin (`[agent] runner = "embedded"`) lives here like any
other: home, inbox, memory, tools. Only its model runs elsewhere, inside
an app. The app talks to the queen (docs/reference/hive-api.md,
"Embedded cousins"), with a hive token of scope `embed`; the queen hands
each call to the cousin's runner with `forward`, and the runner answers it
here (`Door`), on 127.0.0.1, behind a token that is fresh for every start.

Both ends speak the same path, `POST /hive/embed/<verb>`, so the shipped
client works against either. What a verb does is the runner's
(runner/embedded.py): this file moves JSON and checks the token.

`run/embed.json` (0600) says where the runner listens: {port, token, pid}.
Stdlib only."""
import hmac
import http.client
import json
import os
import secrets
import threading
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PREFIX = "/hive/embed/"
VERBS = ("open", "next", "tool", "may", "event", "watch", "done", "say", "close")
STATUS = "status"              # loopback only: the console asks it, the queen never serves it
MAX_BODY = 8 * 1024 * 1024     # this machine only: the queen has refused a body over 1 MiB
FILE = ("run", "embed.json")
FORWARD_S = 60.0               # over the longest wait a `next` or `watch` may ask for
TOOL_S = 600.0                 # a tool may work for minutes (a send that waits, a search)


class Refused(Exception):
    """An answer that is not a 200: `status` and what the app is told."""

    def __init__(self, status, error, **more):
        super().__init__(error)
        self.status = status
        self.payload = dict(more, error=error)


def _storable(value):
    """`value` with every lone surrogate replaced: JSON can carry one (Python
    makes them of a file name that is no UTF-8), and no store here can."""
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, list):
        return [_storable(v) for v in value]
    if isinstance(value, dict):
        return {_storable(k): _storable(v) for k, v in value.items()}
    return value


class _Handler(BaseHTTPRequestHandler):
    server_version = "cousin-embed"
    protocol_version = "HTTP/1.0"        # one exchange per connection (mcp_http's rule)

    def log_message(self, *args):        # the runner's stream is the log, not stderr
        pass

    def _json(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass                         # the app went away: the lease says so soon enough

    def do_GET(self):
        self._json(404, {"error": "not found"})

    def do_POST(self):
        # read before any refusal: a socket closed with unread data resets
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self._json(413, {"error": "body too large"})
            return
        raw = self.rfile.read(length) if length else b""
        given = self.headers.get("Authorization") or ""
        token = given[7:].strip() if given.startswith("Bearer ") else ""
        if not hmac.compare_digest(token.encode(), self.server.token.encode()):
            self._json(401, {"error": "unauthorized"})
            return
        verb = self.path[len(PREFIX):] if self.path.startswith(PREFIX) else None
        if verb not in VERBS + (STATUS,):
            self._json(404, {"error": "not found"})
            return
        try:
            body = _storable(json.loads(raw)) if raw.strip() else {}
        except (ValueError, RecursionError):
            self._json(400, {"error": "malformed JSON"})
            return
        if not isinstance(body, dict):
            self._json(400, {"error": "JSON body must be an object"})
            return
        try:
            self._json(200, self.server.serve(verb, body))
        except Refused as err:
            self._json(err.status, err.payload)
        except Exception as err:  # noqa: BLE001 - the wire needs a body
            self._json(500, {"error": "%s: %s" % (type(err).__name__, err)})


class Door:
    """The runner's HTTP end. `serve(verb, body)` answers a dict or raises
    `Refused`; it runs on the server's threads."""

    def __init__(self, home, serve):
        self.path = Path(home).joinpath(*FILE)
        self._serve = serve
        self._httpd = None

    def start(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        httpd.daemon_threads = True
        httpd.token, httpd.serve = secrets.token_urlsafe(32), self._serve
        self._httpd = httpd
        self.url = "http://127.0.0.1:%d" % httpd.server_address[1]
        self.token = httpd.token
        threading.Thread(target=httpd.serve_forever, name="cousin-embed-door",
                         kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"port": httpd.server_address[1], "token": self.token,
                       "pid": os.getpid()}, f)
        tmp.replace(self.path)

    def stop(self):
        httpd, self._httpd = self._httpd, None
        if httpd is None:
            return
        self.path.unlink(missing_ok=True)
        httpd.shutdown()
        httpd.server_close()


def is_embedded(home):
    """`[agent] runner` in this home's cousin.toml is `embedded`."""
    try:
        agent = tomllib.loads((Path(home) / "cousin.toml").read_text()).get("agent") or {}
    except (OSError, tomllib.TOMLDecodeError):
        return False
    return agent.get("runner") == "embedded"


def ask(home, verb, body=None, *, timeout=FORWARD_S):
    """One call to the runner of the cousin at `home`: (status, payload).
    503 when no runner listens: the app waits and tries again."""
    down = 503, {"error": "the cousin's runner is not running"}
    try:
        where = json.loads(Path(home).joinpath(*FILE).read_text())
        port, token = int(where["port"]), str(where["token"])
    except (OSError, ValueError, KeyError, TypeError):
        return down
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("POST", PREFIX + verb, body=json.dumps(body or {}),
                     headers={"Content-Type": "application/json",
                              "Authorization": "Bearer " + token})
        answer = conn.getresponse()
        status, raw = answer.status, answer.read()
    except (OSError, http.client.HTTPException) as err:
        if isinstance(err, TimeoutError):
            return 504, {"error": "the cousin's runner did not answer in %d s" % timeout}
        return down
    finally:
        conn.close()
    if status == 401:
        return down                  # another process has the port of a runner that died
    try:
        payload = json.loads(raw)
    except ValueError:
        return 502, {"error": "the cousin's runner answered no JSON"}
    return status, payload if isinstance(payload, dict) else {}


def forward(root, slug, verb, body):
    """The queen's side: the call of the app holding `slug`'s token, to
    that cousin's runner. (status, payload)."""
    home = Path(root) / "cousins" / slug
    if verb not in VERBS:
        return 404, {"error": "not found"}
    if not is_embedded(home):
        return 404, {"error": "no embedded cousin here by the name of this token"}
    return ask(home, verb, body, timeout=TOOL_S if verb == "tool" else FORWARD_S)
