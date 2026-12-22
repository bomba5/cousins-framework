"""Hooks in-process: each callback driven with the SDK's input shape,
asserting the store effect. No SDK needed: `callbacks` is plain."""
import asyncio
import os
import pathlib
import tempfile
import threading
import time
import unittest
from unittest import mock

from cousin_lib import activity
from cousin_lib.delivery import Item
from cousin_lib.runner import envelope, hooks
from cousin_lib.runner.envelope import CONTEXT_MARK
from cousin_lib.runner.state import StateMachine
from cousin_lib.runner.stream import EventStream
from tests._hermetic import HermeticCase
from tests.runner._home import temp_home


def _home(case):
    tmp = tempfile.TemporaryDirectory(); case.addCleanup(tmp.cleanup)
    root = pathlib.Path(tmp.name); (root / "config").mkdir()
    home = root / "cousins" / "wren"
    for sub in ("data", "memory", "notes"):
        (home / sub).mkdir(parents=True)
    # No embedding seam here: recall qualifies keyword hits only when opted in.
    (home / "cousin.toml").write_text('[cousin]\nslug = "wren"\nname = "Wren"\n'
                                      '[memory]\nrecall_keyword_only = true\n')
    os.environ["FRAMEWORK_ROOT"] = str(root); os.environ["COUSIN_HOME"] = str(home)
    return root, home


def _run(coro):
    return asyncio.run(coro)


class HooksCase(HermeticCase):
    # The production budgets (2 s to record, 4 s to recall or hint) are what
    # a slow store on a loaded host runs past, and a hook past one fails
    # open: never what a test of the fast path reads. A budget test sets its
    # own budget (self.budgets keeps the production ones).
    ROOMY_BUDGET_S = 60.0

    def setUp(self):
        super().setUp()
        self.budgets = {}
        for name in ("RECORD_BUDGET_S", "RECALL_BUDGET_S", "HINT_BUDGET_S"):
            self.budgets[name] = getattr(hooks, name)
            patch = mock.patch.object(hooks, name, self.ROOMY_BUDGET_S)
            patch.start(); self.addCleanup(patch.stop)
        self.root, self.home = _home(self)
        self.stream = EventStream(self.home, "hooks-test")
        self.machine = StateMachine(on_change=lambda o, n, d: self.stream.append(
            "state", {"from": o, "to": n, "detail": d}))
        self.cbs = hooks.callbacks(self.home, slug="wren", root=self.root,
                                   machine=self.machine, stream=self.stream)

    def _base(self, event, **kw):
        return {"hook_event_name": event, "session_id": "s", "transcript_path": "/dev/null",
                "cwd": str(self.home), **kw}


class TestRecording(HooksCase):
    def test_pre_and_post_record_a_subagent_job_in_process(self):
        from cousin_lib import jobs
        out = _run(self.cbs["PreToolUse"](self._base(
            "PreToolUse", tool_name="Agent", tool_input={"prompt": "x", "description": "hooked"},
            tool_use_id="tu-1"), "tu-1", {}))
        self.assertEqual(out, {})
        _run(self.cbs["PostToolUse"](self._base(
            "PostToolUse", tool_name="Agent", tool_input={}, tool_use_id="tu-1",
            tool_response={"content": [{"type": "text", "text": "done"}]}), "tu-1", {}))
        row = [j for j in jobs.list_jobs() if j["title"] == "hooked"][0]
        self.assertEqual(row["status"], "done")

    def test_a_background_bash_pre_returns_the_updated_input(self):
        out = _run(self.cbs["PreToolUse"](self._base(
            "PreToolUse", tool_name="Bash", tool_input={"command": "sleep 2", "run_in_background": True},
            tool_use_id="tu-2"), "tu-2", {}))
        self.assertIn("--close", out["hookSpecificOutput"]["updatedInput"]["command"])

    def test_every_post_lands_one_activity_line(self):
        _run(self.cbs["PostToolUse"](self._base(
            "PostToolUse", tool_name="Read", tool_input={"file_path": "/tmp/x"}, tool_use_id="tu-3",
            tool_response={"file": {"content": ""}}), "tu-3", {}))
        # The activity log is activity.activity_path(home): data/activity/<day>.log.
        lines = activity.activity_path(self.home).read_text().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("Read", lines[0])


class TestRecall(HooksCase):
    def test_prompt_submit_adds_recall_context_when_memory_has_hits(self):
        (self.home / "memory" / "reference_router.md").write_text(
            "# Router\nThe router lives in the hall cupboard and reboots on Sundays.\n")
        out = _run(self.cbs["UserPromptSubmit"](self._base(
            "UserPromptSubmit", prompt="when does the router reboot?"), None, {}))
        ctx = out.get("hookSpecificOutput", {}).get("additionalContext", "")
        self.assertTrue(ctx.startswith("[fw-recall] "))
        self.assertIn("Router (memory:reference_router.md)", ctx)
        # this lane reaches memory through the tool, never the CLI
        self.assertIn("the memory tool's search", ctx)
        self.assertNotIn("cousin-memory", ctx)
        # the pane is told what the cousin was given: the line and each item
        (recall,) = [e["payload"] for e in self.stream.tail() if e["kind"] == "recall"]
        self.assertEqual(recall["hits"], 1)
        self.assertEqual(recall["text"], ctx)
        self.assertEqual([(i["name"], i["collection"], i["rel"]) for i in recall["items"]],
                         [("Router", "memory", "memory/reference_router.md")])

    def test_a_two_value_recall_still_works_without_items(self):
        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                              stream=self.stream, recall=lambda body: ("[fw-recall] x (memory:x.md)", 1))
        _run(cbs["UserPromptSubmit"](self._base("UserPromptSubmit", prompt="anything at all here"),
                                     None, {}))
        recalls = [e["payload"] for e in self.stream.tail() if e["kind"] == "recall"]
        self.assertEqual(recalls, [{"hits": 1, "text": "[fw-recall] x (memory:x.md)"}])

    def test_no_hits_means_no_context_and_no_error(self):
        out = _run(self.cbs["UserPromptSubmit"](self._base(
            "UserPromptSubmit", prompt="zzzq qqqz xxyzzy wobbling frobnicator"), None, {}))
        self.assertNotIn("additionalContext", out.get("hookSpecificOutput", {}))
        recalls = [e["payload"] for e in self.stream.tail() if e["kind"] == "recall"]
        self.assertEqual(recalls, [{"hits": 0}])
        self.assertFalse(any(e["kind"] == "hook" for e in self.stream.tail()))


    def test_the_chat_servers_gates_apply(self):
        (self.home / "memory" / "reference_router.md").write_text("# Router\nreboots on Sundays\n")
        (self.home / "cousin.toml").write_text('[cousin]\nslug = "wren"\nname = "Wren"\n')
        out = _run(self.cbs["UserPromptSubmit"](self._base(
            "UserPromptSubmit", prompt="when does the router reboot on Sundays?"), None, {}))
        self.assertEqual(out, {})   # keyword-only without the opt-in: silent
        (self.home / "cousin.toml").write_text('[cousin]\nslug = "wren"\nname = "Wren"\n'
                                               '[memory]\nrecall_keyword_only = true\n')
        out = _run(self.cbs["UserPromptSubmit"](self._base(
            "UserPromptSubmit", prompt="router Sundays"), None, {}))
        self.assertEqual(out, {})   # under min_chars
        self.assertFalse(any(e["kind"] == "hook" for e in self.stream.tail()))

    def test_recall_searches_the_body_not_the_envelope(self):
        seen = []
        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                              stream=self.stream,
                              recall=lambda body: (seen.append(body), (None, 0))[1],
                              body_for_prompt=lambda prompt: "the newest row body")
        _run(cbs["UserPromptSubmit"](self._base(
            "UserPromptSubmit", prompt="[operator:priya] 2026-09-23 Priya: hi"), None, {}))
        self.assertEqual(seen, ["the newest row body"])

    def test_a_prompt_that_carries_context_is_not_recalled_twice(self):
        seen = []
        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                              stream=self.stream,
                              recall=lambda body: (seen.append(body), ("[fw-recall] x", 1))[1])
        out = _run(cbs["UserPromptSubmit"](self._base(
            "UserPromptSubmit", prompt="hi\n\n%s\n[fw-recall] y" % CONTEXT_MARK), None, {}))
        self.assertEqual(out, {}); self.assertEqual(seen, [])
        recalls = [e["payload"] for e in self.stream.tail() if e["kind"] == "recall"]
        self.assertEqual(recalls, [{"hits": 0, "skipped": "context present"}])

    def test_a_message_that_waited_is_recalled_like_any_other(self):
        """The wait note is the runner's line, not recall the row carries."""
        now = time.time()
        note = envelope.waited_note({"created_at": now - 7200, "claimed_at": now})
        self.assertTrue(note)
        seen = []
        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                              stream=self.stream, body_for_prompt=lambda p: "the pump",
                              recall=lambda body: (seen.append(body), ("[fw-recall] x", 1))[1])
        _run(cbs["UserPromptSubmit"](self._base("UserPromptSubmit", prompt=envelope.render(
            Item("operator:priya", "chat", "the pump", sender="Priya", note=note))), None, {}))
        self.assertEqual(seen, ["the pump"])

    def test_an_empty_body_is_not_searched(self):
        seen = []
        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                              stream=self.stream,
                              recall=lambda body: (seen.append(body), ("[fw-recall] x", 1))[1],
                              body_for_prompt=lambda prompt: "")
        out = _run(cbs["UserPromptSubmit"](self._base(
            "UserPromptSubmit", prompt="[peer:toki] a peer row"), None, {}))
        self.assertEqual(out, {}); self.assertEqual(seen, [])
        recalls = [e["payload"] for e in self.stream.tail() if e["kind"] == "recall"]
        self.assertEqual(recalls, [{"hits": 0, "skipped": "empty body"}])

    def test_a_slow_recall_is_cut_off_at_the_budget_off_the_loop(self):
        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                              stream=self.stream,
                              recall=lambda body: (time.sleep(1.0), ("[fw-recall] late", 1))[1])

        async def timed():
            t = time.monotonic()
            out = await cbs["UserPromptSubmit"](self._base(
                "UserPromptSubmit", prompt="anything at all here"), None, {})
            return out, time.monotonic() - t
        with mock.patch.object(hooks, "RECALL_BUDGET_S", 0.1):
            out, took = _run(timed())
        self.assertEqual(out, {}); self.assertLess(took, 0.9)
        recalls = [e["payload"] for e in self.stream.tail() if e["kind"] == "recall"]
        self.assertEqual(recalls, [{"hits": 0, "timed_out": True}])


class TestSkillsHint(HooksCase):
    """The skills hint (skills_hint.py) follows recall in the prompt's
    additionalContext, for the same body, and never costs a turn."""

    def cbs_with(self, hint, **kw):
        return hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                               stream=self.stream, recall=lambda body: ("[fw-recall] x", 1),
                               skill_hint=hint, **kw)

    def prompt(self, cbs, text="check the regenerated board please"):
        return _run(cbs["UserPromptSubmit"](self._base("UserPromptSubmit", prompt=text), None, {}))

    def hints(self):
        return [e["payload"] for e in self.stream.tail() if e["kind"] == "skills_hint"]

    def test_the_line_follows_recall_and_the_event_names_the_skills(self):
        seen = []
        out = self.prompt(self.cbs_with(lambda body: (seen.append(body),
                                                      ("[fw-skills] personal:board-check",
                                                       [("personal:board-check", 0.71)]))[1]))
        context = out["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(context, "[fw-recall] x\n\n[fw-skills] personal:board-check")
        self.assertEqual(seen, ["check the regenerated board please"])
        self.assertEqual(self.hints(), [{"skills": ["personal:board-check"], "scores": [0.71]}])

    def test_no_match_adds_nothing(self):
        out = self.prompt(self.cbs_with(lambda body: ("", [])))
        self.assertEqual(out["hookSpecificOutput"]["additionalContext"], "[fw-recall] x")
        self.assertEqual(self.hints(), [])

    def test_a_row_with_no_body_gets_none(self):
        seen = []
        self.prompt(self.cbs_with(lambda body: (seen.append(body), ("x", [("a:b", 1.0)]))[1],
                                  body_for_prompt=lambda prompt: ""))
        self.assertEqual(seen, [])

    def test_a_broken_hint_costs_the_hint_only(self):
        def broken(body):
            raise OSError("embedding service down")
        out = self.prompt(self.cbs_with(broken))
        self.assertEqual(out["hookSpecificOutput"]["additionalContext"], "[fw-recall] x")
        errors = [e["payload"] for e in self.stream.tail() if e["kind"] == "hook"]
        self.assertIn("skills hint: OSError: embedding service down", errors[-1]["error"])

    def test_a_slow_hint_is_cut_off_at_its_budget(self):
        cbs = self.cbs_with(lambda body: (time.sleep(1.0), ("late", [("a:b", 1.0)]))[1])
        with mock.patch.object(hooks, "HINT_BUDGET_S", 0.1):
            out = self.prompt(cbs)
        self.assertEqual(out["hookSpecificOutput"]["additionalContext"], "[fw-recall] x")
        self.assertEqual(self.hints(), [{"skills": [], "timed_out": True}])

    def test_without_a_hinter_there_is_no_hint(self):
        out = self.prompt(self.cbs)
        self.assertNotIn("[fw-skills]", str(out))


class TestRecorderChecksThePolicy(HooksCase):
    """Matched PreToolUse callbacks run concurrently in the CLI: the
    recorder cannot rely on the policy callback having run first."""

    def _cbs(self, toml):
        from cousin_lib.runner import policy
        (self.home / "policy.toml").write_text(toml)
        return hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                               stream=self.stream, policy=policy.Policy.load(self.home))

    def test_a_denied_agent_pre_tool_use_leaves_no_job_row(self):
        from cousin_lib import jobs
        cbs = self._cbs('deny_tools = ["Agent", "Task"]\n')
        out = _run(cbs["PreToolUse"](self._base(
            "PreToolUse", tool_name="Agent", tool_input={"prompt": "x", "description": "denied"},
            tool_use_id="tu-d"), "tu-d", {}))
        self.assertEqual(out, {})
        self.assertEqual([j for j in jobs.list_jobs() if j["title"] == "denied"], [])

    def test_a_denied_background_bash_gets_no_row_and_no_rewrite(self):
        from cousin_lib import jobs
        cbs = self._cbs("deny_bash_patterns = ['sleep']\n")
        out = _run(cbs["PreToolUse"](self._base(
            "PreToolUse", tool_name="Bash",
            tool_input={"command": "sleep 2", "run_in_background": True},
            tool_use_id="tu-b"), "tu-b", {}))
        self.assertEqual(out, {})
        self.assertEqual([j for j in jobs.list_jobs() if j["kind"] == "shell"], [])

    def test_an_asked_agent_is_not_recorded_either(self):
        from cousin_lib import jobs
        cbs = self._cbs('ask = ["Agent"]\n')
        _run(cbs["PreToolUse"](self._base(
            "PreToolUse", tool_name="Agent", tool_input={"prompt": "x", "description": "asked"},
            tool_use_id="tu-a"), "tu-a", {}))
        self.assertEqual([j for j in jobs.list_jobs() if j["title"] == "asked"], [])

    def test_an_allowed_agent_is_still_recorded(self):
        from cousin_lib import jobs
        cbs = self._cbs('deny_tools = ["WebFetch"]\n')
        _run(cbs["PreToolUse"](self._base(
            "PreToolUse", tool_name="Agent", tool_input={"prompt": "x", "description": "allowed"},
            tool_use_id="tu-ok"), "tu-ok", {}))
        self.assertEqual(len([j for j in jobs.list_jobs() if j["title"] == "allowed"]), 1)


class TestOffTheLoop(HooksCase):
    def test_the_recorder_and_the_checkpoints_run_on_a_worker_thread(self):
        import threading
        seen = {}

        class Checkpoints:
            @staticmethod
            def write_session_checkpoint(home, *, slug):
                seen["stop"] = threading.get_ident()
                return home / "data" / "session-checkpoint.md"

            @staticmethod
            def write_pre_compact_checkpoint(home, *, slug, stream_path=None):
                seen["precompact"] = threading.get_ident()
                return home / "data" / "pre-compact-checkpoint.md"

        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                              stream=self.stream, checkpoints=Checkpoints,
                              recorder=lambda payload: seen.__setitem__(
                                  "record", threading.get_ident()))

        async def drive():
            seen["loop"] = threading.get_ident()
            await cbs["PostToolUse"](self._base("PostToolUse", tool_name="Read", tool_input={},
                                                tool_use_id="t", tool_response={}), "t", {})
            await cbs["Stop"](self._base("Stop", stop_hook_active=False), None, {})
            await cbs["PreCompact"](self._base("PreCompact", trigger="auto"), None, {})
        _run(drive())
        for key in ("record", "precompact"):
            self.assertIn(key, seen)
            self.assertNotEqual(seen[key], seen["loop"], key)


class TestRecorderBudget(HooksCase):
    """The recorder writes <root>/data/jobs.db, one database every
    cousin on the host shares (sqlite timeout 5 s per connect, and a call
    connects more than once). The CLI waits for the PreToolUse answer, so the
    hook bounds its wait on the recorder and fails open past the budget: the
    call runs, without a job row or the background rewrite, and says so."""

    def test_a_locked_shared_jobs_db_never_holds_the_hook_past_its_budget(self):
        import sqlite3
        from cousin_lib import jobs
        jobs._db().close()                                   # the store exists
        holder = sqlite3.connect(self.root / "data" / "jobs.db", timeout=0,
                                 isolation_level=None)
        holder.execute("BEGIN EXCLUSIVE")                    # another cousin's long write
        self.addCleanup(holder.close)
        async def answer():
            # the hook's own answer time (asyncio.run would also wait for the
            # recorder's thread at shutdown; the runner's loop never shuts down)
            started = time.monotonic()
            out = await self.cbs["PreToolUse"](self._base(
                "PreToolUse", tool_name="Bash",
                tool_input={"command": "sleep 2", "run_in_background": True},
                tool_use_id="tu-locked"), "tu-locked", {})
            return out, time.monotonic() - started
        budget = self.budgets["RECORD_BUDGET_S"]
        with mock.patch.object(hooks, "RECORD_BUDGET_S", budget):
            out, took = _run(answer())
        self.assertLess(took, budget + 1.0, "the hook waited on the shared db")
        self.assertEqual(out, {})                            # fail open: no rewrite
        events = [e["payload"] for e in self.stream.tail() if e["kind"] == "hook"]
        self.assertTrue(any("budget" in e.get("error", "") for e in events), events)
        holder.execute("ROLLBACK")

    def test_a_late_registration_is_cancelled_and_leaves_no_row(self):
        """Past the budget the hook once answered {} (no rewrite, so
        no trap to close a shell's row); the recording then finished on its
        thread and left a running row nobody would close. Now the late
        recording is cancelled: no row, nothing remembered, and Post finds
        no record and returns."""
        import sqlite3
        from cousin_lib import jobs, recording
        jobs._db().close()
        holder = sqlite3.connect(self.root / "data" / "jobs.db", timeout=0,
                                 isolation_level=None)
        holder.execute("BEGIN EXCLUSIVE")
        self.addCleanup(holder.close)

        async def answer():
            out = await self.cbs["PreToolUse"](self._base(
                "PreToolUse", tool_name="Bash",
                tool_input={"command": "sleep 2", "run_in_background": True},
                tool_use_id="tu-late"), "tu-late", {})
            holder.execute("ROLLBACK")          # the store frees after the answer
            return out
        # asyncio.run waits for the recorder's thread at shutdown
        self.assertEqual(_run(answer()), {})
        self.assertEqual(jobs.list_jobs(), [])
        self.assertIsNone(recording.recall(self.home, "tool", "tu-late"))
        _run(self.cbs["PostToolUse"](self._base(
            "PostToolUse", tool_name="Bash", tool_input={}, tool_use_id="tu-late",
            tool_response={"backgroundTaskId": "b1"}), "tu-late", {}))
        self.assertEqual(jobs.list_jobs(), [])

    def _budget_runs_out_in_set_log_path(self, tool, tool_input, response):
        """The budget runs out AFTER _register's second check,
        while mint_log's set_log_path waits on the busy store again. The hook
        has answered {} (no rewrite, no trap); no row may survive it, and the
        Post finds nothing to annotate."""
        from cousin_lib import jobs, recording
        real = jobs.set_log_path

        def slow_set_log_path(job_id, path):
            time.sleep(0.4)                  # the store is busy again
            return real(job_id, path)
        with mock.patch.object(hooks, "RECORD_BUDGET_S", 0.1), \
                mock.patch.object(jobs, "set_log_path", slow_set_log_path):
            out = _run(self.cbs["PreToolUse"](self._base(
                "PreToolUse", tool_name=tool, tool_input=tool_input,
                tool_use_id="tu-w"), "tu-w", {}))
        self.assertEqual(out, {})
        self.assertEqual(jobs.list_jobs(), [])
        self.assertIsNone(recording.recall(self.home, "tool", "tu-w", forget=False))
        _run(self.cbs["PostToolUse"](self._base(
            "PostToolUse", tool_name=tool, tool_input={}, tool_use_id="tu-w",
            tool_response=response), "tu-w", {}))
        self.assertEqual(jobs.list_jobs(), [])

    def test_a_shell_whose_budget_runs_out_after_the_insert_leaves_no_row(self):
        self._budget_runs_out_in_set_log_path(
            "Bash", {"command": "sleep 2", "run_in_background": True},
            {"backgroundTaskId": "b1"})

    def test_a_subagent_whose_budget_runs_out_after_the_insert_leaves_no_row(self):
        self._budget_runs_out_in_set_log_path(
            "Agent", {"prompt": "x", "description": "late"}, {"content": "done"})

    def test_a_cancelled_hook_sets_the_flag_and_propagates(self):
        """The SDK cancelling the hook task is past the
        budget as much as a timeout: the late recording must be dropped."""
        seen = []
        started = threading.Event()

        def slow(payload, cancelled=None):
            started.set()
            time.sleep(0.4)
            seen.append(cancelled.is_set())
        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                              stream=self.stream, recorder=slow)

        async def drive():
            task = asyncio.ensure_future(cbs["PreToolUse"](self._base(
                "PreToolUse", tool_name="Agent", tool_input={"prompt": "x"},
                tool_use_id="t"), "t", {}))
            while not started.is_set():
                await asyncio.sleep(0.01)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        _run(drive())
        self.assertEqual(seen, [True])

    def test_the_flag_is_set_for_a_recorder_past_its_budget(self):
        seen = []

        def slow(payload, cancelled=None):
            time.sleep(0.4)
            seen.append(cancelled.is_set())
        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                              stream=self.stream, recorder=slow)
        with mock.patch.object(hooks, "RECORD_BUDGET_S", 0.1):
            _run(cbs["PreToolUse"](self._base("PreToolUse", tool_name="Agent",
                                              tool_input={"prompt": "x"}, tool_use_id="t"),
                                   "t", {}))
        self.assertEqual(seen, [True])

    def test_a_late_recorder_exception_is_logged_not_swallowed(self):
        def late_failure(payload):
            time.sleep(0.4)
            raise RuntimeError("database is locked")
        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                              stream=self.stream, recorder=late_failure)
        with mock.patch.object(hooks, "RECORD_BUDGET_S", 0.1):
            out = _run(cbs["PreToolUse"](self._base("PreToolUse", tool_name="Agent",
                                                    tool_input={"prompt": "x"},
                                                    tool_use_id="t"), "t", {}))
        self.assertEqual(out, {})
        errors = [e["payload"]["error"] for e in self.stream.tail() if e["kind"] == "hook"]
        self.assertTrue(any("RuntimeError: database is locked" in e and "late" in e
                            for e in errors), errors)

    def test_a_post_past_its_budget_says_what_a_post_misses(self):
        """The words "the call runs without its job row or rewrite"
        are the PreToolUse's; a PostToolUse's call has already run."""
        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                              stream=self.stream, recorder=lambda payload: time.sleep(0.4))
        with mock.patch.object(hooks, "RECORD_BUDGET_S", 0.1):
            _run(cbs["PostToolUse"](self._base("PostToolUse", tool_name="Bash", tool_input={},
                                               tool_use_id="t", tool_response={}), "t", {}))
        errors = [e["payload"]["error"] for e in self.stream.tail() if e["kind"] == "hook"]
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("budget", errors[0])
        self.assertNotIn("the call runs without", errors[0])
        self.assertIn("closed when the store frees", errors[0])

    def test_a_fast_recorder_is_answered_as_before(self):
        out = _run(self.cbs["PreToolUse"](self._base(
            "PreToolUse", tool_name="Bash",
            tool_input={"command": "sleep 2", "run_in_background": True},
            tool_use_id="tu-fast"), "tu-fast", {}))
        self.assertIn("--close", out["hookSpecificOutput"]["updatedInput"]["command"])


class TestCheckpointsAndState(HooksCase):
    def test_only_precompact_writes_a_checkpoint_file(self):
        # meeting 11 A: the per-turn Stop checkpoint was a fourth copy of
        # the open loops; the pre-compact one is the compaction safety net
        (self.home / "data" / "last-activity.txt").write_text("2026-09-23T10:00: testing hooks\n")
        _run(self.cbs["Stop"](self._base("Stop", stop_hook_active=False), None, {}))
        self.assertFalse((self.home / "data" / "session-checkpoint.md").exists())
        out = _run(self.cbs["PreCompact"](self._base("PreCompact", trigger="auto",
                                                     custom_instructions=None), None, {}))
        self.assertIn("checkpoint", out.get("systemMessage", "").lower())
        self.assertTrue((self.home / "data" / "pre-compact-checkpoint.md").exists())
        self.assertEqual(sum(e["kind"] == "checkpoint" for e in self.stream.tail()), 1)

    def test_a_side_sessions_precompact_reads_its_own_stream_never_the_primarys(self):
        """Privacy between sessions: the pre-compact checkpoint's stream tail
        is the calling session's own file, not the newest one: a side
        session's checkpoint (its systemMessage points the side model at it)
        must not carry the primary's operator rows, nor the reverse."""
        side = EventStream(self.home, "sdk-peer-side1")
        side.append("side_session", {"kind": "peer", "id": "sdk-peer-side1", "thread": "peer:*"})
        side.append("text", {"text": "Testa asked about the build"})
        primary = EventStream(self.home, "sdk-primary-main1")
        primary.append("runner", {"kind": "sdk"})
        primary.append("turn_start", {"inbox_ids": [7], "threads": ["operator:priya"],
                                      "bodies": ["Priya: the ledger key is in the blue folder"]})
        primary.append("text", {"text": "Noted, Priya: blue folder."})
        os.utime(side.path, (1000, 1000))              # the primary's is the newest
        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                              stream=side)
        out = _run(cbs["PreCompact"](self._base("PreCompact", trigger="auto",
                                                custom_instructions=None), None, {}))
        self.assertIn("pre-compact-checkpoint.md", out.get("systemMessage", ""))
        text = (self.home / "data" / "pre-compact-checkpoint.md").read_text()
        self.assertIn("(sdk-peer-side1.jsonl)", text)
        self.assertIn("Testa asked about the build", text)
        self.assertNotIn("blue folder", text)
        self.assertNotIn("sdk-primary-main1", text)
        # and the reverse: the primary's checkpoint never shows the side's rows
        os.utime(primary.path, (900, 900))             # now the side's is the newest
        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                              stream=primary)
        _run(cbs["PreCompact"](self._base("PreCompact", trigger="auto",
                                          custom_instructions=None), None, {}))
        text = (self.home / "data" / "pre-compact-checkpoint.md").read_text()
        self.assertIn("(sdk-primary-main1.jsonl)", text)
        self.assertNotIn("Testa asked about the build", text)

    def test_permission_request_moves_a_running_machine_to_waiting(self):
        self.machine.to("running")
        _run(self.cbs["PermissionRequest"](self._base(
            "PermissionRequest", tool_name="Bash", tool_input={"command": "rm -rf /"}), None, {}))
        self.assertEqual(self.machine.state, "waiting_permission")
        events = [e for e in self.stream.tail() if e["kind"] == "permission"]
        self.assertEqual(events[-1]["payload"]["tool_name"], "Bash")

    def test_a_second_request_while_waiting_only_records(self):
        self.machine.to("running")
        for tool in ("Bash", "Write"):
            _run(self.cbs["PermissionRequest"](self._base(
                "PermissionRequest", tool_name=tool, tool_input={}), None, {}))
        self.assertEqual(self.machine.state, "waiting_permission")
        moves = [e["payload"]["to"] for e in self.stream.tail() if e["kind"] == "state"]
        self.assertEqual(moves, ["running", "waiting_permission"])
        self.assertEqual(sum(e["kind"] == "permission" for e in self.stream.tail()), 2)
        self.assertFalse(any(e["kind"] == "hook" for e in self.stream.tail()))

    def test_only_a_permission_prompt_notification_moves_the_state(self):
        self.machine.to("running")
        _run(self.cbs["Notification"](self._base(
            "Notification", message="waiting for input", notification_type="idle_prompt"), None, {}))
        self.assertEqual(self.machine.state, "running")
        _run(self.cbs["Notification"](self._base(
            "Notification", message="Bash needs approval",
            notification_type="permission_prompt"), None, {}))
        self.assertEqual(self.machine.state, "waiting_permission")
        self.assertEqual(sum(e["kind"] == "permission" for e in self.stream.tail()), 2)

    def test_the_permission_move_runs_under_the_runners_lock(self):
        class Lock:
            held, acquired = False, 0

            def __enter__(self):
                self.held = True; self.acquired += 1

            def __exit__(self, *exc):
                self.held = False
        lock, moves = Lock(), []
        machine = StateMachine(on_change=lambda o, n, d: moves.append((n, lock.held)))
        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=machine,
                              stream=self.stream, lock=lock)
        machine.to("running")
        moves.clear()
        _run(cbs["PermissionRequest"](self._base(
            "PermissionRequest", tool_name="Bash", tool_input={}), None, {}))
        self.assertEqual(lock.acquired, 1)
        self.assertEqual(moves, [("waiting_permission", True)])
        self.assertFalse(lock.held)

    def test_notification_when_idle_only_records(self):
        _run(self.cbs["Notification"](self._base(
            "Notification", message="needs input", notification_type="permission_prompt"), None, {}))
        self.assertEqual(self.machine.state, "idle")
        self.assertTrue(any(e["kind"] == "permission" for e in self.stream.tail()))


class TestNeverRaises(HooksCase):
    def test_a_failing_callback_records_and_returns_empty(self):
        cbs = hooks.callbacks(self.home, slug="wren", root=self.root, machine=self.machine,
                              stream=self.stream, recorder=lambda payload: 1 / 0)
        out = _run(cbs["PostToolUse"](self._base("PostToolUse", tool_name="X", tool_input={},
                                                 tool_use_id="t", tool_response={}), "t", {}))
        self.assertEqual(out, {})
        errs = [e for e in self.stream.tail() if e["kind"] == "hook" and "ZeroDivision" in e["payload"]["error"]]
        self.assertEqual(len(errs), 1)


class TestSubagentStart(HooksCase):
    def test_every_subagent_opens_with_the_shell_tool_s_name(self):
        """A subagent has its own system prompt, never the contract, and
        Sonnet subagents called the shell by a lowercase name: the hook
        gives each one the contract's SHELL_TOOL line, whatever its type."""
        from cousin_lib.runner import contract
        for agent_type in ("general-purpose", "Explore"):
            out = _run(self.cbs["SubagentStart"](
                self._base("SubagentStart", agent_id="a1", agent_type=agent_type), None, {}))
            self.assertEqual(out, {"hookSpecificOutput": {
                "hookEventName": "SubagentStart", "additionalContext": contract.SHELL_TOOL}})
        self.assertEqual([e for e in self.stream.tail() if e["kind"] == "hook"], [])


class TestBuildHooks(HooksCase):
    def test_build_hooks_wraps_every_event_in_matchers(self):
        try:
            import claude_agent_sdk  # noqa: F401
        except ImportError:
            self.skipTest("claude-agent-sdk not installed")
        table = hooks.build_hooks(self.home, slug="wren", root=self.root, machine=self.machine,
                                  stream=self.stream)
        for ev in ("PreToolUse", "PostToolUse", "PostToolUseFailure", "SubagentStop",
                   "SubagentStart", "UserPromptSubmit", "Stop", "PreCompact", "Notification",
                   "PermissionRequest"):
            self.assertIn(ev, table); self.assertTrue(table[ev][0].hooks)
        self.assertEqual(table["PreToolUse"][0].matcher, "Agent|Task|Bash")
        self.assertIsNone(table["PostToolUse"][0].matcher)


class TestPreCompactRequestsARollover(HermeticCase):
    def test_precompact_writes_its_checkpoint_and_requests_once(self):
        import asyncio
        from cousin_lib.runner import hooks
        from cousin_lib.runner.state import StateMachine
        from cousin_lib.runner.stream import EventStream
        home = temp_home(self); asked = []
        table = hooks.callbacks(home, slug="wren", root=home.parent.parent, machine=StateMachine(),
                                stream=EventStream(home, "t"), recall=lambda body: (None, 0),
                                request_rollover=asked.append)
        out = asyncio.run(table["PreCompact"]({"hook_event_name": "PreCompact", "trigger": "auto",
                                               "session_id": "s", "transcript_path": "/dev/null",
                                               "cwd": str(home)}, None, {}))
        self.assertEqual(asked, ["pre-compact"])
        self.assertIn("checkpoint written", out["systemMessage"])


if __name__ == "__main__":
    unittest.main()


class TestReplyGate(HooksCase):
    """A turn on operator or person chat that ends without `reply` is sent
    back once; the Stop after the block always passes."""

    def gated(self, threads, *, gate=True, peer_gate=True, thread_for_prompt=None):
        self.live = list(threads)
        return hooks.callbacks(self.home, slug="wren", root=self.root,
                               machine=self.machine, stream=self.stream,
                               recorder=lambda payload, cancelled=None: None,
                               live_threads=lambda: tuple(self.live), reply_gate=gate,
                               peer_gate=peer_gate, thread_for_prompt=thread_for_prompt)

    def stop(self, cbs, active=False):
        return _run(cbs["Stop"](self._base("Stop", stop_hook_active=active), None, {}))

    def reply(self, cbs, thread=None, agent_id=None):
        tool_input = {"text": "hi"} if thread is None else {"text": "hi", "thread": thread}
        payload = self._base("PostToolUse", tool_name=hooks.REPLY_TOOL, tool_input=tool_input,
                             tool_use_id="r", tool_response={})
        if agent_id:
            payload["agent_id"] = agent_id
        _run(cbs["PostToolUse"](payload, "r", {}))

    def send(self, cbs, to, agent_id=None):
        payload = self._base("PostToolUse", tool_name=hooks.SEND_TOOL,
                             tool_input={"to": to, "text": "done"},
                             tool_use_id="s", tool_response={})
        if agent_id:
            payload["agent_id"] = agent_id
        _run(cbs["PostToolUse"](payload, "s", {}))

    def test_an_unanswered_operator_turn_is_blocked_once(self):
        cbs = self.gated(["operator:ana"])
        out = self.stop(cbs)
        self.assertEqual(out["decision"], "block")
        self.assertIn("operator:ana", out["reason"])
        self.assertEqual([e["payload"]["threads"] for e in self.stream.tail()
                          if e["kind"] == "gate"], [["operator:ana"]])
        # the CLI marks the next Stop stop_hook_active: it passes, no loop
        self.assertEqual(self.stop(cbs, active=True), {})

    def test_an_implicit_reply_on_the_only_human_thread_passes(self):
        cbs = self.gated(["operator:ana"])
        self.reply(cbs)
        self.assertEqual(self.stop(cbs), {})

    def test_two_human_threads_need_a_named_reply_each(self):
        cbs = self.gated(["operator:ana", "person:sam"])
        self.reply(cbs, thread="operator:Ana")
        out = self.stop(cbs)
        self.assertIn("person:sam", out["reason"])
        self.assertNotIn("operator:ana", out["reason"])

    def test_schedule_and_loop_turns_are_not_gated(self):
        cbs = self.gated(["schedule", "loop:daemon", "system", "meeting:7"])
        self.assertEqual(self.stop(cbs), {})

    def test_an_unanswered_peer_turn_is_blocked_once_with_the_send_hint(self):
        cbs = self.gated(["peer:kestrel"])
        out = self.stop(cbs)
        self.assertEqual(out["decision"], "block")
        self.assertIn("send to peer:kestrel", out["reason"])
        self.assertIn("to=kestrel", out["reason"])
        self.assertIn("do not send a thanks back", out["reason"])
        self.assertEqual([e["payload"] for e in self.stream.tail() if e["kind"] == "gate"],
                         [{"gate": "send", "threads": ["peer:kestrel"]}])
        self.assertEqual(self.stop(cbs, active=True), {})

    def test_a_send_to_that_peer_passes_and_to_another_does_not(self):
        cbs = self.gated(["peer:kestrel"])
        self.send(cbs, "testa")
        self.assertEqual(self.stop(cbs)["decision"], "block")
        cbs = self.gated(["peer:kestrel"])
        self.send(cbs, " Kestrel ")
        self.assertEqual(self.stop(cbs), {})

    def test_a_subagent_send_does_not_count_and_the_peer_gate_can_be_off(self):
        cbs = self.gated(["peer:kestrel"])
        self.send(cbs, "kestrel", agent_id="sub-1")
        self.assertEqual(self.stop(cbs)["decision"], "block")
        self.assertEqual(self.stop(self.gated(["peer:kestrel"], peer_gate=False)), {})

    def test_each_gate_is_its_own_switch(self):
        # reply gate off, peer gate on: only the peer is owed
        cbs = self.gated(["operator:ana", "peer:kestrel"], gate=False)
        out = self.stop(cbs)
        self.assertNotIn("operator:ana", out["reason"]); self.assertIn("peer:kestrel", out["reason"])
        # both owed: one send-back, one event per gate
        cbs = self.gated(["operator:ana", "peer:kestrel"])
        before = len([e for e in self.stream.tail() if e["kind"] == "gate"])
        out = self.stop(cbs)
        self.assertIn("reply on operator:ana", out["reason"])
        self.assertIn("send to peer:kestrel", out["reason"])
        events = [e["payload"] for e in self.stream.tail() if e["kind"] == "gate"][before:]
        self.assertEqual(events, [{"gate": "reply", "threads": ["operator:ana"]},
                                  {"gate": "send", "threads": ["peer:kestrel"]}])

    def test_a_send_does_not_carry_over_into_the_peers_next_prompt(self):
        owner = {"kestrel here": "peer:kestrel"}
        cbs = self.gated(["peer:kestrel"], thread_for_prompt=owner.get)
        self.send(cbs, "kestrel")
        self.assertEqual(self.stop(cbs), {})
        _run(cbs["UserPromptSubmit"](self._base("UserPromptSubmit", prompt="kestrel here"),
                                     None, {}))
        self.assertEqual(self.stop(cbs)["decision"], "block")

    def test_a_subagent_reply_does_not_count_and_the_gate_can_be_off(self):
        cbs = self.gated(["operator:ana"])
        self.reply(cbs, agent_id="sub-1")
        self.assertEqual(self.stop(cbs)["decision"], "block")
        self.assertEqual(self.stop(self.gated(["operator:ana"], gate=False)), {})

    def test_a_reply_does_not_carry_over_into_the_next_prompt(self):
        cbs = self.gated(["operator:ana"])
        self.reply(cbs)
        self.assertEqual(self.stop(cbs), {})
        _run(cbs["UserPromptSubmit"](self._base("UserPromptSubmit", prompt="next"), None, {}))
        self.assertEqual(self.stop(cbs)["decision"], "block")

    def test_the_sdk_send_back_text_is_unchanged(self):
        self.assertEqual(
            hooks.reply_gate_reason(["operator:ana"]),
            "You are ending this turn without calling reply on operator:ana, so the person who"
            " wrote sees nothing on the chat surface. If an answer is due, call reply"
            " now. If none is (an acknowledgement, a message that needs no answer),"
            " just end the turn again: this check runs once per turn.")

    def test_the_decision_is_one_pure_function_both_lanes_call(self):
        live = ("operator:ana", "peer:kestrel", "person:Sam")
        self.assertEqual(hooks.unanswered_threads(live, set(), False),
                         ["operator:ana", "person:Sam"])
        self.assertEqual(hooks.unanswered_threads(live, {"person:sam"}, True), ["operator:ana"])
        self.assertEqual(hooks.unanswered_threads(("operator:ana", "loop:heartbeat"), set(), True),
                         [])
        # the peer gate, when on: the peers no send named
        self.assertEqual(hooks.unanswered_threads(live, set(), False, {"kestrel"}),
                         ["operator:ana", "person:Sam"])
        self.assertEqual(hooks.unanswered_threads(live, {"person:sam"}, True, set()),
                         ["operator:ana", "peer:kestrel"])
        ledger = hooks.ReplyLedger()
        ledger.note({"text": "hi", "thread": " Operator:Ana "})
        self.assertEqual(ledger.unanswered(("operator:ana",)), [])
        ledger.prompted("operator:ana")
        self.assertEqual(ledger.unanswered(("operator:ana",)), ["operator:ana"])

    def test_a_peer_folded_in_does_not_undo_the_operators_reply(self):
        owner = {"go on": "operator:ana", "kestrel here": "peer:kestrel"}
        cbs = self.gated(["operator:ana"], peer_gate=False, thread_for_prompt=owner.get)
        prompt = lambda text: _run(cbs["UserPromptSubmit"](
            self._base("UserPromptSubmit", prompt=text), None, {}))
        prompt("go on")
        self.reply(cbs)
        self.live.append("peer:kestrel")
        prompt("kestrel here")                     # folded into the operator's turn
        self.assertEqual(self.stop(cbs), {})
        # but a second operator message folded in needs its own answer
        prompt("go on")
        self.assertEqual(self.stop(cbs)["decision"], "block")
