"""The overview (views.jsx HostView), pinned by text and, where node is
installed, by running its pure fleet helpers: one sentence of fleet
health, the fleet table's columns read from the rows (never a hardcoded
runner kind), what needs the operator first, the next flip from the
rows' own flip_at, and the activity rail from the jobs, recent-fires
and flip events the console already serves."""
import json
import pathlib
import re
import shutil
import subprocess
import unittest

_STATIC = pathlib.Path(__file__).resolve().parents[2] / "cousin_lib" / "console_static"


def _read(name):
    return (_STATIC / name).read_text(encoding="utf-8")


def _component(text, name):
    start = text.index("function %s(" % name)
    rest = text[start + 1:]
    m = re.search(r"^(function \w+\(|const \w+ = )", rest, re.M)
    return text[start:start + 1 + (m.start() if m else len(rest))]


def _helpers():
    views = _read("views.jsx")
    start = views.index("// ---- fleet helpers")
    end = views.index("// ---- end fleet helpers ----")
    return views[start:end]


class OverviewMarkup(unittest.TestCase):
    def setUp(self):
        self.view = _component(_read("views.jsx"), "HostView")

    def test_the_fleet_table_has_the_columns(self):
        heads = re.findall(r"<th[^>]*>([^<]+)</th>", self.view)
        self.assertEqual(heads, ["state", "cousin", "runner", "model", "next flip",
                                 "beat", "operator", "tokens today"])

    def test_columns_come_from_the_row_and_the_helpers(self):
        for token in ("fleetState(c)", "fleetAttention(c)", "fleetRunnerKind(c)",
                      "nextFlip(c.flipAt, now)", "c.model", "c.effort", "c.heartbeat",
                      "c.operator", "c.tokensSpent", "fleetOrder(cousins)"):
            self.assertIn(token, self.view, token)
        # the runner kind is the row's, never a literal list of lanes
        self.assertNotRegex(self.view, r'\[\s*"sdk"\s*,')

    def test_the_state_is_said_in_words_beside_its_dot(self):
        self.assertRegex(self.view, r'className=\{"led " \+ st\.tone[^}]*\}\s*/>\s*\{st\.word\}')

    def test_health_stats_and_rail_are_marked(self):
        for marker in ("data-fleet-health", "data-fleet-stats", "data-fleet-events",
                       "data-fleet-row"):
            self.assertIn(marker, self.view, marker)
        self.assertIn('apiGet("/api/jobs?since_hours=24")', self.view)
        self.assertIn('apiGet("/api/loops/recent")', self.view)

    def test_nothing_the_old_overview_showed_is_gone(self):
        # host meters, the uptimes, the daemon's complaint, and the numbers
        # of the old totals panel all still render
        for token in ("h.cpu", "h.mem", "h.disk", "h.net", "h.console_uptime",
                      "h.uptime", "h.kernel", "daemon.message", "loops.length",
                      "fires.length", "totalTokensToday"):
            self.assertIn(token, self.view, token)

    def test_no_column_is_invented(self):
        # generation and context fill are not on the fleet rows: no
        # column may pretend otherwise
        for word in ("generation", "context", "packet"):
            self.assertNotIn("<th>%s" % word, self.view)

    def test_a_login_wait_is_a_banner_with_its_action_line(self):
        self.assertIn("data-login-required", self.view)
        self.assertIn("fleetLoginWaits(", self.view)
        self.assertIn("loginRequired.action", self.view)

    def test_the_sidebar_carries_the_count_not_a_flip_card(self):
        app = _read("app.jsx")
        self.assertIn("fleetHealth(", app)
        self.assertIn('className="nav-count"', app)
        # the next flip is in the fleet sentence and the table, not a sidebar card
        self.assertNotIn("data-next-flip", app)
        self.assertIn("<HostView onOpen=", app)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class FleetHelpers(unittest.TestCase):
    def run_node(self, body):
        out = subprocess.run(["node", "-e", _helpers() + body], capture_output=True,
                             text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_runner_kind_is_read_from_the_row(self):
        got = self.run_node("""
process.stdout.write(JSON.stringify([
  fleetRunnerKind({runner: {kind: "sdk"}, tmuxSession: "a"}),
  fleetRunnerKind({runner: {kind: "opencode"}}),
  fleetRunnerKind({runner: {kind: "something-new"}}),
  fleetRunnerKind({runner: {}}),
  fleetRunnerKind({tmuxSession: "wren"}),
  fleetRunnerKind({type: "worker", tmuxSession: "w"}),
  fleetRunnerKind({remote: true}),
  fleetRunnerKind({}),
]));""")
        self.assertEqual(got, ["sdk", "opencode", "something-new", "runner",
                               "tmux", "worker", "remote", "-"])

    def test_attention_and_state_words(self):
        got = self.run_node("""
const rows = [
  {status: "running", loginRequired: {reason: "login_required", action: "x"}, tmuxSession: "a"},
  {status: "running", runner: {alive: true, state: "waiting_permission"}},
  {status: "running", runner: {alive: true, state: "errored"}},
  {status: "running", runner: {alive: true, state: "rate_limited"}},
  {status: "running", runner: {alive: true, state: "running"}},
  {status: "running", runner: {alive: true, state: "idle"}},
  {status: "running", chat: "down", tmuxSession: "b"},
  {status: "running", active: true, tmuxSession: "c"},
  {status: "stopped", chat: "down"},
  {status: "running", type: "worker"},
  {status: "running", runner: {alive: true, state: "rolling_over"}},
  {status: "running", runner: {alive: true}},
];
process.stdout.write(JSON.stringify(rows.map(r => [
  (fleetAttention(r) || {}).level || null, fleetState(r).word, fleetState(r).tone,
  fleetState(r).pulse])));""")
        # green working (it pulses), amber idle, red errored or waiting on
        # the operator, gray stopped: the operator's reading of a dot
        self.assertEqual(got, [
            ["needs", "needs you", "red", False],
            ["needs", "needs you", "red", False],
            ["needs", "errored", "red", False],
            ["warn", "rate limited", "amber", False],
            [None, "working", "green", True],
            [None, "idle", "amber", False],
            ["warn", "idle", "amber", False],
            [None, "working", "green", True],
            [None, "stopped", "gray", False],
            [None, "enrolled", "green", False],
            [None, "rolling over", "green", True],
            [None, "starting", "amber", False],
        ])

    def test_a_login_wait_needs_you_and_says_its_action(self):
        got = self.run_node("""
const login = {reason: "login_required", action: "cousin-account login fleet", since: "t"};
const rows = [
  {slug: "a", status: "running", runner: {alive: true, state: "idle"}, loginRequired: login},
  {slug: "b", status: "running", runner: {alive: true, state: "idle"},
   loginRequired: {reason: "billing", action: "top up the account", since: "t"}},
  {slug: "c", status: "stopped", loginRequired: login},
  {slug: "d", status: "running", runner: {alive: true, state: "idle"}, loginRequired: null},
  {slug: "e", remote: true, status: "running", loginRequired: login},
];
process.stdout.write(JSON.stringify({
  att: rows.map(r => fleetAttention(r)),
  word: fleetState(rows[0]).word,
  waits: fleetLoginWaits(rows).map(r => r.slug),
}));""")
        self.assertEqual(got["att"][0]["level"], "needs")
        self.assertIn("cousin-account login fleet", got["att"][0]["why"])
        self.assertIn("billing", got["att"][1]["why"])
        self.assertEqual(got["att"][2:], [None, None, None])
        self.assertEqual(got["word"], "needs you")
        # a stopped cousin still waits for its login; a remote row has no file
        self.assertEqual(got["waits"], ["a", "b", "c"])

    def test_a_usage_limit_names_the_account_the_reset_and_who_waits(self):
        chat = _read("chat.jsx")
        rates = chat[chat.index("const RP_DAYS"):chat.index("// A turn's summary line")]
        got = self.run_node(rates + """
const stop = {type: "seven_day", stopped: true, status: "rejected", resets_at: 1790733600};
const free = {type: "seven_day", stopped: false, status: "allowed", resets_at: 1790733600};
const row = (slug, account, state, limits) =>
  ({slug, account, status: "running", runner: {alive: true, state}, limits});
const rows = [row("a", "host", "rate_limited", [stop]), row("b", "host", "idle", [stop]),
              row("c", "host", "rate_limited", [stop]), row("d", "fleet", "idle", [free]),
              {slug: "e", remote: true, limits: [stop]}, {slug: "f"}];
process.stdout.write(JSON.stringify({
  stops: fleetLimitStops(rows).map(s => [s.account, s.waiting]),
  text: fleetLimitText(fleetLimitStops(rows)[0]),
  quiet: fleetLimitText(fleetLimitStops([rows[1]])[0]),
  att: [rows[0], row("g", "x", "rate_limited", [])].map(r => fleetAttention(r).why),
  asks: fleetAttention({...rows[0], decisions_open: 1}),
}));""")
        self.assertEqual(got["stops"], [["host", ["a", "c"]]])
        self.assertRegex(got["text"], r"^account host is at its 7-day usage limit until \w{3}"
                                      r" \d\d:\d\d · 2 cousins wait: @a @c$")
        self.assertTrue(got["quiet"].endswith("no cousin waits"), got["quiet"])
        self.assertRegex(got["att"][0], r"^rate limited, resets \w{3} \d\d:\d\d$")
        self.assertEqual(got["att"][1], "rate limited")
        # an open decision waits on the operator during a limit too
        self.assertEqual(got["asks"], {"level": "needs", "why": "1 decision open"})

    def test_a_failing_runner_needs_you_and_says_why(self):
        """A runner the supervisor left down `failing` is not an
        operator's stop: it asks for a person, with the supervisor's reason."""
        got = self.run_node("""
const rows = [
  {slug: "a", status: "stopped", supervisor: {state: "failing",
   reason: "the runner gave up on its pane: 5 starts in a row"}},
  {slug: "b", status: "stopped", supervisor: {state: "stopped", reason: "stopped"}},
  {slug: "c", status: "stopped", supervisor: null},
];
process.stdout.write(JSON.stringify(rows.map(r => fleetAttention(r))));""")
        self.assertEqual(got[0]["level"], "needs")
        self.assertIn("gave up on its pane", got[0]["why"])
        self.assertEqual(got[1:], [None, None])

    def test_open_decisions_need_you_while_the_runner_is_not_working(self):
        """No runner state of its own: the row's decisions_open count, read
        only while the cousin is up and not in a turn."""
        got = self.run_node("""
const idle = {alive: true, state: "idle"};
const rows = [
  {slug: "a", status: "running", runner: idle, decisions_open: 2},
  {slug: "b", status: "running", runner: idle, decisions_open: 1},
  {slug: "c", status: "running", runner: {alive: true, state: "running"}, decisions_open: 3},
  {slug: "d", status: "stopped", decisions_open: 3},
  {slug: "e", status: "running", runner: idle, decisions_open: 0},
  {slug: "f", status: "running", tmuxSession: "f", decisions_open: 1},
];
process.stdout.write(JSON.stringify(rows.map(r => [fleetAttention(r), fleetState(r).word,
  fleetState(r).why || null])));""")
        self.assertEqual(got[0], [{"level": "needs", "why": "2 decisions open"}, "needs you",
                                  "2 decisions open"])
        self.assertEqual(got[1][0], {"level": "needs", "why": "1 decision open"})
        self.assertEqual([g[0] for g in got[2:5]], [None, None, None])
        self.assertEqual(got[2][1], "working")
        self.assertEqual(got[5][0]["level"], "needs")

    def test_an_open_skill_stop_says_where_it_waits(self):
        got = self.run_node("""
process.stdout.write(JSON.stringify(fleetAttention({status: "running",
  runner: {alive: true, state: "idle"}, decisions_open: 2,
  decisions_stops: ["board-check:review"]})));""")
        self.assertEqual(got, {"level": "needs",
                               "why": "waiting on you at board-check:review (2 decisions open)"})

    def test_needs_you_first_then_warnings_then_running_then_stopped(self):
        got = self.run_node("""
const rows = [
  {slug: "a", status: "stopped"},
  {slug: "b", status: "running"},
  {slug: "c", status: "running", chat: "down"},
  {slug: "d", status: "running", runner: {alive: true, state: "waiting_permission"}},
  {slug: "e", status: "running"},
];
process.stdout.write(JSON.stringify(fleetOrder(rows).map(r => r.slug)));""")
        self.assertEqual(got, ["d", "c", "b", "e", "a"])

    def test_next_flip_from_the_rows_flip_at(self):
        got = self.run_node("""
const now = new Date(2026, 8, 24, 19, 30, 0).getTime();
const f = (v) => nextFlip(v, now);
process.stdout.write(JSON.stringify({
  later: f("20:15"), tomorrow: f("04:00"), never: f("never"), none: f(null),
  bad: f("25:00"), junk: f("soon"),
}));""")
        self.assertEqual(got["later"]["at"], "20:15")
        self.assertEqual(got["later"]["inSec"], 45 * 60)
        self.assertEqual(got["tomorrow"]["at"], "04:00")
        self.assertEqual(got["tomorrow"]["inSec"], (8 * 60 + 30) * 60)
        self.assertEqual(got["never"], {"never": True})
        self.assertIsNone(got["none"])
        self.assertIsNone(got["bad"])
        self.assertIsNone(got["junk"])

    def test_the_fleet_sentence(self):
        got = self.run_node("""
const now = new Date(2026, 8, 24, 19, 30, 0).getTime();
const rows = [
  {slug: "a", status: "running", flipAt: "04:10", tmuxSession: "a"},
  {slug: "b", status: "running", flipAt: "04:00", runner: {alive: true, state: "waiting_permission"}},
  {slug: "c", status: "running", flipAt: null, tmuxSession: "c"},
  {slug: "d", status: "stopped", flipAt: "03:00", tmuxSession: "d"},
  {slug: "e", status: "running", type: "worker"},
  {slug: "f", status: "running", remote: true},
];
const quiet = [{slug: "q", status: "running", tmuxSession: "q"}];
process.stdout.write(JSON.stringify({busy: fleetHealth(rows, now), quiet: fleetHealth(quiet, now)}));""")
        busy = got["busy"]
        self.assertEqual(busy["text"], "5 of 6 running · 1 needs you · next flip 04:00, in 8h 30m")
        self.assertEqual(busy["nextFlip"]["slugs"], ["b"])
        self.assertEqual(busy["nextFlip"]["onDefault"], 1)
        self.assertEqual((busy["needs"], busy["warn"]), (1, 0))
        # no flip time set anywhere: the sentence says nothing about flips
        self.assertEqual(got["quiet"]["text"], "1 of 1 running · nothing needs you")
        self.assertIsNone(got["quiet"]["nextFlip"])


if __name__ == "__main__":
    unittest.main()
