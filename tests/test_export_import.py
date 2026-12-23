"""A cousin exported to one file and imported somewhere else.

The round trip runs on a real home made by spawn.create_cousin, in a
temporary root, with the framework this checkout is; what the target gets
is read from its disk. bundle_boot.py runs as a person runs it, in a
process of its own, with the network parts (git's origin, the package
install) left out."""
import contextlib
import io
import json
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from unittest import mock

from cousin_lib import bundle, export_home, import_home, schedule, spawn, supervisor, version
from cousin_lib.bundle import BundleError
from cousin_lib.delivery import Item
from cousin_lib.runner.inbox import Inbox
from cousin_lib.server.storage import ChatStore
from tests._hermetic import HermeticCase

REPO = pathlib.Path(__file__).resolve().parents[1]
PASS = "correct horse battery"


_CODE = {}                    # the framework's part, made once: it is the same for every export
_real_framework_part = export_home.framework_part


def setUpModule():
    tmp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(tmp.cleanup)
    _CODE["path"] = pathlib.Path(tmp.name) / "framework.bundle"
    _CODE["says"] = _real_framework_part(_CODE["path"])


def framework_part(out):
    shutil.copyfile(_CODE["path"], out)
    return dict(_CODE["says"])


def make_root(base, name):
    root = pathlib.Path(base) / name
    (root / "config").mkdir(parents=True)
    (root / "templates").symlink_to(REPO / "templates")
    return root


class BundleCase(HermeticCase):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = pathlib.Path(tmp.name)
        self.src, self.dst = make_root(self.base, "src"), make_root(self.base, "dst")
        patcher = mock.patch.object(export_home, "framework_part", framework_part)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.out = self.base / "out"
        self.out.mkdir()
        os.environ["FRAMEWORK_ROOT"] = str(self.src)
        spawn.create_cousin(self.src, slug="wren", role="keeps the garden", name="Wren",
                            voice="plain and warm", operator="ana", runner="fake")
        self.home = self.src / "cousins" / "wren"
        self.new = self.dst / "cousins" / "wren"
        (self.home / "STATUS.md").write_text("## Open loops\n\n- water the roses\n")
        raw = self.home / "memory" / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        (raw / "2026-12-01.jsonl").write_text('{"topic": "roses"}\n{"topic": "torn')

    def export(self, **kw):
        return export_home.export(self.home, self.src, self.out, **kw)

    def load(self, path, **kw):
        os.environ["FRAMEWORK_ROOT"] = str(self.dst)
        return import_home.import_file(path, self.dst, **kw)

    def rows(self, db, sql, *args):
        conn = sqlite3.connect(db)
        self.addCleanup(conn.close)
        return conn.execute(sql, args).fetchall()


class TestRoundTrip(BundleCase):
    def test_the_cousin_arrives_whole_held_and_told(self):
        result = self.load(self.export()["path"])
        self.assertEqual(result["home"], str(self.new))
        self.assertIn("water the roses", (self.new / "STATUS.md").read_text())
        self.assertEqual((self.new / "CLAUDE.md").read_text(), (self.home / "CLAUDE.md").read_text())
        self.assertTrue(supervisor.is_held(self.new))
        self.assertEqual(self.new.stat().st_mode & 0o777, 0o700)
        [(body, state)] = self.rows(self.new / "data" / "inbox.db",
                                    "SELECT body, state FROM inbox")
        self.assertEqual(state, "queued")
        self.assertIn("You were moved", body)
        self.assertIn(str(self.home), body)

    def test_the_notice_is_read_before_any_message_and_remembered(self):
        self.load(self.export()["path"])
        inbox = Inbox(self.new)
        inbox.put(Item(thread_id="operator:ana", source="chat", body="hello", sender="ana"))
        inbox.put(Item(thread_id="system", source="flip", body="flip"))   # ahead of any chat
        [row] = inbox.claim(limit=1, claimant="t")
        self.assertIn("You were moved", row["body"])
        raw = "".join(p.read_text() for p in (self.new / "memory" / "raw").glob("*.jsonl"))
        self.assertIn("You were moved", raw)

    def test_the_source_is_only_read(self):
        def listing():
            return {p.relative_to(self.src).as_posix(): p.stat().st_mtime_ns
                    for p in self.home.rglob("*") if p.is_file()}
        before = listing()
        self.export()
        self.assertEqual(listing(), before)

    def test_no_path_of_the_old_machine_is_left_in_the_settings(self):
        mcp = self.home / ".mcp.json"
        data = json.loads(mcp.read_text())
        data["mcpServers"]["extra"] = {"command": "%s/bin/x" % self.home,
                                       "args": ["%s/config" % self.src, "%s2/keep" % self.src]}
        mcp.write_text(json.dumps(data))
        (self.home / ".claude" / "settings.local.json").write_text(
            json.dumps({"permissions": {"allow": ["Read(%s/**)" % self.home]}}))
        self.load(self.export()["path"])
        extra = json.loads((self.new / ".mcp.json").read_text())["mcpServers"]["extra"]
        self.assertEqual(extra["command"], "%s/bin/x" % self.new)
        self.assertEqual(extra["args"], ["%s/config" % self.dst, "%s2/keep" % self.src])
        for rel in (".mcp.json", ".claude/settings.json", ".claude/settings.local.json"):
            text = (self.new / rel).read_text().replace("%s2/keep" % self.src, "")
            self.assertNotIn(str(self.src), text, rel)

    def test_a_live_database_and_a_line_being_written_arrive_whole(self):
        chat = ChatStore(self.home / "data" / "chat.db")
        chat.add_message(chat_user="ana", user="ana", message="hello", msg_type="user",
                         attachment_kind="image", attachment_path=str(self.home / "inbox" / "a.png"))
        chat.add_message(chat_user="ana", user="ana", message="far", msg_type="user",
                         attachment_kind="image", attachment_path="/elsewhere/b.png")
        self.addCleanup(chat.conn.close)           # still open: the rows are in the WAL
        self.load(self.export()["path"])
        self.assertEqual(self.rows(self.new / "data" / "chat.db",
                                   "SELECT message, attachment_path FROM messages ORDER BY id"),
                         [("hello", str(self.new / "inbox" / "a.png")), ("far", "/elsewhere/b.png")])
        self.assertEqual((self.new / "memory" / "raw" / "2026-12-01.jsonl").read_text(),
                         '{"topic": "roses"}\n')

    def test_a_waiting_message_is_the_originals_to_answer(self):
        Inbox(self.home).put(Item(thread_id="operator:ana", source="chat", body="answer me",
                                  sender="ana"))
        result = self.load(self.export()["path"])
        self.assertEqual(self.rows(self.new / "data" / "inbox.db", "SELECT state, outcome, detail"
                                   " FROM inbox WHERE body = 'answer me'"),
                         [("done", "failed", import_home.NOT_CARRIED)])
        self.assertTrue(any("1 message(s)" in n for n in result["notes"]))
        self.assertEqual(self.rows(self.home / "data" / "inbox.db", "SELECT state FROM inbox"),
                         [("queued",)])

    def test_schedules_come_along_and_past_ones_are_named(self):
        soon = int(time.time()) + 3600
        schedule.add("wren", "in 1h", "water them")
        conn = schedule._db()
        conn.execute("INSERT INTO scheduled_jobs (cousin, target_ts, prompt, created_at)"
                     " VALUES ('wren', 1000, 'long ago', 900), ('robin', ?, 'not mine', 900)", (soon,))
        conn.commit()
        conn.close()
        result = self.load(self.export()["path"])
        self.assertEqual(result["schedules"], 1)
        self.assertEqual(self.rows(self.dst / "data" / "scheduled.db",
                                   "SELECT cousin, prompt, status FROM scheduled_jobs"),
                         [("wren", "water them", "pending")])
        self.assertTrue(any("long ago" in n for n in result["notes"]))

    def test_the_harness_memory_follows_the_home_to_its_new_key(self):
        for root in (self.src, self.dst):
            (root / "config" / "harness.toml").write_text(
                'auto_memory_dir = "%s/cli/{home_encoded}/memory"\n' % root)
        from cousin_lib.config import expand_harness_path
        old = expand_harness_path("%s/cli/{home_encoded}/memory" % self.src, self.home)
        old.mkdir(parents=True)
        (old / "roses.md").write_text("they are red\n")
        self.load(self.export()["path"])
        new = expand_harness_path("%s/cli/{home_encoded}/memory" % self.dst, self.new)
        self.assertEqual((new / "roses.md").read_text(), "they are red\n")

    def test_an_unknown_account_and_telegram_are_switched_off_and_said(self):
        toml = self.home / "cousin.toml"
        toml.write_text(toml.read_text().replace("[agent]\n", '[agent]\naccount = "paid"\n')
                        + '\n[telegram]\nenabled = true\ntoken_file = "config/telegram/w.token"\n')
        result = self.load(self.export()["path"])
        import tomllib
        data = tomllib.loads((self.new / "cousin.toml").read_text())
        self.assertNotIn("account", data["agent"])
        self.assertEqual(data["agent"]["runner"], "fake")
        self.assertIs(data["telegram"]["enabled"], False)
        self.assertTrue(any("'paid'" in n for n in result["notes"]))
        self.assertTrue(any("Telegram" in n for n in result["notes"]))

    def test_a_fresh_machine_gets_the_law_and_the_shared_rules(self):
        (self.src / "config" / "law.md").write_text("the law\n")
        (self.src / "config" / "harness.toml").write_text(
            'transcripts_dir = "%s/.claude/x"\n' % pathlib.Path.home())
        (self.src / "shared").mkdir()
        (self.src / "shared" / "reference_a.md").write_text("a rule\n")
        path = self.export()["path"]
        with mock.patch.object(pathlib.Path, "home", return_value=pathlib.Path("/srv/new")):
            self.load(path, fresh=True)
        self.assertEqual((self.dst / "config" / "law.md").read_text(), "the law\n")
        self.assertEqual((self.dst / "shared" / "reference_a.md").read_text(), "a rule\n")
        self.assertIn('"/srv/new/.claude/x"', (self.dst / "config" / "harness.toml").read_text())

    def test_an_install_that_exists_keeps_its_own_law(self):
        (self.src / "config" / "law.md").write_text("the law\n")
        (self.dst / "config" / "law.md").write_text("our law\n")
        self.load(self.export()["path"])
        self.assertEqual((self.dst / "config" / "law.md").read_text(), "our law\n")


class TestWhatStaysBehind(BundleCase):
    def setUp(self):
        super().setUp()
        for rel, text in (("scratch/big.bin", "x" * 5000), ("legacy/old.md", "old"),
                          ("run/x.sock.txt", "r"), ("notes/node_modules/m.js", "m"),
                          ("data/runner-session.json", "{}"), (".secrets/ha_token", "s3cret-ha"),
                          ("scripts/.env", "KEY=s3cret-env"), ("notes/tls.key", "s3cret-tls")):
            (self.home / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.home / rel).write_text(text)
        (self.home / "notes" / "out").symlink_to("/etc")
        (self.home / "notes" / "in").symlink_to("../STATUS.md")
        mcp = self.home / ".mcp.json"
        data = json.loads(mcp.read_text())
        data["mcpServers"]["web"] = {"url": "http://x", "headers": {"Authorization": "s3cret-mcp"},
                                     "env": {"API_KEY": "${KEEP}", "LEVEL": "1"}}
        mcp.write_text(json.dumps(data))
        (self.src / "config" / "telegram").mkdir()
        (self.src / "config" / "telegram" / "w.token").write_text("s3cret-bot")
        toml = self.home / "cousin.toml"
        toml.write_text(toml.read_text() + '\n[telegram]\ntoken_file = "config/telegram/w.token"\n')

    SECRETS = ("s3cret-ha", "s3cret-env", "s3cret-tls", "s3cret-mcp", "s3cret-bot")

    def everything_in(self, path):
        """Every byte in the file, each packed part unpacked."""
        import gzip
        with zipfile.ZipFile(path) as zf:
            return b"".join(gzip.decompress(zf.read(n)) if n.endswith(".gz") else zf.read(n)
                            for n in zf.namelist())

    def test_folders_and_the_open_session_are_left_out_and_named(self):
        manifest = self.export()["manifest"]
        left = {e["path"]: e for e in manifest["left_out"]}
        self.assertEqual(left["scratch"]["bytes"], 5000)
        self.assertEqual({p: e["why"] for p, e in left.items()}, {
            "scratch": "default", "legacy": "default", "run": "default",
            "notes/node_modules": "default", "data/runner-session.json": "session",
            "notes/out": "link out of the home"})

    def test_the_include_and_exclude_lists(self):
        toml = self.home / "cousin.toml"
        toml.write_text(toml.read_text() + '\n[export]\ninclude = ["legacy"]\nexclude = ["notes"]\n')
        files = self.export()["manifest"]["files"]
        self.assertIn("legacy/old.md", files)
        self.assertFalse([f for f in files if f.startswith("notes/")])

    def test_no_secret_is_in_the_file_unless_asked_for(self):
        result = self.export()
        blob = self.everything_in(result["path"])
        for secret in self.SECRETS:
            self.assertNotIn(secret.encode(), blob, secret)
        self.assertEqual(sorted(result["manifest"]["secrets"]["names"]), sorted([
            "home/.secrets/ha_token", "home/scripts/.env", "home/notes/tls.key",
            "home/.mcp.json (web: Authorization)", "root/config/telegram/w.token"]))

    def test_including_the_secrets_folder_by_name_does_not_open_it(self):
        blob = self.everything_in(self.export(include=[".secrets", "scripts/.env"])["path"])
        for secret in self.SECRETS:
            self.assertNotIn(secret.encode(), blob, secret)

    def test_with_a_passphrase_they_travel_encrypted_and_land_in_place(self):
        path = self.export(passphrase=PASS)["path"]
        blob = self.everything_in(path)
        for secret in self.SECRETS:
            self.assertNotIn(secret.encode(), blob, secret)
        self.load(path, passphrase=PASS)
        for rel, secret in ((".secrets/ha_token", "s3cret-ha"), ("scripts/.env", "KEY=s3cret-env"),
                            ("notes/tls.key", "s3cret-tls")):
            self.assertEqual((self.new / rel).read_text(), secret)
            self.assertEqual((self.new / rel).stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.dst / "config" / "telegram" / "w.token").read_text(), "s3cret-bot")
        web = json.loads((self.new / ".mcp.json").read_text())["mcpServers"]["web"]
        self.assertEqual(web["headers"]["Authorization"], "s3cret-mcp")
        self.assertEqual(web["env"], {"API_KEY": "${KEEP}", "LEVEL": "1"})

    def test_a_wrong_passphrase_imports_nothing(self):
        path = self.export(passphrase=PASS)["path"]
        with self.assertRaisesRegex(BundleError, "wrong passphrase"):
            self.load(path, passphrase="not the right one")
        self.assertFalse((self.dst / "cousins").exists() and any((self.dst / "cousins").iterdir()))

    def test_secrets_left_packed_can_be_unpacked_later(self):
        path = self.export(passphrase=PASS)["path"]
        result = self.load(path)
        self.assertFalse((self.new / ".secrets").exists())
        self.assertTrue(any("--secrets-only" in n for n in result["notes"]))
        import_home.import_secrets(path, self.dst, PASS)
        self.assertEqual((self.new / ".secrets" / "ha_token").read_text(), "s3cret-ha")

    def test_a_short_passphrase_is_refused(self):
        with self.assertRaisesRegex(BundleError, "at least"):
            self.export(passphrase="short")
        self.assertEqual(list(self.out.iterdir()), [])


class TestRefusals(BundleCase):
    def rebuilt(self, path, change):
        """The file with `change(members)` applied to its parts."""
        with zipfile.ZipFile(path) as zf:
            members = {n: zf.read(n) for n in zf.namelist()}
        change(members)
        out = self.out / "changed.pyz"
        with zipfile.ZipFile(out, "w") as zf:
            for name, data in members.items():
                zf.writestr(name, data)
        return out

    def nothing_there(self):
        cousins = self.dst / "cousins"
        return not cousins.exists() or not any(cousins.iterdir())

    def test_a_cousin_of_that_name_is_never_overwritten(self):
        path = self.export()["path"]
        self.load(path)
        (self.new / "STATUS.md").write_text("mine")
        with self.assertRaisesRegex(BundleError, "exists"):
            self.load(path)
        self.assertEqual((self.new / "STATUS.md").read_text(), "mine")

    def test_a_damaged_part(self):
        def flip(members):
            data = bytearray(members[bundle.HOME])
            data[len(data) // 2] ^= 1
            members[bundle.HOME] = bytes(data)
        with self.assertRaisesRegex(BundleError, "damaged"):
            self.load(self.rebuilt(self.export()["path"], flip))
        self.assertTrue(self.nothing_there())

    def test_a_newer_or_another_major_framework(self):
        path = self.export()["path"]
        for running, words in (("4.0.0", "upgrade this install"), ("5.0.0", "major")):
            with mock.patch.object(import_home.version, "version", return_value=running), \
                    self.assertRaisesRegex(BundleError, words):
                self.load(path)
        self.assertTrue(self.nothing_there())

    def test_a_path_that_leaves_the_home(self):
        import hashlib
        for name in ("../../evil", "/tmp/evil"):
            def plant(members, name=name):
                members[bundle.HOME] = bundle.tar_bytes({name: (b"x", 0o644)})
                manifest = json.loads(members[bundle.MANIFEST])
                manifest["sha256"][bundle.HOME] = hashlib.sha256(members[bundle.HOME]).hexdigest()
                members[bundle.MANIFEST] = json.dumps(manifest).encode()
            with self.assertRaisesRegex(BundleError, "refused"):
                self.load(self.rebuilt(self.export(exclude=[])["path"], plant))
            for path in self.out.iterdir():
                path.unlink()
        self.assertTrue(self.nothing_there())

    def test_a_failure_after_the_home_is_placed_takes_it_away(self):
        path = self.export()["path"]
        with mock.patch("cousin_lib.mcp_server.refresh_mcp_json", side_effect=OSError("full")), \
                self.assertRaisesRegex(BundleError, "home removed"):
            self.load(path)
        self.assertTrue(self.nothing_there())

    def test_an_export_that_fails_leaves_no_file(self):
        with mock.patch.object(export_home, "framework_part", side_effect=BundleError("no git")), \
                self.assertRaises(BundleError):
            self.export()
        self.assertEqual(list(self.out.iterdir()), [])

    def test_never_into_its_own_home(self):
        with self.assertRaisesRegex(BundleError, "outside the home"):
            export_home.export(self.home, self.src, self.home)


class TestCommands(BundleCase):
    def run_main(self, main, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = main([str(a) for a in argv])
        return rc, out.getvalue(), err.getvalue()

    def test_export_then_import_start(self):
        rc, out, _ = self.run_main(export_home.export_main, "wren", "--root", self.src,
                                   "--out", self.out)
        self.assertEqual(rc, 0)
        [path] = self.out.iterdir()
        self.assertIn(str(path), out)
        self.assertEqual(path.stat().st_mode & 0o777, 0o700)
        rc, out, _ = self.run_main(import_home.import_main, path, "--root", self.dst)
        self.assertEqual(rc, 0)
        self.assertIn("it is held", out)
        self.assertTrue(supervisor.is_held(self.new))

    def test_start_without_a_supervisor_takes_the_hold_away(self):
        path = self.export()["path"]
        rc, out, _ = self.run_main(import_home.import_main, path, "--root", self.dst, "--start")
        self.assertEqual(rc, 0)
        self.assertIn("starts with the supervisor", out)
        self.assertFalse(supervisor.is_held(self.new))

    def test_a_dry_run_writes_nothing(self):
        rc, out, _ = self.run_main(export_home.export_main, "wren", "--root", self.src,
                                   "--out", self.out, "--dry-run")
        self.assertEqual((rc, list(self.out.iterdir())), (0, []))
        self.assertIn("files", out)

    def test_the_report_names_what_stays_behind(self):
        for repo, folder, skill in (("garden", "wren", "prune"), ("garden", "shared", "water")):
            d = self.src / "skills" / repo / folder / skill
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text("x")
        (self.home / "legacy").mkdir(exist_ok=True)
        (self.home / "legacy" / "old").write_text("x" * 2000)
        (self.home / "tmp").mkdir(exist_ok=True)
        rc, out, _ = self.run_main(export_home.export_main, "wren", "--root", self.src,
                                   "--out", self.out, "--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn("legacy (2.0 KB)", out)
        self.assertNotIn("(0 B)", out)
        self.assertIn("other install): garden:prune, shared:water", out)

    def test_an_unknown_cousin_is_refused(self):
        rc, _, err = self.run_main(export_home.export_main, "nobody", "--root", self.src)
        self.assertEqual(rc, 2)
        self.assertIn("no cousin 'nobody'", err)


class TestTheFileRuns(BundleCase):
    """The file as a person runs it, with this python and no cousin_lib on
    its path."""

    def run_file(self, path, *argv, **env):
        return subprocess.run([sys.executable, "-I", str(path), *map(str, argv)], cwd=self.base,
                              capture_output=True, text=True, timeout=120,
                              env=dict(os.environ, **env))

    def test_list_says_what_is_in_it(self):
        r = self.run_file(self.export()["path"], "--list")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["slug"], "wren")

    def test_it_hands_itself_to_the_install_that_is_there(self):
        path = self.export()["path"]
        command = self.dst / ".venv" / "bin" / "cousin-import"
        command.parent.mkdir(parents=True)
        command.write_text("#!/bin/sh\nPYTHONPATH=%s exec %s -m cousin_lib.import_home \"$@\"\n"
                           % (REPO, sys.executable))
        command.chmod(0o755)
        r = self.run_file(path, "--root", self.dst)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("it is held", r.stdout)
        self.assertTrue((self.new / "cousin.toml").is_file())

    def test_a_folder_that_is_no_install_is_left_alone(self):
        other = self.base / "photos"
        other.mkdir()
        (other / "a.jpg").write_text("x")
        r = self.run_file(self.export()["path"], "--root", other)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no cousin-import", r.stderr)
        self.assertEqual([p.name for p in other.iterdir()], ["a.jpg"])

    def test_the_checkout_it_lays_down_is_the_exported_commit(self):
        from cousin_lib import bundle_boot
        path, root = self.export()["path"], self.base / "new" / "root"
        with zipfile.ZipFile(path) as zf, mock.patch.object(bundle_boot, "environment"), \
                contextlib.redirect_stdout(io.StringIO()):
            manifest = json.loads(zf.read(bundle.MANIFEST))
            bundle_boot.lay_down(zf, manifest, root)
        head = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()
        self.assertEqual(head, manifest["framework"]["commit"])
        self.assertTrue((root / "cousin_lib" / "version.py").is_file())
        self.assertEqual(sorted(p.name for p in root.parent.iterdir()), ["root"])

    def test_a_failed_package_install_leaves_no_root(self):
        from cousin_lib import bundle_boot
        path, root = self.export()["path"], self.base / "new" / "root"
        with zipfile.ZipFile(path) as zf, contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(bundle_boot, "environment", side_effect=SystemExit(2)), \
                self.assertRaises(SystemExit):
            bundle_boot.lay_down(zf, json.loads(zf.read(bundle.MANIFEST)), root)
        self.assertFalse(root.exists())


if __name__ == "__main__":
    unittest.main()
