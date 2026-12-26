"""OpencodeRunner after a turn: mining, the memory proposal and the review
gate (extract.py, review_gate.py), as the SDK lane does them, against the
fake `opencode serve`. Never the opencode binary."""
import json
import threading
import time
from unittest import mock

from cousin_lib import memory, review_gate, usage
from cousin_lib.delivery import Item
from cousin_lib.runner import extract
from tests.runner.test_opencode import SPENT, Factory, OpencodeCase, _op, _wait

CONCLUSION = "We decided to use the green board because the red one failed the test."


class MemoryCase(OpencodeCase):
    def turn(self, r, item):
        a = r.enqueue(item)
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        return a

    def written(self, n):
        for i in range(n):
            memory.remember(self.cousin, "ledger fact %d" % i, "The quokka ledger fact %d." % i)

    def writing_turn(self, r, n):
        """A turn in which the model's memory tool wrote `n` entries."""
        a = r.enqueue(_op("write"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        self.written(n)
        self.factory.fake.release()
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        return a

    def runner(self, scripts=(), **kw):
        self.cousin = kw.pop("home", None) or self.home()
        return super().runner(scripts, home=self.cousin, **kw)


class TestMining(MemoryCase):
    def test_a_conclusion_is_mined_and_asked_about_once(self):
        r = self.started(self.runner([[("text", CONCLUSION)], [("text", "Kept.")]]))
        self.turn(r, _op("which board?"))
        self.assertTrue(_wait(lambda: len(self.payloads(r, "propose")) == 2))
        mined = [e for e in memory.recall_entries(self.cousin, "green board")
                 if e.get("source") == extract.SOURCE]
        self.assertEqual([e["content"] for e in mined], [CONCLUSION])
        self.assertEqual([p["written"] for p in self.payloads(r, "extract")], [1, 0])
        first, second = self.payloads(r, "propose")
        self.assertIn(extract.PROPOSAL_MARK, r.inbox.get(first["proposal"])["body"])
        self.assertIsNone(second["proposal"])       # its own turn asks nothing

    def test_a_turn_that_recorded_it_is_not_asked_about(self):
        r = self.started(self.runner([[("tool", "cousin_memory", {"command": "decide"}, "Logged."),
                                       ("text", CONCLUSION)]]))
        self.turn(r, _op("which board?"))
        self.assertTrue(_wait(lambda: self.payloads(r, "propose")))
        self.assertIsNone(self.payloads(r, "propose")[0]["proposal"])

    def test_a_turn_nobody_started_that_only_read_is_not_mined(self):
        r = self.started(self.runner([[("tool", "read", {"filePath": "x"}, "y"),
                                       ("text", CONCLUSION)]]))
        self.turn(r, Item("system", "job", "job 7 ended", sender="framework"))
        self.assertTrue(_wait(lambda: self.payloads(r, "extract")))
        self.assertEqual(self.payloads(r, "extract")[0]["written"], 0)


class TestReviewGate(MemoryCase):
    HELD = [("HOLD",), ("text", "ok")]

    def keep_all(self, body):
        """The reviewer model's answer, from the ids its prompt lists."""
        ids = [row["id"] for row in review_gate.pending(self.cousin)]
        return json.dumps({i: "keep" for i in ids})

    def gated(self, r):
        self.assertTrue(_wait(lambda: self.payloads(r, "review_gate")))
        return self.payloads(r, "review_gate")

    def test_the_default_reviewer_is_one_tool_less_prompt_in_a_session_of_its_own(self):
        r = self.started(self.runner(factory=Factory([self.HELD], tokens=SPENT, cost=0.25)))
        fake = self.factory.fake
        fake.answer = self.keep_all
        self.writing_turn(r, 4)
        [event] = self.gated(r)
        self.assertEqual((event["held"], event["kept"], event["pending"], event["error"]),
                         (4, 4, 0, None))
        [(side, body)] = fake.asked
        self.assertNotEqual(side, r.opencode_session)
        self.assertEqual(body["tools"], {"*": False})
        self.assertEqual(body["model"], {"providerID": "local", "modelID": "m1"})
        self.assertEqual(fake.deleted, [side])
        with usage._db(self.cousin) as conn:
            rows = conn.execute("SELECT total, cost_usd FROM usage WHERE client_id = ?",
                                ("review-gate:" + side,)).fetchall()
        self.assertEqual([tuple(row) for row in rows], [(30, 0.25)])

    def test_few_writes_are_not_reviewed(self):
        r = self.started(self.runner([self.HELD], memory_reviewer=self.fail))
        self.writing_turn(r, 3)
        self.assertTrue(_wait(lambda: self.payloads(r, "propose")))
        time.sleep(0.2)
        self.assertEqual(self.payloads(r, "review_gate"), [])

    def test_the_next_row_runs_while_the_review_is_still_out(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def slow(rows):
            release.wait(20)
            return {row["id"]: "keep" for row in rows}
        r = self.started(self.runner([self.HELD, [("text", "second")]], memory_reviewer=slow))
        self.writing_turn(r, 4)
        self.turn(r, _op("second"))
        self.assertEqual(self.payloads(r, "review_gate"), [])
        release.set()
        self.assertEqual(self.gated(r)[0]["kept"], 4)

    def test_a_review_model_the_account_cannot_run_leaves_them_held(self):
        home = self.home(extra='\n[memory]\nreview_model = "other/m9"\n')
        r = self.started(self.runner([self.HELD], home=home))
        self.writing_turn(r, 4)
        [event] = self.gated(r)
        self.assertIn("cousin.toml [memory] review_model", event["error"])
        self.assertEqual((event["pending"], self.factory.fake.asked), (4, []))
        self.assertEqual(len(review_gate.pending(home)), 4)

    def test_a_review_that_timed_out_is_stopped_before_its_session_goes(self):
        release = threading.Event()
        self.addCleanup(release.set)
        r = self.started(self.runner([self.HELD]))
        fake = self.factory.fake
        fake.answer = lambda body: release.wait(20) and "late"
        with mock.patch("cousin_lib.runner.opencode.REVIEW_TIMEOUT_S", 0.3):
            self.writing_turn(r, 4)
            [event] = self.gated(r)
        self.assertRegex(event["error"], "the review on local/m1 got no answer: .*timed out")
        self.assertEqual(event["pending"], 4)
        side = fake.asked[0][0]
        self.assertEqual((fake.aborts, fake.deleted), ([side], [side]))

    def test_a_start_reviews_what_an_earlier_run_left(self):
        home = self.home()
        self.cousin = home
        review_gate.begin(home)
        self.written(4)
        r = self.started(self.runner(home=home, memory_reviewer=lambda rows: {
            row["id"]: "drop" for row in rows}))
        self.assertEqual((self.gated(r)[0]["held"], self.gated(r)[0]["dropped"]), (4, 4))
