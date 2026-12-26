"""Side sessions on the opencode lane: a primary and one opencode server per
side kind, in one runner. What a side session is, and the set that keeps
them, is tested on the sdk lane too (test_side_session.py, test_sessions.py)."""
import contextlib
import io
import json
import pathlib
import threading
from unittest import mock

from cousin_lib import boot, skills
from cousin_lib.delivery import Item
from cousin_lib.runner import main as runner_main
from cousin_lib.runner import opencode_http, sessions
from cousin_lib.runner.base import INTERRUPT
from cousin_lib.runner.opencode import OpencodeRunner
from cousin_lib.runner.opencode_sessions import OpencodeSessions
from tests.runner.test_opencode import Factory, OpencodeCase, _op, _wait


def _peer(body, **kw):
    return Item("peer:testa", "chat", body, sender="Testa", **kw)


class SessionsCase(OpencodeCase):
    def build(self, primary=(), side=(), *, home=None, **side_kw):
        self.factories = {"primary": Factory(primary), "peer": Factory(side, **side_kw)}
        s = OpencodeSessions(home or self.home(), kinds=("peer",), factories=self.factories,
                             account=self.account())
        self.addCleanup(lambda: s.stop(timeout=5))
        return s

    def up(self, s):
        s.start()
        self.assertTrue(_wait(lambda: all(r.opencode_session or r.fatal
                                          for r in s.sessions().values())))
        self.assertEqual([r.fatal for r in s.sessions().values()], [None, None])
        return s

    def asked(self, name="peer"):
        """The text of every prompt that session's server got."""
        return [q["body"]["parts"][0]["text"] for q in self.factories[name].fake.requests
                if q["path"].endswith("/prompt_async")]

    def deliver(self, s, item):
        a = s.enqueue(item)
        self.assertTrue(_wait(lambda: self.outcome(s, a) == "delivered"
                              and s.sides["peer"].state() == "idle"), item)
        return a


class TestTwoServers(SessionsCase):
    def test_a_peer_is_answered_while_the_primary_works(self):
        s = self.up(self.build([[("HOLD",), ("text", "done")]], [[("text", "hi")]]))
        long = s.enqueue(_op("a long task"))
        self.assertTrue(_wait(lambda: s.state() == "running"))
        self.deliver(s, _peer("quick question"))
        self.assertEqual((s.state(), self.outcome(s, long)), ("running", None))
        self.factories["primary"].fake.release()
        self.assertTrue(_wait(lambda: self.outcome(s, long) == "delivered"))
        self.assertEqual((len(self.asked("primary")), len(self.asked())), (1, 1))

    def test_each_has_its_own_files_tools_and_stream(self):
        s = self.up(self.build())
        side, data = s.sides["peer"], pathlib.Path(s.primary.account.data_dir)
        calls = [self.factories[n].calls[0] for n in ("primary", "peer")]
        self.assertEqual([c["config_path"] for c in calls],
                         [data / "opencode.runner.json", data / "opencode-peer.runner.json"])
        self.assertEqual([c["env"]["COUSIN_POLICY_FILE"] for c in calls],
                         [str(data / "cousin-policy.json"), str(data / "cousin-policy-peer.json")])
        urls = [json.loads(c["config_path"].read_text())["mcp"]["cousin"]["url"] for c in calls]
        self.assertNotEqual(*urls)
        self.assertEqual({c["env"]["HOME"] for c in calls}, {str(data)})      # one account
        self.assertEqual(sorted(p.name for p in (s.home / "data").glob("runner-session*.json")),
                         ["runner-session-peer.json", "runner-session.json"])
        self.assertTrue(side.session_id.startswith("opencode-peer-"))
        self.assertEqual(list(sessions.side_streams(s.home)), ["peer"])
        self.assertEqual((s.primary.tool_context.session, side.tool_context.session),
                         ("primary", "peer"))       # the handoff tool refuses the second

    def test_it_starts_after_the_primary_and_uses_its_skills(self):
        exported = ([pathlib.Path("/x/shared")], {"loaded": [], "skipped": []})
        order = []
        with mock.patch.object(skills, "export_plugins", return_value=exported) as export, \
                mock.patch.object(OpencodeRunner, "_check_skills",
                                  lambda r: order.append((r.session, r._skill_paths))):
            self.up(self.build())
        self.assertEqual(export.call_count, 1)
        self.assertEqual(order, [("primary", exported[0]), ("peer", exported[0])])

    def test_the_primary_clears_the_servers_an_earlier_run_left(self):
        s = self.build()
        data = pathlib.Path(s.primary.account.data_dir)
        data.mkdir(parents=True, exist_ok=True)
        (data / "opencode-person.pid").write_text("{}")      # a kind turned off since
        with mock.patch.object(opencode_http, "reap_leftover", return_value=[]) as reap:
            self.up(s)
        self.assertEqual([c.args[0].name for c in reap.call_args_list],
                         ["opencode.pid", "opencode-person.pid", "opencode-peer.pid"])

    def test_a_side_server_that_dies_is_started_again_and_the_primary_runs_on(self):
        s = self.build([[("HOLD",), ("text", "done")]], [[("text", "hi")]])
        with mock.patch.object(sessions, "RESTART_BASE_S", 0.05):
            self.up(s)
            long = s.enqueue(_op("a long task"))
            self.assertTrue(_wait(lambda: s.state() == "running"))
            first = s.sides["peer"]
            self.factories["peer"].servers[0].stopped = True
            self.assertTrue(_wait(lambda: s.sides["peer"] is not first
                                  and s.sides["peer"].opencode_session))
        self.deliver(s, _peer("still there?"))
        self.assertEqual((s.state(), self.outcome(s, long)), ("running", None))

    def once(self, s, failures, *, call="create_session", slow=0.0):
        """`cousin-runner --once` on the set, the side's first `failures`
        starts failing at `call`, the next ones taking `slow` seconds there:
        (exit code, what it said)."""
        real, left = getattr(opencode_http.OpencodeClient, call), [failures]

        def failing(client, *a, **kw):
            if client.port == getattr(s.sides["peer"]._client, "port", None):
                if left[0]:
                    left[0] -= 1
                    raise opencode_http.OpencodeError("%s: refused" % call)
                stop.wait(slow)
            return real(client, *a, **kw)
        stop, out = threading.Event(), []
        with mock.patch.object(sessions, "RESTART_BASE_S", 0.05), \
                mock.patch.object(sessions, "RESTART_CAP_S", 0.05), \
                mock.patch.object(runner_main, "ERRORED_GIVE_UP_S", 1.5), \
                mock.patch.object(opencode_http.OpencodeClient, call, failing), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            s.start()
            t = threading.Thread(target=lambda: out.append(runner_main._once(s, stop)))
            t.start()
            t.join(20)
            stop.set()
            t.join(5)
        self.assertEqual(len(out), 1, err.getvalue())
        return out[0], err.getvalue()

    def test_once_drains_a_side_that_was_rebuilt(self):
        s = self.build([], [[("SLOW", 2.0), ("text", "hi")]])
        row = s.enqueue(_peer("hello?"))
        self.assertEqual(self.once(s, 1), (0, ""))
        self.assertEqual((self.outcome(s, row), s.side_stalled()), ("delivered", False))
        self.assertEqual(len(self.factories["peer"].servers), 2)

    def test_once_gives_up_on_a_side_that_gets_no_session(self):
        """A server that starts and then gives no session has not come up:
        its start must not set the give-up clock back."""
        s = self.build()
        s.enqueue(_peer("hello?"))
        code, said = self.once(s, 1000)
        self.assertEqual(code, 3)
        self.assertIn("a side session could not start", said)

    def test_once_waits_for_a_rebuilt_side_that_is_still_starting(self):
        """A real server can take longer to come up than the give-up clock
        allows (22.7 s against 10 on a busy host)."""
        s = self.build([], [[("text", "hi")]])
        row = s.enqueue(_peer("hello?"))
        self.assertEqual(self.once(s, 1, slow=2.5), (0, ""))
        self.assertEqual(self.outcome(s, row), "delivered")

    def test_once_waits_for_a_start_only_as_long_as_its_limit(self):
        """And a worker that is alive but never came up has not recovered:
        the watcher must not take the stall back."""
        s = self.build()
        s.enqueue(_peer("hello?"))
        with mock.patch.object(OpencodeRunner, "start_limit_s", 0.5), \
                mock.patch.object(sessions, "RESTART_RESET_S", 0.2):
            code, said = self.once(s, 1, slow=60)
        self.assertEqual(code, 3)
        self.assertIn("a side session could not start for 2s", said)

    def test_a_stop_ends_both_servers_and_frees_the_account(self):
        s = self.up(self.build())
        s.stop(timeout=5)
        self.assertTrue(all(f.servers[0].stopped for f in self.factories.values()))
        self.assertIsNone(s.primary._account_fd)

    def test_cousin_runner_builds_the_set_from_the_toml(self):
        home = self.home(extra='account = "lab"\n\n[agent.sessions]\npeer = "own"\n')
        (self.root / "config").mkdir(exist_ok=True)
        (self.root / "config" / "accounts.toml").write_text(
            '[accounts.lab]\nkind = "opencode"\nendpoint = "http://127.0.0.1:9/v1"\n'
            'endpoint_model = "m1"\n')
        s = runner_main.runner_for(home)
        self.assertIsInstance(s, OpencodeSessions)
        self.assertEqual((s.kind, s.kinds), ("opencode", ("peer",)))


class TestASideSession(SessionsCase):
    def test_its_first_turn_carries_the_side_digest_and_only_the_first(self):
        s = self.up(self.build(side=[[("text", "a")], [("text", "b")]]))
        self.deliver(s, _peer("one", context="the row's own"))
        self.deliver(s, _peer("two"))
        first, second = self.asked()
        self.assertIn("SIDE SESSION: peer threads of wren", first)
        self.assertLess(first.index("SIDE SESSION"), first.index("the row's own"))
        self.assertNotIn("SIDE SESSION", second)

    def test_what_folds_into_its_first_turn_carries_none(self):
        s = self.up(self.build(side=[[("HOLD",), ("text", "a")], [("text", "b")]]))
        a, side = s.enqueue(_peer("one")), s.sides["peer"]
        self.assertTrue(_wait(lambda: self.payloads(side, "user")))
        b = s.enqueue(_peer("two"))
        self.assertTrue(_wait(lambda: len(self.payloads(side, "user")) == 2))
        self.factories["peer"].fake.release()
        self.assertTrue(_wait(lambda: self.outcome(s, a) == self.outcome(s, b) == "delivered"))
        self.assertEqual(["SIDE SESSION" in t for t in self.asked()], [True, False])

    def test_context_pressure_starts_it_over_not_the_generation(self):
        home = self.home(extra="rollover_at_percent = 80\n")
        s = self.up(self.build(side=[[("text", "a")], [("text", "b")]], home=home,
                               providers=[{"id": "local", "models": {"m1": {
                                   "limit": {"context": 16}}}}]))
        side, generation = s.sides["peer"], boot.read_generation(home)
        old = side.opencode_session
        self.deliver(s, _peer("one"))
        self.deliver(s, _peer("two"))
        self.assertNotEqual(side.opencode_session, old)
        self.assertEqual(boot.read_generation(home), generation)
        self.assertEqual(["SIDE SESSION" in t for t in self.asked()], [True, True])
        self.assertEqual([p["phase"] for p in self.payloads(side, "rollover")][:3],
                         ["requested", "start", "done"])

    def test_the_primarys_new_generation_starts_it_over(self):
        s = self.up(self.build(side=[[("text", "a")], [("text", "b")]]))
        self.deliver(s, _peer("one"))
        old = s.sides["peer"].opencode_session
        n = boot.bump_generation(s.home)
        self.deliver(s, _peer("two"))
        self.assertNotEqual(s.sides["peer"].opencode_session, old)
        saved = json.loads((s.home / "data" / "runner-session-peer.json").read_text())
        self.assertEqual(saved["generation"], n)

    def test_without_a_new_session_the_old_one_answers_and_it_is_tried_again(self):
        s = self.up(self.build(side=[[("text", "a")], [("text", "b")], [("text", "c")]]))
        side = s.sides["peer"]
        self.deliver(s, _peer("one"))
        old = side.opencode_session
        boot.bump_generation(s.home)
        with mock.patch.object(side._client, "create_session", side_effect=OSError("no")):
            self.deliver(s, _peer("two"))
        self.assertEqual(side.opencode_session, old)
        self.deliver(s, _peer("three"))
        self.assertNotEqual(side.opencode_session, old)
        self.assertEqual(["SIDE SESSION" in t for t in self.asked()], [True, False, True])

    def test_an_interrupt_is_the_primarys(self):
        s = self.up(self.build(side=[[("HOLD",), ("text", "a")]]))
        a = s.enqueue(_peer("one"))
        self.assertTrue(_wait(lambda: s.sides["peer"].state() == "running"))
        stop = s.enqueue(Item("system", INTERRUPT, "stop", sender="x"))
        self.assertTrue(_wait(lambda: self.outcome(s, stop) == "failed"))   # no turn there
        self.factories["peer"].fake.release()
        self.assertTrue(_wait(lambda: self.outcome(s, a) == "delivered"))

    def test_it_mines_its_turns_and_proposes_nothing(self):
        s = self.up(self.build(side=[[("text", "Root cause: the relay sticks, confirmed.")]]))
        self.deliver(s, _peer("why?"))
        side = s.sides["peer"]
        self.assertTrue(_wait(lambda: self.payloads(side, "extract")))
        self.assertEqual(self.payloads(side, "propose"), [])
