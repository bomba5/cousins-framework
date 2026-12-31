"""The chat routes for a runner cousin: no
chat server runs, so the console serves history, search, send, archive
and reactions itself over the cousin's `chat.db`, through
server/chat_api.py. Parity: each route returns what it returns when the
console forwards to an upstream chat server (a hive node's, here a test
double over the same API), for a chat.db the console did not create."""
import base64
import pathlib
import socket
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from cousin_lib.config import CousinConfig
from cousin_lib.console import proxy, router
from cousin_lib.server import chat_api
from cousin_lib.runner.inbox import Inbox
from tests._fakes import FakeChatUpstream as ChatServer


def _closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class RunnerProxyCase(unittest.TestCase):
    def setUp(self):
        router.clear()
        proxy.register()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        (self.root / "config").mkdir()
        self.home = self.root / "cousins" / "testa"
        self.home.mkdir(parents=True)

    def _toml(self, port, runner=None):
        agent = '[agent]\nrunner = "%s"\n' % runner if runner else ""
        (self.home / "cousin.toml").write_text(
            '[cousin]\nslug = "testa"\nname = "Testa"\n[chat]\nport = %d\n'
            '[operator]\nname = "Priya"\n%s' % (port, agent))

    def _req(self, query=None, body=None):
        return SimpleNamespace(root=self.root, query=query or {}, body=body or {})

    def _get(self, path, **query):
        return router.dispatch("GET", path, req=self._req(query=query))

    def _post(self, path, **body):
        return router.dispatch("POST", path, req=self._req(body=body))

    def _get_file(self, path, headers=None):
        req = self._req()
        req.headers = headers or {}
        return router.dispatch("GET", path, req=req)

    def _through_a_chat_server(self, calls):
        """Run `calls` through the proxy's upstream path (a chat server
        that creates the chat.db), then stop it; returns their answers."""
        self._toml(0)
        server = ChatServer(CousinConfig.load(self.home))
        server.start()
        try:
            self._toml(server.port)
            return calls()
        finally:
            server.stop()


class TestReading(RunnerProxyCase):
    def test_the_history_says_which_message_the_cousin_has_read(self):
        self._toml(_closed_port(), runner="fake")
        sent = [self._post("/api/chat/send", cousin="testa", user="Priya", message=m)[1]["id"]
                for m in ("one", "two")]
        inbox = Inbox(self.home)
        inbox.seen([inbox.claim()[0]["id"]])
        _, body = self._get("/api/messages", cousin="testa", user="Priya")
        self.assertEqual({k: v["state"] for k, v in body["reading"].items()},
                         {str(sent[0]): "seen", str(sent[1]): "waiting"})
        # a poll for changes carries it too: being read changes no message
        _, body = self._get("/api/messages", cousin="testa", user="Priya", changed=body["rev"])
        self.assertEqual((body["messages"], len(body["reading"])), ([], 2))


class TestParity(RunnerProxyCase):
    def test_every_read_answers_the_chat_servers_body(self):
        def calls():
            self._post("/api/chat/send", cousin="testa", user="Priya", message="the quokka ledger")
            self._post("/api/chat/send", cousin="testa", user="Priya", message="ferns")
            return (self._get("/api/messages", cousin="testa", user="Priya"),
                    self._get("/api/messages", cousin="testa", user="Priya", limit="1"),
                    self._get("/api/search", cousin="testa", q="quokka"),
                    self._get("/api/messages", cousin="testa", user="Priya", limit="ten"))
        via_server = self._through_a_chat_server(calls)
        self._toml(_closed_port(), runner="fake")       # now a runner cousin: nothing listens
        local = (self._get("/api/messages", cousin="testa", user="Priya"),
                 self._get("/api/messages", cousin="testa", user="Priya", limit="1"),
                 self._get("/api/search", cousin="testa", q="quokka"),
                 self._get("/api/messages", cousin="testa", user="Priya", limit="ten"))
        for _, body in local[:2]:       # a chat server on another machine has no inbox to ask
            self.assertEqual(body.pop("reading"), {})
        self.assertEqual(local, via_server)
        self.assertEqual(local[3], (400, {"error": "limit must be an integer"}))

    def test_archive_and_reactions_answer_the_chat_servers_body(self):
        def calls():
            ids = [self._post("/api/chat/send", cousin="testa", user="Priya",
                              message=m)[1]["id"] for m in ("a", "b", "c")]
            return ids, self._post("/api/chat/reactions", cousin="testa", message_id=ids[0],
                                   user="Priya", emoji="+1")
        (ids, reacted) = self._through_a_chat_server(calls)
        self._toml(_closed_port(), runner="fake")
        again = self._post("/api/chat/reactions", cousin="testa", message_id=ids[0],
                           user="Priya", emoji="+1")
        self.assertEqual(reacted[1]["op"], "added")
        self.assertEqual((again[0], again[1]["op"], again[1]["reactions"][0]["tap_count"]),
                         (200, "bumped", 2))
        self.assertEqual(self._post("/api/chat/archive", cousin="testa", user="Priya", keep=1),
                         (200, {"ok": True, "archived": 2}))


class TestRunnerSend(RunnerProxyCase):
    def setUp(self):
        super().setUp()
        self._toml(_closed_port(), runner="fake")

    def test_send_stores_the_row_and_queues_it_for_the_runner(self):
        status, body = self._post("/api/chat/send", cousin="testa", user="Priya",
                                  message="hello Testa")
        self.assertEqual(status, 200, body)
        self.assertEqual(set(body), {"ok", "id", "timestamp"})
        [row] = Inbox(self.home).open_rows("chat")
        self.assertEqual((row["thread_id"], row["body"], row["message_id"]),
                         ("operator:Priya", "hello Testa", body["id"]))
        _, hist = self._get("/api/messages", cousin="testa", user="Priya")
        self.assertEqual([m["message"] for m in hist["messages"]], ["hello Testa"])
        self.assertEqual(hist["cousin"], "testa")

    def test_a_tap_tells_the_runner(self):
        _, sent = self._post("/api/chat/send", cousin="testa", user="Priya", message="x")
        self._post("/api/chat/reactions", cousin="testa", message_id=sent["id"],
                   user="Priya", emoji="+1")
        [row] = Inbox(self.home).open_rows("reaction")
        self.assertIn("[fw-reaction] msg-id=%d" % sent["id"], row["body"])

    def test_a_bad_request_is_the_chat_servers_400(self):
        self.assertEqual(self._post("/api/chat/send", cousin="testa", user="Priya", message=""),
                         (400, {"error": "user and a non-empty message or an image are required"}))


def _gif(n):
    return "data:image/gif;base64," + base64.b64encode(b"GIF89a" + bytes([n])).decode()


_VOICE = b"OggS-voice-bytes"
_AUDIO = "data:audio/webm;codecs=opus;base64," + base64.b64encode(_VOICE).decode()


class TestRunnerPicturesAndVoice(RunnerProxyCase):
    """Several pictures and a voice message on one send: stored,
    delivered, projected as `attachments` with their kinds, and served."""

    def setUp(self):
        super().setUp()
        self._toml(_closed_port(), runner="fake")

    def test_the_history_shows_every_file_of_a_message_with_its_kind(self):
        with mock.patch.object(chat_api.speech, "transcribe",
                               lambda data, name, slug=None: "and a word"):
            status, sent = self._post("/api/chat/send", cousin="testa", user="Priya",
                                      message="three", images=[_gif(1), _gif(2)], audio=_AUDIO)
        self.assertEqual(status, 200, sent)
        _, plain = self._post("/api/chat/send", cousin="testa", user="Priya",
                              message="one", image=_gif(3))
        mid, base = sent["id"], "/api/chat/inbound/testa/"
        _, hist = self._get("/api/messages", cousin="testa", user="Priya")
        many, one = hist["messages"]
        self.assertEqual(many["message"], "three\n[voice message] and a word")
        self.assertEqual(many["attachments"], [
            {"url": base + "%d.gif" % mid, "kind": "image"},
            {"url": base + "%d.2.gif" % mid, "kind": "image"},
            {"url": base + "%d.voice.webm" % mid, "kind": "audio"}])
        self.assertEqual(many["attachment"], many["attachments"][0])
        # one picture is projected as it always was: no list
        self.assertEqual(one["attachment"], {"url": base + "%d.gif" % plain["id"], "kind": "image"})
        self.assertNotIn("attachments", one)
        [row, _] = Inbox(self.home).open_rows("chat")
        self.assertEqual([pathlib.Path(a).name for a in row["attachments"]],
                         ["%d.gif" % mid, "%d.2.gif" % mid, "%d.voice.webm" % mid])

    def test_the_inbound_route_serves_a_later_picture_and_the_voice_ranged(self):
        _, sent = self._post("/api/chat/send", cousin="testa", user="Priya",
                             images=[_gif(1), _gif(2)], audio=_AUDIO)
        mid = sent["id"]
        status, pic = self._get_file("/api/chat/inbound/testa/%d.2.gif" % mid)
        self.assertEqual((status, pic.content_type, b"".join(pic)),
                         (200, "image/gif", b"GIF89a\x02"))
        status, voice = self._get_file("/api/chat/inbound/testa/%d.voice.webm" % mid,
                                       headers={"Range": "bytes=0-3"})
        self.assertEqual((status, voice.content_type, b"".join(voice)),
                         (206, "audio/webm", _VOICE[:4]))
        for name in ("%d.1.gif" % mid, "%d.voice.gif" % mid, "%d.voice.exe" % mid,
                     "%d.x.webm" % mid):
            self.assertEqual(self._get_file("/api/chat/inbound/testa/" + name)[0], 404, name)

    def test_a_voice_message_over_the_cap_is_a_413_and_both_picture_fields_a_400(self):
        with mock.patch.object(chat_api, "MAX_AUDIO_BYTES", 8):
            status, body = self._post("/api/chat/send", cousin="testa", user="Priya",
                                      audio=_AUDIO)
        self.assertEqual((status, body), (413, {"error": "audio is over 0 MB"}))
        self.assertEqual(self._post("/api/chat/send", cousin="testa", user="Priya",
                                    image=_gif(1), images=[_gif(2)]),
                         (400, {"error": "send image or images, not both"}))
        self.assertEqual(Inbox(self.home).open_rows("chat"), [])


class TestTmuxCousinStillProxied(RunnerProxyCase):
    def test_a_tmux_cousin_with_no_server_is_a_502(self):
        self._toml(_closed_port())
        status, body = self._get("/api/messages", cousin="testa", user="Priya")
        self.assertEqual(status, 502, body)


if __name__ == "__main__":
    unittest.main()
