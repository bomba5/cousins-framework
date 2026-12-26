"""The live test: the REAL `opencode serve`
through the real OpencodeRunner (runner_for, no server_factory), against
the loopback fake provider (tests/runner/_fake_provider.py). No
credentials: the account is an `endpoint` account pointed at the fake
provider, whose model is `local/m1`. No network: the models.dev fetch is
off (`[agent] opencode_models_fetch = false`) and the plugin dependency
is seeded, so the test also runs in a network namespace with
only loopback, as it was measured.

Opt in: COUSIN_LIVE_OPENCODE=1 and OPENCODE_BIN=<the pinned opencode>.
Each test starts one server in a throwaway root and stops it (the server's
process group is killed if a stop failed). Besides the runner's outcomes,
each test pins the raw event shapes the fake server models: the
first idle after an announced prompt ends a turn, an abort or a failure
sends session.error before a doubled idle pair, a prompt sent while busy
is answered by the same run. A mismatch here is the fake lying."""
import contextlib
import json
import os
import queue
import signal
import sqlite3
import struct
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

from cousin_lib import memory, review_gate, skills
from cousin_lib.delivery import Item
from cousin_lib.runner import auth, hooks, opencode
from cousin_lib.runner.main import runner_for
from cousin_lib.runner.opencode import PLUGIN_DEPENDENCY, OpencodeRunner
from tests._hermetic import HermeticCase
from tests.runner._fake_provider import FakeProvider

BIN = os.environ.get("OPENCODE_BIN")
LIVE = os.environ.get("COUSIN_LIVE_OPENCODE") == "1" and bool(BIN)
BOOT_S = 90.0       # the health bound (60 s) plus the instance bootstrap
TURN_S = 60.0


def _wait(pred, timeout, step=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(step)
    return False


def _op(body):
    return Item("operator:priya", "chat", body, sender="Priya")


def sig(event):
    """What the runner reads of one raw opencode event; None for the rest."""
    t, p = event.get("type"), event.get("properties") or {}
    if t == "message.updated":
        info = p.get("info") or {}
        s = "msg.%s" % info.get("role")
        if info.get("error"):
            s += ":error=%s" % info["error"].get("name")
        elif info.get("finish"):
            s += ":%s" % info["finish"]
        return s
    if t == "message.part.updated":
        part = p.get("part") or {}
        s = "part.%s" % part.get("type")
        if part.get("type") == "tool":
            s += ":%s" % (part.get("state") or {}).get("status")
        elif part.get("type") in ("text", "reasoning"):
            s += ":end" if (part.get("time") or {}).get("end") else ":open"
        return s
    if t == "session.status":
        return "status.%s" % (p.get("status") or {}).get("type")
    if t == "session.error":
        return "error.%s" % (p.get("error") or {}).get("name")
    if t == "session.idle":
        return t
    return None


class _Recording(queue.Queue):
    """The runner's event queue, keeping every raw event it was given."""

    def __init__(self):
        super().__init__()
        self.raw = []

    def put(self, item, block=True, timeout=None):
        self.raw.append(item)
        return super().put(item, block, timeout)


@unittest.skipUnless(LIVE, "set COUSIN_LIVE_OPENCODE=1 and OPENCODE_BIN=<the pinned opencode>")
class TestLiveOpencode(HermeticCase):
    def boot(self, script, *, account="", agent="", prompt_tokens=(11,)):
        tmp = tempfile.TemporaryDirectory(prefix="oc-live-")
        self.addCleanup(tmp.cleanup)
        self.provider = FakeProvider(script, prompt_tokens=prompt_tokens).start()
        self.addCleanup(self.provider.close)
        root = Path(tmp.name)
        self.home = root / "cousins" / "wren"
        for sub in ("data", "run", "memory"):
            (self.home / sub).mkdir(parents=True)
        (root / "config").mkdir()
        (root / "config" / "accounts.toml").write_text(
            '[accounts.lab]\nkind = "opencode"\nendpoint = "%s"\nendpoint_model = "m1"\n'
            % self.provider.url + account)
        (self.home / "cousin.toml").write_text(
            '[cousin]\nslug = "wren"\nname = "Wren"\n\n[agent]\nrunner = "opencode"\n'
            'account = "lab"\nmodel = "local/m1"\nopencode_bin = "%s"\n'
            'opencode_models_fetch = false\nreply_gate = false\npeer_gate = false\n' % BIN + agent)
        return self.up()

    def up(self):
        self.whole = runner_for(self.home)      # the primary, or the set around it
        r = getattr(self.whole, "primary", self.whole)
        self.assertIsInstance(r, OpencodeRunner)
        self.raw = r._events = _Recording()
        for each in getattr(self.whole, "sides", {}).values():
            self.addCleanup(self._kill, each)
        self.addCleanup(self._kill, r)
        self.whole.start()
        self.assertTrue(_wait(lambda: r.opencode_session is not None or r.fatal, BOOT_S),
                        "no session within %ss" % BOOT_S)
        self.assertIsNone(r.fatal)
        self.runner = r
        return r

    def _kill(self, r):
        r.stop(timeout=15)
        server = r._server
        if server is not None and server.alive():      # never leave a server behind
            try:
                os.killpg(server.pid, signal.SIGKILL)
            except OSError:
                pass
        self.assertFalse(server is not None and server.alive(), "opencode serve still running")

    def outcome(self, receipt):
        row = self.runner.inbox.get(receipt.inbox_id)
        return row["outcome"] if row["state"] == "done" else None

    def done(self, receipt, timeout=TURN_S):
        self.assertTrue(_wait(lambda: self.outcome(receipt) is not None, timeout),
                        "row %d not closed; events: %s" % (receipt.inbox_id, self.kinds()))
        # the row closes just before its result is written
        self.assertTrue(_wait(lambda: any(receipt.inbox_id in x["inbox_ids"]
                                          for x in self.payloads("result")), 10))
        return self.outcome(receipt)

    def kinds(self):
        return [e["kind"] for e in self.runner.events()]

    def payloads(self, kind):
        return [e["payload"] for e in self.runner.events() if e["kind"] == kind]

    def sigs(self):
        return [s for s in (sig(e) for e in list(self.raw.raw)) if s]

    def settled_tail(self):
        """Wait until opencode has emitted its whole tail (the doubled
        idle after an abort or a failure comes after the runner settled)."""
        time.sleep(1.5)
        return self.sigs()

    # -- (0) what a prompt carries, and a refusal opencode waits out ----------------
    def png(self, side):
        """A picture of noise, so it is about 3 bytes a pixel."""
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data \
                + struct.pack(">I", zlib.crc32(kind + data))
        rows = b"".join(b"\0" + os.urandom(side * 3) for _ in range(side))
        path = self.home / "data" / "noise.png"
        path.write_bytes(b"\x89PNG\r\n\x1a\n"
                         + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0))
                         + chunk(b"IDAT", zlib.compress(rows, 0)) + chunk(b"IEND", b""))
        return path

    def content(self):
        """The last user message of each agent request, as the provider got it."""
        return [c["body"]["messages"][-1]["content"] for c in self.provider.chats()]

    def test_an_image_reaches_a_model_that_reads_them(self):
        r = self.boot([("text", "seen")], account="endpoint_images = true\n",
                      agent='effort = "high"\n')
        shot = self.png(1000)
        a = r.enqueue(Item("operator:priya", "chat", "look", sender="Priya",
                           attachments=(str(shot),)))
        self.assertEqual(self.done(a), "delivered")
        text, picture = self.content()[0]
        self.assertTrue(text["text"].endswith("[image: noise.png]"), text)
        self.assertTrue(picture["image_url"]["url"].startswith("data:image/"))
        self.assertGreater(len(picture["image_url"]["url"]), 100_000)
        # a local endpoint's model has no effort: said, not sent
        self.assertEqual([p["has"] for p in self.payloads("system")
                          if p.get("subtype") == "effort_off"], [[]])

    def test_a_model_without_image_input_is_told_so(self):
        r = self.boot([("text", "ok")])
        a = r.enqueue(Item("operator:priya", "chat", "look", sender="Priya",
                           attachments=(str(self.png(8)),)))
        self.assertEqual(self.done(a), "delivered")
        self.assertIn("does not support image input", json.dumps(self.content()[0]))

    def held(self, r):
        """How many pictures opencode's session holds."""
        return sum(p["type"] == "file" for m in r._client.messages(r.opencode_session)
                   for p in m["parts"])

    def look(self, r, path, body="look"):
        return r.enqueue(Item("operator:priya", "chat", body, sender="Priya",
                              attachments=(str(path),)))

    def test_a_picture_the_provider_refuses_is_left_out_of_the_session(self):
        r = self.boot([("status", 400, "this model takes no images"), ("text", "words only"),
                       ("text", "and on")], account="endpoint_images = true\n")
        a = self.look(r, self.png(8))
        self.assertEqual(self.done(a), "delivered")
        b = r.enqueue(_op("next"))
        self.assertEqual(self.done(b), "delivered")
        sent = [json.dumps(c["body"]["messages"]) for c in self.provider.chats()]
        self.assertEqual(["image_url" in s for s in sent], [True, False, False])
        self.assertIn("sending them failed. APIError: this model takes no images", sent[2])

    def test_a_refused_picture_beside_another_message_costs_neither(self):
        r = self.boot([("slow", 3, "one"), ("status", 400, "this model takes no images"),
                       ("text", "two"), ("text", "three")], account="endpoint_images = true\n")
        a = r.enqueue(_op("words"))
        self.provider.wait(lambda reqs: any(q.get("chat") and not q.get("aux") for q in reqs),
                           TURN_S)
        b = self.look(r, self.png(8))
        c = r.enqueue(_op("and words"))
        self.assertEqual([self.done(x) for x in (b, c)], ["delivered"] * 2)
        self.assertIsNotNone(self.outcome(a))
        self.assertEqual(self.held(r), 0)

    def test_a_picture_opencode_cannot_decode_costs_nobody_a_turn(self):
        r = self.boot([("slow", 3, "one"), ("text", "two"), ("text", "three")],
                      account="endpoint_images = true\n")
        broken = self.home / "data" / "broken.png"
        broken.write_bytes(b"not a picture")
        a = r.enqueue(_op("words"))
        self.provider.wait(lambda reqs: any(q.get("chat") and not q.get("aux") for q in reqs),
                           TURN_S)
        b = self.look(r, broken)
        self.assertEqual([self.done(x) for x in (a, b)], ["delivered"] * 2)
        c = self.look(r, broken, "alone")
        self.assertEqual(self.done(c), "delivered")
        self.assertIn("sending them failed. UnknownError: ImageDecodeError: Image could not be"
                      " decoded]", self.content()[-1])

    def test_a_side_session_answers_a_peer_while_the_primary_works(self):
        r = self.boot([("slow", 25, "the long task"), ("text", "hi Testa")],
                      agent='\n[agent.sessions]\npeer = "own"\n')
        side = self.whole.sides["peer"]
        self.assertTrue(_wait(lambda: side.opencode_session or side.fatal, BOOT_S))
        self.assertIsNone(side.fatal)
        a = r.enqueue(_op("a long task"))
        self.provider.wait(lambda reqs: any(q.get("chat") and not q.get("aux") for q in reqs),
                           TURN_S)
        b = r.enqueue(Item("peer:testa", "chat", "quick question", sender="Testa"))
        self.assertTrue(_wait(lambda: self.outcome(b) == "delivered", TURN_S))
        self.assertEqual((r.state(), self.outcome(a)), ("running", None))
        self.assertIn("SIDE SESSION: peer threads of wren", self.provider.chats()[1]["last_user"])
        self.assertEqual(self.done(a), "delivered")
        self.assertEqual([p["text"] for p in self.payloads("text")], ["the long task"])
        self.assertEqual([e["payload"]["text"] for e in side.events() if e["kind"] == "text"],
                         ["hi Testa"])

    def test_a_usage_limit_is_waited_out_inside_the_turn(self):
        r = self.boot([("status", 429, "Rate limit reached for m1"), ("text", "back")])
        a = r.enqueue(_op("hello"))
        self.assertEqual(self.done(a), "delivered")
        self.assertTrue(_wait(lambda: [p["to"] for p in self.payloads("state")][-4:] == [
            "running", "rate_limited", "running", "idle"], 10), self.payloads("state"))
        self.assertIn("status.retry", self.sigs())

    def test_the_model_is_offered_the_approved_skills_alone(self):
        """Folders opencode would read by itself hold a skill each; the
        export holds one, under its full name. The list is in the system
        prompt, and a skill off the list is refused."""
        def skill(folder, name):
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_text(
                '---\nname: "%s"\ndescription: "Use when testing."\n---\n\nbody of %s\n'
                % (name, name))

        def export(root, home, slug, **kw):
            base = skills.export_dir(home) / "personal"
            skill(base / "skills" / "board-check", "personal:board-check")
            for place in (".claude", ".agents"):
                skill(home / place / "skills" / "planted", "planted-%s" % place[1:])
            return [base], {"loaded": ["personal:board-check"], "skipped": []}
        with mock.patch.object(skills, "export_plugins", export):
            r = self.boot([("tool", "skill", {"name": "personal:board-check"}),
                           ("tool", "skill", {"name": "customize-opencode"}), ("text", "ok")])
        a = r.enqueue(_op("go"))
        self.assertEqual(self.done(a), "delivered")
        self.assertEqual(self.payloads("skills"),
                         [{"loaded": ["personal:board-check"], "skipped": []}])
        sent = self.provider.chats()[-1]["body"]["messages"]
        system = json.dumps([m for m in sent if m["role"] == "system"])
        self.assertIn("<name>personal:board-check</name>", system)
        for name in ("planted-claude", "planted-agents", "customize-opencode"):
            self.assertNotIn(name, system)
        used, refused = [json.dumps(m["content"]) for m in sent if m["role"] == "tool"]
        self.assertIn("body of personal:board-check", used)
        self.assertIn("prevents you from using", refused)

    def test_a_subagents_calls_are_recorded_and_its_reply_names_a_thread(self):
        r = self.boot([("tool", "task", {"description": "look", "prompt": "look",
                                         "subagent_type": "general"}),
                       ("tool", "bash", {"command": "echo from-below", "description": "say"}),
                       ("tool", "cousin_reply", {"text": "hi"}),
                       ("text", "looked"), ("text", "done")])
        seen, real = [], r.recorder
        r.recorder = lambda payload: seen.append(payload) or real(payload)
        a = r.enqueue(_op("go"))
        self.assertEqual(self.done(a), "delivered")
        calls = self.payloads("tool")
        self.assertEqual([c["name"] for c in calls], ["task", "bash", "cousin_reply"])
        self.assertEqual(["agent_id" in c for c in calls], [False, True, True])
        results = {p["tool_use_id"]: p for p in self.payloads("tool_result")}
        self.assertIn("from-below", results[calls[1]["id"]]["text"])
        self.assertIn(hooks.SUBAGENT_REPLY_REASON, results[calls[2]["id"]]["text"])
        self.assertEqual([(p["hook_event_name"], p["tool_name"]) for p in seen
                          if p.get("agent_id")],
                         [("PreToolUse", "Bash"), ("PostToolUse", "Bash"),
                          ("PostToolUseFailure", "mcp__cousin__reply")])

    def test_a_bulk_of_memory_writes_is_reviewed_without_tools(self):
        r = self.boot([("slow", 3.0, "ok")])
        a = r.enqueue(_op("write"))
        self.assertTrue(_wait(lambda: r.state() == "running", 10))
        for i in range(4):
            memory.remember(self.home, "ledger fact %d" % i, "The quokka ledger fact %d." % i)
        with mock.patch.object(review_gate, "parse_verdicts", lambda text, ids: (
                self.said.append(text) or dict.fromkeys(ids, "keep"))):
            self.said = []
            self.assertEqual(self.done(a), "delivered")
            self.assertTrue(_wait(lambda: self.payloads("review_gate"), 20))
        [event] = self.payloads("review_gate")
        self.assertEqual((event["kept"], event["error"]), (4, None))
        self.assertEqual(len(self.said), 1)
        self.assertTrue(self.said[0].strip())
        # opencode was offered nothing to call, and the session is gone
        asked = [c["body"] for c in self.provider.chats(aux=True)
                 if "ledger fact 3" in json.dumps(c["body"]["messages"])
                 and "[operator:" not in json.dumps(c["body"]["messages"])]
        self.assertEqual([bool(b.get("tools")) for b in asked], [False])
        self.assertEqual([s["id"] for s in r._client.request("GET", "/session")],
                         [r.opencode_session])

    def test_a_subagent_resumed_after_a_restart_is_still_one(self):
        task = {"description": "look", "prompt": "look", "subagent_type": "general"}
        r = self.boot([("tool", "task", task), ("text", "looked"), ("text", "done")])
        self.assertEqual(self.done(r.enqueue(_op("go"))), "delivered")
        below = [e["properties"]["info"]["id"] for e in list(self.raw.raw)
                 if e.get("type") == "session.created"
                 and e["properties"]["info"].get("parentID") == r.opencode_session]
        self.assertEqual(len(below), 1)
        r.stop(timeout=15)
        self.provider.add(("tool", "task", dict(task, task_id=below[0])),
                          ("tool", "cousin_reply", {"text": "hi"}),
                          ("text", "looked again"), ("text", "done again"))
        r = self.up()
        self.assertEqual(self.done(r.enqueue(_op("again"))), "delivered")
        call = self.payloads("tool")[-1]
        self.assertEqual((call["name"], call.get("agent_id")), ("cousin_reply", below[0]))
        result = [p for p in self.payloads("tool_result") if p["tool_use_id"] == call["id"]]
        self.assertIn(hooks.SUBAGENT_REPLY_REASON, result[0]["text"])

    # -- (1) one turn --------------------------------------------------------------
    def test_one_turn_is_answered(self):
        r = self.boot([("text", "Hello from the fake provider.")])
        a = r.enqueue(_op("say hello"))
        self.assertEqual(self.done(a), "delivered")
        self.assertIn({"text": "Hello from the fake provider."}, self.payloads("text"))
        result = self.payloads("result")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["inbox_ids"], [a.inbox_id])
        self.assertFalse(result[0]["is_error"])
        self.assertFalse(result[0]["interrupted"])
        # opencode stored exactly the text the runner sent (the echo is an exact match)
        self.assertEqual([u["echo_of"] for u in self.payloads("user")], [a.inbox_id])
        # the fake provider is the model's endpoint; the composed
        # system prompt reaches it, naming the tools as opencode does
        chats = self.provider.chats(aux=True)
        self.assertEqual({(c["path"], c["model"]) for c in chats},
                         {("/v1/chat/completions", "m1")})
        self.assertEqual([c["path"] for c in self.provider.requests if not c["chat"]], [])
        main = self.provider.chats()
        self.assertEqual(len(main), 1)
        self.assertIn("say hello", main[0]["last_user"])
        self.assertIn("cousin_reply", main[0]["system"])
        self.assertTrue(main[0]["completed"])
        # the raw shape: announced, answered, the first idle ends it
        s = self.sigs()
        self.assertLess(s.index("msg.user"), s.index("status.busy"))
        self.assertLess(s.index("part.text:end"), s.index("session.idle"))
        self.assertLess(s.index("msg.assistant:stop"), s.index("session.idle"))
        self.assertEqual(s.count("session.idle"), 1)
        # the plugin dependency was seeded, so opencode installed nothing
        lock = json.loads((r.account.data_dir / "config" / "opencode" / "package-lock.json")
                          .read_text())
        self.assertIn(PLUGIN_DEPENDENCY, lock["packages"][""]["dependencies"])
        self.assertEqual(os.listdir(r.account.data_dir / "config" / "opencode" / "node_modules"),
                         [])

    # -- (2) a framework tool over MCP -----------------------------------------------
    def test_a_framework_tool_call_reaches_the_runner_and_its_result_the_model(self):
        r = self.boot([("tool", "cousin_reply", {"text": "hello from the fake model"}),
                       ("text", "replied")])
        a = r.enqueue(_op("please reply"))
        self.assertEqual(self.done(a), "delivered")
        first, second = self.provider.chats()[:2]
        # the model really sees the cousin_* names
        self.assertIn("cousin_reply", first["tools"])
        self.assertIn("cousin_handoff", first["tools"])
        self.assertNotIn("mcp__cousin__reply", first["tools"])
        # the call reached the runner's own tool (in this process, on the live turn)
        tool = self.payloads("tool")
        self.assertEqual([(t["name"], t["input"]) for t in tool],
                         [("cousin_reply", {"text": "hello from the fake model"})])
        calls = self.payloads("tool_call")
        self.assertEqual([(c["tool"], c["is_error"]) for c in calls], [("reply", False)])
        results = self.payloads("tool_result")
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0]["is_error"])
        self.assertIn("replied to priya", results[0]["text"])
        with contextlib.closing(sqlite3.connect(self.home / "data" / "chat.db")) as db:
            rows = db.execute("SELECT chat_user, message FROM messages").fetchall()
        self.assertEqual(rows, [("priya", "hello from the fake model")])
        # and the model got the result back
        self.assertEqual(len(second["tool_results"]), 1)
        self.assertIn("replied to priya", second["tool_results"][0]["content"])
        self.assertIn({"text": "replied"}, self.payloads("text"))
        s = self.sigs()
        self.assertLess(s.index("part.tool:running"), s.index("part.tool:completed"))
        self.assertLess(s.index("msg.assistant:tool-calls"), s.index("msg.assistant:stop"))
        self.assertEqual(s.count("session.idle"), 1)

    # -- (3) interrupt mid reply ---------------------------------------------------------
    def test_an_interrupt_mid_reply_aborts_and_the_row_is_delivered(self):
        r = self.boot([("slow", 120, "partial answer that never ends")])
        a = r.enqueue(_op("talk slowly"))
        self.provider.wait(lambda reqs: any(q.get("chat") and not q.get("aux") for q in reqs),
                           TURN_S)
        self.assertTrue(_wait(lambda: any(e.get("type") == "message.part.delta"
                                          for e in list(self.raw.raw)), 10),
                        "the model's reply started streaming")
        t0 = time.monotonic()
        self.assertTrue(r.interrupt())
        self.assertEqual(self.done(a, 15), "delivered")      # the turn's first row
        self.assertTrue(_wait(lambda: r.state() == "idle", 15))
        took = time.monotonic() - t0
        self.assertLess(took, 10.0)
        result = self.payloads("result")
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0]["interrupted"])
        self.assertFalse(result[0]["is_error"])
        self.assertEqual(result[0]["inbox_ids"], [a.inbox_id])
        self.assertIn({"text": "partial ", "partial": True}, self.payloads("text"))
        # opencode closed the provider's stream
        self.assertTrue(_wait(lambda: self.provider.chats()[0].get("disconnected"), 10))
        s = self.settled_tail()
        err = s.index("error.MessageAbortedError")
        idle = s.index("session.idle")
        self.assertLess(err, idle)
        self.assertEqual(s.count("session.idle"), 2, "the doubled idle pair after an abort")
        self.assertIn("part.text:end", s[idle:], "the open part ends after the first idle")
        self.assertIn("msg.assistant:error=MessageAbortedError", s[idle:])
        self.assertEqual(len(self.payloads("result")), 1, "the late tail closes nothing")

    def test_a_turn_goes_on_after_a_compaction(self):
        """opencode compacts by itself once an answer nears the context: the
        summary is no answer, what follows it is this turn's."""
        render = opencode.render_config

        def limited(*args, **kw):
            config = render(*args, **kw)
            config["provider"]["local"]["models"]["m1"]["limit"] = {"context": 20000, "output": 1000}
            return config
        with mock.patch.object(opencode, "render_config", limited), \
                mock.patch.object(OpencodeRunner, "_pressure", lambda *a: None):
            r = self.boot([("text", "before"), ("text", "after")], prompt_tokens=(19500, 11))
            a = r.enqueue(_op("hello"))
            self.assertEqual(self.done(a), "delivered")
        self.assertIn("session.compacted", [e.get("type") for e in list(self.raw.raw)])
        self.assertEqual([p["text"] for p in self.payloads("text")], ["before", "after"])

    def test_an_interrupt_at_the_first_prompt_leaves_the_session_working(self):
        r = self.boot([("text", "one"), ("text", "two")])
        a = r.enqueue(_op("first"))
        self.assertTrue(_wait(lambda: self.payloads("user"), 20))
        r.interrupt()
        self.done(a)
        b = r.enqueue(_op("second"))
        self.assertEqual(self.done(b), "delivered")
        self.assertTrue(self.payloads("text"), "the model answered")

    def test_an_abort_requeues_the_prompt_folded_behind_the_running_one(self):
        r = self.boot([("slow", 120, "the first answer, cut"), ("text", "the second, later")])
        a = r.enqueue(_op("first, slow"))
        self.provider.wait(lambda reqs: any(q.get("chat") and not q.get("aux") for q in reqs),
                           TURN_S)
        b = r.enqueue(_op("second, folded"))
        self.assertTrue(_wait(lambda: b.inbox_id in [u["echo_of"] for u in
                                                     self.payloads("user")], 10),
                        "opencode announced the folded prompt")
        self.assertTrue(r.interrupt())
        self.assertEqual(self.done(a, 15), "delivered")
        first = self.payloads("result")[0]
        self.assertTrue(first["interrupted"])
        self.assertEqual(first["inbox_ids"], [a.inbox_id])
        self.assertEqual(first["requeued"], [b.inbox_id], "the abort dropped it: requeued")
        # requeued, it runs as its own turn and is answered once
        self.assertEqual(self.done(b), "delivered")
        results = self.payloads("result")
        self.assertEqual([x["inbox_ids"] for x in results], [[a.inbox_id], [b.inbox_id]])
        self.assertFalse(results[1]["interrupted"])
        self.assertIn({"text": "the second, later"}, self.payloads("text"))
        lasts = [c["last_user"] for c in self.provider.chats()]
        self.assertEqual(len(lasts), 2)
        self.assertIn("second, folded", lasts[1])
        # taken back from the session with the abort, so it is there once
        self.assertEqual(sum("second, folded" in u for u in self.provider.chats()[1]["users"]), 1)
        self.assertEqual(self.payloads("error"), [])

    def test_an_interrupt_before_the_model_answers_delivers_the_row(self):
        """An abort before opencode began an answer is one idle pair and no
        error (the fake's PREP step); a little later there is one."""
        r = self.boot([("text", "never asked")])
        a = r.enqueue(_op("stop me early"))
        self.assertTrue(_wait(lambda: a.inbox_id in [u["echo_of"] for u in
                                                     self.payloads("user")], TURN_S))
        self.assertTrue(r.interrupt())
        self.assertEqual(self.done(a, 15), "delivered")
        result = self.payloads("result")
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0]["interrupted"])
        self.assertFalse(result[0]["is_error"])
        s = self.settled_tail()
        if "msg.assistant" not in [x.split(":")[0] for x in s]:
            self.assertNotIn("error.MessageAbortedError", s)
            self.assertEqual(s.count("session.idle"), 1)
        # the next turn runs normally
        b = r.enqueue(_op("now answer"))
        self.assertEqual(self.done(b), "delivered")

    # -- (4) a 401 from the provider -----------------------------------------------------
    def test_a_401_is_the_login_required_shape(self):
        r = self.boot([("status", 401, "Incorrect API key provided")])
        a = r.enqueue(_op("hello"))
        self.assertTrue(_wait(lambda: "auth" in self.kinds(), TURN_S), self.kinds())
        result = self.payloads("result")
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0]["is_error"])
        self.assertEqual(result[0]["auth"], auth.LOGIN)
        self.assertEqual(result[0]["inbox_ids"], [])
        self.assertEqual(result[0]["requeued"], [a.inbox_id])
        self.assertIn("401", result[0]["error"])
        event = self.payloads("auth")[0]
        self.assertEqual((event["account"], event["kind"], event["reason"]),
                         ("lab", "opencode", auth.LOGIN))
        self.assertIn(self.provider.url, event["action"])
        self.assertEqual(auth.read_login_required(self.home)["account"], "lab")
        self.assertTrue(r.login_required())
        self.assertEqual(r.state(), "errored")
        self.assertEqual(r.inbox.get(a.inbox_id)["state"], "queued", "kept for after the fix")
        self.assertEqual(len(self.provider.chats()), 1, "not retried (isRetryable false)")
        s = self.settled_tail()
        self.assertLess(s.index("error.APIError"), s.index("session.idle"))
        self.assertEqual(s.count("session.idle"), 2)
        self.assertIn("msg.assistant:error=APIError", s)

    # -- (5) midturn_fold, measured --------------------------------------------------------
    def test_a_second_operator_row_sent_while_busy_closes_in_the_same_turn(self):
        r = self.boot([("slow", 3, "the first answer"), ("text", "the second answer")])
        a = r.enqueue(_op("first"))
        self.provider.wait(lambda reqs: any(q.get("chat") and not q.get("aux") for q in reqs),
                           TURN_S)
        b = r.enqueue(_op("second, mid-turn"))
        self.assertEqual(self.done(a), "delivered")
        self.assertEqual(self.done(b, 10), "delivered")
        time.sleep(0.5)
        results = self.payloads("result")
        self.assertEqual(len(results), 1, "one result closes both rows")
        self.assertEqual(sorted(results[0]["inbox_ids"]), sorted([a.inbox_id, b.inbox_id]))
        self.assertEqual(len(self.payloads("turn_start")), 1)
        self.assertEqual([t["text"] for t in self.payloads("text")],
                         ["the first answer", "the second answer"])
        lasts = [c["last_user"] for c in self.provider.chats()]
        self.assertEqual(len(lasts), 2)
        self.assertIn("second, mid-turn", lasts[1])
        s = self.sigs()
        self.assertEqual(s.count("session.idle"), 1, "one run answered both")
        # opencode sends a finished answer's message two or three times
        self.assertGreaterEqual(s.count("msg.assistant:stop"), 4)
        self.assertEqual(results[0]["num_turns"], 2, "two answers, however often sent")
        kinds = [(e["kind"], e["payload"]) for e in r.events()]
        echo_b = kinds.index(("user", next(p for k, p in kinds if k == "user"
                                           and p["echo_of"] == b.inbox_id)))
        self.assertLess(echo_b, kinds.index(("text", {"text": "the first answer"})),
                        "the second prompt was stored while the first was answered")


if __name__ == "__main__":
    unittest.main()
