"""The embedded runner's own rules, beyond the contract suite: who holds the
cousin, what a lost answer or a lost app costs, the reply gate, sessions and
generations. The app is the shipped client with a scripted model, or a bare
caller where a test needs to misbehave."""
import dataclasses
import importlib.util
import json
import os
import stat
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from unittest import mock

from cousin_lib import boot, usage
from cousin_lib.delivery import Item
from cousin_lib.runner import embed_door
from cousin_lib.runner.embedded import BEGUN, EmbeddedRunner
from cousin_lib.runner.inbox import Inbox
from tests._hermetic import HermeticCase
from tests.runner._app import ROOT, App, ScriptedBrain, client
from tests.runner._home import temp_home
from tests.runner.contract.suite import _kinds, _op, _results, _wait


class Caller:
    """An app that says exactly what the test says."""

    def __init__(self, runner, instance="i1", app="greenhouse", **kw):
        self.runner, self.lease = runner, None
        self.body = dict({"app": app, "instance": instance, "folds": True}, **kw)

    def open(self, **kw):
        status, out = self.raw("open", **dict(self.body, **kw))
        assert status == 200, out
        self.lease = out["lease"]
        return out

    def raw(self, verb, **body):
        return embed_door.ask(self.runner.home, verb, body)

    def call(self, verb, **body):
        status, out = self.raw(verb, lease=self.lease, **body)
        assert status == 200, (status, out)
        return out

    def next(self, wait=10):
        return self.call("next", wait=wait)["turn"]


class EmbeddedCase(HermeticCase):
    def runner(self, home=None, *, extra="reply_gate = false\npeer_gate = false\n", **attrs):
        if home is None:
            home = temp_home(self, runner="embedded")
            with (home / "cousin.toml").open("a") as f:
                f.write(extra)
        self.home = home
        self.recorded = []
        r = EmbeddedRunner(home, recorder=self.recorded.append)
        r.stop_grace_s = 0.2
        for name, value in attrs.items():
            setattr(r, name, value)
        r.start()
        self.addCleanup(lambda: r.stop(timeout=10))
        return r

    def outcome(self, r, receipt):
        row = r.inbox.get(receipt.inbox_id)
        return row["outcome"] if row["state"] == "done" else None


class TestHolding(EmbeddedCase):
    def test_a_second_app_is_refused_until_the_first_is_gone(self):
        # a lease no slow host outlasts, then one that ends at once
        r = self.runner(lease_s=90.0)
        first, second = Caller(r), Caller(r, instance="i2", app="kiosk")
        first.open()
        status, out = second.raw("open", **second.body)
        self.assertEqual((status, out["app"]), (409, "greenhouse"))
        self.assertLess(out["silent_s"], 90.0)
        r.lease_s = 0.2
        self.assertTrue(_wait(lambda: second.raw("open", **second.body)[0] == 200))
        self.assertEqual(first.raw("next", lease=first.lease)[0], 410)

    def test_an_app_of_a_later_protocol_is_told_which_one_is_spoken(self):
        r = self.runner()
        app = Caller(r)
        status, out = app.raw("open", **dict(app.body, protocol=99))
        self.assertEqual((status, out["protocols"]), (426, [1]))
        self.assertIn("take the console's own copy", out["error"])
        self.assertEqual(app.open(protocol=1, a_field_of_tomorrow=True)["protocol"], 1)

    def test_the_same_app_opens_again_at_once(self):
        r = self.runner()
        app = Caller(r)
        old = app.open()["lease"]
        self.assertNotEqual(app.open()["lease"], old)
        self.assertEqual(app.raw("next", lease=old)[0], 410)

    def test_with_no_app_rows_wait_unclaimed(self):
        r = self.runner()
        receipt = r.enqueue(_op("hello"))
        time.sleep(0.6)
        self.assertEqual(r.inbox.get(receipt.inbox_id)["state"], "queued")
        self.assertFalse(r.rollover("asked")["ok"])
        self.assertEqual(r.state(), "idle")

    def test_open_refuses_a_name_an_instance_or_a_prefix_that_is_none(self):
        r = self.runner()
        for bad in ({"app": "Green House"}, {"instance": ""}, {"tool_prefix": "a b"}):
            self.assertEqual(Caller(r).raw("open", **dict(Caller(r).body, **bad))[0], 400, bad)

    def test_a_value_that_cannot_be_kept_is_refused_and_named(self):
        r = self.runner()
        app = Caller(r)
        self.assertEqual(app.raw("open", **dict(app.body, session="my session/1"))[0], 400)
        app.open()
        r.enqueue(_op("hello"))
        turn = app.next()["id"]
        for verb, field, bad in (("done", "session", "my session/1"), ("event", "session", 7),
                                 ("done", "call", "a b"), ("watch", "seen", 5), ("done", "seen", ["1"]),
                                 ("watch", "seen", [[1]]), ("watch", "seen", [True])):
            status, out = app.raw(verb, lease=app.lease, turn=turn, **{field: bad})
            self.assertEqual((status, out.get("error", "").split()[0]), (400, field), (verb, bad))
        self.assertTrue(app.call("done", turn=turn, session="m:1", usage={"input_tokens": 1e999})["ok"])
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))
        self.assertFalse(_results(r)[0]["is_error"])

    def test_the_door_is_private_and_wants_its_token(self):
        r = self.runner()
        path = self.home / "run" / "embed.json"
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        where = json.loads(path.read_text())
        path.write_text(json.dumps(dict(where, token="wrong")))
        self.assertEqual(Caller(r).raw("status")[0], 503)
        r.stop(timeout=10)
        self.assertFalse(path.exists())

    def test_open_gives_the_prompt_and_the_tools_as_the_app_names_them(self):
        r = self.runner()
        out = Caller(r).open(tool_prefix="mcp__cousin__")
        names = [t["name"] for t in out["tools"]]
        self.assertIn("reply", names)
        self.assertIn("handoff", names)
        self.assertTrue(all(t["input_schema"]["type"] == "object" for t in out["tools"]))
        self.assertIn("`mcp__cousin__reply`", out["system"])
        self.assertIn("inside an app, `greenhouse`", out["system"])
        self.assertIn("`reply`", Caller(r).open()["system"])


class TestTurns(EmbeddedCase):
    def test_next_repeats_a_turn_until_the_app_speaks_of_it(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        r.enqueue(_op("hello"))
        one = app.next()
        self.assertIn("hello", one["content"][0]["text"])
        self.assertEqual(app.next()["id"], one["id"])         # the answer was lost
        app.call("event", turn=one["id"], events=[])
        self.assertEqual(app.raw("next", lease=app.lease)[0], 409)

    def test_a_tool_call_sent_twice_runs_once(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        r.enqueue(_op("hello"))
        turn = app.next()["id"]
        fact = {"command": "remember", "topic": "pump", "fact": "it is on bed 3"}
        a = app.call("tool", turn=turn, name="memory", args=fact, call="c1")
        b = app.call("tool", turn=turn, name="memory", args=fact, call="c1")
        self.assertFalse(a["is_error"], a)
        self.assertEqual(a, b)
        self.assertEqual(_kinds(r).count("tool_call"), 1)
        self.assertEqual([p["hook_event_name"] for p in self.recorded],
                         ["PreToolUse", "PostToolUse"])
        self.assertEqual(self.recorded[0]["tool_name"], "mcp__cousin__memory")

    def test_policy_refuses_a_tool_of_the_cousins_and_of_the_app(self):
        home = temp_home(self, runner="embedded")
        (home / "policy.toml").write_text('deny_tools = ["Bash", "mcp__cousin__schedule"]\n')
        r = self.runner(home)
        app = Caller(r)
        app.open()
        r.enqueue(_op("hello"))
        turn = app.next()["id"]
        out = app.call("tool", turn=turn, name="schedule", args={"command": "list"}, call="c1")
        self.assertTrue(out["is_error"])
        self.assertIn("denied by policy", out["text"])
        self.assertFalse(app.call("may", name="Bash", args={"command": "ls"})["allow"])
        self.assertTrue(app.call("may", name="Read", args={})["allow"])
        self.assertNotIn("tool_call", _kinds(r))

    def test_an_app_lost_in_a_turn_gets_its_message_again_once_then_it_fails(self):
        r = self.runner(lease_s=0.8)
        app = Caller(r)
        app.open()
        receipt = r.enqueue(_op("water the bed"))
        app.next()
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))
        self.assertTrue(_wait(lambda: r.inbox.get(receipt.inbox_id)["state"] == "queued"))
        app.open()
        again = app.next()
        self.assertIn(BEGUN, again["content"][0]["text"])
        self.assertTrue(_wait(lambda: self.outcome(r, receipt) == "failed"))
        self.assertEqual(r.state(), "idle")

    def test_a_turn_that_could_not_be_asked_goes_back_and_does_not_fail(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        receipt = r.enqueue(_op("hello"))
        for _ in range(3):
            turn = app.next()["id"]
            app.call("done", turn=turn, is_error=True, retry=True, error="not logged in")
        self.assertTrue(_wait(lambda: app.next() is not None))
        self.assertIsNone(self.outcome(r, receipt))

    def test_a_message_the_app_never_confirms_goes_back(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        first = r.enqueue(_op("first"))
        turn = app.next()["id"]
        app.call("watch", turn=turn)
        second = r.enqueue(_op("second"))
        got = app.call("watch", turn=turn, wait=10)["messages"]
        self.assertEqual([m["id"] for m in got], [second.inbox_id])
        self.assertEqual(app.call("watch", turn=turn)["messages"], got)     # still unconfirmed
        app.call("done", turn=turn)
        self.assertTrue(_wait(lambda: self.outcome(r, first) == "delivered"))
        self.assertIn("second", app.next()["content"][0]["text"])

    def test_an_app_that_cannot_fold_gets_the_message_as_a_turn(self):
        r = self.runner()
        app = Caller(r, folds=False)
        app.open()
        r.enqueue(_op("first"))
        turn = app.next()["id"]
        r.enqueue(_op("second"))
        self.assertEqual(app.call("watch", turn=turn, wait=0.6)["messages"], [])
        app.call("done", turn=turn)
        self.assertIn("second", app.next()["content"][0]["text"])

    def test_an_interrupt_the_app_ignores_ends_the_turn_anyway(self):
        r = self.runner(interrupt_grace_s=0.5)
        app = Caller(r)
        app.open()
        receipt = r.enqueue(_op("hello"))
        turn = app.next()["id"]
        self.assertTrue(r.interrupt())
        self.assertTrue(app.call("watch", turn=turn, wait=5)["interrupt"])
        self.assertTrue(_wait(lambda: self.outcome(r, receipt) == "delivered"))
        self.assertTrue(_results(r)[-1]["interrupted"])
        status, out = app.raw("tool", lease=app.lease, turn=turn, name="reply", args={}, call="c")
        self.assertEqual((status, out["over"]), (409, True))
        self.assertTrue(app.call("done", turn=turn)["ok"])

    def test_what_watch_said_comes_again_once_a_second_and_news_at_once(self):
        r = self.runner(watch_again_s=0.5)
        app = Caller(r)
        app.open()
        r.enqueue(_op("first"))
        turn = app.next()["id"]
        app.call("watch", turn=turn)
        r.enqueue(_op("second"))
        self.assertTrue(app.call("watch", turn=turn, wait=10)["messages"])
        began = time.monotonic()
        self.assertTrue(app.call("watch", turn=turn, wait=10)["messages"])
        self.assertGreater(time.monotonic() - began, 0.4)
        r.watch_again_s = 60.0
        r.interrupt()
        began = time.monotonic()
        self.assertTrue(app.call("watch", turn=turn, wait=20)["interrupt"])
        self.assertLess(time.monotonic() - began, 10)

    def test_the_apps_own_line_folds_as_its_channel_and_is_sent_once(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        one = app.call("say", text="the pump stopped", sender="pump watch", id="p1")
        self.assertEqual(app.call("say", text="the pump stopped", id="p1")["id"], one["id"])
        turn = app.next()
        self.assertEqual((turn["thread"], turn["sender"]), ("channel:greenhouse", "pump watch"))
        self.assertIn("the pump stopped", turn["content"][0]["text"])
        self.assertEqual(turn["message"], one["id"])
        for sender in ("a\nb", "a\u2028b", "a\x1b[2J"):
            self.assertEqual(app.raw("say", lease=app.lease, text="x", sender=sender)[0], 400)

    def test_a_line_joins_a_turn_of_its_own_thread_only(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        r.enqueue(_op("hello"))
        turn = app.next()["id"]
        app.call("say", text="from the kitchen", room="kitchen")
        self.assertEqual(app.call("watch", turn=turn, wait=0.6)["messages"], [])
        app.call("done", turn=turn)
        kitchen = app.next()
        self.assertEqual(kitchen["thread"], "channel:greenhouse/kitchen")
        app.call("say", text="from the shed", room="shed")
        more = app.call("say", text="and one more", room="kitchen")["id"]
        said = r.enqueue(_op("an operator's, in any turn")).inbox_id
        got = {}
        self.assertTrue(_wait(lambda: got.update({m["id"]: m["thread"] for m in app.call(
            "watch", turn=kitchen["id"], wait=1)["messages"]}) or len(got) == 2))
        self.assertEqual(set(got), {more, said})
        for room in ("Up", "a/b", "", 3):
            self.assertEqual(app.raw("say", lease=app.lease, text="x", room=room)[0], 400, room)

    def test_a_cost_without_token_counts_is_counted(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        for _ in range(2):
            r.enqueue(_op("hello"))
            app.call("done", turn=app.next()["id"], cost_usd=0.25)
        self.assertTrue(_wait(lambda: usage.spent_today(self.home) == 0.5))

    def test_a_picture_travels_in_the_turn(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        picture = self.home / "leaf.png"
        picture.write_bytes(b"\x89PNG")
        r.enqueue(Item("operator:priya", "chat", "look", sender="Priya",
                       attachments=(str(picture),)))
        blocks = app.next()["content"]
        self.assertEqual([b["type"] for b in blocks], ["text", "image"])

    def test_the_reply_gate_asks_once_and_counts_a_real_reply(self):
        r = self.runner(extra="")
        app = Caller(r)
        app.open()
        receipt = r.enqueue(_op("hello"))
        turn = app.next()["id"]
        out = app.call("done", turn=turn)
        self.assertFalse(out["ok"])
        self.assertIn("operator:priya", out["more"][0]["text"])
        self.assertIsNone(self.outcome(r, receipt))
        self.assertTrue(app.call("done", turn=turn)["ok"])
        r.enqueue(_op("and again"))
        turn = app.next()["id"]
        said = app.call("tool", turn=turn, name="reply", args={"text": "hi"}, call="c1")
        self.assertFalse(said["is_error"], said)
        self.assertTrue(app.call("done", turn=turn)["ok"])
        self.assertEqual(_kinds(r).count("gate"), 1)

    def test_a_done_sent_again_gets_its_reminder_again(self):
        r = self.runner(extra="")
        app = Caller(r)
        app.open()
        r.enqueue(_op("hello"))
        turn = app.next()["id"]
        more = app.call("done", turn=turn, call="d1")["more"]
        self.assertEqual(app.call("done", turn=turn, call="d1")["more"], more)
        self.assertEqual(_kinds(r).count("gate"), 1)
        self.assertEqual(app.call("done", turn=turn, call="d2"), {"ok": True})

    def test_the_exchange_on_the_page_is_what_the_runner_answers(self):
        page = (ROOT / "docs" / "reference" / "hive-api.md").read_text()
        lines = page.split("```text\n> open", 1)[1].split("```", 1)[0].splitlines()
        r, app, real = self.runner(), None, {}

        def shape(value):
            if isinstance(value, dict):
                return {k: shape(v) for k, v in value.items()
                        if k not in ("input_schema", "model", "effort")}
            if isinstance(value, list):
                return [shape(v) for v in value[:1]]
            return type(value).__name__
        app = Caller(r)
        for asked, answered in zip(["> open" + lines[0]] + lines[2::2], lines[1::2]):
            _, verb, body = asked.split(None, 2)
            body = {k: real.get(json.dumps(v), v) for k, v in json.loads(body).items()}
            status, out = app.raw(verb, **body)
            want = json.loads(answered[2:])
            self.assertEqual((status, shape(out)), (200, shape(want)), verb)
            for key in ("lease", "id"):
                if key in want:
                    real[json.dumps(want[key])] = out[key]
                    real[json.dumps([want[key]])] = [out[key]]
        self.assertEqual([line.split()[1] for line in lines[2::2]][-2:], ["done", "watch"])
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))
        self.assertEqual(len(_results(r)[0]["inbox_ids"]), 2)


class TestACutTurn(EmbeddedCase):
    """What a turn that does not end by itself costs the people in it."""

    def text(self, turn):
        return "\n".join(b.get("text") or "" for b in turn["content"])

    def state_of(self, r, receipt):
        row = r.inbox.get(getattr(receipt, "inbox_id", receipt))
        return row["outcome"] or row["state"]

    def test_a_runner_that_stops_in_a_turn_loses_no_message(self):
        # the shipped client ends its turn well inside the real grace
        r, got = self.runner(stop_grace_s=EmbeddedRunner.stop_grace_s), []
        app = App(self, r._door.url, r._door.token, ScriptedBrain(slow=True),
                  on_answer=lambda text, turn: got.append((text, turn.lines))).wait_connected()
        line = app.cousin.say("water bed three")
        self.assertTrue(_wait(lambda: app.brain.asked))
        said = r.enqueue(_op("and bed four"))
        self.assertTrue(_wait(lambda: len(app.brain.asked) == 2))       # it joined the turn
        r.stop(timeout=10)
        self.assertEqual([self.state_of(r, line), self.state_of(r, said)], ["queued", "queued"])
        self.assertEqual(_results(r)[-1]["requeued"], [line, said.inbox_id])
        later = self.runner(self.home)
        app.cousin.queen, app.cousin._token = later._door.url, later._door.token
        self.assertTrue(_wait(lambda: self.state_of(later, line) == self.state_of(later, said)
                              == "delivered", timeout=30))
        again = "\n".join(app.brain.asked[2:])
        self.assertEqual((again.count("water bed three"), again.count("and bed four"),
                          again.count(BEGUN)), (1, 1, 2))
        self.assertEqual([s for s, _ in app.brain.started], [None, "model-1"])     # it went on in it
        self.assertEqual([lines for _, lines in got if line in lines], [got[0][1]])
        # the second message may come while the model ends the first: then both answers
        self.assertIn(got[0][0], ("done", "done\n\ndone"))

    def test_a_message_a_person_interrupted_does_not_come_again(self):
        for end in ("opened again", "closed", "the runner stopped"):
            with self.subTest(end=end):
                r = self.runner()
                app = Caller(r)
                app.open()
                receipt = r.enqueue(_op("hello"))
                app.call("watch", turn=app.next()["id"])
                self.assertTrue(r.interrupt())
                {"opened again": app.open, "closed": lambda: app.call("close"),
                 "the runner stopped": lambda: r.stop(timeout=10)}[end]()
                self.assertTrue(_wait(lambda: self.state_of(r, receipt) == "delivered", timeout=8))
                self.assertTrue(_results(r)[-1]["interrupted"])

    def offered(self, r, row_id):
        # a turn `next` would hand out: a cut one is over a moment later
        self.assertTrue(_wait(lambda: r._live is not None and not r._live.over
                              and r._live.cut is None
                              and (r._live.row or {}).get("id") == row_id, timeout=8))

    def test_a_program_that_dies_before_it_takes_a_turn_costs_no_message(self):
        # at its start, while the model loads: `open`, and never a `next`
        for end in ("opened again", "not heard from"):
            with self.subTest(end=end):
                r = self.runner(lease_s=90.0 if end == "opened again" else 0.4)
                app = Caller(r)
                receipt = r.enqueue(_op("water the bed"))
                for _ in range(4):
                    app.open()
                    self.offered(r, receipt.inbox_id)
                    if end == "not heard from":
                        self.assertTrue(_wait(lambda: self.state_of(r, receipt) == "queued"))
                r.lease_s = 90.0
                app.open()
                self.assertTrue(_wait(lambda: r._live.over is False))
                turn = app.next()
                self.assertEqual((turn["message"], BEGUN in self.text(turn)),
                                 (receipt.inbox_id, False))
                app.call("done", turn=turn["id"])
                self.assertTrue(_wait(lambda: self.state_of(r, receipt) == "delivered"))
                self.assertFalse(any(x["is_error"] for x in _results(r)))

    def test_a_turn_handed_out_says_so_again_when_the_app_had_not_spoken_yet(self):
        r = self.runner(stop_grace_s=5.0)
        app = Caller(r)
        app.open()
        receipt = r.enqueue(_op("water the bed"))
        turn = app.next()
        self.assertEqual(turn["message"], receipt.inbox_id)
        stopping = threading.Thread(target=r.stop, kwargs={"timeout": 10})
        stopping.start()
        self.assertTrue(_wait(lambda: r._live.cut is not None))
        self.assertEqual(app.raw("done", lease=app.lease, turn=turn["id"], session="m1")[0], 409)
        stopping.join(10)
        later = self.runner(self.home)
        app = Caller(later)
        self.assertTrue(app.open(session="m1")["resume"])       # its last word was waited for
        self.assertIn(BEGUN, self.text(app.next()))

    def test_the_limits_of_a_turn_run_from_when_it_was_taken(self):
        r = self.runner(idle_timeout_s=0.5)
        app = Caller(r)
        app.open()
        receipt = r.enqueue(_op("water the bed"))
        self.offered(r, receipt.inbox_id)
        time.sleep(0.9)                                         # its model still loads
        self.assertEqual(self.state_of(r, receipt), "claimed")
        app.next()
        time.sleep(0.25)
        self.assertEqual(self.state_of(r, receipt), "claimed")
        self.assertTrue(_wait(lambda: self.state_of(r, receipt) == "failed"))

    def test_a_done_for_a_turn_that_was_lost_is_not_said_to_be_taken(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        receipt = r.enqueue(_op("water the bed"))
        turn = app.next()["id"]
        app.call("watch", turn=turn)
        with mock.patch.object(r.inbox, "claim", return_value=[]):      # no next turn yet
            app.open()
            self.assertTrue(_wait(lambda: self.state_of(r, receipt) == "queued"))
            status, out = app.raw("done", lease=app.lease, turn=turn, call="d1")
        self.assertEqual((status, out.get("over")), (409, True))
        self.assertIn(BEGUN, self.text(app.next()))

    def test_a_late_done_of_a_turn_a_limit_ended_is_taken_also_in_the_next_one(self):
        for limit in ("interrupt_grace_s", "idle_timeout_s"):
            with self.subTest(limit=limit):
                r = self.runner(**{limit: 0.4})
                app = Caller(r)
                app.open()
                receipt = r.enqueue(_op("water the bed"))
                turn = app.next()["id"]
                if limit == "interrupt_grace_s":
                    self.assertTrue(r.interrupt())
                self.assertTrue(_wait(lambda: self.state_of(r, receipt) not in ("queued", "claimed")))
                r.enqueue(_op("and the roses"))
                self.assertGreater(app.next()["id"], turn)
                self.assertEqual(app.raw("done", lease=app.lease, turn=turn), (200, {"ok": True}))

    def test_a_program_that_speaks_about_a_turn_it_never_asked_for_has_it(self):
        for verb, body in (("watch", {}), ("event", {"events": []})):
            with self.subTest(verb=verb):
                r = self.runner(idle_timeout_s=1.0)
                app = Caller(r)
                app.open()
                receipt = r.enqueue(_op("water the bed"))
                self.offered(r, receipt.inbox_id)
                live = r._live
                live.active -= 60                               # it was offered a minute ago
                app.call(verb, turn=live.id, **body)
                self.assertLess(time.monotonic() - live.active, 30)
                app.open()                                      # lost with the turn: that counts
                self.offered(r, receipt.inbox_id)
                self.assertIn(BEGUN, str(r._live.content))
                app.call(verb, turn=r._live.id, **body)         # and now it goes quiet
                self.assertTrue(_wait(lambda: self.state_of(r, receipt) == "failed"))

    def test_a_digest_stopped_before_its_session_was_there_is_not_lost(self):
        for taken in (False, True):
            with self.subTest(taken=taken):
                r = self.runner(interrupt_grace_s=0.3)
                (self.home / "STATUS.md").write_text("## Open loops\n\n- prune the hedge\n")
                app = Caller(r)
                app.open()
                self.assertTrue(_wait(lambda: r._digest_id is not None))
                self.offered(r, r._digest_id)
                if taken:
                    app.next()
                self.assertTrue(r.interrupt())
                if taken:
                    app.open()                                  # it died with it
                self.assertTrue(_wait(lambda: self.state_of(r, r._digest_id) == "delivered"))
                r.enqueue(_op("hello"))
                turn = app.next()
                self.assertEqual((turn["source"], turn["fresh"], "prune the hedge" in self.text(turn)),
                                 ("chat", True, True))

    def test_a_message_handed_over_and_never_confirmed_says_so_after_a_cut(self):
        for cut in (True, False):
            with self.subTest(cut=cut):
                r = self.runner()
                app = Caller(r)
                app.open()
                r.enqueue(_op("first"))
                turn = app.next()["id"]
                app.call("watch", turn=turn)
                second = r.enqueue(_op("second")).inbox_id
                self.assertTrue(app.call("watch", turn=turn, wait=10)["messages"])
                if cut:
                    app.call("close")
                    app.open()
                    app.call("done", turn=app.next()["id"])         # the first one, again
                else:
                    app.call("done", turn=turn)                     # it says it has not read it
                again = app.next()
                self.assertEqual((again["message"], BEGUN in self.text(again)), (second, cut))

    def test_a_program_that_gives_the_cousin_back_fails_no_message(self):
        r = self.runner()
        app = Caller(r)
        receipt = r.enqueue(_op("a long job"))
        for n in range(4):
            app.open()
            turn = app.next()
            self.assertEqual(BEGUN in self.text(turn), n > 0)
            app.call("watch", turn=turn["id"])
            app.call("close")
            self.assertTrue(_wait(lambda: self.state_of(r, receipt) == "queued"))
        self.assertFalse(any(x["is_error"] for x in _results(r)))

    def test_the_answer_to_done_is_lost_while_another_message_waits(self):
        r, got, lost, real = self.runner(), [], [], client.Cousin._post

        def post(cousin, verb, body, timeout):
            answer = real(cousin, verb, body, timeout)
            if verb == "done" and not lost:
                lost.append(body["turn"])
                self.assertTrue(_wait(lambda: r._live.id != body["turn"]))
                raise client.Away("the answer was lost")
            return answer
        with mock.patch.object(client, "RETRY_S", (0.1,)), \
                mock.patch.object(client.Cousin, "_post", post):
            app = App(self, r._door.url, r._door.token, ScriptedBrain(slow=True),
                      on_answer=lambda text, turn: got.append((text, turn.lines))).wait_connected()
            one, two = app.cousin.say("first", room="a"), app.cousin.say("second", room="b")
            self.assertTrue(_wait(lambda: len(got) == 2))
        self.assertEqual((got, lost), ([("done", [one]), ("done", [two])], [1]))

    def test_a_done_of_another_turn_is_not_taken_for_the_last_ones(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        r.enqueue(_op("one"))
        first = app.next()["id"]
        r.interrupt()
        app.open()                                              # it never ended the turn
        r.enqueue(_op("two"))
        self.assertGreater(app.next()["id"], first)
        self.assertEqual(app.raw("done", lease=app.lease, turn=first)[0], 409)

    def test_a_retry_says_so_only_when_a_tool_had_run(self):
        ran = {"the program's": ("event", {"events": [{"kind": "tool", "id": "t", "name": "Read"}]}),
               "the cousin's": ("tool", {"name": "memory", "args": {"command": "list"}, "call": "c"})}
        for whose, (verb, body) in ran.items():
            with self.subTest(whose=whose):
                r = self.runner()
                app = Caller(r)
                app.open()
                receipt, begun = r.enqueue(_op("tell Ana")), []
                for n in range(5):
                    turn = app.next()
                    begun.append(BEGUN in self.text(turn))
                    if n == 2:
                        app.call(verb, turn=turn["id"], **body)
                    app.call("done", turn=turn["id"], is_error=True, retry=True, error="a usage limit")
                self.assertEqual(begun, [False, False, False, True, True])
                self.assertIsNone(self.outcome(r, receipt))

    def test_a_digest_that_failed_goes_in_front_of_the_next_message(self):
        r = self.runner()
        (self.home / "STATUS.md").write_text("## Open loops\n\n- prune the hedge\n")
        app, heard = Caller(r), []
        for _ in range(3):
            app.open()
            r.enqueue(_op("hello"))
            turn = app.next()
            heard.append((turn["source"], turn["fresh"], "prune the hedge" in self.text(turn)))
        app.call("done", turn=turn["id"], session="m1")
        turn = app.next()
        heard.append((turn["source"], turn["fresh"], "prune the hedge" in self.text(turn)))
        self.assertEqual(heard, [("boot", True, True), ("boot", True, True), ("chat", True, True),
                                 ("chat", False, False)])

    def test_a_runner_that_died_says_so_with_the_message(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        receipt = r.enqueue(_op("one"))
        app.next()
        r.inbox.done = r.inbox.requeue = lambda *a, **kw: None      # it is killed: nothing is written
        with mock.patch.object(EmbeddedRunner, "_save_session", lambda self: None):
            r.stop(timeout=10)
        box = Inbox(self.home)
        self.assertEqual((box.close_recorded(), box.requeue_stale(0.0)), ([], 1))
        note = self.home / "data" / "runner-restart.json"
        note.write_text("{}")                                   # main's sweep leaves it
        later = self.runner(self.home)
        self.assertFalse(note.exists())
        app = Caller(later)
        app.open()
        turn = app.next()
        self.assertIn(BEGUN, self.text(turn))
        app.call("done", turn=turn["id"])
        self.assertTrue(_wait(lambda: self.state_of(later, receipt) == "delivered"))
        self.assertEqual(json.loads((self.home / "data" / "runner-session.json").read_text())["given"], {})

    def test_a_text_no_store_can_hold_ends_the_turn_all_the_same(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        first = r.enqueue(_op("first"))
        turn = app.next()["id"]
        app.call("watch", turn=turn)
        second = r.enqueue(_op("second"))
        self.assertTrue(app.call("watch", turn=turn, wait=10)["messages"])
        app.call("done", turn=turn, is_error=True, error="no file caf\udce9")
        self.assertTrue(_wait(lambda: self.state_of(r, first) == "failed"))
        self.assertEqual(r.inbox.get(first.inbox_id)["detail"], "no file caf?")
        self.assertEqual(app.next()["message"], second.inbox_id)
        self.assertIsInstance(app.call("say", text="caf\udce9")["id"], int)

    def test_a_message_is_seen_once_the_app_has_it(self):
        r = self.runner()
        say = lambda body, n: r.enqueue(dataclasses.replace(_op(body), message_id=n))
        state = lambda n: r.inbox.reading("priya")[n]["state"]
        app = Caller(r)
        app.open()
        say("first", 11)
        self.assertTrue(_wait(lambda: r._live is not None))
        time.sleep(2 * r.poll_s)                        # offered: the app may be loading its model
        self.assertEqual(state(11), "waiting")
        turn = app.next()["id"]
        self.assertTrue(_wait(lambda: state(11) == "seen"))
        app.call("watch", turn=turn)
        second = say("second", 12)
        self.assertTrue(app.call("watch", turn=turn, wait=10)["messages"])
        time.sleep(2 * r.poll_s)
        self.assertEqual(state(12), "waiting")
        app.call("watch", turn=turn, seen=[second.inbox_id])
        self.assertTrue(_wait(lambda: state(12) == "seen"))
        app.call("done", turn=turn)

    def test_a_result_that_cannot_be_written_keeps_no_row(self):
        for broken in ("the row's", "the turn's"):
            with self.subTest(broken=broken):
                r = self.runner()
                app = Caller(r)
                app.open()
                first = r.enqueue(_op("first"))
                turn = app.next()["id"]
                app.call("watch", turn=turn)
                second = r.enqueue(_op("second"))
                self.assertTrue(app.call("watch", turn=turn, wait=10)["messages"])
                where = r.inbox if broken == "the row's" else r.stream
                name = "done" if where is r.inbox else "append"
                real, failed = getattr(where, name), []

                def once(*args, **kw):
                    if not failed and (name == "done" or args[0] == "result"):
                        failed.append(args)
                        raise TypeError("no such text")
                    return real(*args, **kw)
                with mock.patch.object(where, name, once):
                    app.call("done", turn=turn, seen=[second.inbox_id])
                    self.assertTrue(_wait(lambda: self.state_of(r, second) == "delivered"))
                self.assertTrue(failed)
                self.assertEqual(self.state_of(r, first), "delivered")
                self.assertTrue(_wait(lambda: r.state() == "idle"))

    def test_a_turn_the_runner_itself_failed_in_leaves_no_row_claimed(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        receipt = r.enqueue(_op("first"))
        turn = app.next()["id"]
        with mock.patch.object(r, "_settle", side_effect=TypeError("a bug")):
            app.call("done", turn=turn)
            self.assertTrue(_wait(lambda: self.state_of(r, receipt) == "failed"))
        self.assertIn("a bug", r.inbox.get(receipt.inbox_id)["detail"])
        r.enqueue(_op("second"))
        self.assertIn("second", self.text(app.next()))

    def test_a_body_the_queen_took_is_taken_here(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        r.enqueue(_op("one"))
        turn = app.next()["id"]
        app.call("event", turn=turn, events=[{"kind": "text", "text": "\u00e9" * 500_000}])


class TestSessions(EmbeddedCase):
    def app(self, r, brain, **kw):
        return App(self, r._door.url, r._door.token, brain, **kw).wait_connected()

    def test_an_app_that_comes_back_with_its_session_goes_on_in_it(self):
        r = self.runner()
        state = self.home / "app.json"
        first = self.app(r, ScriptedBrain(), state=state)
        r.enqueue(_op("one"))
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))
        first.close()
        self.assertTrue(first.brain.closed)
        again = self.app(r, ScriptedBrain(), state=state)
        r.enqueue(_op("two"))
        self.assertTrue(_wait(lambda: len(_results(r)) == 2))
        self.assertEqual([s for s, _ in again.brain.started], ["model-1"])
        self.assertEqual(len(again.brain.asked), 1)          # no digest: nothing was lost

    def test_an_app_without_it_starts_a_new_one_from_the_digest(self):
        r = self.runner()
        first = self.app(r, ScriptedBrain())
        r.enqueue(_op("one"))
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))
        first.close()
        again = self.app(r, ScriptedBrain())
        r.enqueue(_op("two"))
        self.assertTrue(_wait(lambda: len(again.brain.asked) == 2))     # in one turn or in two
        self.assertEqual([s for s, _ in again.brain.started], [None])
        self.assertIn("[system] boot from runner", again.brain.asked[0])
        self.assertIn("two", again.brain.asked[1])

    def test_the_runner_restarts_and_the_app_goes_on(self):
        r = self.runner()
        app = self.app(r, ScriptedBrain())
        r.enqueue(_op("one"))
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))
        r.stop(timeout=10)
        later = self.runner(self.home)
        app.cousin.queen, app.cousin._token = later._door.url, later._door.token
        later.enqueue(_op("two"))
        self.assertTrue(_wait(lambda: len(_results(later)) == 1))
        self.assertEqual([s for s, _ in app.brain.started], [None, "model-1"])

    def test_a_program_that_opens_again_in_its_first_turn_starts_anew(self):
        # with an old session on file, and whether or not it says so
        for claims in (None, "old"):
            with self.subTest(claims=claims):
                r = self.runner()
                app = Caller(r)
                app.open()
                r.enqueue(_op("one"))
                app.call("done", turn=app.next()["id"], session="old")
                self.assertFalse(app.open()["resume"])          # it could not go on in it
                r.enqueue(_op("two"))
                turn = app.next()
                self.assertTrue(turn["fresh"])
                app.call("watch", turn=turn["id"])
                self.assertFalse(app.open(session=claims)["resume"])
                turn = app.next()
                self.assertTrue(turn["fresh"])
                self.assertIn("system", turn)

    def test_a_session_named_in_the_turn_it_began_in_can_be_gone_on_with(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        r.enqueue(_op("one"))
        turn = app.next()
        self.assertTrue(turn["fresh"])
        app.call("event", turn=turn["id"], events=[], session="new")
        self.assertTrue(app.open(session="new")["resume"])
        self.assertFalse(app.next()["fresh"])

    def test_a_late_done_brings_no_old_session_back(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        r.enqueue(_op("one"))
        turn = app.next()["id"]
        app.call("done", turn=turn, session="old")
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))
        self.assertFalse(app.open()["resume"])
        app.call("done", turn=turn, session="old")              # its answer had been lost
        self.assertFalse(app.open(session="old")["resume"])

    def test_an_app_that_names_no_session_goes_on_after_its_first_turn(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        for body, fresh in (("one", True), ("two", False)):
            r.enqueue(_op(body))
            turn = app.next()
            self.assertEqual(turn["fresh"], fresh, body)
            app.call("done", turn=turn["id"])

    def test_a_session_lost_at_an_open_is_not_taken_up_again_later(self):
        r = self.runner()
        app = Caller(r)
        app.open()
        r.enqueue(_op("one"))
        app.call("done", turn=app.next()["id"], session="old")
        self.assertFalse(app.open()["resume"])
        r.enqueue(_op("two"))
        app.call("done", turn=app.next()["id"])                 # in a new one it does not name
        self.assertFalse(app.open(session="old")["resume"])

    def test_two_programs_on_one_state_file_are_told_apart(self):
        r = self.runner()
        state = self.home / "app.json"
        self.app(r, ScriptedBrain(), state=state)
        second = App(self, r._door.url, r._door.token, ScriptedBrain(), state=state)
        self.assertTrue(_wait(lambda: second.failed is not None))
        self.assertIn("already runs this cousin", str(second.failed))

    def test_a_rollover_asks_for_the_handoff_then_starts_a_new_session(self):
        r = self.runner()

        def script(turn, content):
            if turn.kind == "handoff":
                turn.tool("handoff", {"position": "beds 1 to 3 are watered",
                                      "next_action": "water bed 4", "status": "- bed 4"})
        app = self.app(r, ScriptedBrain(script=script))
        r.enqueue(_op("one"))
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))
        before = boot.read_generation(self.home)
        out = r.rollover("asked")
        self.assertTrue(out["ok"], out)
        self.assertEqual(boot.read_generation(self.home), before + 1)
        self.assertIn("beds 1 to 3 are watered", (self.home / "data" / "handoff.md").read_text())
        self.assertTrue(_wait(lambda: len(app.brain.started) == 2))
        self.assertTrue(_wait(lambda: "beds 1 to 3 are watered" in app.brain.asked[-1]))
        self.assertEqual(app.brain.asked[-1].count("[system] boot from runner"), 1)

    def test_no_handoff_from_the_model_is_an_emergency_one(self):
        r = self.runner()
        self.app(r, ScriptedBrain())
        r.enqueue(_op("one"))
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))
        self.assertTrue(r.rollover("asked")["ok"])

        def done():
            return [e["payload"]["handoff"] for e in r.events() if e["kind"] == "rollover"
                    and e["payload"].get("phase") == "done"]
        self.assertTrue(_wait(done))
        self.assertEqual(done(), ["emergency"])

    def test_a_full_context_rolls_over_by_itself(self):
        r = self.runner()
        full = {"context_percent": 97, "usage": {"input_tokens": 5}, "cost_usd": 0.25}
        app = self.app(r, ScriptedBrain(script=lambda turn, _: full if "one" in turn.content[0][
            "text"] else {"context_percent": 3}))
        r.enqueue(_op("one"))
        self.assertTrue(_wait(lambda: any(e["payload"].get("phase") == "done" for e in r.events()
                                          if e["kind"] == "rollover")))
        self.assertTrue(_wait(lambda: len(app.brain.started) == 2))
        spent = [e["payload"] for e in r.events() if e["kind"] == "usage"]
        self.assertEqual(spent[0]["cost_usd"], 0.25)

    def test_an_app_lost_in_the_handoff_leaves_the_rollover_waiting(self):
        r = self.runner(lease_s=0.8)
        app = Caller(r)
        app.open()
        r.enqueue(_op("one"))
        app.call("done", turn=app.next()["id"], session="m1")
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))
        before = boot.read_generation(self.home)
        r.enqueue(Item("system", "flip", "asked", sender="Priya"))
        self.assertEqual(app.next()["kind"], "handoff")
        self.assertTrue(_wait(lambda: any(e["payload"].get("phase") == "requeued" for e in r.events()
                                          if e["kind"] == "rollover")))
        self.assertEqual(boot.read_generation(self.home), before)
        self.assertTrue(app.open(session="m1")["resume"])
        self.assertEqual(app.next()["kind"], "handoff")


    def handoff_asked(self, r, app):
        app.open()
        r.enqueue(_op("one"))
        app.call("done", turn=app.next()["id"], session="m1")
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))
        r.enqueue(Item("system", "flip", "asked", sender="Priya"))
        return boot.read_generation(self.home)

    def ended(self, r):
        return [e["payload"]["handoff"] for e in r.events() if e["kind"] == "rollover"
                and e["payload"].get("phase") == "done"]

    def test_a_program_that_dies_in_the_handoff_holds_nobody_up(self):
        r = self.runner()
        app = Caller(r)
        before = self.handoff_asked(r, app)
        self.assertEqual(app.next()["kind"], "handoff")
        waiting = r.enqueue(_op("are you there?"))
        app.call("close")                                       # given back: that is no death
        app.open(session="m1")
        self.assertEqual(app.next()["kind"], "handoff")
        app.open(session="m1")
        self.assertEqual(app.next()["kind"], "handoff")
        app.open(session="m1")
        self.assertTrue(_wait(lambda: self.ended(r) == ["emergency"]))
        self.assertEqual(boot.read_generation(self.home), before + 1)
        app.call("done", turn=app.next()["id"], session="m2")   # the digest
        self.assertEqual(app.next()["message"], waiting.inbox_id)

    def test_a_handoff_no_program_took_waits_for_one_that_does(self):
        r = self.runner(handoff_deadline_s=0.4)
        app = Caller(r)
        before = self.handoff_asked(r, app)
        for _ in range(4):
            self.assertTrue(_wait(lambda: r._live.handoff and not r._live.over))
            time.sleep(0.5)                                     # longer than it may take to answer
            app.open(session="m1")
        self.assertEqual((self.ended(r), boot.read_generation(self.home)), ([], before))
        self.assertEqual(app.next()["kind"], "handoff")
        self.assertTrue(_wait(lambda: self.ended(r) == ["emergency"]))      # taken, never answered

    def test_a_handoff_no_model_can_be_asked_for_is_not_asked_for_ever(self):
        r = self.runner(handoff_again_s=0.6)
        app = Caller(r)
        self.handoff_asked(r, app)
        rounds = 0
        while not self.ended(r) and rounds < 100:
            turn = app.next(wait=0.2)
            if turn is not None and turn["kind"] == "handoff":
                rounds += 1
                app.call("done", turn=turn["id"], is_error=True, retry=True, error="a usage limit")
                time.sleep(0.1)
        self.assertEqual(self.ended(r), ["emergency"])
        self.assertGreater(rounds, 1)


class TestTheProgram(EmbeddedCase):
    def answers(self, script, **kw):
        r, got = self.runner(), []
        app = App(self, r._door.url, r._door.token, ScriptedBrain(script=script, **kw),
                  on_answer=lambda text, turn: got.append((text, turn))).wait_connected()
        return r, app, got

    def test_the_answer_to_a_line_comes_back_to_the_program(self):
        def script(turn, content):
            turn.text("Let me look.")
            turn.tool("memory", {"command": "recall", "keyword": "roses"})
            turn.text("The roses ")
            turn.text("are fine.")
        r, app, got = self.answers(script)
        app.brain.ask = lambda content, turn: script(turn, content) or {}
        r.enqueue(_op("the operator's turn is not the program's"))
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))
        line = app.cousin.say("how are the roses?", room="kitchen", sender="Ana")
        self.assertTrue(_wait(lambda: got))
        (text, turn), = got
        self.assertEqual(text, "The roses are fine.")
        self.assertEqual((turn.thread, turn.lines, turn.sender),
                         ("channel:greenhouse/kitchen", [line], "Ana"))

    def test_a_turn_that_failed_answers_none_and_says_why(self):
        r, app, got = self.answers(None, fail_first=True)
        app.cousin.say("hello")
        self.assertTrue(_wait(lambda: got))
        self.assertEqual((got[0][0], got[0][1].error), (None, "RuntimeError: scripted failure"))

    def test_a_model_that_cannot_be_started_fails_no_message(self):
        r, got = self.runner(), []
        brain = ScriptedBrain()
        start, tries = brain.start, []

        def flaky(boot, session=None):
            tries.append(session)
            if len(tries) == 1:
                raise OSError("no model here")
            start(boot, session)
        brain.start = flaky
        with mock.patch.object(client, "RETRY_S", (0.1,)):
            app = App(self, r._door.url, r._door.token, brain,
                      on_answer=lambda text, turn: got.append((text, turn.fresh))).wait_connected()
            app.cousin.say("hello")
            self.assertTrue(_wait(lambda: got))
        self.assertEqual((got, tries), ([("done", True)], [None, None]))
        self.assertIn("no model here", _results(r)[0]["error"])

    def test_the_answer_stands_when_watch_hears_of_the_end_first(self):
        told = []
        cousin = client.Cousin("http://x", "t", "greenhouse", log=told.append)
        turn = client.Turn(cousin, {"id": 1, "content": [], "thread": "channel:greenhouse"})
        got = []
        cousin._on_answer = lambda text, turn: got.append(text)
        brain = ScriptedBrain()
        brain.ask = lambda content, turn: turn.text("It runs.") or {}
        brain.interrupt = lambda: told.append("interrupt")
        ended = []

        def call(verb, **body):
            if verb == "done":                   # the long poll is answered before `done` is
                ended.append(True)
                cousin._watch(brain, turn)
                return {"ok": True}
            return {"over": bool(ended)}
        cousin._call = call
        with mock.patch.object(client.threading, "Thread"):
            cousin._turn(brain, turn)
        self.assertEqual((got, told), (["It runs."], []))

    def interrupted(self, *answers):
        """The brain's interrupts in a turn whose `watch` says `answers`, one after another."""
        cousin, stops, answers = client.Cousin("http://x", "t", "greenhouse"), [], list(answers)
        turn = client.Turn(cousin, {"id": 1, "content": []})
        cousin._call = lambda verb, **body: {"interrupt": True} if verb == "event" else answers.pop(0)
        brain = ScriptedBrain()
        brain.interrupt = lambda: stops.append(turn._asking)

        def ask(content, turn):
            turn.text("I begin.")                # its answer brings the interrupt first
            cousin._watch(brain, turn)
        brain.ask = ask
        turn._ask(brain, [])
        self.assertTrue(turn.interrupted.is_set())
        self.assertEqual(turn._ask(brain, []), {})       # and it is not asked again
        return stops

    def test_an_interrupt_reaches_the_model_once_whoever_hears_it_first(self):
        stop, over = {"over": False, "interrupt": True}, {"over": True}
        self.assertEqual(self.interrupted(stop, stop, over), [True])
        self.assertEqual(self.interrupted(over), [True])

    def test_what_a_reminder_brings_is_not_the_answer(self):
        r = self.runner(extra="")
        got, asked = [], []

        def script(turn, content):
            asked.append(content)
            if len(asked) == 1:
                r.enqueue(_op("and you?"))
                _wait(lambda: turn._waiting, timeout=10)
                turn.messages()
                turn.text("The answer.")
            else:
                turn.text("I should have replied to Ana.")
        app = App(self, r._door.url, r._door.token, ScriptedBrain(), on_answer=lambda text, turn:
                  got.append(text)).wait_connected()
        app.brain.ask = lambda content, turn: script(turn, content) or {}
        app.cousin.say("hello")
        self.assertTrue(_wait(lambda: got))
        self.assertEqual((len(asked), got), (2, ["The answer."]))

    def test_a_program_that_crashed_with_no_state_waits_its_lease_out(self):
        r = self.runner(lease_s=2.0)
        Caller(r, instance="the-one-that-crashed").open()
        app = App(self, r._door.url, r._door.token, ScriptedBrain()).wait_connected()
        self.assertTrue(app.cousin.connected)

    def test_a_program_that_is_alive_is_not_waited_for(self):
        r = self.runner()
        App(self, r._door.url, r._door.token, ScriptedBrain()).wait_connected()
        second = App(self, r._door.url, r._door.token, ScriptedBrain(), name="kiosk")
        self.assertTrue(_wait(lambda: second.failed is not None, timeout=15))
        self.assertEqual(second.failed.status, 409)

    def test_a_model_slow_to_come_back_keeps_the_lease(self):
        r = self.runner(lease_s=1.0)
        r._session, r._fresh = "m1", False
        app = Caller(r)
        self.assertTrue(app.open(session="m1")["resume"])
        state = self.home / "app.json"
        state.write_text(json.dumps({"instance": "i1", "session": "m1"}))
        brain = ScriptedBrain()
        brain.loads_s = 3.0
        app = App(self, r._door.url, r._door.token, brain, state=state).wait_connected()
        r.enqueue(_op("hello"))
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))
        self.assertEqual([s for s, _ in brain.started], ["m1"])

    def test_say_while_it_is_opened_again_says_away(self):
        r = self.runner()
        app = App(self, r._door.url, r._door.token, ScriptedBrain()).wait_connected()
        app.cousin._lease = "an old one"
        with self.assertRaises(client.Away):
            app.cousin.say("hello")

    def test_a_message_said_while_the_model_finishes_is_asked_in_the_same_turn(self):
        r = self.runner()
        late = []

        def script(turn, content):
            if not late:
                late.append(r.enqueue(_op("and bed 4")))
                _wait(lambda: turn._waiting, timeout=10)
        app = App(self, r._door.url, r._door.token, ScriptedBrain(script=script)).wait_connected()
        first = r.enqueue(_op("water bed 3"))
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))
        self.assertEqual(_results(r)[0]["inbox_ids"], [first.inbox_id, late[0].inbox_id])
        self.assertIn("and bed 4", app.brain.asked[-1])

    def test_stop_gives_the_cousin_back_at_once(self):
        r = self.runner()
        app = App(self, r._door.url, r._door.token, ScriptedBrain(slow=True)).wait_connected()
        receipt = r.enqueue(_op("slow"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        app.close()
        self.assertFalse(r.app_status()["connected"])
        self.assertTrue(_wait(lambda: r.inbox.get(receipt.inbox_id)["state"] == "queued"))

    def test_the_key_follows_no_redirect(self):
        asked = []

        class Elsewhere(BaseHTTPRequestHandler):
            def do_POST(self):
                asked.append((self.path, self.headers.get("Authorization")))
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:%d/other" % server.server_address[1])
                self.send_header("Content-Length", "0")
                self.end_headers()
            do_GET = do_POST

            def log_message(self, *args):
                pass
        server = HTTPServer(("127.0.0.1", 0), Elsewhere)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        cousin = client.Cousin("http://127.0.0.1:%d" % server.server_address[1], "t", "greenhouse")
        with self.assertRaisesRegex(client.Refused, "/other"):
            cousin.run(ScriptedBrain())
        self.assertEqual(asked, [("/hive/embed/open", "Bearer t")])

    def test_say_before_it_is_connected_says_so(self):
        with self.assertRaises(client.Away):
            client.Cousin("http://127.0.0.1:9", "t", "greenhouse").say("hello")


class FakeClient:
    """ClaudeSDKClient with no process behind it: it keeps its options."""

    def __init__(self, options):
        self.options = options

    async def connect(self):
        pass

    async def disconnect(self):
        pass


@unittest.skipUnless(importlib.util.find_spec("claude_agent_sdk"), "needs the sdk extra")
class TestTheClaudeBrain(unittest.TestCase):
    """AgentSdkBrain's own rules; what the model does with it needs a login."""

    def brain(self, **kw):
        import claude_agent_sdk
        patcher = mock.patch.object(claude_agent_sdk, "ClaudeSDKClient", FakeClient)
        patcher.start()
        self.addCleanup(patcher.stop)
        brain = client.AgentSdkBrain(**kw)
        self.addCleanup(brain.close)
        brain.start({"system": "you are wren", "tools": [
            {"name": "reply", "description": "answer", "input_schema": {"type": "object"}}]})
        return brain

    def before(self, brain, tool):
        out = brain._run(brain._before({"tool_name": tool, "tool_input": {}}, "t1", None))
        return (out.get("hookSpecificOutput") or {}).get("permissionDecision", "allow")

    def test_a_hook_of_the_programs_runs_beside_the_policy_never_instead(self):
        from claude_agent_sdk import HookMatcher
        mine = HookMatcher(matcher="Bash", hooks=[])
        brain = self.brain(options={"hooks": {"PreToolUse": [mine], "Stop": [mine]}, "max_turns": 4})
        options = brain._client.options
        self.assertEqual(options.hooks["PreToolUse"][0].hooks, [brain._before])
        self.assertIs(options.hooks["PreToolUse"][1], mine)
        self.assertEqual((options.hooks["Stop"], options.max_turns), ([mine], 4))

    def test_options_cannot_take_the_cousins_place(self):
        for key in ("system_prompt", "mcp_servers", "resume", "tools"):
            with self.assertRaisesRegex(ValueError, key):
                client.AgentSdkBrain(options={key: None})

    def test_a_tool_is_asked_about_with_no_turn_and_after_one(self):
        brain = self.brain()
        self.assertEqual(self.before(brain, "Bash"), "deny")
        turn = mock.Mock()
        turn.may.return_value = (True, "")
        brain._turn = turn
        self.assertEqual(self.before(brain, "Bash"), "allow")
        turn.may.side_effect = client.Away("no console")
        self.assertEqual(self.before(brain, "Bash"), "deny")
        self.assertEqual(self.before(brain, "mcp__cousin__reply"), "allow")    # decided over there

    def test_what_the_model_writes_after_its_last_tool_is_the_answer(self):
        import claude_agent_sdk as sdk
        brain, sent = self.brain(), []

        def wrote(*blocks):
            return sdk.AssistantMessage(content=list(blocks), model="m")

        async def query(_messages):
            pass

        async def answers():
            yield wrote(sdk.TextBlock("I look first."))
            yield wrote(sdk.ToolUseBlock("t1", "mcp__pumps__state", {}))
            yield sdk.UserMessage(content=[sdk.ToolResultBlock("t1", "stopped")])
            yield wrote(sdk.TextBlock("The pump stopped."))
            yield sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
                                    num_turns=2, session_id="s")
        brain._client.query, brain._client.receive_response = query, answers
        cousin = SimpleNamespace(_call=lambda verb, **kw: sent.append(kw["events"][0]) or {})
        turn = client.Turn(cousin, {"id": 1, "content": []})
        self.assertNotIn("is_error", brain.ask([], turn))
        self.assertEqual(turn._answer(), "The pump stopped.")
        self.assertEqual([e["kind"] for e in sent], ["text", "tool", "tool_result", "text"])

    def test_a_refusal_before_anything_ran_can_wait(self):
        brain = self.brain()

        def result(status, turns=1):
            return brain._run(brain._result(SimpleNamespace(
                session_id="s", total_cost_usd=0.0, usage={}, num_turns=turns, is_error=True,
                api_error_status=status, result="no", errors=None, subtype="error"), None))["retry"]
        self.assertEqual([result(429), result(529), result(400), result(429, turns=3)],
                         [True, True, False, False])


if __name__ == "__main__":
    unittest.main()
