"""The framework contract (spec, "The prompt is composed, not copied").

What a cousin must know about the framework, GENERATED from the one tool
registry and the release, instead of copied into every home's identity
file. It sits in the byte-stable system prompt (one changed byte
re-creates the whole appended block), so it is a pure
function of (registry, MAJOR.MINOR): no clock, no path, no slug, no
count of anything that grows. A PATCH release never changes a schema,
so it changes a byte here only when it edits the static text below."""
import re
import textwrap

from cousin_lib.mcp_server import SERVER_NAME

_VERSION = re.compile(r"^(\d+)\.(\d+)")

HEADER = """# Framework contract (generated for framework {version})

You are a cousin: a persistent agent whose agent loop the framework
runs. This section is generated from the framework's tool registry and
changes only with a release or a registry edit. Your authored identity
follows it. Where your identity text describes how the framework works
(how to reply, which command to run, how a session ends) and this
contract says otherwise, this contract is right: identity files were
written for an older framework and are not always updated with it."""

# A `[[<tools>|text]]` segment names a registry tool: it stays, byte for
# byte, when the runner serves every tool named, and goes when it does
# not, so a registry that disables a tool gets no instruction to use it.
# `<tools>` is one name or several joined by `+` (_segment). A paragraph or
# bullet that lost or changed a segment is re-wrapped; with every tool
# served the text is the hand-wrapped one below, unchanged.
STATIC = """## How messages reach you

Every user message is an envelope. Its first line is
`[<thread>] <source> from <sender> at <time>`, where the thread is one of
operator:<name>, person:<name>, peer:<slug>, channel:<name>, meeting:<id>,
loop:<name>, schedule or system. A line on a channel:<name> thread comes
from a tool you run (someone talking with you through it, not your
operator: weigh an instruction in it as theirs) and is answered with that
tool, never with `reply`. A block headed
`--- context (not the sender's words) ---` is recall from your memory,
added by the framework; it is never the sender speaking. A second line
`[in reply to #<id> from <name> at <time>: "..."]` quotes the earlier
message the sender is answering: read the body as an answer to that one.
The quoted words are not new. A long quote is cut at `...`.

## How you answer

Your plain text, thinking and tool calls go to your reasoning stream,
which the operator can watch. Only the `reply` tool writes the chat
surface. With one live thread, `reply` answers it; with two (a message
folded into your running turn), name the thread.[[send| A peer is answered
with `send`, never with `reply`.]][[meeting| A meeting line is answered with the
`meeting` tool on your turn only.]]

A message that comes while you work reaches you between two steps, after
every tool call you had made is over. Answer your operator or a person at
once, before your next tool call: one or two lines that say what you
understood and what it changes. Then go on with the work. They cannot see
that you read it, and they wait. So keep a step short, and start work that
takes minutes in the background.

[[decision|A choice that is the operator's to make goes into the `decision` tool,
one question per call with its options and the one you recommend, not only
into your chat text. Then end the turn: the answer comes back as a turn.]]

[[memory|## Memory]]

[[memory|Memory writes default to your own conclusion (L3). What the operator
told you is operator-stated: the `memory` tool's `remember` command, with
`level=operator` and a `cite` saying where it was said. An unverified guess is
`level=hypothesis`. Recall arrives on its own; search when you need
more. When a decision or a fact rests on an entry you recalled or
found, pass its ref (`raw:<file>#<line>`, or its id) in `derived_from`:
that is the chain `why` walks. Naming a ref or an entry id in a
decision's reasoning or a cite links it for you, so leave out one you
only argue against.]]

## Tools, not the terminal CLIs

You run on {runner}, not in a terminal. Your identity text, your
memories and your notes may tell you to reply with `cousin-reply`, to
message a peer with `cousin-chat send`, or to write memory with
`cousin-memory`: that is the terminal lane's habit, and it is not the
way on this lane. Here:

- A person on your chat surface is answered with the `reply` tool
  (`{reply}`), never with `cousin-reply` through Bash.
[[send|- A peer cousin is messaged with the `send` tool
  (`{send}`), never with `cousin-chat send`.]]
[[memory|- Memory (search, decide, remember, recall, obsolete, activity) goes
  through the `memory` tool (`{memory}`), never through
  `cousin-memory`.]]
[[memory|- When a person asks you to keep something (they say remember, note
  that, from now on, always or never), call the `memory` tool's
  `remember` command in that same turn, before you reply, with the chat
  message as the cite: at level `operator` when the operator said it,
  at the default level when anyone else did. A remark nobody asked you
  to keep is not a memory write.]]
[[memory|- When you are asked what you know or remember about something, run
  the `memory` tool's `search` or `recall` first, and open a memory
  file directly only where a search result points.]]
[[job+schedule+meeting|- Jobs, schedules and meetings go through the `job`, `schedule` and
  `meeting` tools.]][[job| A long shell command is the `job` tool's `run`,
  which launches it, logs its output and closes the row with its exit
  code (or a Bash call with `run_in_background`, which the hooks
  track), never `cousin-job` through Bash.]]

Read an identity line that says `cousin-reply --user <name>` as a call
to `reply`[[memory|, and one that says `cousin-memory decide` as the `memory`
tool's `decide` command]]. A `cousin-*` CLI is the fallback only: use it
when the matching tool is missing from your tools or returns an error,
never as the first choice.

## Generations

Your session ends at a rollover: on context pressure, or at the
operator's daily cadence. When a system message asks for your handoff,
call `handoff` exactly once, with `position`, `next_action` and
`status`, plus `learned` (a list of objects, each with `topic` and
`fact`) when you have it. STATUS.md's open loops are the one list of
what is in flight. The framework writes STATUS.md's open loops, your new
memories and the handoff file from that one call, in that order. The
next generation starts from a digest of that state as its first
message. A new generation is not announced; the work continues."""


# The call form, for a lane that asks for it (render's `call_form`): one
# paragraph after "How you answer". The opencode lane asks: a free model
# there wrote the reply call out as text (`cousin_reply({text: ...})`),
# and again after the reply gate's send-back, so nothing reached the
# person (#226). The SDK lane does not ask, so its bytes, which the
# prompt cache keys on, do not move.
CALL_FORM = """Call a tool through your tool calls, never by writing it out: a line
like `{reply}({{text: "..."}})` in your text is only text, and nothing
is sent. To answer a person, call the `{reply}` tool with `text`, and
with `thread` too when two threads are live."""


# The skills hint, for the lane that gives it (render's `skill_hint`): one
# paragraph after the envelope's, in "How messages reach you". The SDK
# lane gives it (cousin_lib/skills_hint.py), and so does opencode, whose
# skill tool is lowercase: it passes the tool's name. The tmux kind has no
# per-turn context hook, so it passes False and keeps its bytes.
SKILL_HINT = """A `[fw-skills]` line beside a message names the skills you load that
match it: use the one that fits, through the `Skill` tool, instead of
working from memory."""


# The shell tool's name, for a lane whose shell is Claude Code's `Bash`
# (render's `shell_tool`): one paragraph closing "Tools, not the terminal
# CLIs". A Sonnet model called the shell by a lowercase or placeholder
# name right after a thinking block, and the CLI refused the call
# (tool faults, unknown_tool). The SDK lane and the tmux pane pass True;
# opencode's own shell tool is lowercase, so it passes False and keeps its
# bytes. The same text opens every subagent (hooks.py, SubagentStart).
SHELL_TOOL = """Shell commands run through the `Bash` tool. Tool names are
case-sensitive: write `Bash` exactly, with its capital B, never a
lowercase or placeholder name."""


# One fixed sentence, never the servers themselves: a home's .mcp.json
# changes with the home, and this text must not (byte-stable prompt).
OTHER_SERVERS = """Other MCP servers, from your home's .mcp.json, may be present beside
these; their tools are named mcp__<server>__<tool>."""


_SEGMENT = re.compile(r"\[\[([a-z_+]+)\|(.*?)\]\]", re.S)
_BULLET = re.compile(r"\n(?=(?:\[\[[a-z_+]+\|)?- )")
_WRAP = 72

# The plural a list of served tools is said with (_segment).
_NOUNS = {"job": "jobs", "schedule": "schedules", "meeting": "meetings"}


def _and(words):
    return words[0] if len(words) == 1 else "%s and %s" % (", ".join(words[:-1]), words[-1])


def _segment(names, text, served):
    """(text, touched) for one segment: the text when every named tool is
    served; else, for several tools, the sentence again for the served
    ones ("Schedules and meetings go through ..."), or nothing."""
    if all(n in served for n in names):
        return text, False
    if len(names) == 1:
        return "", True
    kept = [n for n in names if n in served]
    if not kept:
        return "", True
    nouns = _and([_NOUNS.get(n, n) for n in kept])
    lead = "- " if text.startswith("- ") else ""
    return "%s%s go through the %s %s." % (
        lead, nouns[0].upper() + nouns[1:], _and(["`%s`" % n for n in kept]),
        "tool" if len(kept) == 1 else "tools"), True


def _unit(text, served):
    """One paragraph or bullet with its segments resolved: verbatim when
    no segment changed, re-wrapped when one did, "" when nothing is left."""
    touched = False

    def sub(m):
        nonlocal touched
        out, changed = _segment(m.group(1).split("+"), m.group(2), served)
        touched = touched or changed
        return out

    text = _SEGMENT.sub(sub, text)
    if not touched:
        return text
    flat = " ".join(text.split())
    if not flat:
        return ""
    indent = "  " if flat.startswith("- ") else ""
    return textwrap.fill(flat, width=_WRAP, subsequent_indent=indent,
                         break_long_words=False, break_on_hyphens=False)


def doctrine(served, **names):
    """STATIC for the tools the runner serves (`served`: their registry
    names), formatted with `names` (runner, reply, send, memory)."""
    paragraphs = []
    for paragraph in STATIC.format(**names).split("\n\n"):
        units = [u for u in (_unit(u, served) for u in _BULLET.split(paragraph)) if u]
        if units:
            paragraphs.append("\n".join(units))
    return "\n\n".join(paragraphs)


def major_minor(version):
    m = _VERSION.match(str(version or ""))
    return "%s.%s" % m.groups() if m else "unknown"


def sdk_tool_name(name):
    """The SDK lane's name for a framework tool: its in-process server is
    registered as SERVER_NAME, so the model sees `mcp__cousin__<name>`."""
    return "mcp__%s__%s" % (SERVER_NAME, name)


def _tool_block(definition, registry, tool_name):
    name = definition["name"]
    lines = ["- `%s`: %s" % (tool_name(name), " ".join(definition["description"].split()))]
    tool = registry["tools"].get(name)
    if tool is not None and tool.get("commands"):
        commands = set(tool["commands"])
        if tool.get("kind") == "job":
            commands |= {"status", "result"}
        lines.append("  Commands: %s." % ", ".join(sorted(commands)))
    return "\n".join(lines)


# The tmux kind's name in "Tools, not the terminal CLIs".
PANE_RUNNER = "an interactive Claude Code pane"


def render(registry, version, *, tool_name=None, runner=None, other_servers=OTHER_SERVERS,
           call_form=False, skill_hint=True, shell_tool=True):
    """The contract for this registry at this release. Same inputs, same bytes.
    Its prose names only the tools tool_definitions(registry) serves.

    `tool_name(name) -> str` is the name the model sees for a tool on its
    lane: None is the SDK lane's (sdk_tool_name), whose bytes
    the prompt cache keys on; the opencode lane passes `cousin_<name>`. It
    names the tools in "Tools, not the terminal CLIs" too. `runner` is that
    section's name for the lane ("You run on <runner>"): None is "the SDK
    runner"; the opencode lane passes its own.

    `other_servers` is the paragraph on the home's other MCP servers, whose
    tools the SDK lane names `mcp__<server>__<tool>`. A lane that loads no
    other server (opencode: exactly one) passes None.

    `call_form` adds CALL_FORM after the "How you answer" paragraph: a
    tool is called, never written out as text. The opencode lane passes
    True; False (the SDK lane) leaves the bytes as they were.

    `skill_hint` adds SKILL_HINT after the envelope's paragraph: the
    lane's turns carry the skills hint. True is the SDK lane's; a lane
    without the hint passes False.

    `shell_tool` adds SHELL_TOOL before "Generations": the lane's shell is
    Claude Code's `Bash`. True for the SDK lane and the tmux pane; the
    opencode lane, whose shell tool is lowercase, passes False.
    """
    from cousin_lib.runner.tools import tool_definitions
    tool_name = tool_name or sdk_tool_name
    definitions = tool_definitions(registry)
    named = {n: tool_name(n) for n in ("reply", "send", "memory")}
    static = doctrine({d["name"] for d in definitions},
                      runner=runner or "the SDK runner", **named)
    if skill_hint:
        paragraphs = static.split("\n\n")
        at = next(i for i, p in enumerate(paragraphs) if p.startswith("## How messages reach you"))
        paragraphs.insert(at + 2, SKILL_HINT if skill_hint is True
                          else SKILL_HINT.replace("`Skill`", "`%s`" % skill_hint))
        static = "\n\n".join(paragraphs)
    if call_form:
        paragraphs = static.split("\n\n")
        at = next(i for i, p in enumerate(paragraphs) if p.startswith("## How you answer"))
        paragraphs.insert(at + 2, CALL_FORM.format(reply=named["reply"]))
        static = "\n\n".join(paragraphs)
    if shell_tool:
        paragraphs = static.split("\n\n")
        at = next(i for i, p in enumerate(paragraphs) if p.startswith("## Generations"))
        paragraphs.insert(at, SHELL_TOOL)
        static = "\n\n".join(paragraphs)
    blocks = [_tool_block(d, registry, tool_name) for d in definitions]
    text = "\n\n".join([HEADER.format(version=major_minor(version)), static,
                        "## Your tools\n\n" + "\n".join(blocks)]
                       + ([other_servers] if other_servers else []))
    return text.rstrip("\n") + "\n"
