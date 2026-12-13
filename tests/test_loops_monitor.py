"""Monitor-mode loops (docs/reference/loops.md, "Monitor loops"): a loop
with `monitor` runs a script in the cousin home first and wakes the model
only when the script's stdout changed since the last fire that woke it.
A failure is never a change, the stored output moves only once the
delivery is stored, and a path that leaves the home is refused."""
import json
import os
import pathlib
import tempfile
import time
import tomllib
import unittest
from unittest import mock

from cousin_lib import loops
from cousin_lib.loops import (load_cousin_loops, save_cousin_loops, tick,
                              validate_loops)

SCRIPT = "#!/bin/sh\ncat feed.txt\n"


class MonitorCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        (self.root / "config").mkdir()
        patcher = mock.patch.dict(os.environ, {"FRAMEWORK_ROOT": str(self.root)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._clear_runs)
        self.delivered = []

    @staticmethod
    def _clear_runs():
        runs = getattr(loops, "_monitor_runs", None)
        for _ in range(100 if runs else 0):
            with runs["lock"]:
                if not runs["inflight"]:
                    runs["done"].clear()
                    return
            time.sleep(0.05)

    def _cousin(self, loop_extra='monitor = "bin/check.sh"\n', script=SCRIPT,
                interval=60):
        home = self.root / "cousins" / "wren"
        (home / "data").mkdir(parents=True, exist_ok=True)
        (home / "cousin.toml").write_text(
            '[cousin]\nslug = "wren"\nname = "Wren"\n[chat]\nport = 8100\n'
            '[heartbeat]\ncontext_beat_seconds = 0\n[lifecycle]\nflip_at = "never"\n'
            '[[loops]]\nname = "watch"\ninterval_seconds = %d\n'
            'prompt = "Look at the feed."\n%s' % (interval, loop_extra))
        if script is not None:
            (home / "bin").mkdir(exist_ok=True)
            path = home / "bin" / "check.sh"
            path.write_text(script)
            path.chmod(0o755)
        return home

    def _feed(self, home, text):
        (home / "feed.txt").write_text(text)

    def _deliver(self, slug, text):
        self.delivered.append(text)
        return True

    def _tick(self, now, **kw):
        kw.setdefault("deliver", self._deliver)
        return tick(is_alive=lambda slug: True, now=now, **kw)

    def _stored(self):
        return (loops._load_state().get("monitor") or {}).get("wren|watch") or {}


class TestMonitorFires(MonitorCase):
    def test_the_first_run_fires_with_the_current_output(self):
        home = self._cousin()
        self._feed(home, "item one\n")
        report = self._tick(1000.0)
        self.assertEqual(report["fired"], ["wren|watch"], report["errors"])
        self.assertEqual(len(self.delivered), 1)
        text = self.delivered[0]
        self.assertTrue(text.startswith("Look at the feed.\n\nMONITOR CHANGE DETECTED"), text)
        self.assertIn("First run", text)
        self.assertIn("--- current output ---\nitem one\n", text)
        self.assertNotIn("diff against", text)
        stored = self._stored()
        self.assertEqual(stored["output"], "item one\n")
        self.assertEqual(stored["last"]["result"], "changed")

    def test_unchanged_output_suppresses_the_fire_and_records_no_change(self):
        home = self._cousin()
        self._feed(home, "item one\n")
        self._tick(1000.0)
        hash_before = self._stored()["hash"]
        report = self._tick(1100.0)
        self.assertEqual(report["fired"], [])
        self.assertEqual(len(self.delivered), 1)
        self.assertIn(("wren|watch", "no_change"), report["monitored"])
        stored = self._stored()
        self.assertEqual(stored["hash"], hash_before)
        self.assertEqual(stored["last"], {"result": "no_change", "ts": 1100.0})
        # the run counts for the schedule: not again until the next interval
        with mock.patch.object(loops, "run_monitor", wraps=loops.run_monitor) as run:
            self._tick(1130.0)
            run.assert_not_called()
            self._tick(1161.0)
            run.assert_called_once()
        self.assertEqual(len(self.delivered), 1)

    def test_changed_output_fires_with_the_diff_block(self):
        home = self._cousin()
        self._feed(home, "item one\nitem two\n")
        self._tick(1000.0)
        self._feed(home, "item one\nitem three\n")
        report = self._tick(1100.0)
        self.assertEqual(report["fired"], ["wren|watch"])
        text = self.delivered[-1]
        self.assertIn("MONITOR CHANGE DETECTED", text)
        self.assertIn("changed since the last time this loop woke you", text)
        diff = text.split("--- diff against the previous output ---\n")[1].split(
            "--- current output ---")[0]
        self.assertIn("-item two", diff)
        self.assertIn("+item three", diff)
        self.assertIn("--- current output ---\nitem one\nitem three\n", text)
        self.assertEqual(self._stored()["output"], "item one\nitem three\n")

    def test_the_hash_is_over_the_exact_bytes(self):
        # a trailing space is a change: nothing is normalised
        home = self._cousin()
        self._feed(home, "same\n")
        self._tick(1000.0)
        self._feed(home, "same \n")
        self._tick(1100.0)
        self.assertEqual(len(self.delivered), 2)

    def test_a_failed_delivery_keeps_the_stored_output(self):
        home = self._cousin()
        self._feed(home, "one\n")
        self._tick(1000.0)
        self._feed(home, "two\n")
        report = self._tick(1100.0, deliver=lambda slug, text: False)
        self.assertEqual(report["fired"], [])
        self.assertEqual(self._stored()["output"], "one\n")
        # still due, still a change on the next tick
        self._tick(1130.0)
        self.assertEqual(len(self.delivered), 2)
        self.assertIn("+two", self.delivered[-1])

    def test_the_monitor_block_follows_the_prompt_in_a_coalesced_delivery(self):
        home = self._cousin(loop_extra='monitor = "bin/check.sh"\n'
                            '[[loops]]\nname = "plain"\ninterval_seconds = 60\n'
                            'prompt = "Plain prompt."\n')
        self._feed(home, "x\n")
        self._tick(1000.0)
        text = self.delivered[0]
        self.assertIn("2 loops due this tick", text)
        self.assertIn("### watch\nLook at the feed.\n\nMONITOR CHANGE DETECTED", text)
        self.assertIn("### plain\nPlain prompt.", text)


class TestMonitorFailures(MonitorCase):
    def _assert_error_no_fire(self, report, needle):
        self.assertEqual(report["fired"], [])
        self.assertIn(("wren|watch", "error"), report["monitored"])
        self.assertTrue(any(needle in e and "wren|watch" in e for e in report["errors"]),
                        report["errors"])
        last = self._stored()["last"]
        self.assertEqual(last["result"], "error")
        self.assertIn(needle, last["error"])

    def test_a_non_zero_exit_never_fires_and_keeps_the_hash(self):
        home = self._cousin()
        self._feed(home, "good\n")
        self._tick(1000.0)
        before = dict(self._stored())
        (home / "bin" / "check.sh").write_text("#!/bin/sh\necho partial\necho boom >&2\nexit 3\n")
        report = self._tick(1100.0)
        self._assert_error_no_fire(report, "exited 3: boom")
        stored = self._stored()
        self.assertEqual((stored["hash"], stored["output"]), (before["hash"], before["output"]))
        self.assertEqual(len(self.delivered), 1)
        health = dict((k, ok) for k, ok, _e in report["health"])
        self.assertFalse(health["monitor:wren|watch"])
        # retried at the next due time, not at every tick
        with mock.patch.object(loops, "run_monitor", wraps=loops.run_monitor) as run:
            self._tick(1130.0)
            run.assert_not_called()
        # fixed: the same output as before is no change
        (home / "bin" / "check.sh").write_text(SCRIPT)
        self._tick(1161.0)
        self.assertEqual(len(self.delivered), 1)
        self.assertEqual(self._stored()["last"]["result"], "no_change")

    def test_a_failing_first_run_is_not_a_first_run_fire(self):
        self._cousin(script="#!/bin/sh\nexit 1\n")
        report = self._tick(1000.0)
        self._assert_error_no_fire(report, "exited 1")
        self.assertNotIn("hash", self._stored())

    def test_a_timeout_is_an_error(self):
        self._cousin(loop_extra='monitor = "bin/check.sh"\nmonitor_timeout = 1\n',
                     script="#!/bin/sh\necho started\nsleep 30\n")
        began = time.monotonic()
        report = self._tick(1000.0)
        self.assertLess(time.monotonic() - began, 15)
        self._assert_error_no_fire(report, "timed out after 1s")

    def test_a_missing_script_is_an_error_entry_not_a_config_error(self):
        home = self._cousin(script=None)
        entries, errors = load_cousin_loops(home)
        self.assertEqual((len(entries), errors), (1, []))
        report = self._tick(1000.0)
        self._assert_error_no_fire(report, "no such file")


class TestMonitorPaths(MonitorCase):
    def _load_error(self, value, **kw):
        home = self._cousin(loop_extra='monitor = "%s"\n' % value, **kw)
        entries, errors = load_cousin_loops(home)
        self.assertEqual(entries, [])
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("'watch'", errors[0])
        self.assertIn(str(home), errors[0])
        return home, errors[0]

    def test_a_path_that_escapes_the_home_is_refused(self):
        outside = self.root / "outside.sh"
        outside.write_text(SCRIPT)
        outside.chmod(0o755)
        home, err = self._load_error("../../outside.sh")
        self.assertIn("escapes the cousin home", err)
        report = self._tick(1000.0)
        self.assertEqual((report["fired"], self.delivered), ([], []))
        self.assertTrue(any("escapes the cousin home" in e for e in report["errors"]))

    def test_a_symlink_out_of_the_home_is_refused(self):
        outside = self.root / "outside.sh"
        outside.write_text(SCRIPT)
        outside.chmod(0o755)
        home = self._cousin(loop_extra='monitor = "bin/link.sh"\n')
        (home / "bin" / "link.sh").symlink_to(outside)
        _entries, errors = load_cousin_loops(home)
        self.assertTrue(errors and "escapes the cousin home" in errors[0], errors)

    def test_an_absolute_path_and_a_command_line_are_refused(self):
        _home, err = self._load_error("/bin/true")
        self.assertIn("relative to the cousin home", err)
        _home, err = self._load_error("bin/check.sh --all")
        self.assertIn("never a command line", err)

    def test_a_file_that_is_not_executable_stays_loaded_and_fails_each_run(self):
        # A2: a load error would drop the loop from the console, and a save
        # from the console would then drop it from cousin.toml
        home = self._cousin()
        (home / "bin" / "check.sh").chmod(0o644)
        entries, errors = load_cousin_loops(home)
        self.assertEqual(([e["name"] for e in entries], errors), (["watch"], []))
        save_cousin_loops(home, entries)
        self.assertEqual(tomllib.loads((home / "cousin.toml").read_text())["loops"][0]["monitor"],
                         "bin/check.sh")
        report = self._tick(1000.0)
        self.assertEqual(report["fired"], [])
        self.assertIn("not executable", self._stored()["last"]["error"])
        (home / "bin" / "check.sh").unlink()
        (home / "bin" / "check.sh").mkdir()
        entries, errors = load_cousin_loops(home)
        self.assertEqual((len(entries), errors), (1, []))
        self._tick(1400.0)
        self.assertIn("not a regular file", self._stored()["last"]["error"])

    POLICIES = ('deny_tools = ["Bash"]\n', 'ask = ["Bash"]\n',
                'deny_bash_patterns = ["check\\\\.sh"]\n', "not toml [")

    def test_a_policy_that_denies_bash_fails_each_run_and_the_loop_stays(self):
        # A3, S1: the script would run outside the session's PreToolUse
        # hook, so it never runs; a policy tightened later must not drop
        # the loop from the table or the file
        for policy in self.POLICIES:
            home = self._cousin(script="#!/bin/sh\ntouch ran\necho x\n")
            (self.root / "data" / "loops-state.json").unlink(missing_ok=True)
            (home / "policy.toml").write_text(policy)
            entries, errors = load_cousin_loops(home)
            self.assertEqual(([e["name"] for e in entries], errors), (["watch"], []), policy)
            report = self._tick(1000.0)
            self.assertEqual((report["fired"], self.delivered), ([], []), policy)
            last = self._stored()["last"]
            self.assertEqual(last["result"], "error", policy)
            self.assertIn("monitor refused", last["error"])
            self.assertIn("policy.toml", last["error"])
            self.assertFalse((home / "ran").exists(), policy)
        # a policy that leaves Bash alone lets it run
        (home / "policy.toml").write_text('deny_tools = ["WebFetch"]\n')
        (self.root / "data" / "loops-state.json").unlink()
        self._tick(1000.0)
        self.assertTrue((home / "ran").exists())

    def test_a_save_keeps_a_refused_monitor_and_refuses_a_new_one(self):
        home = self._cousin(loop_extra='monitor = "bin/check.sh"\n'
                            '[[loops]]\nname = "plain"\ninterval_seconds = 600\nprompt = "p"\n')
        (home / "bin" / "other.sh").write_text(SCRIPT)
        (home / "bin" / "other.sh").chmod(0o755)
        (home / "policy.toml").write_text('ask = ["Bash"]\n')
        entries, errors = load_cousin_loops(home, include_disabled=True)
        self.assertEqual(([e["name"] for e in entries], errors), (["watch", "plain"], []))
        # an unrelated edit keeps the refused monitor as it is
        save_cousin_loops(home, [dict(e, prompt="edited") for e in entries])
        on_file = tomllib.loads((home / "cousin.toml").read_text())["loops"]
        self.assertEqual([(e["name"], e.get("monitor"), e["prompt"]) for e in on_file],
                         [("watch", "bin/check.sh", "edited"), ("plain", None, "edited")])
        before = (home / "cousin.toml").read_text()
        for wanted in ([dict(on_file[0], monitor="bin/other.sh"), on_file[1]],
                       [on_file[0], dict(on_file[1], monitor="bin/other.sh")]):
            with self.assertRaises(ValueError) as caught:
                save_cousin_loops(home, wanted)
            self.assertIn("monitor refused", str(caught.exception))
            self.assertIn("ask lists Bash", str(caught.exception))
        self.assertEqual((home / "cousin.toml").read_text(), before)
        # without the policy, the new monitor saves
        (home / "policy.toml").unlink()
        save_cousin_loops(home, [on_file[0], dict(on_file[1], monitor="bin/other.sh")])

    def test_save_refuses_a_bad_monitor_and_round_trips_a_good_one(self):
        home = self._cousin()
        base = {"name": "watch", "interval_seconds": 60, "prompt": "p"}
        with self.assertRaises(ValueError) as caught:
            save_cousin_loops(home, [dict(base, monitor="../x.sh")])
        self.assertIn("loops[0]", str(caught.exception))
        self.assertIn("escapes", str(caught.exception))
        for bad in (0, 601, True, "60"):
            self.assertTrue(validate_loops([dict(base, monitor="bin/check.sh",
                                                 monitor_timeout=bad)]), bad)
        self.assertTrue(validate_loops([dict(base, monitor_timeout=30)]))
        saved = save_cousin_loops(home, [dict(base, monitor="bin/check.sh",
                                              monitor_timeout=30)])
        self.assertEqual(saved[0]["monitor"], "bin/check.sh")
        parsed = tomllib.loads((home / "cousin.toml").read_text())["loops"][0]
        self.assertEqual((parsed["monitor"], parsed["monitor_timeout"]), ("bin/check.sh", 30))
        # an edit without the keys drops them
        save_cousin_loops(home, [base])
        self.assertNotIn("monitor", tomllib.loads((home / "cousin.toml").read_text())["loops"][0])


class TestMonitorInTheBackground(MonitorCase):
    def test_the_daemon_handles_the_result_on_a_later_tick(self):
        home = self._cousin()
        self._feed(home, "one\n")
        now = time.time()
        report = self._tick(now, monitor_background=True)
        self.assertEqual(report["fired"], [])
        deadline = time.monotonic() + 10
        while not loops._monitor_waiting("wren|watch", {"monitor": "bin/check.sh"}, time.time()):
            self.assertLess(time.monotonic(), deadline, "the monitor run never finished")
            time.sleep(0.05)
        report = self._tick(time.time(), monitor_background=True)
        self.assertEqual(report["fired"], ["wren|watch"], report["errors"])
        self.assertIn("MONITOR CHANGE DETECTED", self.delivered[0])


class TestMonitorRobustness(MonitorCase):
    def _leak_cleanup(self, home):
        def kill():
            try:
                os.kill(int((home / "leak.pid").read_text()), 9)
            except (OSError, ValueError):
                pass
        self.addCleanup(kill)

    def test_a_child_that_leaves_the_group_holding_stdout_cannot_hang_the_run(self):
        # A1: killpg misses a setsid child; reading must still end
        home = self._cousin(script=(
            "#!/bin/sh\necho hi\n"
            "python3 -c 'import os,time; os.setsid(); open(\"leak.pid\",\"w\")"
            ".write(str(os.getpid())); time.sleep(60)' &\nsleep 0.3\n"))
        self._leak_cleanup(home)
        began = time.monotonic()
        with mock.patch.object(loops, "MONITOR_GRACE", 1):
            out = loops.run_monitor(home, {"name": "watch", "monitor": "bin/check.sh",
                                           "monitor_timeout": 2})
        self.assertLess(time.monotonic() - began, 10)
        self.assertFalse(out["ok"])
        self.assertIn("output stayed open", out["error"])

    def test_a_script_that_never_exits_with_a_leaked_child_times_out(self):
        home = self._cousin(script=(
            "#!/bin/sh\n"
            "python3 -c 'import os,time; os.setsid(); open(\"leak.pid\",\"w\")"
            ".write(str(os.getpid())); time.sleep(60)' &\nsleep 60\n"))
        self._leak_cleanup(home)
        began = time.monotonic()
        out = loops.run_monitor(home, {"name": "watch", "monitor": "bin/check.sh",
                                       "monitor_timeout": 1})
        self.assertLess(time.monotonic() - began, 10)
        self.assertIn("timed out after 1s", out["error"])

    def test_the_group_is_killed_before_the_script_is_reaped(self):
        # A6: once reaped, the pid (the group id) can be reused
        home = self._cousin()
        self._feed(home, "x\n")
        real_killpg, seen = os.killpg, []

        def killpg(pgid, sig):
            try:
                seen.append(os.waitid(os.P_PID, pgid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                            is not None)
            except ChildProcessError:
                seen.append(False)      # already reaped
            return real_killpg(pgid, sig)

        with mock.patch.object(os, "killpg", killpg):
            out = loops.run_monitor(home, {"name": "watch", "monitor": "bin/check.sh"})
        self.assertTrue(out["ok"], out)
        self.assertEqual(seen, [True])

    def test_the_script_gets_a_small_environment(self):
        home = self._cousin(script='#!/bin/sh\necho "[$DAEMON_SECRET] $COUSIN_LOOP"\n')
        with mock.patch.dict(os.environ, {"DAEMON_SECRET": "s3cret"}):
            out = loops.run_monitor(home, {"name": "watch", "monitor": "bin/check.sh"})
        self.assertEqual(out["output"], "[] watch\n")

    def test_a_run_that_dies_without_a_result_clears_its_slot(self):
        # A1: the in-flight entry goes in a finally, or the loop is dead
        home = self._cousin()
        self._feed(home, "x\n")
        with mock.patch.object(loops, "run_monitor", side_effect=SystemExit):
            self._tick(time.time(), monitor_background=True)
            deadline = time.monotonic() + 10
            while not loops._monitor_waiting("wren|watch", {"monitor": "bin/check.sh"},
                                             time.time()):
                self.assertLess(time.monotonic(), deadline, "the slot never cleared")
                time.sleep(0.05)
        report = self._tick(time.time(), monitor_background=True)
        self.assertIn(("wren|watch", "error"), report["monitored"])
        self.assertIn("without a result", self._stored()["last"]["error"])

    def test_a_run_stuck_past_its_timeout_is_reported_and_its_late_result_dropped(self):
        import threading
        home = self._cousin(loop_extra='monitor = "bin/check.sh"\nmonitor_timeout = 5\n')
        release = threading.Event()

        def stuck(_home, _loop):
            release.wait(10)
            return {"ok": True, "hash": "late", "output": "late\n", "truncated": False}

        with mock.patch.object(loops, "run_monitor", side_effect=stuck):
            self._tick(1000.0, monitor_background=True)
            report = self._tick(1010.0, monitor_background=True)
            self.assertNotIn("monitored", report)          # still within its time
            report = self._tick(1000.0 + 5 + loops.MONITOR_GRACE + loops.MONITOR_STUCK + 1,
                                monitor_background=True)
            self.assertIn(("wren|watch", "error"), report["monitored"])
            self.assertIn("still running", self._stored()["last"]["error"])
            release.set()
            time.sleep(0.3)
        self.assertNotIn("wren|watch", loops._monitor_runs["done"])
        self.assertEqual(self.delivered, [])

    def test_a_result_for_another_monitor_configuration_is_not_used(self):
        # A4: the path changed while the old run was in flight
        home = self._cousin()
        self._feed(home, "fresh\n")
        loops._monitor_runs["done"]["wren|watch"] = {
            "ok": True, "hash": "old", "output": "stale\n", "truncated": False,
            "finished": 1000.0, "conf": ["bin/old.sh", 60]}
        self._tick(1000.0)
        self.assertEqual(len(self.delivered), 1)
        self.assertIn("fresh", self.delivered[0])
        self.assertNotIn("stale", self.delivered[0])

    def test_a_result_of_a_loop_disabled_meanwhile_is_dropped(self):
        home = self._cousin(loop_extra='monitor = "bin/check.sh"\nenabled = false\n')
        loops._monitor_runs["done"]["wren|watch"] = {
            "ok": True, "hash": "old", "output": "stale\n", "truncated": False,
            "finished": 1000.0, "conf": ["bin/check.sh", 60]}
        self._tick(1000.0)
        self.assertNotIn("wren|watch", loops._monitor_runs["done"])
        self.assertEqual(self.delivered, [])

    def test_a_failed_daily_run_is_retried_after_a_short_backoff(self):
        # A5: an error does not use up the day's slot
        from datetime import datetime
        home = self._cousin(loop_extra='monitor = "bin/check.sh"\n', interval=60)
        text = (home / "cousin.toml").read_text().replace(
            "interval_seconds = 60", 'daily_at = "07:30"')
        (home / "cousin.toml").write_text(text)
        self._feed(home, "news\n")
        (home / "bin" / "check.sh").write_text("#!/bin/sh\nexit 1\n")
        t = datetime.now().replace(hour=8, minute=0, second=0, microsecond=0).timestamp()
        self._tick(t)
        self.assertEqual(self._stored()["last"]["result"], "error")
        with mock.patch.object(loops, "run_monitor", wraps=loops.run_monitor) as run:
            self._tick(t + 120)
            run.assert_not_called()
        (home / "bin" / "check.sh").write_text(SCRIPT)
        report = self._tick(t + loops.MONITOR_RETRY_SECONDS + 1)
        self.assertEqual(report["fired"], ["wren|watch"], report["errors"])
        self.assertNotIn("retry_at", self._stored())
        self._tick(t + 2 * loops.MONITOR_RETRY_SECONDS + 2)
        self.assertEqual(len(self.delivered), 1)        # once a day still

    def test_the_stored_output_fits_its_cap_whatever_the_characters(self):
        # A7: non-ASCII grows sixfold or more in the ASCII JSON state file
        home = self._cousin()
        self._feed(home, "\u00e9" * 30000 + "\n")
        self._tick(1000.0)
        stored = self._stored()
        self.assertLessEqual(len(json.dumps(stored["output"])), loops.MONITOR_STATE_CHARS)
        self.assertTrue(stored["truncated"])
        self.assertTrue(stored["output"].startswith("\u00e9"))

    def test_the_state_of_a_cousin_that_is_gone_is_dropped(self):
        self._cousin()
        state = loops._load_state()
        state["monitor"] = {"gone|watch": {"hash": "h", "output": "x"}}
        loops._save_state(state)
        self._tick(1000.0)
        self.assertNotIn("gone|watch", loops._load_state()["monitor"])


class TestManualFire(MonitorCase):
    def test_a_manual_fire_sends_the_prompt_and_leaves_the_monitor_alone(self):
        home = self._cousin()
        self._feed(home, "one\n")
        loops.submit_request("fire", cousin="wren", payload={"loop": "watch"})
        with mock.patch.object(loops, "_loop_due", return_value=False):
            self._tick(1000.0)
        self.assertEqual(len(self.delivered), 1)
        self.assertNotIn("MONITOR", self.delivered[0])
        self.assertEqual(self._stored(), {})


if __name__ == "__main__":
    unittest.main()
