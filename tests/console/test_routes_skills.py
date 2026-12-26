"""The console's skills routes (docs/reference/console-api.md, "Skills"):
inspect, approve, reject and remove, each approval for the diff the page
showed; System never shows a cousin that loads the private repository.
Invented cast only; real git in the temporary root."""
import json
import os
import pathlib
import shutil
import subprocess
import tempfile

from cousin_lib import skills
from cousin_lib.console import routes_skills
from tests.console._harness import ConsoleCase

RUNNER = '\n[agent]\nrunner = "fake"\n'
BODY = "# Steps\n\n1. Read the board.\n"
PROMPTS = {"should-trigger": "check the regenerated board", "must-not-trigger": "what is for dinner?"}


class SkillsRoutesCase(ConsoleCase):
    def setUp(self):
        super().setUp()
        cfg = tempfile.NamedTemporaryFile("w", delete=False, suffix=".gitconfig")
        cfg.close()
        self.addCleanup(os.unlink, cfg.name)
        os.environ.update({"GIT_CONFIG_GLOBAL": cfg.name, "GIT_CONFIG_NOSYSTEM": "1",
                           "GIT_AUTHOR_NAME": "Ana Test", "GIT_AUTHOR_EMAIL": "ana@example.org",
                           "GIT_COMMITTER_NAME": "Ana Test",
                           "GIT_COMMITTER_EMAIL": "ana@example.org"})
        self.wren = self.cousin("wren", operator="Priya", extra=RUNNER)
        self.kit = self.cousin("kit", operator="Priya",
                               extra=RUNNER + '\n[skills]\nrepos = ["private"]\n')

    def draft(self, home, name="board-check", context="personal", scope="own", prompts=True):
        skills.write_draft(home, name, description="Check a board. Use after a regen.",
                           body=BODY, context=context, side_effect="read-only", scope=scope,
                           metadata=PROMPTS if prompts else None)

    def hand_draft(self, home, name="board-check", context="personal"):
        """A SKILL.md the cousin wrote with its own file tools."""
        folder = home / "skill-drafts" / name
        folder.mkdir(parents=True, exist_ok=True)
        front = {"name": name, "description": "Check a board.",
                 "metadata": dict(PROMPTS, context=context, **{"side-effect": "read-only"})}
        (folder / "SKILL.md").write_text(skills.render(front, BODY))

    def run_trigger(self, slug, name="board-check"):
        """The trigger test, the model stood in for: the route's child
        process would call the real one."""
        expect = "draft:%s" % name
        return skills.trigger_test(self.root, self.root / "cousins" / slug, slug, name,
                                   checker=lambda prompt, dirs: (
                                       expect if "board" in prompt else None, "ok"))

    def approve(self, slug, name="board-check", trigger=True):
        if trigger:
            self.run_trigger(slug, name)
        base = "/api/cousins/%s/skills/drafts/%s" % (slug, name)
        status, d = self.get(base)
        self.assertEqual(status, 200, d)
        return self.post(base + "/approve", {"diff_sha256": d["diff_sha256"]})


class TestApproveAndInspect(SkillsRoutesCase):
    def test_a_draft_is_shown_with_its_diff_and_approved_for_that_diff(self):
        self.draft(self.wren)
        self.serve()
        status, overview = self.get("/api/skills")
        self.assertEqual(status, 200, overview)
        self.assertEqual([(d["cousin"], d["name"], d["repo"], d["folder"]) for d in overview["drafts"]],
                         [("wren", "board-check", "personal", "wren")])
        status, d = self.get("/api/cousins/wren/skills/drafts/board-check")
        self.assertIn("+1. Read the board.", d["diff"])
        self.assertIsNone(d["trigger"])
        status, body = self.post("/api/cousins/wren/skills/drafts/board-check/approve",
                                 {"diff_sha256": "0" * 64})
        self.assertEqual(status, 409, body)
        self.assertIn("changed since it was shown", body["error"])
        status, body = self.approve("wren", trigger=False)
        self.assertEqual(status, 409, body)
        self.assertIn("no trigger test on this version", body["error"])
        self.run_trigger("wren")
        status, d = self.get("/api/cousins/wren/skills/drafts/board-check")
        self.assertEqual((d["trigger"]["pass"], d["trigger"]["diff_sha256"]),
                         (True, d["diff_sha256"]))
        status, body = self.approve("wren")
        self.assertEqual(status, 200, body)
        self.assertEqual((body["record"]["user"], body["record"]["action"],
                          body["record"]["trigger"]), ("_open", "approve", "pass"))
        self.assertIn("next start of wren", body["note"])
        status, mine = self.get("/api/cousins/wren/skills")
        self.assertEqual([(s["plugin"], s["name"]) for s in mine["loaded"]],
                         [("personal", "board-check")])
        self.assertEqual(mine["drafts"], [])
        status, shown = self.get("/api/cousins/wren/skills/approved/personal/board-check")
        self.assertIn("1. Read the board.", shown["text"])
        status, overview = self.get("/api/skills")
        personal = next(r for r in overview["repos"] if r["repo"] == "personal")
        self.assertTrue(personal["trusted"])
        self.assertEqual([(f["folder"], [s["name"] for s in f["skills"]]) for f in personal["folders"]],
                         [("wren", ["board-check"])])

    def test_a_shared_skill_is_shown_and_removed_from_system(self):
        self.draft(self.wren, name="commit-gate", scope="shared")
        self.serve()
        self.assertEqual(self.approve("wren", "commit-gate")[0], 200)
        status, shown = self.get("/api/skills/shared/commit-gate")
        self.assertEqual(status, 200, shown)
        status, removal = self.get("/api/skills/shared/commit-gate/removal")
        self.assertIn("-1. Read the board.", removal["diff"])
        status, body = self.post("/api/skills/shared/commit-gate/remove",
                                 {"diff_sha256": removal["diff_sha256"]})
        self.assertEqual(status, 200, body)
        self.assertIn("every cousin", body["note"])
        self.assertEqual(self.get("/api/skills/shared/commit-gate")[0], 404)

    def test_reject_moves_the_draft_aside(self):
        self.draft(self.wren)
        self.serve()
        status, body = self.post("/api/cousins/wren/skills/drafts/board-check/reject",
                                 {"reason": "too vague"})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.get("/api/cousins/wren/skills")[1]["drafts"], [])
        self.assertEqual(self.get("/api/cousins/wren/skills/drafts/board-check")[0], 404)

    def test_the_trigger_test_needs_both_prompts_before_it_spends_a_turn(self):
        self.draft(self.wren, prompts=False)
        self.serve()
        status, body = self.post("/api/cousins/wren/skills/drafts/board-check/trigger-test")
        self.assertEqual(status, 409, body)
        self.assertIn("should-trigger or must-not-trigger", body["error"])

    def test_bad_names_and_unknown_cousins(self):
        self.serve()
        self.assertEqual(self.get("/api/cousins/wren/skills/drafts/Bad_Name")[0], 400)
        self.assertEqual(self.get("/api/cousins/nobody/skills")[0], 404)
        self.assertEqual(self.get("/api/cousins/wren/skills/approved/private/x")[0], 404)


class TestAMainPastItsApproval(SkillsRoutesCase):
    def by_hand(self, repo, rel="notes.md", data="by hand\n"):
        path = skills.repo_dir(self.root, repo)
        (path / rel).write_text(data)
        for args in (["add", "-A"], ["commit", "-qm", "by hand"]):
            subprocess.run(["git", "-C", str(path), *args], check=True)

    def test_system_shows_the_difference_and_approves_that_one(self):
        self.draft(self.wren)
        self.serve()
        self.assertEqual(self.approve("wren")[0], 200)
        url = "/api/skills/repos/personal"
        self.assertEqual(self.get(url + "/difference")[0], 409, "nothing to approve")
        self.by_hand("personal")
        repo = self.get("/api/skills")[1]["repos"][0]
        self.assertEqual((repo["trusted"], repo["folders"]), (False, []))
        status, seen = self.get(url + "/difference")
        self.assertEqual(status, 200, seen)
        self.assertIn("+by hand", seen["diff"])
        self.by_hand("personal", data="again\n")
        status, body = self.post(url + "/approve", {"diff_sha256": seen["diff_sha256"]})
        self.assertEqual(status, 409, body)
        self.assertEqual(self.post(url + "/approve", {})[0], 409)
        seen = self.get(url + "/difference")[1]
        status, body = self.post(url + "/approve", {"diff_sha256": seen["diff_sha256"]})
        self.assertEqual(status, 200, body)
        self.assertEqual((body["record"]["action"], body["record"]["user"]),
                         ("approve-main", "_open"))
        self.assertEqual([f["folder"] for f in self.get("/api/skills")[1]["repos"][0]["folders"]],
                         ["wren"])

    def test_the_private_one_only_from_a_cousin_that_loads_it(self):
        self.draft(self.kit, context="private")
        self.serve()
        self.assertEqual(self.approve("kit")[0], 200)
        self.by_hand("private")
        for url in ("/api/skills/repos/private", "/api/cousins/wren/skills/repos/private"):
            self.assertEqual(self.get(url + "/difference")[0], 404, url)
            self.assertEqual(self.post(url + "/approve", {"diff_sha256": "0" * 64})[0], 404, url)
        url = "/api/cousins/kit/skills/repos/private"
        seen = self.get(url + "/difference")[1]
        status, body = self.post(url + "/approve", {"diff_sha256": seen["diff_sha256"]})
        self.assertEqual(status, 200, body)
        self.assertEqual([s["name"] for s in self.get("/api/cousins/kit/skills")[1]["loaded"]],
                         ["board-check"])
        records = self.root / "data" / "skills" / "private" / "approvals.jsonl"
        self.assertIn("approve-main", records.read_text())


class TestADismissedCousinsSkills(SkillsRoutesCase):
    def test_they_are_shown_as_left_and_removed_in_one_go(self):
        for home in (self.wren, self.cousin("otto", operator="Priya", extra=RUNNER)):
            self.draft(home)
        self.draft(self.wren, name="commit-gate", scope="shared")
        self.serve()
        for slug, name in (("wren", "board-check"), ("otto", "board-check"),
                           ("wren", "commit-gate")):
            self.assertEqual(self.approve(slug, name)[0], 200)
        url = "/api/skills/left/personal/"
        for folder in ("wren", "otto", "shared"):
            self.assertEqual(self.get(url + folder + "/removal")[0], 409, folder)
            self.assertEqual(self.post(url + folder + "/remove", {"diff_sha256": "0" * 64})[0],
                             409, folder)
        shutil.rmtree(self.wren)
        left = {f["folder"]: f["left"] for f in self.get("/api/skills")[1]["repos"][0]["folders"]}
        self.assertEqual(left, {"otto": False, "shared": False, "wren": True})
        status, seen = self.get(url + "wren/removal")
        self.assertEqual(status, 200, seen)
        self.assertEqual(self.post(url + "wren/remove", {"diff_sha256": "0" * 64})[0], 409)
        status, body = self.post(url + "wren/remove", {"diff_sha256": seen["diff_sha256"]})
        self.assertEqual(status, 200, body)
        self.assertEqual((body["record"]["action"], body["record"]["folder"]), ("remove", "wren"))
        self.assertEqual([f["folder"] for f in self.get("/api/skills")[1]["repos"][0]["folders"]],
                         ["otto", "shared"])
        self.assertEqual(self.get(url + "nobody/removal")[0], 404, "no skills of that name")
        self.assertEqual(self.get("/api/skills/left/private/nobody/removal")[0], 404)
        self.assertEqual(self.get(url + "Bad..Slug/removal")[0], 400)

    def test_a_home_that_does_not_load_is_not_dismissed(self):
        self.draft(self.wren)
        self.serve()
        self.assertEqual(self.approve("wren")[0], 200)
        (self.wren / "cousin.toml").rename(self.wren / "cousin.toml.bak")
        folder = self.get("/api/skills")[1]["repos"][0]["folders"][0]
        self.assertEqual((folder["folder"], folder["left"]), ("wren", False))
        self.assertEqual(self.get("/api/skills/left/personal/wren/removal")[0], 409)


class TestPrivacy(SkillsRoutesCase):
    def test_system_never_shows_a_private_cousin_but_its_own_routes_do(self):
        self.draft(self.kit, context="private")
        self.serve()
        status, overview = self.get("/api/skills")
        self.assertNotIn("kit", json.dumps(overview))
        status, mine = self.get("/api/cousins/kit/skills")
        self.assertEqual([d["name"] for d in mine["drafts"]], ["board-check"])
        self.assertEqual(mine["import_targets"], {"own": ["private"], "shared": []})
        self.assertEqual(self.get("/api/cousins/wren/skills")[1]["import_targets"],
                         {"own": ["personal"], "shared": ["personal"]})
        self.assertEqual(self.approve("kit")[0], 200)
        status, overview = self.get("/api/skills")
        self.assertNotIn("kit", json.dumps(overview))
        status, mine = self.get("/api/cousins/kit/skills")
        self.assertEqual([(s["plugin"], s["name"]) for s in mine["loaded"]],
                         [("private", "board-check")])
        private_records = self.root / "data" / "skills" / "private" / "approvals.jsonl"
        self.assertIn('"folder": "kit"', private_records.read_text())

    def test_a_private_cousins_draft_cannot_land_in_personal(self):
        self.hand_draft(self.kit, context="personal")
        self.serve()
        status, body = self.approve("kit")
        self.assertEqual(status, 409, body)
        self.assertIn("does not load", body["error"])

    def test_nor_when_it_also_loads_personal_for_shared(self):
        self.cousin("lux", operator="Priya",
                    extra=RUNNER + '\n[skills]\nrepos = ["personal", "private"]\n')
        self.hand_draft(self.root / "cousins" / "lux", context="personal")
        self.serve()
        status, mine = self.get("/api/cousins/lux/skills")
        self.assertIn("keeps its own skills there", " ".join(mine["drafts"][0]["problems"]))
        status, body = self.approve("lux")
        self.assertEqual(status, 409, body)
        self.assertIn("keeps its own skills there", body["error"])
        self.assertFalse(skills.repo_dir(self.root, "personal").exists())


class TestLoggedInApprover(SkillsRoutesCase):
    def test_the_record_names_the_console_user(self):
        from cousin_lib.console import auth
        users = auth.Users(self.root / "config" / "console-users.json")
        users.set_password("ana", "correct horse")
        self.draft(self.wren)
        self.serve()
        self.assertEqual(self.get("/api/skills")[0], 401)
        self.post("/api/auth/login", {"user": "ana", "password": "correct horse"})
        status, body = self.approve("wren")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["record"]["user"], "ana")


class TestFromOutside(SkillsRoutesCase):
    """A draft imported from outside: the review shows where it came from
    and its licence, fetches the source again, takes the operator's allow
    for a dry run, and approves only with the dry run recorded. The source
    is an https URL; the fetch reads a local repository instead."""

    def setUp(self):
        super().setUp()
        from unittest import mock
        from tests.test_skills import make_upstream
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.upstream, self.commit = make_upstream(tmp.name)
        local, real = "file://%s" % self.upstream, skills.fetch_folder
        self.timeouts = []

        def fetch(_url, commit, folder, **kw):
            self.timeouts.append(kw.get("timeout"))
            return real(local, commit, folder, schemes=("file",))
        patcher = mock.patch.object(skills, "fetch_folder", fetch)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.source = "https://example.test/wren-lab/skills@%s:skills/board-check" % self.commit
        skills.import_draft(self.wren, "wren", self.source, context="personal",
                            side_effect="read-only",
                            metadata=dict(PROMPTS, **{"dry-run-task": "run scripts/check.py"}))

    def test_review_allow_a_dry_run_then_approve(self):
        self.serve()
        base = "/api/cousins/wren/skills/drafts/board-check"
        status, d = self.get(base)
        self.assertEqual(status, 200, d)
        o = d["outside"]
        self.assertEqual((o["license"], o["folder"], o["task"], o["commit"]),
                         ("MIT", "skills/board-check", "run scripts/check.py", self.commit))
        self.assertIn("Permission is hereby granted", o["license_text"])
        self.assertEqual([s["path"] for s in o["scripts"]], ["scripts/check.py"])
        self.assertIsNone(o["dry_run"])
        status, up = self.get(base + "/upstream")
        self.assertEqual(status, 200, up)
        self.assertEqual(up["differ"], [])
        self.assertEqual(up["not_kept"], ["allowed-tools", "license", "metadata"])
        self.assertEqual(up["upstream"]["allowed-tools"], "Bash(git:*) Read")
        self.run_trigger("wren")
        d = self.get(base)[1]
        status, body = self.post(base + "/approve", {"diff_sha256": d["diff_sha256"]})
        self.assertEqual(status, 409, body)
        self.assertIn("no dry run on this version", body["error"])
        status, body = self.post(base + "/dry-run/allow", {"diff_sha256": "0" * 64})
        self.assertEqual(status, 409, body)
        status, body = self.post(base + "/dry-run/allow", {"diff_sha256": d["diff_sha256"]})
        self.assertEqual(status, 200, body)
        self.assertIn("told", body)
        allowed = body["dry_run"]
        self.assertTrue(allowed["allowed_by"])
        self.assertEqual(self.get(base)[1]["outside"]["dry_run"]["allowed_at"],
                         allowed["allowed_at"])
        skills.record_dry_run(self.root, self.wren, "wren", "board-check", 9, job={
            "spawned_by": "wren", "status": "done", "exit_code": 0,
            "started_at": allowed["allowed_at"]})
        d = self.get(base)[1]
        self.assertEqual((d["outside"]["dry_run"]["job"], d["outside"]["dry_run"]["pass"]),
                         (9, True))
        self.timeouts.clear()
        status, body = self.post(base + "/approve", {"diff_sha256": d["diff_sha256"]})
        self.assertEqual(status, 200, body)
        self.assertEqual(set(self.timeouts), {routes_skills.FETCH_TIMEOUT})   # the page waits
        self.assertEqual((body["record"]["source"], body["record"]["dry_run"]),
                         (self.source, "pass"))

    def test_the_operator_imports_through_the_inspector(self):
        self.serve()
        status, body = self.post("/api/cousins/wren/skills/import", {
            "source": self.source, "context": "personal", "side_effect": "read-only",
            "name": "board-check-two", "should_trigger": PROMPTS["should-trigger"],
            "must_not_trigger": PROMPTS["must-not-trigger"],
            "dry_run_task": "run scripts/check.py"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["draft"], "board-check-two")
        self.assertIn("licence MIT", body["text"])
        self.assertIn(routes_skills.FETCH_TIMEOUT, self.timeouts)   # the page waits
        status, d = self.get("/api/cousins/wren/skills/drafts/board-check-two")
        self.assertEqual((status, d["outside"]["commit"]), (200, self.commit))
        status, body = self.post("/api/cousins/wren/skills/import", {
            "source": self.source, "context": "work", "side_effect": "read-only", "name": "w"})
        self.assertEqual(status, 409, body)
        self.assertIn("not work", body["error"])

    def test_a_source_that_cannot_be_fetched_says_why(self):
        from unittest import mock

        def gone(*_a, **_kw):
            raise skills.SkillError("fetching https://example.test/wren-lab/skills: not found")
        self.serve()
        with mock.patch.object(skills, "fetch_folder", gone):
            status, body = self.get("/api/cousins/wren/skills/drafts/board-check/upstream")
        self.assertEqual(status, 409, body)
        self.assertIn("not found", body["error"])

    def test_a_draft_written_here_has_no_outside_part_and_no_dry_run(self):
        self.draft(self.wren, name="local-check")
        self.serve()
        base = "/api/cousins/wren/skills/drafts/local-check"
        d = self.get(base)[1]
        self.assertIsNone(d["outside"])
        status, body = self.post(base + "/dry-run/allow", {"diff_sha256": d["diff_sha256"]})
        self.assertEqual(status, 409, body)
        self.assertIn("only a skill from outside", body["error"])


class TestStalenessRoutes(SkillsRoutesCase):
    """Phase 4 (cousin_lib/skills_check.py): System > skills and the
    inspector show each approved skill's last check, use and the unused
    flag; POST /api/skills/check starts a run in a child process and
    refuses a second within NOW_GAP."""

    def setUp(self):
        super().setUp()
        self.serve()

    def test_the_listing_carries_health_and_the_last_run(self):
        from cousin_lib import skills_check
        self.draft(self.wren)
        status, d = self.approve("wren")
        self.assertEqual(status, 200, d)
        skills_check.check_all(self.root)
        skills_check.record_use(self.root / "cousins" / "wren", "personal:board-check")
        status, d = self.get("/api/skills")
        self.assertEqual(status, 200, d)
        [sk] = [s for r in d["repos"] for f in r["folders"] for s in f["skills"]]
        self.assertFalse(sk["check"]["stale"])
        self.assertEqual(sk["usage"]["count"], 1)
        self.assertFalse(sk["unused"])
        self.assertEqual((d["check_run"]["checked"], d["unused_days"]), (1, 30))
        status, d = self.get("/api/cousins/wren/skills")
        self.assertEqual(d["loaded"][0]["usage"]["count"], 1)

    def test_check_now_starts_a_child_and_refuses_a_second_inside_the_gap(self):
        from unittest import mock
        with mock.patch.object(routes_skills.subprocess, "Popen") as popen:
            popen.return_value.pid = 4242
            status, d = self.post("/api/skills/check", {})
            self.assertEqual((status, d["pid"]), (202, 4242), d)
            argv = popen.call_args.args[0]
            self.assertEqual(argv[1:4], ["-m", "cousin_lib.skills_check", "--root"])
            self.assertIn("--gap", argv)
        from cousin_lib import skills_check
        skills_check.check_all(self.root)
        with mock.patch.object(routes_skills.subprocess, "Popen") as popen:
            status, d = self.post("/api/skills/check", {})
            self.assertEqual(status, 409, d)
            popen.assert_not_called()

    def test_check_now_refuses_while_a_run_holds_the_lock_and_rotates_its_log(self):
        from unittest import mock
        from cousin_lib import skills_check
        log = self.root / "data" / "skills" / "checks.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("x" * (routes_skills.CHECK_LOG_MAX + 1))
        with skills_check._run_lock(self.root), \
                mock.patch.object(routes_skills.subprocess, "Popen") as popen:
            status, d = self.post("/api/skills/check", {})
            self.assertEqual(status, 409, d)
            self.assertIn("already in progress", d["error"])
            popen.assert_not_called()
        with mock.patch.object(routes_skills.subprocess, "Popen") as popen:
            popen.return_value.pid = 7
            status, d = self.post("/api/skills/check", {})
        self.assertEqual(status, 202, d)
        self.assertTrue(log.with_name("checks.log.1").is_file())
        self.assertLess(log.stat().st_size, 10)

    def stale(self, scope="own"):
        """An approved skill resting on a note that changed after its first
        check: under the cousin's home, or the install root for shared/."""
        from cousin_lib import skills_check
        base = self.wren if scope == "own" else self.root
        (base / "notes").mkdir(exist_ok=True)
        (base / "notes" / "plan.md").write_text("one\n")
        skills.write_draft(self.wren, "board-check", description="Check a board. Use after a regen.",
                           body=BODY, context="personal", side_effect="read-only", scope=scope,
                           metadata=dict(PROMPTS, **{"rests-on": "notes/plan.md"}))
        status, d = self.approve("wren")
        self.assertEqual(status, 200, d)
        folder = "wren" if scope == "own" else "shared"
        skills_check.check_skill(self.root, "personal", folder, "board-check")
        (base / "notes" / "plan.md").write_text("two\n")
        self.assertTrue(skills_check.check_skill(self.root, "personal", folder, "board-check")["stale"])

    def test_a_stale_skill_is_reviewed_as_still_fine_for_the_staleness_shown(self):
        self.stale()
        base = "/api/cousins/wren/skills/approved/personal/board-check"
        status, view = self.get(base + "/staleness")
        self.assertEqual(status, 200, view)
        self.assertEqual([(r["item"], r["state"]) for r in view["items"]],
                         [("notes/plan.md", "changed")])
        status, d = self.post(base + "/rebaseline", {"staleness_sha256": "0" * 64})
        self.assertEqual(status, 409, d)
        self.assertIn("changed since it was shown", d["error"])
        status, d = self.post(base + "/rebaseline", {"staleness_sha256": view["staleness_sha256"]})
        self.assertEqual(status, 200, d)
        self.assertEqual((d["record"]["action"], d["record"]["items"]),
                         ("rebaseline", ["notes/plan.md"]))
        status, d = self.get("/api/skills")
        [sk] = [s for r in d["repos"] for f in r["folders"] for s in f["skills"]]
        self.assertFalse(sk["check"]["stale"])
        status, d = self.post(base + "/rebaseline", {"staleness_sha256": view["staleness_sha256"]})
        self.assertEqual(status, 409, d)

    def test_a_shared_skill_is_reviewed_from_system(self):
        self.stale(scope="shared")
        status, view = self.get("/api/skills/shared/board-check/staleness")
        self.assertEqual(status, 200, view)
        status, d = self.post("/api/skills/shared/board-check/rebaseline",
                              {"staleness_sha256": view["staleness_sha256"]})
        self.assertEqual(status, 200, d)
        self.assertEqual(d["record"]["folder"], "shared")

    def test_a_skill_never_checked_has_no_staleness_to_review(self):
        self.draft(self.wren)
        self.approve("wren")
        status, d = self.get("/api/cousins/wren/skills/approved/personal/board-check/staleness")
        self.assertEqual(status, 409, d)
        self.assertIn("has not been checked yet", d["error"])

    def test_system_never_names_a_private_cousin_in_the_run(self):
        from cousin_lib import skills_check
        self.draft(self.kit, context="private")
        self.approve("kit")
        skills_check.check_all(self.root)
        status, d = self.get("/api/skills")
        self.assertNotIn("kit", json.dumps(d))
