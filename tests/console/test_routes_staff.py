"""The staff register's routes: teams are open like the sidebar, a grade and
a medal want a logged-in user, and every write says staff-change."""
import base64

from cousin_lib import staff
from tests.console._harness import ConsoleCase

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 40


class TestStaffRoutes(ConsoleCase):
    def start(self, user=None):
        self.cousin("wren")
        self.cousin("sam")
        if user:
            from cousin_lib.console import auth
            auth.Users(self.root / "config" / "console-users.json").set_password(user, "a long one")
        server = self.serve()
        self.seen = []
        server.listeners.append(lambda k, d: self.seen.append((k, d.get("op"))))
        if user:
            status, body = self.post("/api/auth/login", {"user": user, "password": "a long one"})
            self.assertEqual(status, 200, body)

    def ok(self, method, path, payload=None):
        status, body = self.request(method, "/api/staff" + path, payload)
        self.assertEqual(status, 200, body)
        return body

    def people(self):
        return {p["slug"]: p for p in self.ok("GET", "")["people"]}

    def test_teams_are_open_and_medals_are_not(self):
        self.start()
        self.assertFalse(self.ok("GET", "")["writable"])
        self.assertFalse(staff.db_path(self.root).exists())         # a read makes nothing
        team = self.ok("POST", "/catalog/team", {"name": "ape", "department": "Command"})["id"]
        self.ok("POST", "/people/wren", {"team": team, "lead": True})
        self.ok("POST", "/catalog/team/ape", {"name": "great ape"})
        self.ok("POST", "/order/team", {"ids": ["ape"]})
        self.assertEqual(self.people()["wren"]["team"], "ape")
        staff.save_entry("medal", {"name": "Star"}, root=self.root)
        award = staff.award("sam", "star", "why", "ana", root=self.root)["id"]
        asked = staff.nominate("wren", "star", "why", "sam", root=self.root)
        for method, path, payload in (
                ("POST", "/people/wren", {"grade": None}), ("POST", "/people/wren", {"joined": None}),
                ("POST", "/catalog/grade", {"name": "General"}), ("POST", "/catalog/medal", {"name": "x"}),
                ("POST", "/catalog/medal/star", {"name": "x"}), ("DELETE", "/catalog/medal/star", None),
                ("POST", "/order/medal", {"ids": ["star"]}),
                ("POST", "/catalog/team/ape/picture", {"data": None}),
                ("POST", "/awards", {"cousin": "wren", "medal": "star", "motivation": "me"}),
                ("DELETE", "/awards/%d" % award, None),
                ("POST", "/nominations/%d/decline" % asked, {})):
            status, body = self.request(method, "/api/staff" + path, payload)
            self.assertEqual(status, 403, (path, body))
            self.assertIn("logged-in", body["error"])
        self.assertEqual((self.people()["wren"]["medals"], len(self.people()["sam"]["medals"])), ([], 1))
        self.assertEqual([o for k, o in self.seen if k == "staff-change"],
                         ["add", "person", "change", "order"])
        self.ok("DELETE", "/catalog/team/ape")
        self.assertIsNone(self.people()["wren"]["team"])

    def test_the_operator_gives_a_medal_with_a_motivation(self):
        self.start("ana")
        medal = self.ok("POST", "/catalog/medal", {"name": "Night watch", "meaning": "all night"})["id"]
        grade = self.ok("POST", "/catalog/grade", {"name": "Captain", "sign": "bars-2"})["id"]
        self.ok("POST", "/people/wren", {"grade": grade})
        asked = staff.nominate("wren", medal, "stayed up", "sam", root=self.root)
        self.assertEqual([n["id"] for n in self.ok("GET", "")["nominations"]], [asked])
        path = "/api/staff/awards"
        want = {"cousin": "wren", "medal": medal, "nomination": asked}
        self.assertEqual(self.post(path, want)[0], 400)                 # no motivation
        self.assertEqual(self.post(path, dict(want, motivation="x", nomination="1"))[0], 400)
        self.assertEqual(self.post(path, dict(want, motivation="x", cousin="nobody"))[0], 404)
        for bad in ({"cousin": ["wren"]}, {"medal": {}}, {"cousin": None}, {"nomination": 2 ** 64}):
            self.assertEqual(self.post(path, dict(want, motivation="x", **bad))[0], 400, bad)
        self.assertEqual(self.post("/api/staff/people/wren", {"team": ["ape"]})[0], 400)
        row = self.ok("POST", "/awards", dict(want, motivation="kept it alive"))["award"]
        self.assertEqual(row["awarded_by"], "ana")
        self.assertEqual([a["motivation"] for a in self.people()["wren"]["medals"]], ["kept it alive"])
        self.assertEqual(self.ok("GET", "")["nominations"], [])
        self.ok("DELETE", "/awards/%d" % row["id"])
        self.assertEqual(self.people()["wren"]["medals"], [])
        for bad in ("x", "9", "1e3"):
            self.assertEqual(self.delete("/api/staff/awards/" + bad)[0], 404)
        self.assertEqual(self.post("/api/staff/catalog/badge", {"name": "x"})[0], 404)

    def test_a_picture_goes_in_and_out(self):
        self.start("ana")
        self.ok("POST", "/catalog/medal", {"name": "Star"})
        path = "/catalog/medal/star/picture"
        name = self.ok("POST", path, {"data": base64.b64encode(PNG).decode()})["picture"]
        status, headers, body = self.get("/api/staff/pictures/" + name, raw=True)
        self.assertEqual((status, headers["Content-Type"], body), (200, "image/png", PNG))
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.get("/api/staff/pictures/..%2Fstaff.db")[0], 404)
        for bad in ("no base64!", 7, base64.b64encode(b"<svg/>").decode()):
            self.assertEqual(self.post("/api/staff" + path, {"data": bad})[0], 400)
        big = base64.b64encode(PNG + b"x" * staff.PICTURE_MAX_BYTES * 2).decode()
        self.assertEqual(self.post("/api/staff" + path, {"data": big})[0], 413)
        self.assertIsNone(self.ok("POST", path, {"data": None})["picture"])

    def test_the_old_groups_are_taken_over_once(self):
        self.start()
        layout = {"groups": [{"id": "sessions", "name": "Sessions"}, {"id": "ape", "name": "ape"}],
                  "assignments": {"wren": "ape"}}
        self.assertEqual(self.post("/api/staff/adopt-groups", {"sidebar": {"groups": []}})[0], 400)
        self.assertTrue(self.ok("POST", "/adopt-groups", {"sidebar": layout})["adopted"])
        self.assertEqual(self.people()["wren"]["team"], "ape")
        self.assertFalse(self.ok("POST", "/adopt-groups", {"sidebar": layout})["adopted"])
        self.assertEqual([o for k, o in self.seen if k == "staff-change"], ["adopt"])
