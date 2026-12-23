"""A cousin's standby: synced over ssh, promoted, handed over, fenced.

`ssh` here is a script first on PATH that runs the command in another
HOME: the other machine is a folder, and everything else is real, the
program that is copied there included. The packages are not installed
there: a stand-in environment calls this checkout's own cousin-import."""
import argparse
import contextlib
import fcntl
import io
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from cousin_lib import (bundle, delivery, export_home, import_home, loops, schedule, standby,
                        standby_mirror, supervisor)
from cousin_lib.config import expand_harness_path
from cousin_lib.delivery import Item
from cousin_lib.runner import main as runner_main
from cousin_lib.runner.inbox import Inbox
from cousin_lib.server.storage import ChatStore
from tests import test_export_import
from tests.test_export_import import REPO, BundleCase

SSH = """#!/bin/sh
echo "$@" >> "$FAKE_SSH_LOG"
[ -s "$FAKE_SSH_DOWN" ] && { cat "$FAKE_SSH_DOWN" >&2; exit 255; }
[ -e "$FAKE_SSH_DOWN" ] && { echo "ssh: connect to host shelf port 22: No route to host" >&2; exit 255; }
while [ "$1" != "--" ]; do shift; done
HOME="$FAKE_SSH_HOME" FRAMEWORK_ROOT= exec sh -c "$3"
"""


def setUpModule():
    test_export_import.setUpModule()


class StandbyCase(BundleCase):
    def setUp(self):
        super().setUp()
        self.far = self.base / "far"                     # the other machine's home folder
        self.far.mkdir()
        bin_ = self.base / "bin"
        bin_.mkdir()
        (bin_ / "ssh").write_text(SSH)
        (bin_ / "ssh").chmod(0o755)
        self.log, self.down = self.base / "ssh.log", self.base / "down"
        self.log.touch()
        for key, value in (("PATH", "%s:%s" % (bin_, os.environ["PATH"])),
                           ("FAKE_SSH_LOG", self.log), ("FAKE_SSH_DOWN", self.down),
                           ("FAKE_SSH_HOME", self.far)):
            os.environ[key] = str(value)
        patcher = mock.patch.object(export_home, "framework_commit",
                                    lambda: test_export_import._CODE["says"]["commit"])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.there = self.far / "cousins-standby" / "wren"
        self.root_there = self.far / "cousins-framework"
        self.ready_install()

    def ready_install(self):
        """An install on the other machine, its cousin-import this checkout's."""
        root = self.root_there
        (root / "config").mkdir(parents=True)
        (root / "templates").symlink_to(REPO / "templates")
        (root / "pyproject.toml").write_text((REPO / "pyproject.toml").read_text())
        command = root / ".venv" / "bin" / "cousin-import"
        command.parent.mkdir(parents=True)
        command.write_text("#!/bin/sh\nPYTHONPATH=%s exec %s -m cousin_lib.import_home \"$@\"\n"
                           % (REPO, sys.executable))
        command.chmod(0o755)

    def setup_standby(self, **table):
        return standby.setup(self.home, self.src, dict({"target": "ana@shelf"}, **table))

    def sync(self):
        return standby.sync(self.home, self.src)

    def state(self):
        return json.loads((self.there / "state.json").read_text())

    def age(self, minutes):
        state = self.state()
        state["synced_ts"] -= 60 * minutes
        (self.there / "state.json").write_text(json.dumps(state))

    def far_program(self, *argv):
        return subprocess.run([sys.executable, str(self.there.parent / "standby.py"), *argv],
                              capture_output=True, text=True, timeout=120,
                              env=dict(os.environ, HOME=str(self.far), FRAMEWORK_ROOT=""))

    def far_popen(self, *argv, **kw):
        far = subprocess.Popen([sys.executable, str(self.there.parent / "standby.py"), *argv],
                               env=dict(os.environ, HOME=str(self.far), FRAMEWORK_ROOT=""),
                               start_new_session=True, **dict({"stderr": subprocess.DEVNULL}, **kw))

        def end():
            if far.poll() is None:
                far.kill()
            far.wait()
        self.addCleanup(end)
        return far

    def importer(self, before="", after=""):
        """The other machine's cousin-import, with shell lines around it."""
        command = self.root_there / ".venv" / "bin" / "cousin-import"
        run = "PYTHONPATH=%s %s -m cousin_lib.import_home \"$@\"" % (REPO, sys.executable)
        command.write_text("#!/bin/sh\n%s\n%s\n%s\n" % (before, run, after or "exit $?"))

    def half(self):
        """What an import that was cut leaves."""
        return "mkdir -p %s/run; cd %s/run; touch held importing; exit 7" % (self.promoted, self.promoted)

    def refused_start(self):
        """The other machine's supervisor refuses the start."""
        script = self.base / "refused.py"
        script.write_text("import sys\nfrom cousin_lib import import_home, spawn\n"
                          "def no(*args, **kw):\n    raise spawn.SpawnError('no account to run on')\n"
                          "spawn.start_cousin = no\nsys.exit(import_home.import_main())\n")
        self.importer("PYTHONPATH=%s exec %s %s \"$@\"" % (REPO, sys.executable, script))

    def chat(self):
        """How often this side's chat says that the standby was promoted."""
        path = self.home / "data" / "chat.db"
        rows = self.rows(path, "SELECT message FROM messages") if path.exists() else []
        return sum("was promoted" in message for (message,) in rows)

    def gate(self):
        """An import that says who it is and waits for `go`, or for the end
        of the test: its folder goes."""
        self.pids, self.go = self.base / "pids", self.base / "go"
        self.importer("echo $PPID $$ > %s.new; mv %s.new %s; while [ ! -e %s ] && [ -e %s ];"
                      " do sleep 0.05; done" % (self.pids, self.pids, self.pids, self.go, self.pids))

    def until(self, what):
        end = time.monotonic() + 60
        while not what():
            self.assertLess(time.monotonic(), end, "it did not happen")
            time.sleep(0.02)

    def done(self):
        return (self.state().get("promoted") or {}).get("done")

    def live(self):
        return self.promoted.is_dir() and not supervisor.is_held(self.promoted)

    @property
    def promoted(self):
        return self.root_there / "cousins" / "wren"


class TestSync(StandbyCase):
    def test_the_first_sync_carries_everything_and_nothing_runs_there(self):
        out = self.setup_standby()
        self.assertTrue(out["ok"], out)
        self.assertIsNone(out["warning"])
        self.assertEqual((self.there / "home" / "CLAUDE.md").read_text(),
                         (self.home / "CLAUDE.md").read_text())
        self.assertEqual(self.there.stat().st_mode & 0o777, 0o700)
        self.assertFalse((self.root_there / "cousins").exists())
        self.assertEqual(standby.settings(self.home)["target"], "ana@shelf")

    def test_only_what_changed_travels_and_what_went_away_goes(self):
        self.setup_standby()
        gone = self.home / "notes" / "old.md"
        gone.parent.mkdir(exist_ok=True)
        gone.write_text("x")
        self.sync()
        self.assertTrue((self.there / "home" / "notes" / "old.md").is_file())
        gone.unlink()
        (self.home / "STATUS.md").write_text("## Open loops\n\n- prune the hedge\n")
        out = self.sync()
        self.assertLessEqual(out["files"], 3, out)
        self.assertGreater(out["total_files"], out["files"])
        self.assertIn("prune the hedge", (self.there / "home" / "STATUS.md").read_text())
        self.assertFalse((self.there / "home" / gone.relative_to(self.home)).exists())

    def test_an_untouched_file_is_not_read_again(self):
        self.setup_standby()
        with mock.patch.object(export_home._Home, "add") as read:
            self.assertEqual(self.sync()["files"], 0)
        read.assert_not_called()

    def test_a_file_only_touched_is_not_sent_again(self):
        self.setup_standby()
        os.utime(self.home / "CLAUDE.md", (1, 1))
        self.assertEqual(self.sync()["files"], 0)

    def test_a_row_still_in_the_write_ahead_log_travels(self):
        store = ChatStore(self.home / "data" / "chat.db")
        self.addCleanup(store.close)
        store.add_message(chat_user="ana", user="ana", message="an early row", msg_type="wren")
        self.setup_standby()
        main = (self.home / "data" / "chat.db").stat().st_mtime_ns
        store.add_message(chat_user="ana", user="ana", message="the late row", msg_type="wren")
        self.assertEqual((self.home / "data" / "chat.db").stat().st_mtime_ns, main)
        self.sync()
        rows = self.rows(self.there / "home" / "data" / "chat.db", "SELECT message FROM messages")
        self.assertIn(("the late row",), rows)

    def test_a_mirror_changed_there_is_put_right(self):
        self.setup_standby()
        there = self.there / "home"
        (there / "STATUS.md").unlink()
        self.sync()
        self.assertTrue((there / "STATUS.md").is_file())
        text = (there / "CLAUDE.md").read_text()
        (there / "CLAUDE.md").write_text("?" + text[1:])            # the same size: bit rot
        with mock.patch.object(standby, "VERIFY_EVERY", 0):
            self.sync()
        self.assertEqual((there / "CLAUDE.md").read_text(), text)

    def test_secrets_stay_here_and_are_named_unless_asked_for(self):
        (self.home / ".secrets").mkdir()
        (self.home / ".secrets" / "token").write_text("s3cret-value")
        out = self.setup_standby()
        self.assertIn("home/.secrets/token", out["missing_secrets"])
        self.assertFalse((self.there / "secrets.tar.gz").exists())
        out = self.setup_standby(secrets=True)
        self.assertEqual(out["missing_secrets"], [])
        self.assertEqual((self.there / "secrets.tar.gz").stat().st_mode & 0o777, 0o600)
        self.setup_standby()
        self.assertFalse((self.there / "secrets.tar.gz").exists())

    def test_secrets_that_did_not_change_do_not_travel_again(self):
        (self.home / ".secrets").mkdir()
        (self.home / ".secrets" / "token").write_text("s3cret-value")
        self.setup_standby(secrets=True)
        kept = self.there / "secrets.tar.gz"
        was = kept.stat().st_ino
        time.sleep(1.1)                                     # a gzip header holds seconds
        self.sync()
        self.assertEqual(kept.stat().st_ino, was)

    def test_another_cousin_of_that_name_never_takes_the_mirror(self):
        self.setup_standby()
        state = self.state()
        state["source"]["host"] = "elsewhere"
        (self.there / "state.json").write_text(json.dumps(state))
        with self.assertRaisesRegex(standby.StandbyError, "of the cousin on elsewhere"):
            self.sync()

    def test_a_setup_that_cannot_reach_the_machine_leaves_no_table(self):
        self.down.touch()
        with self.assertRaisesRegex(standby.Unreachable, "No route to host"):
            self.setup_standby()
        self.assertIsNone(standby.settings(self.home))

    def test_a_sync_cut_in_the_middle_leaves_the_last_one(self):
        self.setup_standby()
        before = (self.there / "manifest.json").read_text()
        program = self.there.parent / "standby.py"
        done = subprocess.run([sys.executable, str(program), "receive", "wren"], input=b"PK\x03\x04cut",
                              capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"did not arrive whole", done.stderr)
        self.assertEqual((self.there / "manifest.json").read_text(), before)
        self.assertFalse((self.there / "incoming").exists())

    def test_a_sync_that_goes_silent_frees_the_mirror(self):
        """As when this machine dies in the middle: nobody closes the pipe."""
        self.setup_standby()
        program = self.there.parent / "standby.py"
        shutil.copy(program, program.with_name("real.py"))
        program.write_text("import sys\nimport real\nreal.SILENT_S = 0.5\nsys.exit(real.main())\n")
        far = self.far_popen("receive", "wren", stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(far.stderr.close)
        self.addCleanup(far.stdin.close)
        far.stdin.write(b"PK\x03\x04cut")
        far.stdin.flush()
        self.assertEqual(far.wait(30), 1)
        self.assertIn(b"the sync stopped", far.stderr.read())
        self.assertEqual(self.far_program("promote", "wren", "--force").returncode, 0)

    def receive(self, manifest):
        """A sync with nothing in it but this manifest, sent by hand."""
        sent = io.BytesIO()
        with zipfile.ZipFile(sent, "w") as zf:
            zf.writestr("manifest.json", json.dumps(manifest))
            zf.writestr("home.tar.gz", bundle.tar_bytes({}))
        done = subprocess.run([sys.executable, str(self.there.parent / "standby.py"), "receive",
                               "wren"], input=sent.getvalue(), capture_output=True, timeout=60)
        return done.returncode, done.stderr.decode()

    def test_a_part_or_a_file_that_is_not_the_one_announced_is_refused(self):
        self.setup_standby()
        before = (self.there / "manifest.json").read_text()
        for change in (lambda m: m["parts"].update({"install.json": "0" * 64}),
                       lambda m: m["files"].update({"new.md": [3, "0" * 64]}),
                       lambda m: m["files"].update({"CLAUDE.md": [3, "0" * 64]})):
            manifest = json.loads(before)
            change(manifest)
            code, said = self.receive(manifest)
            self.assertEqual(code, 1, said)
            self.assertRegex(said, "did not arrive whole|did not bring it")
            self.assertEqual((self.there / "manifest.json").read_text(), before)

    def test_a_promoted_mirror_takes_no_sync(self):
        self.setup_standby()
        manifest = json.loads((self.there / "manifest.json").read_text())
        self.assertEqual(self.receive(manifest)[0], 0)
        (self.there / "state.json").write_text(json.dumps(dict(
            self.state(), promoted={"at": "today", "root": "/r", "host": "shelf", "done": True,
                                    "was": None})))
        code, said = self.receive(manifest)
        self.assertEqual(code, 1)
        self.assertIn("takes no more syncs", said)

    def test_a_sync_that_arrived_and_was_not_moved_in_is_finished(self):
        self.setup_standby()
        incoming = self.there / "incoming"
        (incoming / "home").mkdir(parents=True)
        (incoming / "home" / "STATUS.md").write_text("the newer one")
        manifest = json.loads((self.there / "manifest.json").read_text())
        import hashlib
        manifest["files"]["STATUS.md"] = [13, hashlib.sha256(b"the newer one").hexdigest()]
        (incoming / "manifest.json").write_text(json.dumps(manifest))
        shutil.copy(self.there / "state.json", incoming / "state.json")
        (incoming / "READY").touch()
        self.assertEqual(self.far_program("state", "wren").returncode, 0)
        self.assertEqual((self.there / "home" / "STATUS.md").read_text(), "the newer one")
        self.assertFalse(incoming.exists())

    def test_a_crash_at_any_step_of_moving_in_is_finished(self):
        self.setup_standby()
        (self.home / "STATUS.md").write_text("newer")
        (self.home / "notes").mkdir(exist_ok=True)
        (self.home / "notes" / "a.md").write_text("a")
        program = self.there.parent / "standby.py"               # one that dies once all has arrived
        text = program.read_text()
        program.write_text(text.replace("(incoming / READY).touch()",
                                        "(incoming / READY).touch(); os._exit(0)"))
        with mock.patch.object(standby, "remote_state", lambda conf, slug, verify: json.loads(
                self.far_program("state", slug, "--root", conf["root"]).stdout)), \
                self.assertRaises(standby.StandbyError):
            self.sync()
        self.assertTrue((self.there / "incoming" / "READY").exists())
        want = (self.there / "incoming" / "manifest.json").read_text()

        class Crash(BaseException):
            pass
        whole, at, left = self.base / "whole", 0, None
        self.there.rename(whole)
        while left is not False:
            at += 1
            shutil.rmtree(self.there, ignore_errors=True)
            shutil.copytree(whole, self.there, symlinks=True)
            left = at

            def crashing(real):
                def call(*args, **kw):
                    nonlocal left
                    left -= 1
                    if left == 0:
                        raise Crash
                    return real(*args, **kw)
                return call
            with contextlib.ExitStack() as stack:
                for name in ("replace", "unlink", "rmdir"):
                    stack.enter_context(mock.patch.object(os, name, crashing(getattr(os, name))))
                try:
                    standby_mirror.apply(self.there)
                    left = False                              # it needs fewer steps than that
                except Crash:
                    pass
            standby_mirror.settle(self.there)
            self.assertEqual((self.there / "manifest.json").read_text(), want, at)
            self.assertEqual((self.there / "home" / "STATUS.md").read_text(), "newer", at)
            self.assertFalse((self.there / "incoming").exists(), at)
        self.assertGreater(at, 8)

    def test_a_changed_mode_travels_without_the_file(self):
        tool, private = self.home / "notes" / "tool.sh", self.home / "notes" / "private.md"
        tool.parent.mkdir(exist_ok=True)
        for path in (tool, private):
            path.write_text("x")
            path.chmod(0o644)
        self.setup_standby()
        tool.chmod(0o755), private.chmod(0o600)
        self.assertEqual(self.sync()["files"], 0)
        there = self.there / "home" / "notes"
        self.assertEqual([(there / n).stat().st_mode & 0o777 for n in ("tool.sh", "private.md")],
                         [0o755, 0o600])
        self.assertEqual(self.far_program("promote", "wren", "--force").returncode, 0)
        self.assertEqual((self.promoted / "notes" / "tool.sh").stat().st_mode & 0o777, 0o755)

    def test_a_change_that_keeps_size_and_time_travels(self):
        note = self.home / "notes" / "n.md"
        note.parent.mkdir(exist_ok=True)
        note.write_text("aaaa")
        was = note.stat()
        self.setup_standby()
        with open(note, "r+") as fh:
            fh.write("bbbb")
        os.utime(note, ns=(was.st_atime_ns, was.st_mtime_ns))
        self.sync()
        self.assertEqual((self.there / "home" / "notes" / "n.md").read_text(), "bbbb")

    def test_what_killed_commands_left_is_cleared_away(self):
        self.setup_standby()
        left = self.home / "run" / "standby-dead"
        left.mkdir()
        (left / "secrets.tar.gz").write_text("x")
        there = [self.there / name for name in ("prepare.pyz", "wren.pyz", "wren.pyz.home")]
        for path in there:                                  # and a killed promote or prepare there
            path.write_text("x")
        self.sync()
        self.assertEqual([p.name for p in (left, *there) if p.exists()], [])

    def test_any_error_is_on_record_and_waits_its_turn(self):
        self.setup_standby()
        with mock.patch.object(export_home, "install_part",
                               side_effect=sqlite3.OperationalError("database is locked")), \
                self.assertRaisesRegex(standby.StandbyError, "OperationalError: database is locked"):
            self.sync()
        self.assertIn("locked", standby.status(self.home)["error"])
        self.assertFalse(standby.due(self.home, time.time() + 60))

    def test_one_bad_mirror_hides_no_other_and_a_typo_leaves_nothing(self):
        self.setup_standby()
        bad = self.there.parent / "finch"
        bad.mkdir()
        (bad / "state.json").write_text("{")
        done = self.far_program("list")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stdout, r"(?s)finch: .*is damaged.*wren: Wren")
        self.assertIn("no mirror of wern here", self.far_program("promote", "wern").stderr)
        self.assertEqual(self.far_program("state", "wern", "--brief").returncode, 0)
        self.assertFalse((self.there.parent / "wern").exists())

    def test_an_older_install_there_is_said(self):
        text = (self.root_there / "pyproject.toml").read_text()
        import re
        (self.root_there / "pyproject.toml").write_text(
            re.sub(r'(?m)^version = ".*"', 'version = "4.1.0"', text))
        self.assertIn("a promote would be refused", self.setup_standby()["warning"])


class TestPromote(StandbyCase):
    def test_it_comes_up_whole_told_and_with_its_waiting_messages(self):
        Inbox(self.home).put(Item(thread_id="operator:ana", source="chat", body="water them",
                                  sender="ana"))
        self.setup_standby()
        self.age(60)
        done = self.far_program("promote", "wren")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("last synced 1 hour ago", done.stdout)
        self.assertFalse(supervisor.is_held(self.promoted))
        rows = self.rows(self.promoted / "data" / "inbox.db",
                         "SELECT body, state FROM inbox ORDER BY priority, id")
        self.assertIn("Your standby was promoted", rows[0][0])
        self.assertEqual(rows[1], ("water them", "queued"))
        self.assertIsNone(standby.settings(self.promoted))
        self.assertTrue(self.state()["promoted"])

    def test_a_young_sync_needs_force(self):
        self.setup_standby()
        done = self.far_program("promote", "wren")
        self.assertEqual(done.returncode, 1)
        self.assertIn("probably alive", done.stderr)
        self.assertFalse(self.promoted.exists())
        self.assertEqual(self.far_program("promote", "wren", "--force").returncode, 0)
        self.assertIn("was promoted here already", self.far_program("promote", "wren").stderr)

    def test_a_damaged_mirror_is_refused(self):
        self.setup_standby()
        (self.there / "home" / "CLAUDE.md").write_text("bit rot")
        done = self.far_program("promote", "wren", "--force")
        self.assertIn("the mirror is damaged: 1 file(s), CLAUDE.md", done.stderr)
        self.assertNotIn("promoted", self.state())

    def test_a_promote_that_fails_promotes_nothing(self):
        self.setup_standby()
        command = self.root_there / ".venv" / "bin" / "cousin-import"
        command.write_text("#!/bin/sh\nexit 1\n")
        self.assertEqual(self.far_program("promote", "wren", "--force").returncode, 1)
        self.assertNotIn("promoted", self.state())

    def test_the_reason_is_the_imports_own(self):
        self.setup_standby()
        self.promoted.mkdir(parents=True)
        (self.promoted / "cousin.toml").write_text('[cousin]\nslug = "wren"\nname = "Other"\n')
        done = self.far_program("promote", "wren", "--force")
        self.assertRegex(done.stderr.strip().splitlines()[-1],
                         "^standby: the import failed, nothing was promoted: .*is not stopped")
        self.assertNotIn("promoted", self.state())
        self.assertEqual(list(self.there.glob("*.pyz*")), [])

    def test_the_original_sees_a_promote_while_it_runs(self):
        self.setup_standby()
        self.gate()
        far = self.far_popen("promote", "wren", "--force", stdout=subprocess.DEVNULL)
        self.until(self.pids.exists)
        self.assertIn("is being promoted", str(standby.fence(self.home)))
        with self.assertRaises(standby.Promoting):
            self.sync()
        self.assertFalse(supervisor.is_held(self.home))       # it may fail there yet
        self.assertFalse(standby.due(self.home, time.time()))
        self.assertTrue(standby.due(self.home, time.time() + 61))
        self.assertIn("is not finished", self.far_program("list").stdout)
        self.go.touch()
        self.assertEqual(far.wait(60), 0)
        self.assertIn("lives there now", str(standby.fence(self.home)))

    def test_the_original_sees_it_before_the_mirror_is_read(self):
        """Reading and packing a big home takes a minute; an original that
        starts in that time must be told."""
        self.setup_standby()
        args, seen = argparse.Namespace(slug="wren", force=True, root=str(self.root_there)), []
        self.addCleanup(signal.signal, signal.SIGHUP, signal.getsignal(signal.SIGHUP))
        for name, fault in (("verify", standby_mirror.MirrorError("rot")), ("build", KeyboardInterrupt())):
            def step(*_args, fault=fault):
                seen.append(standby.fence(self.home))
                raise fault
            with mock.patch.object(standby_mirror, "FOLDER", self.there.parent), \
                    mock.patch.object(standby_mirror, name, step), self.assertRaises(type(fault)):
                standby_mirror.cmd_promote(args)
            self.assertIsInstance(seen[-1], standby.Promoting)
            self.assertIsNone(standby.fence(self.home))           # nothing came of it
        state = self.state()                                      # one killed in that time
        state["promoted"] = {"at": "then", "root": str(self.root_there), "host": "shelf",
                             "done": False, "was": None}
        (self.there / "state.json").write_text(json.dumps(state))
        self.assertIsInstance(standby.fence(self.home), standby.Promoting)
        self.assertEqual(self.far_program("promote", "wren").returncode, 0)
        self.assertTrue(self.done() and self.live())

    def test_one_that_is_in_and_does_not_run_says_so_last(self):
        self.setup_standby()
        self.refused_start()
        done = self.far_program("promote", "wren", "--force")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stdout.splitlines()[-1],
                         "^NOT started: no account to run on.*cousin-spawn wren --start$")
        self.assertTrue(self.done())
        self.assertIn("it is stopped now", self.far_program("list").stdout)

    def test_one_whose_import_died_before_the_start_says_so_too(self):
        self.setup_standby()
        self.importer("exec >/dev/null", "touch %s/run/held; exit 137" % self.promoted)
        done = self.far_program("promote", "wren", "--force")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stdout.splitlines()[-1],
                         "^NOT started: the import ended before that.*cousin-spawn wren --start$")
        self.assertTrue(self.done())

    def test_what_a_killed_import_left_beside_the_homes_goes(self):
        self.setup_standby()
        dead, busy = (self.promoted.parent / (".import-wren-" + name) for name in ("dead", "busy"))
        for folder in (dead, busy):
            (folder / "home").mkdir(parents=True)
        fd = os.open(busy, os.O_RDONLY)                           # its import still runs
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.assertEqual(self.far_program("promote", "wren", "--force").returncode, 0)
        self.assertEqual({p.name for p in self.promoted.parent.iterdir()}, {"wren", busy.name})

    def test_a_reader_that_goes_away_does_not_stop_it(self):
        """As an ssh that breaks: what it prints has nowhere to go."""
        os.environ.pop("PYTHONUNBUFFERED", None)
        self.setup_standby()
        self.gate()
        far = self.far_popen("promote", "wren", "--force", stdout=subprocess.PIPE)
        self.until(self.pids.exists)
        far.stdout.close()
        self.go.touch()
        self.assertEqual(far.wait(60), 0)
        self.assertTrue(self.done() and self.live())

    def test_a_terminal_that_closes_does_not_stop_it(self):
        self.setup_standby()
        self.gate()
        far = self.far_popen("promote", "wren", "--force", stdout=subprocess.DEVNULL)
        self.until(self.pids.exists)
        os.killpg(far.pid, signal.SIGHUP)
        far.kill()                                             # and whatever else takes it down
        far.wait(60)
        for pid in self.pids.read_text().split():
            os.kill(int(pid), 0)                               # they are still at it
        self.assertIn("another command is working", self.far_program("promote", "wren").stderr)
        self.go.touch()
        self.until(self.done)
        self.assertTrue(self.live())

    def test_a_terminal_that_closes_while_the_mirror_is_packed_does_not_stop_it(self):
        self.setup_standby()
        packing, go, program = self.base / "packing", self.base / "go", self.there.parent / "standby.py"
        program.rename(program.with_name("real.py"))
        program.write_text("import pathlib, sys, time\nimport real\nbuild = real.build\n"
                           "def slow(*args, **kw):\n    pathlib.Path(%r).touch()\n"
                           "    while not pathlib.Path(%r).exists():\n        time.sleep(0.02)\n"
                           "    return build(*args, **kw)\n"
                           "real.build = slow\nsys.exit(real.main())\n" % (str(packing), str(go)))
        far = self.far_popen("promote", "wren", "--force", stdout=subprocess.DEVNULL)
        self.until(packing.exists)
        os.killpg(far.pid, signal.SIGHUP)
        go.touch()
        self.assertEqual(far.wait(60), 0)
        self.assertTrue(self.done() and self.live())

    def test_a_promote_that_was_killed_is_taken_up_again(self):
        self.setup_standby()
        self.gate()
        far = self.far_popen("promote", "wren", "--force", stdout=subprocess.DEVNULL)
        self.until(self.pids.exists)
        for pid in self.pids.read_text().split():
            os.kill(int(pid), signal.SIGKILL)
        self.assertEqual(far.wait(60), 1)
        self.assertIn("is being promoted", str(standby.fence(self.home)))
        self.go.touch()
        again = self.far_program("promote", "wren")             # no --force: it was said once
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertTrue(self.done() and self.live())

    def test_an_import_that_stopped_half_way_is_taken_up_again(self):
        self.setup_standby()
        self.importer(self.half())
        done = self.far_program("promote", "wren", "--force")
        self.assertIn("stopped half way", done.stderr)
        self.assertIs(self.done(), False)
        self.importer()
        self.assertEqual(self.far_program("promote", "wren").returncode, 0)
        self.assertTrue(self.done() and self.live())
        self.assertEqual(len(list((self.root_there / "data" / "replaced").iterdir())), 1)

    def test_a_cousin_that_came_up_is_promoted_whatever_the_exit_code(self):
        self.setup_standby()
        self.importer(after="exit 120")
        self.assertEqual(self.far_program("promote", "wren", "--force").returncode, 0)
        self.assertTrue(self.done() and self.live())
        state = self.state()                    # the machine went down before it wrote that
        state["promoted"]["done"] = False
        (self.there / "state.json").write_text(json.dumps(state))
        for _ in range(2):
            self.assertIn("lives there now", str(standby.fence(self.home)))
            self.assertIn("promoted here already", self.far_program("promote", "wren").stderr)
            supervisor.hold(self.promoted, "a person")       # and weeks later somebody stops it
        self.assertIn("it is stopped now", self.far_program("list").stdout)

    def test_secrets_kept_there_are_put_in_place(self):
        (self.home / ".secrets").mkdir()
        (self.home / ".secrets" / "token").write_text("s3cret-value")
        self.setup_standby(secrets=True)
        done = self.far_program("promote", "wren", "--force")
        self.assertEqual(done.returncode, 0, done.stderr)
        token = self.promoted / ".secrets" / "token"
        self.assertEqual((token.read_text(), token.stat().st_mode & 0o777), ("s3cret-value", 0o600))

    def test_and_back_again(self):
        """The promoted one gets a standby on the first machine; its
        promote sets the old held home aside, with its agent CLI memory,
        and what waited here in the schedules does not fire twice."""
        (self.src / "config" / "harness.toml").write_text(
            'auto_memory_dir = "%s/cli/{home_encoded}/m"\n' % self.src)
        (self.root_there / "config" / "harness.toml").write_text(
            'auto_memory_dir = "%s/cli/{home_encoded}/m"\n' % self.root_there)
        memory = expand_harness_path("%s/cli/{home_encoded}/m" % self.src, self.home)
        memory.mkdir(parents=True)
        (memory / "reds.md").write_text("then")
        os.environ["FRAMEWORK_ROOT"] = str(self.src)
        schedule.add("wren", "in 1h", "water them")
        self.setup_standby()
        self.assertEqual(self.far_program("promote", "wren", "--force").returncode, 0)
        [there] = (self.root_there / "cli").glob("*/m/reds.md")
        there.write_text("now")
        supervisor.hold(self.home, "test")
        path = export_home.export(self.promoted, self.root_there, self.out)["path"]
        replaced = self.src / "data" / "replaced"

        def pending():
            return self.rows(self.src / "data" / "scheduled.db", "SELECT prompt FROM scheduled_jobs"
                             " WHERE cousin = 'wren' AND status = 'pending'")
        (self.home / "STATUS.md").write_text("the old one")
        with mock.patch.object(schedule, "_db", side_effect=sqlite3.OperationalError("locked")), \
                self.assertRaisesRegex(import_home.BundleError, "was undone: "):
            import_home.import_file(path, self.src, replace=True)
        self.assertEqual((self.home / "STATUS.md").read_text(), "the old one")
        self.assertEqual((memory / "reds.md").read_text(), "then")
        self.assertEqual((list(replaced.iterdir()), pending()), ([], [("water them",)]))
        result = import_home.import_file(path, self.src, replace=True)
        self.assertEqual(result["home"], str(self.home))
        [aside] = replaced.iterdir()
        self.assertEqual((aside / "STATUS.md").read_text(), "the old one")
        self.assertEqual((aside / "agent-cli-memory" / "reds.md").read_text(), "then")
        self.assertEqual((memory / "reds.md").read_text(), "now")
        self.assertEqual(pending(), [("water them",)])

    def test_an_empty_folder_comes_along(self):
        (self.home / "projects" / "x" / "refs").mkdir(parents=True)
        (self.home / "projects" / "y").mkdir()
        self.setup_standby()
        (self.home / "projects" / "y").rmdir()
        self.sync()
        self.assertEqual(self.far_program("promote", "wren", "--force").returncode, 0)
        self.assertEqual([p.name for p in (self.promoted / "projects").iterdir()], ["x"])
        self.assertTrue((self.promoted / "projects" / "x" / "refs").is_dir())

    def test_a_cousin_that_may_run_is_never_set_aside(self):
        path = self.export()["path"]
        os.environ["FRAMEWORK_ROOT"] = str(self.src)
        with self.assertRaisesRegex(import_home.BundleError, "is not stopped"):
            import_home.import_file(path, self.src, replace=True)
        self.assertTrue((self.home / "cousin.toml").is_file())


class TestFence(StandbyCase):
    def test_the_original_steps_down_and_says_so_once(self):
        self.setup_standby()
        self.far_program("promote", "wren", "--force")
        for _ in range(2):
            with self.assertRaises(standby.Promoted):
                self.sync()
        self.assertTrue(supervisor.is_held(self.home))
        self.assertEqual(self.chat(), 1)
        self.assertFalse(standby.due(self.home, time.time() + 1e6))

    def test_the_runner_asks_before_it_starts(self):
        self.setup_standby()
        self.assertIsNone(standby.fence(self.home))
        self.far_program("promote", "wren", "--force")
        self.assertEqual(self.start(), (2, 1))
        self.assertTrue(supervisor.is_held(self.home))
        with self.assertRaises(standby.Promoted):
            self.sync()
        self.assertEqual(self.chat(), 1)

    def start(self):
        """The runner's own start: (its exit code, the chat rows about it)."""
        with contextlib.redirect_stderr(io.StringIO()) as err:
            rc = runner_main.runner_main(["--home", str(self.home), "--once"])
        self.assertIn("the standby of wren", err.getvalue())
        return rc, self.chat()

    def test_a_start_during_a_promote_is_only_put_off(self):
        """It may fail there yet; then this copy is the only one."""
        self.setup_standby()
        self.gate()
        far = self.far_popen("promote", "wren", "--force", stdout=subprocess.DEVNULL)
        self.until(self.pids.exists)
        self.assertEqual(self.start(), (supervisor.RUNNER_BUSY_EXIT, 0))
        self.assertFalse(supervisor.is_held(self.home))
        os.kill(int(self.pids.read_text().split()[1]), signal.SIGKILL)       # the import alone
        self.assertEqual(far.wait(60), 1)
        self.assertIsNone(standby.fence(self.home))

    def test_a_network_fault_stops_no_cousin(self):
        self.setup_standby()
        self.down.touch()
        self.assertIsNone(standby.fence(self.home))

    def test_a_cousin_without_a_standby_asks_nobody(self):
        self.assertIsNone(runner_main._promoted_elsewhere(str(self.home)))
        self.assertEqual(self.log.read_text(), "")


class TestHandover(StandbyCase):
    def test_what_came_in_after_the_first_sync_goes_too(self):
        self.setup_standby()
        real = supervisor.request

        def request(root, op, **kw):
            if op == "stop":             # the last words before it is down
                (self.home / "STATUS.md").write_text("the last word")
                supervisor.hold(self.home, "test")
                return {"ok": True}
            return real(root, op, **kw)
        with mock.patch.object(supervisor, "request", request):
            standby.handover(self.home, self.src)
        self.assertEqual((self.promoted / "STATUS.md").read_text(), "the last word")
        self.assertTrue(supervisor.is_held(self.home))

    def test_the_last_line_says_when_it_does_not_run_there(self):
        self.setup_standby()
        self.refused_start()
        out = io.StringIO()
        with mock.patch.object(supervisor, "request", return_value={"ok": True}), \
                contextlib.redirect_stdout(out):
            self.assertEqual(standby.standby_main(["--root", str(self.src), "handover", "wren"]), 0)
        self.assertRegex(out.getvalue().splitlines()[-1], "^wren is stopped here and lives there, but it"
                         " does not run there. NOT started: no account .*cousin-spawn wren --start$")

    def test_a_promote_that_fails_there_brings_it_back_here(self):
        self.setup_standby()
        (self.root_there / ".venv" / "bin" / "cousin-import").write_text("#!/bin/sh\nexit 1\n")
        asked = []

        def request(root, op, **kw):
            asked.append(op)
            return {"ok": True}
        with mock.patch.object(supervisor, "request", request), \
                self.assertRaisesRegex(standby.StandbyError, "runs here as before"):
            standby.handover(self.home, self.src)
        self.assertEqual(asked, ["stop", "start"])

    def hand_over(self, answer, want, *patches):
        """A handover that fails with `want`; what it asked the supervisor."""
        asked = []

        def request(root, op, **kw):
            asked.append(op)
            return answer(op)
        with mock.patch.object(supervisor, "request", request), contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            with self.assertRaisesRegex(standby.StandbyError, want):
                standby.handover(self.home, self.src)
        return asked

    def test_whatever_fails_after_the_stop_starts_it_again(self):
        self.setup_standby()
        real, calls = export_home.install_part, []

        def part(*args):
            calls.append(1)
            if len(calls) == 2:
                raise sqlite3.OperationalError("database is locked")
            return real(*args)
        self.assertEqual(self.hand_over(lambda op: {"ok": True}, "locked; wren runs here as before",
                                        mock.patch.object(export_home, "install_part", part)),
                         ["stop", "start"])

        def silent(op):
            raise supervisor.SupervisorUnavailable("no answer within 90s")
        self.assertEqual(self.hand_over(silent, "whether wren runs here is not known"),
                         ["stop", "start"])

    def test_it_says_what_became_of_the_cousin_here(self):
        self.setup_standby()
        self.importer("exit 1")
        self.assertEqual(self.hand_over(lambda op: {"ok": op == "stop", "error": "no room"},
                                        "wren does NOT run here: no room"), ["stop", "start"])

        def absent(op):
            raise supervisor.SupervisorAbsent("none")
        self.hand_over(absent, "starts here with the supervisor, which is not running")
        self.assertFalse(supervisor.is_held(self.home))
        self.hand_over(absent, "runs without a supervisor: stop it first; wren runs here as before",
                       mock.patch.object(delivery, "is_alive", return_value=True))
        self.assertFalse(supervisor.is_held(self.home))
        supervisor.hold(self.home, "test")
        self.assertEqual(self.hand_over(lambda op: {"ok": True}, "stays stopped here, as it was"),
                         ["stop"])

    def lost(self):
        """The promote's answer never comes back."""
        real = standby.ssh

        def ssh(conf, command, **kw):
            done = real(conf, command, **kw)
            if " promote " in command:
                raise standby.Unreachable("the line broke")
            return done
        return mock.patch.object(standby, "ssh", ssh)

    def test_a_lost_answer_is_looked_up(self):
        self.setup_standby()
        with mock.patch.object(supervisor, "request", return_value={"ok": True}), self.lost():
            self.assertIn("was finished there", standby.handover(self.home, self.src))
        self.assertTrue(self.live())

    def test_it_stays_stopped_while_the_promote_may_be_going_on(self):
        self.setup_standby()
        self.importer(self.half())
        self.assertEqual(self.hand_over(lambda op: {"ok": True}, "is not finished, so wren stays stopped",
                                        self.lost()), ["stop"])

        def busy(conf, slug, verify=False):
            if (self.home / "asked").exists():
                raise standby.StandbyError("another command is working on the mirror of wren")
            return real(conf, slug, verify)
        shutil.rmtree(self.there)
        shutil.rmtree(self.promoted)
        self.importer("touch %s/asked; exit 1" % self.home)
        real = standby.remote_state
        self.assertEqual(self.hand_over(lambda op: {"ok": True}, "not known, so wren stays stopped",
                                        mock.patch.object(standby, "remote_state", busy)), ["stop"])


class TestSetup(StandbyCase):
    def test_a_cousin_that_came_home_gets_its_standby_again(self):
        self.setup_standby()
        self.assertEqual(self.far_program("promote", "wren", "--force").returncode, 0)
        standby.off(self.home)                   # it was handed back: an import drops the table
        for replace, want in ((False, "was promoted at .*--replace"), (True, "is not stopped here")):
            with self.assertRaisesRegex(standby.StandbyError, want):
                standby.setup(self.home, self.src, {"target": "ana@shelf"}, replace=replace)
            self.assertFalse(supervisor.is_held(self.home))
            self.assertIsNone(standby.settings(self.home))
            self.assertEqual(standby.status(self.home), {})
        supervisor.hold(self.promoted, "handed back")
        out = standby.setup(self.home, self.src, {"target": "ana@shelf"}, replace=True)
        self.assertTrue(out["ok"])
        self.assertTrue((Path(out["aside"]) / "manifest.json").is_file())
        self.assertNotIn("promoted", self.state())
        self.assertEqual(self.sync()["files"], 0)
        self.assertEqual(len(self.far_program("list").stdout.splitlines()), 1)

    def test_a_table_that_cannot_be_used_is_put_right(self):
        self.setup_standby()
        toml, name = self.home / "cousin.toml", self.there.name
        good = toml.read_text()
        toml.write_text(good.replace('target = "ana@shelf"', 'target = "ana@shelf"\nevery_minutes = 1'))
        with self.assertRaisesRegex(standby.StandbyError, "every_minutes"):
            self.sync()
        self.setup_standby()
        self.assertEqual(standby.settings(self.home)["every_minutes"], 15)
        state = self.state()
        state["source"]["host"] = "elsewhere"
        (self.there / "state.json").write_text(json.dumps(state))
        toml.write_text('standby = 3\n' + good.split("[standby]")[0])
        with self.assertRaisesRegex(standby.StandbyError, "must be a table"):
            standby.setup(self.home, self.src, {"target": "ana@shelf"}, replace=True)
        self.assertEqual([p.name for p in self.there.parent.iterdir() if p.is_dir()], [name])

    def test_a_mirror_of_another_cousin_is_set_aside_only_when_asked(self):
        self.setup_standby()
        state = self.state()
        state["source"]["host"] = "elsewhere"
        (self.there / "state.json").write_text(json.dumps(state))
        with self.assertRaisesRegex(standby.StandbyError, "of the cousin on elsewhere.*--replace"):
            self.setup_standby()
        self.assertTrue(standby.setup(self.home, self.src, {"target": "ana@shelf"}, replace=True)["ok"])

    def test_a_promote_in_the_middle_of_a_setup_stops_nobody(self):
        self.setup_standby()
        info = {"at": "now", "root": "/r", "host": "shelf", "done": True, "was": None}
        with mock.patch.object(standby, "_sync", side_effect=standby.Promoted("wren", info)), \
                self.assertRaises(standby.Promoted):
            self.setup_standby(every_minutes=30)
        self.assertFalse(supervisor.is_held(self.home))
        self.assertTrue(standby.status(self.home)["ok"])
        self.assertEqual(standby.settings(self.home)["every_minutes"], 15)

    def test_a_worker_has_none(self):
        toml = self.home / "cousin.toml"
        toml.write_text(toml.read_text().replace("[cousin]\n", '[cousin]\ntype = "worker"\n', 1))
        with self.assertRaisesRegex(standby.StandbyError, "a worker has no standby"):
            self.setup_standby()
        self.assertEqual(self.log.read_text(), "")


class TestLoopsAndSettings(StandbyCase):
    def test_the_daemon_syncs_when_due(self):
        self.setup_standby(every_minutes=10)
        report, homes, ran = {"errors": []}, [("wren", self.home)], []

        def tick(now):
            loops.schedule_standby(now, report, homes=homes, root=self.src, background=False,
                                   run=lambda home, root: ran.append(home))
        tick(time.time() + 60)
        self.assertEqual(ran, [])
        tick(time.time() + 660)
        self.assertEqual(ran, [self.home])
        self.assertEqual(report["standbys"], [("wren", None)])

    def test_a_failure_is_a_health_row_and_waits_its_turn(self):
        self.setup_standby()
        self.down.touch()
        report = {"errors": []}
        for _ in range(2):
            loops.schedule_standby(time.time() + 1000, report, homes=[("wren", self.home)],
                                   root=self.src, background=False)
        self.assertEqual(len([e for _s, e in report["standbys"] if e and "cannot reach" in e]), 2)
        self.assertFalse(standby.due(self.home, time.time() + 60))

    def ticked(self, after):
        """A tick of the daemon `after` seconds from now: is there a fault?"""
        report, now = {"errors": []}, time.time() + after
        with mock.patch.object(loops.time, "time", lambda: now):
            loops.schedule_standby(now, report, homes=[("wren", self.home)], root=self.src,
                                   background=False)
        return [bool(error) for _slug, error in report["standbys"]]

    def test_a_machine_that_may_be_away_is_a_fault_after_a_week(self):
        self.setup_standby(best_effort=True)
        with mock.patch.object(standby, "pack", side_effect=OSError("no space left")):
            self.assertEqual(self.ticked(3600), [True])         # it was there: a real fault
        self.down.touch()
        self.assertEqual(self.ticked(86400), [False])
        self.assertFalse(standby.status(self.home)["ok"])       # `status` still says it
        self.assertEqual(self.ticked(8 * 86400), [True])

    def test_only_a_machine_that_is_not_there_may_be_quiet(self):
        self.setup_standby(best_effort=True)
        away = ("ssh: connect to host shelf port 22: Connection timed out",
                "ssh: Could not resolve hostname shelf: Name or service not known",
                "Timeout, server shelf not responding.",
                "client_loop: send disconnect: Broken pipe",
                "Read from remote host shelf: Connection reset by peer",
                "Connection to shelf closed by remote host.",
                "channel 0: open failed: connect failed: No route to host\r\nstdio forwarding failed\r\n"
                "Connection closed by UNKNOWN port 65535",
                "Connection timed out during banner exchange\r\n"
                "Connection to UNKNOWN port 65535 timed out")
        there = ("ana@shelf: Permission denied (publickey).", "Host key verification failed.",
                 "ssh: connect to host shelf port 22: Connection refused",
                 "/etc/ssh/ssh_config: terminating, 1 bad configuration options",
                 "kex_exchange_identification: read: Connection reset by peer\r\n"
                 "Connection reset by 192.0.2.7 port 22",
                 "Connection timed out during banner exchange\r\nConnection to 192.0.2.7 port 22 timed out",
                 "\n")
        for n, said in enumerate(away + there, 1):
            with self.subTest(said=said):
                self.down.write_text(said + "\r\n")
                self.assertEqual(self.ticked(3600 * n), [said in there])
        with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("ssh", 90)) as run:
            self.assertEqual(self.ticked(86400), [True])        # ssh lives, so that machine does
        self.assertGreater(run.call_args.kwargs["timeout"], 75)     # ssh gives up on a dead link first
        self.assertIn("ControlPath=none", run.call_args.args[0])

    def test_a_machine_without_a_copy_is_never_quiet(self):
        table = '\n[standby]\ntarget = "%s"\nfolder = "%s"\nbest_effort = true\n'
        toml = self.home / "cousin.toml"
        plain = toml.read_text()
        self.down.touch()
        toml.write_text(plain + table % ("ana@shelf", "~/mirrors"))
        self.assertEqual(self.ticked(0), [True])                # it never had one
        toml.write_text(plain)
        self.down.unlink()
        self.setup_standby(best_effort=True)
        self.down.touch()
        path = self.home / standby.STATUS
        synced, home = json.loads(path.read_text()), ("ana@shelf", "~/cousins-standby")
        older = {key: value for key, value in synced.items() if key != "folder"}      # 4.30's
        for was, steps in ((synced, [home]), (synced, [("ana@attic", home[1])]),
                           (synced, [(home[0], "~/mirrors")]), (older, [home, (home[0], "~/mirrors")])):
            path.write_text(json.dumps(was))
            for n, where in enumerate(steps, 1):
                with self.subTest(where=where, folder=was.get("folder")):
                    toml.write_text(plain + table % where)
                    self.assertEqual(self.ticked(3600 * n), [where != home])
                    self.assertEqual("synced_at" in standby.status(self.home), where == home)

    def test_what_a_table_may_say(self):
        for table in ({}, {"target": "-oProxyCommand=x"}, {"target": "a b"},
                      {"target": "a@b", "every_minutes": 1}, {"target": "a@b", "every_minutes": True},
                      {"target": "a@b", "folder": "relative"}, {"target": "a@b", "sekrets": True},
                      {"target": "a@b", "best_effort": "yes"},
                      {"target": "a@b", "folder": "~bob/x"},
                      {"target": "a@b", "folder": "~/cousins-framework/x"}):
            with self.assertRaises(standby.StandbyError, msg=table):
                standby.check(table)
        self.assertEqual(standby.check({"target": "a@b"})["every_minutes"], 15)

    def test_a_path_reaches_the_other_shell_as_one_word(self):
        self.setup_standby(folder="~/my mirrors; touch pwned")
        self.assertTrue((self.far / "my mirrors; touch pwned" / "wren" / "state.json").is_file())
        self.assertFalse((self.far / "pwned").exists())

    def test_off_and_the_commands(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            for argv, want in ((["setup", "wren", "ana@shelf"], 0), (["status"], 0),
                               (["sync", "wren"], 0), (["off", "wren"], 0), (["sync", "wren"], 1),
                               (["sync", "nobody"], 2)):
                self.assertEqual(standby.standby_main(["--root", str(self.src), *argv]), want,
                                 (argv, err.getvalue()))
        self.assertIn("wren: on ana@shelf every 15 min", out.getvalue())
        self.assertTrue((self.there / "manifest.json").is_file())


if __name__ == "__main__":
    unittest.main()
