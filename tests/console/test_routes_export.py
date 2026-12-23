"""The console's "move a cousin": write a file, look into one, take one
in. The file itself is test_export_import's; here is what the routes
check, what they start, and that a passphrase stays out of what they
serve."""
import importlib.util
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from cousin_lib import export_home, supervisor
from cousin_lib.bundle import BundleError
from tests.console.test_routes_system import ConsoleCase, wait_op

PASS = "correct horse battery"


def no_framework(out):
    Path(out).write_bytes(b"code")
    return {"version": export_home.version.version(), "commit": "0" * 40, "origin": None,
            "dirty": False}


class Move(ConsoleCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(export_home, "framework_part", no_framework)
        patcher.start()
        self.addCleanup(patcher.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = tmp.name

    def write(self, **body):
        status, answer = self.post("/api/cousins/wren/export", {"dest": self.dest, **body})
        self.assertEqual(status, 202, answer)
        return wait_op(self, "wren")

    def wait_import(self, slug):
        end = time.monotonic() + 20
        while time.monotonic() < end:
            _, body = self.get("/api/system/import/%s/op" % slug)
            if body["op"] and body["op"]["status"] != "running":
                return body["op"]
            time.sleep(0.05)
        self.fail("the import did not end")

    def test_a_file_is_written_and_says_what_it_lacks(self):
        home = self.cousin("wren")
        (home / ".secrets").mkdir()
        (home / ".secrets" / "token").write_text("s3cret")
        self.serve()
        op = self.write()
        self.assertEqual((op["kind"], op["status"]), ("export", "done"), op)
        self.assertTrue(Path(op["result"]["path"]).is_file())
        self.assertTrue(any("home/.secrets/token" in line for line in op["result"]["report"]))
        from cousin_lib import jobs
        self.assertEqual([(r["kind"], r["status"]) for r in jobs.list_jobs()], [("export", "done")])

    @unittest.skipUnless(importlib.util.find_spec("cryptography"), "needs the sdk extra")
    def test_the_passphrase_is_in_nothing_the_console_keeps(self):
        home = self.cousin("wren")
        (home / ".secrets").mkdir()
        (home / ".secrets" / "token").write_text("s3cret")
        self.serve()
        op = self.write(passphrase=PASS)
        self.assertEqual(op["status"], "done", op)
        self.assertIs(op["params"]["secrets"], True)
        from cousin_lib import jobs
        self.assertNotIn(PASS, json.dumps(op) + json.dumps(jobs.list_jobs(), default=str))

    def test_a_bad_folder_or_passphrase_starts_nothing(self):
        self.cousin("wren")
        self.serve()
        for body in ({"dest": "relative"}, {"dest": str(self.root / "cousins")}, {},
                     {"dest": self.dest, "passphrase": "short"},
                     {"dest": self.dest, "passphrase": 5}, {"dest": self.dest, "exclude": "notes"}):
            status, answer = self.post("/api/cousins/wren/export", body)
            self.assertEqual(status, 400, (body, answer))
        self.assertEqual(list(Path(self.dest).iterdir()), [])

    def test_an_export_that_fails_says_why(self):
        self.cousin("wren")
        self.serve()
        with mock.patch.object(export_home, "framework_part", side_effect=BundleError("no git here")):
            op = self.write()
        self.assertEqual((op["status"], op["error"]), ("failed", "no git here"))

    def moved_away(self):
        """wren's file, with wren gone from this install."""
        home = self.cousin("wren")
        path = self.write()["result"]["path"]
        home.rename(Path(self.dest) / "gone")
        return path

    def test_look_then_import_leaves_it_held(self):
        self.serve()
        path = self.moved_away()
        status, about = self.post("/api/system/import/look", {"file": path})
        self.assertEqual((status, about["slug"], about["exists"]), (200, "wren", False))
        status, body = self.post("/api/system/import", {"file": path})
        self.assertEqual(status, 202, body)
        op = self.wait_import("wren")
        self.assertEqual((op["status"], op["result"]["state"]), ("done", "held"), op)
        self.assertTrue(supervisor.is_held(self.root / "cousins" / "wren"))

    def test_a_file_that_names_no_cousin_is_refused(self):
        import zipfile
        self.serve()
        for slug in (5, None, "../../etc"):
            odd = self.root / "odd.pyz"
            with zipfile.ZipFile(odd, "w") as zf:
                zf.writestr("manifest.json", json.dumps({
                    "slug": slug, "name": "x", "created_at": "x", "source": {"host": "h"},
                    "framework": {"version": "4.29.0"}, "secrets": {"carried": False, "names": []}}))
            for path in ("/api/system/import/look", "/api/system/import"):
                self.assertEqual(self.post(path, {"file": str(odd)})[0], 400, (slug, path))

    def test_start_is_only_on_request(self):
        self.serve()
        path = self.moved_away()
        with mock.patch("cousin_lib.spawn.start_cousin") as started:
            self.post("/api/system/import", {"file": path, "start": True})
            op = self.wait_import("wren")
        self.assertEqual(op["result"]["state"], "started")
        started.assert_called_once()

    def test_a_cousin_that_is_here_and_a_file_that_is_none(self):
        self.serve()
        self.cousin("wren")
        path = self.write()["result"]["path"]
        status, about = self.post("/api/system/import/look", {"file": path})
        self.assertTrue(about["exists"])
        self.assertEqual(self.post("/api/system/import", {"file": path})[0], 409)
        other = Path(self.dest) / "notes.txt"
        other.write_text("not a cousin")
        for file, want in ((str(other), 400), ("relative.pyz", 400), (None, 400),
                           (self.dest + "/none.pyz", 404)):
            self.assertEqual(self.post("/api/system/import/look", {"file": file})[0], want, file)
