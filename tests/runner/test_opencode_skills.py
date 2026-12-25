"""OpencodeRunner: the approved skills it hands opencode, and what goes
beside a chat message (recall, the skills hint), against the fake
`opencode serve`. Never the opencode binary."""
import contextlib
import json
import os
import threading
import time
from pathlib import Path
from unittest import mock

from cousin_lib import skills, skills_check
from cousin_lib.delivery import Item
from cousin_lib.runner import opencode
from cousin_lib.runner.envelope import CONTEXT_MARK
from tests.runner.test_opencode import Factory, FakeServer, OpencodeCase, _op, _wait

PROMPTS = {"should-trigger": "check the regenerated board",
           "must-not-trigger": "what is for dinner?"}
NAMES = ["personal:board-check", "shared:commit-gate"]


class SkillsLaneCase(OpencodeCase):
    def home(self, **kw):
        home = super().home(**kw)
        gitconfig = self.root / "gitconfig"
        gitconfig.write_text("")
        os.environ.update({"GIT_CONFIG_GLOBAL": str(gitconfig), "GIT_CONFIG_NOSYSTEM": "1",
                           "GIT_AUTHOR_NAME": "Ana Test", "GIT_AUTHOR_EMAIL": "ana@example.org",
                           "GIT_COMMITTER_NAME": "Ana Test",
                           "GIT_COMMITTER_EMAIL": "ana@example.org"})
        return home

    def approve(self, home, name, scope="own"):
        slug = home.name
        skills.write_draft(home, name, description="Check a board: use after a regen.",
                           body="# Steps\n\n1. Read the board.\n", context="personal",
                           side_effect="read-only", scope=scope, metadata=PROMPTS,
                           root=self.root, slug=slug)
        skills.trigger_test(self.root, home, slug, name, checker=lambda prompt, dirs: (
            "draft:%s" % name if "board" in prompt else None, "ok"))
        _text, sha = skills.diff_draft(self.root, home, slug, name)
        skills.approve_draft(self.root, home, slug, name, user="ana", diff_sha=sha)

    def skilled(self):
        home = self.home()
        self.approve(home, "board-check")
        self.approve(home, "commit-gate", scope="shared")
        return home

    def rendered(self):
        return json.loads(Path(self.factory.calls[-1]["config_path"]).read_text())


class TestSkills(SkillsLaneCase):
    def test_the_approved_skills_reach_opencode_under_their_full_names(self):
        home = self.skilled()
        r = self.started(self.runner(home=home))
        config = self.rendered()
        base = skills.export_dir(home)
        self.assertEqual(sorted(config["skills"]["paths"]),
                         [str(base / "personal" / "skills"), str(base / "shared" / "skills")])
        # opencode: the last rule that matches wins, so "*" stands first
        self.assertEqual(list(config["permission"]), ["*", "skill"])
        self.assertEqual(config["permission"]["skill"],
                         {"*": "deny", **{n: "allow" for n in NAMES}})
        text = (base / "personal" / "skills" / "board-check" / "SKILL.md").read_text()
        self.assertIn('\nname: "personal:board-check"\n', text)
        self.assertEqual([dict(p, loaded=sorted(p["loaded"])) for p in self.payloads(r, "skills")],
                         [{"loaded": NAMES, "skipped": []}])
        self.assertIn("through the `skill` tool", r._system)

    def test_without_skills_opencodes_own_one_is_off_too(self):
        r = self.started(self.runner())
        config = self.rendered()
        self.assertEqual(config["skills"], {"paths": []})
        self.assertEqual(config["permission"]["skill"], {"*": "deny"})
        self.assertEqual(self.payloads(r, "skills"), [{"loaded": [], "skipped": []}])

    def test_folders_no_one_approved_are_switched_off(self):
        """.claude/skills and .agents/skills load without a word otherwise."""
        from cousin_lib.runner.opencode_http import FIXED_ENV
        self.assertEqual(FIXED_ENV["OPENCODE_DISABLE_EXTERNAL_SKILLS"], "1")

    def test_a_skill_opencode_did_not_take_is_said(self):
        r = self.with_listed(self.skilled(), [{"name": "personal:board-check"}])
        self.started(r)
        self.assertEqual(self.payloads(r, "skills"), [{
            "loaded": ["shared:commit-gate"],
            "skipped": [{"what": "personal:board-check", "why": "opencode did not take it"}]}])

    def test_an_approved_name_read_from_another_place_stops_the_start(self):
        r = self.with_listed(self.skilled(), [
            {"name": "shared:commit-gate", "location": "/tmp/elsewhere/SKILL.md"}])
        r.start()
        self.assertTrue(_wait(lambda: r.fatal))
        self.assertIn("shared:commit-gate from /tmp/elsewhere/SKILL.md", r.fatal)

    def with_listed(self, home, listed):
        """A runner whose opencode lists `listed` over what it finds."""
        real = FakeServer.start

        def start(server):
            out = real(server)
            server.fake.skills = listed
            return out
        patch = mock.patch.object(FakeServer, "start", start)
        patch.start()
        self.addCleanup(patch.stop)
        return self.runner(home=home)

    def test_a_failed_export_costs_the_skills_not_the_start(self):
        with mock.patch.object(skills, "export_plugins", side_effect=OSError("disk full")):
            r = self.started(self.runner())
        self.assertEqual(self.payloads(r, "skills"), [{
            "loaded": [], "skipped": [{"what": "export", "why": "OSError: disk full"}]}])

    def test_another_source_of_skills_is_refused(self):
        for merge in ({"skills": {"paths": ["/tmp/more"]}},
                      {"skills": {"urls": ["https://skills.example.org"]}},
                      {"permission": {"skill": {"customize-opencode": "allow"}}}):
            with self.subTest(merge=merge):
                r = self.runner(factory=Factory(merge=merge))
                r.start()
                self.assertTrue(_wait(lambda: r.fatal))
                self.assertIn("effective config", r.fatal)


    def test_a_skills_use_is_counted(self):
        home = self.skilled()
        script = [("tool", "skill", {"name": "personal:board-check"}, "the steps"), ("text", "ok")]
        r = self.started(self.runner([script], home=home))
        a = r.enqueue(_op("check the board"))
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        used = json.loads(skills_check.usage_path(home).read_text())
        self.assertEqual({k: v["count"] for k, v in used.items()}, {"personal:board-check": 1})

    def test_the_last_rule_that_fits_decides(self):
        """The order opencode resolved, which GET /config does not show."""
        allow_all = ("*", "*", "allow")
        good = [("skill", "*", "deny"), *(("skill", n, "allow") for n in NAMES)]
        for rules, fine in (([allow_all, *good, ("external_directory", "*", "allow")], True),
                            ([*good, allow_all], False),
                            ([allow_all, *good, ("sk*", "*", "allow")], False),
                            ([allow_all, *good, ("skill *", "*", "allow")], False),
                            ([allow_all, *good[1:], good[0]], False), ([], False)):
            agents = [{"name": "build", "permission": [
                dict(zip(("permission", "pattern", "action"), rule)) for rule in rules]}]
            with self.subTest(rules=rules), (contextlib.nullcontext() if fine else
                                             self.assertRaisesRegex(opencode.RunnerError,
                                                                    "agent build does not end")):
                opencode.check_skill_rules(agents, NAMES)
        with self.assertRaises(opencode.RunnerError):
            opencode.check_skill_rules(None, NAMES)

    def test_an_agents_own_rules_for_skills_are_refused(self):
        r = self.runner(factory=Factory(merge={
            "agent": {"general": {"permission": {"skill": "allow"}}}}))
        r.start()
        self.assertTrue(_wait(lambda: r.fatal))
        self.assertIn("agent general does not end with the rules", r.fatal)


class TestBesideAMessage(SkillsLaneCase):
    LINE = "[fw-skills] skills you load that match this message: personal:board-check."

    def beside(self, *, recall=None, hint=None, scripts=(), **kw):
        recall = recall or (lambda body: ("recalled: " + body, 1, [{"id": "e1"}]))
        r = self.runner(scripts or [[("text", "ok")]] * 3, recall=recall, **kw)
        r._hinter.hint = hint or (lambda body: (self.LINE, [("personal:board-check", 0.8)]))
        return self.started(r)

    def sent(self, r, item):
        n = len(self.prompts())
        a = r.enqueue(item)
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        return self.prompts()[n]["body"]["parts"][0]["text"]

    def test_recall_and_the_hint_go_with_an_operators_message(self):
        r = self.beside()
        text = self.sent(r, _op("check the board"))
        self.assertTrue(text.endswith("\n%s\nrecalled: check the board\n\n%s"
                                      % (CONTEXT_MARK, self.LINE)), text)
        self.assertEqual(self.payloads(r, "recall"), [
            {"hits": 1, "text": "recalled: check the board", "items": [{"id": "e1"}]}])
        self.assertEqual(self.payloads(r, "skills_hint"),
                         [{"skills": ["personal:board-check"], "scores": [0.8]}])

    def test_other_rows_go_as_they_are(self):
        asked = []
        r = self.beside(recall=lambda body: asked.append(body) or ("x", 1, []))
        for item in (Item("peer:otto", "chat", "a peer's words", sender="otto"),
                     Item("operator:priya", "chat", "with context", sender="Priya",
                          context="given")):
            self.assertNotIn(self.LINE, self.sent(r, item))
        self.assertEqual(asked, [])

    def test_a_failure_and_a_slow_answer_never_cost_the_turn(self):
        def broken(body):
            raise ValueError("no index")
        with mock.patch.object(opencode, "BESIDE_BUDGET_S", 0.3):
            r = self.beside(recall=broken, hint=lambda body: time.sleep(3) or ("late", []))
            text = self.sent(r, _op("check the board"))
        self.assertNotIn(CONTEXT_MARK, text)
        self.assertEqual(self.payloads(r, "recall"), [{"hits": 0, "error": "ValueError: no index"}])
        self.assertEqual(self.payloads(r, "skills_hint"), [{"skills": [], "timed_out": True}])

    def slow(self, **kw):
        """A runner whose hint answers only after the test let it."""
        self.free = threading.Event()
        self.addCleanup(self.free.set)
        self.asked = threading.Event()

        def hint(body):
            self.asked.set()
            self.free.wait(30)
            return "", []
        patch = mock.patch.object(opencode, "BESIDE_BUDGET_S", 20.0)
        patch.start()
        self.addCleanup(patch.stop)
        return self.beside(hint=hint, **kw)

    def test_an_interrupt_ends_the_wait(self):
        for how in ("asked", "row"):
            with self.subTest(how=how):
                r = self.slow(scripts=[[("HOLD",), ("text", "never")]])
                a = r.enqueue(_op("check the board"))
                self.assertTrue(self.asked.wait(10))
                began = time.monotonic()
                if how == "asked":
                    self.assertTrue(r.interrupt())
                else:
                    r.enqueue(Item("system", "interrupt", "stop", sender="Priya"))
                self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
                self.assertLess(time.monotonic() - began, 8)
                self.assertTrue(self.payloads(r, "result")[-1]["interrupted"])
                self.assertEqual(self.payloads(r, "skills_hint"), [])
                r.stop(timeout=5)

    def test_a_stop_ends_it_and_the_message_waits_for_the_next_start(self):
        r = self.slow()
        a = r.enqueue(_op("check the board"))
        self.assertTrue(self.asked.wait(10))
        r.stop(timeout=10)
        self.assertEqual(self.prompts(), [])
        self.assertEqual(r.inbox.get(a.inbox_id)["state"], "queued")
        self.assertEqual(self.payloads(r, "result")[-1]["requeued"], [a.inbox_id])

    def test_a_message_that_lands_in_an_interrupted_turn_goes_back(self):
        r = self.slow(scripts=[[("HOLD",), ("text", "never")], [("text", "ok")]])
        a = r.enqueue(Item("peer:otto", "chat", "a peer's words", sender="otto"))
        self.assertTrue(_wait(lambda: len(self.prompts()) == 1 and r._run is not None
                              and r._run.assistant_ids))
        b = r.enqueue(_op("and this"))
        self.assertTrue(self.asked.wait(10))
        self.assertTrue(r.interrupt())
        self.assertTrue(_wait(lambda: self.settled(r, a) == "delivered"))
        self.assertEqual(len(self.prompts()), 1)
        self.free.set()
        self.assertTrue(_wait(lambda: self.settled(r, b) == "delivered"))
        self.assertEqual(len(self.prompts()), 2)
