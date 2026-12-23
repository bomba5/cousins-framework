"""The console's standby routes: what they refuse, what they start. The
syncs and promotes themselves are test_standby's, with an ssh that is a
script; here the calls they make are stubs."""
import json
import time
from pathlib import Path
from unittest import mock

from cousin_lib import standby, supervisor
from cousin_lib.console import routes_standby
from tests.console.test_routes_system import ConsoleCase, wait_op

MIRROR = {"slug": "finch", "name": "Finch", "version": "4.30.0", "synced_ts": 1.0,
          "synced_at": "1970-01-01T00:00:01+00:00", "every_minutes": 15, "root": "~/x",
          "source": {"host": "far", "home": "/h", "root": "/r"}}
PROGRAM = """import json, sys
if sys.argv[1] == "list":
    print(json.dumps([%s]))
elif "--force" in sys.argv:
    print("Finch is in " + sys.argv[sys.argv.index("--root") + 1])
    print("NOT started: no account")
else:
    sys.exit("standby: the original on far synced 2 minutes ago, so it is probably alive")
"""


class Standby(ConsoleCase):
    def setUp(self):
        super().setUp()
        self.home = self.cousin("wren")
        self.serve()

    def give_it_one(self):
        with open(self.home / "cousin.toml", "a") as fh:
            fh.write('\n[standby]\ntarget = "ana@shelf"\n')

    def test_none_yet(self):
        status, body = self.get("/api/cousins/wren/standby")
        self.assertEqual((status, body["settings"], body["status"]), (200, None, {}))
        for path in ("/sync", "/off", "/handover"):
            status, body = self.post("/api/cousins/wren/standby" + path, {"confirm": "wren"})
            self.assertEqual((status, body["error"]), (409, "wren has no standby"), path)

    def test_a_table_that_cannot_be_used_starts_nothing(self):
        with mock.patch.object(standby, "setup") as ran:
            for body in ({}, {"target": "-oProxyCommand=x"}, {"target": "a@b", "every_minutes": 1},
                         {"target": "a@b", "folder": "here"}):
                self.assertEqual(self.post("/api/cousins/wren/standby", body)[0], 400, body)
        ran.assert_not_called()

    def test_setup_is_a_long_operation_with_the_syncs_answer(self):
        with mock.patch.object(standby, "setup", return_value={"ok": True, "warning": "older"}) as ran:
            status, body = self.post("/api/cousins/wren/standby", {"target": "ana@shelf"})
            self.assertEqual(status, 202, body)
            op = wait_op(self, "wren")
        self.assertEqual((op["status"], op["result"]["warning"]), ("done", "older"), op)
        self.assertEqual(ran.call_args[0][2], {"target": "ana@shelf"})
        self.assertEqual(ran.call_args[1], {"replace": False})

    def test_an_old_mirror_is_set_aside_only_when_asked(self):
        table = {"target": "ana@shelf"}
        with mock.patch.object(standby, "setup", return_value={"ok": True, "aside": "/x"}) as ran:
            self.assertEqual(self.post("/api/cousins/wren/standby", dict(table, replace="yes"))[0], 400)
            ran.assert_not_called()
            self.assertEqual(self.post("/api/cousins/wren/standby", dict(table, replace=True))[0], 202)
            self.assertEqual(wait_op(self, "wren")["result"]["aside"], "/x")
        self.assertEqual((ran.call_args[0][2], ran.call_args[1]), (table, {"replace": True}))

    def test_a_sync_that_fails_says_why(self):
        self.give_it_one()
        with mock.patch.object(standby, "sync", side_effect=standby.Unreachable("cannot reach it")):
            self.assertEqual(self.post("/api/cousins/wren/standby/sync", {})[0], 202)
            op = wait_op(self, "wren")
        self.assertEqual((op["status"], op["error"]), ("failed", "cannot reach it"))

    def test_a_handover_wants_the_slug_typed(self):
        self.give_it_one()
        with mock.patch.object(standby, "handover", return_value="ok\nNOT started: x") as ran:
            self.assertEqual(self.post("/api/cousins/wren/standby/handover", {})[0], 400)
            ran.assert_not_called()
            self.assertEqual(self.post("/api/cousins/wren/standby/handover",
                                       {"confirm": "wren"})[0], 202)
            op = wait_op(self, "wren")
        self.assertEqual((op["status"], op["result"]["warning"]), ("done", "NOT started: x"))

    def test_off_names_the_mirror_that_stays(self):
        self.give_it_one()
        status, body = self.post("/api/cousins/wren/standby/off", {})
        self.assertEqual((status, body["mirror"]), (200, "ana@shelf:~/cousins-standby/wren"))
        self.assertIsNone(standby.settings(self.home))

    def wait_promote(self):
        end = time.monotonic() + 20
        while time.monotonic() < end:
            op = self.get("/api/system/standbys/finch/op")[1]["op"]
            if op and op["status"] != "running":
                return op
            time.sleep(0.05)
        self.fail("the promote did not end")

    def test_the_mirrors_kept_here_and_a_promote(self):
        self.assertEqual(self.get("/api/system/standbys")[1]["mirrors"], [])
        kept = self.root / "kept"
        kept.mkdir()
        (kept / "standby.py").write_text(PROGRAM % json.dumps(MIRROR))
        with mock.patch.object(routes_standby, "folder", lambda: Path(kept)):
            [row] = self.get("/api/system/standbys")[1]["mirrors"]
            self.assertEqual(row["source"]["host"], "far")
            self.assertEqual(self.post("/api/system/standbys/robin/promote", {})[0], 404)
            self.assertEqual(self.post("/api/system/standbys/finch/promote", {})[0], 202)
            self.assertIn("probably alive", self.wait_promote()["error"])
            self.post("/api/system/standbys/finch/promote", {"force": True})
            self.assertEqual(self.wait_promote()["result"], {
                "ok": True, "warning": "NOT started: no account",
                "said": ["Finch is in %s" % self.root, "NOT started: no account"]})
            with mock.patch.object(standby, "PREPARE_S", 0.001):
                self.post("/api/system/standbys/finch/promote", {"force": True})
                self.assertIn("it goes on", self.wait_promote()["error"])
            home = self.cousin("finch")
            self.assertEqual(self.post("/api/system/standbys/finch/promote", {"force": True})[0], 409)
            supervisor.hold(home, "test")
            self.assertEqual(self.post("/api/system/standbys/finch/promote", {"force": True})[0], 202)
            self.wait_promote()
