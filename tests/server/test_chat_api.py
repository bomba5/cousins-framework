"""The chat API as library calls (server/chat_api.py): what the console,
the Telegram bridge and cousin-chat call in-process (no cousin runs a
chat server of its own). Hermetic: a temp home, no server, no tmux."""
import base64
import http.server
import json
import os
import pathlib
import tempfile
import threading
import unittest
from unittest import mock

from cousin_lib import delivery
from cousin_lib.config import CousinConfig
from cousin_lib.media import MediaError
from cousin_lib.runner.inbox import Inbox
from cousin_lib.server import chat_api
from cousin_lib.server.storage import ChatStore
from tests._hermetic import HermeticCase

_PNG = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)).decode()


class ApiCase(HermeticCase):
    runner = None

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        (self.root / "config").mkdir()
        self.home = self.root / "cousins" / "wren"
        (self.home / "data").mkdir(parents=True)
        agent = '[agent]\nrunner = "%s"\n' % self.runner if self.runner else ""
        (self.home / "cousin.toml").write_text(
            '[cousin]\nslug = "wren"\nname = "Wren"\n[operator]\nname = "Priya"\n' + agent)
        self.config = CousinConfig.load(self.home)

    def _seed(self, *rows):
        store = ChatStore(chat_api.db_path(self.home))
        try:
            return [store.add_message(chat_user=u.lower(), user=u, message=m, msg_type=t)
                    for u, m, t in rows]
        finally:
            store.close()


class TestReads(ApiCase):
    def test_history_is_the_stores_thread_oldest_first(self):
        self._seed(("Priya", "one", "user"), ("Priya", "two", "user"), ("Sam", "other", "user"))
        out = chat_api.history(self.home, {"user": "Priya"})
        self.assertEqual([m["message"] for m in out["messages"]], ["one", "two"])
        self.assertEqual((out["total"], out["has_more"]), (2, False))
        self.assertEqual(out["messages"][0]["reactions"], [])

    def test_history_refuses_what_the_server_refuses(self):
        with self.assertRaisesRegex(chat_api.BadRequest, "^user is required$"):
            chat_api.history(self.home, {})
        with self.assertRaisesRegex(chat_api.BadRequest, "^limit must be an integer$"):
            chat_api.history(self.home, {"user": "Priya", "limit": "ten"})

    def test_changed_reads_the_change_log(self):
        self._seed(("Priya", "one", "user"))
        rev = chat_api.history(self.home, {"user": "Priya"})["rev"]
        new = self._seed(("Priya", "two", "user"))[0]["id"]
        out = chat_api.history(self.home, {"user": "Priya", "changed": str(rev)})
        self.assertEqual([m["id"] for m in out["messages"]], [new])
        self.assertEqual((out["gone"], out["total"]), ([], 2))
        with self.assertRaisesRegex(chat_api.BadRequest, "^changed must be an integer$"):
            chat_api.history(self.home, {"user": "Priya", "changed": "x"})

    def test_search_wraps_the_hits(self):
        self._seed(("Priya", "the quokka ledger", "user"), ("Priya", "ferns", "user"))
        out = chat_api.search(self.home, {"q": "quokka"})
        self.assertEqual([m["message"] for m in out["messages"]], ["the quokka ledger"])
        with self.assertRaisesRegex(chat_api.BadRequest, "^q is required$"):
            chat_api.search(self.home, {})


class TestWrites(ApiCase):
    def test_archive_keeps_the_newest(self):
        self._seed(("Priya", "a", "user"), ("Priya", "b", "user"), ("Priya", "c", "user"))
        self.assertEqual(chat_api.archive(self.home, {"user": "Priya", "keep": 1}),
                         {"ok": True, "archived": 2})
        with self.assertRaisesRegex(chat_api.BadRequest, "keep must be a non-negative integer"):
            chat_api.archive(self.home, {"user": "Priya", "keep": -1})

    def test_a_tap_notifies_and_a_remove_does_not(self):
        [row] = self._seed(("Wren", "hello", "wren"))
        said = []
        out = chat_api.react(self.home, {"message_id": row["id"], "user": "Priya",
                                         "emoji": "+1", "action": "tap"}, notify=said.append)
        self.assertEqual(out["op"], "added")
        chat_api.react(self.home, {"message_id": row["id"], "user": "Priya",
                                   "emoji": "+1", "action": "remove"}, notify=said.append)
        self.assertEqual(said, ["[fw-reaction] msg-id=%d emoji=+1 user=Priya tap_count=1 op=added"
                                % row["id"]])

    def test_send_stores_delivers_then_hooks(self):
        order = []
        with mock.patch.object(chat_api.chat_hooks, "on_message",
                               lambda *a, **k: order.append("hooks")):
            out = chat_api.send(self.config, {"user": "Priya", "message": "hi",
                                              "reply_to": {"id": 1}},
                                deliver=lambda **k: order.append(("deliver", k["message"])))
        self.assertEqual(order, [("deliver", "hi"), "hooks"])
        [stored] = chat_api.history(self.home, {"user": "Priya"})["messages"]
        self.assertEqual((stored["id"], stored["message"], json.loads(stored["reply_to"])),
                         (out["id"], "hi", {"id": 1}))
        self.assertEqual(set(out), {"ok", "id", "timestamp"})

    def test_send_refuses_an_empty_message(self):
        with self.assertRaisesRegex(chat_api.BadRequest,
                                    "^user and a non-empty message or an image are required$"):
            chat_api.send(self.config, {"user": "Priya", "message": ""})


class TestRunnerCousin(ApiCase):
    """A runner cousin: deliver() puts an inbox row; an image is handed on
    as its file, the path the envelope turns into an image block."""
    runner = "fake"

    def test_make_deliver_queues_the_message_on_the_operators_thread(self):
        out = chat_api.send(self.config, {"user": "Priya", "message": "hello Wren"},
                            deliver=chat_api.make_deliver(self.config))
        [row] = Inbox(self.home).open_rows("chat")
        self.assertEqual((row["thread_id"], row["sender"], row["body"], row["message_id"]),
                         ("operator:Priya", "Priya", "hello Wren", out["id"]))

    def _quote(self, reply_to, user="Priya", message="this one"):
        chat_api.send(self.config, {"user": user, "message": message, "reply_to": reply_to},
                      deliver=chat_api.make_deliver(self.config))
        return Inbox(self.home).open_rows("chat")[-1]["quote"]

    def test_a_reply_carries_the_message_it_answers(self):
        [asked] = self._seed(("Priya", "which name?\n\nI need one.", "wren"))
        # the words are the stored ones, not what the client says they were
        line = self._quote({"id": asked["id"], "user": "Someone", "snippet": "made up"})
        self.assertRegex(line, r'^\[in reply to #%d from \S+ at \d{4}-\d\d-\d\d \d\d:\d\d UTC:'
                               r' "which name\? I need one\."\]$' % asked["id"])

    def test_a_long_quote_is_cut(self):
        [asked] = self._seed(("Priya", "x" * 5000, "wren"))
        line = self._quote({"id": asked["id"]})
        self.assertTrue(line.endswith('x..."]'), line[-20:])
        self.assertLess(len(line), chat_api.QUOTE_CHARS + 100)

    def test_a_reply_never_quotes_another_persons_chat(self):
        [private] = self._seed(("Sam", "a secret", "user"))
        self.assertEqual(self._quote({"id": private["id"]}), "")
        [mine] = self._seed(("Priya", "a plan", "user"))
        self.assertEqual(self._quote({"id": mine["id"]}, user="Sam"), "")

    def test_the_operator_may_quote_a_peers_message(self):
        # the console shows the operator what a peer wrote to this cousin
        [said] = self._seed(("Testa", "the build is green", "user"))
        real = chat_api.delivery.thread_for_chat
        with mock.patch.object(chat_api.delivery, "thread_for_chat", lambda config, user, **k: (
                "peer:testa" if user.lower() == "testa" else real(config, user, **k))):
            self.assertIn('from Testa', self._quote({"id": said["id"]}))
            self.assertEqual(self._quote({"id": said["id"]}, user="Sam"), "")

    def test_a_reply_to_nothing_known_is_delivered_without_a_quote(self):
        for ref in ({"id": 999}, {"id": "x"}, {"id": 10**30}, {"id": float("inf")}, {},
                    "text", 7, [1], None):
            self.assertEqual(self._quote(ref), "", ref)

    def test_a_reply_put_again_after_a_crash_keeps_its_quote(self):
        [asked] = self._seed(("Priya", "which name?", "wren"))
        with self.assertRaises(KeyboardInterrupt):
            chat_api.send(self.config, {"user": "Priya", "message": "Wren",
                                        "reply_to": {"id": asked["id"]}},
                          deliver=mock.Mock(side_effect=KeyboardInterrupt))
        self.assertEqual(Inbox(self.home).open_rows("chat"), [])
        chat_api.redeliver_pending(self.config, older_than_s=-1)
        [row] = Inbox(self.home).open_rows("chat")
        self.assertIn('"which name?"', row["quote"])

    def test_an_image_is_delivered_as_its_file(self):
        seen = {}
        out = chat_api.send(self.config, {"user": "Priya", "message": "look",
                                          "image": "data:image/png;base64," + _PNG},
                            deliver=lambda **k: seen.update(k))
        [path] = seen["attachments"]
        self.assertEqual(path, str(self.home / "chat" / "inbound" / ("%d.png" % out["id"])))
        self.assertTrue(pathlib.Path(path).is_file())

    def test_a_picture_without_a_caption_is_sent(self):
        # the page lets a picture go with no text; the send took only text
        out = chat_api.send(self.config, {"user": "Priya",
                                          "image": "data:image/png;base64," + _PNG},
                            deliver=chat_api.make_deliver(self.config))
        [row] = Inbox(self.home).open_rows("chat")
        self.assertEqual((row["body"], row["message_id"]), ("", out["id"]))
        self.assertTrue((self.home / "chat" / "inbound" / ("%d.png" % out["id"])).is_file())
        [stored] = chat_api.history(self.home, {"user": "Priya"})["messages"]
        self.assertEqual(stored["message"], "")

    def test_a_caption_less_picture_that_does_not_decode_is_refused(self):
        # it would store an empty row and deliver nothing at all
        for image in ("not a data uri", "data:image/png;base64,***", "data:image/png;base64,"):
            with self.assertRaisesRegex(chat_api.BadRequest, "^image is not a decodable"):
                chat_api.send(self.config, {"user": "Priya", "image": image},
                              deliver=lambda **k: self.fail("delivered"))
        self.assertEqual(chat_api.history(self.home, {"user": "Priya"})["messages"], [])

    def test_an_image_that_is_not_a_string_is_a_400(self):
        for body in ({"user": "Priya", "image": True},
                     {"user": "Priya", "message": "hi", "image": {"x": 1}}):
            with self.assertRaisesRegex(chat_api.BadRequest, "^image must be a data:image"):
                chat_api.send(self.config, body, deliver=lambda **k: None)

    def test_storing_a_message_writes_no_last_user_msg_marker(self):
        # the marker was the legacy pane line's time baseline; nothing
        # reads it any more, so a stored message leaves no file behind
        chat_api.send(self.config, {"user": "Priya", "message": "hello Wren"},
                      deliver=lambda **k: None)
        self.assertFalse((self.home / "data" / ".last-user-msg").exists())

    def test_make_notify_queues_a_reaction(self):
        chat_api.make_notify(self.config)("[fw-reaction] msg-id=1 emoji=+1 user=Priya"
                                          " tap_count=1 op=added")
        [row] = Inbox(self.home).open_rows("reaction")
        self.assertEqual(row["thread_id"], "system")


def _gif(n):
    """A distinct small payload per picture, so their order can be told."""
    return "data:image/gif;base64," + base64.b64encode(b"GIF89a" + bytes([n])).decode()


_VOICE = b"OggS-voice-bytes"
_AUDIO = "data:audio/webm;codecs=opus;base64," + base64.b64encode(_VOICE).decode()


class TestSeveralPictures(ApiCase):
    """`images`: 1 to 10 pictures on one message, saved as <id>.<ext> and
    <id>.<n>.<ext>, delivered (and redelivered) in order."""
    runner = "fake"

    def _inbound(self, name):
        return str(self.home / "chat" / "inbound" / name)

    def test_every_picture_is_saved_and_delivered_in_order(self):
        seen = {}
        pics = [_gif(i) for i in range(1, 11)]       # ten, the most there may be
        out = chat_api.send(self.config, {"user": "Priya", "message": "look", "images": pics},
                            deliver=lambda **k: seen.update(k))
        mid = out["id"]
        want = [self._inbound("%d.gif" % mid)] + [self._inbound("%d.%d.gif" % (mid, n))
                                                  for n in range(2, 11)]
        self.assertEqual(seen["attachments"], want)
        self.assertEqual([pathlib.Path(p).read_bytes()[-1] for p in want], list(range(1, 11)))
        # the glob the redelivery sweep uses finds them all, in that order
        self.assertEqual(chat_api.inbound_files(self.home, mid), want)

    def test_a_caption_less_message_of_pictures_is_sent(self):
        out = chat_api.send(self.config, {"user": "Priya", "images": [_gif(1), _gif(2)]},
                            deliver=chat_api.make_deliver(self.config))
        [row] = Inbox(self.home).open_rows("chat")
        self.assertEqual((row["body"], row["attachments"]),
                         ("", [self._inbound("%d.gif" % out["id"]),
                               self._inbound("%d.2.gif" % out["id"])]))

    def test_image_and_images_together_are_refused(self):
        with self.assertRaisesRegex(chat_api.BadRequest, "^send image or images, not both$"):
            chat_api.send(self.config, {"user": "Priya", "message": "x", "image": _gif(1),
                                        "images": [_gif(2)]},
                          deliver=lambda **k: self.fail("delivered"))
        self.assertEqual(chat_api.history(self.home, {"user": "Priya"})["messages"], [])

    def test_more_than_ten_none_or_not_strings_are_refused(self):
        for images in ([_gif(i) for i in range(11)], [], "not a list", [_gif(1), 7]):
            with self.assertRaisesRegex(chat_api.BadRequest,
                                        "^images must be a list of 1 to 10 data:image"):
                chat_api.send(self.config, {"user": "Priya", "message": "x", "images": images},
                              deliver=lambda **k: self.fail("delivered"))
        self.assertEqual(chat_api.history(self.home, {"user": "Priya"})["messages"], [])

    def test_without_a_caption_every_picture_has_to_decode(self):
        with self.assertRaisesRegex(chat_api.BadRequest, "^image is not a decodable"):
            chat_api.send(self.config, {"user": "Priya", "images": [_gif(1), "nope"]},
                          deliver=lambda **k: self.fail("delivered"))

    def test_an_undelivered_message_takes_all_its_files_with_it(self):
        with self.assertRaises(chat_api.NotDelivered):
            chat_api.send(self.config, {"user": "Priya", "images": [_gif(1), _gif(2)],
                                        "audio": _AUDIO},
                          deliver=lambda **k: delivery.FAILED)
        self.assertEqual(list((self.home / "chat" / "inbound").iterdir()), [])
        self.assertEqual(chat_api.history(self.home, {"user": "Priya"})["messages"], [])

    def test_a_pending_row_is_redelivered_with_every_file_in_order(self):
        # the process died after the files were saved, before the put
        def crash(**k):
            raise SystemExit("killed")
        with mock.patch.object(chat_api.speech, "transcribe",
                               lambda data, name, slug=None: "hello"):
            with self.assertRaises(SystemExit):
                chat_api.send(self.config, {"user": "Priya", "message": "three",
                                            "images": [_gif(i) for i in range(1, 11)],
                                            "audio": _AUDIO}, deliver=crash)
        [stored] = chat_api.history(self.home, {"user": "Priya"})["messages"]
        mid = stored["id"]
        self.assertEqual(chat_api.redeliver_pending(self.config, older_than_s=0), [mid])
        [row] = Inbox(self.home).open_rows("chat")
        self.assertEqual(row["body"], "three\n[voice message] hello")
        self.assertEqual(row["attachments"],
                         [self._inbound("%d.gif" % mid)]
                         + [self._inbound("%d.%d.gif" % (mid, n)) for n in range(2, 11)]
                         + [self._inbound("%d.voice.webm" % mid)])


class _FakeSpeech(http.server.BaseHTTPRequestHandler):
    """A [transcribe] provider on loopback: answers {"text"} and keeps
    what it was sent."""
    answer = (200, b'{"text": " turn the heating down "}')
    last = None

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        type(self).last = {"body": raw, "auth": self.headers.get("Authorization")}
        status, body = type(self).answer
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class TestVoiceMessage(ApiCase):
    """`audio`: a recorded voice message, saved as <id>.voice.<ext>,
    transcribed before it is stored, and delivered with its file whether
    or not there is a transcript."""
    runner = "fake"

    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"FRAMEWORK_ROOT": str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    def _provider(self, extra=""):
        _FakeSpeech.answer = (200, b'{"text": " turn the heating down "}')
        _FakeSpeech.last = None
        server = http.server.HTTPServer(("127.0.0.1", 0), _FakeSpeech)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        (self.root / "config" / "media.toml").write_text(
            '[transcribe]\nurl = "http://127.0.0.1:%d/inference"\n%s'
            % (server.server_port, extra))

    def _send(self, body):
        out = chat_api.send(self.config, dict({"user": "Priya"}, **body),
                            deliver=chat_api.make_deliver(self.config))
        [row] = Inbox(self.home).open_rows("chat")
        [stored] = chat_api.history(self.home, {"user": "Priya"})["messages"]
        return out["id"], row, stored

    def test_the_transcript_is_the_message_and_the_audio_its_file(self):
        self._provider('key_file = "config/keys/{cousin}.key"\n')
        (self.root / "config" / "keys").mkdir()
        (self.root / "config" / "keys" / "wren.key").write_text("k-wren\n")
        mid, row, stored = self._send({"audio": _AUDIO})
        voice = self.home / "chat" / "inbound" / ("%d.voice.webm" % mid)
        self.assertEqual(voice.read_bytes(), _VOICE)
        self.assertEqual((row["body"], row["attachments"]),
                         ("[voice message] turn the heating down", [str(voice)]))
        # the operator reads the same text under the player
        self.assertEqual(stored["message"], "[voice message] turn the heating down")
        self.assertIn(_VOICE, _FakeSpeech.last["body"])
        self.assertIn(b'filename="voice.webm"', _FakeSpeech.last["body"])
        # the key named for this cousin, though the caller is not it
        self.assertEqual(_FakeSpeech.last["auth"], "Bearer k-wren")

    def test_typed_text_and_pictures_ride_with_the_voice(self):
        with mock.patch.object(chat_api.speech, "transcribe",
                               lambda data, name, slug=None: "and this one"):
            mid, row, stored = self._send({"message": "see these", "audio": _AUDIO,
                                           "images": [_gif(1), _gif(2)]})
        inbound = self.home / "chat" / "inbound"
        self.assertEqual(row["body"], "see these\n[voice message] and this one")
        self.assertEqual(stored["message"], row["body"])
        self.assertEqual(row["attachments"], [str(inbound / ("%d.gif" % mid)),
                                              str(inbound / ("%d.2.gif" % mid)),
                                              str(inbound / ("%d.voice.webm" % mid))])

    def test_no_provider_still_delivers_with_a_note(self):
        mid, row, stored = self._send({"message": "for later", "audio": _AUDIO})
        self.assertEqual(row["body"], "for later\n[voice message, not transcribed:"
                                      " no transcribe provider configured]")
        self.assertEqual(stored["message"], row["body"])
        self.assertEqual(row["attachments"],
                         [str(self.home / "chat" / "inbound" / ("%d.voice.webm" % mid))])

    def test_a_failing_provider_still_delivers_with_its_reason(self):
        self._provider()
        _FakeSpeech.answer = (500, b"model not loaded")
        mid, row, _ = self._send({"audio": _AUDIO})
        self.assertRegex(row["body"], r"^\[voice message, not transcribed: transcribe provider"
                                      r" http://127\.0\.0\.1:\d+/inference failed: HTTP 500"
                                      r" model not loaded\]$")
        self.assertEqual(len(row["attachments"]), 1)

    def test_silence_is_said_so(self):
        with mock.patch.object(chat_api.speech, "transcribe",
                               lambda data, name, slug=None: "  "):
            _, row, _ = self._send({"audio": _AUDIO})
        self.assertEqual(row["body"], "[voice message, not transcribed: nothing was heard]")

    def test_each_recorder_type_keeps_its_extension(self):
        with mock.patch.object(chat_api.speech, "transcribe",
                               mock.Mock(side_effect=MediaError("down"))):
            for mime, ext in (("audio/ogg;codecs=opus", "ogg"), ("audio/mp4", "m4a"),
                              ("audio/mpeg", "mp3"), ("audio/wav", "wav")):
                out = chat_api.send(self.config, {"user": "Priya", "audio": "data:%s;base64,%s"
                                                  % (mime, base64.b64encode(_VOICE).decode())},
                                    deliver=lambda **k: None)
                self.assertTrue((self.home / "chat" / "inbound"
                                 / ("%d.voice.%s" % (out["id"], ext))).is_file(), mime)

    def test_what_is_not_a_voice_message_is_refused_before_anything_is_stored(self):
        cases = (("data:image/png;base64," + _PNG, "^audio must be a data:audio/"),
                 ("data:audio/flac;base64,AAAA", "^audio must be a data:audio/"),
                 (True, "^audio must be a data:audio/"),
                 ("data:audio/webm;base64,***", "^audio is not a decodable"),
                 ("data:audio/webm;base64,", "^audio is not a decodable"))
        for audio, error in cases:
            with self.assertRaisesRegex(chat_api.BadRequest, error):
                chat_api.send(self.config, {"user": "Priya", "message": "x", "audio": audio},
                              deliver=lambda **k: self.fail("delivered"))
        self.assertEqual(chat_api.history(self.home, {"user": "Priya"})["messages"], [])

    def test_a_voice_message_over_the_cap_is_too_large(self):
        with mock.patch.object(chat_api, "MAX_AUDIO_BYTES", 8):
            with self.assertRaisesRegex(chat_api.TooLarge, "^audio is over"):
                chat_api.send(self.config, {"user": "Priya", "audio": _AUDIO},
                              deliver=lambda **k: self.fail("delivered"))
        self.assertTrue(issubclass(chat_api.TooLarge, chat_api.BadRequest))
        self.assertEqual(chat_api.history(self.home, {"user": "Priya"})["messages"], [])

    def test_a_voice_message_is_never_taken_for_a_login_code(self):
        with mock.patch.object(chat_api, "divert_login_code",
                               lambda *a: self.fail("checked as a login code")):
            _, row, _ = self._send({"message": "123456", "audio": _AUDIO})
        self.assertTrue(row["body"].startswith("123456\n[voice message"))


class TestAttachment(ApiCase):
    def test_an_attachment_is_never_a_read_marker(self):
        # the "[image attached -> Read <path>]" marker was the tmux pane
        # line's; every lane gets the saved file's path
        seen = {}
        out = chat_api.send(self.config, {"user": "Priya", "message": "look",
                                          "image": "data:image/png;base64," + _PNG},
                            deliver=lambda **k: seen.update(k))
        self.assertEqual(seen["attachments"], [str(self.home / "chat" / "inbound"
                                                   / ("%d.png" % out["id"]))])
        self.assertNotIn("context", seen)


if __name__ == "__main__":
    unittest.main()
