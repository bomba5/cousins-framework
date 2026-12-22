"""A key goes to the origin it is for and nowhere else: a redirect to
another host never takes it along (keyed_http), at each place that sends
one."""
import http.server
import importlib.util
import json
import os
import pathlib
import tempfile
import threading
import types
import unittest
import urllib.request
from unittest import mock

from cousin_lib import accounts, hive, keyed_http, media, transcribe
from cousin_lib.console import proxy

_NODE_PY = (pathlib.Path(__file__).resolve().parents[1] / "templates" / "hive-node"
            / "cousin_node.py")


class _Server(http.server.BaseHTTPRequestHandler):
    """Answers a path in `moves` with a 302 there, any other with JSON,
    and keeps (path, Authorization) of every request."""

    def _serve(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        path = self.path.split("?")[0]
        self.server.seen.append((path, self.headers.get("Authorization")))
        target = self.server.moves.get(path)
        body = b"" if target else b'{"text": "hello", "ok": true}'
        self.send_response(302 if target else 200)
        if target:
            self.send_header("Location", target)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _serve

    def log_message(self, *args):
        pass


class KeyCase(unittest.TestCase):
    def setUp(self):
        self.home_server, self.other = self._server(), self._server()

    def _server(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), _Server)
        server.seen, server.moves = [], {}
        server.url = "http://127.0.0.1:%d" % server.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server


class TestTheOpener(KeyCase):
    def _open(self, path):
        request = urllib.request.Request(self.home_server.url + path,
                                         headers={"Authorization": "Bearer k"})
        with keyed_http.urlopen(request, timeout=5) as resp:
            return resp.read()

    def test_a_redirect_to_another_origin_goes_without_the_key(self):
        self.home_server.moves["/a"] = self.other.url + "/b"
        self.other.moves["/b"] = self.home_server.url + "/c"
        self._open("/a")
        self.assertEqual(self.other.seen, [("/b", None)])
        # and it does not come back with a redirect home
        self.assertEqual(self.home_server.seen, [("/a", "Bearer k"), ("/c", None)])

    def test_a_redirect_inside_the_origin_keeps_the_key(self):
        self.home_server.moves["/a"] = "/a/"
        self._open("/a")
        self.assertEqual(self.home_server.seen, [("/a", "Bearer k"), ("/a/", "Bearer k")])


class TestEveryKeySender(KeyCase):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        (self.root / "config").mkdir()
        (self.root / "config" / "k").write_text("k\n")
        env = mock.patch.dict(os.environ, {"FRAMEWORK_ROOT": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        self.url = self.home_server.url + "/go"
        (self.root / "config" / "media.toml").write_text("".join(
            '[%s]\nurl = "%s"\nkey_file = "config/k"\n' % (kind, self.url)
            for kind in ("image", "transcribe")))
        self.home_server.moves["/go"] = self.other.url + "/away"

    def _check(self, call):
        try:
            call()
        except Exception:  # noqa: BLE001 - only what reached the other host counts
            pass
        self.assertEqual(self.home_server.seen, [("/go", "Bearer k")])
        self.assertEqual(self.other.seen, [("/away", None)])

    def test_a_media_request(self):
        home = self.root / "cousins" / "wren"
        home.mkdir(parents=True)
        self._check(lambda: media.generate("image", "a ridge", home=home))

    def test_a_media_answers_url(self):
        answer = json.dumps({"data": [{"url": self.url}]}).encode()
        self._check(lambda: media._asset("image", {"url": self.url}, answer,
                                         "application/json", "k"))

    def test_a_transcription(self):
        self._check(lambda: transcribe.transcribe(b"OGG", "a.oga"))

    def test_the_hive_client(self):
        self._check(lambda: hive._client_call(self.home_server.url, "/go", "k"))

    def test_the_consoles_call_to_a_node(self):
        node = types.SimpleNamespace(slug="wren", chat_host="127.0.0.1", auth_token="k",
                                     chat_port=self.home_server.server_port)
        self._check(lambda: proxy._upstream(node, "/go"))

    def test_the_question_to_openrouter(self):
        account = types.SimpleNamespace(secret_value="k", secret_file="k", name="or")
        with mock.patch.object(accounts, "OPENROUTER_KEY_URL", self.url):
            self._check(lambda: accounts._openrouter_status(account))


class TestTheHiveNode(KeyCase):
    """cousin_node.py ships alone, so it has a redirect handler of its own."""

    def setUp(self):
        super().setUp()
        spec = importlib.util.spec_from_file_location("cousin_node_keys", _NODE_PY)
        self.node = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.node)
        self.queen = self.node.Hive(self.home_server.url, "k")
        self.calls = {
            "/hive/inbox": lambda: self.queen._call("/hive/inbox?since=0"),
            "/hive/msg": lambda: self.queen.post("/hive/msg", {}),
            "/hive/checkin": lambda: self.queen.checkin(port=1, name="n", role="r", version="v"),
        }

    def test_the_token_stays_with_the_queen(self):
        for path, call in self.calls.items():
            self.home_server.seen.clear()
            self.other.seen.clear()
            self.home_server.moves[path] = self.other.url + "/away"
            call()
            self.assertEqual(self.home_server.seen, [(path, "Bearer k")])
            self.assertEqual(self.other.seen, [("/away", None)], path)

    def test_a_redirect_at_the_queen_keeps_it(self):
        for path, call in self.calls.items():
            self.home_server.seen.clear()
            self.home_server.moves[path] = "/moved"
            call()
            self.assertEqual(self.home_server.seen, [(path, "Bearer k"), ("/moved", "Bearer k")])


if __name__ == "__main__":
    unittest.main()
