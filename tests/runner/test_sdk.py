"""SdkRunner against a scripted client: the whole loop, no model."""
import asyncio
import dataclasses
import json
import os
import threading
import time
import unittest

try:
    from claude_agent_sdk import (AssistantMessage, CLIConnectionError, HookEventMessage,
                                  RateLimitEvent, RateLimitInfo, ResultMessage, SystemMessage,
                                  TextBlock, ThinkingBlock, ToolResultBlock, ToolUseBlock,
                                  UserMessage)
except ImportError:  # the `sdk` extra is optional; discovery skips, never errors
    raise unittest.SkipTest("claude-agent-sdk not installed")

from cousin_lib.delivery import Item
from cousin_lib.runner import hooks, wake
from cousin_lib.runner.sdk import SdkRunner
from tests._hermetic import HermeticCase
from tests.runner._home import temp_home


def init_msg(source="none", model="claude-haiku-4-5-20251001", session="s-1",
             tools=None, mcp_servers=None):
    data = {"apiKeySource": source, "model": model, "session_id": session}
    if tools is not None:
        data["tools"] = tools
    if mcp_servers is not None:
        data["mcp_servers"] = mcp_servers
    return SystemMessage(subtype="init", data=data)


def system_msg(subtype, **data):
    return SystemMessage(subtype=subtype, data=dict(data, type="system", subtype=subtype))


def assistant(text=None, tool=None):
    content = []
    if tool:
        content.append(ToolUseBlock(id="tu-1", name=tool, input={"command": "true"}))
    if text:
        content.append(TextBlock(text=text))
    return AssistantMessage(content=content, model="m")


def result(num_turns=1, cost=0.01, is_error=False, session="s-1", usage=None):
    return ResultMessage(subtype="success", duration_ms=10, duration_api_ms=5,
                         is_error=is_error, num_turns=num_turns, session_id=session,
                         total_cost_usd=cost, usage=usage)


def asked_resume(options):
    """The session id these options resume, by either path: the store's
    (`resume`, the key lane) or the CLI's own flag (the login lane)."""
    return options.resume or (options.extra_args or {}).get("resume")


def echo(message):
    """What the CLI replays for a user message it consumed, with
    `--replay-user-messages`, as the SDK's parser builds it
    (claude_agent_sdk/_internal/message_parser.py, case "user"): a list
    content keeps its text blocks as TextBlocks and drops any block type
    it has no case for (an image); a str content stays a str."""
    content = message["message"]["content"] if isinstance(message, dict) else message
    if isinstance(content, str):
        return UserMessage(content=content)
    return UserMessage(content=[TextBlock(text=b["text"]) for b in content
                                if b.get("type") == "text"])


MARKERS = ("HANG", "WAIT_FOR_INTERRUPT", "END", "PAUSE")



def _flag_value(argv, flag):
    """An option's value on the CLI argv, in either form the Agent SDK has
    used: "--flag value" (up to 0.2.180) or one "--flag=value" (0.2.201)."""
    for i, element in enumerate(argv):
        if element == flag:
            return argv[i + 1]
        if element.startswith(flag + "="):
            return element[len(flag) + 1:]
    raise AssertionError("%s not on the argv: %r" % (flag, argv))

class _Marker:
    def __init__(self, kind, seconds=0.0):
        self.kind, self.seconds = kind, seconds
        self.baseline = None   # interrupts seen before this marker could be released
        self.since = None      # when the reader first reached it

    def __repr__(self):
        return "<%s>" % self.kind


def _compile(turn):
    out = []
    for el in turn:
        if isinstance(el, str) and el in MARKERS:
            out.append(_Marker(el))
        elif isinstance(el, tuple) and el and el[0] == "SLOW":
            out.append(_Marker("SLOW", float(el[1])))
        elif isinstance(el, tuple) and el and el[0] == "CALL":
            marker = _Marker("CALL"); marker.fn = el[1]   # the model calling an in-process tool
            out.append(marker)
        else:
            out.append(el)
    return out


class ScriptedClient:
    """Models the real client: ONE message stream for the client's life,
    and `receive_response()` yields from it up to and including the next
    ResultMessage, then stops; the next call continues where the last one
    left off.

    Each script is one CLI turn. A query() while the CLI is idle (the
    stream empty, or its head a ResultMessage: the model has finished)
    starts a NEW CLI turn after whatever is still unread: its echo, then
    the next script, or a default text and result when the scripts are
    used up. A query() while a turn is still generating (anything but a
    result before the next ResultMessage, PAUSE aside) is folded into it:
    its echo is inserted before the remaining elements. A query() on a
    client that is not connected, or whose CLI died, raises
    CLIConnectionError before anything is written, as the real one does.

    Markers (every one is peeked, waited on, then popped, so a cancelled
    read consumes nothing):
      "HANG"               silent until interrupt() is called after the
                           reader reached it, then the stream continues
      "WAIT_FOR_INTERRUPT" silent until the turn is interrupted, then yields
                           a result
      ("SLOW", s)          silent for s seconds or until the turn is
                           interrupted, then the stream continues
      "PAUSE"              the transport holds the stream here until
                           resume(); the model is NOT generating, so a
                           query() meanwhile starts a new CLI turn when only
                           a result follows
      "END"                the CLI died: this and every later read ends with
                           no ResultMessage
      ("CALL", fn)         calls fn() when the reader reaches it (a tool the
                           model calls), then the stream continues
    Anything inserted ahead of a marker being waited on is yielded first.
    `delay` seconds before every element lets a test poke mid-turn."""

    def __init__(self, options, scripts, delay=0.0):
        self.options = options
        self.turns = [_compile(script) for script in scripts]
        self.stream = []
        self.delay = delay
        self.queries = []
        self.models = []        # set_model calls: (model, queries written before it)
        self.interrupts = 0
        self.connected = False
        self.ended = False
        self.paused = False
        self._go = False

    async def connect(self, prompt=None):
        self.connected = True

    async def disconnect(self):
        self.connected = False

    def resume(self):
        self._go = True

    def _generating(self):
        for el in self.stream:
            if isinstance(el, ResultMessage):
                return False
            if isinstance(el, _Marker) and el.kind == "PAUSE":
                continue
            return True
        return False

    async def query(self, prompt, session_id="default"):
        if not self.connected or self.ended:
            raise CLIConnectionError("Not connected. Call connect() first.")
        # The real client's contract: a str, or an async iterable of message
        # dicts (a bare dict would reach `async for` there and raise).
        messages = [prompt] if isinstance(prompt, str) else [m async for m in prompt]
        for message in messages:
            self.queries.append(message)
            if self._generating():
                self._queue_echo(message)
                continue
            turn = self.turns.pop(0) if self.turns else [assistant(text="ok"), result()]
            for el in turn:
                if isinstance(el, _Marker) and el.kind in ("WAIT_FOR_INTERRUPT", "SLOW"):
                    el.baseline = self.interrupts
            self.stream.extend([self._turn_echo(message), *turn])

    def _queue_echo(self, message):
        """A query() while the model generates: its echo goes ahead of the
        rest of the turn."""
        self.stream.insert(0, echo(message))

    def _turn_echo(self, message):
        """The echo of a row that starts a CLI turn of its own."""
        return echo(message)

    async def interrupt(self):
        if not self.connected or self.ended:
            raise CLIConnectionError("Not connected. Call connect() first.")
        self.interrupts += 1

    async def set_model(self, model=None):
        if not self.connected or self.ended:
            raise CLIConnectionError("Not connected. Call connect() first.")
        self.models.append((model, len(self.queries)))

    def _released(self, marker):
        if marker.kind == "PAUSE":
            if self._go:
                self._go, self.paused = False, False
                return True
            self.paused = True
            return False
        if self.interrupts > marker.baseline:
            return True
        return (marker.kind == "SLOW"
                and time.monotonic() - marker.since >= marker.seconds)

    def _remove(self, marker):
        for i, el in enumerate(self.stream):
            if el is marker:
                del self.stream[i]
                return

    async def receive_response(self):
        while not self.ended:
            if not self.stream:          # an idle CLI says nothing
                await asyncio.sleep(0.02)
                continue
            if self.delay:
                await asyncio.sleep(self.delay)
            head = self.stream[0]
            if isinstance(head, _Marker):
                if head.kind == "CALL":
                    self._remove(head)
                    head.fn()
                    continue
                if head.kind == "END":
                    self.ended = True
                    return
                if head.baseline is None:
                    head.baseline = self.interrupts
                if head.since is None:
                    head.since = time.monotonic()
                while self.stream and self.stream[0] is head and not self._released(head):
                    await asyncio.sleep(0.02)
                if not self.stream or self.stream[0] is not head:
                    continue             # something was inserted ahead of it
                self._remove(head)
                if head.kind != "WAIT_FOR_INTERRUPT":
                    continue
                msg = result(is_error=False)
            else:
                msg = self.stream.pop(0)
            yield msg
            if isinstance(msg, ResultMessage):
                return


WAIT_S = 30.0   # a deadline, not a delay: _wait returns as soon as the condition holds


def _wait(pred, timeout=WAIT_S):
    t = time.monotonic()
    while time.monotonic() - t < timeout:
        if pred():
            return True
        time.sleep(0.02)
    return False


def _results(r, drained=False):
    return [e["payload"] for e in r.events() if e["kind"] == "result"
            and bool(e["payload"].get("drained")) == drained]


def _errors(r):
    return [e["payload"].get("error", "") for e in r.events() if e["kind"] == "error"]


class TestScriptedClient(HermeticCase):
    def test_a_cancelled_read_leaves_a_hang_in_the_stream(self):
        async def go():
            c = ScriptedClient(None, [["HANG", assistant(text="after"), result()]])
            await c.connect()
            await c.query("x")
            it = c.receive_response().__aiter__()
            first = await it.__anext__()                 # the echo
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(it.__anext__(), 0.1)   # cancelled on the HANG
            await c.interrupt()
            it2 = c.receive_response().__aiter__()
            second = await asyncio.wait_for(it2.__anext__(), 1.0)
            await it2.aclose()
            return first, second
        first, second = asyncio.run(go())
        self.assertIsInstance(first, UserMessage)
        self.assertEqual(second.content[0].text, "after")

    def test_a_query_while_generating_is_echoed_ahead_of_the_rest(self):
        async def go():
            c = ScriptedClient(None, [[assistant(text="a"), assistant(text="b"), result()]])
            await c.connect()
            await c.query("one")
            await c.query("two")
            return [m async for m in c.receive_response()]
        msgs = asyncio.run(go())
        self.assertEqual([m.content for m in msgs[:2]], ["two", "one"])
        self.assertIsInstance(msgs[-1], ResultMessage)

    def test_a_query_when_only_the_result_is_left_starts_a_new_cli_turn(self):
        async def go():
            c = ScriptedClient(None, [[assistant(text="a"), result(num_turns=1)]])
            await c.connect()
            await c.query("one")
            it = c.receive_response()
            got = [await it.__anext__(), await it.__anext__()]   # echo, text
            await c.query("two")                                   # only the result is left
            got += [m async for m in it]
            got += [m async for m in c.receive_response()]
            return got
        msgs = asyncio.run(go())
        kinds = [type(m).__name__ for m in msgs]
        self.assertEqual(kinds, ["UserMessage", "AssistantMessage", "ResultMessage",
                                 "UserMessage", "AssistantMessage", "ResultMessage"])
        self.assertEqual(msgs[3].content, "two")

    def test_an_unconnected_client_refuses_a_query(self):
        async def go():
            c = ScriptedClient(None, [])
            await c.query("x")
        with self.assertRaises(CLIConnectionError):
            asyncio.run(go())


class TestSdkRunner(HermeticCase):
    def setUp(self):
        super().setUp()
        self.home = temp_home(self)

    def _runner(self, scripts, **kw):
        made = {"clients": []}
        delay = kw.pop("delay", 0.0)  # the client's knob, never SdkRunner's

        def factory(options):
            made["client"] = ScriptedClient(options, scripts, delay=delay)
            made["clients"].append(made["client"])
            return made["client"]
        r = SdkRunner(self.home, client_factory=factory, **kw)
        self.addCleanup(r.stop)
        return r, made

    def _op(self, body):
        return Item("operator:priya", "chat", body, sender="Priya")

    # -- options -------------------------------------------------------------
    def test_options_carry_the_key_only_when_given(self):
        r, _ = self._runner([])
        self.assertNotIn("ANTHROPIC_API_KEY", r.options().env)
        r2 = SdkRunner(self.home, client_factory=lambda o: ScriptedClient(o, []), api_key="sk-test")
        self.assertEqual(r2.options().env["ANTHROPIC_API_KEY"], "sk-test")

    def test_the_cousin_tools_are_always_loaded_never_deferred(self):
        # The CLI defers MCP tools behind its tool search; a cousin then
        # has to search before its first memory, send or reply call.
        server = self._runner([])[0].options().mcp_servers["cousin"]
        self.assertEqual(server["type"], "sdk")
        self.assertIs(server["alwaysLoad"], True)

    def test_options_ask_the_cli_to_replay_every_user_message(self):
        r, _ = self._runner([])
        self.assertIn("replay-user-messages", r.options().extra_args)
        self.assertIsNone(r.options().extra_args["replay-user-messages"])

    # -- commit attribution ---------------------------------------------
    def test_options_ask_for_summarized_thinking_by_default(self):
        r, _ = self._runner([])
        self.assertEqual(r.options().thinking, {"type": "adaptive", "display": "summarized"})

    def test_a_cousin_can_turn_the_summaries_off(self):
        (self.home / "cousin.toml").write_text(
            (self.home / "cousin.toml").read_text() + 'thinking_display = "omitted"\n')
        r, _ = self._runner([])
        self.assertEqual(r.options().thinking, {"type": "adaptive", "display": "omitted"})

    def test_a_slow_call_moves_to_the_background_after_thirty_seconds_by_default(self):
        r, _ = self._runner([])
        env = r.options().env
        self.assertEqual(env["CLAUDE_CODE_AUTO_BACKGROUND_TIMEOUT_MS"], "30000")
        self.assertEqual(env["CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS"], "30000")
        # without it the CLI moves no MCP call in a session driven over a stream
        self.assertEqual(env["CLAUDE_AUTO_BACKGROUND_TASKS"], "1")

    def test_a_cousin_whose_tool_waits_on_purpose_keeps_it_in_front(self):
        (self.home / "cousin.toml").write_text(
            (self.home / "cousin.toml").read_text() + "background_tools_after_s = 0\n")
        r, _ = self._runner([])
        env = r.options().env
        self.assertNotIn("CLAUDE_AUTO_BACKGROUND_TASKS", env)
        self.assertNotIn("CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS", env)
        self.assertEqual(env["CLAUDE_CODE_AUTO_BACKGROUND_TIMEOUT_MS"], "30000")

    def test_an_openrouter_account_keeps_the_clis_own_display(self):
        r, _ = self._runner([])
        r.account = dataclasses.replace(r.account, kind="openrouter")
        self.assertIsNone(r._thinking())

    def test_the_display_stays_put_when_cousin_toml_changes_mid_session(self):
        r, _ = self._runner([])
        (self.home / "cousin.toml").write_text(
            (self.home / "cousin.toml").read_text() + 'thinking_display = "omitted"\n')
        self.assertEqual(r.options().thinking["display"], "summarized")

    def test_options_carry_no_settings_by_default(self):
        r, _ = self._runner([])
        self.assertIsNone(r.options().settings)

    def test_options_carry_attribution_settings_when_the_cousin_turns_it_off(self):
        (self.home / "cousin.toml").write_text(
            (self.home / "cousin.toml").read_text() + "commit_attribution = false\n")
        r, _ = self._runner([])
        settings = json.loads(r.options().settings)
        self.assertIs(settings["includeCoAuthoredBy"], False)
        self.assertEqual(settings["attribution"], {"commit": "", "pr": ""})

    def test_options_carry_no_settings_when_explicitly_on(self):
        (self.home / "cousin.toml").write_text(
            (self.home / "cousin.toml").read_text() + "commit_attribution = true\n")
        r, _ = self._runner([])
        self.assertIsNone(r.options().settings)

    def _cousin_agent(self, text):
        (self.home / "cousin.toml").write_text((self.home / "cousin.toml").read_text() + text)

    def test_the_clis_own_extras_go_when_the_cousin_turns_them_off(self):
        self._cousin_agent('connectors = false\nbundled_skills = false\n'
                           'tools_off = ["Workflow", "ReportFindings"]\n')
        r, _ = self._runner([])
        o = r.options()
        self.assertEqual(json.loads(o.settings), {"disableClaudeAiConnectors": True,
                                                  "disableBundledSkills": True})
        self.assertEqual(o.disallowed_tools, ["ReportFindings", "Workflow"])
        # settings, never the CLI's variables: every command it runs would inherit those
        self.assertNotIn("ENABLE_CLAUDEAI_MCP_SERVERS", o.env)
        self.assertNotIn("CLAUDE_CODE_DISABLE_BUNDLED_SKILLS", o.env)

    def test_one_extra_off_leaves_the_others_and_the_attribution_alone(self):
        self._cousin_agent("connectors = false\ncommit_attribution = false\n")
        r, _ = self._runner([])
        o = r.options()
        self.assertEqual(json.loads(o.settings),
                         {"includeCoAuthoredBy": False, "attribution": {"commit": "", "pr": ""},
                          "disableClaudeAiConnectors": True})
        self.assertEqual(o.disallowed_tools, [])

    def test_the_extras_stay_put_when_cousin_toml_changes_mid_session(self):
        # they are part of the cached prefix: a reconnect must not move it
        r, _ = self._runner([])
        self._cousin_agent('connectors = false\ntools_off = ["Workflow"]\n')
        o = r.options()
        self.assertIsNone(o.settings)
        self.assertEqual(o.disallowed_tools, [])

    def test_the_real_transport_puts_the_extras_on_the_cli_argv(self):
        from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport
        self._cousin_agent('connectors = false\ntools_off = ["Workflow", "ReportFindings"]\n')
        r, _ = self._runner([])
        transport = SubprocessCLITransport("hi", r.options())
        transport._cli_path = "/bin/true"
        argv = transport._build_command()
        self.assertEqual(json.loads(_flag_value(argv, "--settings")),
                         {"disableClaudeAiConnectors": True})
        self.assertEqual(_flag_value(argv, "--disallowedTools"), "ReportFindings,Workflow")

    def test_the_real_transport_puts_it_on_the_cli_argv(self):
        # Not the SDK's own dataclass, the actual argv SubprocessCLITransport
        # would exec: options.settings is a free-form field several SDK
        # layers could still drop before it reaches the CLI. _cli_path is
        # set by hand so _build_command runs without connect()'s real CLI
        # discovery / subprocess spawn.
        from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport
        (self.home / "cousin.toml").write_text(
            (self.home / "cousin.toml").read_text() + "commit_attribution = false\n")
        r, _ = self._runner([])
        transport = SubprocessCLITransport("hi", r.options())
        transport._cli_path = "/bin/true"
        argv = transport._build_command()
        self.assertIn("--settings", argv)
        settings = json.loads(argv[argv.index("--settings") + 1])
        self.assertIs(settings["includeCoAuthoredBy"], False)
        self.assertEqual(settings["attribution"], {"commit": "", "pr": ""})

    def test_the_real_transport_puts_the_thinking_display_on_the_cli_argv(self):
        from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport
        r, _ = self._runner([])
        transport = SubprocessCLITransport("hi", r.options())
        transport._cli_path = "/bin/true"
        argv = transport._build_command()
        self.assertEqual(_flag_value(argv, "--thinking"), "adaptive")
        self.assertEqual(_flag_value(argv, "--thinking-display"), "summarized")

    # -- the system prompt never on the argv (#154) ----------------------------
    def test_the_real_argv_names_the_prompt_file_and_never_holds_its_text(self):
        # The composed prompt (law, contract, persona) on the CLI's argv is
        # readable by every local user (ps, /proc/<pid>/cmdline): the argv
        # SubprocessCLITransport would exec holds the private file's path only.
        from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport
        from cousin_lib.runner import prompt
        (self.home / "self-portrait.md").write_text(
            "# Testa\n\nTesta keeps a private ledger of the vault codes.\n")
        r, _ = self._runner([])
        transport = SubprocessCLITransport("hi", r.options())
        transport._cli_path = "/bin/true"
        argv = transport._build_command()
        path = prompt.system_prompt_path(self.home)
        text = path.read_text()
        self.assertIn("private ledger of the vault codes", text)
        self.assertNotIn("--append-system-prompt", argv)
        self.assertNotIn("--system-prompt", argv)
        at = argv.index("--append-system-prompt-file")
        self.assertEqual(argv[at + 1], str(path))
        self.assertTrue(path.is_absolute())
        for element in argv:
            self.assertNotIn("private ledger", element)
            self.assertNotIn("# Framework law", element)
        self.assertLess(max(len(a) for a in argv if not a.startswith("{")), 4096)

    def test_the_preset_switches_still_reach_the_cli_without_the_text(self):
        r, _ = self._runner([])
        sp = r.options().system_prompt
        self.assertEqual(sp, {"type": "preset", "preset": "claude_code",
                              "exclude_dynamic_sections": True, "snapshot": True})

    def test_a_new_options_call_rewrites_the_file(self):
        from cousin_lib.runner import prompt
        r, _ = self._runner([])
        r.options()
        (self.home / "self-portrait.md").write_text("# Testa\n\nTesta changed her mind.\n")
        r.options(resume="s-1")
        self.assertIn("Testa changed her mind.", prompt.system_prompt_path(self.home).read_text())

    # -- one turn ----------------------------------------------------------------
    def test_a_turn_records_init_text_tool_and_result_and_closes_the_row(self):
        r, made = self._runner([[init_msg("none"), assistant(tool="Bash"),
                                  assistant(text="done"), result()]])
        r.start()
        receipt = r.enqueue(self._op("hello"))
        # the result is appended, then the row closes: wait for both
        self.assertTrue(_wait(lambda: any(e["kind"] == "result" for e in r.events())
                              and r.inbox.get(receipt.inbox_id)["state"] == "done"))
        kinds = [e["kind"] for e in r.events()]
        for k in ("session_init", "turn_start", "tool", "text", "result"):
            self.assertIn(k, kinds)
        init = next(e for e in r.events() if e["kind"] == "session_init")
        self.assertEqual(init["payload"]["apiKeySource"], "none")
        self.assertEqual(r.inbox.get(receipt.inbox_id)["state"], "done")
        self.assertEqual(r.inbox.get(receipt.inbox_id)["outcome"], "delivered")
        prompt = made["client"].queries[0]
        self.assertEqual(prompt["message"]["content"][0]["text"].splitlines()[0][:16], "[operator:priya]")

    def test_session_init_records_the_tools_and_mcp_servers_the_cli_offers(self):
        r, _ = self._runner([[init_msg(tools=["mcp__cousin__memory", "mcp__cousin__reply"],
                                       mcp_servers=[{"name": "cousin", "status": "connected"}]),
                              assistant(text="ok"), result()]])
        r.start()
        r.enqueue(self._op("hello"))
        self.assertTrue(_wait(lambda: any(e["kind"] == "result" for e in r.events())))
        init = next(e for e in r.events() if e["kind"] == "session_init")
        self.assertEqual(init["payload"]["tools"], ["mcp__cousin__memory", "mcp__cousin__reply"])
        self.assertEqual(init["payload"]["mcp_servers"], [{"name": "cousin", "status": "connected"}])

    def test_session_init_defaults_tools_and_mcp_servers_to_empty_lists(self):
        r, _ = self._runner([[init_msg(), assistant(text="ok"), result()]])
        r.start()
        r.enqueue(self._op("hello"))
        self.assertTrue(_wait(lambda: any(e["kind"] == "result" for e in r.events())))
        init = next(e for e in r.events() if e["kind"] == "session_init")
        self.assertEqual(init["payload"]["tools"], [])
        self.assertEqual(init["payload"]["mcp_servers"], [])

    # -- usage ---------------------------------------------------------------
    def test_a_successful_results_usage_dict_lands_in_the_event(self):
        usage = {"input_tokens": 10, "output_tokens": 3,
                 "cache_creation_input_tokens": 0, "cache_read_input_tokens": 128}
        r, _ = self._runner([[init_msg(), assistant(text="ok"), result(usage=usage)]])
        r.start()
        r.enqueue(self._op("hello"))
        self.assertTrue(_wait(lambda: _results(r)))
        self.assertEqual(_results(r)[0]["usage"], usage)

    def test_a_result_with_no_usage_carries_none(self):
        r, _ = self._runner([[init_msg(), assistant(text="ok"), result()]])
        r.start()
        r.enqueue(self._op("hello"))
        self.assertTrue(_wait(lambda: _results(r)))
        self.assertIsNone(_results(r)[0]["usage"])

    def test_the_echo_of_the_row_is_recorded_as_a_user_event_naming_it(self):
        r, _ = self._runner([[init_msg(), assistant(text="done"), result()]])
        r.start()
        a = r.enqueue(self._op("hello"))
        self.assertTrue(_wait(lambda: _results(r)))
        users = [e["payload"] for e in r.events() if e["kind"] == "user"]
        self.assertEqual([u["echo_of"] for u in users], [a.inbox_id])
        self.assertIn("hello", users[0]["text"])

    def test_a_result_before_the_rows_echo_does_not_close_it(self):
        # the stream still holds a stale result from an earlier CLI turn
        made = {}

        def factory(options):
            made["client"] = ScriptedClient(options, [[init_msg(), assistant(text="ok"),
                                                       result(num_turns=5)]])
            made["client"].stream.append(result(num_turns=9))
            return made["client"]
        r = SdkRunner(self.home, client_factory=factory)
        self.addCleanup(r.stop)
        r.start()
        a = r.enqueue(self._op("x"))
        # the result is appended, then the row closes: wait for both
        self.assertTrue(_wait(lambda: len(_results(r)) == 2
                              and r.inbox.get(a.inbox_id)["state"] == "done"))
        res = _results(r)
        self.assertEqual([(x["inbox_ids"], x["num_turns"]) for x in res],
                         [([], 9), ([a.inbox_id], 5)])
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "delivered")

    # -- folding -----------------------------------------------------------------
    def test_a_midturn_operator_message_is_queried_into_the_live_turn(self):
        # PAUSE holds the stream open until the second row is in: a timed
        # delay left the fold to the scheduler and flaked under load
        r, made = self._runner([[init_msg(), assistant(tool="Bash"), "PAUSE",
                                 assistant(text="x"), result()]])
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        b = r.enqueue(self._op("second"))
        self.assertTrue(_wait(lambda: len(made["client"].queries) == 2),
                        "the second was query()'d mid-turn")
        made["client"].resume()
        self.assertTrue(_wait(lambda: any(e["kind"] == "result" for e in r.events())))
        res = _results(r)
        self.assertEqual(len(res), 1)
        self.assertEqual(sorted(res[0]["inbox_ids"]), sorted([a.inbox_id, b.inbox_id]))

    def test_a_folded_message_is_waiting_until_the_model_takes_it_in(self):
        """Handed to the CLI at once, read only when the running step is
        over: the stream says both, and the chat reads the difference."""
        r, made = self._runner([[init_msg(), assistant(tool="Bash"), "PAUSE",
                                 assistant(text="x"), result()]])
        r.start()
        first = Item("operator:priya", "chat", "first", sender="priya", message_id=71)
        second = Item("operator:priya", "chat", "second", sender="priya", message_id=72)
        a = r.enqueue(first)
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        self.assertTrue(_wait(lambda: r.inbox.reading("priya").get(71, {}).get("state") == "seen"))
        # like the CLI: the echo comes after the running step, not at once
        client = made["client"]
        client._queue_echo = lambda message: client.stream.insert(1, echo(message))
        b = r.enqueue(second)
        self.assertTrue(_wait(lambda: any(e["kind"] == "folded" for e in r.events())))
        folded = [e["payload"] for e in r.events() if e["kind"] == "folded"]
        self.assertEqual(folded, [{"inbox_id": b.inbox_id, "thread_id": "operator:priya",
                                   "text": "second"}])
        self.assertEqual(r.inbox.reading("priya")[72]["state"], "waiting")
        made["client"].resume()
        self.assertTrue(_wait(lambda: _results(r)))
        self.assertEqual(r.inbox.reading("priya")[72]["state"], "seen")
        self.assertIsNotNone(r.inbox.get(a.inbox_id))
        order = [e["kind"] for e in r.events()
                 if e["kind"] == "folded" or e["payload"].get("echo_of") == b.inbox_id]
        self.assertEqual(order, ["folded", "user"])

    def test_a_folded_event_that_cannot_be_written_puts_no_handed_over_row_back(self):
        """The CLI has the message by then: back in the queue it would be
        claimed a second time."""
        from unittest import mock
        r, made = self._runner([[init_msg(), assistant(tool="Bash"), "PAUSE",
                                 assistant(text="x"), result()]])
        append, back = r.stream.append, []

        def full(kind, *a, **kw):
            if kind == "folded":
                raise OSError("no space left")
            return append(kind, *a, **kw)
        r.start()
        r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        requeue = r.inbox.requeue
        with mock.patch.object(r.stream, "append", full), \
                mock.patch.object(r.inbox, "requeue",
                                  lambda i, *a, **kw: (back.append(i), requeue(i, *a, **kw))):
            b = r.enqueue(self._op("second"))
            self.assertTrue(_wait(lambda: r.inbox.get(b.inbox_id)["state"] == "done"))
        self.assertNotIn(b.inbox_id, back)

    def test_a_fold_that_lands_mid_stream_is_echoed_and_closed_by_the_first_result(self):
        r, made = self._runner([[init_msg(), "PAUSE", assistant(text="answer"), result()]])
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        b = r.enqueue(self._op("second"))
        self.assertTrue(_wait(lambda: len(made["client"].queries) == 2))
        made["client"].resume()
        self.assertTrue(_wait(lambda: r.state() == "idle" and _results(r)))
        time.sleep(0.3)
        res = _results(r)
        self.assertEqual(len(res), 1)
        self.assertEqual(sorted(res[0]["inbox_ids"]), sorted([a.inbox_id, b.inbox_id]))
        for i in (a, b):
            self.assertEqual(r.inbox.get(i.inbox_id)["outcome"], "delivered")

    def test_a_fold_after_the_last_message_is_closed_by_its_own_result_and_nothing_shifts(self):
        r, made = self._runner([[init_msg(), assistant(text="one"), "PAUSE", result(num_turns=1)],
                                [assistant(text="two"), result(num_turns=2)],
                                [assistant(text="three"), result(num_turns=3)]])
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        b = r.enqueue(self._op("second, while only the result is left"))
        self.assertTrue(_wait(lambda: len(made["client"].queries) == 2))
        made["client"].resume()
        self.assertTrue(_wait(lambda: len(_results(r)) == 2))
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        c = r.enqueue(self._op("third"))
        # the result is appended, then the row closes: wait for both
        self.assertTrue(_wait(lambda: len(_results(r)) == 3
                              and r.inbox.get(c.inbox_id)["state"] == "done"))
        res = _results(r)
        self.assertEqual([(x["inbox_ids"], x["num_turns"]) for x in res],
                         [([a.inbox_id], 1), ([b.inbox_id], 2), ([c.inbox_id], 3)])
        kinds = [(e["kind"], e["payload"].get("echo_of")) for e in r.events()
                 if e["kind"] in ("user", "result")]
        self.assertEqual(kinds[:4], [("user", a.inbox_id), ("result", None),
                                     ("user", b.inbox_id), ("result", None)])
        for i in (a, b, c):
            self.assertEqual(r.inbox.get(i.inbox_id)["outcome"], "delivered")

    def test_nothing_is_folded_once_an_interrupt_is_requested(self):
        r, made = self._runner([[init_msg(), ("SLOW", 30), "PAUSE",
                                 assistant(text="winding down"), result()]])
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        self.assertTrue(r.interrupt())
        self.assertTrue(_wait(lambda: made["client"].paused))
        b = r.enqueue(self._op("after the interrupt"))
        time.sleep(0.6)   # three poll periods
        self.assertEqual(len(made["client"].queries), 1)
        made["client"].resume()
        self.assertTrue(_wait(lambda: len(_results(r)) == 2))
        res = _results(r)
        self.assertEqual((res[0]["inbox_ids"], res[0]["interrupted"]), ([a.inbox_id], True))
        self.assertEqual((res[1]["inbox_ids"], res[1]["interrupted"]), ([b.inbox_id], False))

    def test_a_midturn_peer_message_is_queried_into_the_live_turn(self):
        """A peer (a cousin, thread peer:<slug>) folds like an
        operator: a coordinator's STOP must reach a peer in a long turn.
        It goes through the same write as an operator fold (`_send`), with
        its thread in the envelope header."""
        r, made = self._runner([[init_msg(), assistant(tool="Bash"), "PAUSE",
                                 assistant(text="x"), result()]])
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        b = r.enqueue(Item("peer:testa", "chat", "STOP", sender="Testa"))
        self.assertTrue(_wait(lambda: len(made["client"].queries) == 2),
                        "the peer row was query()'d mid-turn")
        text = made["client"].queries[1]["message"]["content"][0]["text"]
        self.assertTrue(text.startswith("[peer:testa] chat from Testa"), text)
        self.assertIn("STOP", text)
        made["client"].resume()
        self.assertTrue(_wait(lambda: any(e["kind"] == "result" for e in r.events())))
        res = _results(r)
        self.assertEqual(len(res), 1)
        self.assertEqual(sorted(res[0]["inbox_ids"]), sorted([a.inbox_id, b.inbox_id]))
        self.assertTrue(_wait(lambda: r.inbox.get(b.inbox_id)["state"] == "done"))
        self.assertEqual(r.inbox.get(b.inbox_id)["outcome"], "delivered")

    def test_meeting_loop_and_schedule_rows_wait_for_the_turn_boundary(self):
        """What stays unfolded: a meeting line is a round's
        turn, a loop or a schedule is the cousin's own timer; each is a
        turn of its own, never written into someone else's."""
        r, made = self._runner([[init_msg(), assistant(tool="Bash"), "PAUSE",
                                 assistant(text="x"), result()]])
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        # each its own turn, in priority order: meeting, schedule, loop
        waiting = [r.enqueue(Item("meeting:7", "meeting", "your turn", sender="")),
                   r.enqueue(Item("schedule", "schedule", "timer", sender="")),
                   r.enqueue(Item("loop:heartbeat", "loop", "beat", sender=""))]
        time.sleep(4 * r.poll_s + 0.2)   # several folds had their chance
        self.assertEqual(len(made["client"].queries), 1)
        made["client"].resume()
        self.assertTrue(_wait(lambda: len(_results(r)) == 4))
        self.assertEqual([x["inbox_ids"] for x in _results(r)],
                         [[a.inbox_id]] + [[w.inbox_id] for w in waiting])

    def test_with_a_peer_folded_reply_never_targets_the_peer_and_send_does(self):
        """An operator turn with a peer folded has two live threads.
        reply is the chat surface only: named, the peer thread is refused
        with the send hint; unnamed, it is refused (never guessed); named,
        the operator's thread works. send reaches the peer."""
        from unittest import mock
        from cousin_lib.runner import tools
        from tests.runner.test_tools import _install
        _, self.home = _install(self)
        r, made = self._runner([[init_msg(), assistant(tool="Bash"), "PAUSE",
                                 assistant(text="x"), result()]])
        r.start()
        r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        peer = r.enqueue(Item("peer:testa", "chat", "STOP", sender="Testa"))
        self.assertTrue(_wait(lambda: len(made["client"].queries) == 2))
        # the folded row joins the turn when its echo is read (the CLI took it
        # up), not when it is written: wait for that echo, not for the write
        self.assertTrue(_wait(lambda: any(e["kind"] == "user"
                                          and e["payload"].get("echo_of") == peer.inbox_id
                                          for e in r.events())))
        self.assertEqual(r.turn.snapshot(), (True, ("operator:priya", "peer:testa")))
        ctx = r.tool_context
        text, err = tools.call(ctx, "reply", {"text": "stopping", "thread": "peer:testa"})
        self.assertTrue(err, text)
        self.assertIn("send", text)
        text, err = tools.call(ctx, "reply", {"text": "on it"})
        self.assertTrue(err, text)                 # two live threads: never guessed
        self.assertIn("thread=operator:priya", text)
        text, err = tools.call(ctx, "reply", {"text": "on it", "thread": "operator:priya"})
        self.assertFalse(err, text)
        self.assertIn("replied to priya", text)
        with mock.patch("cousin_lib.chat.send_message", return_value={"ok": True}) as sm:
            text, err = tools.call(ctx, "send", {"to": "testa", "text": "stopping"})
        self.assertFalse(err, text)
        self.assertEqual(sm.call_args.args[2], "testa")
        made["client"].resume()
        self.assertTrue(_wait(lambda: len(_results(r)) == 1))

    # -- interrupt ---------------------------------------------------------------
    def test_interrupt_calls_the_client_and_marks_the_result(self):
        r, made = self._runner([[init_msg(), "WAIT_FOR_INTERRUPT"]])
        r.start()
        r.enqueue(self._op("slow"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        self.assertTrue(r.interrupt())
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        self.assertEqual(made["client"].interrupts, 1)
        self.assertTrue(_results(r)[-1]["interrupted"])

    # -- waiting_permission --------------------------------------------------------
    def _ask_permission(self, r):
        """What the PermissionRequest hook does mid-turn, under the runner's lock."""
        cbs = hooks.callbacks(r.home, slug="wren", root=r.home, machine=r.machine,
                              stream=r.stream, lock=r._lock)
        asyncio.run(cbs["PermissionRequest"]({"hook_event_name": "PermissionRequest",
                                              "tool_name": "Bash", "tool_input": {}}, None, {}))
        self.assertEqual(r.state(), "waiting_permission")

    def _reached_init(self, r):
        return _wait(lambda: any(e["kind"] == "session_init" for e in r.events()))

    def test_a_message_while_waiting_permission_moves_the_machine_back_to_running(self):
        hook_event = HookEventMessage(subtype="hook_response", data={},
                                      hook_event_name="PermissionRequest")
        r, made = self._runner([[init_msg(), "PAUSE", hook_event, "PAUSE",
                                 assistant(text="granted"), result()]])
        r.start()
        r.enqueue(self._op("needs a tool"))
        self.assertTrue(self._reached_init(r))
        self._ask_permission(r)
        made["client"].resume()
        # the hook's own event, not any `system` one: a start appends `fresh`
        self.assertTrue(_wait(lambda: any(e["kind"] == "system"
                                          and e["payload"].get("subtype") == "hook_response"
                                          for e in r.events())
                              and made["client"].paused))
        self.assertEqual(r.state(), "waiting_permission")   # a hook's own event settles nothing
        made["client"].resume()
        # The machine's state is set before its `state` event is appended, so
        # wait for the idle EVENT, not for state() == "idle" (seen flaky under load).
        def moves():
            return [(e["payload"]["from"], e["payload"]["to"])
                    for e in r.events() if e["kind"] == "state"]
        self.assertTrue(_wait(lambda: _results(r) and ("running", "idle") in moves()))
        self.assertIn(("waiting_permission", "running"), moves())
        self.assertEqual(moves()[-1], ("running", "idle"))

    def test_an_approval_that_waits_holds_waiting_permission_past_a_message(self):
        """A message settles a CLI permission, not a policy.toml approval
        that still waits on the operator (approve.Approver.pending)."""
        r, made = self._runner([[init_msg(), "PAUSE", assistant(text="mid"), "PAUSE",
                                 assistant(text="done"), result()]])
        r.start()
        r.enqueue(self._op("needs approval"))
        self.assertTrue(self._reached_init(r))
        self._ask_permission(r)
        r.approvals._waiting = 1
        made["client"].resume()
        self.assertTrue(_wait(lambda: any(e["kind"] == "text" for e in r.events())
                              and made["client"].paused))
        self.assertEqual(r.state(), "waiting_permission")
        r.approvals._waiting = 0
        made["client"].resume()
        def moves():
            return [(e["payload"]["from"], e["payload"]["to"])
                    for e in r.events() if e["kind"] == "state"]
        self.assertTrue(_wait(lambda: _results(r) and ("running", "idle") in moves()))
        self.assertIn(("waiting_permission", "running"), moves())

    def test_a_stop_cancels_an_approval_wait_and_the_hooks_outlast_its_deadline(self):
        from cousin_lib.runner import approve
        from cousin_lib.runner.policy import Policy
        r, _ = self._runner([], policy=Policy(ask=("Bash",), ask_timeout_s=120))
        self.assertIsNone(r._approval_cancelled())
        pre = r.options().hooks["PreToolUse"]
        self.assertEqual({m.timeout for m in pre}, {120 + approve.HOOK_SLACK_S})
        r.begin_stop()
        self.assertEqual(r._approval_cancelled(), "the runner is stopping")

    def test_an_interrupt_ends_an_approval_wait_as_a_deny(self):
        """The runner's own interrupt flag ends the wait: whether the CLI
        also cancels the hook on an interrupt is not counted on."""
        from cousin_lib import decisions
        from cousin_lib.runner.policy import Policy
        r, _ = self._runner([], policy=Policy(ask=("Bash",), ask_timeout_s=60))
        r.approvals.poll_s = 0.05
        r._interrupt_requested = True
        decision, reason = asyncio.run(r.approvals.decide(
            {"tool_name": "Bash", "tool_input": {"command": "ls"}, "tool_use_id": "t"},
            rule="Bash", reason="policy.toml: ask lists Bash", timeout_s=60, standing_days=30))
        self.assertEqual(decision, "deny")
        self.assertIn("the turn was interrupted", reason)
        [row] = decisions.list_decisions(root=r.root)
        self.assertEqual((row["status"], row["closed_reason"], row["cousin"]),
                         ("withdrawn", "the turn was interrupted", r.home.name))
        self.assertEqual(r.approvals.pending(), 0)

    def test_a_turn_that_times_out_while_waiting_permission_fails_and_recovers(self):
        r, _ = self._runner([[init_msg(), "HANG", result()]], idle_timeout_s=1.0)
        r.start()
        receipt = r.enqueue(self._op("x"))
        self.assertTrue(self._reached_init(r))
        self._ask_permission(r)
        self.assertTrue(_wait(lambda: any("no message for 1.0s" in e for e in _errors(r))))
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        self.assertEqual(r.inbox.get(receipt.inbox_id)["outcome"], "failed")
        moves = [(e["payload"]["from"], e["payload"]["to"]) for e in r.events() if e["kind"] == "state"]
        self.assertIn(("waiting_permission", "errored"), moves)

    def test_a_turn_waiting_permission_can_be_interrupted(self):
        r, made = self._runner([[init_msg(), "WAIT_FOR_INTERRUPT"]])
        r.start()
        r.enqueue(self._op("slow"))
        self.assertTrue(self._reached_init(r))
        self._ask_permission(r)
        self.assertTrue(r.interrupt())
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        self.assertEqual(made["client"].interrupts, 1)
        self.assertTrue(_results(r)[-1]["interrupted"])

    def test_a_stale_interrupt_does_not_kill_the_next_turn(self):
        r, made = self._runner([[init_msg(), result()],
                                [assistant(text="slow"), assistant(text="more"), result()]],
                               delay=0.15)
        r.start()
        r.enqueue(self._op("one"))
        self.assertTrue(_wait(lambda: any(e["kind"] == "result" for e in r.events())))
        stale = r._turn_seq
        b = r.enqueue(self._op("two"))
        self.assertTrue(_wait(lambda: r._turn_seq == stale + 1 and r.state() == "running"))
        # what a late interrupt() queued during turn 1 does when it finally runs
        asyncio.run_coroutine_threadsafe(r._interrupt_turn(stale), r._loop).result(timeout=2)
        self.assertTrue(_wait(lambda: len(_results(r)) == 2))
        self.assertEqual(made["client"].interrupts, 0)
        last = _results(r)[-1]
        self.assertEqual(last["inbox_ids"], [b.inbox_id])
        self.assertFalse(last["interrupted"])
        self.assertTrue(any(e["kind"] == "system"
                            and e["payload"].get("subtype") == "interrupt_dropped"
                            for e in r.events()))

    def _hold_after_result(self, r):
        """Hold the turn in its first _after_turn: the result is read and
        recorded, the turn not yet ended. Returns (held, release)."""
        held, release = threading.Event(), threading.Event()
        real = r._after_turn

        async def spy(msg):
            if not held.is_set():
                held.set()
                await asyncio.to_thread(release.wait, 10)
            return await real(msg)
        r._after_turn = spy
        self.addCleanup(release.set)    # runs before the runner's stop
        return held, release

    def _dropped(self, r):
        return any(e["kind"] == "system" and e["payload"].get("subtype") == "interrupt_dropped"
                   for e in r.events())

    def test_an_interrupt_after_the_result_never_reaches_the_cli(self):
        # the result is read, nothing is carried: the turn is still
        # `running` but the CLI is between turns, so the interrupt is dropped
        r, made = self._runner([[init_msg(), assistant(text="one"), result()]])
        held, release = self._hold_after_result(r)
        r.start()
        r.enqueue(self._op("first"))
        self.assertTrue(held.wait(5))
        self.assertEqual(r.state(), "running")
        went = asyncio.run_coroutine_threadsafe(r._interrupt_turn(r._turn_seq),
                                                r._loop).result(timeout=2)
        self.assertFalse(went)
        self.assertEqual(made["client"].interrupts, 0)
        self.assertTrue(self._dropped(r))
        release.set()
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        self.assertFalse(_results(r)[0]["interrupted"])

    def test_an_interrupt_right_after_the_result_reaches_a_carried_row(self):
        # the second row was written while turn 1 was finishing, and its
        # echo had not come when the result did: it is carried from the
        # result on, so an interrupt in the after-result work goes to the
        # CLI, on the writer behind that row, as one during the carried
        # read does (test_carried_read)
        r, made = self._runner([[init_msg(), assistant(text="one"), "PAUSE", result()],
                                [assistant(text="two"), result()]])
        held, release = self._hold_after_result(r)
        r.start()
        r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        b = r.enqueue(self._op("second"))
        self.assertTrue(_wait(lambda: len(made["client"].queries) == 2))
        made["client"].resume()
        self.assertTrue(held.wait(5))
        self.assertEqual(len(_results(r)), 1)
        went = asyncio.run_coroutine_threadsafe(r._interrupt_turn(r._turn_seq),
                                                r._loop).result(timeout=2)
        self.assertTrue(went)
        self.assertEqual(made["client"].interrupts, 1)
        self.assertFalse(self._dropped(r))
        release.set()
        self.assertTrue(_wait(lambda: len(_results(r)) == 2))
        self.assertEqual(_results(r)[1]["inbox_ids"], [b.inbox_id])

    # -- failures ------------------------------------------------------------------
    def test_a_client_exception_goes_to_errored_then_back_to_idle_and_fails_the_row(self):
        class Boom(ScriptedClient):
            async def receive_response(self):
                raise RuntimeError("transport died")
                yield  # pragma: no cover
        r = SdkRunner(self.home, client_factory=lambda o: Boom(o, []))
        self.addCleanup(r.stop)
        r.start()
        receipt = r.enqueue(self._op("x"))
        self.assertTrue(_wait(lambda: any(e["kind"] == "error" for e in r.events())))
        states = [e["payload"]["to"] for e in r.events() if e["kind"] == "state"]
        self.assertIn("errored", states)
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        self.assertEqual(r.inbox.get(receipt.inbox_id)["outcome"], "failed")
        self.assertTrue(_wait(lambda: _results(r)))
        self.assertIn("usage", _results(r)[0])
        self.assertIsNone(_results(r)[0]["usage"])

    def test_an_is_error_result_closes_its_rows_failed_and_the_next_row_runs(self):
        # the CLI answers the turn with an error result (no exception,
        # no auth or rate-limit signal): _close fails the rows that result
        # closes, the result event names them, and the runner goes on
        r, _ = self._runner([[init_msg(), assistant(text="boom"), result(is_error=True)],
                             [init_msg(), assistant(text="ok"), result()]])
        r.start()
        a = r.enqueue(self._op("fails"))
        self.assertTrue(_wait(lambda: r.inbox.get(a.inbox_id)["state"] == "done"))
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "failed")
        first = _results(r)[0]
        self.assertEqual(first["inbox_ids"], [a.inbox_id])
        self.assertIs(first["is_error"], True)
        self.assertIs(first["interrupted"], False)
        self.assertNotIn("requeued", first)
        b = r.enqueue(self._op("works"))
        self.assertTrue(_wait(lambda: r.inbox.get(b.inbox_id)["state"] == "done"))
        self.assertEqual(r.inbox.get(b.inbox_id)["outcome"], "delivered")
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "failed")

    def test_query_is_sent_as_an_async_iterable_not_a_dict(self):
        seen = []

        class Recording(ScriptedClient):
            async def query(self, prompt, session_id="default"):
                seen.append((type(prompt).__name__, hasattr(prompt, "__aiter__")))
                await super().query(prompt, session_id)
        r = SdkRunner(self.home, client_factory=lambda o: Recording(
            o, [[init_msg(), assistant(text="ok"), result()]]))
        self.addCleanup(r.stop)
        r.start()
        r.enqueue(self._op("hello"))
        self.assertTrue(_wait(lambda: any(e["kind"] == "result" for e in r.events())))
        self.assertTrue(seen)
        for name, aiter in seen:
            self.assertNotEqual(name, "dict", "a bare dict breaks the real client")
            self.assertTrue(aiter, "query() takes a str or an async iterable")

    def test_a_hung_stream_times_out_and_fails_the_row(self):
        # "HANG": silent until interrupted, as a real CLI is (the drain's
        # interrupt), which then ends the turn with a result
        r, _ = self._runner([[init_msg(), "HANG", result()]], idle_timeout_s=1.0)
        r.start()
        receipt = r.enqueue(self._op("x"))
        self.assertTrue(_wait(lambda: any("no message for 1.0s" in e for e in _errors(r))))
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        self.assertEqual(r.inbox.get(receipt.inbox_id)["outcome"], "failed")

    def test_the_idle_timeout_bounds_the_gap_not_the_whole_turn(self):
        r, _ = self._runner([[init_msg(), assistant(text="a"), assistant(text="b"),
                              assistant(text="c"), assistant(text="d"), result()]],
                            delay=0.3, idle_timeout_s=1.0)
        r.start()
        a = r.enqueue(self._op("x"))
        # the result is appended, then the row closes: wait for both
        self.assertTrue(_wait(lambda: _results(r) and r.inbox.get(a.inbox_id)["state"] == "done"))
        self.assertEqual(_errors(r), [])
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "delivered")

    def test_an_optional_whole_turn_ceiling_ends_a_turn_that_keeps_talking(self):
        r, _ = self._runner([[init_msg()] + [assistant(text=str(i)) for i in range(40)]
                             + [result()]], delay=0.1, idle_timeout_s=5.0, turn_timeout_s=1.0)
        r.start()
        a = r.enqueue(self._op("x"))
        self.assertTrue(_wait(lambda: any("turn exceeded 1.0s" in e for e in _errors(r))))
        self.assertTrue(_wait(lambda: r.inbox.get(a.inbox_id)["state"] == "done"))
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "failed")

    def test_a_stream_that_ends_without_a_result_fails_the_turn(self):
        r, made = self._runner([[init_msg(), assistant(text="partial"), "END"]])
        r.start()
        receipt = r.enqueue(self._op("x"))
        self.assertTrue(_wait(lambda: any("without a result" in e for e in _errors(r))))
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        self.assertIn("errored", [e["payload"]["to"] for e in r.events() if e["kind"] == "state"])
        self.assertEqual(r.inbox.get(receipt.inbox_id)["outcome"], "failed")
        res = _results(r)
        self.assertEqual(len(res), 1)
        self.assertTrue(res[0]["is_error"])

    def test_a_timed_out_turn_is_drained_so_the_next_turn_is_in_sync(self):
        r, made = self._runner([
            [init_msg(), assistant(tool="Bash"), "HANG", result(num_turns=1, cost=0.01)],
            [assistant(text="second"), result(num_turns=7, cost=0.07)]], idle_timeout_s=1.0)
        r.tool_idle_timeout_s = 1.0     # the Bash call stays open: its bound times out
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: any("no message for" in e for e in _errors(r))))
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        b = r.enqueue(self._op("second"))
        # the result is appended, then the row closes: wait for both
        self.assertTrue(_wait(lambda: len(_results(r)) == 2
                              and r.inbox.get(b.inbox_id)["state"] == "done"))
        second = _results(r)[1]
        self.assertEqual(second["inbox_ids"], [b.inbox_id])
        self.assertEqual((second["is_error"], second["num_turns"], second["total_cost_usd"]),
                         (False, 7, 0.07))
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "failed")
        self.assertEqual(r.inbox.get(b.inbox_id)["outcome"], "delivered")
        self.assertEqual(len(made["clients"]), 1, "a drained stream needs no reconnect")
        self.assertEqual(made["clients"][0].interrupts, 1)

    def test_the_drained_result_is_recorded_so_its_cost_is_not_lost(self):
        r, _ = self._runner([[init_msg(), "HANG", result(num_turns=4, cost=0.04)]],
                            idle_timeout_s=1.0)
        r.start()
        r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: _results(r, drained=True)))
        drained = _results(r, drained=True)[0]
        self.assertEqual((drained["inbox_ids"], drained["num_turns"], drained["total_cost_usd"]),
                         ([], 4, 0.04))

    def test_the_drained_results_usage_is_recorded_too(self):
        usage = {"input_tokens": 5, "output_tokens": 1,
                 "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
        r, _ = self._runner([[init_msg(), "HANG", result(num_turns=4, cost=0.04, usage=usage)]],
                            idle_timeout_s=1.0)
        r.start()
        r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: _results(r, drained=True)))
        self.assertEqual(_results(r, drained=True)[0]["usage"], usage)

    def test_a_failed_drain_reconnects_and_resumes(self):
        clients = []

        def factory(options):
            if not clients:
                scripts = [[init_msg(session="s-orig"), "HANG", "HANG"]]
            else:
                scripts = [[init_msg(session="s-orig"), assistant(text="back"),
                            result(num_turns=3, session="s-orig")]]
            clients.append(ScriptedClient(options, scripts))
            return clients[-1]
        r = SdkRunner(self.home, client_factory=factory, idle_timeout_s=1.0,
                      drain_timeout_s=1.0)
        self.addCleanup(r.stop)
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: any(e.startswith("reconnected:") for e in _errors(r))))
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        self.assertEqual(len(clients), 2)
        self.assertIsNone(asked_resume(clients[0].options))
        # the login lane (the init said "none"): the CLI's own --resume
        self.assertEqual(clients[1].options.extra_args["resume"], "s-orig")
        self.assertFalse(clients[0].connected)
        reconnect = next(e for e in r.events() if e["kind"] == "error"
                         and e["payload"]["error"].startswith("reconnected:"))
        self.assertEqual(reconnect["payload"]["resumed"], "s-orig")
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "failed")
        b = r.enqueue(self._op("again"))
        # the result is appended, then the row closes: wait for both
        self.assertTrue(_wait(lambda: len(_results(r)) == 2
                              and r.inbox.get(b.inbox_id)["state"] == "done"))
        second = _results(r)[1]
        self.assertEqual((second["inbox_ids"], second["is_error"], second["num_turns"]),
                         ([b.inbox_id], False, 3))
        self.assertEqual(r.inbox.get(b.inbox_id)["outcome"], "delivered")

    def test_a_row_whose_query_wrote_nothing_is_requeued_not_failed(self):
        clients = []

        class DeadTransport(ScriptedClient):
            async def connect(self, prompt=None):
                self.connected = False   # "connected", but the transport is gone

        def factory(options):
            cls = DeadTransport if not clients else ScriptedClient
            clients.append(cls(options, [[init_msg(), assistant(text="ok"), result()]]))
            return clients[-1]
        r = SdkRunner(self.home, client_factory=factory, drain_timeout_s=1.0)
        self.addCleanup(r.stop)
        r.start()
        a = r.enqueue(self._op("x"))
        self.assertTrue(_wait(lambda: r.inbox.get(a.inbox_id)["state"] == "done"))
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "delivered")
        self.assertEqual(len(clients), 2)
        failed = [x for x in _results(r) if x["is_error"]]
        self.assertEqual([(x["inbox_ids"], x["requeued"]) for x in failed], [([], [a.inbox_id])])

    def test_consecutive_failed_turns_back_off_exponentially_and_a_success_resets(self):
        r, _ = self._runner([[result(is_error=True)] for _ in range(5)]
                            + [[assistant(text="fine"), result()]])
        r.backoff_base_s, r.backoff_cap_s = 0.1, 0.3
        for i in range(5):   # loop rows: never folded, so one turn each
            r.enqueue(Item("loop:heartbeat", "loop", "fails %d" % i, sender=""))
        r.start()
        # Deadlines, not delays: five turns and their backoffs take well
        # under a second here; a starved host can take past a flat 8 s.
        self.assertTrue(_wait(lambda: len(_results(r)) == 5, timeout=60))
        ok = r.enqueue(self._op("works"))
        self.assertTrue(_wait(lambda: r.inbox.get(ok.inbox_id)["state"] == "done", timeout=60))
        backoffs = [e["payload"]["seconds"] for e in r.events()
                    if e["kind"] == "system" and e["payload"].get("subtype") == "backoff"]
        self.assertEqual(backoffs, [0.1, 0.2, 0.3])
        self.assertEqual(r.inbox.get(ok.inbox_id)["outcome"], "delivered")
        self.assertTrue(_wait(lambda: r._failures == 0, timeout=60))
        self.assertEqual(r._failures, 0)

    def test_a_connect_failure_at_start_ends_the_worker(self):
        class NoConnect(ScriptedClient):
            async def connect(self, prompt=None):
                raise RuntimeError("no cli")
        r = SdkRunner(self.home, client_factory=lambda o: NoConnect(o, []))
        self.addCleanup(r.stop)
        r.start()
        self.assertTrue(_wait(lambda: not r.worker_alive()))
        self.assertEqual(r.state(), "errored")
        self.assertTrue(any("no cli" in e for e in _errors(r)))
        self.assertIn("no cli", r.fatal)

    def test_a_failed_reconnect_ends_the_worker_and_leaves_the_queue_alone(self):
        clients = []

        def factory(options):
            if clients:
                raise RuntimeError("cli gone for good")
            clients.append(ScriptedClient(options, [[init_msg(), "HANG", "HANG"]]))
            return clients[-1]
        r = SdkRunner(self.home, client_factory=factory, idle_timeout_s=1.0,
                      drain_timeout_s=1.0)
        self.addCleanup(r.stop)
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        b = r.enqueue(Item("loop:heartbeat", "loop", "waiting", sender=""))   # never folded
        self.assertTrue(_wait(lambda: not r.worker_alive()))
        self.assertTrue(any(e.startswith("reconnect failed:") for e in _errors(r)))
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "failed")
        self.assertEqual(r.inbox.get(b.inbox_id)["state"], "queued")
        self.assertEqual(r.state(), "errored")

    def test_a_busy_store_is_waited_out_idle_and_never_errored(self):
        # a disk saturated by another writer held the inbox past its busy
        # timeout: each claim failed, and the runner showed errored every 30 s
        import sqlite3
        r, _ = self._runner([[init_msg(), result()]])
        real, fails = r.inbox.claim, [sqlite3.OperationalError("database is locked")] * 2

        def claim(**kw):
            if fails:
                raise fails.pop()
            return real(**kw)
        r.inbox.claim = claim
        rec = r.inbox.put(self._op("while the disk is busy"))
        r.start()
        self.assertTrue(_wait(lambda: r.inbox.get(rec)["state"] == "done"))
        states = [e["payload"]["to"] for e in r.events() if e["kind"] == "state"]
        self.assertNotIn("errored", states)
        busy = [e["payload"] for e in r.events() if e["kind"] == "system"
                and e["payload"].get("subtype") == "store_busy"]
        self.assertEqual([b["ongoing"] for b in busy], [True, False])
        self.assertIn("database is locked", busy[0]["error"])
        self.assertEqual(_errors(r), [])

    def _short_pause(self):
        from unittest import mock
        from cousin_lib.runner import base
        pause = mock.patch.object(base, "LOOK_PAUSE_S", 0.1)
        pause.start()
        self.addCleanup(pause.stop)

    def _held(self, r):
        """Another process's write on the inbox, held until the returned
        function is called."""
        import sqlite3
        writer = sqlite3.connect(r.inbox.path, isolation_level=None, check_same_thread=False)
        self.addCleanup(writer.close)
        writer.execute("BEGIN IMMEDIATE")
        return lambda: writer.execute("ROLLBACK")

    def _store_busy(self, r):
        return [e["payload"]["ongoing"] for e in r.events() if e["kind"] == "system"
                and e["payload"].get("subtype") == "store_busy"]

    def test_messages_keep_coming_while_a_row_waits_on_a_held_store(self):
        # the look waited sqlite's 30 s before each message was handed over
        said = [m for i in range(40) for m in (("SLOW", 0.1), assistant(text="m%02d" % i))]
        r, made = self._runner([[init_msg(), "PAUSE", *said, "PAUSE", result()]])
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        release = self._held(r)
        real, look = r.inbox.claim, []
        r.inbox.claim = lambda **kw: real(**kw) if look or kw.get("limit") != 10 else []
        # the row is there before the hold, seen by the first look after it
        release()
        b = r.enqueue(self._op("second"))
        release = self._held(r)
        look.append(1)
        started = time.monotonic()
        made["client"].resume()
        self.assertTrue(_wait(lambda: sum(e["kind"] == "text" for e in r.events()) == 40, 25))
        self.assertLess(time.monotonic() - started, 15.0)      # 4 s of messages, a third held back
        self.assertEqual(self._store_busy(r), [True])
        release()
        self.assertTrue(_wait(lambda: len(made["client"].queries) == 2))
        made["client"].resume()
        self.assertTrue(_wait(lambda: r.state() == "idle" and _results(r)))
        for i in (a, b):
            self.assertEqual(r.inbox.get(i.inbox_id)["outcome"], "delivered")
        self.assertEqual((_errors(r), self._store_busy(r)), ([], [True, False]))

    def test_a_result_on_a_held_store_closes_its_row_when_the_store_is_free(self):
        # the answer was out, and the row closed failed "database is locked"
        r, made = self._runner([[init_msg(), "PAUSE", assistant(text="answer"), result()],
                                [assistant(text="two"), result()]])
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        release = self._held(r)
        made["client"].resume()
        self.assertTrue(_wait(lambda: _results(r) and r.state() == "idle"))
        self.assertEqual(r.inbox.get(a.inbox_id)["state"], "claimed")
        release()
        self.assertTrue(_wait(lambda: r.inbox.get(a.inbox_id)["state"] == "done"))
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "delivered")
        b = r.enqueue(self._op("second"))
        self.assertTrue(_wait(lambda: r.inbox.get(b.inbox_id)["outcome"] == "delivered"))
        self.assertEqual([x["inbox_ids"] for x in _results(r)], [[a.inbox_id], [b.inbox_id]])
        self.assertEqual(_errors(r), [])

    def test_an_interrupt_on_a_held_store_is_taken_when_it_is_free(self):
        self._short_pause()
        r, made = self._runner([[init_msg(), "WAIT_FOR_INTERRUPT"]])
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: r.state() == "running" and made.get("client")))
        real, look = r.inbox.open_rows, []
        r.inbox.open_rows = lambda source: real(source) if look else []
        stop = r.enqueue(Item("system", "interrupt", "stop", sender=""))
        release = self._held(r)
        look.append(1)
        self.assertTrue(_wait(lambda: self._store_busy(r) == [True]))
        self.assertEqual(r.state(), "running")
        release()
        self.assertTrue(_wait(lambda: r.state() == "idle" and _results(r)))
        self.assertTrue(_results(r)[0]["interrupted"])
        self.assertTrue(_wait(lambda: r.inbox.get(stop.inbox_id)["outcome"] == "delivered"))
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "delivered")
        self.assertEqual((_errors(r), self._store_busy(r)), ([], [True, False]))

    def test_a_store_busy_at_the_fold_leaves_the_live_turn_alone(self):
        # the claim of a live turn's fold met "database is locked": the turn
        # failed, its messages were closed failed and its tool call was cut
        import sqlite3
        r, made = self._runner([[init_msg(), "PAUSE", assistant(text="answer"), result()]])
        self._short_pause()
        real, fails, hits = r.inbox.claim, [], []

        def claim(**kw):
            if fails and kw.get("limit") == 10:      # the fold's look
                hits.append(1)
                fails.pop()
                raise sqlite3.OperationalError("database is locked")
            return real(**kw)
        r.inbox.claim = claim
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        fails += [1, 1]
        b = r.enqueue(self._op("second"))
        self.assertTrue(_wait(lambda: len(made["client"].queries) == 2))
        self.assertEqual(len(hits), 2)
        made["client"].resume()
        self.assertTrue(_wait(lambda: r.state() == "idle" and _results(r)))
        for i in (a, b):
            self.assertEqual(r.inbox.get(i.inbox_id)["outcome"], "delivered")
        self.assertEqual(_errors(r), [])
        busy = [e["payload"]["ongoing"] for e in r.events() if e["kind"] == "system"
                and e["payload"].get("subtype") == "store_busy"]
        self.assertEqual(busy, [True, False])

    def test_a_store_busy_at_the_interrupt_look_leaves_the_live_turn_alone(self):
        import sqlite3
        r, made = self._runner([[init_msg(), "PAUSE", assistant(text="answer"), result()]])
        self._short_pause()
        real, fails = r.inbox.open_rows, []

        def open_rows(source):
            if fails and source == "interrupt":
                fails.pop()
                raise sqlite3.OperationalError("database is locked")
            return real(source)
        r.inbox.open_rows = open_rows
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        fails += [1, 1]
        self.assertTrue(_wait(lambda: not fails))
        made["client"].resume()
        self.assertTrue(_wait(lambda: r.state() == "idle" and _results(r)))
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "delivered")
        self.assertEqual(_errors(r), [])

    def test_a_message_that_came_while_a_fold_waited_is_not_silence(self):
        # a fold stuck on a busy store past the idle timeout: the stream had
        # spoken meanwhile, and the turn failed "no message for 600.0s"
        r, made = self._runner([[init_msg(), "PAUSE", assistant(text="answer"), result()]],
                               idle_timeout_s=1.0)
        real, slow = r.inbox.claim, []

        def claim(**kw):
            if slow and kw.get("limit") == 10:       # the fold's look
                slow.pop()
                made["client"].resume()
                time.sleep(1.5)
            return real(**kw)
        r.inbox.claim = claim
        r.start()
        a = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        slow.append(1)
        self.assertTrue(_wait(lambda: r.state() == "idle" and _results(r)))
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "delivered")
        self.assertEqual(_errors(r), [])

    def test_a_row_that_waits_for_the_next_turn_costs_the_live_turn_no_write(self):
        # each poll claimed the waiting row and handed it back: two commits,
        # five times a second, for as long as the turn ran
        r, made = self._runner([[init_msg(), "PAUSE", result()], [result()]])
        r.start()
        r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        rec = r.enqueue(Item("loop:heartbeat", "loop", "waiting", sender=""))
        requeues, real = [], r.inbox.requeue
        r.inbox.requeue = lambda i: (requeues.append(i), real(i))[1]
        seen = [r.inbox.get(rec.inbox_id)["claimed_at"] for _ in range(60) if not time.sleep(0.02)]
        self.assertEqual(set(seen), {None})
        self.assertEqual(requeues, [])
        made["client"].resume()
        self.assertTrue(_wait(lambda: r.inbox.get(rec.inbox_id)["state"] == "done"))

    def test_a_run_of_thinking_ticks_is_one_event_until_something_else_comes(self):
        tick = [SystemMessage(subtype="thinking_tokens", data={}) for _ in range(20)]
        r, _ = self._runner([[init_msg(), *tick, assistant(text="answer"), *tick, result()]])
        r.start()
        r.enqueue(self._op("think"))
        self.assertTrue(_wait(lambda: r.state() == "idle" and _results(r)))
        kinds = [e["payload"].get("subtype") or e["kind"] for e in r.events()
                 if e["kind"] in ("text", "system")]
        self.assertEqual([k for k in kinds if k in ("thinking_tokens", "text")],
                         ["thinking_tokens", "text", "thinking_tokens"])

    def test_a_long_run_of_thinking_still_ticks(self):
        from unittest import mock
        from cousin_lib.runner import sdk as sdk_module
        tick = SystemMessage(subtype="thinking_tokens", data={})
        with mock.patch.object(sdk_module, "THINKING_TICK_S", 0.2):
            r, _ = self._runner([[init_msg(), tick, tick, ("SLOW", 0.4), tick, result()]])
            r.start()
            r.enqueue(self._op("think"))
            self.assertTrue(_wait(lambda: r.state() == "idle" and _results(r)))
        ticks = [e for e in r.events() if e["payload"].get("subtype") == "thinking_tokens"]
        self.assertEqual(len(ticks), 2)

    # -- a stop claims nothing new --------------------------------------------
    def test_a_runner_asked_to_stop_claims_no_queued_row(self):
        r, _ = self._runner([])
        r.start()
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        r.begin_stop()                         # the SIGTERM arrived; stop() not yet run
        rec = r.enqueue(self._op("queued at the stop"))
        time.sleep(0.5)
        self.assertEqual(r.inbox.get(rec.inbox_id)["state"], "queued")
        r.stop(timeout=5)
        self.assertEqual(r.inbox.get(rec.inbox_id)["state"], "queued")

    def test_a_stopping_runner_folds_nothing_into_its_live_turn(self):
        r, made = self._runner([[init_msg(), "HANG", result()]])
        r.start()
        r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        r.begin_stop()
        rec = r.enqueue(self._op("would fold"))
        time.sleep(0.5)
        self.assertEqual(r.inbox.get(rec.inbox_id)["state"], "queued")
        self.assertEqual(len(made["client"].queries), 1)
        r.stop(timeout=5)
        self.assertEqual(r.inbox.get(rec.inbox_id)["state"], "queued")

    def test_a_claim_that_races_the_stop_goes_back(self):
        r, _ = self._runner([])
        rec = r.inbox.put(self._op("raced"))
        real = r.inbox.claim

        def claim(**kw):
            rows = real(**kw)
            r.begin_stop()                     # the stop lands while the claim runs
            return rows
        r.inbox.claim = claim
        self.assertEqual(r._claim(1), [])
        self.assertEqual(r.inbox.get(rec)["state"], "queued")

    def test_no_new_client_is_started_after_stop(self):
        r, made = self._runner([[init_msg(), "HANG", "HANG", "HANG"]],
                               idle_timeout_s=1.0, drain_timeout_s=1.0)
        r.start()
        r.enqueue(self._op("x"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        t = time.monotonic()
        r.stop(timeout=5)
        self.assertLess(time.monotonic() - t, 4.0)
        r._thread.join(5)
        self.assertFalse(r._thread.is_alive())
        self.assertEqual(len(made["clients"]), 1)

    def test_a_failure_while_closing_rows_still_resyncs_the_stream(self):
        r, made = self._runner([[init_msg(), "HANG", result(num_turns=1)],
                                [assistant(text="next"), result(num_turns=2)]],
                               idle_timeout_s=1.0)
        real_done = r.inbox.done
        calls = {"n": 0}

        def flaky_done(inbox_id, outcome, detail=""):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("disk full")
            return real_done(inbox_id, outcome, detail)
        r.inbox.done = flaky_done
        r.start()
        r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: any(e["kind"] == "system"
                                          and e["payload"].get("subtype") == "drained"
                                          for e in r.events())))
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        b = r.enqueue(self._op("second"))
        self.assertTrue(_wait(lambda: r.inbox.get(b.inbox_id)["state"] == "done"))
        self.assertEqual(r.inbox.get(b.inbox_id)["outcome"], "delivered")
        self.assertEqual([x["num_turns"] for x in _results(r) if not x["is_error"]], [2])

    # -- the doorbell ------------------------------------------------------------
    def test_a_wake_socket_that_cannot_bind_falls_back_to_polling(self):
        run = self.home / "run"
        os.rmdir(run)
        run.write_text("not a directory")
        r, _ = self._runner([[init_msg(), assistant(text="ok"), result()]])
        r.start()
        a = r.enqueue(self._op("x"))
        self.assertTrue(_wait(lambda: r.inbox.get(a.inbox_id)["state"] == "done"))
        self.assertTrue(any(str(wake.socket_path(self.home)) in e for e in _errors(r)))
        self.assertTrue(r.worker_alive())

    # -- the event floor -----------------------------------------------------------
    def test_every_message_leaves_at_least_one_event(self):
        thinking = AssistantMessage(content=[ThinkingBlock(thinking="hmm", signature="s")],
                                    model="m")
        tool_list = UserMessage(content=[ToolResultBlock(
            tool_use_id="tu-1", content=[{"type": "text", "text": "line one"},
                                         {"type": "text", "text": "line two"}])])
        r, _ = self._runner([[init_msg(), thinking, UserMessage(content="a plain string"),
                              tool_list, assistant(text="ok"), result()]])
        r.start()
        r.enqueue(self._op("x"))
        self.assertTrue(_wait(lambda: _results(r)))
        events = list(r.events())
        self.assertTrue(any(e["kind"] == "thinking" and e["payload"]["length"] == 3
                            for e in events))
        self.assertTrue(any(e["kind"] == "user" and e["payload"]["text"] == "a plain string"
                            for e in events))
        tr = next(e["payload"] for e in events if e["kind"] == "tool_result")
        self.assertEqual(tr["text"], "line one\nline two")

    def test_module_imports_without_the_sdk_installed(self):
        import importlib
        import sys
        saved = {k: v for k, v in sys.modules.items() if k.startswith("claude_agent_sdk")}
        for k in saved:
            sys.modules[k] = None
        try:
            import cousin_lib.runner.sdk as m
            importlib.reload(m)
        finally:
            for k, v in saved.items():
                sys.modules[k] = v
            importlib.reload(m)

    # -- Turn ----------------------------------------------------------------
    def test_the_turn_carries_both_threads_of_a_fold(self):
        r, made = self._runner([[init_msg(), assistant(tool="Bash"), assistant(text="x"), result()]],
                               delay=0.15)
        seen = {}
        orig_close = r._close
        def spy_close(*a, **kw):
            seen["threads"] = r.turn.threads
            return orig_close(*a, **kw)
        r._close = spy_close
        r.start()
        r.enqueue(Item("operator:priya", "chat", "first", sender="Priya"))
        self.assertTrue(_wait(lambda: r.state() == "running"))
        r.enqueue(Item("person:sam", "chat", "second", sender="Sam"))
        self.assertTrue(_wait(lambda: any(e["kind"] == "result" for e in r.events())))
        self.assertEqual(set(seen["threads"]), {"operator:priya", "person:sam"})
        self.assertTrue(_wait(lambda: r.state() == "idle"))
        self.assertFalse(r.turn.active)


class BackpressureClient(ScriptedClient):
    """The bundled CLI once its stdout is full (measured on SDK
    0.2.159): while more than `cap` messages sit unread (the SDK's
    100-message buffer, then the pipe), the CLI stops reading stdin, so a
    write (a query, or a control request such as interrupt) does not
    return until the reader drains below `cap`. A reader that waits on
    that write never drains it. `give_up_s` bounds the wait so a test of
    the old code fails on its own timeout instead of hanging. `writes`
    is the order writes reached the CLI."""

    def __init__(self, options, scripts, cap=100, give_up_s=15.0, **kw):
        super().__init__(options, scripts, **kw)
        self.cap, self.give_up_s = cap, give_up_s
        self.writes = []
        self.blocked = 0          # writes that had to wait for the reader

    async def _stdin_intake(self):
        deadline = time.monotonic() + self.give_up_s
        if len(self.stream) > self.cap:
            self.blocked += 1
        while len(self.stream) > self.cap and not self.ended and time.monotonic() < deadline:
            await asyncio.sleep(0.01)

    async def query(self, prompt, session_id="default"):
        if not isinstance(prompt, str):
            taken = [m async for m in prompt]      # the message leaves the runner now

            async def again():
                for m in taken:
                    yield m
            prompt = again()
        await self._stdin_intake()
        await super().query(prompt, session_id)
        self.writes.append("query")

    async def interrupt(self):
        await self._stdin_intake()
        await super().interrupt()
        self.writes.append("interrupt")


def _long_turn(n=150):
    """A turn that streams `n` messages after a PAUSE: a fold made during
    the PAUSE meets a full stdout."""
    return [init_msg(), assistant(tool="Bash"), "PAUSE"] + \
        [assistant(text="line %d" % i) for i in range(n)] + [result()]


class TestFoldWriteNeverBlocksTheReader(HermeticCase):
    """The fold's write must never be awaited on the
    path that reads the CLI's output, or a full stdout deadlocks the turn
    (stalls of 18 to 39 minutes)."""

    def setUp(self):
        super().setUp()
        self.home = temp_home(self)

    def _runner(self, scripts):
        made = {}

        def factory(options):
            made["client"] = BackpressureClient(options, scripts)
            return made["client"]
        r = SdkRunner(self.home, client_factory=factory)
        self.addCleanup(r.stop)
        return r, made

    def test_a_fold_into_a_full_stdout_keeps_the_reader_reading(self):
        r, made = self._runner([_long_turn()])
        r.start()
        a = r.enqueue(Item("operator:priya", "chat", "first", sender="Priya"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        b = r.enqueue(Item("peer:testa", "chat", "STOP", sender="Testa"))
        self.assertTrue(_wait(lambda: r.inbox.get(b.inbox_id)["state"] == "claimed"))
        self.assertTrue(_wait(lambda: made["client"].blocked == 1))
        made["client"].resume()
        # the reader drains the stdout, the write goes through, its echo is read
        self.assertTrue(_wait(lambda: _results(r)),
                        "the turn stalled: the fold's write blocked the reader")
        res = _results(r)
        self.assertEqual(len(res), 1)
        self.assertEqual(sorted(res[0]["inbox_ids"]), sorted([a.inbox_id, b.inbox_id]))
        self.assertTrue(_wait(lambda: r.inbox.get(b.inbox_id)["state"] == "done"))
        self.assertEqual(r.inbox.get(b.inbox_id)["outcome"], "delivered")
        self.assertEqual(made["client"].writes, ["query", "query"])

    def test_a_fold_write_that_wrote_nothing_fails_the_turn_and_requeues_the_row(self):
        """As before the writer: a fold whose query() raised before a byte
        was written goes back to the queue, and the turn fails."""
        class Refuses(ScriptedClient):
            refused = False

            async def query(self, prompt, session_id="default"):
                if self.queries and not Refuses.refused:     # the fold, once
                    Refuses.refused = True
                    raise CLIConnectionError("ProcessTransport is not ready for writing")
                await super().query(prompt, session_id)
        made = {}

        def factory(options):
            made.setdefault("clients", []).append(Refuses(options, [
                [init_msg(), assistant(tool="Bash"), "PAUSE", assistant(text="x"), result()]]))
            return made["clients"][-1]
        r = SdkRunner(self.home, client_factory=factory, drain_timeout_s=1.0)
        self.addCleanup(r.stop)
        r.start()
        a = r.enqueue(Item("operator:priya", "chat", "first", sender="Priya"))
        self.assertTrue(_wait(lambda: made.get("clients") and made["clients"][0].paused))
        b = r.enqueue(Item("peer:testa", "chat", "STOP", sender="Testa"))
        # the result is appended, then the rows close: wait for both
        self.assertTrue(_wait(lambda: [x for x in _results(r) if x["is_error"]]
                              and r.inbox.get(a.inbox_id)["state"] == "done"))
        self.assertTrue(any("not ready for writing" in e for e in _errors(r)))
        failed = [x for x in _results(r) if x["is_error"]][0]
        self.assertEqual((failed["inbox_ids"], failed["requeued"]), ([a.inbox_id], [b.inbox_id]))
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "failed")
        made["clients"][0].resume()      # the drain may still be reading it
        # requeued, never failed: a later turn runs it
        self.assertTrue(_wait(lambda: r.inbox.get(b.inbox_id)["state"] == "done"))

    def test_an_interrupt_row_cut_off_mid_write_by_the_turn_end_is_closed(self):
        """The interrupt's control write is still pending
        when the turn ends (its result arrived meanwhile). The row must not
        stay `claimed`: it is closed delivered, "written as the turn ended"."""
        class SlowInterrupt(ScriptedClient):
            async def interrupt(self):
                await asyncio.Event().wait()     # the control reply never comes
        made = {}

        def factory(options):
            made["client"] = SlowInterrupt(options, [
                [init_msg(), assistant(tool="Bash"), "PAUSE", assistant(text="x"), result()]])
            return made["client"]
        r = SdkRunner(self.home, client_factory=factory)
        self.addCleanup(r.stop)
        r.start()
        r.enqueue(Item("operator:priya", "chat", "first", sender="Priya"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        stop = r.enqueue(Item("system", "interrupt", "stop", sender="Priya"))
        self.assertTrue(_wait(lambda: r.inbox.get(stop.inbox_id)["state"] == "claimed"))
        time.sleep(0.3)
        made["client"].resume()
        self.assertTrue(_wait(lambda: _results(r)))
        self.assertTrue(_wait(lambda: r.inbox.get(stop.inbox_id)["state"] == "done"),
                        "the interrupt row was left claimed")
        row = r.inbox.get(stop.inbox_id)
        self.assertEqual(row["outcome"], "delivered")
        self.assertIn("written as the turn ended", row["detail"])

    def test_a_result_before_a_queued_interrupt_was_sent_is_not_interrupted(self):
        """An interrupt row taken while a fold's
        write is blocked waits behind it; a result that comes first was
        not interrupted, whatever was asked."""
        import threading
        gate = threading.Event()

        class GatedFold(ScriptedClient):
            blocking = False

            async def query(self, prompt, session_id="default"):
                if self.queries and not gate.is_set():
                    self.blocking = True
                    while not gate.is_set():
                        await asyncio.sleep(0.01)
                await super().query(prompt, session_id)
        made = {}

        def factory(options):
            made["client"] = GatedFold(options, [
                [init_msg(), assistant(tool="Bash"), "PAUSE", assistant(text="x"), result()]])
            return made["client"]
        r = SdkRunner(self.home, client_factory=factory)
        self.addCleanup(r.stop)
        self.addCleanup(gate.set)
        r.start()
        r.enqueue(Item("operator:priya", "chat", "first", sender="Priya"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        b = r.enqueue(Item("peer:testa", "chat", "STOP", sender="Testa"))
        self.assertTrue(_wait(lambda: made["client"].blocking))
        stop = r.enqueue(Item("system", "interrupt", "stop", sender="Priya"))
        self.assertTrue(_wait(lambda: r.inbox.get(stop.inbox_id)["state"] == "claimed"))
        made["client"].resume()
        self.assertTrue(_wait(lambda: _results(r)))
        self.assertFalse(_results(r)[0]["interrupted"], _results(r)[0])
        self.assertEqual(made["client"].interrupts, 0)
        gate.set()
        self.assertTrue(_wait(lambda: r.inbox.get(b.inbox_id)["state"] == "done"))
        self.assertTrue(_wait(lambda: r.inbox.get(stop.inbox_id)["state"] == "done"))

    def test_every_fold_write_that_wrote_nothing_goes_back_to_the_queue(self):
        """A closed transport refuses every fold of
        one claim without a byte written. Each row goes back exactly once,
        not only the first: a second one (a STOP, say) must not stay
        claimed until the next start."""
        refusals = []

        class Refuses(ScriptedClient):
            async def query(self, prompt, session_id="default"):
                if self.queries and len(refusals) < 2:     # the two folds
                    refusals.append(1)
                    raise CLIConnectionError("ProcessTransport is not ready for writing")
                await super().query(prompt, session_id)
        made = {}

        def factory(options):
            made.setdefault("clients", []).append(Refuses(options, [
                [init_msg(), assistant(tool="Bash"), "PAUSE", assistant(text="x"), result()]]))
            return made["clients"][-1]
        r = SdkRunner(self.home, client_factory=factory, drain_timeout_s=1.0)
        self.addCleanup(r.stop)
        r.start()
        r.enqueue(Item("operator:priya", "chat", "first", sender="Priya"))
        self.assertTrue(_wait(lambda: made.get("clients") and made["clients"][0].paused))
        # straight into the inbox, no doorbell: both land in one fold's claim
        b_id = r.inbox.put(Item("peer:testa", "chat", "one", sender="Testa"))
        c_id = r.inbox.put(Item("peer:testa", "chat", "STOP", sender="Testa"))
        self.assertTrue(_wait(lambda: len(refusals) == 2))
        made["clients"][0].resume()
        self.assertTrue(_wait(lambda: [x for x in _results(r) if x["is_error"]]))
        failed = [x for x in _results(r) if x["is_error"]][0]
        self.assertEqual(sorted(failed["requeued"]), sorted([b_id, c_id]))
        for i in (b_id, c_id):          # requeued, then run by a later turn
            self.assertTrue(_wait(lambda: r.inbox.get(i)["state"] == "done"),
                            "fold %d was left claimed" % i)
            self.assertEqual(r.inbox.get(i)["outcome"], "delivered")

    def test_an_interrupt_row_behind_a_blocked_fold_is_written_after_it(self):
        """One writer, in order: the fold that was taken first reaches the
        CLI first, then the interrupt; the reader never waits on either."""
        r, made = self._runner([_long_turn()])
        r.start()
        a = r.enqueue(Item("operator:priya", "chat", "first", sender="Priya"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        b = r.enqueue(Item("operator:priya", "chat", "second", sender="Priya"))
        self.assertTrue(_wait(lambda: made["client"].blocked == 1))
        stop = r.enqueue(Item("system", "interrupt", "stop", sender="Priya"))
        self.assertTrue(_wait(lambda: r.inbox.get(stop.inbox_id)["state"] == "claimed"))
        made["client"].resume()
        self.assertTrue(_wait(lambda: _results(r)),
                        "the turn stalled: a write blocked the reader")
        self.assertTrue(_wait(lambda: r.inbox.get(stop.inbox_id)["state"] == "done"))
        self.assertEqual(r.inbox.get(stop.inbox_id)["outcome"], "delivered")
        self.assertEqual(made["client"].writes, ["query", "query", "interrupt"])
        res = _results(r)
        self.assertEqual(sorted(res[0]["inbox_ids"]), sorted([a.inbox_id, b.inbox_id]))
        self.assertTrue(res[0]["interrupted"])


class TestTurnWriter(HermeticCase):
    """The writer itself: FIFO, one task, a clean close."""

    def test_writes_run_in_order_and_close_drops_the_rest_with_no_task_left(self):
        from cousin_lib.runner.base import RunnerError
        from cousin_lib.runner.sdk import _Job, _Writer
        order, dropped, reports = [], [], []

        async def go():
            gate = asyncio.Event()
            w = _Writer(reports.append)

            def job(name, wait=False):
                async def fn():
                    order.append(name)
                    if wait:
                        await gate.wait()
                    return name
                return _Job(fn, on_dropped=lambda started: dropped.append((name, started)))
            first = w.submit(job("a"))
            w.submit(job("b", wait=True))       # blocks: c and d wait behind it
            w.submit(job("c")); w.submit(job("d"))
            self.assertEqual(await first.future, "a")
            await asyncio.sleep(0.05)
            self.assertEqual(order, ["a", "b"])
            await w.close()
            self.assertTrue(w._task.done())
            # b was cut off mid-write: said as started, then c and d never begun
            self.assertEqual(dropped, [("b", True), ("c", False), ("d", False)])
            with self.assertRaises(RunnerError):
                w.submit(job("e"))
            others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            self.assertEqual(others, [])
        asyncio.run(go())
        self.assertEqual(reports, [])

    def test_a_raising_handler_is_reported_and_the_writer_goes_on(self):
        from cousin_lib.runner.sdk import _Job, _Writer
        reports, done = [], []

        async def go():
            w = _Writer(reports.append)

            async def one():
                return 1

            def bad(_value):
                raise ValueError("inbox gone")
            w.submit(_Job(one, on_ok=bad))
            last = w.submit(_Job(one, on_ok=done.append))
            await last.future
            await asyncio.sleep(0)
            await w.close()
        asyncio.run(go())
        self.assertEqual(done, [1])
        self.assertEqual(reports, ["writer: ValueError: inbox gone"])


class TestTurnWriterEdges(HermeticCase):
    """The writer's close and its failures."""

    def test_a_raising_on_dropped_does_not_orphan_the_jobs_behind_it(self):
        from cousin_lib.runner.sdk import _Job, _Writer
        dropped, reports = [], []

        async def go():
            w = _Writer(reports.append)
            never = asyncio.Event()

            async def blocks():
                await never.wait()

            def bad(_started):
                raise ValueError("inbox gone")
            w.submit(_Job(blocks, on_dropped=bad))
            w.submit(_Job(blocks, on_dropped=lambda st: dropped.append(("b", st))))
            w.submit(_Job(blocks, on_dropped=lambda st: dropped.append(("c", st))))
            await asyncio.sleep(0.02)
            await w.close()
        asyncio.run(go())
        self.assertEqual(dropped, [("b", False), ("c", False)])
        self.assertEqual(reports, ["writer: ValueError: inbox gone"])

    def test_close_reraises_a_cancellation_of_the_turn_after_dropping_the_jobs(self):
        from cousin_lib.runner.sdk import _Job, _Writer
        dropped = []

        async def go():
            w = _Writer(lambda text: None)
            never = asyncio.Event()

            async def blocks():
                await never.wait()
            w.submit(_Job(blocks, on_dropped=lambda st: dropped.append(st)))
            await asyncio.sleep(0.02)

            async def turn():
                await w.close()
                return "not cancelled"
            t = asyncio.ensure_future(turn())
            await asyncio.sleep(0)       # the turn is inside close()
            t.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t
        asyncio.run(go())
        self.assertEqual(dropped, [True])

    def test_a_job_whose_awaiter_cancelled_its_future_does_not_kill_the_writer(self):
        from cousin_lib.runner.sdk import _Job, _Writer

        async def go():
            w = _Writer(lambda text: None)

            async def slow():
                await asyncio.sleep(0.05)
                return "late"

            async def fine():
                return "ok"
            first = w.submit(_Job(slow))
            first.future.cancel()                # its awaiter gave up
            last = w.submit(_Job(fine))
            self.assertEqual(await asyncio.wait_for(last.future, 2.0), "ok")
            await w.close()
        asyncio.run(go())

    def test_submit_to_a_writer_whose_task_died_is_refused(self):
        from cousin_lib.runner.base import RunnerError
        from cousin_lib.runner.sdk import _Job, _Writer

        async def go():
            w = _Writer(lambda text: None)
            w._task.cancel()                     # died, and nobody closed it
            await asyncio.sleep(0)
            await asyncio.sleep(0)

            async def fine():
                return "ok"
            with self.assertRaises(RunnerError):
                w.submit(_Job(fine))
            await w.close()
        asyncio.run(go())

    def test_a_cancelled_error_from_inside_the_client_fails_the_job_and_the_writer_goes_on(self):
        from cousin_lib.runner.sdk import _Job, _Writer
        errors, done, reports = [], [], []

        async def go():
            w = _Writer(reports.append)

            async def sdk_cancels():
                raise asyncio.CancelledError()     # an anyio scope inside the SDK, say

            async def fine():
                return "ok"
            w.submit(_Job(sdk_cancels, on_error=errors.append))
            last = w.submit(_Job(fine, on_ok=done.append))
            self.assertEqual(await last.future, "ok")
            await w.close()
        asyncio.run(go())
        self.assertEqual([type(e).__name__ for e in errors], ["RunnerError"])
        self.assertEqual(done, ["ok"])
        self.assertTrue(any("cancelled inside the client" in r for r in reports), reports)


def _broken_render(real):
    """envelope.render_message that raises for a body "broken", as a broken
    attachment does."""
    def render(item, **kw):
        if item.body == "broken":
            raise ValueError("attachment unreadable")
        return real(item, **kw)
    return render


class TestUnrenderableRow(HermeticCase):
    """A row that cannot be rendered is not transient. It is
    closed FAILED with the reason, never requeued, never left claimed."""

    def setUp(self):
        super().setUp()
        self.home = temp_home(self)
        from unittest import mock
        from cousin_lib.runner import envelope
        patch = mock.patch.object(envelope, "render_message",
                                  _broken_render(envelope.render_message))
        patch.start(); self.addCleanup(patch.stop)

    def test_a_first_row_that_cannot_be_rendered_is_failed_and_the_runner_goes_on(self):
        made = {}

        def factory(options):
            made["client"] = ScriptedClient(options, [])
            return made["client"]
        r = SdkRunner(self.home, client_factory=factory)
        self.addCleanup(r.stop)
        r.start()
        bad = r.enqueue(Item("operator:priya", "chat", "broken", sender="Priya"))
        self.assertTrue(_wait(lambda: r.inbox.get(bad.inbox_id)["state"] == "done"),
                        "the unrenderable first row was left claimed")
        row = r.inbox.get(bad.inbox_id)
        self.assertEqual(row["outcome"], "failed")
        self.assertEqual(row["detail"], "could not be rendered: ValueError: attachment unreadable")
        self.assertEqual(made["client"].queries, [])       # nothing reached the CLI
        good = r.enqueue(Item("operator:priya", "chat", "fine", sender="Priya"))
        self.assertTrue(_wait(lambda: r.inbox.get(good.inbox_id)["state"] == "done"))
        self.assertEqual(r.inbox.get(good.inbox_id)["outcome"], "delivered")

    def test_a_fold_that_cannot_be_rendered_is_failed_and_the_rest_fold_at_once(self):
        made = {}

        def factory(options):
            made["client"] = ScriptedClient(options, [
                [init_msg(), assistant(tool="Bash"), "PAUSE", assistant(text="x"), result()]])
            return made["client"]
        r = SdkRunner(self.home, client_factory=factory)
        self.addCleanup(r.stop)
        requeued = []
        real_requeue = r.inbox.requeue

        def spy(inbox_id):
            requeued.append(inbox_id)
            return real_requeue(inbox_id)
        r.inbox.requeue = spy
        r.start()
        a = r.enqueue(Item("operator:priya", "chat", "first", sender="Priya"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        # one claim: the operator row ranks first, the two peers after it
        bad = r.inbox.put(Item("operator:priya", "chat", "broken", sender="Priya"))
        b = r.inbox.put(Item("peer:testa", "chat", "one", sender="Testa"))
        c = r.inbox.put(Item("peer:testa", "chat", "two", sender="Testa"))
        self.assertTrue(_wait(lambda: r.inbox.get(bad)["state"] == "done"))
        row = r.inbox.get(bad)
        self.assertEqual((row["outcome"], row["detail"]),
                         ("failed", "could not be rendered: ValueError: attachment unreadable"))
        self.assertNotIn(bad, requeued)
        # the rest of the claim folds at once: never requeued
        self.assertNotIn(b, requeued); self.assertNotIn(c, requeued)
        self.assertTrue(_wait(lambda: len(made["client"].queries) == 3))
        made["client"].resume()
        self.assertTrue(_wait(lambda: all(r.inbox.get(i)["state"] == "done"
                                          for i in (a.inbox_id, b, c))))
        self.assertEqual([r.inbox.get(i)["outcome"] for i in (a.inbox_id, b, c)],
                         ["delivered"] * 3)
        res = [x for x in _results(r) if not x["is_error"]]
        self.assertEqual(sorted(res[0]["inbox_ids"]), sorted([a.inbox_id, b, c]))


class TestRefusedSubmit(HermeticCase):
    def test_a_fold_the_writer_refuses_is_in_no_list_and_goes_back(self):
        """A submit refused (the writer ended) leaves
        the row out of open_rows and requeues it and the rest."""
        from cousin_lib.runner.base import RunnerError
        from cousin_lib.runner.sdk import _sdk, _Writer
        home = temp_home(self)
        r = SdkRunner(home, client_factory=lambda o: ScriptedClient(o, []))
        ids = [r.inbox.put(Item("peer:testa", "chat", body, sender="Testa"))
               for body in ("one", "two")]
        open_rows = []

        async def go():
            r._writer = _Writer(lambda text: None)
            await r._writer.close()
            r._writer._closed = False          # as a writer whose task ended unclosed
            with self.assertRaises(RunnerError):
                await r._fold(_sdk(), open_rows)
        asyncio.run(go())
        self.assertEqual(open_rows, [])
        self.assertEqual([r.inbox.get(i)["state"] for i in ids], ["queued", "queued"])


class TestDeadWriter(HermeticCase):
    """A writer whose task ended on its own."""

    def _runner(self):
        r = SdkRunner(temp_home(self), client_factory=lambda o: ScriptedClient(o, []))
        return r

    def test_an_interrupt_row_a_dead_writer_refuses_goes_back_and_the_flag_clears(self):
        from cousin_lib.runner.base import RunnerError
        from cousin_lib.runner.sdk import _Writer
        r = self._runner()
        stop = r.inbox.put(Item("system", "interrupt", "stop", sender="Priya"))

        async def go():
            r.machine.to("running", "turn")
            r._live = True
            r._writer = _Writer(lambda t: None)
            r._writer._task.cancel()
            await asyncio.sleep(0); await asyncio.sleep(0)
            with self.assertRaises(RunnerError):      # the turn fails, as before
                await r._take_interrupts()
            await r._writer.close()
        asyncio.run(go())
        self.assertEqual(r.inbox.get(stop)["state"], "queued")
        self.assertFalse(r._interrupt_requested)

    def test_the_reader_fails_the_turn_as_soon_as_the_writer_has_ended(self):
        from cousin_lib.runner.base import RunnerError
        from cousin_lib.runner.sdk import _Writer
        r = self._runner()

        async def go():
            r._writer = _Writer(lambda t: None)
            r._raise_write_error()                    # alive: nothing to raise
            r._writer._task.cancel()
            await asyncio.sleep(0); await asyncio.sleep(0)
            with self.assertRaisesRegex(RunnerError, "writer ended"):
                r._raise_write_error()
            await r._writer.close()
            r._raise_write_error()                    # closed on purpose: nothing
        asyncio.run(go())


class TestMirrorError(HermeticCase):
    def test_a_mirror_error_is_an_error_event_and_the_turn_still_lands(self):
        from claude_agent_sdk.types import MirrorErrorMessage
        home = temp_home(self)
        err = MirrorErrorMessage(subtype="mirror_error", data={}, key=None, error="disk full")
        r = SdkRunner(home, client_factory=lambda o: ScriptedClient(
            o, [[init_msg(), err, assistant(text="ok"), result()]]))
        self.addCleanup(r.stop)
        r.start()
        rec = r.enqueue(Item("operator:priya", "chat", "hi", sender="Priya"))
        self.assertTrue(_wait(lambda: r.inbox.get(rec.inbox_id)["state"] == "done"))
        self.assertEqual(r.inbox.get(rec.inbox_id)["outcome"], "delivered")
        errors = [e["payload"] for e in r.events() if e["kind"] == "error"]
        self.assertTrue(any(e.get("mirror_error") and "disk full" in e["error"] for e in errors))


class TestIdlePump(HermeticCase):
    """Between turns the runner reads the CLI's stream. A background
    task streams progress after the turn that started it has ended, and
    its completion starts a CLI turn of its own; unread, the SDK's buffer
    fills and every hook of the background task times out."""

    # Deadlines, not delays: each wait is for the condition it asserts,
    # under a bound a loaded host does not reach (passed alone, failed
    # beside a concurrent suite at the 5 s default).
    WAIT_S = 60

    def setUp(self):
        super().setUp()
        self.home = temp_home(self)

    def _wait(self, pred):
        return _wait(pred, timeout=self.WAIT_S)

    def _runner(self, scripts):
        made = {}

        def factory(options):
            made["client"] = ScriptedClient(options, scripts)
            return made["client"]
        r = SdkRunner(self.home, client_factory=factory)
        self.addCleanup(r.stop)
        return r, made

    def _idle_after_one_turn(self, r):
        r.start()
        receipt = r.enqueue(Item("operator:priya", "chat", "hi", sender="Priya"))
        self.assertTrue(self._wait(lambda: r.inbox.get(receipt.inbox_id)["state"] == "done"))
        self.assertTrue(self._wait(lambda: r.machine.state == "idle"))

    def _progress(self, n):
        from claude_agent_sdk._internal.message_parser import parse_message
        return [parse_message({"type": "system", "uuid": "u%d" % i, "session_id": "s-1",
                               "subtype": "task_progress", "task_id": "t1",
                               "description": "Audit", "last_tool_name": "Grep",
                               "tool_use_id": "tu-9",
                               "usage": {"total_tokens": 1, "tool_uses": 1, "duration_ms": 1}})
                for i in range(n)]

    def _subtypes(self, r, subtype):
        return [e["payload"] for e in r.events() if e["kind"] == "system"
                and e["payload"].get("subtype") == subtype]

    def _moves(self, r):
        return [(e["payload"]["from"], e["payload"]["to"], e["payload"]["detail"])
                for e in r.events() if e["kind"] == "state"]

    def _assert_last_moves(self, r, *moves):
        """Wait for the events, not for `machine.state`: the state is set
        first and its event written after it, later still on a loaded host."""
        self._wait(lambda: self._moves(r)[-len(moves):] == list(moves))
        self.assertEqual(self._moves(r)[-len(moves):], list(moves))

    def test_background_progress_is_read_and_recorded_between_turns(self):
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()]])
        self._idle_after_one_turn(r)
        made["client"].stream.extend(self._progress(150))
        self.assertTrue(self._wait(lambda: not made["client"].stream))
        self.assertTrue(self._wait(lambda: len(self._subtypes(r, "task_progress")) == 150))
        self.assertEqual(self._subtypes(r, "background_turn"), [])   # progress is no turn
        self.assertEqual(r.machine.state, "idle")

    def test_a_cli_turn_of_its_own_is_a_background_result(self):
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()]])
        self._idle_after_one_turn(r)
        made["client"].stream.extend([echo("<task-notification>done</task-notification>"),
                                      assistant(text="noted"), result(cost=0.02)])
        self.assertTrue(self._wait(lambda: any(p.get("background") for p in _results(r))))
        bg = [p for p in _results(r) if p.get("background")]
        self.assertEqual(len(bg), 1)
        self.assertEqual(bg[0]["inbox_ids"], [])
        self.assertEqual(bg[0]["total_cost_usd"], 0.02)
        self.assertEqual(self._subtypes(r, "background_turn"), [{"subtype": "background_turn",
                                                                 "phase": "start"}])
        texts = [e["payload"]["text"] for e in r.events() if e["kind"] == "text"]
        self.assertIn("noted", texts)
        self.assertTrue(self._wait(lambda: len([e for e in r.events() if e["kind"] == "usage"]) == 2))

    def test_a_cli_turn_of_its_own_runs_until_its_result(self):
        """The state says what the CLI does: a background turn is `running`
        from its first message to its result. Without it the console read
        idle while a cousin worked through a whole one."""
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()]])
        self._idle_after_one_turn(r)
        made["client"].stream.extend(_compile([echo("<task-notification>done</task-notification>"),
                                               assistant(text="on it"), "PAUSE",
                                               assistant(text="done"), result()]))
        self._assert_last_moves(r, ("idle", "running", "background turn"))
        self.assertEqual(r.machine.state, "running")
        made["client"].resume()
        self.assertTrue(self._wait(lambda: any(p.get("background") for p in _results(r))))
        self._assert_last_moves(r, ("idle", "running", "background turn"),
                                ("running", "idle", "background turn done"))
        self.assertEqual(r.machine.state, "idle")

    def test_a_limit_met_by_a_cli_turn_of_its_own_says_rate_limited(self):
        """The refusal comes before the turn's first message, so the turn
        starts and ends beside it: the runner read `idle` for as long as it
        held the inbox. A second refused turn changes nothing about that."""
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()],
                                [init_msg(), assistant(text="yes"), result()]])
        self._idle_after_one_turn(r)
        until = int(time.time()) + 6
        for _ in range(2):
            made["client"].stream.extend([
                RateLimitEvent(rate_limit_info=RateLimitInfo(
                    status="rejected", resets_at=until, rate_limit_type="five_hour"),
                    uuid="rl-1", session_id="s-1"),
                echo("<task-notification>done</task-notification>"),
                assistant(text="You're out of usage credits."), result(is_error=True)])
            n = len(_results(r))
            self.assertTrue(self._wait(lambda: len(_results(r)) > n))
            self.assertTrue(self._wait(lambda: r.machine.state == "rate_limited"))
        rec = r.enqueue(Item("operator:priya", "chat", "are you there", sender="Priya"))
        time.sleep(0.5)
        self.assertEqual((r.machine.state, r.inbox.get(rec.inbox_id)["state"]),
                         ("rate_limited", "queued"))
        self.assertTrue(self._wait(lambda: r.inbox.get(rec.inbox_id)["outcome"] == "delivered"))
        self.assertGreaterEqual(r.inbox.get(rec.inbox_id)["claimed_at"], until)
        self.assertTrue(self._wait(lambda: r.machine.state == "idle"))

    def test_a_cli_turn_that_works_during_a_limit_is_running(self):
        """A window can be one model's own, and a turn of the CLI's own on
        another goes through: `running`, so the stop button and a
        permission reach it, then `rate_limited` again."""
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()]])
        self._idle_after_one_turn(r)
        until = int(time.time()) + 600
        held = ("idle", "rate_limited", time.strftime("resets at %H:%M:%S UTC", time.gmtime(until)))
        made["client"].stream.extend(_compile([
            RateLimitEvent(rate_limit_info=RateLimitInfo(
                status="rejected", resets_at=until, rate_limit_type="seven_day_opus"),
                uuid="rl-1", session_id="s-1")]))
        self._assert_last_moves(r, held)
        made["client"].stream.extend(_compile([assistant(text="on it"), "PAUSE",
                                               assistant(text="done"), result()]))
        self._assert_last_moves(r, ("rate_limited", "running", "background turn"))
        made["client"].resume()
        self._assert_last_moves(r, ("rate_limited", "running", "background turn"),
                                ("running", "idle", "background turn done"), held)

    def _limit(self, until, window="seven_day_opus"):
        return RateLimitEvent(rate_limit_info=RateLimitInfo(
            status="rejected", resets_at=until, rate_limit_type=window),
            uuid="rl-1", session_id="s-1")

    def _stop_during_a_limit(self, r, client):
        """The wait claims no message, but it takes the stop: the CLI's own
        turn is interrupted, once. The row used to stay queued until the
        reset, and then stopped whatever ran by then."""
        self.assertTrue(self._wait(lambda: r.machine.state == "rate_limited"))
        client.stream.extend(_compile([assistant(text="on it"), "WAIT_FOR_INTERRUPT"]))
        self.assertTrue(self._wait(lambda: r.machine.state == "running"))
        chat = r.enqueue(Item("operator:priya", "chat", "are you there", sender="Priya"))
        ends = []
        for _ in range(2):      # the second press finds no turn
            stop = r.enqueue(Item("system", "interrupt", "stop", sender="Priya"))
            self.assertTrue(self._wait(lambda: r.inbox.get(stop.inbox_id)["state"] == "done"))
            self.assertTrue(self._wait(lambda: r.machine.state == "rate_limited"))
            row = r.inbox.get(stop.inbox_id)
            ends.append((row["outcome"], row["detail"]))
        self.assertEqual(ends, [("delivered", "interrupted the CLI's own turn"),
                                ("failed", "no turn was running")])
        self.assertEqual(client.interrupts, 1)
        self.assertTrue(_results(r)[-1]["interrupted"])
        self.assertEqual(r.inbox.get(chat.inbox_id)["state"], "queued")

    def test_the_stop_button_works_during_a_limit_met_between_turns(self):
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()]])
        self._idle_after_one_turn(r)
        made["client"].stream.append(self._limit(int(time.time()) + 600))
        self._stop_during_a_limit(r, made["client"])

    def test_the_stop_button_works_during_a_limit_a_turn_met(self):
        """The turn had stopped the pump, and only an empty inbox started it
        again: nothing read the CLI for the whole wait."""
        r, made = self._runner([[init_msg(), self._limit(int(time.time()) + 600),
                                 assistant(text="You're out of usage."), result(is_error=True)]])
        r.start(); self.addCleanup(r.stop)
        r.enqueue(Item("operator:priya", "chat", "go", sender="Priya"))
        self.assertTrue(self._wait(lambda: _results(r)))
        self._stop_during_a_limit(r, made["client"])

    def test_a_reset_time_no_calendar_holds_is_as_none(self):
        """Milliseconds where the SDK says seconds: the worker ended on it,
        and before that it would have waited some 50,000 years. The wait is
        a minute, and the operator is told of the limit all the same."""
        from unittest import mock
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()]])
        self._idle_after_one_turn(r)
        told = []
        with mock.patch("cousin_lib.limits.observe", lambda *a, **kw: told.append(kw)):
            made["client"].stream.append(self._limit(int(time.time() * 1000)))
            self.assertTrue(self._wait(lambda: r.machine.state == "rate_limited" and told))
        self.assertLessEqual(r._limited_until, time.time() + 60)
        self.assertEqual([kw["resets_at"] for kw in told], [None])
        for odd in (None, float("nan"), float("inf"), "soon"):
            self.assertIsNone(r._reset_time(odd), odd)
        self.assertEqual(r._reset_time(1790733600), 1790733600)

    def test_the_stop_button_interrupts_a_cli_turn_of_its_own(self):
        """An interrupt row (the console's stop button) during a CLI turn
        of its own interrupts it where it runs: no hand-over, the row is
        delivered, and the turn's result says interrupted. It was closed
        "no turn was running" while the turn went on."""
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()]])
        self._idle_after_one_turn(r)
        made["client"].stream.extend(_compile([echo("<task-notification>done</task-notification>"),
                                               assistant(text="on it"), "WAIT_FOR_INTERRUPT"]))
        self.assertTrue(self._wait(lambda: r.machine.state == "running"))
        stop = r.enqueue(Item("system", "interrupt", "stop", sender="Priya"))
        self.assertTrue(self._wait(lambda: r.inbox.get(stop.inbox_id)["state"] == "done"))
        self.assertEqual(r.inbox.get(stop.inbox_id)["outcome"], "delivered")
        self.assertEqual(made["client"].interrupts, 1)
        self.assertTrue(self._wait(lambda: any(p.get("background") for p in _results(r))))
        self.assertTrue([p for p in _results(r) if p.get("background")][-1]["interrupted"])
        self.assertTrue(self._wait(lambda: r.machine.state == "idle"))
        self.assertNotIn({"subtype": "background_turn", "phase": "handed_over"},
                         self._subtypes(r, "background_turn"))

    def test_the_runners_interrupt_reaches_a_cli_turn_of_its_own(self):
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()]])
        self._idle_after_one_turn(r)
        made["client"].stream.extend(_compile([assistant(text="on it"), "WAIT_FOR_INTERRUPT"]))
        self.assertTrue(self._wait(lambda: r.machine.state == "running"))
        self.assertTrue(r.interrupt())
        self.assertTrue(self._wait(lambda: made["client"].interrupts == 1))
        self.assertTrue(self._wait(lambda: r.machine.state == "idle"))
        self.assertEqual(self._subtypes(r, "interrupt_dropped"), [])

    def test_a_refused_interrupt_leaves_a_cli_turn_of_its_own_unmarked(self):
        """The client refuses the runner's own interrupt() during a CLI
        turn of its own: the turn goes on, and its result does not say
        interrupted."""
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()]])
        self._idle_after_one_turn(r)

        async def refuse():
            raise CLIConnectionError("refused")
        made["client"].interrupt = refuse
        made["client"].stream.extend(_compile([assistant(text="on it"), "PAUSE", result()]))
        self.assertTrue(self._wait(lambda: r.machine.state == "running"))
        self.assertTrue(r.interrupt())
        self.assertTrue(self._wait(lambda: any(
            "refused" in e["payload"].get("error", "")
            for e in r.events() if e["kind"] == "error")))
        made["client"].resume()
        self.assertTrue(self._wait(lambda: any(p.get("background") for p in _results(r))))
        self.assertFalse([p for p in _results(r) if p.get("background")][-1]["interrupted"])

    def test_a_background_turn_cut_off_by_a_dead_stream_goes_idle(self):
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()]])
        self._idle_after_one_turn(r)
        made["client"].stream.extend(_compile([assistant(text="bg"), "END"]))
        self.assertTrue(self._wait(lambda: self._subtypes(r, "background_end")))
        self._assert_last_moves(r, ("running", "idle", "background stream ended"))
        self.assertEqual(r.machine.state, "idle")

    def test_a_subagents_messages_open_no_background_turn(self):
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()]])
        self._idle_after_one_turn(r)
        sub = AssistantMessage(content=[ToolUseBlock(id="tu-s", name="Bash",
                                                     input={"command": "true"})],
                               model="m", parent_tool_use_id="tu-agent")
        made["client"].stream.extend(self._progress(2) + [sub] + self._progress(1))
        self.assertTrue(self._wait(lambda: len(self._subtypes(r, "task_progress")) == 3))
        self.assertEqual(self._subtypes(r, "background_turn"), [])
        self.assertIn("tu-s", [e["payload"].get("id") for e in r.events() if e["kind"] == "tool"])

    def test_a_row_after_a_background_turn_closes_on_its_own_result(self):
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()],
                                [assistant(text="second"), result()]])
        self._idle_after_one_turn(r)
        made["client"].stream.extend([assistant(text="noted"), result()])
        self.assertTrue(self._wait(lambda: any(p.get("background") for p in _results(r))))
        receipt = r.enqueue(Item("operator:priya", "chat", "again", sender="Priya"))
        self.assertTrue(self._wait(lambda: r.inbox.get(receipt.inbox_id)["state"] == "done"))
        self.assertEqual(r.inbox.get(receipt.inbox_id)["outcome"], "delivered")
        mine = [p for p in _results(r) if receipt.inbox_id in p["inbox_ids"]]
        self.assertEqual(len(mine), 1)
        self.assertNotIn("background", mine[0])

    def test_a_row_landing_mid_background_turn_is_handed_over_and_delivered(self):
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()]])
        self._idle_after_one_turn(r)
        # The background turn holds at PAUSE until the row has landed in it
        # (a timed SLOW raced the row on a loaded host), then goes on.
        made["client"].stream.extend(_compile([assistant(text="bg"), "PAUSE",
                                               assistant(text="bg done"), result()]))
        self.assertTrue(self._wait(lambda: self._subtypes(r, "background_turn")))
        receipt = r.enqueue(Item("operator:priya", "chat", "now", sender="Priya"))
        self.assertTrue(self._wait(lambda: len(made["client"].queries) == 2))
        made["client"].resume()
        self.assertTrue(self._wait(lambda: r.inbox.get(receipt.inbox_id)["state"] == "done"))
        self.assertEqual(r.inbox.get(receipt.inbox_id)["outcome"], "delivered")
        self.assertIn({"subtype": "background_turn", "phase": "handed_over"},
                      self._subtypes(r, "background_turn"))
        texts = [e["payload"]["text"] for e in r.events() if e["kind"] == "text"]
        self.assertIn("bg done", texts)
        # running -> running is no legal move: the hand-over goes idle first,
        # then the row's turn runs
        moves = self._moves(r)
        i = moves.index(("running", "idle", "background turn handed over"))
        self.assertEqual(moves[i - 1], ("idle", "running", "background turn"))
        self.assertEqual(moves[i + 1], ("idle", "running", "turn"))
        self.assertTrue(self._wait(lambda: r.machine.state == "idle"))

    def test_a_stream_that_ends_between_turns_is_said_once(self):
        r, made = self._runner([[init_msg(), assistant(text="ok"), result()]])
        self._idle_after_one_turn(r)
        made["client"].stream.extend(_compile(["END"]))
        self.assertTrue(self._wait(lambda: self._subtypes(r, "background_end")))
        time.sleep(0.5)     # several idle polls: the ended pump is not restarted
        self.assertEqual(len(self._subtypes(r, "background_end")), 1)
        self.assertIsNone(r.fatal)


class TestTaskEvents(HermeticCase):
    """A background task's lifecycle reaches the stream with the
    fields the pane's task list shows, and nothing else of the raw payload
    (no prompt, no output file, no output)."""

    def _messages(self):
        from claude_agent_sdk._internal.message_parser import parse_message
        base = {"type": "system", "uuid": "u", "session_id": "s-1"}
        raw = [
            dict(base, subtype="task_started", task_id=" t1 ", tool_use_id="tu-9",
                 description="  Audit the docs  ", task_type="local_agent",
                 prompt="SECRET PROMPT"),
            dict(base, subtype="task_progress", task_id="t1", description="Audit the docs",
                 last_tool_name="Grep", tool_use_id="tu-9",
                 usage={"total_tokens": 1200, "tool_uses": 3, "duration_ms": 4000,
                        "extra": "x"}),
            dict(base, subtype="task_updated", task_id="t1", patch={"end_time": 5}),
            dict(base, subtype="task_updated", task_id="t1",
                 patch={"status": "killed", "result": "SECRET OUTPUT"}),
            dict(base, subtype="task_notification", task_id="t1", status="stopped",
                 output_file="/tmp/SECRET", summary="  " + "s" * 400 + "  ",
                 usage={"total_tokens": 1}),
        ]
        return [parse_message(m) for m in raw]

    def test_each_task_message_is_one_bounded_system_event(self):
        home = temp_home(self)
        r = SdkRunner(home, client_factory=lambda o: ScriptedClient(
            o, [[init_msg()] + self._messages() + [assistant(text="ok"), result()]]))
        self.addCleanup(r.stop)
        r.start()
        r.enqueue(Item("operator:priya", "chat", "hi", sender="Priya"))
        self.assertTrue(_wait(lambda: _results(r)))
        got = [e["payload"] for e in r.events() if e["kind"] == "system"
               and str(e["payload"].get("subtype", "")).startswith("task_")]
        self.assertEqual(got, [
            {"subtype": "task_started", "task_id": "t1", "description": "Audit the docs",
             "task_type": "local_agent", "tool_use_id": "tu-9"},
            {"subtype": "task_progress", "task_id": "t1", "last_tool_name": "Grep",
             "usage": {"total_tokens": 1200, "tool_uses": 3, "duration_ms": 4000}},
            {"subtype": "task_updated", "task_id": "t1"},
            {"subtype": "task_updated", "task_id": "t1", "status": "killed"},
            {"subtype": "task_notification", "task_id": "t1", "status": "stopped",
             "summary": "s" * 300},
        ])
        self.assertNotIn("SECRET", json.dumps(got))

    def test_a_malformed_task_message_still_leaves_an_event(self):
        from cousin_lib.runner.sdk import _task_payload
        self.assertEqual(_task_payload("task_started", None),
                         {"subtype": "task_started", "task_id": None, "description": None,
                          "task_type": None, "tool_use_id": None})
        self.assertEqual(_task_payload("task_progress", {"task_id": "t", "usage": "x"}),
                         {"subtype": "task_progress", "task_id": "t", "last_tool_name": None,
                          "usage": {}})
        self.assertEqual(_task_payload("task_updated", {"task_id": "t", "patch": None}),
                         {"subtype": "task_updated", "task_id": "t"})


class ReplayingClient(ScriptedClient):
    """ScriptedClient with the real CLI's replay quirks, as a live runner
    met them on 2026-10-24: a row queued while the model generates comes
    back trimmed, and rows queued back to back come back in ONE
    UserMessage, as separate text blocks (each but the last ending in a
    line break) or, with `run_together`, as one block; with `bundle`
    off, each in a message of its own; `drop_on_interrupt` drops the first
    queued row at an interrupt. With `garble` a row comes back in a
    form nothing can match (`garble="turn"`: only a row that starts a CLI
    turn of its own). Queued echoes are held while the stream is PAUSEd
    and land at resume(), so a script needs a PAUSE for its folds."""

    def __init__(self, options, scripts, delay=0.0, run_together=False, garble=False,
                 bundle=True, drop_on_interrupt=False):
        super().__init__(options, scripts, delay=delay)
        self.run_together, self.garble, self.bundle = run_together, garble, bundle
        self.drop_on_interrupt = drop_on_interrupt
        self._held = []

    async def interrupt(self):
        await super().interrupt()
        if self.drop_on_interrupt and self._held:
            self._held.pop(0)       # the interrupt made it drop the first queued row

    def _garbled(self, message):
        """The row's replay in a form no match recognises: its header line,
        then not its text."""
        head = echo(message).content[0].text.split("\n", 1)[0]
        return UserMessage(content=[TextBlock(text=head + "\n\n(the row, replayed some other way)")])

    def _queue_echo(self, message):
        texts = [b.text.strip() for b in echo(message).content]
        if self.garble is True:
            texts = [self._garbled(message).content[0].text]
        if not self._held or not self.bundle:
            self._held.append(UserMessage(content=[TextBlock(text=t) for t in texts]))
        elif self.run_together:
            joined = "\n\n".join([self._held[-1].content[0].text, *texts])
            self._held[-1] = UserMessage(content=[TextBlock(text=joined)])
        else:
            *rest, last = self._held[-1].content
            self._held[-1] = UserMessage(content=[*rest, TextBlock(text=last.text + "\n"),
                                                  *[TextBlock(text=t) for t in texts]])

    def _turn_echo(self, message):
        later = len(self.queries) > 1     # the test's own first row replays plainly
        return self._garbled(message) if self.garble and later else echo(message)

    def resume(self):
        self.stream[0:0], self._held = self._held, []
        super().resume()


class TestCliReplayQuirks(HermeticCase):
    """Each row the CLI replays trimmed, or bundled with others, is still
    closed by the turn's result (seen live on 2026-10-24: a photo with no
    caption and messages sent back to back held the turn open for
    idle_timeout_s, then failed the rows)."""

    def setUp(self):
        super().setUp()
        self.home = temp_home(self)

    def _runner(self, quirks=None, scripts=None, **kw):
        made = {"clients": []}
        quirks = dict(quirks or {})
        first = scripts or [[init_msg(), "PAUSE", assistant(text="answer"), result()]]

        def factory(options):
            # a reconnect gets a client that replays plainly and answers at once
            scripts = [] if made["clients"] else first
            made["client"] = ReplayingClient(options, scripts, **quirks)
            made["clients"].append(made["client"])
            quirks.clear()
            return made["client"]
        r = SdkRunner(self.home, client_factory=factory, **kw)
        self.addCleanup(r.stop)
        return r, made

    def _op(self, body):
        return Item("operator:priya", "chat", body, sender="Priya")

    def _photo(self):
        path = self.home / "photo.png"
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
        return Item("operator:priya", "chat", "", sender="Priya", attachments=(str(path),))

    def _fold(self, r, made, *items):
        first = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        rows = [r.enqueue(item) for item in items]
        self.assertTrue(_wait(lambda: len(made["client"].queries) == 1 + len(items)))
        made["client"].resume()
        return [first, *rows]

    def _states(self, r):
        return [e["payload"]["to"] for e in r.events() if e["kind"] == "state"]

    def _closed(self, r, rows, timeout=WAIT_S):
        # wide: the turn's echo handling is what is tested, not its speed,
        # and a loaded host stretches every step
        return _wait(lambda: all(r.inbox.get(x.inbox_id)["state"] == "done" for x in rows),
                     timeout=timeout)

    def test_a_photo_with_no_caption_replayed_trimmed_is_closed_by_the_result(self):
        r, made = self._runner(idle_timeout_s=8.0)
        r.start()
        rows = self._fold(r, made, self._photo())
        self.assertTrue(self._closed(r, rows), "the trimmed echo held the turn open")
        for x in rows:
            self.assertEqual(r.inbox.get(x.inbox_id)["outcome"], "delivered")
        self.assertEqual(sorted(_results(r)[0]["inbox_ids"]), sorted(x.inbox_id for x in rows))
        self.assertNotIn("errored", self._states(r))

    def test_rows_replayed_in_one_message_as_separate_blocks_all_close(self):
        r, made = self._runner(idle_timeout_s=8.0)
        r.start()
        rows = self._fold(r, made, self._op("second"), self._op("third"))
        self.assertTrue(self._closed(r, rows), "a bundled echo closed only its first row")
        for x in rows:
            self.assertEqual(r.inbox.get(x.inbox_id)["outcome"], "delivered")
        bundled = [e["payload"] for e in r.events()
                   if e["kind"] == "user" and e["payload"].get("echoes")]
        self.assertEqual([u["echoes"] for u in bundled], [[rows[1].inbox_id, rows[2].inbox_id]])
        self.assertNotIn("errored", self._states(r))

    def test_rows_replayed_run_together_in_one_block_all_close(self):
        r, made = self._runner({"run_together": True}, idle_timeout_s=8.0)
        r.start()
        rows = self._fold(r, made, self._op("second"), self._photo(), self._op("third"))
        # the photo's header line alone matches no run-together text, but the
        # row written after it does: the CLI takes rows in order, so it is in
        self.assertTrue(self._closed(r, rows), "a run-together echo left a row open")
        for x in rows:
            self.assertEqual(r.inbox.get(x.inbox_id)["outcome"], "delivered")
        self.assertFalse([x for x in _results(r) if x.get("carried")])

    def test_a_row_replayed_beyond_recognition_goes_back_to_the_queue_not_failed(self):
        r, made = self._runner({"garble": True}, idle_timeout_s=30.0)
        r.carry_idle_s = 0.5
        r.start()
        first, second = self._fold(r, made, self._op("second"))
        # the turn's result closes the first; the second is carried, then goes
        # back after carry_idle_s on a fresh client, which answers it
        self.assertTrue(self._closed(r, [first, second], timeout=10.0))
        for x in (first, second):
            self.assertEqual(r.inbox.get(x.inbox_id)["outcome"], "delivered")
        self.assertEqual(len(made["clients"]), 2, "the carried row went to a fresh client")
        carried = [x for x in _results(r) if x.get("carried")]
        self.assertEqual([x["requeued"] for x in carried], [[second.inbox_id]])
        self.assertIn("went quiet", carried[0]["carried"])
        self.assertNotIn("errored", self._states(r))

    def test_two_photos_that_render_alike_each_need_their_own_echo(self):
        # same sender, same minute: the same header line, the same text
        r, made = self._runner({"bundle": False}, idle_timeout_s=8.0)
        r.start()
        rows = self._fold(r, made, self._photo(), self._photo())
        self.assertTrue(self._closed(r, rows))
        users = [e["payload"] for e in r.events() if e["kind"] == "user"]
        self.assertEqual([u["echo_of"] for u in users], [x.inbox_id for x in rows])
        self.assertFalse([u for u in users if u.get("echoes")])

    def test_a_carried_row_taken_up_unrecognised_is_closed_by_its_turn_not_answered_twice(self):
        # the row lands when only the result is left: the CLI runs a turn of
        # its own on it, replaying it beyond recognition, and thinks for
        # longer than carry_idle_s before its result
        r, made = self._runner({"garble": "turn"}, idle_timeout_s=30.0, scripts=[
            [init_msg(), assistant(text="one"), "PAUSE", result(num_turns=1)],
            [assistant(text="two"), ("SLOW", 3.0), result(num_turns=2)]])
        r.carry_idle_s = 1.0
        r.start()
        first, second = self._fold(r, made, self._op("second, while only the result is left"))
        self.assertTrue(self._closed(r, [first, second], timeout=10.0))
        for x in (first, second):
            self.assertEqual(r.inbox.get(x.inbox_id)["outcome"], "delivered")
        self.assertEqual(len(made["clients"]), 1, "nothing was requeued on a fresh client")
        self.assertEqual([(x["inbox_ids"], x["num_turns"]) for x in _results(r)],
                         [([first.inbox_id], 1), ([second.inbox_id], 2)])
        self.assertNotIn("errored", self._states(r))

    def test_past_an_interrupt_a_row_is_echoed_only_by_its_own_text(self):
        # two rows queued, then an interrupt: the CLI drops the first and
        # replays the second, and write order must not close the dropped one
        r, made = self._runner({"bundle": False, "drop_on_interrupt": True},
                               idle_timeout_s=30.0, drain_timeout_s=0.5)
        r.start()
        first = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        a, b = r.enqueue(self._op("second")), r.enqueue(self._op("third"))
        self.assertTrue(_wait(lambda: len(made["client"].queries) == 3))
        r.enqueue(Item("system", "interrupt", "stop", sender="Priya"))
        self.assertTrue(_wait(lambda: made["client"].interrupts == 1))
        made["client"].resume()
        self.assertTrue(self._closed(r, [first, a, b], timeout=10.0))
        res = _results(r)
        closing = [x for x in res if b.inbox_id in x["inbox_ids"]]
        self.assertEqual(len(closing), 1)
        self.assertNotIn(a.inbox_id, closing[0]["inbox_ids"])
        self.assertEqual([x["requeued"] for x in res if x.get("carried")], [[a.inbox_id]])
        self.assertEqual(r.inbox.get(a.inbox_id)["outcome"], "delivered")
        self.assertEqual(len(made["clients"]), 2, "the dropped row went to a fresh client")

    def test_a_prompt_the_cli_writes_itself_does_not_close_a_carried_row(self):
        # a row carried past a result; a background task finishes and the
        # CLI runs a turn on its notification first, then takes the row up:
        # the row is closed by its own result, not by the notification's
        r, made = self._runner(idle_timeout_s=30.0, scripts=[
            [init_msg(), assistant(text="one"), "PAUSE", result(num_turns=1)],
            [assistant(text="two"), result(num_turns=2)]])
        r.carry_idle_s = 5.0
        r.start()
        first = r.enqueue(self._op("first"))
        self.assertTrue(_wait(lambda: made.get("client") and made["client"].paused))
        second = r.enqueue(self._op("second, while only the result is left"))
        self.assertTrue(_wait(lambda: len(made["client"].queries) == 2))
        client = made["client"]
        at = next(i for i, el in enumerate(client.stream) if isinstance(el, ResultMessage)) + 1
        client.stream[at:at] = [
            UserMessage(content="<task-notification>\n<task-id>t1</task-id>\n</task-notification>"),
            assistant(text="noted"), result(num_turns=7)]
        client.resume()
        self.assertTrue(self._closed(r, [first, second], timeout=10.0))
        closed_by = {i: x["num_turns"] for x in _results(r) for i in x["inbox_ids"]}
        self.assertEqual(closed_by, {first.inbox_id: 1, second.inbox_id: 2})
        self.assertEqual(len(made["clients"]), 1)
        self.assertNotIn("errored", self._states(r))


if __name__ == "__main__":
    unittest.main()
