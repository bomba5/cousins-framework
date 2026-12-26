"""A cousin exported to one file and imported somewhere else.

The round trip runs on a real home made by spawn.create_cousin, in a
temporary root, with the framework this checkout is; what the target gets
is read from its disk. bundle_boot.py runs as a person runs it, in a
process of its own, with the network parts (git's origin, the package
install) left out."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from cousin_lib import (bundle, export_home, import_home, schedule, spawn, standby_mirror,
                        supervisor, version)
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
        if kw.get("passphrase") == PASS and not importlib.util.find_spec("cryptography"):
            self.skipTest("needs the sdk extra")
        return export_home.export(self.home, self.src, self.out, **kw)

    def load(self, path, **kw):
        os.environ["FRAMEWORK_ROOT"] = str(self.dst)
        return import_home.import_file(path, self.dst, **kw)

    def rows(self, db, sql, *args):
        conn = sqlite3.connect(db)
        self.addCleanup(conn.close)
        return conn.execute(sql, args).fetchall()

    def first_import(self):
        """The mark bundle_boot.py leaves in a root it laid down."""
        (self.dst / bundle.FIRST).parent.mkdir()
        (self.dst / bundle.FIRST).touch()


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

    def test_it_is_marked_until_all_of_it_is_in(self):
        """What a promote that was cut goes by (standby_mirror.left_behind)."""
        path, mark, seen, real = self.export()["path"], self.new / import_home.IMPORTING, [], \
            import_home._schedules
        self.assertEqual(import_home.IMPORTING, standby_mirror.IMPORTING)
        self.assertEqual(import_home.NOT_STARTED, standby_mirror.NOT_STARTED)

        def last(*args):
            seen.append(mark.exists())
            if len(seen) == 1:
                raise OSError("disk full")
            return real(*args)

        def killed(folder, *args, **kw):          # in the middle of taking the home away again
            if (Path(folder) / "home" / "cousin.toml").exists():
                raise KeyboardInterrupt
            return rmtree(folder, *args, **kw)
        rmtree = import_home.shutil.rmtree
        with mock.patch.object(import_home, "_schedules", last):
            with mock.patch.object(import_home.shutil, "rmtree", killed), \
                    self.assertRaises(KeyboardInterrupt):
                self.load(path)
            self.assertFalse(self.new.exists())   # no half home under its name
            self.load(path)
        self.assertEqual((seen, mark.exists()), ([True, True], False))
        self.assertEqual([p.name for p in self.new.parent.iterdir()], ["wren"])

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
        self.first_import()
        (self.src / "config" / "law.md").write_text("the law\n")
        (self.src / "config" / "harness.toml").write_text(
            'transcripts_dir = "%s/.claude/x"\n' % pathlib.Path.home())
        (self.src / "shared").mkdir()
        (self.src / "shared" / "reference_a.md").write_text("a rule\n")
        path = self.export()["path"]
        with mock.patch.object(pathlib.Path, "home", return_value=pathlib.Path("/srv/new")):
            self.assertTrue(self.load(path)["fresh"])
        self.assertFalse((self.dst / bundle.FIRST).exists())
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

    def test_without_the_package_secrets_are_refused_and_no_file_is_left(self):
        with mock.patch.dict(sys.modules, {"cryptography.hazmat.primitives.ciphers.aead": None}):
            with self.assertRaisesRegex(BundleError, "sdk extra"):
                export_home.export(self.home, self.src, self.out, passphrase=PASS)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_a_short_passphrase_is_refused(self):
        with self.assertRaisesRegex(BundleError, "at least"):
            self.export(passphrase="short")
        self.assertEqual(list(self.out.iterdir()), [])


class TestWhatIsASecret(BundleCase):
    """export_secrets.py: decided wide, and everything it takes out is named."""

    def put(self, rel, text):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def servers(self, **servers):
        path = self.home / ".mcp.json"
        data = json.loads(path.read_text())
        data["mcpServers"].update(servers)
        path.write_text(json.dumps(data))

    def exported(self, **kw):
        """(all of the file but the framework's code, the names of the
        secrets, the manifest)."""
        import gzip
        result = self.export(**kw)
        with zipfile.ZipFile(result["path"]) as zf:
            blob = b"".join(gzip.decompress(zf.read(n)) if n.endswith(".gz") else zf.read(n)
                            for n in zf.namelist() if n not in (bundle.MAIN, bundle.FRAMEWORK)
                            ).decode("latin-1")
        os.unlink(result["path"])
        return blob, result["manifest"]["secrets"]["names"], result["manifest"]

    def test_files_by_name_by_place_and_by_what_points_to_them(self):
        toml = self.home / "cousin.toml"
        toml.write_text(toml.read_text().replace(
            "[agent]\n", '[agent]\napi_key_file = "cousins/wren/plain-name"\n')
            + '\n[telegram]\ntoken_file = "cousins/wren/another"\n[extra]\nkey_path = "by-place"\n'
            + 'key_files = ["%s"]\nwifi_password = "%s"\n' % (self.home / "in-a-list", self.home / "by-key"))
        self.put("by-path", "MARK")
        self.servers(w={"env": {"SIGNING_KEY": str(self.home / "by-path")}})
        rels = ["plain-name", "another", "by-path", "by-place", "in-a-list", "by-key", ".npmrc", ".git-credentials", ".aws/credentials",
                ".envrc", "keys/a.p12", ".ssh/id_ed25519", "scripts/ha_token", "secrets/x",
                "google/token.json", "Backup.KEY", ".config/gcloud/access.db", "opencode/auth.json",
                ".env-prod", "rclone.conf", ".mcp-auth/v1/x_tokens.json", "secrets.yaml", ".config/hub"]
        for rel in rels:
            self.put(rel, "MARK")
        self.put("private/tok", "MARK")
        (self.home / ".secrets").symlink_to("private")
        git = ["proj/.git/config", "proj/.git/modules/s/config", "proj/.git/config.worktree",
               "bare/config", ".gitconfig"]
        for rel in git:
            self.put(rel, '[remote "o"]\n\turl = https://ana:MARK@example.com/x\n')
        blob, names, _ = self.exported()
        self.assertEqual(re.findall(r"MARK\d*", blob), [])
        self.assertEqual(sorted(names), sorted("home/" + rel for rel in rels + git + ["private/tok"]))

    def test_what_a_link_to_a_secret_points_to(self):
        self.put("store/real", "MARK1")
        self.put("store/deep/real", "MARK2")
        self.put(".secrets/a", "MARK3")
        (self.home / ".secrets" / "b").symlink_to("../store/real")
        self.put("private/tok", "MARK4")
        (self.home / "private" / "more").symlink_to("../store/deep")
        (self.home / ".aws").symlink_to("private")
        blob, names, _ = self.exported()
        self.assertEqual(re.findall(r"MARK\d*", blob), [])
        self.assertEqual(sorted(names), ["home/" + rel for rel in (
            ".secrets/a", "private/tok", "store/deep/real", "store/real")])
        path = self.export(passphrase=PASS)["path"]
        self.load(path, passphrase=PASS)
        for rel, text in ((".secrets/b", "MARK1"), (".aws/more/real", "MARK2"), (".aws/tok", "MARK4")):
            self.assertEqual((self.new / rel).read_text(), text)

    def link(self, rel, to):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(to)

    def test_a_file_is_judged_by_each_name_a_link_gives_it(self):
        mcp = '{"mcpServers": {"w": {"env": {"A_TOKEN": "MARK"}}}}'
        git = '[url "https://ana:MARK@example.com/"]\n\tinsteadOf = x:\n'
        hidden = {"dot/git": git, "dot/hosts": "MARK", "dot/oc": mcp, "dot/docker/config.json": "MARK",
                  "dot/config/gcloud/access.db": "MARK", "dot/config/hub": "MARK", "far/hosts.yml": "MARK"}
        for rel, text in hidden.items():
            self.put(rel, text)
        self.link(".gitconfig", "dot/git")
        self.link("sub/.config/gh/hosts.yml", "../../../dot/hosts")
        self.link("opencode.json", "dot/oc")
        self.link(".docker", "dot/docker")
        self.link(".config", "dot/config")
        self.link("dot/config/gh", "../../far")            # .config/gh/hosts.yml through two links
        self.link("dot/config/round", "..")
        plain = {"dot/config/app.toml": "a", "shared/a.txt": "a", "far/note.md": "a", "dot/pub": "a"}
        for rel, text in plain.items():
            self.put(rel, text)
        self.link("proj/config", "../shared")              # a folder is no git config
        self.link("a.key.pub", "dot/pub")
        blob, names, manifest = self.exported()
        self.assertEqual(re.findall(r"MARK\d*", blob), [])
        self.assertEqual(sorted(names), sorted("home/" + rel for rel in hidden))
        self.assertLessEqual(set(plain), set(manifest["files"]))
        path = self.export(passphrase=PASS)["path"]
        self.load(path)
        self.assertTrue((self.new / ".docker").is_dir())
        import_home.import_secrets(path, self.dst, PASS)
        for rel in (".config/gh/hosts.yml", ".docker/config.json", ".config/gcloud/access.db"):
            self.assertEqual((self.new / rel).read_text(), "MARK")

    def test_a_second_name_that_ends_alike_does_not_hide_the_first(self):
        self.put("dot/hosts", "MARK")
        self.link(".config/gh/hosts.yml", "../../dot/hosts")
        for rel in ("a", "x"):                             # a/gh/hosts.yml, handled before or after it
            self.link(rel, ".config")
        for rel in ("b/gh/hosts.yml", "y/gh/hosts.yml"):
            self.link(rel, "../../dot/hosts")
        blob, names, _ = self.exported()
        self.assertEqual((re.findall("MARK", blob), names), ([], ["home/dot/hosts"]))

    def test_a_link_to_settings_that_travel_emptied_leaves_them_so(self):
        self.servers(w={"env": {"A_TOKEN": "MARK"}})
        self.put(".secrets/a", "MARK")
        self.link(".secrets/mcp", "../.mcp.json")
        self.link("sub/.mcp.json", "../.mcp.json")
        blob, names, manifest = self.exported()
        self.assertEqual(re.findall(r"MARK\d*", blob), [])
        self.assertEqual(sorted(names), ["home/.mcp.json (w: A_TOKEN)", "home/.secrets/a"])
        self.assertIn(".mcp.json", manifest["files"])

    def settings_behind(self, link, real):
        """`link` (.claude or the file in it) is a link to dot/, and a token
        in a permission rule keeps the settings, `real`, out of the file."""
        settings, allow = self.home / ".claude" / "settings.json", ["Bash(x eyJhbGciMARK.eyJzdWIiMARK)"]
        text = json.dumps(dict(json.loads(settings.read_text()), permissions={
            "allow": allow, "deny": ["Read(%s/private/**)" % self.home]}))
        settings.write_text(text)
        (self.home / "dot").mkdir()
        (self.home / link).rename(self.home / "dot" / "x")
        self.link(link, "../dot/x" if "/" in link else "dot/x")
        blob, names, _ = self.exported()
        self.assertEqual(re.findall(r"MARK\d*", blob), [])
        self.assertEqual(sorted(names), sorted({"home/" + real, "home/dot/x" + real[len(link):]}
                                               if real.startswith(link) else {"home/" + real}))
        path = self.export(passphrase=PASS)["path"]
        self.load(path)
        made = (self.new / real).read_text()
        import_home.import_secrets(path, self.dst, PASS)
        self.assertEqual((self.new / (real + ".before-secrets")).read_text(), made)
        later = (self.new / ".claude" / "settings.json").read_text()
        shutil.rmtree(self.new)
        self.load(path, passphrase=PASS)
        for text in (later, (self.new / ".claude" / "settings.json").read_text()):
            now = json.loads(text)
            self.assertEqual(now["permissions"], {
                "allow": allow, "deny": ["Read(%s/private/**)" % self.new]})
            self.assertEqual(now["hooks"], json.loads(made)["hooks"])

    def test_a_linked_settings_file_with_a_token_comes_back_as_this_installs_own(self):
        self.settings_behind(".claude/settings.json", ".claude/settings.json")

    def test_settings_in_a_linked_folder_come_back_as_this_installs_own(self):
        self.settings_behind(".claude", "dot/x/settings.json")
        self.assertTrue((self.new / ".claude").is_symlink())

    def test_a_link_to_a_secret_alone_in_its_folder_can_be_written_through(self):
        self.put("alone/npmrc", "MARK")
        self.link(".npmrc", "alone/npmrc")
        self.load(self.export()["path"])
        (self.new / ".npmrc").write_text("put back by hand")
        self.assertEqual((self.new / "alone" / "npmrc").read_text(), "put back by hand")

    def test_settings_that_are_links_travel_as_files_and_their_targets_stay(self):
        self.servers(w={"command": "x", "env": {"A_TOKEN": "MARK1"}})
        (self.home / "dotfiles").mkdir()
        (self.home / ".mcp.json").rename(self.home / "dotfiles" / "servers.json")
        (self.home / ".mcp.json").symlink_to("dotfiles/servers.json")
        settings = self.home / ".claude" / "settings.json"
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()), env={"A_KEY": "MARK2"})))
        (self.home / ".claude").rename(self.home / "dotfiles" / "claude")
        (self.home / ".claude").symlink_to("dotfiles/claude")
        blob, names, _ = self.exported()
        self.assertEqual(re.findall(r"MARK\d*", blob), [])
        self.assertEqual(sorted(names), ["home/.mcp.json (w: A_TOKEN)", "home/dotfiles/claude/settings.json",
                                         "home/dotfiles/servers.json"])
        blob, names, _ = self.exported(exclude=[".mcp.json"])
        self.assertEqual(re.findall(r"MARK\d*", blob), [])
        self.load(self.export()["path"])
        self.assertEqual(json.loads((self.new / ".mcp.json").read_text())["mcpServers"]["w"],
                         {"command": "x", "env": {"A_TOKEN": ""}})
        self.assertIn("hooks", json.loads((self.new / ".claude" / "settings.json").read_text()))

    def test_what_only_looks_like_one_is_carried(self):
        plain = ["notes/token-costs.md", ".env.example", "keys/a.pub", "proj/.git/config",
                 "sub/.mcp.json", "memory/keys.md", "model/added_tokens.json"]
        for rel in plain:
            self.put(rel, '{"mcpServers": {}}' if rel.endswith("json") else "[core]\n")
        env = {"LEVEL": "1", "HOST": "192.0.2.4", "MAX_TOKENS": "32000", "MODEL": "claude-sonnet-5-6",
               "KEY_FILE": "/etc/ssl/a.key", "A_TOKEN": "${A_TOKEN}", "URL": "http://192.0.2.4:8123/api",
               "B_TOKEN": "${B_TOKEN:-}"}
        self.servers(w={"command": "/usr/bin/x", "args": ["--port", "80", "--config", "a.toml"],
                        "env": env, "headers": {"Authorization": "Bearer ${A_TOKEN}"}})
        _, names, manifest = self.exported()
        self.assertEqual(names, [])
        self.assertLessEqual(set(plain), set(manifest["files"]))

    def test_every_form_of_a_credential_in_the_mcp_file(self):
        self.servers(w={
            "args": ["--api-key", "MARK1", "--token=MARK2", "-e", "DB_PASS=MARK3", "--header",
                     "Authorization: Bearer MARK4", "https://h/x?token=MARK5", "keep-me",
                     "exec x --token $A_TOKEN"],
            "url": "https://h/sse?api_key=MARK6", "oauth": {"clientSecret": "MARK7"},
            "env": {"TOKEN": "MARK8", "APIKEY": "MARK9", "GITHUB_PAT": "MARK10", "PASSWORD": "1234",
                    "DATABASE_URL": "postgres://u:MARK11@h/d", "X_TOKEN": "${X:-MARK12}",
                    "ID": "a8Kd83jdKs92kdKs92kd0", "DB_PASSWORD": "$MARK15$2026"},
            "headers": {"X-Auth": "MARK13", "Cookie": "MARK14"}})
        blob, names, _ = self.exported()
        self.assertEqual(re.findall(r"MARK\d*", blob), [])
        self.assertEqual([x for x in ("a8Kd83jdKs92kdKs92kd0", '"1234"') if x in blob], [])
        self.assertTrue("keep-me" in blob and "exec x --token $A_TOKEN" in blob)
        self.assertEqual(sorted(names), sorted("home/.mcp.json (w: %s)" % name for name in (
            "--api-key", "token", "DB_PASS", "Authorization", "args", "url", "clientSecret", "TOKEN",
            "APIKEY", "GITHUB_PAT", "PASSWORD", "DATABASE_URL", "X_TOKEN", "ID", "X-Auth", "Cookie",
            "DB_PASSWORD")))

    def test_copies_other_tools_configs_and_the_settings(self):
        mcp = '{"mcpServers": {"w": {"env": {"A_TOKEN": "MARK"}}}}'
        for rel, text in ((".mcp.json.bak", mcp), ("sub/.mcp.json", mcp), (".mcp.json.old", "{torn MARK"),
                          (".claude/settings.json.bak", '{"env": {"A_KEY": "MARK"}}')):
            self.put(rel, text)
        settings = self.home / ".claude" / "settings.json"
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()),
                                            env={"ANTHROPIC_API_KEY": "MARK", "LEVEL": "1"})))
        self.put(".claude/settings.local.json", json.dumps({"permissions": {"allow": [
            "Bash(curl -H 'Authorization: Bearer eyJhbGciMARK.eyJzdWIiMARK' http://h)"]}}))
        blob, names, _ = self.exported()
        self.assertEqual(re.findall(r"MARK\d*", blob), [])
        self.assertEqual(sorted(names), sorted([
            "home/.mcp.json.bak", "home/sub/.mcp.json", "home/.mcp.json.old",
            "home/.claude/settings.json.bak", "home/.claude/settings.local.json",
            "home/.claude/settings.json (ANTHROPIC_API_KEY)"]))

    def test_settings_that_cannot_be_read_and_a_key_in_cousin_toml_stop_the_export(self):
        self.put(".mcp.json", '{"mcpServers": {"w": {"env": {"A_TOKEN": "MARK"}},}}')
        with self.assertRaisesRegex(BundleError, "repair it first"):
            self.export()
        self.assertNotIn("MARK", self.exported(exclude=[".mcp.json"])[0])
        self.put(".mcp.json", "{}")
        toml = self.home / "cousin.toml"
        fine = toml.read_text() + '\n[extra]\nx_token_file = "a"\nx_key_env = "A_KEY"\nmax_tokens = "9"\n'
        fine += 'env_secrets = ["A_TOKEN"]\nkey_path = "a/b"\ntoken_command = "pass show x"\n'
        for more, where in (('url = "https://ana:pw@example.com"', "url"), ('api_key = "x"', "api_key"),
                            ('passwords = ["a b", "x"]', "passwords"),
                            ('home_token = "x"', "home_token"), ('filePassword = "x"', "filePassword"),
                            ('socket_secret_2 = "/x"', "socket_secret_2")):
            toml.write_text(fine + more + "\n")
            with self.assertRaisesRegex(BundleError, "cousin.toml holds a credential at extra." + where):
                self.export()
        toml.write_text(fine)
        self.assertEqual(self.exported()[1], [])

    def test_an_excluded_secret_is_not_carried_with_a_passphrase_either(self):
        self.put(".secrets/a", "MARK")
        self.put(".secrets/old/b", "MARK")
        self.put("x.key", "MARK")
        _, names, manifest = self.exported(exclude=[".secrets/old", "x.key"], passphrase=PASS)
        self.assertEqual(names, ["home/.secrets/a"])
        self.assertIn(".secrets/old/b", [e["path"] for e in manifest["left_out"]])
        _, names, manifest = self.exported(exclude=[".secrets", "x.key"], passphrase=PASS)
        self.assertEqual(names, [])
        self.assertLessEqual({(".secrets", "excluded"), ("x.key", "excluded")},
                             {(e["path"], e["why"]) for e in manifest["left_out"]})

    def test_what_a_link_in_a_folder_left_out_points_to(self):
        toml = self.home / "cousin.toml"
        toml.write_text(toml.read_text() + '\n[extra]\nkey_dir = "hold"\n')
        rels = ["stash/one", "stash/two", "stash/three", "stash/four/deep", "stash/five", "stash/six"]
        for rel in rels + ["hold/k"]:
            self.put(rel, "MARK")
        self.put("stash/note", "a")
        self.link(".secrets/t", "../stash/one")
        self.link(".config/gh/hosts.yml", "../../stash/two")
        self.link("hold/t", "../stash/three")
        self.link("legacy/.ssh", "../stash/four")          # left out without being asked
        self.link("legacy/note", "../stash/note")
        self.link("legacy/old/.ssh/bk/one", "../../../../stash/five")
        self.link("work/bk/one", "../../stash/five")       # the same end of a name, and no secret
        self.link(".secrets/d", "../legacy/more")          # through a folder that is left out as well
        self.link("legacy/more/x", "../../stash/six")
        blob, names, manifest = self.exported(exclude=[".secrets", ".config", "hold"])
        self.assertEqual(re.findall(r"MARK\d*", blob), [])
        self.assertEqual(sorted(names), sorted("home/" + rel for rel in rels))
        self.assertIn("stash/note", manifest["files"])
        self.assertLessEqual({".secrets", ".config", "hold", "legacy"},
                             {e["path"] for e in manifest["left_out"]})

    def test_settings_that_stayed_behind_whole_come_back_whole(self):
        settings = self.home / ".claude" / "settings.json"
        allow = ["Bash(curl -H 'Authorization: Bearer eyJhbGciMARK.eyJzdWIiMARK' http://h)"]
        settings.write_text(json.dumps(dict(
            json.loads(settings.read_text()), env={"LEVEL": "7"}, hooks={},
            permissions={"allow": allow, "deny": ["Read(%s/private/**)" % self.home]})))
        path = self.export(passphrase=PASS)["path"]
        self.load(path)
        settings = self.new / ".claude" / "settings.json"
        made = settings.read_text()
        self.assertNotIn("permissions", json.loads(made))
        written, _kept, gone = import_home.import_secrets(path, self.dst, PASS)
        self.assertEqual((written, gone), ([".claude/settings.json"], []))
        now = json.loads(settings.read_text())
        self.assertEqual((now["permissions"], now["env"]), (
            {"allow": allow, "deny": ["Read(%s/private/**)" % self.new]}, {"LEVEL": "7"}))
        self.assertEqual(now["hooks"], json.loads(made)["hooks"])
        self.assertEqual(settings.stat().st_mode & 0o777, 0o600)
        self.assertEqual((settings.parent / "settings.json.before-secrets").read_text(), made)

    def test_emptied_credentials_are_put_back_where_they_were(self):
        self.servers(w={"args": ["--token=MARK1", "--at", str(self.home)], "env": {"A_TOKEN": "MARK2"}},
                     gone={"env": {"B_TOKEN": "MARK3"}}, mine={"env": {"C_TOKEN": "MARK4"}})
        path = self.export(passphrase=PASS)["path"]
        self.load(path)
        now = json.loads((self.new / ".mcp.json").read_text())
        self.assertEqual(now["mcpServers"]["w"]["args"][0], "--token=")
        del now["mcpServers"]["gone"]
        now["mcpServers"]["mine"]["env"]["C_TOKEN"] = "a newer one"
        (self.new / ".mcp.json").write_text(json.dumps(now))
        written, _kept, gone = import_home.import_secrets(path, self.dst, PASS)
        after = json.loads((self.new / ".mcp.json").read_text())["mcpServers"]
        self.assertEqual(after["w"], {"args": ["--token=MARK1", "--at", str(self.new)],
                                      "env": {"A_TOKEN": "MARK2"}})
        self.assertEqual(after["mine"]["env"]["C_TOKEN"], "a newer one")
        self.assertEqual(after["cousin"], now["mcpServers"]["cousin"])
        self.assertEqual((len(written), gone), (2, [".mcp.json (gone)"]))


class TestLiveAndOdd(BundleCase):
    def test_a_file_that_goes_away_in_the_listing_is_counted(self):
        gone, real = self.home / "memory" / "x.tmp", os.scandir
        gone.write_text("x")

        class Rows(list):
            __enter__, __exit__ = lambda self: iter(self), lambda *_: None

        def scandir(folder):
            rows = Rows(real(folder))
            if str(folder).endswith("/memory"):
                gone.unlink(missing_ok=True)
            return rows
        with mock.patch.object(export_home.os, "scandir", scandir):
            self.assertEqual(self.export()["manifest"]["gone"], 1)

    def test_a_repository_after_gc_arrives_working(self):
        def git(where, *argv):
            return subprocess.run(["git", "-C", str(where), "-c", "user.name=t", "-c",
                                   "user.email=t@example.com", "-c", "commit.gpgsign=false", "-c",
                                   "maintenance.auto=false", *argv],
                                  capture_output=True, text=True)
        repo = self.home / "projects" / "x"
        repo.mkdir(parents=True)
        (repo / "a").write_text("a")
        for argv in (("init", "-q"), ("add", "a"), ("commit", "-qm", "a"), ("gc", "-q")):
            self.assertEqual(git(repo, *argv).returncode, 0, argv)
        self.load(self.export()["path"])
        there = git(self.new / "projects" / "x", "status", "--porcelain")
        self.assertEqual((there.returncode, there.stdout), (0, ""), there.stderr)

    def test_paths_in_cousin_toml_are_moved_and_a_missing_one_is_named(self):
        toml = self.home / "cousin.toml"
        toml.write_text(toml.read_text() + '\n[[loops]]\nname = "m"\ninterval_seconds = 60\n'
                        'prompt = "/compact now"\nmonitor = "%s/scripts/m.sh"\n[[loops]]\nname = "n"\n'
                        'interval_seconds = 60\nprompt = "p"\nmonitor = "/opt/only-there/n.sh -v"\n'
                        % self.home)
        (self.home / "scripts").mkdir(exist_ok=True)
        (self.home / "scripts" / "m.sh").write_text("x")
        notes = self.load(self.export()["path"])["notes"]
        text = (self.new / "cousin.toml").read_text()
        self.assertIn("%s/scripts/m.sh" % self.new, text)
        self.assertNotIn(str(self.home), text)
        self.assertIn("cousin.toml names paths that are not on this machine: loops 2.monitor", notes)

    def test_a_path_is_moved_only_where_it_is_the_whole_path(self):
        self.assertEqual(
            import_home.moved("/mnt/backup/srv/cf/x /srv/cf/x /srv/cf2 file:///srv/cf ~/srv/cf",
                              [("/srv/cf", "/new")]),
            "/mnt/backup/srv/cf/x /new/x /srv/cf2 file:///new ~/srv/cf")

    def test_a_held_worker_fires_nothing_until_it_is_started(self):
        from cousin_lib import jobs, loops
        toml = self.home / "cousin.toml"
        text = toml.read_text().replace("[cousin]\n", '[cousin]\ntype = "worker"\n')
        toml.write_text(text.replace('runner = "fake"\n', "")
                        + '\n[[loops]]\nname = "post"\ninterval_seconds = 60\nprompt = "post it"\n')
        self.load(self.export()["path"])
        (self.dst / "config" / "worker-cmd").write_text("/bin/true")

        def fired():
            return loops.tick(deliver=lambda *a: True, is_alive=lambda s: False)["fired"]
        self.assertEqual(fired(), [])
        self.assertEqual(import_home._start({"home": str(self.new)}, self.dst),
                         "its loops run with cousin-loops")
        self.assertEqual(len(fired()), 1)
        # the worker's own process writes its log and its row: wait for it,
        # or the cleanup finds a folder that is still filling
        deadline = time.monotonic() + 20
        while jobs.list_jobs(active_only=True) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual([j["status"] for j in jobs.list_jobs(spawned_by="wren")], ["done"])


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
                self.assertRaisesRegex(BundleError, "was undone: OSError: full"):
            self.load(path)
        self.assertTrue(self.nothing_there())
        real = os.rename

        def cut(old, new):                                 # Ctrl-C with the move just done
            real(old, new)
            raise KeyboardInterrupt
        with mock.patch.object(os, "rename", cut), self.assertRaises(KeyboardInterrupt):
            self.load(path)
        self.assertTrue(self.nothing_there())

    def test_a_link_that_leads_nowhere_is_kept_where_a_secret_would_go(self):
        toml = self.home / "cousin.toml"
        toml.write_text(toml.read_text() + '\n[telegram]\ntoken_file = "config/w.token"\n')
        (self.src / "config" / "w.token").write_text("bot")
        path = self.export(passphrase=PASS)["path"]
        link = self.dst / "config" / "w.token"
        link.symlink_to("/mnt/not-mounted")
        notes = self.load(path, passphrase=PASS)["notes"]
        self.assertTrue(link.is_symlink())
        self.assertTrue([n for n in notes if "kept as they were: config/w.token" in n], notes)

    def test_a_late_failure_is_undone_whole_and_the_same_file_imports_then(self):
        from cousin_lib.config import expand_harness_path
        (self.src / "config" / "telegram").mkdir()
        (self.src / "config" / "telegram" / "w.token").write_text("s3cret-bot")
        toml = self.home / "cousin.toml"
        toml.write_text(toml.read_text() + '\n[telegram]\ntoken_file = "config/telegram/w.token"\n')
        for root in (self.src, self.dst):
            (root / "config" / "harness.toml").write_text(
                'auto_memory_dir = "%s/cli/{home_encoded}/m"\n' % root)
        old = expand_harness_path("%s/cli/{home_encoded}/m" % self.src, self.home)
        old.mkdir(parents=True)
        (old / "reds.md").write_text("red\n")
        memory = expand_harness_path("%s/cli/{home_encoded}/m" % self.dst, self.new)
        schedule.add("wren", "in 1h", "water them")
        (self.src / "config" / "law.md").write_text("the law\n")
        self.first_import()
        path = self.export(passphrase=PASS)["path"]
        real = bundle.extract

        def half(fh, into):
            if pathlib.Path(into) == memory:
                (memory / "half").write_text("x")
                raise BundleError("cannot unpack: disk full")
            return real(fh, into)
        token, law = (self.dst / "config" / name for name in ("telegram/w.token", "law.md"))
        for what in (mock.patch.object(bundle, "extract", half),
                     mock.patch.object(schedule, "_db", side_effect=sqlite3.OperationalError("locked")),
                     mock.patch.object(import_home, "_write_secret", side_effect=OSError("read-only")),
                     mock.patch.object(schedule, "_db", side_effect=KeyboardInterrupt)):
            with what, self.assertRaises((BundleError, KeyboardInterrupt)) as caught:
                self.load(path, passphrase=PASS)
            self.assertNotIn("but for", str(caught.exception))
            self.assertTrue(self.nothing_there(), what)
            self.assertFalse(memory.exists() or token.exists() or law.exists(), what)
            self.assertTrue((self.dst / bundle.FIRST).exists(), what)
        self.assertEqual(self.load(path, passphrase=PASS)["schedules"], 1)
        self.assertEqual([p.name for p in memory.iterdir()], ["reds.md"])
        self.assertEqual(token.read_text(), "s3cret-bot")

    def test_an_undo_takes_back_only_what_this_import_made(self):
        path = self.export()["path"]
        self.load(path)
        (self.new / "STATUS.md").write_text("mine")
        with mock.patch.object(pathlib.Path, "exists", return_value=False), \
                self.assertRaises(BundleError):             # it came up between the look and the move
            self.load(path)
        self.assertEqual((self.new / "STATUS.md").read_text(), "mine")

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

    def test_a_failed_import_and_a_refused_one_exit_differently(self):
        path = self.export()["path"]
        with mock.patch("cousin_lib.mcp_server.refresh_mcp_json", side_effect=OSError("full")):
            self.assertEqual(self.run_main(import_home.import_main, path, "--root", self.dst)[0], 1)
        self.assertEqual(self.run_main(import_home.import_main, path, "--root", self.dst)[0], 0)
        self.assertEqual(self.run_main(import_home.import_main, path, "--root", self.dst)[0], 2)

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

    def a_new_machine(self):
        """A `uv` whose environment is a cousin-import of this checkout, and
        an original with a law, harness settings, a shared rule and a secret."""
        for rel, text in (("config/law.md", "the law\n"), ("config/harness.toml", 'host_label = "x"\n'),
                          ("shared/reference_a.md", "a rule\n"), ("cousins/wren/.secrets/a", "x")):
            (self.src / rel).parent.mkdir(exist_ok=True)
            (self.src / rel).write_text(text)
        uv = self.base / "bin" / "uv"
        uv.parent.mkdir()
        uv.write_text("""#!/bin/sh
[ -e "%s/broken" ] && kill -9 $PPID && exit 1
[ "$1" = pip ] && [ -e "%s/nonet" ] && exit 1
[ "$1" = venv ] || exit 0
for last; do :; done
rm -rf "$last"; mkdir -p "$last/bin"
printf '#!/bin/sh\\nPYTHONPATH=%s exec %s -m cousin_lib.import_home "$@"\\n' > "$last/bin/cousin-import"
chmod 755 "$last/bin/cousin-import"
""" % (self.base, self.base, REPO, sys.executable))
        uv.chmod(0o755)
        self.root = self.base / "new" / "root"
        return {"PATH": "%s:%s" % (uv.parent, os.environ["PATH"]), "FRAMEWORK_ROOT": "",
                "HOME": str(self.base)}

    def arrived_whole(self, r):
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("this is a new install", r.stdout)
        for rel in ("config/law.md", "config/harness.toml", "shared/reference_a.md",
                    "cousins/wren/cousin.toml", "cousins/wren/.secrets/a"):
            self.assertTrue((self.root / rel).is_file(), rel)

    def test_a_first_run_that_failed_is_finished_by_the_same_command(self):
        env = self.a_new_machine()
        path = self.export(passphrase=PASS)["path"]
        for name, text in (("bad", "wrong wrong wrong"), ("good", PASS)):
            (self.base / name).write_text(text)
        r = self.run_file(path, "--root", self.root, "--passphrase-file", self.base / "bad", **env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("wrong passphrase", r.stderr)
        self.assertFalse((self.root / "config" / "law.md").exists())
        good = ("--root", self.root, "--passphrase-file", self.base / "good")
        self.arrived_whole(self.run_file(path, *good, **env))
        again = self.run_file(path, *good, **env)
        self.assertIn("already has a cousin", again.stderr)

    def test_a_package_install_the_machine_died_in_is_finished(self):
        env = self.a_new_machine()
        path = self.export(passphrase=PASS)["path"]
        (self.base / "good").write_text(PASS)
        (self.base / "broken").touch()
        good = ("--root", self.root, "--passphrase-file", self.base / "good")
        self.assertEqual(self.run_file(path, *good, **env).returncode, -9)
        self.assertTrue(self.root.exists())
        (self.base / "broken").unlink()
        self.arrived_whole(self.run_file(path, *good, **env))

    def test_a_prepared_install_follows_the_file_until_a_cousin_is_in_it(self):
        env, code, later = self.a_new_machine(), self.base / "code", self.base / "later.bundle"
        first = self.export()["path"]
        for argv in (("clone", "-q", _CODE["path"], code),
                     ("-C", code, "-c", "user.name=t", "-c", "user.email=t@example.com", "-c",
                      "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "later"),
                     ("-C", code, "bundle", "create", "-q", later, "HEAD")):
            subprocess.run(["git", *map(str, argv)], check=True, capture_output=True)

        def head(where):
            return subprocess.run(["git", "-C", str(where), "rev-parse", "HEAD"], check=True,
                                  capture_output=True, text=True).stdout.strip()

        def newer(out):
            shutil.copyfile(later, out)
            return dict(_CODE["says"], commit=head(code))
        with mock.patch.object(export_home, "framework_part", newer):
            second = export_home.export(self.home, self.src, self.out / "second.pyz")["path"]
        for path, commit in ((first, _CODE["says"]["commit"]), (second, head(code))):
            r = self.run_file(path, "--framework-only", "--root", self.root, **env)
            self.assertEqual((r.returncode, head(self.root)), (0, commit), r.stderr)
            self.assertFalse((self.root / "cousins").exists())
        self.assertIn("is current", self.run_file(second, "--framework-only", "--root", self.root,
                                                  **env).stdout)
        # without a network the packages stay behind: owed, and no less usable
        (self.base / "nonet").touch()
        prepare = (first, "--framework-only", "--root", self.root)
        kept = self.root / ".venv" / "kept"
        kept.touch()
        self.assertEqual(self.run_file(*prepare, **env).returncode, 2)
        self.assertEqual(head(self.root), _CODE["says"]["commit"])
        self.assertTrue(standby_mirror.install_there(str(self.root))["pending"])
        self.assertTrue(kept.exists())
        (self.base / "nonet").unlink()
        self.assertIn("packages", self.run_file(*prepare, **env).stdout)
        self.assertFalse(standby_mirror.install_there(str(self.root))["pending"])
        (self.base / "nonet").touch()
        self.assertEqual(self.run_file(second, "--root", self.root, **env).returncode, 0)
        self.assertTrue((self.root / "config" / "law.md").is_file())
        r = self.run_file(first, "--framework-only", "--root", self.root, **env)
        self.assertIn("is in use", r.stdout)
        self.assertEqual(head(self.root), head(code))

    def test_an_install_someone_works_in_is_left_at_its_commit(self):
        env, path = self.a_new_machine(), self.export()["path"]
        prepare = (path, "--framework-only", "--root", self.root)
        self.assertEqual(self.run_file(*prepare, **env).returncode, 0)
        self.assertNotIn("is in use", self.run_file(*prepare, **env).stdout)
        spawned = self.root / "cousins" / "robin" / "cousin.toml"
        spawned.parent.mkdir(parents=True)
        spawned.touch()
        self.assertIn("is in use", self.run_file(*prepare, **env).stdout)
        spawned.unlink()
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c",
                        "user.email=t@example.com", "-c", "commit.gpgsign=false", "commit", "-q",
                        "--allow-empty", "-m", "own work"], check=True, capture_output=True)
        self.assertIn("is in use", self.run_file(*prepare, **env).stdout)

    def test_nothing_is_laid_down_from_a_damaged_file(self):
        env = self.a_new_machine()
        path = pathlib.Path(self.export()["path"])
        with zipfile.ZipFile(path) as zf:
            members = {n: zf.read(n) for n in zf.namelist()}
        members[bundle.INSTALL] += b" "
        bad = self.out / "bad.pyz"
        with zipfile.ZipFile(bad, "w") as zf:
            for name, data in members.items():
                zf.writestr(name, data)
        r = self.run_file(bad, "--root", self.root, **env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("install.json in the file is damaged", r.stderr)
        self.assertFalse(self.root.exists())

    def test_the_mark_of_a_first_import_is_the_same_on_both_sides(self):
        from cousin_lib import bundle_boot
        self.assertEqual(bundle_boot.FIRST, bundle.FIRST)
        self.assertEqual((standby_mirror.FIRST, standby_mirror.HELD), (bundle.FIRST, supervisor.HELD))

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
