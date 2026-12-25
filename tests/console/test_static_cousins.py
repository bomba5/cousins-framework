"""The cousins view, the chat header and the shared cousin tag, pinned
by text: the console compiles its JSX in the browser, so these tests
read the files the way the spec-coherence tests do and hold the
surface the operator compared against the source console.
"""
import json
import pathlib
import re
import shutil
import subprocess
import unittest

_STATIC = pathlib.Path(__file__).resolve().parents[2] / "cousin_lib" \
    / "console_static"


def _read(name):
    return (_STATIC / name).read_text(encoding="utf-8")


def _component(text, name):
    """The source of one top-level `function <name>(` up to the next
    top-level function, so a check cannot pass on another component."""
    start = text.index("function %s(" % name)
    rest = text[start + 1:]
    m = re.search(r"^function \w+\(", rest, re.M)
    return text[start:start + 1 + (m.start() if m else len(rest))]


class SpawnDialog(unittest.TestCase):
    """The spawn dialog offers model, effort, heartbeat and memory
    scope, reading its catalogue and defaults from GET
    /api/spawn/options and sending the four fields the spawn route
    takes; it carries no catalogue of its own."""

    def setUp(self):
        self.src = _component(_read("cousins.jsx"), "SpawnModal")

    def test_reads_the_catalogue_and_defaults_from_the_options_route(self):
        self.assertIn("/api/spawn/options", self.src)
        for key in ("default_model", "default_effort", "default_heartbeat",
                    "default_memory_scope"):
            self.assertIn(key, self.src, key)

    def test_sends_the_four_runtime_fields(self):
        body = self.src[self.src.index("const body"):]
        for field in ("model", "effort", "heartbeat", "memory_scope"):
            self.assertRegex(body, r"body\.%s\s*=" % field, field)

    def test_offers_the_fields_from_options_not_a_catalogue_of_its_own(self):
        self.assertRegex(self.src, r'label="model"')
        self.assertRegex(self.src, r'label="effort"')
        self.assertRegex(self.src, r'label="heartbeat')
        self.assertRegex(self.src, r'label="memory scope"')
        self.assertIn("radio-row", self.src)
        self.assertRegex(self.src, r"\.models\s*\|\|")
        self.assertRegex(self.src, r"\.efforts\s*\|\|")
        self.assertRegex(self.src, r"\.memory_scopes\s*\|\|")
        # No vendor names, no hard-coded level list to drift from the API.
        self.assertNotRegex(self.src, r'\[\s*"low"\s*,')


class SpawnDialogLane(unittest.TestCase):
    """Audit defect 2: the spawn route takes `runner` and `account` and the
    dialog sends them. The kinds, the accounts (with the kinds each runs
    on) and the keys each lane reads come from GET /api/spawn/options;
    the dialog names no runner kind of its own."""

    def setUp(self):
        self.src = _component(_read("cousins.jsx"), "SpawnModal")

    def test_sends_runner_and_account(self):
        body = self.src[self.src.index("const body"):]
        self.assertRegex(body, r"body\.runner\s*=")
        self.assertRegex(body, r"body\.account\s*=")

    def test_the_catalogue_is_the_servers(self):
        self.assertRegex(self.src, r"\.runners\s*\|\|")
        self.assertRegex(self.src, r"\.accounts\s*\|\|")
        self.assertIn("lane_keys", self.src)
        self.assertIn("lanes || []).includes(runner)", self.src)
        self.assertRegex(self.src, r'label="lane"')
        self.assertRegex(self.src, r'label="account"')
        for kind in ('"sdk"', '"fake"', '"opencode"', '"tmux"'):
            self.assertNotIn(kind, self.src, kind)

    def test_the_default_lane_is_preselected_and_sent(self):
        # the server's default_runner (COUSIN_DEFAULT_RUNNER, else sdk)
        # is preselected and sent, never a literal; nothing is sent before
        # the options have named it; the legacy lane is not offered
        body = self.src[self.src.index("const body"):]
        self.assertIn("setRunner(r => r || d.default_runner", self.src)
        self.assertIn("body.runner = runner || options.default_runner;", body)
        self.assertIn("const valid = options &&", self.src)
        self.assertNotIn('"tmux-legacy"', self.src)
        self.assertNotIn("tmux_lane", self.src)

    def test_the_accounts_fetched_list_for_the_lane_goes_first(self):
        self.assertIn("(chosen.models_by_lane || {})[runner]", self.src)
        self.assertIn("fetched.length ? fetched : (chosen.models || [])", self.src)
        self.assertIn("{unlisted && ", self.src)

    def test_the_model_rule_is_the_lanes(self):
        self.assertIn("lane_models", self.src)
        self.assertIn("laneModelRule.catalogue", self.src)
        self.assertIn("laneModelRule.required", self.src)

    def test_model_and_effort_only_where_the_lane_reads_them(self):
        body = self.src[self.src.index("const body"):]
        self.assertIn("laneReads(\"model\")", body)
        self.assertIn("laneReads(\"effort\")", body)


class RemoteCousins(unittest.TestCase):
    """Remote cousins (hive nodes): their own card with no start, stop,
    restart or pane control, revoke behind a confirm and forget after
    it; the spawn dialog offers Remote only when the hive is on and
    shows both install commands with copy buttons and the token note;
    the chat header drops the local-only controls."""

    def setUp(self):
        self.cousins = _read("cousins.jsx")
        self.card = _component(self.cousins, "RemoteCousinCard")
        self.form = _component(self.cousins, "RemoteSpawnForm")
        self.modal = _component(self.cousins, "SpawnModal")

    def test_the_view_routes_remote_rows_to_their_own_card(self):
        view = _component(self.cousins, "CousinsView")
        self.assertIn("c.remote ?", view)
        self.assertIn("<RemoteCousinCard", view)
        self.assertIn("/api/hive/nodes/${c.slug}/revoke", view)
        self.assertIn("window.confirm(", view)
        self.assertIn('apiSend("DELETE", `/api/hive/nodes/${c.slug}`)', view)

    def test_the_card_has_no_local_controls(self):
        for word in ('"start"', '"stop"', '"restart"', "pane", "tmux",
                     '"flip"'):
            self.assertNotIn(word, self.card, word)
        for word in ("remote", "last seen", "c.host", "c.port", '"revoke"',
                     '"forget"', "open chat"):
            self.assertIn(word, self.card, word)

    def test_remote_is_offered_only_when_the_hive_is_on(self):
        self.assertIn('apiGet("/api/hive")', self.modal)
        self.assertIn("hive?.enabled &&", self.modal)
        self.assertIn("Remote (another machine)", self.modal)

    def test_the_form_sends_the_build_fields_and_shows_both_commands(self):
        self.assertIn('apiSend("POST", "/api/hive/nodes", body)', self.form)
        for key in ("slug", "name", "role", "brain", "home_chat",
                    "reachable", "body.port", "body.agent_cmd"):
            self.assertIn(key, self.form, key)
        self.assertIn("built.curl", self.form)
        self.assertIn("built.install", self.form)
        self.assertEqual(self.form.count("<CopyButton"), 2)
        self.assertIn("carries the node's bearer token", self.form)

    def test_the_chat_header_drops_local_only_controls_for_remote(self):
        header = _component(_read("chat.jsx"), "ChatHeader")
        self.assertIn("const remote = !!cousin.remote", header)
        self.assertIn("!embed && !remote", header)
        self.assertIn("!paneOpen && !embed && !remote", header)
        view = _component(_read("chat.jsx"), "ChatView")
        self.assertIn("paneOpen && !c.remote", view)


class InspectorHasNoAuthControl(unittest.TestCase):
    """The auth-mode switch is gone with the legacy lane's [runtime]
    auth: the inspector has no auth control and the page calls no
    /api/cousins/<slug>/auth route. A runner cousin's credential is its
    account (accounts.jsx)."""

    def test_no_auth_field_and_no_auth_route(self):
        text = _read("cousins.jsx")
        self.assertNotIn("AuthField", text)
        self.assertNotIn("/auth`", text)
        self.assertNotIn("/auth/key", text)
        self.assertNotIn("<dt>auth</dt>", _component(text, "Inspector"))


if __name__ == "__main__":
    unittest.main()


class CousinCardRows(unittest.TestCase):
    """The card shows the role under the name and the model, pid and
    uptime rows beside the rows it already had; null reads as "-"."""

    def setUp(self):
        self.src = _component(_read("cousins.jsx"), "CousinCard")

    def test_no_pane_attention_line(self):
        # the row's `attention` is always null since attention_patterns,
        # a key 2.0.0 removed, is inert; a login wait has its own line
        self.assertNotIn("c.attention", self.src)
        self.assertNotIn("attention_patterns", _read("cousins.jsx"))
        self.assertNotIn("c.attention", _read("views.jsx"))

    def test_lane_account_hold_and_a_login_wait(self):
        for token in ("lane ·", "account ·", "c.lane", "c.account", "c.held",
                      "c.loginRequired", "data-login-required", "loginRequired.action"):
            self.assertIn(token, self.src, token)

    def test_role_sits_under_the_name(self):
        self.assertRegex(self.src, r'className="role"[^\n]*\{c\.role\}')

    def test_model_pid_and_uptime_rows_join_the_existing_ones(self):
        for row in ("chat ·", "scope ·", "operator ·", "beat ·", "flip at ·",
                    "model ·", "pid ·", "uptime ·"):
            self.assertIn(row, self.src, row)
        self.assertIn("tokens today", self.src)
        self.assertRegex(self.src, r"pid · <b>\{c\.pid \?\? \"-\"\}")
        self.assertRegex(self.src, r"uptime · <b>\{[^}]*uptime_seconds")
        self.assertRegex(self.src, r"model · <b>\{c\.model")


class ChatHeaderEffort(unittest.TestCase):
    """The chat header carries an effort select that persists through
    POST /api/cousins/<slug>/effort and says a restart applies it; the
    main header shows the model beside the slug."""

    def setUp(self):
        self.chat = _read("chat.jsx")
        self.header = _component(self.chat, "ChatHeader")

    def test_effort_select_persists_and_hints_a_restart(self):
        self.assertIn("/api/spawn/options", self.header)
        self.assertIn("/api/cousins/${cousin.slug}/effort", self.header)
        self.assertRegex(self.header, r"<select[^>]*value=\{effort\}")
        self.assertIn("restart to apply", self.header)
        self.assertRegex(self.header, r"\.efforts\s*\|\|")
        self.assertNotRegex(self.header, r'\[\s*"low"\s*,')

    def test_the_effort_title_names_the_table_the_lane_writes(self):
        self.assertIn("cousin.runner", self.header)
        self.assertIn("cousin.toml [agent] effort", self.header)
        self.assertIn("cousin.toml [runtime] effort", self.header)

    def test_no_media_filter_returned_with_it(self):
        # The source's "all" dropdown beside the effort select was the
        # media-kind filter; media is out of scope and it stays out.
        self.assertNotIn("chat-media-filter", self.chat)
        self.assertNotIn("any media", self.chat)

    def test_main_header_names_the_model_beside_the_slug(self):
        app = _read("app.jsx")
        self.assertRegex(app, r"\{c\.slug\}[^\n]*c\.model[^\n]*heartbeat")


class CousinTagColour(unittest.TestCase):
    """The fleet-wide cousin tag uses the accent colour. The per-slug
    hash hue served only the log drawer and went with it."""

    def test_tag_uses_the_accent_and_no_hash_hue_is_left(self):
        views = _read("views.jsx")
        tag = _component(views, "CousinTag")
        self.assertIn("var(--accent)", tag)
        for name in ("views.jsx", "data.jsx", "cousins.jsx", "app.jsx"):
            self.assertNotIn("cousinColor", _read(name), name)


class NoTailLogs(unittest.TestCase):
    """The inspector's "tail logs" button opened a drawer polling
    GET /api/logs; it was deprecated and did not work, so the button,
    the drawer, its fetcher, its styles and the route are gone. The
    canary fails if any of them comes back."""

    def test_the_button_and_its_plumbing_are_gone(self):
        inspector = _component(_read("cousins.jsx"), "Inspector")
        self.assertNotIn("tail logs", inspector)
        for name in ("cousins.jsx", "app.jsx", "views.jsx", "data.jsx"):
            text = _read(name)
            for word in ("openLogs", "LogDrawer", "fetchLogs", "/api/logs",
                         "LOG_SEED"):
                self.assertNotIn(word, text, (name, word))
        self.assertNotIn(".logtail", _read("styles.css"))


class PanelEditorsUseTheAccent(unittest.TestCase):
    """The inspector's role and CLAUDE.md textareas showed an amber
    border (the role editor always, the CLAUDE.md editor once dirty)
    while every other field in the console focuses in the accent. They
    now take the shared `.txt` field style, whose focus ring is the
    accent token; the canary fails if an amber border comes back."""

    def setUp(self):
        self.cousins = _read("cousins.jsx")
        self.css = _read("styles.css")

    def test_the_editors_carry_no_amber_border(self):
        for name in ("RoleEditor", "ClaudeMdEditor"):
            src = _component(self.cousins, name)
            self.assertNotRegex(src, r"border[^\n]*var\(--amber\)", name)
            self.assertRegex(src, r'<textarea className="txt[ "]', name)

    def test_the_shared_focus_ring_is_the_accent(self):
        rule = re.search(r"textarea\.txt:focus[^{]*\{([^}]*)\}", self.css)
        self.assertIsNotNone(rule)
        self.assertIn("border-color: var(--accent)", rule.group(1))
        self.assertIn("var(--accent)", rule.group(1).split("box-shadow")[1])


class InspectorIdentityEditors(unittest.TestCase):
    """Operator, memory scope, heartbeat, model and effort are editable
    in the inspector's identity block through their routes, with the
    restart hint the chat header's effort select uses; the other
    identity rows stay read-only."""

    def setUp(self):
        cousins = _read("cousins.jsx")
        self.inspector = _component(cousins, "Inspector")
        self.field = _component(cousins, "IdentityField")
        self.cousins = cousins

    def test_five_rows_use_the_editor_and_the_rest_do_not(self):
        for field in ("operator", "memory_scope", "heartbeat", "model",
                      "effort"):
            self.assertRegex(self.inspector,
                             r'<IdentityField cousin=\{c\} field="%s"' % field)
        self.assertEqual(self.inspector.count("<IdentityField"), 5)
        for row in ("slug", "type", "home", "tmux", "chat", "pid",
                    "uptime"):
            dd = re.search(r"<dt>%s</dt><dd[^>]*>(.*?)</dd>" % row,
                           self.inspector)
            self.assertIsNotNone(dd, row)
            self.assertNotIn("IdentityField", dd.group(1), row)

    def test_routes_limits_and_restart_hint(self):
        for route in ("operator", "memory-scope", "heartbeat", "model",
                      "effort"):
            self.assertIn("`/api/cousins/${slug}/%s`" % route, self.cousins)
        self.assertIn("spec.url(cousin.slug)", self.field)
        # the answer is read by the pure helpers the field calls
        self.assertIn("restart_required", _component(self.cousins, "identitySaveOutcome"))
        self.assertIn("restart_required", _component(self.cousins, "identityOpOutcome"))
        self.assertIn("restart to apply", self.field)
        for key in ("heartbeat_bounds", "operator_max_chars"):
            self.assertIn(key, self.field, key)
        # The select catalogues come from the options route, never a
        # list written into the page.
        for key in ("o?.memory_scopes", "o?.models", "o?.efforts"):
            self.assertIn(key, self.cousins, key)
        self.assertIn("spec.choices(options)", self.field)
        self.assertIn("/api/spawn/options", self.inspector)
        self.assertIn("cancel", self.field)
        self.assertIn("setErr(", self.field)

    def test_model_and_effort_name_the_table_the_lane_writes(self):
        """A runner cousin's model and effort go to [agent];
        the labels said [runtime] for every cousin."""
        self.assertNotIn('"[runtime] model"', self.cousins)
        self.assertNotIn('"[runtime] effort"', self.cousins)
        self.assertRegex(self.cousins, r'c\.runner \? "\[agent\]" : "\[runtime\]"')
        self.assertIn("spec.title(cousin)", self.field)

    def test_heartbeat_reads_in_seconds_and_a_human_form(self):
        beat = _component(self.cousins, "fmtBeat")
        self.assertIn("fmtDuration(", beat)
        self.assertRegex(beat, r"`\$\{n\}s \(")

    def test_a_model_check_is_waited_for_not_read_as_a_save(self):
        """A runner cousin's new model answers 202 with the check's op;
        the field read it as a save with no value and kept the old
        model, and a failed check never showed its reason."""
        self.assertIn("identitySaveOutcome(r.status, d, field)", self.field)
        self.assertNotIn("setSaved(d[field])", self.field)
        self.assertIn("useLongOp(waitOp ? cousin.slug : null)", self.field)
        self.assertIn("agentOpSettled(op, waitOp.id)", self.field)
        self.assertIn("agentOpPolled(d, waitOp.id)", self.field)
        self.assertIn("if (live && ended)", self.field)
        self.assertIn("identityOpOutcome(", self.field)
        # a missed cousin-op event: the field polls the op until it ends
        self.assertIn("`/api/cousins/${cousin.slug}/op`", self.field)
        self.assertIn("clearInterval", self.field)
        self.assertIn("checking...", self.field)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class IdentitySaveOutcomes(unittest.TestCase):
    """The pure helpers that read a field save's answer and the op it
    waits for, run in node."""

    def run_node(self, body):
        cousins = _read("cousins.jsx")
        src = "".join(_component(cousins, name)
                      for name in ("identitySaveOutcome", "identityOpOutcome"))
        out = subprocess.run(["node", "-e", src + body],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_a_202_waits_for_its_op(self):
        got = self.run_node("""
          console.log(JSON.stringify([
            identitySaveOutcome(202, {ok: true, op: {id: "abc", status: "running"}}, "model"),
            identitySaveOutcome(202, {ok: true}, "model"),
            identitySaveOutcome(200, {ok: true, model: "m2", restart_required: true}, "model"),
            identitySaveOutcome(200, {ok: true, effort: "low", restart_required: false}, "effort"),
            identitySaveOutcome(409, {ok: false, error: "a restart is already running"}, "model"),
            identitySaveOutcome(400, null, "model")]));
        """)
        self.assertEqual(got[0], {"wait": "abc"})
        self.assertIn("error", got[1])
        self.assertEqual(got[2], {"saved": True, "value": "m2", "restart": True})
        self.assertEqual(got[3], {"saved": True, "value": "low", "restart": False})
        self.assertEqual(got[4], {"error": "a restart is already running"})
        self.assertEqual(got[5], {"error": "HTTP 400"})

    def test_the_op_ends_in_the_value_or_the_checks_own_words(self):
        got = self.run_node("""
          const why = "model: model m2 did not pass one turn on account host: validate: no";
          console.log(JSON.stringify([
            identityOpOutcome({status: "done", result: {ok: true, changed: ["model"],
                                                        restart_required: true}}, "m2"),
            identityOpOutcome({status: "failed", error: why,
                               result: {ok: false, error: why, errors: {model: "x"}}}, "m2"),
            identityOpOutcome({status: "failed", error: "failed: OSError, see the console log",
                               result: null}, "m2"),
            identityOpOutcome(null, "m2")]));
        """)
        self.assertEqual(got[0], {"saved": True, "value": "m2", "restart": True})
        self.assertIn("did not pass one turn", got[1]["error"])
        self.assertEqual(got[2], {"error": "failed: OSError, see the console log"})
        self.assertIn("error", got[3])


class TelegramPanel(unittest.TestCase):
    """The inspector's Telegram panel: status, a write-only token box
    cleared on save, the operators replaced as a whole list, the
    people waiting to be added, and the enable switch gated on a token
    and at least one operator."""

    def setUp(self):
        self.cousins = _read("cousins.jsx")
        self.src = _component(self.cousins, "TelegramPanel")

    def test_the_inspector_mounts_it(self):
        self.assertIn("<TelegramPanel cousin={c} />",
                      _component(self.cousins, "Inspector"))

    def test_uses_the_telegram_routes(self):
        self.assertIn("/api/cousins/${cousin.slug}/telegram", self.src)
        for path in ('"/token"', '"/operators"', '"/enabled"', '"/check"'):
            self.assertIn(path, self.src, path)

    def test_the_token_is_write_only(self):
        # ui.jsx's SecretField: a password box cleared before onSubmit
        # (pinned in test_static_seams); only token_set shows.
        self.assertIn("<SecretField", self.src)
        self.assertIn("onSubmit={saveToken}", self.src)
        body = self.src[self.src.index("const saveToken"):]
        body = body[:body.index("};")]
        self.assertIn('post("/token", { token })', body)
        self.assertIn("st.token_set", self.src)
        self.assertIn("never shown again", self.src)

    def test_operators_are_sent_as_the_whole_list(self):
        self.assertIn("{ operators: ops.map(", self.src)
        self.assertIn("p.first_name || p.username", self.src)

    def test_enable_is_gated_on_token_and_operators(self):
        self.assertIn("!st.token_set", self.src)
        self.assertIn("ops.length === 0", self.src)
        self.assertIn("disabled={busy || !!blocker}", self.src)

    def test_hints_are_present(self):
        self.assertIn("A person presses Start on the bot; they appear here.",
                      self.src)
        self.assertIn("@BotFather", self.src)
        self.assertIn("waiting to be added", self.src)

    def test_no_em_dash(self):
        self.assertNotIn("—", self.src)
        self.assertNotIn("–", self.src)


class CardRemovedKeys(unittest.TestCase):
    """The card says when the cousin's cousin.toml still carries keys
    2.0.0 removed, names them, and points at `cousin-migrate tidy`."""

    def setUp(self):
        self.src = _component(_read("cousins.jsx"), "CousinCard")

    def test_a_card_shows_removed_keys(self):
        self.assertIn("c.removedKeys", self.src)
        self.assertIn("data-removed-keys", self.src)
        self.assertIn("cousin-migrate tidy", self.src)
        self.assertRegex(self.src, r"c\.removedKeys && c\.removedKeys\.length > 0")


class CousinDotsReadOneState(unittest.TestCase):
    """Every dot of a cousin (the sidebar, a card, the inspector, a
    meeting's pick list) is CousinLed, which reads views.jsx fleetState:
    green working, amber idle, red errored or waiting on the operator,
    gray stopped. A dot drawn from `status` alone was green while the
    cousin sat idle, and disagreed with the header beside it."""

    def test_the_cousin_dots_are_cousin_leds(self):
        for name, count in (("app.jsx", 1), ("cousins.jsx", 2), ("meetings.jsx", 1)):
            src = _read(name)
            self.assertEqual(src.count("<CousinLed c={c} />"), count, name)
            self.assertNotIn('<Led state={c.status === "running" ? "running" : "stopped"}',
                             src, name)

    def test_cousin_led_draws_fleet_states_tone_and_pulse(self):
        src = _component(_read("ui.jsx"), "CousinLed")
        self.assertIn("fleetState(c)", src)
        self.assertIn("st.tone", src)
        self.assertIn("st.pulse", src)
