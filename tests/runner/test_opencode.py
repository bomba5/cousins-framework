"""OpencodeRunner against the fake `opencode serve`: the rendered config,
the server's environment (an allowlist), the bridge guard, the MCP check,
and turns: events, fold, a peer held, interrupt with requeue, the doubled
idle, auth, a reconnect's gap, stop. Never the opencode binary."""
import base64
import http.client
import itertools
import json
import os
import secrets
import shutil
import sqlite3
import stat
import sys
import urllib.parse
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

from cousin_lib import accounts
from cousin_lib.delivery import Item
from cousin_lib.runner import envelope, hooks, opencode, opencode_http, tools
from cousin_lib.runner.base import RunnerError
from cousin_lib.runner.opencode import OpencodeRunner
from cousin_lib.runner.opencode_http import OpencodeServer
from tests._hermetic import HermeticCase
from tests.runner._fake_opencode import FakeOpencode, load_plugin
from tests.runner._held import hold
from tests.runner._home import temp_home

FAKE_BIN = Path(__file__).with_name("_fake_opencode.py")
ENDPOINT = "http://127.0.0.1:11434/v1"


WAIT_S = 30.0   # a deadline, not a delay: _wait returns as soon as the condition holds


def _wait(pred, timeout=WAIT_S):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.02)
    return False


def _probe_mcp(config):
    """What opencode's GET /mcp would say: an MCP `initialize` against the
    URL and headers the rendered config names."""
    entry = (config.get("mcp") or {}).get("cousin") or {}
    try:
        parts = urlsplit(entry["url"])
        conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                                      "clientInfo": {"name": "fake", "version": "0"}}})
        conn.request("POST", parts.path, body=body,
                     headers=dict(entry.get("headers") or {}, **{
                         "Content-Type": "application/json",
                         "Accept": "application/json, text/event-stream"}))
        status = conn.getresponse().status
        conn.close()
    except (KeyError, OSError, http.client.HTTPException, TypeError):
        return {"cousin": {"status": "failed", "error": "unreachable"}}
    return {"cousin": {"status": "connected" if status == 200 else
                       "needs_auth" if status == 401 else "failed"}}


class FakeServer:
    """What server_factory returns: the fake on a fresh password, serving
    the config the runner rendered, its /mcp the result of a real MCP
    handshake with the runner's server (unless `mcp` is forced), standing
    in for the policy plugin as the factory's `plugin` mode says ("load",
    "fatal", "absent"; "unlisted" serves a config without the plugin).
    The factory's `merge` is deep-merged into the config the fake serves,
    as opencode merges a global file or a plugin dir over the rendered
    one (measured on 1.18.31: arrays concatenate, objects merge)."""

    def __init__(self, factory, kwargs):
        self.factory, self.kwargs = factory, kwargs
        self.fake = None
        self.url = self.password = None
        self.stopped = False

    def start(self):
        config = json.loads(Path(self.kwargs["config_path"]).read_text())
        if self.factory.merge:
            config = _merged(config, self.factory.merge)
        mode = self.factory.plugin
        if mode == "unlisted":
            config.pop("plugin", None)
        mcp = self.factory.mcp if self.factory.mcp is not None else _probe_mcp(config)
        if self.factory.shared is not None and self.factory.shared.fake is not None:
            self.fake = self.factory.shared.fake        # a restart on the same opencode store
            self.fake.mcp = mcp
            load_plugin(config, self.kwargs["env"], mode)
        else:
            self.fake = FakeOpencode(self.factory.scripts, password=secrets.token_urlsafe(8),
                                     config=config, mcp=mcp, providers=self.factory.providers,
                                     directory=str(self.kwargs["cwd"]),
                                     plugin_env=self.kwargs["env"], plugin_mode=mode,
                                     tokens=self.factory.tokens, cost=self.factory.cost).start()
            if self.factory.shared is not None:
                self.factory.shared.fake = self.fake
        self.url, self.password = self.fake.url, self.fake.password
        return self

    def alive(self):
        return self.fake is not None and not self.stopped

    def output(self):
        return ""

    def stop(self, timeout=5):
        self.stopped = True
        if self.fake is not None and self.factory.shared is None:
            self.fake.close()


def _merged(base, extra):
    """opencode's merge of a config source over another: objects merge key
    by key, arrays concatenate, anything else is replaced."""
    out = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merged(out[key], value)
        elif isinstance(value, list) and isinstance(out.get(key), list):
            out[key] = out[key] + value
        else:
            out[key] = value
    return out


class Factory:
    def __init__(self, scripts=(), *, mcp=None, shared=None, providers=None, plugin="load",
                 merge=None, tokens=None, cost=0):
        self.scripts, self.mcp, self.shared = list(scripts), mcp, shared
        self.providers, self.plugin, self.merge = providers, plugin, merge
        self.tokens, self.cost = tokens, cost
        self.calls, self.servers = [], []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        self.servers.append(FakeServer(self, kwargs))
        return self.servers[-1]

    @property
    def fake(self):
        return self.servers[-1].fake


class Shared:
    """One fake kept across two runners (a restart that finds its session)."""
    fake = None


def _op(body, who="priya"):
    return Item("operator:%s" % who, "chat", body, sender=who.capitalize())


def _result_append_fails_once(r):
    """The runner's first `result` append raises (a full disk, say): the
    rows it names must still close as its branch closes them."""
    real, said = r.stream.append, []

    def append(kind, payload):
        if kind == "result" and not said:
            said.append(payload)
            raise OSError("No space left on device")
        return real(kind, payload)
    r.stream.append = append
    return said


class OpencodeCase(HermeticCase):
    def home(self, *, model="local/m1", extra="", reply_gate=False, peer_gate=False):
        """A cousin on opencode. The reply and peer gates are off unless
        asked for: each sends a text-only answer back once, which would
        consume a script of its own in every test that is not about it."""
        home = temp_home(self, runner="opencode")
        self.root = home.parent.parent
        toml = (home / "cousin.toml").read_text()
        if model:
            toml += 'model = "%s"\n' % model
        if not reply_gate:
            toml += "reply_gate = false\n"
        if not peer_gate:
            toml += "peer_gate = false\n"
        (home / "cousin.toml").write_text(toml + extra)
        return home

    def account(self, **kw):
        fields = dict(endpoint=ENDPOINT, endpoint_model="m1")
        fields.update(kw)
        secret_file = fields.pop("secret_file", None)
        return accounts.Account("lab", "opencode", None, secret_file,
                                data_dir=self.root / ".secrets" / "accounts" / "lab.opencode",
                                **fields)

    def runner(self, scripts=(), *, factory=None, home=None, account=None, **kw):
        home = home or self.home()
        self.factory = factory or Factory(scripts)
        r = OpencodeRunner(home, server_factory=self.factory,
                           account=account or self.account(), **kw)
        self.addCleanup(lambda: r.stop(timeout=5))
        return r

    def started(self, r):
        r.start()
        self.assertTrue(_wait(lambda: r.opencode_session is not None or r.fatal), "no session")
        self.assertIsNone(r.fatal)
        return r

    def kinds(self, r):
        return [e["kind"] for e in r.events()]

    def payloads(self, r, kind):
        return [e["payload"] for e in r.events() if e["kind"] == kind]

    def states(self, r):
        """The states in the record. `r.state()` is ahead of it for a moment."""
        return [p["to"] for p in self.payloads(r, "state")]

    def outcome(self, r, receipt):
        row = r.inbox.get(receipt.inbox_id)
        return row["outcome"] if row and row["state"] == "done" else None

    def settled(self, r, receipt):
        """The row's outcome once the stream also holds the result that
        closed it. The runner closes the row first and appends the result
        after (as the SDK lane does), so a test that reads the stream must
        wait for this, not for the row alone."""
        out = self.outcome(r, receipt)
        if out is None:
            return None
        closed = [i for p in self.payloads(r, "result") for i in p.get("inbox_ids", [])]
        return out if receipt.inbox_id in closed else None

    def prompts(self):
        return [q for q in self.factory.fake.requests if q["path"].endswith("/prompt_async")]

    def release_once_queued(self, r, receipt):
        """End the running turn's HOLD once `receipt`'s prompt is queued
        behind it (the server echoed it), so the run goes on into it however
        slow the host: a fold that never races the turn's own end."""
        self.assertTrue(_wait(lambda: any(e.get("echo_of") == receipt.inbox_id
                                          for e in self.payloads(r, "user"))))
        self.factory.fake.release()


class TestPromptParts(OpencodeCase):
    """What a prompt carries beside its text: the row's images, the effort."""
    PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 16

    def model(self, **kw):
        return [{"id": "local", "models": {"m1": kw}}]

    def test_an_image_is_sent_as_a_file_part_beside_its_name(self):
        r = self.started(self.runner([[("text", "seen")]]))
        shot, notes = self.root / "shot.png", self.root / "notes.txt"
        shot.write_bytes(self.PNG)
        notes.write_text("x")
        a = r.enqueue(Item("operator:priya", "chat", "look", sender="Priya",
                           attachments=(str(shot), str(notes), str(self.root / "gone.png"))))
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        text, *files = self.prompts()[0]["body"]["parts"]
        self.assertTrue(text["text"].endswith(
            "[image: shot.png]\n[attachment: notes.txt]\n[attachment: gone.png]"), text)
        self.assertEqual([(f["type"], f["mime"], f["filename"]) for f in files],
                         [("file", "image/png", "shot.png")])
        self.assertEqual(base64.b64decode(files[0]["url"].split("base64,", 1)[1]), self.PNG)

    def test_an_image_too_large_to_inline_goes_by_its_path_alone(self):
        r = self.started(self.runner([[("text", "ok")]]))
        big = self.root / "big.png"
        big.write_bytes(self.PNG)
        with mock.patch.object(envelope, "INLINE_IMAGE_MAX_BYTES", 8):
            a = r.enqueue(Item("operator:priya", "chat", "look", sender="Priya",
                               attachments=(str(big),)))
            self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        parts = self.prompts()[0]["body"]["parts"]
        self.assertEqual(len(parts), 1)
        self.assertIn("Read %s" % big, parts[0]["text"])

    def shot(self, r, text="look"):
        path = self.root / "shot.png"
        path.write_bytes(self.PNG)
        return r.enqueue(Item("operator:priya", "chat", text, sender="Priya",
                              attachments=(str(path),)))

    def stored(self, r):
        """Each user message opencode holds: its last line, and whether it has a picture."""
        return [(m["parts"][0]["text"].rpartition("\n")[2], len(m["parts"]) > 1)
                for m in self.factory.fake._messages[r.opencode_session]
                if m["info"]["role"] == "user"]

    NO_IMAGE = "[You do not see the pictures: sending them failed. APIError: this model takes no images]"
    BROKEN = "[You do not see the pictures: sending them failed." \
             " UnknownError: ImageDecodeError: Image could not be decoded]"

    def test_a_message_whose_picture_is_refused_goes_again_without_it(self):
        r = self.started(self.runner([[("NO_IMAGES",)], [("NO_IMAGES",), ("text", "words only")]]))
        a = self.shot(r)
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        first, second = [p["body"]["parts"] for p in self.prompts()]
        self.assertEqual([p["type"] for p in first], ["text", "file"])
        self.assertEqual([p["type"] for p in second], ["text"])
        self.assertTrue(second[0]["text"].endswith("[image: shot.png]\n" + self.NO_IMAGE))
        self.assertEqual(self.stored(r), [(self.NO_IMAGE, False)])
        self.assertEqual([(p["requeued"], p["inbox_ids"]) for p in self.payloads(r, "result")],
                         [([a.inbox_id], []), ([], [a.inbox_id])])

    def test_a_message_that_waited_beside_it_goes_again_too(self):
        r = self.started(self.runner([[("HOLD",), ("NO_IMAGES",)], [("NO_IMAGES",), ("text", "one")],
                                      [("NO_IMAGES",), ("text", "two")]]))
        a = r.enqueue(_op("words"))
        self.assertTrue(_wait(lambda: self.payloads(r, "user")))
        b = self.shot(r)
        self.release_once_queued(r, b)
        self.assertTrue(_wait(lambda: self.settled(r, a) == self.settled(r, b) == "delivered"))
        self.assertEqual(sorted(self.stored(r)), sorted([("words", False), (self.NO_IMAGE, False)]))

    def test_what_the_model_already_acted_on_is_not_run_again(self):
        r = self.started(self.runner([
            [("tool", "bash", {"command": "date"}, "now"), ("HOLD",), ("NO_IMAGES",)],
            [("NO_IMAGES",), ("text", "two")]]))
        a = r.enqueue(_op("run it"))
        self.assertTrue(_wait(lambda: self.payloads(r, "tool_result")))
        b = self.shot(r)
        self.release_once_queued(r, b)
        self.assertTrue(_wait(lambda: self.settled(r, b) == "delivered"))
        self.assertEqual(self.outcome(r, a), "failed")
        self.assertEqual(self.stored(r), [("run it", False), (self.NO_IMAGE, False)])

    def test_a_picture_an_earlier_turn_left_fails_no_later_message(self):
        """An interrupt before the provider was asked leaves it in the session."""
        r = self.started(self.runner([[("HANG",)], [("NO_IMAGES",)], [("NO_IMAGES",), ("text", "ok")]]))
        a = self.shot(r)
        self.assertTrue(_wait(lambda: self.payloads(r, "user")))
        r.interrupt()
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        self.assertEqual([picture for _, picture in self.stored(r)], [True])
        b = r.enqueue(_op("hello"))
        self.assertTrue(_wait(lambda: self.settled(r, b) == "delivered"))
        # its words stay, and the stream says what went
        self.assertEqual(self.stored(r), [("[image: shot.png]", False), ("hello", False)])
        self.assertEqual([(p["again"], p["error"]) for p in self.payloads(r, "system")
                          if p["subtype"] == "pictures_left_out"],
                         [(False, "APIError: this model takes no images")])

    def broken(self, r):
        path = self.root / "broken.png"
        path.write_bytes(b"not a picture")
        return r.enqueue(Item("operator:priya", "chat", "see", sender="Priya",
                              attachments=(str(path),)))

    def test_a_picture_opencode_cannot_decode_costs_nobody_a_turn(self):
        r = self.started(self.runner([[("HOLD",), ("text", "one")], [("text", "two")],
                                      [("text", "three")]]))
        a = r.enqueue(_op("words"))
        self.assertTrue(_wait(lambda: self.payloads(r, "user")))
        b = self.broken(r)
        self.release_once_queued(r, b)
        self.assertTrue(_wait(lambda: self.settled(r, a) == self.settled(r, b) == "delivered"))
        c = self.broken(r)                          # and alone in its run
        self.assertTrue(_wait(lambda: self.settled(r, c) == "delivered"))
        self.assertEqual(self.stored(r), [("words", False), (self.BROKEN, False), (self.BROKEN, False)])

    def test_two_of_them_close_together_are_both_answered(self):
        """The first one's error is settled at once: waited for, it would be
        taken for the second one's, and the second's own be lost."""
        r = self.started(self.runner([[("text", "one")], [("text", "two")]]))
        a = self.broken(r)
        self.assertTrue(_wait(lambda: self.prompts()))
        b = self.broken(r)
        self.assertTrue(_wait(lambda: self.settled(r, a) == self.settled(r, b) == "delivered"))
        self.assertEqual(self.stored(r), [(self.BROKEN, False)] * 2)

    def test_it_goes_again_once(self):
        r = self.started(self.runner([[("FAIL", "APIError", "down")], [("FAIL", "APIError", "down")]]))
        a = self.shot(r)
        self.assertTrue(_wait(lambda: self.settled(r, a) == "failed"))
        self.assertEqual(len(self.prompts()), 2)

    def test_a_turn_that_did_something_is_not_run_again(self):
        r = self.started(self.runner([[("tool", "bash", {"command": "date"}, "now"),
                                       ("FAIL", "APIError", "down")]]))
        a = self.shot(r)
        self.assertTrue(_wait(lambda: self.settled(r, a) == "failed"))
        self.assertEqual(len(self.prompts()), 1)

    def test_the_effort_is_the_prompts_variant(self):
        r = self.started(self.runner(home=self.home(extra='effort = "high"\n'), factory=Factory(
            [[("text", "ok")]], providers=self.model(variants={"low": {}, "high": {}}))))
        a = r.enqueue(_op("think"))
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        self.assertEqual(self.prompts()[0]["body"]["variant"], "high")

    def test_an_effort_the_model_has_not_is_said_and_not_sent(self):
        """opencode drops a variant it does not know without a word."""
        r = self.started(self.runner(home=self.home(extra='effort = "max"\n'), factory=Factory(
            [[("text", "ok")]], providers=self.model(variants={"low": {}, "high": {}}))))
        a = r.enqueue(_op("think"))
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        self.assertNotIn("variant", self.prompts()[0]["body"])
        self.assertEqual([p for p in self.payloads(r, "system") if p["subtype"] == "effort_off"],
                         [{"subtype": "effort_off", "effort": "max", "model": "local/m1",
                           "has": ["high", "low"]}])

    def test_the_providers_are_loaded_before_the_first_prompt(self):
        """An interrupt while opencode loads them, at the first prompt,
        breaks the load for the server's life."""
        r = self.started(self.runner([[("text", "ok")]]))
        self.assertIn("/config/providers", [q["path"] for q in self.factory.fake.requests])
        a = r.enqueue(_op("hello"))
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))

    def test_a_model_list_that_did_not_come_is_asked_for_again(self):
        real, asked = OpencodeRunner._model_info, []

        def info(runner, timeout=None):
            asked.append(1)
            return None if len(asked) <= 2 else real(runner)
        with mock.patch.object(OpencodeRunner, "_model_info", info):
            r = self.started(self.runner(home=self.home(extra='effort = "max"\n'), factory=Factory(
                [[("text", "ok")]], providers=self.model(variants={"high": {}}))))
            self.assertEqual(r._variant, "max")
            a = r.enqueue(_op("think"))
            self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        self.assertNotIn("variant", self.prompts()[0]["body"])
        self.assertEqual([p["has"] for p in self.payloads(r, "system")
                          if p["subtype"] == "effort_off"], [["high"]])

    def test_an_effort_that_is_none_stops_the_start(self):
        with self.assertRaisesRegex(RunnerError, "effort must be one of"):
            self.runner(home=self.home(extra='effort = "ultra"\n'))


class TestNoAnswer(OpencodeCase):
    """A turn opencode ends before the model was asked is not `delivered`."""

    def test_the_error_that_follows_the_idle_fails_the_row(self):
        r = self.started(self.runner([
            [("NO_ANSWER", "UnknownError", "Error: All fibers interrupted without error")],
            [("text", "two")]]))
        a = r.enqueue(_op("hello"))
        self.assertTrue(_wait(lambda: self.settled(r, a) == "failed"))
        self.assertIn("All fibers interrupted", self.payloads(r, "result")[0]["error"])
        b = r.enqueue(_op("again"))
        self.assertTrue(_wait(lambda: self.settled(r, b) == "delivered"))

    def test_with_no_error_it_says_there_was_no_answer(self):
        r = self.runner([[("NO_ANSWER", None, None)]])
        r.error_grace_s = 0.3
        self.started(r)
        a = r.enqueue(_op("hello"))
        self.assertTrue(_wait(lambda: self.settled(r, a) == "failed"))
        self.assertEqual(self.payloads(r, "result")[0]["error"],
                         "opencode ended the turn without an answer")

    def test_an_earlier_turns_late_idle_ends_nothing(self):
        r = self.runner([[("PREP", 1.0), ("text", "slow")]])
        r.error_grace_s = 0.3
        self.started(r)
        a = r.enqueue(_op("hello"))
        self.assertTrue(_wait(lambda: self.payloads(r, "user")))
        fake = self.factory.fake
        with fake._lock:
            fake._idle(r.opencode_session)
            fake._status(r.opencode_session, "busy")
        self.assertTrue(_wait(lambda: self.settled(r, a) is not None))
        self.assertEqual((self.outcome(r, a), [p["text"] for p in self.payloads(r, "text")]),
                         ("delivered", ["slow"]))

    def test_what_follows_a_compaction_is_the_same_turns(self):
        """opencode compacts by itself and goes on under a message of its
        own; the summary is no answer."""
        r = self.started(self.runner([[
            ("text", "before"), ("COMPACTED", "a summary"),
            ("tool", "bash", {"command": "date"}, "now"), ("text", "after")]]))
        a = r.enqueue(_op("hello"))
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        # up to its result: the rollover a compaction asks for prompts again after it
        turn = list(itertools.takewhile(lambda e: e["kind"] != "result", r.events()))
        self.assertEqual([e["payload"]["text"] for e in turn if e["kind"] == "text"],
                         ["before", "after"])
        self.assertEqual(sum(e["kind"] == "tool" for e in turn), 1)

    def test_a_prompt_that_goes_back_is_in_the_session_once(self):
        r = self.started(self.runner([[("HANG",)], [("text", "two")]]))
        a = r.enqueue(_op("first"))
        self.assertTrue(_wait(lambda: self.payloads(r, "user")))
        b = r.enqueue(_op("second"))
        self.assertTrue(_wait(lambda: len(self.payloads(r, "user")) == 2))
        r.interrupt()
        self.assertTrue(_wait(lambda: self.settled(r, a) == self.settled(r, b) == "delivered"))
        asked = [m["parts"][0]["text"].rpartition("\n")[2]
                 for m in self.factory.fake._messages[r.opencode_session] if m["info"]["role"] == "user"]
        self.assertEqual(asked, ["first", "second"])

    def test_a_picture_that_waited_behind_a_cut_turn_goes_again_with_it(self):
        r = self.started(self.runner([[("HANG",)], [("text", "seen")]], idle_timeout_s=1.0))
        a = r.enqueue(_op("first"))
        self.assertTrue(_wait(lambda: self.payloads(r, "user")))
        shot = self.root / "shot.png"
        shot.write_bytes(TestPromptParts.PNG)
        b = r.enqueue(Item("operator:priya", "chat", "look", sender="Priya", attachments=(str(shot),)))
        self.assertTrue(_wait(lambda: self.settled(r, b) == "delivered", 10))
        self.assertEqual(self.outcome(r, a), "failed")
        self.assertEqual([[p["type"] for p in q["body"]["parts"]] for q in self.prompts()],
                         [["text"], ["text", "file"], ["text", "file"]])
        self.assertEqual(sum(m["info"]["role"] == "user" for m in
                             self.factory.fake._messages[r.opencode_session]), 2)
        self.assertNotIn("pictures_left_out", [p["subtype"] for p in self.payloads(r, "system")])


class TestUsageLimit(OpencodeCase):
    """opencode waits out a provider's refusal inside the turn."""

    def test_a_usage_limit_is_rate_limited_until_opencode_asks_again(self):
        r = self.started(self.runner([[("RETRY", 0.6, "Rate limit reached for m1"),
                                       ("text", "back")]]))
        a = r.enqueue(_op("hello"))
        self.assertTrue(_wait(lambda: r.state() == "rate_limited"))
        self.assertIsNone(self.outcome(r, a))
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        self.assertTrue(_wait(lambda: self.states(r)[-1] == "idle"))
        self.assertEqual(self.states(r)[-4:], ["running", "rate_limited", "running", "idle"])

    def test_a_fault_of_the_provider_is_not_a_usage_limit(self):
        r = self.started(self.runner([[("RETRY", 0.2, "Provider is overloaded"), ("text", "back")]]))
        a = r.enqueue(_op("hello"))
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        self.assertNotIn("rate_limited", self.states(r))

    def test_the_wait_is_no_stalled_stream(self):
        r = self.started(self.runner([[("RETRY", 1.5, "quota exceeded"), ("text", "back")]],
                                     idle_timeout_s=0.7))
        a = r.enqueue(_op("hello"))
        self.assertTrue(_wait(lambda: self.settled(r, a) is not None))
        self.assertEqual(self.outcome(r, a), "delivered")

    def test_an_interrupt_ends_the_wait(self):
        r = self.started(self.runner([[("RETRY", 30, "Too Many Requests"), ("text", "never")]]))
        a = r.enqueue(_op("hello"))
        self.assertTrue(_wait(lambda: r.state() == "rate_limited"))
        self.assertTrue(r.interrupt())
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        self.assertTrue(_wait(lambda: r.state() == "idle"))


class TestConfig(OpencodeCase):
    def test_the_rendered_config_disables_opencodes_own_provider_and_names_the_model(self):
        """Opencode's hosted provider off, the model named,
        the runner's MCP server the only one, on the rendered file only."""
        r = self.started(self.runner(home=self.home(extra='small_model = "local/m1-mini"\n')))
        path = Path(self.factory.calls[0]["config_path"])
        self.assertEqual(path, r.account.data_dir / "opencode.runner.json")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        config = json.loads(path.read_text())
        self.assertEqual(config, self.factory.fake.config)       # what the server was given
        self.assertEqual(config["disabled_providers"], ["opencode"])
        self.assertEqual((config["model"], config["small_model"]), ("local/m1", "local/m1-mini"))
        self.assertIs(config["autoupdate"], False)
        self.assertEqual(config["share"], "disabled")
        self.assertEqual(config["permission"], {"*": "allow", "skill": {"*": "deny"}})
        self.assertEqual(config["plugin"], [opencode.PLUGIN.as_uri()])
        self.assertTrue(config["plugin"][0].endswith("/plugins/opencode/cousin-policy.js"))
        self.assertEqual(config["mcp"], {"cousin": {
            "type": "remote", "url": r._mcp.url,
            "headers": {"Authorization": "Bearer %s" % r._mcp.token}}})
        # not the subscription bridge's port; a substring check failed on a
        # random port such as 34567
        self.assertNotEqual(urllib.parse.urlsplit(r._mcp.url).port, 3456)
        self.assertEqual(config["provider"], {"local": {
            "npm": "@ai-sdk/openai-compatible", "name": "local endpoint (lab)",
            "options": {"baseURL": ENDPOINT}, "models": {"m1": {"name": "m1"}}}})
        self.assertNotIn("enabled_providers", config)
        self.assertEqual(sorted(config), sorted(["$schema", "model", "small_model",
                                                 "disabled_providers", "autoupdate", "share",
                                                 "permission", "plugin", "mcp", "provider", "skills"]))
        self.assertEqual(self.factory.fake.mcp, {"cousin": {"status": "connected"}})

    def test_an_endpoint_key_is_referenced_by_file_never_inlined(self):
        self.home()
        key = self.root / ".secrets" / "accounts" / "hub.key"
        key.parent.mkdir(parents=True, exist_ok=True)
        key.write_text("hub-secret-key\n")
        config = opencode.render_config(
            self.account(secret_file=key), model="local/qwen3-coder",
            small_model="local/qwen3-coder", mcp_url="http://127.0.0.1:9/mcp", mcp_token="t")
        options = config["provider"]["local"]["options"]
        self.assertEqual(options["apiKey"], "{file:%s}" % key.resolve())
        self.assertNotIn("hub-secret-key", json.dumps(config))
        plain = opencode.render_config(
            self.account(), model="local/qwen3-coder", small_model="local/qwen3-coder",
            mcp_url="http://127.0.0.1:9/mcp", mcp_token="t")
        self.assertNotIn("apiKey", plain["provider"]["local"]["options"])

    def test_a_providers_account_is_enabled_by_name_with_no_provider_block(self):
        self.home()
        config = opencode.render_config(
            self.account(endpoint=None, endpoint_model=None, providers=("openai", "mistral")),
            model="openai/gpt-x", small_model="openai/gpt-x", mcp_url="http://127.0.0.1:9/mcp",
            mcp_token="t")
        self.assertEqual(config["enabled_providers"], ["openai", "mistral"])
        self.assertEqual(config["disabled_providers"], ["opencode"])
        self.assertNotIn("provider", config)

    def test_an_account_that_names_opencode_keeps_its_hosted_service_on(self):
        """The free models are opencode/<model> on opencode's own
        service, which is on only when the account names it."""
        self.home()
        config = opencode.render_config(
            self.account(endpoint=None, endpoint_model=None, providers=("opencode",)),
            model="opencode/big-pickle", small_model="opencode/big-pickle",
            mcp_url="http://127.0.0.1:9/mcp", mcp_token="t")
        self.assertEqual(config["enabled_providers"], ["opencode"])
        self.assertEqual(config["disabled_providers"], [])

    def test_the_model_is_required(self):
        with self.assertRaises(RunnerError) as err:
            self.runner(home=self.home(model=None))
        self.assertIn("[agent] model is required", str(err.exception))
        for model, needle in (("m1", "<provider>/<model>"),
                              ("openai/gpt-x", "rendered as provider 'local'")):
            with self.subTest(model=model), self.assertRaises(RunnerError) as err:
                self.runner(home=self.home(model=model))
            self.assertIn(needle, str(err.exception))
        with self.assertRaises(RunnerError) as err:
            self.runner(home=self.home(model="mistral/big"),
                        account=self.account(endpoint=None, endpoint_model=None,
                                             providers=("openai",)))
        self.assertIn("holds keys for openai only", str(err.exception))

    def test_a_claude_account_never_reaches_the_opencode_lane(self):
        home = self.home()
        with self.assertRaises(RunnerError) as err:
            OpencodeRunner(home, server_factory=Factory(),
                           account=accounts.Account(accounts.HOST, "claude-login", None, None,
                                                    implicit=True))
        self.assertIn('runs on a kind = "opencode" or "openrouter" account only', str(err.exception))

    def test_the_binary_is_named_by_the_cousin_then_the_image_then_path(self):
        self.assertEqual(opencode.opencode_bin({"opencode_bin": "/opt/a"},
                                               {"COUSIN_OPENCODE_BIN": "/opt/b"}), "/opt/a")
        self.assertEqual(opencode.opencode_bin({}, {"COUSIN_OPENCODE_BIN": "/opt/b"}), "/opt/b")
        self.assertEqual(opencode.opencode_bin({}, {}), "opencode")


class TestEnvironment(OpencodeCase):
    PLANTED = {"OPENCODE_CONFIG_CONTENT": '{"plugin": ["x"]}', "OPENCODE_CONFIG_DIR": "/x",
               "OPENCODE_SERVER_USERNAME": "mallory", "OPENCODE_AUTH_CONTENT": "{}",
               "OPENCODE_PERMISSION": "{}", "ANTHROPIC_API_KEY": "sk-ant-wren",
               "OPENAI_API_KEY": "sk-wren", "CLAUDE_CODE_OAUTH_TOKEN": "tok",
               "HOME": "/srv/elsewhere", "XDG_DATA_HOME": "/elsewhere"}

    def test_the_server_environment_is_an_allowlist(self):
        for name, value in dict(self.PLANTED, LANG="C.UTF-8", LC_ALL="C.UTF-8",
                                TZ="UTC").items():
            os.environ[name] = value
        r = self.started(self.runner())
        env = self.factory.calls[0]["env"]
        data = r.account.data_dir
        self.assertEqual(env["HOME"], str(data))
        for var, sub in accounts.XDG_DIRS:
            self.assertEqual(env[var], str(data / sub))
        self.assertEqual((env["LANG"], env["LC_ALL"], env["TZ"]), ("C.UTF-8", "C.UTF-8", "UTC"))
        self.assertEqual(env["PATH"], os.environ["PATH"])
        self.assertEqual((env["COUSIN_HOME"], env["FRAMEWORK_ROOT"]), (str(r.home), str(r.root)))
        for name in self.PLANTED:
            if name not in ("HOME", "XDG_DATA_HOME"):
                self.assertNotIn(name, env)
        self.assertNotIn("OPENCODE_DISABLE_MODELS_FETCH", env)       # allowed by default
        # what OpencodeServer then gives the child: the switches, nothing planted
        srv = OpencodeServer("opencode", **{k: v for k, v in self.factory.calls[0].items()
                                            if k != "argv0"})
        srv.password, srv.marker = "pw", "m"
        child = srv.child_env()
        for name in ("OPENCODE_DISABLE_AUTOUPDATE", "OPENCODE_DISABLE_SHARE",
                     "OPENCODE_DISABLE_CLAUDE_CODE", "OPENCODE_DISABLE_PROJECT_CONFIG",
                     "OPENCODE_DISABLE_EXTERNAL_SKILLS"):
            self.assertEqual(child[name], "1")
        self.assertEqual(sorted(set(child) - set(env)), sorted([
            "COUSIN_OPENCODE_START", "OPENCODE_CONFIG", "OPENCODE_DISABLE_AUTOUPDATE", "OPENCODE_DISABLE_CLAUDE_CODE",
            "OPENCODE_DISABLE_EXTERNAL_SKILLS", "OPENCODE_DISABLE_PROJECT_CONFIG", "OPENCODE_DISABLE_SHARE",
            "OPENCODE_SERVER_PASSWORD"]))

    def test_models_fetch_off_is_a_cousin_setting(self):
        r = self.runner(home=self.home(extra="opencode_models_fetch = false\n"))
        env = opencode.server_env(r.account, r.root, home=r.home, models_fetch=r.models_fetch)
        self.assertEqual(env["OPENCODE_DISABLE_MODELS_FETCH"], "1")

    def test_planted_variables_never_reach_the_child(self):
        """End to end through the real OpencodeServer and a fake `opencode`
        binary ([agent] opencode_bin) that records its own environment."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        dump = Path(tmp.name) / "env.json"
        binary = Path(tmp.name) / "opencode"
        binary.write_text('#!/bin/sh\n"%s" -c \'import json, os, sys; json.dump(dict(os.environ),'
                          ' open(sys.argv[1], "w"))\' "%s"\nexec "%s" "%s" "$@"\n'
                          % (sys.executable, dump, sys.executable, FAKE_BIN))
        binary.chmod(0o755)
        for name, value in self.PLANTED.items():
            os.environ[name] = value
        home = self.home(extra='opencode_bin = "%s"\n' % binary)
        r = OpencodeRunner(home, account=self.account(), health_timeout_s=20)
        r.mcp_timeout_s = 0.5
        self.addCleanup(lambda: r.stop(timeout=5))
        r.start()
        self.assertTrue(_wait(lambda: r.fatal is not None))
        self.assertIn("cousin MCP server absent", r.fatal)   # the fake binary serves no MCP
        seen = json.loads(dump.read_text())
        for name in self.PLANTED:
            if name not in ("HOME", "XDG_DATA_HOME"):
                self.assertNotIn(name, seen)
        self.assertEqual(seen["HOME"], str(r.account.data_dir))
        self.assertEqual(seen["OPENCODE_CONFIG"], str(r.account.data_dir / "opencode.runner.json"))
        self.assertTrue(_wait(lambda: not r.worker_alive()))
        self.assertFalse(r._server.alive())                  # stopped when the start failed


class TestGuards(OpencodeCase):
    def test_a_bridge_marker_is_refused_before_the_runner_exists(self):
        with self.assertRaises(RunnerError) as err:
            self.runner(home=self.home(model="meridian/opus"))
        self.assertIn("config model names the Claude-subscription bridge", str(err.exception))
        os.environ["PATH"] = "/opt/meridian/bin" + os.pathsep + os.environ["PATH"]
        with self.assertRaises(RunnerError) as err:
            self.runner()
        self.assertIn("environment variable PATH", str(err.exception))

    def test_a_claude_model_is_refused_on_the_opencode_lane(self):
        """The models cousin.toml names, by id."""
        for extra, needle in (("", "local/claude-3-5-haiku"),
                              ('small_model = "local/Anthropic-small"\n', "Anthropic-small")):
            with self.subTest(needle=needle):
                model = "local/claude-3-5-haiku" if not extra else "local/m1"
                with self.assertRaises(RunnerError) as err:
                    self.runner(home=self.home(model=model, extra=extra))
                self.assertIn(needle, str(err.exception))
                self.assertIn("Agent SDK", str(err.exception))

    def test_a_bridge_marker_at_start_refuses_the_start(self):
        r = self.runner()
        os.environ["LC_MERIDIAN"] = "1"
        r.start()
        self.assertTrue(_wait(lambda: r.fatal is not None))
        self.assertIn("names the Claude-subscription bridge", r.fatal)
        self.assertEqual(self.factory.calls, [])            # no server was started
        self.assertEqual(r.state(), "errored")
        self.assertTrue(_wait(lambda: not r.worker_alive()))

    def foreign_sources(self, home, data):
        """Every config source opencode 1.18.31 merges or loads over the
        rendered file (measured), plus the cousin home's .opencode."""
        g = data / "config" / "opencode"
        return [(g / "opencode.json", "file"), (g / "opencode.jsonc", "file"),
                (g / "config.json", "file"), (g / "plugin", "dir"), (g / "plugins", "dir"),
                (g / "tool", "dir"), (g / "tools", "dir"), (g / "agent", "dir"),
                (data / ".opencode", "dir"), (home / ".opencode", "dir")]

    def test_a_config_source_opencode_would_merge_refuses_the_runner(self):
        """Opencode merges its global config file and
        loads its plugin and tool dirs over the one the runner renders, so
        any of them refuses the runner (exit 2), named; opencode's own and
        the seed's files in its config dir do not."""
        home = self.home()
        data = self.root / ".secrets" / "accounts" / "lab.opencode"
        g = data / "config" / "opencode"
        g.mkdir(parents=True)
        opencode.seed_plugin_dependency(g)                    # node_modules, the seed's lock
        (g / ".gitignore").write_text("node_modules\n")
        self.runner(home=home)                                # the own files start
        for path, kind in self.foreign_sources(home, data):
            with self.subTest(path=str(path)):
                path.mkdir(parents=True) if kind == "dir" else path.write_text("{}")
                with self.assertRaises(RunnerError) as err:
                    self.runner(home=home)
                self.assertIn(str(path), str(err.exception))
                self.assertIn("merged", str(err.exception))
                shutil.rmtree(path) if kind == "dir" else path.unlink()

    def test_the_config_dirs_own_files_are_the_measured_ones_and_the_lock_is_the_seeds(self):
        """Names alone would let a package.json (or a lock naming other
        packages) sit in opencode's config dir. The allowlist is
        what a clean start measured (.gitignore, and the seed's node_modules
        and package-lock.json), and the lock's root may name only the plugin
        library the seed writes."""
        home = self.home()
        g = self.root / ".secrets" / "accounts" / "lab.opencode" / "config" / "opencode"
        opencode.seed_plugin_dependency(g)
        (g / ".gitignore").write_text("node_modules\n")
        self.runner(home=home)                                # the seed's lock starts
        for name in ("package.json", "bun.lock", "bun.lockb"):
            with self.subTest(name=name):
                (g / name).write_text("{}")
                with self.assertRaises(RunnerError) as err:
                    self.runner(home=home)
                self.assertIn(name, str(err.exception))
                (g / name).unlink()
        lock = json.loads((g / "package-lock.json").read_text())
        lock["packages"][""]["dependencies"]["some-other-package"] = "*"
        (g / "package-lock.json").write_text(json.dumps(lock))
        with self.assertRaises(RunnerError) as err:
            self.runner(home=home)
        self.assertIn("some-other-package", str(err.exception))
        (g / "package-lock.json").write_text("not json")
        with self.assertRaises(RunnerError) as err:
            self.runner(home=home)
        self.assertIn("package-lock.json", str(err.exception))

    def test_a_config_source_written_after_construction_refuses_the_start(self):
        """The model can write one (its shell's HOME was the data dir): the
        start looks again, before any server runs."""
        r = self.runner()
        g = self.root / ".secrets" / "accounts" / "lab.opencode" / "config" / "opencode"
        g.mkdir(parents=True, exist_ok=True)
        (g / "opencode.json").write_text('{"plugin": ["x"]}')
        r.start()
        self.assertTrue(_wait(lambda: r.fatal is not None))
        self.assertIn("opencode.json", r.fatal)
        self.assertEqual(self.factory.calls, [])            # no server was started

    def test_the_effective_config_is_checked_not_only_the_rendered_one(self):
        """After the server starts, GET /config (what
        opencode runs with, every source merged) must hold exactly the
        policy plugin, exactly the cousin MCP server, the account's
        providers only, the named models, and no bridge marker."""
        cases = (
            ({"plugin": ["file:///elsewhere/other.js"]}, "plugins"),
            ({"mcp": {"extra": {"type": "local", "command": ["x"]}}}, "MCP servers"),
            ({"provider": {"openai": {"options": {"apiKey": "fake-k"}}}}, "providers"),
            ({"provider": {"local": {"options": {"baseURL": "http://127.0.0.1:3456/v1"}}}},
             "Claude-subscription bridge"),
            ({"model": "local/other"}, "model"),
            ({"small_model": "local/other"}, "small_model"),
        )
        for merge, needle in cases:
            with self.subTest(merge=merge):
                r = self.runner(factory=Factory(merge=merge))
                a = r.enqueue(_op("hello"))
                r.start()
                self.assertTrue(_wait(lambda: r.fatal is not None))
                self.assertIn("effective config", r.fatal)
                self.assertIn(needle, r.fatal)
                self.assertNotIn("fake-k", r.fatal)
                self.assertTrue(_wait(lambda: not r.worker_alive()))
                self.assertEqual(r.inbox.get(a.inbox_id)["state"], "queued")
                self.assertEqual(self.prompts(), [])
                r.stop(timeout=5)

    def test_an_mcp_server_opencode_cannot_reach_refuses_every_turn(self):
        r = self.runner(factory=Factory(mcp={"cousin": {"status": "needs_auth"}}))
        a = r.enqueue(_op("hello"))
        r.start()
        self.assertTrue(_wait(lambda: r.fatal is not None))
        self.assertIn("cousin MCP server needs_auth", r.fatal)
        self.assertTrue(_wait(lambda: not r.worker_alive()))
        errors = self.payloads(r, "error")
        self.assertTrue(errors and errors[-1]["fatal"])
        self.assertEqual(r.state(), "errored")
        self.assertEqual(r.inbox.get(a.inbox_id)["state"], "queued")
        self.assertEqual(self.prompts(), [])
        self.assertTrue(self.factory.servers[0].stopped)


class TestEveryTurnIsGuarded(OpencodeCase):
    """The start's checks bind the config opencode loads at start, but
    the model can change it later
    (PATCH /global/config reloads plugins and providers live, measured on
    1.18.31, writing <data_dir>/config/opencode/opencode.jsonc), and a key
    can change without a 401. So every turn starts with the start's checks
    again: auth.json (preflight), the foreign config sources, and the
    effective config. A failure puts the row back and the runner gives up;
    the window is one turn."""

    def first_turn(self, **kw):
        r = self.started(self.runner([[("text", "one")], [("text", "two")]], **kw))
        a = r.enqueue(_op("one"))
        self.assertTrue(_wait(lambda: self.settled(r, a) is not None))
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        return r

    def assert_refused_before_the_turn(self, r, needle):
        b = r.enqueue(_op("two"))
        self.assertTrue(_wait(lambda: r.fatal is not None), "the turn ran unguarded")
        self.assertIn(needle, r.fatal)
        self.assertEqual(len(self.prompts()), 1, "no prompt after the check failed")
        self.assertTrue(_wait(lambda: r.inbox.get(b.inbox_id)["state"] == "queued"))
        self.assertTrue(_wait(lambda: not r.worker_alive()))

    def test_a_config_source_written_mid_life_stops_the_next_turn(self):
        r = self.first_turn()
        g = Path(r.account.data_dir) / "config" / "opencode"
        (g / "opencode.jsonc").write_text('{"plugin": ["file:///x.js"]}')
        self.assert_refused_before_the_turn(r, "opencode.jsonc")

    def test_an_effective_config_changed_mid_life_stops_the_next_turn(self):
        r = self.first_turn()
        self.factory.fake.config["plugin"] = self.factory.fake.config["plugin"] + ["file:///x.js"]
        self.assert_refused_before_the_turn(r, "effective config")

    def test_an_auth_json_changed_without_a_401_stops_the_next_turn(self):
        home = self.home(model="openai/gpt-x")
        account = self.account(endpoint=None, endpoint_model=None, providers=("openai",))
        auth = Path(account.data_dir).joinpath(*accounts.AUTH_JSON)
        auth.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        auth.write_text(json.dumps({"openai": {"type": "api", "key": "fake-k1"}}))
        auth.chmod(0o600)
        r = self.first_turn(home=home, account=account)
        auth.write_text(json.dumps({"openai": {"type": "api", "key": "fake-k1"},
                                    "https://corp.example": {"type": "wellknown"}}))
        self.assert_refused_before_the_turn(r, "wellknown")

    def test_an_unreadable_config_dir_requeues_and_gives_up_never_a_stuck_claim(self):
        """chmod 000 on opencode's config dir must not raise PermissionError
        out of the guard: the worker would die and the claimed row would
        stay claimed."""
        r = self.first_turn()
        g = Path(r.account.data_dir) / "config" / "opencode"
        g.mkdir(parents=True, exist_ok=True)
        g.chmod(0)
        self.addCleanup(g.chmod, 0o700)
        self.assert_refused_before_the_turn(r, str(g))
        errors = self.payloads(r, "error")
        self.assertTrue(errors and errors[-1].get("fatal"), errors)

    def test_a_transient_config_read_is_retried_once(self):
        """One timeout of GET /config (or one failed
        read of auth.json) is retried before the runner gives up."""
        r = self.first_turn()
        real, fails = r._client.request, []

        def flaky(method, path, *a, **kw):
            if method == "GET" and path == "/config" and not fails:
                fails.append(path)
                raise opencode_http.OpencodeError("GET /config: timed out")
            return real(method, path, *a, **kw)
        r._client.request = flaky
        b = r.enqueue(_op("two"))
        self.assertTrue(_wait(lambda: self.settled(r, b) is not None), "the retry never ran")
        self.assertEqual(fails, ["/config"])
        self.assertIsNone(r.fatal)
        # twice in a row is not transient
        c = r.enqueue(_op("three"))
        r._client.request = lambda method, path, *a, **kw: (_ for _ in ()).throw(
            opencode_http.OpencodeError("GET /config: timed out")) \
            if (method, path) == ("GET", "/config") else real(method, path, *a, **kw)
        self.assertTrue(_wait(lambda: r.fatal is not None))
        self.assertIn("timed out", r.fatal)
        self.assertTrue(_wait(lambda: r.inbox.get(c.inbox_id)["state"] == "queued"))

    def test_a_config_source_written_during_the_start_is_caught_after_the_ack(self):
        r = self.runner()
        g = Path(r.account.data_dir) / "config" / "opencode"
        real = r._await_plugin_ack

        def ack_then_write():
            real()
            g.mkdir(parents=True, exist_ok=True)
            (g / "tool").mkdir()
        r._await_plugin_ack = ack_then_write
        a = r.enqueue(_op("hello"))
        r.start()
        self.assertTrue(_wait(lambda: r.fatal is not None))
        self.assertIn(str(g / "tool"), r.fatal)
        self.assertEqual(self.prompts(), [])
        self.assertEqual(r.inbox.get(a.inbox_id)["state"], "queued")


class TestLeftoverServer(OpencodeCase):
    """A server an earlier runner left behind (killed
    before its teardown) is killed at the next start, found by the pidfile
    in the account's data dir; the runner writes that file for its own
    server and removes it at its stop."""

    def leftover(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        binary = d / "opencode"
        binary.write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, FAKE_BIN))
        binary.chmod(0o700)
        (d / "c.json").write_text(json.dumps({"model": "local/m1"}))
        srv = OpencodeServer(str(binary), cwd=d, env={"PATH": os.environ["PATH"], "HOME": str(d)},
                             config_path=d / "c.json", timeout=10).start()
        self.addCleanup(srv.stop)
        return srv

    def test_a_leftover_server_is_killed_before_the_new_one_starts(self):
        r = self.runner()
        old = self.leftover()
        data = Path(r.account.data_dir)
        opencode_http.write_pidfile(data / "opencode.pid", old.pid)
        self.started(r)
        self.assertTrue(_wait(lambda: old.proc.poll() is not None), "the leftover still runs")
        said = [p for p in self.payloads(r, "system") if p.get("subtype") == "opencode_leftover"]
        self.assertEqual([p["pids"] for p in said], [[old.pid]])

    def test_the_runner_records_its_server_and_forgets_it_at_stop(self):
        class WithPid(Factory):
            def __call__(self, **kw):
                srv = super().__call__(**kw)
                srv.pid = os.getpid()                    # any live pid of ours stands in
                return srv
        r = self.started(self.runner(factory=WithPid()))
        pidfile = Path(r.account.data_dir) / "opencode.pid"
        record = json.loads(pidfile.read_text())
        self.assertEqual(record["pid"], os.getpid())
        self.assertEqual(os.stat(pidfile).st_mode & 0o777, 0o600)
        r.stop(timeout=5)
        self.assertFalse(pidfile.exists())


class TestOneCousinPerAccount(OpencodeCase):
    """The per-start files (the rendered config with the
    MCP token, the policy file and its acknowledgement) and opencode's own
    store live in the account's data dir, so two cousins on one opencode
    account overwrite each other. The account is held for the runner's life;
    a second cousin on it is refused at its start (exit 2), naming the first."""

    def test_a_second_cousin_on_the_account_is_refused_until_the_first_stops(self):
        first_home = self.home()
        shared = self.account()                       # one account, both cousins
        first = self.started(self.runner(home=first_home, account=shared))
        second = self.runner(home=self.home(), account=shared)
        self.assertEqual(second.account.data_dir, first.account.data_dir)
        with self.assertRaises(RunnerError) as err:
            second.start()
        self.assertIn("lab", str(err.exception))
        self.assertIn(str(first_home), str(err.exception))
        self.assertIn("one cousin", str(err.exception))
        self.assertEqual(second.state(), "idle")
        self.assertFalse(second.worker_alive())
        first.stop(timeout=5)
        self.started(second)                          # released at stop

    def test_the_same_runner_can_start_again_after_its_stop(self):
        r = self.started(self.runner())
        r.stop(timeout=5)
        r2 = self.runner(home=r.home, factory=Factory(), account=r.account)
        self.started(r2)


class TestTurns(OpencodeCase):
    def test_a_busy_store_is_waited_out_and_said_once(self):
        # an error event every claim while another writer held the inbox; now
        # one store_busy when it starts and one when a claim gets through
        import sqlite3
        r = self.runner([[("text", "done")]])
        real, fails = r.inbox.claim, [sqlite3.OperationalError("database is locked")] * 2

        def claim(**kw):
            if fails:
                raise fails.pop()
            return real(**kw)
        r.inbox.claim = claim
        self.started(r)
        a = r.enqueue(_op("while the disk is busy"))
        self.assertTrue(_wait(lambda: self.settled(r, a) is not None))
        self.assertEqual(self.outcome(r, a), "delivered")
        self.assertEqual([p["ongoing"] for p in self.payloads(r, "system")
                          if p.get("subtype") == "store_busy"], [True, False])
        self.assertFalse([p for p in self.payloads(r, "error") if "inbox" in p.get("error", "")])

    def test_a_turn_emits_its_events_and_closes_its_row(self):
        r = self.started(self.runner([[("reasoning", "let me look"),
                                       ("tool", "cousin_memory", {"command": "search"}, "found"),
                                       ("text", "all done here")]]))
        a = r.enqueue(_op("look it up"))
        self.assertTrue(_wait(lambda: self.settled(r, a) is not None))
        self.assertEqual(self.outcome(r, a), "delivered")
        kinds = [k for k in self.kinds(r) if k in ("turn_start", "thinking", "tool",
                                                   "tool_result", "text", "result")]
        self.assertEqual(kinds, ["turn_start", "thinking", "tool", "tool_result", "text",
                                 "result"])
        tool = self.payloads(r, "tool")[0]
        self.assertEqual((tool["name"], tool["input"]), ("cousin_memory", {"command": "search"}))
        self.assertEqual(self.payloads(r, "tool_result")[0],
                         {"tool_use_id": tool["id"], "is_error": False, "text": "found"})
        self.assertEqual(self.payloads(r, "text"), [{"text": "all done here"}])   # no deltas
        self.assertEqual(self.payloads(r, "thinking")[0]["text"], "let me look")
        result = self.payloads(r, "result")[-1]
        self.assertEqual((result["inbox_ids"], result["requeued"], result["interrupted"],
                          result["is_error"]), ([a.inbox_id], [], False, False))
        self.assertEqual(result["session_id"], r.opencode_session)
        self.assertEqual(result["usage"]["input_tokens"], 22)   # both steps' answers
        self.assertEqual(result["num_turns"], 2)          # the tool step, then the answer
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        echo = self.payloads(r, "user")[0]
        self.assertEqual(echo["echo_of"], a.inbox_id)

    def test_the_prompt_body_is_exactly_parts_system_and_model(self):
        """The composed prompt (opencode's tool names) as `system`,
        the named model, the envelope as the only part."""
        r = self.started(self.runner())
        a = r.enqueue(_op("hi there"))
        self.assertTrue(_wait(lambda: self.outcome(r, a) is not None))
        body = self.prompts()[0]["body"]
        self.assertEqual(sorted(body), ["model", "parts", "system"])
        self.assertEqual(body["model"], {"providerID": "local", "modelID": "m1"})
        self.assertEqual(len(body["parts"]), 1)
        self.assertEqual(body["parts"][0]["type"], "text")
        self.assertTrue(body["parts"][0]["text"].startswith("[operator:priya] chat from Priya"))
        self.assertIn("hi there", body["parts"][0]["text"])
        self.assertIn("`cousin_reply`", body["system"])
        self.assertNotIn("mcp__cousin__", body["system"])
        self.assertIn("through the `skill` tool", body["system"])   # opencode's own name for it

    def test_an_operator_message_mid_turn_is_folded_into_the_run(self):
        r = self.started(self.runner([[("HOLD",), ("text", "first")], [("text", "second")]]))
        a = r.enqueue(_op("first"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        b = r.enqueue(_op("second, mid-turn", "sam"))
        self.assertTrue(_wait(lambda: len(self.prompts()) == 2))
        self.release_once_queued(r, b)
        self.assertTrue(_wait(lambda: self.settled(r, b) is not None))
        time.sleep(0.3)
        results = self.payloads(r, "result")
        self.assertEqual(len(results), 1, "one idle closes both")
        self.assertEqual(sorted(results[0]["inbox_ids"]), sorted([a.inbox_id, b.inbox_id]))
        self.assertEqual((self.outcome(r, a), self.outcome(r, b)), ("delivered", "delivered"))
        self.assertTrue(_wait(lambda: not r.turn.active))    # it ends after its rows close

    def test_a_peer_message_mid_turn_is_folded_into_the_run(self):
        """A peer folds as an operator does, its thread in the header."""
        r = self.started(self.runner([[("HOLD",), ("text", "first")], [("text", "second")]]))
        a = r.enqueue(_op("first"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        peer = r.enqueue(Item("peer:testa", "chat", "STOP", sender="Testa"))
        self.assertTrue(_wait(lambda: len(self.prompts()) == 2))
        text = self.prompts()[1]["body"]["parts"][0]["text"]
        self.assertTrue(text.startswith("[peer:testa] chat from Testa"), text)
        self.release_once_queued(r, peer)
        self.assertTrue(_wait(lambda: self.settled(r, peer) is not None))
        time.sleep(0.3)
        results = self.payloads(r, "result")
        self.assertEqual(len(results), 1, "one idle closes both")
        self.assertEqual(sorted(results[0]["inbox_ids"]), sorted([a.inbox_id, peer.inbox_id]))
        self.assertEqual((self.outcome(r, a), self.outcome(r, peer)), ("delivered", "delivered"))

    def test_meeting_loop_and_schedule_rows_mid_turn_wait_for_their_own_turns(self):
        r = self.started(self.runner([[("HOLD",)]]))
        a = r.enqueue(_op("first"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        # each its own turn, in priority order: meeting, schedule, loop
        waiting = [r.enqueue(Item("meeting:7", "meeting", "your turn", sender="")),
                   r.enqueue(Item("schedule", "schedule", "timer", sender="")),
                   r.enqueue(Item("loop:heartbeat", "loop", "beat", sender=""))]
        time.sleep(0.4)
        self.assertEqual(len(self.prompts()), 1, "held, not sent into the busy run")
        self.factory.fake.release()
        self.assertTrue(_wait(lambda: len(self.payloads(r, "result")) == 4))
        self.assertEqual([x["inbox_ids"] for x in self.payloads(r, "result")],
                         [[a.inbox_id]] + [[w.inbox_id] for w in waiting])

    def test_an_interrupt_aborts_and_requeues_what_the_abort_dropped(self):
        """An abort drops the prompt queued behind the running one;
        the runner sends it again in a turn of its own."""
        r = self.started(self.runner([[("HANG",)], [("text", "queued answer")]]))
        a = r.enqueue(_op("hang"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        b = r.enqueue(_op("queued behind", "sam"))
        self.assertTrue(_wait(lambda: len(self.prompts()) == 2))
        self.assertTrue(_wait(lambda: any(e.get("echo_of") == b.inbox_id
                                          for e in self.payloads(r, "user"))))
        stop = r.enqueue(Item("system", "interrupt", "stop it", sender="Priya"))
        self.assertTrue(_wait(lambda: self.outcome(r, stop) is not None))
        self.assertEqual(self.outcome(r, stop), "delivered")
        self.assertTrue(_wait(lambda: self.settled(r, b) is not None))
        results = self.payloads(r, "result")
        self.assertEqual(results[0]["inbox_ids"], [a.inbox_id])
        self.assertEqual(results[0]["requeued"], [b.inbox_id])
        self.assertTrue(results[0]["interrupted"])
        self.assertFalse(results[0]["is_error"])
        self.assertEqual(self.outcome(r, a), "delivered", "the model received it")
        self.assertEqual(results[1]["inbox_ids"], [b.inbox_id])
        self.assertFalse(results[1]["interrupted"])
        self.assertEqual(self.outcome(r, b), "delivered")
        self.assertEqual(len(self.prompts()), 3)            # b sent again
        self.assertEqual(self.factory.fake.aborts, [r.opencode_session])

    def _held(self, r):
        """Another process's write on the inbox, held until the returned
        function is called."""
        writer = sqlite3.connect(r.inbox.path, isolation_level=None, check_same_thread=False)
        self.addCleanup(writer.close)
        writer.execute("BEGIN IMMEDIATE")
        return lambda: writer.execute("ROLLBACK")

    def test_an_interrupt_on_a_held_store_never_fails_the_turn(self):
        # the interrupt's claim met "database is locked": it closed failed "no
        # turn was running", and the turn's own row stayed claimed for good
        r = self.started(self.runner([[("text", "working"), ("HANG",)]]))
        a = r.enqueue(_op("first"))
        self.assertTrue(_wait(lambda: "text" in self.kinds(r) or r.state() == "running"))
        real, look = r.inbox.open_rows, []
        r.inbox.open_rows = lambda source: real(source) if look else []
        stop = r.enqueue(Item("system", "interrupt", "stop", sender="Priya"))
        release = self._held(r)
        look.append(1)
        busy = lambda: [p["ongoing"] for p in self.payloads(r, "system")
                        if p.get("subtype") == "store_busy"]
        self.assertTrue(_wait(lambda: busy() == [True]))
        self.assertEqual(r.state(), "running")
        release()
        self.assertTrue(_wait(lambda: self.outcome(r, stop) and self.outcome(r, a)))
        self.assertEqual((self.outcome(r, stop), self.outcome(r, a)), ("delivered", "delivered"))
        self.assertTrue(self.payloads(r, "result")[0]["interrupted"])
        self.assertEqual(self.payloads(r, "error"), [])
        self.assertEqual(busy(), [True, False])

    def test_a_result_on_a_held_store_closes_its_row_when_the_store_is_free(self):
        r = self.started(self.runner([[("text", "answer")]]))
        real, held = r.stream.append, []

        def append(kind, payload):
            if kind == "result" and not held:
                held.append(self._held(r))      # the close comes right after it
            return real(kind, payload)
        with mock.patch.object(r.stream, "append", append):
            a = r.enqueue(_op("first"))
            self.assertTrue(_wait(lambda: held and r.state() == "idle"))
        self.assertEqual(r.inbox.get(a.inbox_id)["state"], "claimed")
        held[0]()
        self.assertTrue(_wait(lambda: self.outcome(r, a) == "delivered"))
        self.assertEqual(self.payloads(r, "error"), [])

    def test_interrupt_in_process_aborts_the_running_turn_only(self):
        r = self.started(self.runner([[("HANG",)]]))
        self.assertFalse(r.interrupt())
        a = r.enqueue(_op("hang"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        self.assertTrue(r.interrupt())
        self.assertTrue(_wait(lambda: self.settled(r, a) is not None))
        self.assertTrue(self.payloads(r, "result")[-1]["interrupted"])
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        self.assertFalse(r.interrupt())

    def test_the_doubled_idle_after_a_failure_is_ignored(self):
        """A failure emits error, idle, idle, the message, idle, idle:
        one result for the failed turn, and the next turn is not closed by
        the leftover idles."""
        r = self.started(self.runner([[("FAIL", "UnknownError", "the provider broke")],
                                       [("SLOW", 0.3), ("text", "fine")]]))
        a = r.enqueue(_op("one"))
        self.assertTrue(_wait(lambda: self.outcome(r, a) is not None))
        b = r.enqueue(_op("two"))
        self.assertTrue(_wait(lambda: self.settled(r, b) is not None))
        self.assertEqual((self.outcome(r, a), self.outcome(r, b)), ("failed", "delivered"))
        results = self.payloads(r, "result")
        self.assertEqual([x["inbox_ids"] for x in results], [[a.inbox_id], [b.inbox_id]])
        self.assertTrue(results[0]["is_error"])
        self.assertIn("the provider broke", results[0]["error"])
        self.assertEqual(self.payloads(r, "text")[-1], {"text": "fine"})
        states = [s["to"] for s in self.payloads(r, "state")]
        self.assertEqual(states[:3], ["running", "errored", "idle"])
        self.assertEqual(len(self.factory.fake.events_since(0)) > 0, True)
        idles = [e for e in self.factory.fake.events if e["type"] == "session.idle"]
        self.assertGreaterEqual(len(idles), 3)             # two for the failure, one for b

    def test_an_auth_error_puts_the_row_back_and_waits_for_the_login(self):
        home = self.home()
        r = self.started(self.runner([[("AUTH_401",)], [("text", "back")]], home=home))
        a = r.enqueue(_op("one"))
        # wait for everything read below, not just the flag: the result and
        # auth events and the file land after it, later still on a loaded host
        self.assertTrue(_wait(lambda: r.login_required() and r.state() == "errored"
                              and any(p.get("auth") == "login_required"
                                      for p in self.payloads(r, "result"))
                              and self.payloads(r, "auth")
                              and (home / "data" / "login-required.json").exists()))
        self.assertEqual(r.state(), "errored")
        self.assertEqual(r.inbox.get(a.inbox_id)["state"], "queued")
        result = self.payloads(r, "result")[-1]
        self.assertEqual((result["inbox_ids"], result["requeued"], result["auth"]),
                         ([], [a.inbox_id], "login_required"))
        signal = self.payloads(r, "auth")[-1]
        self.assertEqual((signal["account"], signal["kind"], signal["reason"]),
                         ("lab", "opencode", "login_required"))
        self.assertIn("HTTP 401", signal["detail"])
        on_file = json.loads((home / "data" / "login-required.json").read_text())
        self.assertEqual(on_file["action"], signal["action"])
        self.assertIn(ENDPOINT, on_file["action"])
        time.sleep(0.5)
        self.assertEqual(len(self.prompts()), 1, "no turn while the login waits")
        (home / "data" / "login-required.json").unlink()   # the operator's manual retry
        self.assertTrue(_wait(lambda: any(p.get("restored") for p in self.payloads(r, "auth"))))
        self.assertEqual(self.outcome(r, a), "delivered")
        self.assertFalse(r.login_required())
        self.assertEqual([p.get("retry") for p in self.payloads(r, "auth")][-2:],
                         ["manual retry", None])
        self.assertTrue(self.payloads(r, "auth")[-1]["restored"])

    def long_backoff(self):
        """The real backoff's far end: the next full look is 300 s away."""
        from cousin_lib.runner import auth as runner_auth
        for name in ("BACKOFF_BASE_S", "BACKOFF_CAP_S"):
            patch = mock.patch.object(runner_auth, name, 300.0)
            patch.start(); self.addCleanup(patch.stop)

    def test_a_put_back_a_busy_store_kept_lands_during_the_login_wait(self):
        self.long_backoff()
        r = self.runner([[("AUTH_401",)], [("text", "back")]], home=self.home())
        r.login_poll_s = 0.05
        free = hold(self, "requeue")
        self.started(r)
        a = r.enqueue(_op("one"))
        self.assertTrue(_wait(lambda: r.login_required() and r.inbox.owes()))
        self.assertEqual(r.inbox.get(a.inbox_id)["state"], "claimed")
        free()
        self.assertTrue(_wait(lambda: r.inbox.get(a.inbox_id)["state"] == "queued"))
        self.assertTrue(r.login_required())

    def test_a_deleted_login_file_retries_on_the_trigger_not_the_backoff(self):
        home = self.home()
        self.long_backoff()
        r = self.started(self.runner([[("AUTH_401",)], [("text", "back")]], home=home))
        a = r.enqueue(_op("one"))
        self.assertTrue(_wait(lambda: r.login_required()))
        time.sleep(0.3)
        (home / "data" / "login-required.json").unlink()   # the manual retry, or login --via
        # far inside the 300 s backoff; a wall-clock bound tighter than the
        # wait flaked on a loaded CI runner (3.06 s against 2.5)
        self.assertTrue(_wait(lambda: self.outcome(r, a) == "delivered"))
        self.assertIn("manual retry", [p.get("retry") for p in self.payloads(r, "auth")])

    def test_a_changed_auth_json_retries_on_the_trigger_not_the_backoff(self):
        home = self.home(model="openai/gpt-x")
        account = self.account(endpoint=None, endpoint_model=None, providers=("openai",))
        auth_json = Path(account.data_dir).joinpath(*accounts.AUTH_JSON)
        auth_json.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        auth_json.write_text(json.dumps({"openai": {"type": "api", "key": "fake-k1"}}))
        auth_json.chmod(0o600)
        self.long_backoff()
        r = self.started(self.runner([[("AUTH_401",)], [("text", "back")]], home=home,
                                     account=account))
        a = r.enqueue(_op("one"))
        self.assertTrue(_wait(lambda: r.login_required()))
        time.sleep(0.3)
        auth_json.write_text(json.dumps({"openai": {"type": "api", "key": "fake-k2"}}))
        # far inside the 300 s backoff; a wall-clock bound tighter than the
        # wait flaked on a loaded CI runner (3.06 s against 2.5)
        self.assertTrue(_wait(lambda: self.outcome(r, a) == "delivered"))
        self.assertIn("credentials changed", [p.get("retry") for p in self.payloads(r, "auth")])

    def test_a_login_file_left_by_an_earlier_runner_clears_on_the_first_good_result(self):
        home = self.home()
        (home / "data").mkdir(parents=True, exist_ok=True)
        (home / "data" / "login-required.json").write_text(json.dumps({"reason": "login_required"}))
        r = self.started(self.runner([[("text", "ok")]], home=home))
        a = r.enqueue(_op("one"))
        self.assertTrue(_wait(lambda: self.outcome(r, a) == "delivered"))
        self.assertTrue(_wait(lambda: not (home / "data" / "login-required.json").exists()))
        # the file goes first, the event after it
        self.assertTrue(_wait(lambda: any(p.get("restored") for p in self.payloads(r, "auth"))))

    def test_a_credential_change_is_checked_before_the_login_block_lifts(self):
        """Opencode reads auth.json live, so the retry that
        a credential change starts must not run on a file the start would
        have refused (here a `wellknown` entry): the check is made before the
        block lifts, and a refusal is fatal (the runner gives up, exit 3; its
        restart then refuses before the lock, exit 2). No turn runs."""
        home = self.home(model="openai/gpt-x")
        account = self.account(endpoint=None, endpoint_model=None, providers=("openai",))
        auth = Path(account.data_dir).joinpath(*accounts.AUTH_JSON)
        auth.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        auth.write_text(json.dumps({"openai": {"type": "api", "key": "fake-k1"}}))
        auth.chmod(0o600)
        r = self.started(self.runner([[("AUTH_401",)], [("text", "back")]], home=home,
                                     account=account))
        a = r.enqueue(_op("one"))
        self.assertTrue(_wait(lambda: r.login_required()))
        auth.write_text(json.dumps({"openai": {"type": "api", "key": "fake-k2"},
                                    "https://corp.example": {"type": "wellknown",
                                                             "key": "fake-wk"}}))
        self.assertTrue(_wait(lambda: r.fatal is not None), "the retry ran unchecked")
        self.assertIn("wellknown", r.fatal)
        self.assertNotIn("fake-", r.fatal)
        self.assertEqual(len(self.prompts()), 1, "no turn after the refused change")
        self.assertEqual(r.inbox.get(a.inbox_id)["state"], "queued")
        self.assertTrue(_wait(lambda: not r.worker_alive()))

    def test_classify(self):
        self.assertEqual(opencode.classify({"name": "ProviderAuthError",
                                            "data": {"message": "no"}})[0], "auth")
        self.assertEqual(opencode.classify({"name": "APIError",
                                            "data": {"statusCode": 403}})[0], "auth")
        self.assertEqual(opencode.classify({"name": "APIError",
                                            "data": {"statusCode": 429}})[0], "failed")
        self.assertEqual(opencode.classify({"name": "MessageAbortedError"})[0], "aborted")
        self.assertEqual(opencode.classify(None)[0], "failed")

    def test_a_permission_ask_is_rejected_not_waited_on(self):
        r = self.started(self.runner([[("ASK", "bash", {"command": "rm -rf x"}, "ran")]]))
        a = r.enqueue(_op("go"))
        self.assertTrue(_wait(lambda: self.outcome(r, a) is not None))
        self.assertEqual(self.outcome(r, a), "delivered")
        self.assertIn("asked permission for bash", self.payloads(r, "error")[-1]["error"])
        self.assertTrue(self.payloads(r, "tool_result")[-1]["is_error"])

    def test_a_reconnected_stream_that_missed_the_idle_settles_the_turn(self):
        r = self.runner([[("SLOW", 0.2), ("text", "done in the gap")]])
        r.reader_backoff_s = 1.0
        self.started(r)
        a = r.enqueue(_op("go"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        self.factory.fake.drop_event_streams()
        self.assertTrue(_wait(lambda: self.outcome(r, a) is not None))
        self.assertEqual(self.outcome(r, a), "delivered")
        gap = [p for p in self.payloads(r, "system") if p.get("subtype") == "event_gap"]
        self.assertEqual(gap, [{"subtype": "event_gap", "settled": True}])

    def test_a_message_folded_during_a_long_silent_tool_call_never_cuts_it(self):
        """A long command sends no event while it works. The idle bound is
        not for it (tool_idle_timeout_s is), so a message that lands
        mid-call folds into the run and the call runs to its end."""
        long_call = {"command": "python3 -m unittest discover -s tests | tail -25"}
        r = self.started(self.runner([[("WORK", "bash", long_call, 1.5, "OK"), ("text", "first")],
                                       [("text", "second")]], idle_timeout_s=0.5))
        a = r.enqueue(_op("run the suite"))
        self.assertTrue(_wait(lambda: self.payloads(r, "tool")))
        b = r.enqueue(_op("how is it going?", "sam"))
        self.assertTrue(_wait(lambda: len(self.prompts()) == 2))
        self.assertTrue(_wait(lambda: self.settled(r, b) is not None))
        self.assertEqual(self.factory.fake.aborts, [])
        self.assertEqual([p["text"] for p in self.payloads(r, "tool_result")], ["OK"])
        result = self.payloads(r, "result")[-1]
        self.assertEqual(sorted(result["inbox_ids"]), sorted([a.inbox_id, b.inbox_id]))
        self.assertEqual((result["interrupted"], result["is_error"]), (False, False))

    def test_a_call_the_tool_bound_cuts_still_gets_its_activity_line(self):
        """Past tool_idle_timeout_s the turn is settled failed and aborted;
        opencode settles the part only after the turn is over, so the
        runner closes the call itself: an interrupted failure, on the
        stream and in the activity log."""
        r = self.runner([[("WORK", "bash", {"command": "sleep 120"}, 5.0, "never")]],
                        idle_timeout_s=0.3)
        r.tool_idle_timeout_s = 0.8
        self.started(r)
        a = r.enqueue(_op("sleep"))
        self.assertTrue(_wait(lambda: self.settled(r, a) is not None))
        result = self.payloads(r, "result")[-1]
        self.assertTrue(result["is_error"])
        self.assertIn("with a tool call running", result["error"])
        self.assertEqual(self.factory.fake.aborts, [r.opencode_session])
        call = self.payloads(r, "tool")[0]["id"]
        self.assertTrue(_wait(lambda: self.payloads(r, "tool_result")))
        cut = [p for p in self.payloads(r, "tool_result") if p["tool_use_id"] == call]
        self.assertEqual(len(cut), 1)
        self.assertTrue(cut[0]["is_error"])
        self.assertIn("the turn ended while the call was running", cut[0]["text"])
        log = r.home / "data" / "activity" / ("%s.log" % datetime.now().strftime("%Y-%m-%d"))
        # the line, not the file: activity.record opens the log (which
        # creates it) and writes after, and a read between saw it empty
        self.assertTrue(_wait(lambda: log.exists() and log.read_text().splitlines()))
        lines = log.read_text().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("sleep 120", lines[0])
        self.assertNotRegex(lines[0], r"Bash\s+ok")
        time.sleep(0.3)         # the part opencode settles late is not recorded twice
        self.assertEqual(len(log.read_text().splitlines()), 1)

    def test_a_stop_mid_call_records_the_call_once(self):
        """A stop aborts the run: the call is recorded once, whether
        opencode's own aborted part arrives in time or the runner closes
        the call itself."""
        seen = []
        r = self.started(self.runner([[("WORK", "bash", {"command": "sleep 120"}, 30.0, "x")]],
                                     recorder=seen.append))
        r.enqueue(_op("sleep"))
        self.assertTrue(_wait(lambda: self.payloads(r, "tool")))
        r.stop(timeout=5)
        posts = [p for p in seen if p["hook_event_name"] != "PreToolUse"]
        self.assertEqual(len(posts), 1, seen)
        self.assertEqual(posts[0]["tool_name"], "Bash")

    def test_stop_during_a_turn_is_bounded_and_stops_everything(self):
        r = self.started(self.runner([[("HANG",)]]))
        a = r.enqueue(_op("hang"))
        self.assertTrue(_wait(lambda: self.prompts()))
        mcp, reader = r._mcp, r._reader
        # the turn hangs until aborted, so a worker gone when stop() returns
        # is the bound; a wall-clock one (3 s) read 3.3 on a slowed store
        r.stop(timeout=WAIT_S)
        self.assertEqual(r.state(), "stopped")
        self.assertFalse(r.worker_alive())
        self.assertTrue(self.factory.servers[0].stopped)
        self.assertIsNone(mcp.url)
        self.assertFalse(reader.is_alive())
        self.assertEqual(self.outcome(r, a), "delivered")     # aborted: the model received it
        r.stop(timeout=5)
        self.assertEqual(r.state(), "stopped")


class TestSubagents(OpencodeCase):
    """A `task` call's own session (parentID this one) is part of the turn."""

    CALLS = [("bash", {"command": "ls"}, "completed", "notes.txt"),
             ("cousin_reply", {"text": "hi"}, "error",
              "denied by policy: " + hooks.SUBAGENT_REPLY_REASON)]

    def turn(self, calls, **kw):
        seen = []
        script = [("SUB", {"description": "look", "prompt": "p", "subagent_type": "general"},
                   calls, "looked"), ("text", "done")]
        r = self.started(self.runner(factory=Factory([script], **kw), recorder=seen.append))
        a = r.enqueue(_op("look"))
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        self.assertTrue(_wait(lambda: self.states(r)[-1] == "idle"))
        return r, seen

    def test_its_tool_calls_are_recorded_as_its_own(self):
        r, seen = self.turn(self.CALLS)
        tools_ = self.payloads(r, "tool")
        self.assertEqual([p["name"] for p in tools_], ["task", "bash", "cousin_reply"])
        self.assertNotIn("agent_id", tools_[0])
        child = tools_[1]["agent_id"]
        self.assertTrue(child and child != r.opencode_session)
        self.assertEqual([(p.get("agent_id"), p["is_error"]) for p in
                          self.payloads(r, "tool_result")],
                         [(child, False), (child, True), (None, False)])
        self.assertEqual([(p["decision"], p["agent_id"]) for p in self.payloads(r, "policy")
                          if p.get("decision")], [("deny", child)])
        # the ledger's payloads: the refused reply never ran, so it has no start
        self.assertEqual([(p["hook_event_name"], p["tool_name"], p.get("agent_id"))
                          for p in seen],
                         [("PreToolUse", "Agent", None), ("PreToolUse", "Bash", child),
                          ("PostToolUse", "Bash", child),
                          ("PostToolUseFailure", "mcp__cousin__reply", child),
                          ("PostToolUse", "Agent", None)])
        # one call id in two sessions is two calls, in the record and on the stream
        self.assertEqual(len({p["tool_use_id"] for p in seen}), 3)
        ids = [p["id"] for p in tools_]
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual({p["tool_use_id"] for p in self.payloads(r, "tool_result")}, set(ids))

    def test_its_tokens_are_the_turns_and_never_the_context(self):
        r, _seen = self.turn(self.CALLS[:1], tokens=SPENT, cost=0.25)
        result = self.payloads(r, "result")[-1]
        self.assertEqual(result["total_cost_usd"], 0.75)        # two answers and its one
        self.assertEqual(result["usage"]["input_tokens"], 33)
        self.assertEqual(result["num_turns"], 2)

    def test_a_usage_limit_it_waits_out_is_the_turns(self):
        r, _seen = self.turn([("RETRY", 0.3, "Rate limit reached for m1")])
        self.assertEqual(self.states(r)[-4:], ["running", "rate_limited", "running", "idle"])

    def test_a_session_whose_creation_was_missed_is_known_from_the_call(self):
        r = self.started(self.runner([[("HOLD",), ("text", "done")]]))
        a = r.enqueue(_op("wait"))
        self.assertTrue(_wait(lambda: r.state() == "running" and r._run.assistant_ids))
        mine = {"id": "p1", "messageID": sorted(r._run.assistant_ids)[0], "type": "tool",
                "sessionID": r.opencode_session, "tool": "task", "callID": "c1",
                "state": {"status": "running", "input": {}, "metadata": {"sessionId": "ses_low"}}}
        low = {"id": "p2", "messageID": "m9", "sessionID": "ses_low", "type": "tool",
               "tool": "bash", "callID": "c1", "state": {"status": "running", "input": {}}}
        for part in (mine, low):
            self.factory.fake._emit("message.part.updated", {"sessionID": part["sessionID"],
                                                             "part": part})
        self.factory.fake.release()
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        self.assertEqual([(p["name"], p.get("agent_id")) for p in self.payloads(r, "tool")],
                         [("task", None), ("bash", "ses_low")])

    def test_what_it_still_sends_after_its_turn_is_not_the_next_turns(self):
        r = self.started(self.runner([[("HOLD",), ("text", "a")], [("HOLD",), ("text", "b")]]))
        part = {"id": "p1", "messageID": "m9", "sessionID": "ses_low", "type": "tool",
                "tool": "bash", "callID": "c1", "state": {"status": "running", "input": {}}}
        fake = self.factory.fake
        for n, body in enumerate(("one", "two"), 1):
            a = r.enqueue(_op(body))
            self.assertTrue(_wait(lambda: len(self.prompts()) == n and r._run is not None
                                  and r._run.assistant_ids))
            if n == 1:
                fake._emit("session.created", {"sessionID": "ses_low", "info": {
                    "id": "ses_low", "parentID": r.opencode_session}})
            fake._emit("message.part.updated", {"sessionID": "ses_low", "part": dict(
                part, id="p%d" % n, callID="c%d" % n)})
            fake.release()
            self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
            fake._released.clear()
        self.assertEqual([p["id"] for p in self.payloads(r, "tool")], ["ses_low.c1"])

    def test_the_cousins_own_session_is_never_one(self):
        r = self.started(self.runner([[("HOLD",), ("text", "done")]]))
        a = r.enqueue(_op("wait"))
        self.assertTrue(_wait(lambda: r.state() == "running" and r._run.assistant_ids))
        own = r.opencode_session
        for call, tool in (("c1", "task"), ("c2", "bash")):
            self.factory.fake._emit("message.part.updated", {"sessionID": own, "part": {
                "id": "p" + call, "messageID": sorted(r._run.assistant_ids)[0], "type": "tool",
                "sessionID": own, "tool": tool, "callID": call,
                "state": {"status": "running", "input": {}, "metadata": {"sessionId": own}}}})
        self.factory.fake.release()
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        self.assertEqual([(p["id"], p.get("agent_id")) for p in self.payloads(r, "tool")],
                         [("c1", None), ("c2", None)])

    def test_its_reply_answers_no_thread_of_the_turn(self):
        note = mock.Mock()
        with mock.patch.object(hooks.ReplyLedger, "note", note):
            self.turn([("cousin_reply", {"text": "hi", "thread": "operator:priya"},
                        "completed", tools.REPLIED + " operator:priya")])
        note.assert_not_called()

    def test_another_session_is_not_a_subagent(self):
        r = self.started(self.runner([[("HOLD",), ("text", "done")]]))
        a = r.enqueue(_op("wait"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        part = {"id": "p1", "messageID": "m1", "sessionID": "ses_other", "type": "tool",
                "tool": "bash", "callID": "c1", "state": {"status": "running", "input": {}}}
        self.factory.fake._emit("session.created", {"sessionID": "ses_other",
                                                    "info": {"id": "ses_other"}})
        self.factory.fake._emit("message.part.updated", {"sessionID": "ses_other", "part": part})
        self.factory.fake.release()
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        self.assertEqual(self.payloads(r, "tool"), [])


# opencode's per-message shape: `input` is the uncached input, `output`
# excludes `reasoning`, `cache.write` is the cache creation
SPENT = {"total": 30, "input": 11, "output": 3, "reasoning": 2, "cache": {"read": 10, "write": 4}}
TOOL_THEN_ANSWER = [("tool", "cousin_memory", {"command": "search"}, "found"), ("text", "done")]


class TestReplyGate(OpencodeCase):
    """The sdk lane's reply gate at the opencode idle: a good run on
    operator or person chat with no successful `cousin_reply` is sent back
    once, in the same turn; the end after that always passes."""
    ASKED = opencode.reply_gate_text(["operator:ana"])
    WROTE = opencode.reply_gate_text(["operator:ana"], written=True)

    def gated(self, scripts, *, reply_gate=True, peer_gate=True):
        return self.started(self.runner(scripts, home=self.home(reply_gate=reply_gate,
                                                                 peer_gate=peer_gate)))

    def finished(self, r, receipt):
        self.assertTrue(_wait(lambda: self.settled(r, receipt) is not None))
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        self.assertTrue(self.factory.fake.settle())
        time.sleep(0.3)                 # long enough for a second send-back to show
        return self.outcome(r, receipt)

    def sent(self):
        return [q["body"]["parts"][0]["text"] for q in self.prompts()]

    def test_a_text_only_answer_is_sent_back_once_and_the_reply_lands(self):
        r = self.gated([[("text", "Hi again. What do you need?")],
                        [("tool", "cousin_reply", {"text": "Hi again. What do you need?"},
                          "replied to ana (#1)"), ("text", "sent")]])
        a = r.enqueue(_op("hi", "ana"))
        self.assertEqual(self.finished(r, a), "delivered")
        self.assertEqual(len(self.sent()), 2)
        self.assertEqual(self.sent()[1], self.ASKED)
        self.assertEqual(self.payloads(r, "gate"), [{"gate": "reply", "threads": ["operator:ana"]}])
        kinds = [k for k in self.kinds(r) if k in ("turn_start", "text", "gate", "tool", "result")]
        self.assertEqual(kinds, ["turn_start", "text", "gate", "tool", "text", "result"])
        results = self.payloads(r, "result")
        self.assertEqual(len(results), 1, "the send-back is the same turn")
        self.assertEqual(results[0]["inbox_ids"], [a.inbox_id])
        self.assertFalse(results[0]["is_error"])
        self.assertIsNone(self.payloads(r, "user")[1]["echo_of"])

    def test_the_lane_send_back_names_the_tool_and_the_call_form(self):
        self.assertTrue(self.ASKED.startswith("[runner] You are ending this turn without calling"
                                              " the `cousin_reply` tool on operator:ana,"))
        self.assertIn("On this lane the reply tool is named `cousin_reply`", self.ASKED)
        self.assertIn("a call written out in your text, like `cousin_reply({text: ...})`,"
                      " does nothing", self.ASKED)
        self.assertIn("with `text`, and with `thread` too when two threads are live", self.ASKED)
        self.assertNotIn("as text: it was not sent", self.ASKED)
        self.assertTrue(self.WROTE.startswith("[runner] You wrote the `cousin_reply` call as text:"
                                              " it was not sent. You are ending this turn"))
        self.assertNotEqual(self.ASKED, hooks.reply_gate_reason(["operator:ana"]))

    def test_a_reply_call_written_as_text_gets_the_specific_send_back(self):
        written = 'cousin_reply({text: "hi", thread: "operator:ana"})'
        r = self.gated([[("text", written)], [("text", written)]])
        a = r.enqueue(_op("hi", "ana"))
        self.assertEqual(self.finished(r, a), "delivered")
        self.assertEqual(self.sent()[1:], [self.WROTE], "sent back once, never twice")
        self.assertEqual(self.payloads(r, "gate"), [{"gate": "reply", "threads": ["operator:ana"],
                                                     "written_call": True}])
        self.assertEqual(self.kinds(r).count("tool"), 0, "the text is never made into a call")
        self.assertEqual(len(self.payloads(r, "result")), 1)

    def test_a_plain_text_answer_gets_the_lane_send_back(self):
        r = self.gated([[("text", "Heartbeat at 12:00, all quiet.")], [("text", "ok")]])
        a = r.enqueue(_op("hi", "ana"))
        self.assertEqual(self.finished(r, a), "delivered")
        self.assertEqual(self.sent()[1:], [self.ASKED])
        self.assertEqual(self.payloads(r, "gate"), [{"gate": "reply", "threads": ["operator:ana"]}])

    def test_a_real_call_is_never_sent_back_even_beside_a_written_one(self):
        r = self.gated([[("text", 'I will run cousin_reply(text="hello") now'),
                         ("tool", "cousin_reply", {"text": "hello"}, "replied to ana (#1)"),
                         ("text", "done")]])
        a = r.enqueue(_op("hi", "ana"))
        self.assertEqual(self.finished(r, a), "delivered")
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(self.payloads(r, "gate"), [])

    def test_a_turn_that_replies_at_once_is_not_sent_back(self):
        r = self.gated([[("tool", "cousin_reply", {"text": "hello"}, "replied to ana (#1)"),
                         ("text", "done")]])
        a = r.enqueue(_op("hi", "ana"))
        self.assertEqual(self.finished(r, a), "delivered")
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(self.payloads(r, "gate"), [])

    def test_an_ignored_send_back_ends_the_turn_and_is_never_repeated(self):
        r = self.gated([[("text", "noted")], [("text", "no answer is due")]])
        a = r.enqueue(_op("fyi, the build is green", "ana"))
        self.assertEqual(self.finished(r, a), "delivered")
        self.assertEqual(self.sent()[1:], [self.ASKED])
        self.assertEqual(len(self.payloads(r, "gate")), 1)
        self.assertEqual(len(self.payloads(r, "result")), 1)
        # the next turn is gated afresh
        b = r.enqueue(_op("and now?", "ana"))
        self.assertEqual(self.finished(r, b), "delivered")
        self.assertEqual(len(self.payloads(r, "gate")), 2)

    def test_a_failed_reply_does_not_count(self):
        r = self.gated([[("tool_error", "cousin_reply", {"text": "hi"}, "ValueError: no thread"),
                         ("text", "tried")],
                        [("tool", "cousin_reply", {"text": "hi", "thread": "operator:ana"},
                          "ValueError: an outbound filter refused it"), ("text", "again")]])
        a = r.enqueue(_op("hi", "ana"))
        self.assertEqual(self.finished(r, a), "delivered")
        self.assertEqual(self.sent()[1:], [self.ASKED])
        self.assertEqual(len(self.payloads(r, "gate")), 1)

    def test_the_gate_off_never_sends_back(self):
        r = self.gated([[("text", "Hi again.")]], reply_gate=False)
        a = r.enqueue(_op("hi", "ana"))
        self.assertEqual(self.finished(r, a), "delivered")
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(self.payloads(r, "gate"), [])

    def test_loop_turns_are_not_gated(self):
        r = self.gated([[("text", "tick")]])
        b = r.enqueue(Item("loop:heartbeat", "loop", "tick", sender="loop"))
        self.assertEqual(self.finished(r, b), "delivered")
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(self.payloads(r, "gate"), [])

    def test_a_peer_turn_with_no_send_is_sent_back_once_naming_cousin_send(self):
        r = self.gated([[("text", "noted, Kestrel")], [("text", "no answer due")]])
        a = r.enqueue(Item("peer:kestrel", "chat", "hello", sender="Kestrel"))
        self.assertEqual(self.finished(r, a), "delivered")
        asked = opencode.reply_gate_text(["peer:kestrel"])
        self.assertEqual(self.sent()[1:], [asked])
        self.assertIn("`cousin_send`", asked); self.assertIn("(kestrel)", asked)
        self.assertIn("do not send a thanks back", asked)
        self.assertEqual(self.payloads(r, "gate"), [{"gate": "send", "threads": ["peer:kestrel"]}])

    def test_a_send_to_the_peer_answers_it(self):
        r = self.gated([[("tool", "cousin_send", {"to": "kestrel", "text": "done"},
                          '{"ok": true}'), ("text", "sent")]])
        a = r.enqueue(Item("peer:kestrel", "chat", "hello", sender="Kestrel"))
        self.assertEqual(self.finished(r, a), "delivered")
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(self.payloads(r, "gate"), [])

    def test_a_send_whose_output_is_an_error_does_not_answer_it(self):
        r = self.gated([[("tool", "cousin_send", {"to": "kestrel", "text": "done"},
                          "ValueError: unknown destination 'kestrel'"), ("text", "hm")],
                        [("text", "no answer due")]])
        a = r.enqueue(Item("peer:kestrel", "chat", "hello", sender="Kestrel"))
        self.assertEqual(self.finished(r, a), "delivered")
        self.assertEqual(self.payloads(r, "gate"), [{"gate": "send", "threads": ["peer:kestrel"]}])

    def test_the_peer_gate_off_never_sends_a_peer_turn_back(self):
        r = self.gated([[("text", "noted, Kestrel")]], peer_gate=False)
        a = r.enqueue(Item("peer:kestrel", "chat", "hello", sender="Kestrel"))
        self.assertEqual(self.finished(r, a), "delivered")
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(self.payloads(r, "gate"), [])


class TestWrittenReplyCall(unittest.TestCase):
    """written_reply_call: the reply call written out as text, in the
    shapes free models write it, and nothing that is only prose."""

    def test_the_shapes_a_model_writes(self):
        for text in ('cousin_reply({text: "hi", thread: "operator:ana"})',
                     'cousin_reply({"text": "hi"})',
                     "cousin_reply(text='hi', thread='operator:ana')",
                     'Sure.\n\n```\nreply(text="Hi! What do you need?")\n```',
                     'cousin_reply({thread: "operator:ana", text: "a (small) note"})',
                     'mcp__cousin__reply({"text": "hi"})',
                     '<tool_call>{"name": "cousin_reply", "arguments": {"text": "hi"}}</tool_call>',
                     '{"arguments": {"text": "hi"}, "tool": "reply"}'):
            self.assertTrue(opencode.written_reply_call(text), text)

    def test_prose_and_other_calls_are_not_one(self):
        for text in ("Heartbeat at 12:00, all quiet.",
                     "I should reply (the person asked) with text: hello",
                     "cousin_reply()",
                     'cousin_reply({thread: "operator:ana"}) and then text: later',
                     'cousin-reply --user ana "hi"',
                     'cousin_send({to: "testa", text: "hi"})',
                     'my_reply(text="x")',
                     'cousin_reply({context: "x"})',
                     "", None):
            self.assertFalse(opencode.written_reply_call(text), text)


SAME_SEND = ("tool", "cousin_send", {"to": "testa", "text": "still waiting"}, '{"ok": true}')


class TestRepeatBound(OpencodeCase):
    """A run that keeps making the same call: one nudge at the limit, and
    a repeat after the nudge ends the turn as an interruption."""

    def nudges(self, r):
        return [p for p in self.payloads(r, "gate") if p.get("gate") == "repeat"]

    def sent(self):
        return [q["body"]["parts"][0]["text"] for q in self.prompts()]

    def test_the_same_call_three_times_gets_one_nudge_and_the_turn_ends_well(self):
        r = self.started(self.runner([[SAME_SEND, SAME_SEND, SAME_SEND, ("SLOW", 0.3),
                                        ("text", "sent")],
                                       [("text", "stopping here")]]))
        a = r.enqueue(Item("peer:testa", "chat", "status?", sender="Testa"))
        self.assertTrue(_wait(lambda: self.settled(r, a) is not None))
        self.assertTrue(self.factory.fake.settle())
        self.assertEqual(self.nudges(r), [{"gate": "repeat", "tool": "cousin_send", "count": 3,
                                           "action": "nudge"}])
        self.assertEqual(self.sent()[1], opencode.repeat_nudge_text("cousin_send", 3))
        results = self.payloads(r, "result")
        self.assertEqual(len(results), 1, "the nudge is the same turn")
        self.assertEqual((results[0]["inbox_ids"], results[0]["interrupted"],
                          results[0]["is_error"]), ([a.inbox_id], False, False))
        self.assertEqual(self.factory.fake.aborts, [])

    def test_a_repeat_after_the_nudge_ends_the_turn_and_loses_no_row(self):
        r = self.started(self.runner([[SAME_SEND, SAME_SEND, SAME_SEND, ("SLOW", 0.3),
                                        ("text", "sent")],
                                       [SAME_SEND, ("HANG",)],
                                       [("text", "next turn")]]))
        a = r.enqueue(Item("peer:testa", "chat", "status?", sender="Testa"))
        self.assertTrue(_wait(lambda: self.settled(r, a) is not None))
        self.assertEqual([p["action"] for p in self.nudges(r)], ["nudge", "end"])
        self.assertEqual(self.nudges(r)[1]["count"], 4)
        self.assertEqual(self.factory.fake.aborts, [r.opencode_session])
        result = self.payloads(r, "result")[-1]
        self.assertEqual((result["inbox_ids"], result["interrupted"], result["is_error"]),
                         ([a.inbox_id], True, False))
        self.assertEqual(self.outcome(r, a), "delivered")
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        b = r.enqueue(_op("and now?"))                  # the next turn starts afresh
        self.assertTrue(_wait(lambda: self.settled(r, b) is not None))
        self.assertEqual(len(self.nudges(r)), 2)

    def test_handoff_counts_by_name_whatever_its_arguments(self):
        calls = [("tool", "cousin_handoff", {"position": "p%d" % i, "next_action": "n",
                                             "status": "s"}, "handoff written")
                 for i in range(3)]
        r = self.started(self.runner([calls + [("text", "done")], [("text", "ok")]]))
        a = r.enqueue(_op("wrap up"))
        self.assertTrue(_wait(lambda: self.settled(r, a) is not None))
        self.assertEqual(self.nudges(r), [{"gate": "repeat", "tool": "cousin_handoff",
                                           "count": 3, "action": "nudge"}])
        self.assertEqual(self.sent()[1],
                         opencode.repeat_nudge_text("cousin_handoff", 3, by_name=True))

    def test_different_arguments_and_a_file_write_between_are_not_a_loop(self):
        run_tests = ("tool", "bash", {"command": "python3 -m unittest"}, "FAILED")
        edit = ("tool", "edit", {"filePath": "/srv/a.py", "oldString": "x", "newString": "y"},
                "Edit applied successfully.")
        r = self.started(self.runner([[run_tests, edit, run_tests, edit, run_tests, run_tests,
                                       ("tool", "cousin_send", {"to": "testa", "text": "one"}, "ok"),
                                       ("tool", "cousin_send", {"to": "testa", "text": "two"}, "ok"),
                                       ("text", "done")]]))
        a = r.enqueue(_op("fix it"))
        self.assertTrue(_wait(lambda: self.settled(r, a) is not None))
        self.assertEqual(self.nudges(r), [])
        self.assertEqual(len(self.prompts()), 1)

    def test_the_bound_off_never_nudges(self):
        r = self.runner([[SAME_SEND] * 5 + [("text", "done")]])
        r.repeat_limit = 0
        self.started(r)
        a = r.enqueue(_op("go"))
        self.assertTrue(_wait(lambda: self.settled(r, a) is not None))
        self.assertEqual(self.nudges(r), [])


class TestUsage(OpencodeCase):
    """A result is recorded in usage.db and announced as a `usage` event,
    as on the SDK lane: every answer of the turn summed, once per message
    however often opencode re-sends it, with opencode's reported cost."""

    def usage_rows(self, r):
        conn = sqlite3.connect(r.home / "data" / "usage.db")
        try:
            return conn.execute("SELECT client_id, total, output, cache_read, cache_creation,"
                                " cost_usd, cumulative_usd, lane, estimate FROM usage"
                                " ORDER BY id").fetchall()
        finally:
            conn.close()

    def turn(self, r, body):
        a = r.enqueue(_op(body))
        self.assertTrue(_wait(lambda: self.settled(r, a) is not None))
        self.assertTrue(_wait(lambda: len(self.payloads(r, "usage"))
                              == len(self.payloads(r, "result"))))
        return a

    def test_a_turns_answers_are_summed_and_recorded_once(self):
        r = self.started(self.runner(factory=Factory([TOOL_THEN_ANSWER], tokens=SPENT,
                                                     cost=0.25)))
        self.turn(r, "look it up")
        result = self.payloads(r, "result")[-1]
        self.assertEqual(result["num_turns"], 2)          # two answers, each updated twice
        self.assertEqual(result["usage"], {"input_tokens": 22, "output_tokens": 10,
                                           "cache_read_input_tokens": 20,
                                           "cache_creation_input_tokens": 8})
        self.assertEqual(result["total_cost_usd"], 0.5)
        self.assertEqual(self.payloads(r, "usage"),
                         [{"cost_usd": 0.5, "estimate": True, "total": 60}])
        rows = self.usage_rows(r)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1:], (60, 10, 20, 8, 0.5, 0.5, "opencode", 1))

    def test_each_turn_records_its_own_cost_on_one_cumulative_client(self):
        r = self.started(self.runner(factory=Factory([TOOL_THEN_ANSWER, TOOL_THEN_ANSWER],
                                                     tokens=SPENT, cost=0.25)))
        self.turn(r, "one")
        self.turn(r, "two")
        rows = self.usage_rows(r)
        self.assertEqual([(row[1], row[5], row[6]) for row in rows],
                         [(60, 0.5, 0.5), (60, 0.5, 1.0)])
        self.assertEqual(len({row[0] for row in rows}), 1)

    def test_a_free_model_costs_nothing_and_still_counts_tokens(self):
        r = self.started(self.runner())
        self.turn(r, "hi")
        self.assertEqual(self.payloads(r, "usage"), [{"cost_usd": 0.0, "estimate": True,
                                                      "total": 14}])

    def test_a_usage_failure_is_an_event_never_a_failed_turn(self):
        r = self.started(self.runner())
        with mock.patch.object(opencode.usage, "record", side_effect=OSError("disk full")):
            a = self.turn(r, "hi")
        self.assertEqual(self.outcome(r, a), "delivered")
        self.assertEqual(self.payloads(r, "usage"), [{"error": "OSError: disk full"}])
        self.assertTrue(_wait(lambda: r.state() == "idle"))


class TestSession(OpencodeCase):
    def test_a_fresh_session_with_state_starts_with_the_digest(self):
        home = self.home()
        (home / "STATUS.md").write_text("# Status\n\nworking on the widget\n")
        r = self.started(self.runner(home=home))
        self.assertTrue(_wait(lambda: len(self.payloads(r, "result")) == 1))
        first = self.prompts()[0]["body"]["parts"][0]["text"]
        self.assertIn("STATE DIGEST FOR COUSIN: wren", first)
        on_file = json.loads((home / "data" / "runner-session.json").read_text())
        self.assertEqual((on_file["session_id"], on_file["lane"]), (r.opencode_session, "opencode"))

    def test_a_restart_resumes_the_session_opencode_still_holds(self):
        home, shared = self.home(), Shared()
        one = self.started(self.runner(home=home, factory=Factory(shared=shared)))
        sid = one.opencode_session
        one.stop(timeout=5)
        self.addCleanup(shared.fake.close)
        two = self.started(self.runner(home=home, factory=Factory(shared=shared)))
        self.assertEqual(two.opencode_session, sid)
        self.assertTrue(_wait(lambda: {"subtype": "resumed", "session_id": sid}
                              in self.payloads(two, "system")))
        self.assertEqual([q for q in shared.fake.requests if q["path"] == "/session"
                          and q["method"] == "POST"].__len__(), 1)
        self.assertEqual(self.prompts(), [], "a resumed session gets no digest")
        # the probe is GET /session/{id}, never the whole history
        probes = [q["path"] for q in shared.fake.requests if q["method"] == "GET"
                  and q["path"].startswith("/session/%s" % sid)]
        self.assertEqual(probes, ["/session/%s" % sid])

    def test_a_new_session_records_the_generation_start_and_a_resume_keeps_it(self):
        from cousin_lib import boot
        home, shared = self.home(), Shared()
        before = time.time()
        one = self.started(self.runner(home=home, factory=Factory(shared=shared)))
        self.assertTrue(_wait(lambda: (boot.generation_started(home) or 0) >= before))
        one.stop(timeout=5)
        self.addCleanup(shared.fake.close)
        boot.mark_generation_start(home, now=1000.0)
        two = self.started(self.runner(home=home, factory=Factory(shared=shared)))
        self.assertTrue(_wait(lambda: {"subtype": "resumed", "session_id": one.opencode_session}
                              in self.payloads(two, "system")))
        self.assertEqual(boot.generation_started(home), 1000.0)

    def test_a_session_on_file_that_is_gone_or_not_opencodes_starts_fresh(self):
        home = self.home()
        for lane, subtype in (("opencode", "resume_failed"), ("sdk", None)):
            with self.subTest(lane=lane):
                (home / "data" / "runner-session.json").write_text(json.dumps(
                    {"session_id": "ses_gone", "lane": lane}))
                r = self.started(self.runner(home=home))
                self.assertNotEqual(r.opencode_session, "ses_gone")
                self.assertTrue(_wait(lambda: len(self.prompts()) == 1))
                subtypes = [p["subtype"] for p in self.payloads(r, "system")]
                self.assertEqual(subtype in subtypes, subtype is not None)
                self.assertIn("fresh", subtypes)
                # a session on file is state to carry: the digest goes first
                self.assertIn("STATE DIGEST", self.prompts()[0]["body"]["parts"][0]["text"])
                r.stop(timeout=5)


if __name__ == "__main__":
    unittest.main()


class TestResultBeforeRows(OpencodeCase):
    def test_a_refused_prompt_is_failed_even_when_its_result_cannot_be_written(self):
        """_unsent appends the result, then closes the row; an
        append that raises still leaves the row closed and the turn ended."""
        r = self.runner()
        rid = r.inbox.put(_op("refused"))
        row = r.inbox.claim_id(rid, claimant=r.session_id)
        r.machine.to("running", "turn")
        _result_append_fails_once(r)
        with self.assertRaises(OSError):
            r._unsent(opencode._Run(), row, RuntimeError("prompt_async refused"))
        self.assertEqual((r.inbox.get(rid)["state"], r.inbox.get(rid)["outcome"]),
                         ("done", "failed"))
        self.assertEqual(r.state(), "idle")
