"""The contract's tool names per lane.

The SDK lane registers the tool server as `cousin`, so the model sees
`mcp__cousin__<tool>`; opencode prefixes an MCP server's tools with the
server name and one underscore, `cousin_<tool>`. The contract
names the tools the model actually has, so it takes a naming function,
and the SDK lane's bytes, which the prompt cache keys on, do not move."""
import hashlib
import pathlib
import re
import unittest

from cousin_lib import mcp_server
from cousin_lib.runner import contract, tools
from tests._hermetic import HermeticCase
from tests.runner.test_prompt import PromptCase
from tests.runner.test_tools import TRACKER_TOML

ROOT = pathlib.Path(__file__).resolve().parents[2]

# sha256 of contract.render(<shipped registry>, "1.12.0") on main 84d1a67
# (1.19.0, whose 5e8b72f added "Tools, not the terminal CLIs"), plus the
# OTHER_SERVERS paragraph feat/runner-mcp-json (5edd58e) appends on the SDK
# lane, plus 1.21.0's memory triggers (remember when asked, search first) and
# the job tool's `run` line in "Tools, not the terminal CLIs", plus 3.8.0's
# `why` in the memory tool's command list, plus 3.27.1's handoff shapes in
# "Generations", plus 3.36.0's derived_from line in "Memory", plus
# 3.58.0's `skill` tool in the shipped registry, plus 3.60.0's `import`
# and `dry-run` in that tool's description and command list, plus 3.61.0's
# `check` there, minus 4.0.0's `import` (the operator's act now), plus
# 4.2.0's skills-hint paragraph in "How messages reach you" (on opencode
# since 4.35.0, with that lane's tool name), plus 4.4.2's Memory
# wording (the `memory` tool's `remember` command, never a bare one), plus
# 4.7.1's SHELL_TOOL paragraph before "Generations" (the SDK lane's and the
# tmux pane's, so opencode's bytes did not move with it), plus the `decision`
# tool in the shipped registry and its paragraph under "How you answer"
# (both lanes), plus 4.13.0's channel:<name> thread and its line in "How
# messages reach you" (both lanes): the bytes the
# SDK lane's renderer produces. A registry or static-text edit changes it on
# purpose: update the hash in the same commit, knowing every SDK and
# opencode cousin's prompt cache resets when the edit is in text both lanes
# render; a lane-only paragraph, like SHELL_TOOL, moves only its lane's.
SDK_CONTRACT_SHA256 = "820518887142488e3a376169ab45e91da64f483a6cd5663330b7368164fc368c"


def as_opencode(sdk_text):
    """The SDK lane's contract or prompt with only the lane's names changed:
    the tool lines, the three names in "Tools, not the terminal CLIs", and
    which runner that section says the cousin is on. The OTHER_SERVERS
    paragraph is the SDK lane's only (opencode loads exactly one server),
    and so is SHELL_TOOL (opencode's shell tool is lowercase); SKILL_HINT
    names opencode's own `skill` tool."""
    sdk_text = sdk_text.replace("\n\n" + contract.OTHER_SERVERS.strip(), "")
    sdk_text = sdk_text.replace(contract.SKILL_HINT,
                                contract.SKILL_HINT.replace("`Skill`", "`skill`"))
    sdk_text = sdk_text.replace("\n\n" + contract.SHELL_TOOL, "")
    return (sdk_text.replace("- `mcp__cousin__", "- `cousin_")
            .replace("(`mcp__cousin__", "(`cousin_")
            .replace("You run on the SDK runner,", "You run on the opencode runner,"))


OPENCODE_RUNNER = "the opencode runner"


def opencode_name(name):
    return "cousin_%s" % name


def _registry(extra=""):
    return mcp_server.parse_registry(mcp_server.shipped_default_registry(ROOT) + extra, "t")


class TestContractLanes(HermeticCase):
    def test_the_sdk_contract_bytes_do_not_move(self):
        reg = _registry()
        default = contract.render(reg, "1.12.0")
        self.assertEqual(hashlib.sha256(default.encode()).hexdigest(), SDK_CONTRACT_SHA256,
                         "the SDK lane's contract bytes moved")
        self.assertEqual(contract.render(reg, "1.12.0", tool_name=None), default)
        self.assertEqual(
            contract.render(reg, "1.12.0",
                            tool_name=lambda n: "mcp__%s__%s" % (mcp_server.SERVER_NAME, n)),
            default)

    def test_the_opencode_contract_names_cousin_tools(self):
        reg = _registry(TRACKER_TOML)
        text = contract.render(reg, "1.12.0", tool_name=opencode_name, runner=OPENCODE_RUNNER,
                               other_servers=None, skill_hint="skill", shell_tool=False)
        for d in tools.tool_definitions(reg):
            self.assertIn("- `cousin_%s`: " % d["name"], text, d["name"])
        self.assertNotIn("mcp__", text)
        # Only the lane's names differ: same header, same text, same commands.
        sdk = contract.render(reg, "1.12.0")
        self.assertEqual(as_opencode(sdk), text)
        self.assertIn("(`cousin_reply`), never with `cousin-reply`", text)
        self.assertIn("You run on the opencode runner,", text)

    def test_the_call_form_paragraph_is_the_opencode_lane_s_only(self):
        """A model on opencode wrote the reply call out as text: its contract
        says, after "How you answer", that a call is made, not written, and
        names the reply tool as the lane serves it. The SDK lane's bytes do
        not move."""
        reg = _registry()
        plain = contract.render(reg, "1.12.0", tool_name=opencode_name, runner=OPENCODE_RUNNER,
                                other_servers=None)
        text = contract.render(reg, "1.12.0", tool_name=opencode_name, runner=OPENCODE_RUNNER,
                               other_servers=None, call_form=True)
        paragraph = contract.CALL_FORM.format(reply="cousin_reply")
        self.assertIn('like `cousin_reply({text: "..."})` in your text is only text', paragraph)
        self.assertIn("call the `cousin_reply` tool with `text`", paragraph)
        answer = plain.index("## How you answer")
        after = plain.index("\n\n", plain.index("\n\n", answer) + 2)
        self.assertEqual(text, plain[:after] + "\n\n" + paragraph + plain[after:])
        self.assertNotIn(paragraph, contract.render(reg, "1.12.0"))
        self.assertEqual(hashlib.sha256(contract.render(reg, "1.12.0").encode()).hexdigest(),
                         SDK_CONTRACT_SHA256)
        text.encode("ascii")

    def test_the_skills_hint_paragraph_is_there_where_turns_carry_the_hint(self):
        """The SDK lane's turns carry the skills hint (skills_hint.py), so its
        contract says what the line is and to use the skill; opencode's says
        the same with its own tool's name. The tmux kind has no per-turn
        context hook."""
        reg = _registry()
        sdk = contract.render(reg, "1.12.0")
        self.assertIn("\n\n" + contract.SKILL_HINT + "\n\n## How you answer", sdk)
        self.assertIn("instead of\nworking from memory", contract.SKILL_HINT)
        self.assertNotIn("[fw-skills]", contract.render(reg, "1.12.0", skill_hint=False))
        oc = contract.render(reg, "1.12.0", tool_name=opencode_name, runner=OPENCODE_RUNNER,
                             other_servers=None, call_form=True, skill_hint="skill")
        self.assertIn("\n\n" + contract.SKILL_HINT.replace("`Skill`", "`skill`")
                      + "\n\n## How you answer", oc)

    def test_the_shell_tool_paragraph_closes_the_tools_section(self):
        """A Sonnet model called the shell by a lowercase or placeholder
        name, and the CLI refused it: the SDK lane's contract names `Bash`
        as the last paragraph before "Generations". Opencode's own shell is
        lowercase, so its contract leaves the paragraph out."""
        reg = _registry()
        sdk = contract.render(reg, "1.12.0")
        self.assertIn("\n\n" + contract.SHELL_TOOL + "\n\n## Generations", sdk)
        self.assertEqual(sdk.count(contract.SHELL_TOOL), 1)
        self.assertIn("run through the `Bash` tool", contract.SHELL_TOOL)
        self.assertNotIn("`bash`", contract.SHELL_TOOL)
        self.assertEqual(contract.render(reg, "1.12.0", shell_tool=False),
                         sdk.replace("\n\n" + contract.SHELL_TOOL, ""))
        self.assertNotIn(contract.SHELL_TOOL, contract.render(
            reg, "1.12.0", tool_name=opencode_name, runner=OPENCODE_RUNNER, other_servers=None,
            call_form=True, skill_hint="skill", shell_tool=False))
        contract.SHELL_TOOL.encode("ascii")

    def test_every_tool_line_uses_the_naming_function(self):
        reg = _registry(TRACKER_TOML)
        seen = []
        text = contract.render(reg, "1.12.0", tool_name=lambda n: seen.append(n) or "X-%s" % n,
                               other_servers=None)
        # the three the "Tools, not the terminal CLIs" section names, then every tool line
        self.assertEqual(seen, ["reply", "send", "memory"]
                         + [d["name"] for d in tools.tool_definitions(reg)])
        self.assertNotIn("mcp__", text)
        lines = [l for l in text.splitlines() if l.startswith("- `")]
        self.assertEqual(len(lines), len(seen) - 3)
        self.assertTrue(all(re.match(r"- `X-[a-z_]+`: ", l) for l in lines), lines)

    def test_the_runner_label_is_passed_never_guessed(self):
        """The section's "You run on ..." is what the caller says, not a
        guess from the tool names."""
        reg = _registry()
        self.assertIn("You run on the SDK runner,", contract.render(reg, "1.12.0"))
        self.assertIn("You run on the SDK runner,",
                      contract.render(reg, "1.12.0", tool_name=opencode_name))
        self.assertIn("You run on the fake runner,",
                      contract.render(reg, "1.12.0", runner="the fake runner"))

    def test_the_opencode_contract_is_deterministic_and_ascii(self):
        a = contract.render(_registry(TRACKER_TOML), "1.12.0", tool_name=opencode_name)
        b = contract.render(_registry(TRACKER_TOML), "1.12.7", tool_name=opencode_name)
        self.assertEqual(a.encode("ascii"), b.encode("ascii"))


class TestPromptLanes(PromptCase):
    def test_the_sdk_prompt_is_unchanged_by_the_default(self):
        self.assertEqual(self.compose(tool_name=None), self.compose())

    def test_the_opencode_prompt_names_cousin_tools_and_differs_only_there(self):
        sdk = self.compose()
        oc = self.compose(tool_name=opencode_name, runner=OPENCODE_RUNNER, other_servers=None,
                          skill_hint="skill", shell_tool=False)
        self.assertIn("- `cousin_reply`: ", oc)
        self.assertIn("- `cousin_handoff`: ", oc)
        self.assertNotIn("mcp__cousin__", oc)
        self.assertEqual(as_opencode(sdk), oc)

    def test_the_skills_hint_line_is_in_the_sdk_prompt_only(self):
        from cousin_lib.runner import prompt
        self.assertIn(contract.SKILL_HINT, self.compose())
        block = prompt.compose_context_block(self.home, root=self.root, registry=self.registry,
                                             version="1.12.0")
        self.assertNotIn("[fw-skills]", block)

    def test_the_shell_tool_line_is_in_the_sdk_prompt_and_the_pane_block(self):
        """The SDK lane and the tmux pane both run Claude Code, whose shell
        tool is `Bash`; the opencode runner composes without it."""
        from cousin_lib.runner import prompt
        self.assertIn(contract.SHELL_TOOL, self.compose())
        block = prompt.compose_context_block(self.home, root=self.root, registry=self.registry,
                                             version="1.12.0")
        self.assertIn(contract.SHELL_TOOL, block)
        self.assertNotIn(contract.SHELL_TOOL, self.compose(
            tool_name=opencode_name, runner=OPENCODE_RUNNER, other_servers=None,
            call_form=True, skill_hint="skill", shell_tool=False))

    def test_the_opencode_prompt_carries_the_call_form(self):
        oc = self.compose(tool_name=opencode_name, runner=OPENCODE_RUNNER, other_servers=None,
                          call_form=True)
        self.assertIn(contract.CALL_FORM.format(reply="cousin_reply"), oc)
        self.assertNotIn("in your text is only text", self.compose())


if __name__ == "__main__":
    unittest.main()
