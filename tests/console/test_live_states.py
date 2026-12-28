"""The states a page shows are the ones of now: the poller's `states`
source (routes_fleet.LiveStates) and the page's side of the live stream
(data.jsx liveEvents), which has to notice a stream that went silent."""
import json
import pathlib
import shutil
import subprocess
import types
import unittest
from unittest import mock

from cousin_lib.console import routes_fleet, sse
from cousin_lib.runner import main
from cousin_lib.runner.stream import EventStream
from tests.console._harness import ConsoleCase

_STATIC = pathlib.Path(__file__).resolve().parents[2] / "cousin_lib" / "console_static"
RUNNER = '\n[agent]\nrunner = "fake"\n'


class TestLiveStates(ConsoleCase):
    def setUp(self):
        super().setUp()
        self.homes = {s: self.cousin(s, operator="Priya", extra=RUNNER) for s in ("wren", "sam")}
        self.cousin("reed", ctype="worker", port=None)
        self.streams = {}
        for slug in self.homes:
            self.start(slug, "one")
        self.now = 0.0
        self.states = routes_fleet.LiveStates(types.SimpleNamespace(root=self.root),
                                              clock=lambda: self.now)

    def start(self, slug, session):
        self.streams[slug] = EventStream(self.homes[slug], session)
        self.streams[slug].append("runner", {"kind": "fake", "pid": 1, "unsupported": []})
        self.turn(slug, "idle")

    def turn(self, slug, to):
        self.streams[slug].append("state", {"from": None, "to": to, "detail": ""})

    def read(self):
        """{slug: state} and the slugs that were read from their stream."""
        with mock.patch.object(routes_fleet, "live_fields",
                               side_effect=routes_fleet.live_fields) as spy:
            rows = self.states()
        return ({s: r["runner"]["state"] for s, r in rows.items()},
                sorted(pathlib.Path(c.args[0]).name for c in spy.call_args_list))

    def settle(self):
        self.read(), self.read()

    def test_only_a_cousin_that_wrote_is_read_again(self):
        self.assertEqual(self.read()[0], {"wren": "idle", "sam": "idle"})   # no worker
        self.settle()
        self.assertEqual(self.read()[1], [])
        self.turn("wren", "running")
        self.assertEqual(self.read(), ({"wren": "running", "sam": "idle"}, ["wren"]))
        self.turn("wren", "idle")
        self.assertEqual(self.read()[0]["wren"], "idle")

    def test_a_runner_that_comes_goes_or_starts_a_new_stream_is_seen(self):
        self.settle()
        with main.hold_lock(self.homes["sam"]):
            self.assertEqual(self.states()["sam"]["status"], "running")
        self.assertEqual(self.states()["sam"]["status"], "stopped")
        self.settle()
        self.start("sam", "two")
        self.turn("sam", "running")
        self.assertEqual(self.read()[0]["sam"], "running")
        self.turn("sam", "idle")
        self.assertEqual(self.read()[0]["sam"], "idle")

    def test_a_new_cousin_joins_with_the_next_listing(self):
        self.settle()
        self.homes["ines"] = self.cousin("ines", operator="Priya", extra=RUNNER)
        self.start("ines", "one")
        self.assertNotIn("ines", self.read()[0])
        self.now = routes_fleet.LiveStates.LIST_S
        self.assertIn("ines", self.read()[0])

    def test_the_fields_are_the_rows_own(self):
        self.turn("wren", "running")
        self.serve()
        row = next(r for r in self.get("/api/cousins")[1]["cousins"] if r["slug"] == "wren")
        fields = self.states()["wren"]
        self.assertEqual(fields, {k: row[k] for k in fields})
        self.assertIsInstance(sse._configured["states"], routes_fleet.LiveStates)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestLiveEvents(unittest.TestCase):
    """liveEvents with a clock, timers and an EventSource of the test's own."""

    HEAD = """
    let now = 0, tid = 0; const timers = new Map(), on = {}, log = [], streams = [];
    Date.now = () => now;
    globalThis.setTimeout = (f, ms) => (timers.set(++tid, { f, at: now + ms }), tid);
    globalThis.setInterval = (f, ms) => (timers.set(++tid, { f, at: now + ms, every: ms }), tid);
    globalThis.clearTimeout = globalThis.clearInterval = (id) => timers.delete(id);
    const bus = { addEventListener: (k, f) => { on[k] = f; }, removeEventListener: (k) => { delete on[k]; } };
    globalThis.window = { ...bus, dispatchEvent: (e) => log.push(e.type) };
    globalThis.document = { ...bus, visibilityState: "visible" };
    globalThis.CustomEvent = class { constructor(type) { this.type = type; } };
    globalThis.EventSource = class {
      constructor() { this.open = true; streams.push(this); }
      close() { this.open = false; }
    };
    const pass = (seconds, each) => { for (let i = 0; i < seconds; i++) { now += 1000;
      for (const [id, t] of [...timers]) if (t.at <= now && timers.has(id)) {
        if (t.every) t.at += t.every; else timers.delete(id); t.f(); }
      if (each) each(i); } };
    const last = () => streams[streams.length - 1];
    const say = (s, kind = "x") => s.onmessage({ data: JSON.stringify({ kind }) });
    const opened = () => [streams.length, streams.filter(s => s.open).length];
    """

    def run_js(self, body):
        src = (_STATIC / "data.jsx").read_text(encoding="utf-8")
        a, b = src.index("const LIVE_QUIET_MS"), src.index('// The browser-side "seen" time')
        code = self.HEAD + src[a:b] + "\nconst got = [];\nconst close = liveEvents(e => got.push(e.kind));\n" + body
        out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_a_silent_stream_is_replaced_and_the_page_told_when_it_speaks(self):
        got = self.run_js("""
        say(last(), "snapshot"); pass(35); const before = opened(); pass(10); const after = opened();
        const early = [...log]; say(streams[0], "ghost"); say(last(), "snapshot"); say(last());
        console.log(JSON.stringify([before, after, early, log, got]));""")
        self.assertEqual(got, [[1, 1], [2, 1], [], ["fw-live-back"], ["snapshot", "snapshot", "x"]])

    def test_a_stream_that_speaks_is_left_alone(self):
        got = self.run_js("""
        pass(600, i => { if (i % 15 === 0) say(last()); });
        on.visibilitychange(); on.online();
        console.log(JSON.stringify([opened(), log]));""")
        self.assertEqual(got, [[1, 1], []])

    def test_coming_back_to_the_page_does_not_wait_for_the_watch(self):
        got = self.run_js("""
        say(last()); const out = [];
        now += 21000; document.visibilityState = "hidden"; on.visibilitychange(); out.push(opened());
        document.visibilityState = "visible"; on.visibilitychange(); out.push(opened());
        console.log(JSON.stringify(out));""")
        self.assertEqual(got, [[1, 1], [2, 1]])

    def test_an_error_backs_off_and_coming_back_tries_at_once(self):
        got = self.run_js("""
        const out = []; last().onerror(); out.push(opened()); pass(1); out.push(opened());
        last().onerror(); pass(1); out.push(opened()); on.online(); out.push(opened());
        pass(5); out.push(opened());
        console.log(JSON.stringify([out, log]));""")
        self.assertEqual(got, [[[1, 0], [2, 1], [2, 0], [3, 1], [3, 1]], []])

    def test_an_error_after_a_long_silence_tells_the_page_too(self):
        # a phone that slept: its first sign of life can be the error
        got = self.run_js("""
        say(last()); now += 60000; last().onerror(); pass(1); const early = [...log];
        say(last()); say(last());
        console.log(JSON.stringify([opened(), early, log]));""")
        self.assertEqual(got, [[2, 1], [], ["fw-live-back"]])

    def test_a_short_break_does_not_restart_the_other_streams(self):
        got = self.run_js("""
        say(last()); pass(15); last().onerror(); pass(1); say(last());
        console.log(JSON.stringify([opened(), log]));""")
        self.assertEqual(got, [[2, 1], []])

    def test_closed_means_closed(self):
        got = self.run_js("""
        close(); pass(120);
        console.log(JSON.stringify([opened(), timers.size, Object.keys(on)]));""")
        self.assertEqual(got, [[1, 0], 0, []])


class TestThePageUsesIt(unittest.TestCase):
    def test_the_shell_and_the_chats_own_streams(self):
        app = (_STATIC / "app.jsx").read_text(encoding="utf-8")
        chat = (_STATIC / "chat.jsx").read_text(encoding="utf-8")
        self.assertIn("liveEvents(applyEvent)", app)
        self.assertNotIn("new EventSource(", app)
        self.assertIn('kind === "cousin-state"', app)
        # each effect that opens a stream in the chat runs again with the page's
        self.assertEqual(chat.count("new EventSource("), 2)
        self.assertEqual(chat.count(", liveBack]);"), 2)


if __name__ == "__main__":
    unittest.main()
