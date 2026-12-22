"""Pinned decisions and their history (decisions.jsx), pinned by text and,
where node is installed, by running its pure helpers: open decisions grouped
by cousin and then by group, the group's title, an answer said back, and
whose chat a cousin's open decisions show in."""
import json
import pathlib
import shutil
import subprocess
import unittest

_STATIC = pathlib.Path(__file__).resolve().parents[2] / "cousin_lib" / "console_static"


def _read(name):
    return (_STATIC / name).read_text(encoding="utf-8")


def _helpers():
    text = _read("decisions.jsx")
    return text[text.index("// ---- decision helpers"):text.index("// ---- end decision helpers")]


class Markup(unittest.TestCase):
    def setUp(self):
        self.text = _read("decisions.jsx")

    def test_pinned_in_the_chat_and_a_system_tab_using_its_routes(self):
        self.assertNotIn("registerView(", self.text)
        self.assertIn('registerSlot("chat.pinned", { id: "decisions"', self.text)
        self.assertIn('registerSlot("system.tabs", { id: "decisions", label: "decisions"', self.text)
        self.assertIn("decisionsInChat(cousin, chatUser, sessionUser)\n    ? <PinnedDecisions", self.text)
        self.assertIn("`/api/decisions?status=open&cousin=${encodeURIComponent(slug)}`", self.text)
        self.assertIn('apiSend("POST", `/api/decisions/${d.id}/answer`', self.text)
        self.assertNotIn("/withdraw", self.text)
        self.assertIn('"fw-decisions-refresh"', self.text)
        self.assertIn('kind === "decisions-refresh"', _read("app.jsx"))
        self.assertIn('apiSend("POST", "/api/decisions/redeliver"', self.text)

    def test_the_old_address_opens_the_tab_and_the_sidebar_counts(self):
        app = _read("app.jsx")
        tabs = app[app.index("const SYSTEM_TAB_OF = {"):]
        self.assertIn('decisions: "decisions"', tabs[:tabs.index("}")])
        self.assertIn("c.decisions_open", app)
        self.assertIn("const asks = g.collapsed ? list.reduce(", app)      # a closed group too

    def test_cards_that_moved_take_no_click_and_keep_the_text_boxes(self):
        # the strip and the tab both; useCardsMoved itself runs in Helpers
        self.assertEqual(self.text.count("busy={busy || moved}"), 2)
        self.assertEqual(self.text.count("disabled={!answerable}"), 2)
        self.assertNotIn("setTimeout(() => setBusy", self.text)

    def test_a_slow_older_answer_never_replaces_a_later_one(self):
        strip = self.text[self.text.index("function PinnedDecisions("):]
        strip = strip[:strip.index("useDecisionsRefresh(pull)")]
        self.assertIn("const mine = ++asked.current;", strip)
        self.assertIn("if (!d || mine !== asked.current) return;", strip)

    def test_the_strip_is_between_the_messages_and_the_box(self):
        chat = _read("chat.jsx")
        at = chat.index('<Slot name="chat.pinned" cousin={c} chatUser={chatUser} sessionUser={sessionUser} />')
        self.assertLess(chat.index('"chat-scroller"'), at)
        self.assertLess(at, chat.index('className="chat-composer"'))

    def test_the_recommended_option_is_marked(self):
        self.assertIn("o.key === d.recommendation", self.text)
        self.assertIn("(recommended)", self.text)

    def test_an_approval_has_its_own_card_and_the_standing_list_revokes(self):
        self.assertIn('d.kind === "approval"', self.text)
        self.assertIn("<ApprovalCard", self.text)
        self.assertIn('apiGet("/api/approvals?limit=50")', self.text)
        self.assertIn('`/api/approvals/standing/${s.id}/revoke`', self.text)
        self.assertIn("data-approval-pattern", self.text)
        self.assertIn("if (pattern) body.pattern = pattern;", self.text)
        # empty by default (remember exactly this call); widening is a choice
        self.assertIn('const [pattern, setPattern] = React.useState("");', self.text)
        self.assertIn("<textarea", self.text)
        self.assertIn("data-approval-widen", self.text)
        # a console with no users cannot answer: the card says so
        self.assertIn("d.approvals_answerable", self.text)
        self.assertIn("data-approval-locked", self.text)

    def test_no_em_dash(self):
        self.assertNotIn("\u2014", self.text)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Helpers(unittest.TestCase):
    def run_node(self, body):
        out = subprocess.run(["node", "-e", _helpers() + body], capture_output=True,
                             text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_grouped_by_cousin_then_group_open_only(self):
        got = self.run_node("""
const rows = [
  {id: 5, cousin: "sam", status: "open", grp: ""},
  {id: 2, cousin: "wren", status: "open", grp: "setup"},
  {id: 3, cousin: "wren", status: "open", grp: ""},
  {id: 4, cousin: "wren", status: "open", grp: "setup"},
  {id: 1, cousin: "wren", status: "answered", grp: "setup"},
];
process.stdout.write(JSON.stringify(decisionGroups(rows).map(c =>
  [c.cousin, c.groups.map(g => [g.title, g.rows.map(r => r.id)])])));""")
        self.assertEqual(got, [["wren", [["group setup", [2, 4]], ["", [3]]]],
                               ["sam", [["", [5]]]]])

    def test_only_the_operators_own_thread_shows_a_cousins_decisions(self):
        got = self.run_node("""
const c = {slug: "wren", operator: "Priya Nair"};
process.stdout.write(JSON.stringify([
  decisionsInChat(c, "priya_nair"), decisionsInChat(c, "PRIYA NAIR"), decisionsInChat(c, "Merle"),
  decisionsInChat(c, "", "Priya"),
  // no operator: the chat of whoever is logged in, not another person's
  decisionsInChat({slug: "sam"}, "Merle", "merle"), decisionsInChat({slug: "sam"}, "Merle", "Priya"),
  decisionsInChat({slug: "sam"}, "Merle"), decisionsInChat({slug: "sam"}, "", ""),
  decisionsInChat({slug: "far", remote: true}, "Priya"), decisionsInChat(null, "Priya"),
  decisionsInChat({operator: "Tot\u00f2"}, "Toto\u0300")]));""")
        self.assertEqual(got, [True, True, False, False, True, False, False, True,
                               False, False, True])

    def test_cards_that_come_or_go_lock_the_buttons_for_a_second(self):
        text = _read("decisions.jsx")
        hook = text[text.index("const CARDS_STILL_MS"):text.index("// Runs `pull` now, on every")]
        # the two hooks it uses, over one component: an effect runs after its render
        got = self.run_node(hook + """
let cell, deps, clean, timer = null;
const React = {
  useState: (v) => { if (!cell) cell = {v}; return [cell.v, (x) => { cell.v = x; }]; },
  useEffect: (fn, d) => { if (deps && deps[0] === d[0]) return; deps = d; React.run = fn; },
};
globalThis.setTimeout = (fn, ms) => { timer = {fn, ms}; return timer; };
globalThis.clearTimeout = (t) => { if (timer === t) timer = null; };
const render = (...ids) => {
  const moved = useCardsMoved(ids.map(id => ({id, status: "open"})));
  if (React.run) { if (clean) clean(); clean = React.run(); React.run = null; }
  return moved;
};
const wait = () => { const t = timer; timer = null; t.fn(); return t.ms; };
const out = [render(4), render(4)];          // as it opened, and refetched the same
out.push(render(4, 5), render(4, 5));        // one asked: locked in that very render
out.push(wait(), render(5, 4));              // still for a second (the order is no move)
out.push(render(4), render(4, 5));           // withdrawn, and asked again within the second
out.push(wait(), render(4, 5));
process.stdout.write(JSON.stringify(out));""")
        self.assertEqual(got, [False, False, True, True, 1000, False, True, True, 1000, False])

    def test_a_cousin_without_a_chat_and_the_newest_question(self):
        got = self.run_node("""
const fleet = [{slug: "wren"}, {slug: "wok", type: "worker"}, {slug: "far", remote: true}];
process.stdout.write(JSON.stringify([
  ["wren", "wok", "far", "gone"].map(s => decisionHasChat(fleet, s)),
  decisionsNewest([{id: 4}, {id: 9}, {id: 7}]), decisionsNewest([])]));""")
        self.assertEqual(got, [[True, False, False, False], 9, 0])

    def test_a_skill_stop_is_titled_by_skill_and_stop(self):
        got = self.run_node("""
process.stdout.write(JSON.stringify([
  decisionGroupTitle({skill: "board-check", stop: "review", grp: "board-check:review"}),
  decisionGroupTitle({grp: "setup"}), decisionGroupTitle({grp: ""})]));""")
        self.assertEqual(got, ["skill board-check, stop review", "group setup", ""])

    def test_what_an_answer_still_owes(self):
        got = self.run_node("""
process.stdout.write(JSON.stringify([
  decisionOwes({status: "answered", remembered: true, delivered: true}),
  decisionOwes({status: "answered", remembered: false, delivered: true}),
  decisionOwes({status: "answered", remembered: true, delivered: false}),
  decisionOwes({status: "open"}),
  decisionOwes({status: "answered", remembered: true, delivered: false,
                undeliverable: "the cousin's home is gone"})]));""")
        self.assertEqual(got, ["", "memory not written", "turn not delivered", "",
                               "undeliverable: the cousin's home is gone"])

    def test_answer_text(self):
        got = self.run_node("""
const opts = [{key: "a", text: "keep"}, {key: "b", text: "drop"}];
process.stdout.write(JSON.stringify([
  decisionAnswerText({options: opts, answer_option: "b", answer: "drop"}),
  decisionAnswerText({options: opts, answer_option: "a", answer: "for now"}),
  decisionAnswerText({options: opts, answer_option: null, answer: "neither"}),
]));""")
        self.assertEqual(got, ["b: drop", "a: keep (for now)", "neither"])


    def test_approval_seconds_left_and_audit_text(self):
        got = self.run_node("""
const d = {context: {deadline: "2026-01-01T00:10:00+00:00"}};
process.stdout.write(JSON.stringify([
  approvalSecondsLeft(d, Date.parse("2026-01-01T00:00:00+00:00")),
  approvalSecondsLeft(d, Date.parse("2026-01-01T00:20:00+00:00")),
  approvalSecondsLeft({context: {}}),
  approvalAuditText({event: "answer", id: 4, tool: "Bash", option: "once", by: "ana"}),
  approvalAuditText({event: "standing_used", standing: 2, tool: "Bash"}),
]));""")
        self.assertEqual(got, [600, 0, None, "answer #4 Bash once by ana",
                               "standing_used standing #2 Bash"])


if __name__ == "__main__":
    unittest.main()
