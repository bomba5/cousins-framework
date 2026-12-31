"""Configuration seam: identity, ports, and operator profile.

Everything operator-specific or instance-specific is configuration; the
framework is code. A cousin's identity lives in <home>/cousin.toml. The
operator is optional by design - the null profile is "no operator", never
a defaulted human being.
"""
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path


class MissingConfigError(Exception):
    """Required configuration is absent. Fail loud: a silent fallback here
    becomes somebody's home directory or somebody's name in a log."""


# The effort levels an agent command's {effort} placeholder may render;
# the memory scopes a cousin may declare; the model catalogue the
# console's spawn dialog offers when config/harness.toml [agent] names
# none. The catalogue is a convenience list for a dialog, not a
# default that ever reaches an agent: a {model} placeholder with no
# value configured anywhere is a spawn error (cousin_lib.spawn).
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
# What a thinking block shows: the model's reasoning as a summary, or nothing
# but the short notes it writes between tool calls. The billing is the same.
THINKING_DISPLAYS = ("summarized", "omitted")
MEMORY_SCOPES = ("private", "shared")
# Retired scope names, still read so an older cousin.toml keeps working:
# "both" behaved exactly like "shared" (may nominate to the shared tier)
# and every cousin always keeps its private memory, so the name promised
# a difference that never existed.
RETIRED_SCOPES = {"both": "shared"}


def normalize_scope(value):
    """A scope as stored today: a retired name maps to its successor."""
    return RETIRED_SCOPES.get(value, value)
# The spawn dialog's catalogue when config/harness.toml [agent] sets no
# `models`. Each id was accepted by the agent CLI; the [1m] ids are the
# 1M-context variants. The first entry is the fallback default.
DEFAULT_MODELS = ("claude-opus-5-6", "claude-opus-5-5", "claude-opus-5", "claude-opus-5[1m]",
                  "claude-fable-5-2", "claude-fable-5-1",
                  "claude-sonnet-5-6", "claude-sonnet-5-5", "claude-sonnet-5", "claude-sonnet-5[1m]",
                  "claude-haiku-5-5", "claude-haiku-4-5-20251001")


def _check_effort(value, where):
    if value is not None and value not in EFFORT_LEVELS:
        raise MissingConfigError(
            "%s must be one of %s, got %r"
            % (where, ", ".join(EFFORT_LEVELS), value))
    return value


@dataclass
class CousinConfig:
    home: Path
    slug: str
    name: str
    chat_port: int | None
    operator_name: str | None
    chat_host: str | None = None
    peer_visible: bool = True
    tmux_session: str = ""
    memory_scope: str = "private"
    heartbeat_seconds: int = 3600
    type: str = "cousin"
    flip_at: str | None = None
    proactive_recall: bool = True
    recall_keyword_only: bool = False
    model: str | None = None
    effort: str | None = None

    @classmethod
    def load(cls, home):
        home = Path(home)
        toml_path = home / "cousin.toml"
        if not toml_path.is_file():
            raise MissingConfigError("no cousin.toml under %s" % home)
        data = tomllib.loads(toml_path.read_text())
        cousin = data.get("cousin", {})
        slug = cousin.get("slug")
        if not slug:
            raise MissingConfigError("cousin.slug missing in %s" % toml_path)
        runtime = data.get("runtime", {})
        model = runtime.get("model")
        effort = _check_effort(runtime.get("effort"),
                               "runtime.effort in %s" % toml_path)
        return cls(
            home=home,
            slug=slug,
            name=cousin.get("name", slug.capitalize()),
            chat_port=data.get("chat", {}).get("port"),
            operator_name=data.get("operator", {}).get("name"),
            chat_host=data.get("chat", {}).get("host"),
            peer_visible=bool(cousin.get("peer_visible", True)),
            tmux_session=data.get("chat", {}).get("tmux_session", slug),
            memory_scope=normalize_scope(
                data.get("memory", {}).get("scope", "private")),
            heartbeat_seconds=int(
                data.get("heartbeat", {})
                .get("context_beat_seconds", 3600)),
            type=cousin.get("type", "cousin"),
            flip_at=data.get("lifecycle", {}).get("flip_at"),
            proactive_recall=bool(
                data.get("memory", {}).get("proactive_recall", True)),
            recall_keyword_only=bool(
                data.get("memory", {}).get("recall_keyword_only", False)),
            model=str(model) if model is not None else None,
            effort=effort,
        )

    @classmethod
    def from_env(cls):
        home = os.environ.get("COUSIN_HOME")
        if not home:
            raise MissingConfigError(
                "COUSIN_HOME is not set; every cousin process runs with its "
                "home in the environment"
            )
        return cls.load(home)

    def require_chat_port(self):
        if self.chat_port is None:
            raise MissingConfigError(
                "chat.port missing in %s" % (self.home / "cousin.toml")
            )
        return self.chat_port


class FrameworkConfig:
    """An install's shared layout. The filesystem is the registry: a cousin
    exists iff cousins/<slug>/cousin.toml exists under the root. No service
    has to be running for the fleet to be enumerable."""

    def __init__(self, root):
        # Absolute from the start: the root is written into files the
        # agent reads from the cousin home (.mcp.json, hook commands),
        # where a relative root such as "." names the wrong directory.
        # abspath, not resolve: a symlinked checkout keeps its name.
        self.root = Path(os.path.abspath(root))

    @classmethod
    def from_env(cls):
        """The root from the environment alone: FRAMEWORK_ROOT, else the
        root a COUSIN_HOME names (see root_from_home). Library code and
        daemons use this; a person's command uses resolve()."""
        root = os.environ.get("FRAMEWORK_ROOT") or cls._root_from_env_home()
        if not root:
            raise MissingConfigError(
                "FRAMEWORK_ROOT is not set and COUSIN_HOME does not name a"
                " cousin home under a root; the framework root locates the"
                " cousin registry and shared configuration"
            )
        return cls(root)

    @classmethod
    def resolve(cls, flag_value=None, *, cwd_fallback=False):
        """The one root-discovery rule every entry point uses: an
        explicit --root flag wins, else FRAMEWORK_ROOT, else the root
        COUSIN_HOME names (a cousin's own shell may carry only its
        home; see root_from_home), else - for a command a person types
        (cwd_fallback) - the working directory when it is a checkout
        (see looks_like_checkout), else a loud error naming the
        channels. Sharing it is what keeps two commands from
        disagreeing about how to be told the same fact - a
        disagreement an adopter finds by failing, not by --help.
        Library code never passes cwd_fallback: a daemon's working
        directory is not a statement about which install it serves."""
        root = (flag_value or os.environ.get("FRAMEWORK_ROOT")
                or cls._root_from_env_home())
        if not root and cwd_fallback and cls.looks_like_checkout(
                os.getcwd()):
            root = os.getcwd()
        if not root:
            raise MissingConfigError(
                "no framework root; pass --root <checkout>, set "
                "FRAMEWORK_ROOT (or COUSIN_HOME to a cousin home under "
                "the root), or run from inside the checkout. The "
                "root locates the cousin registry and config/ "
                "(typically the checkout itself)."
            )
        return cls(root)

    @classmethod
    def for_command(cls, flag_value=None):
        """resolve(flag_value, cwd_fallback=True) for a command a person
        types, with the answer exported as FRAMEWORK_ROOT. The library
        code under a command reads the root with from_env(); exporting
        what resolve() found keeps the two from disagreeing, so a
        command run from inside the checkout works all the way down
        instead of failing in a helper that never saw the working
        directory. The command owns its process environment, so the
        export is its to make. Raises MissingConfigError with the one
        message resolve() gives; the entry point prints it and exits 2."""
        framework = cls.resolve(flag_value, cwd_fallback=True)
        os.environ["FRAMEWORK_ROOT"] = str(framework.root)
        return framework

    @staticmethod
    def root_from_home(home):
        """The root a cousin home implies, or None. Homes live at
        <root>/cousins/<slug>; the grandparent counts as the root only
        when it holds a config/ directory, so an arbitrary directory
        that happens to be called cousins/ names nothing."""
        if not home:
            return None
        home = Path(os.path.abspath(home))
        root = home.parent.parent
        if home.parent.name == "cousins" and (root / "config").is_dir():
            return root
        return None

    @classmethod
    def _root_from_env_home(cls):
        return cls.root_from_home(os.environ.get("COUSIN_HOME"))

    @staticmethod
    def looks_like_checkout(directory):
        """A directory holding templates/cousin-CLAUDE.template.md and a
        config/ directory: the shape of a framework checkout."""
        d = Path(directory)
        return ((d / "templates" / "cousin-CLAUDE.template.md").is_file()
                and (d / "config").is_dir())

    def list_cousins(self):
        base = self.root / "cousins"
        rows = []
        if not base.is_dir():
            return rows
        for entry in sorted(base.iterdir()):
            if (entry / "cousin.toml").is_file():
                rows.append(CousinConfig.load(entry))
        return rows

    def agent_defaults(self):
        """config/harness.toml [agent]; see agent_config."""
        return agent_config(self.root)


def _read_harness_toml(root):
    path = Path(root) / "config" / "harness.toml"
    if not path.exists():
        return None
    try:
        return tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as err:
        raise MissingConfigError("config/harness.toml is unusable: %s" % err)


DEFAULT_FLIP_AT = "04:00"
_NEVER = ("never", "off", "none", "no", "")


def parse_flip_at(value, where):
    """(hour, minute) from "HH:MM". MissingConfigError on anything else,
    because a flip time that does not parse silently means no flip."""
    try:
        hour, minute = (int(part) for part in str(value).split(":"))
    except (TypeError, ValueError):
        raise MissingConfigError(
            "%s must be a time as HH:MM, got %r" % (where, value))
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise MissingConfigError(
            "%s must be a time as HH:MM, got %r" % (where, value))
    return hour, minute


def default_flip_at(root):
    """The install's daily flip time for cousins that do not set one:
    config/harness.toml `default_flip_at`, else DEFAULT_FLIP_AT. The
    built-in default is deliberate - a cousin nobody configured still
    flips, because the failure mode of not flipping is invisible."""
    data = _read_harness_toml(root) or {}
    value = data.get("default_flip_at")
    if value is None:
        return DEFAULT_FLIP_AT
    if str(value).strip().lower() in _NEVER:
        return None
    parse_flip_at(value, "config/harness.toml default_flip_at")
    return str(value)


def flip_time(config, root=None):
    """When this cousin flips daily, as "HH:MM", or None when it never
    does. Its own [lifecycle] flip_at wins, "never" is the explicit
    opt-out, a worker never flips, and anything else takes the install
    default. Resolving it here rather than reading config.flip_at is
    what makes the default reach a cousin whose file predates it."""
    if config.type == "worker":
        return None
    own = config.flip_at
    if own is not None:
        if str(own).strip().lower() in _NEVER:
            return None
        parse_flip_at(own, "lifecycle.flip_at in %s/cousin.toml"
                           % config.home)
        return str(own)
    if root is None:
        root = FrameworkConfig.root_from_home(config.home)
    return default_flip_at(root)


def agent_config(root):
    """config/harness.toml [agent]: the install-wide `default_model` and
    `default_effort` an agent command's {model} and {effort}
    placeholders fall back to when the cousin's [runtime] sets none,
    and `models`, the catalogue the console's spawn dialog offers.
    Absent file or table: both defaults None, the built-in catalogue.
    A default_effort outside the levels or a models value that is not
    a list of strings is loud, like the rest of the file."""
    data = _read_harness_toml(root) or {}
    agent = data.get("agent") or {}
    if not isinstance(agent, dict):
        raise MissingConfigError(
            "config/harness.toml [agent] must be a table")
    models = agent.get("models")
    if models is None:
        models = list(DEFAULT_MODELS)
    elif (not isinstance(models, list)
          or not all(isinstance(m, str) and m for m in models)):
        raise MissingConfigError(
            "config/harness.toml [agent] models must be a list of"
            " model names, got %r" % (models,))
    model = agent.get("default_model")
    return {
        "default_model": str(model) if model is not None else None,
        "default_effort": _check_effort(
            agent.get("default_effort"),
            "config/harness.toml [agent] default_effort"),
        "models": list(models),
    }


def commit_attribution(root, agent_table=None):
    """Whether a commit or pull request this cousin makes carries Claude
    Code's own injected attribution (a Co-Authored-By trailer, a
    "Generated with Claude Code" line): config/harness.toml [agent]
    commit_attribution sets the install default; a cousin's own
    cousin.toml [agent] commit_attribution overrides it - pass that
    table as `agent_table`, read the same way runner/main.py's
    `_agent_table` and runner/sdk.py's `_agent_value` already read it.
    Unset anywhere: True, which keeps the CLI's stock behaviour - the
    framework is public and does not impose one operator's attribution
    policy on every install. Set but not a real boolean, at either
    level: MissingConfigError naming the file, the key and the value -
    bool() coerces "false" (the string) to True, and a value that loud
    a mistake must never silently win."""
    agent_table = agent_table or {}
    if "commit_attribution" in agent_table:
        own = agent_table["commit_attribution"]
        if not isinstance(own, bool):
            raise MissingConfigError(
                "cousin.toml [agent] commit_attribution must be true or"
                " false, got %r" % (own,))
        return own
    data = _read_harness_toml(root) or {}
    agent = data.get("agent") or {}
    if not isinstance(agent, dict):
        raise MissingConfigError(
            "config/harness.toml [agent] must be a table")
    if "commit_attribution" in agent:
        install = agent["commit_attribution"]
        if not isinstance(install, bool):
            raise MissingConfigError(
                "config/harness.toml [agent] commit_attribution must be"
                " true or false, got %r" % (install,))
        return install
    return True


def thinking_display(root, agent_table=None):
    """What a cousin's thinking blocks show on the sdk kind: a cousin's own
    cousin.toml [agent] thinking_display, else config/harness.toml [agent]
    thinking_display, else "summarized", so the reasoning pane has something
    to read. A value outside THINKING_DISPLAYS at either level is loud, as
    commit_attribution's is."""
    agent_table = agent_table or {}
    if "thinking_display" in agent_table:
        return _check_thinking_display(agent_table["thinking_display"],
                                       "cousin.toml [agent] thinking_display")
    data = _read_harness_toml(root) or {}
    agent = data.get("agent") or {}
    if not isinstance(agent, dict):
        raise MissingConfigError(
            "config/harness.toml [agent] must be a table")
    if "thinking_display" in agent:
        return _check_thinking_display(agent["thinking_display"],
                                       "config/harness.toml [agent] thinking_display")
    return THINKING_DISPLAYS[0]


# What the agent CLI brings into a session of its own accord, as [agent]
# keys (cli_extras): each one's built-in default is the CLI's stock.
CLI_EXTRAS = {"connectors": True, "bundled_skills": True, "tools_off": []}
_TOOL_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
# The framework's own server: without its tools a cousin cannot reply.
_OWN_TOOLS = "mcp__cousin"


def cli_extras(root, agent_table=None):
    """{"connectors", "bundled_skills", "tools_off"}: what the agent CLI
    brings into an sdk cousin's session beside the framework's own part,
    each read again on every call of that session.

    connectors: the claude.ai connectors of the login (mail, calendar,
    drive). bundled_skills: the skills the CLI ships with; the cousin's own
    load either way. tools_off: tools left out of the session by name.
    Each key alone: the cousin's own cousin.toml [agent] value, else
    config/harness.toml [agent]'s, else CLI_EXTRAS. A bad value at either
    level is loud (MissingConfigError), as commit_attribution's is."""
    own = agent_table or {}
    install = {}
    if not all(key in own for key in CLI_EXTRAS):   # a cousin that sets all three needs no file
        install = (_read_harness_toml(root) or {}).get("agent") or {}
    if not isinstance(install, dict):
        raise MissingConfigError("config/harness.toml [agent] must be a table")
    out = {}
    for key, default in CLI_EXTRAS.items():
        if key in own:
            out[key] = check_cli_extra(key, own[key], "cousin.toml [agent] " + key)
        elif key in install:
            out[key] = check_cli_extra(key, install[key], "config/harness.toml [agent] " + key)
        else:
            out[key] = list(default) if isinstance(default, list) else default
    return out


def check_cli_extra(key, value, where):
    """One of cli_extras' values, or MissingConfigError naming `where`.
    tools_off comes back sorted with each name once, so the CLI is started
    the same way however the list was written. A permission rule
    ("Bash(git *)") is no name: policy.toml denies calls, this list leaves
    a tool out."""
    if key != "tools_off":
        if not isinstance(value, bool):
            raise MissingConfigError("%s must be true or false, got %r" % (where, value))
        return value
    if not isinstance(value, list) or not all(isinstance(n, str) for n in value):
        raise MissingConfigError("%s must be a list of tool names, got %r" % (where, value))
    for name in value:
        if not _TOOL_NAME.fullmatch(name):
            raise MissingConfigError("%s: %r is not a tool name" % (where, name))
        if name == _OWN_TOOLS or name.startswith(_OWN_TOOLS + "__"):
            raise MissingConfigError("%s: %s is the framework's own, and a cousin needs it"
                                     % (where, name))
    return sorted(set(value))


# When a call the model waits on moves to the background, in seconds, as
# [agent] keys (background_after). The agent CLI hands a message that comes
# mid-turn to the model only when every call of the running step is over, so
# this bounds how long a person waits behind one slow command or tool.
BACKGROUND_AFTER = {"background_commands_after_s": 30, "background_tools_after_s": 30}
BACKGROUND_AFTER_MIN, BACKGROUND_AFTER_MAX = 5, 600
# The agent CLI's own switches for it, which the sdk runner sets
# (sdk._background_env) and runner.main removes from what it inherits.
BACKGROUND_ENV = ("CLAUDE_CODE_AUTO_BACKGROUND_TIMEOUT_MS", "CLAUDE_AUTO_BACKGROUND_TASKS",
                  "CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS")


def background_after(root, agent_table=None):
    """{"background_commands_after_s", "background_tools_after_s"}: how long
    an sdk cousin's shell command, and its MCP tool call, runs in front of
    the model before the CLI moves it to the background, where it runs on
    and reports its result later. 0 sets no limit here: an MCP call is then
    never moved, a command by the CLI's own rule, when its timeout runs out
    (two minutes unless the call sets another). Each key alone: the cousin's own cousin.toml [agent] value, else config/harness.toml
    [agent]'s, else BACKGROUND_AFTER. A bad value at either level is loud
    (MissingConfigError), as commit_attribution's is."""
    own = agent_table or {}
    install = {}
    if not all(key in own for key in BACKGROUND_AFTER):
        install = (_read_harness_toml(root) or {}).get("agent") or {}
    if not isinstance(install, dict):
        raise MissingConfigError("config/harness.toml [agent] must be a table")
    out = {}
    for key, default in BACKGROUND_AFTER.items():
        if key in own:
            out[key] = check_background_after(own[key], "cousin.toml [agent] " + key)
        elif key in install:
            out[key] = check_background_after(install[key], "config/harness.toml [agent] " + key)
        else:
            out[key] = default
    return out


def check_background_after(value, where):
    """One of background_after's values, or MissingConfigError naming
    `where`."""
    if isinstance(value, bool) or not isinstance(value, int) \
            or value != 0 and not BACKGROUND_AFTER_MIN <= value <= BACKGROUND_AFTER_MAX:
        raise MissingConfigError("%s must be 0 (no limit) or a whole number of seconds from %d to %d,"
                                 " got %r" % (where, BACKGROUND_AFTER_MIN, BACKGROUND_AFTER_MAX,
                                              value))
    return value


def _check_thinking_display(value, where):
    if value not in THINKING_DISPLAYS:
        raise MissingConfigError("%s must be one of %s, got %r"
                                 % (where, ", ".join(THINKING_DISPLAYS), value))
    return value


def harness_config(root):
    """config/harness.toml: where the agent harness keeps this install's
    session transcripts and its own auto-memory directory, settings_file,
    the harness's own settings JSON that `cousin-mcp approve` edits, and
    host_label, the name the login message gives this host (absent: the
    hostname). Absent file: None (transcript mining, the harness memory
    collection and scripted MCP approval are all off). Unparsable: loud,
    because it was promised. Path values are templates; expand them per
    cousin with expand_harness_path. The keys 2.0.0 removed
    (removed_keys.HARNESS_KEYS, attention_patterns and
    flip_when_transcript_mb among them) are neither read nor refused
    here, whatever their value."""
    data = _read_harness_toml(root)
    if data is None:
        return None
    label = data.get("host_label")
    if label is not None and (not isinstance(label, str) or not label.strip()):
        raise MissingConfigError(
            "config/harness.toml host_label must be a non-empty string, got %r" % (label,))
    return {"transcripts_dir": data.get("transcripts_dir"),
            "auto_memory_dir": data.get("auto_memory_dir"),
            "settings_file": data.get("settings_file"),
            "host_label": label}


def expand_harness_path(template, home):
    """Expand a harness.toml path template for one cousin home. {home}
    is the home verbatim; {home_encoded} is the harness's project-dir
    encoding of it: every character that is not an ASCII letter or digit
    becomes '-' (Claude Code's own), so /a/b -> -a-b and
    /tmp/x_/w.v2 -> -tmp-x--w-v2. A leading ~ is the user's home, as the
    shell would read it."""
    home = Path(home)
    encoded = re.sub(r"[^A-Za-z0-9]", "-", str(home))
    return Path(template.replace("{home_encoded}", encoded)
                        .replace("{home}", str(home))).expanduser()


def read_session_id(home):
    """The session id persisted in a cousin's `cousin.toml` [runtime],
    or "" when none was ever written (a hand-made cousin, or a first
    flip). Written by the flip AFTER the respawn, so a reader inside a
    just-started session can beat the write and see the previous
    generation's id."""
    try:
        data = tomllib.loads((Path(home) / "cousin.toml").read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return ""
    return str((data.get("runtime") or {}).get("session_id") or "")
