"""Decision register routes: the list (it only reads), the operator's
answer under the session user, the manual retry, a decisions-refresh
event per answer and retry, and the fleet rows' open count, read once
per listing."""
import threading
import unittest
from unittest import mock

from cousin_lib import decisions
from cousin_lib.runner.inbox import Inbox
from tests.console._harness import ConsoleCase

RUNNER = '\n[agent]\nrunner = "fake"\n'


class TestDecisions(ConsoleCase):
    def test_list_answer_and_events(self):
        home = self.cousin("wren", operator="Priya", extra=RUNNER)
        server = self.serve()
        seen = []
        server.listeners.append(lambda k, d: seen.append((k, d)))
        self.assertEqual(self.get("/api/decisions"),
                         (200, {"decisions": [], "total": 0, "open": 0, "owed": 0,
                                "approvals_answerable": False}))
        self.assertFalse(decisions.db_path(self.root).exists())
        decisions.ask("wren", "Which cache?", options=["a: keep", "b: drop"],
                      recommendation="a", root=self.root)
        decisions.ask("wren", "Which port?", root=self.root)
        status, body = self.get("/api/decisions")
        self.assertEqual((status, body["open"]), (200, 2))
        self.assertEqual([d["id"] for d in body["decisions"]], [1, 2])
        self.assertEqual(self.get("/api/decisions?status=odd")[0], 400)
        self.assertEqual(self.post("/api/decisions/1/answer", {})[0], 400)
        self.assertEqual(self.post("/api/decisions/1/answer", {"option": "z"})[0], 400)
        self.assertEqual(self.post("/api/decisions/1/answer", {"option": 3})[0], 400)
        self.assertEqual(self.post("/api/decisions/9/answer", {"option": "a"})[0], 404)
        self.assertEqual(self.post("/api/decisions/x/answer", {"option": "a"})[0], 404)
        status, body = self.post("/api/decisions/1/answer", {"option": "b", "answer": "now"})
        self.assertEqual(status, 200, body)
        row = body["decision"]
        self.assertEqual((row["status"], row["answered_by"], row["answered_via"],
                          row["delivery"]), ("answered", "operator", "the console", "delivered"))
        self.assertEqual(self.post("/api/decisions/1/answer", {"option": "a"})[0], 400)
        [turn] = Inbox(home).open_rows("decision")
        self.assertEqual(turn["thread_id"], "operator:Priya")
        _, body = self.get("/api/decisions?status=open")
        self.assertEqual(([d["id"] for d in body["decisions"]], body["open"]), ([2], 1))
        self.assertEqual([d for k, d in seen if k == "decisions-refresh"],
                         [{"id": 1, "op": "answer"}])

    def test_the_list_only_reads_and_the_retry_route_redelivers(self):
        home = self.cousin("wren", operator="Priya")          # no runner: refused
        self.serve()
        decisions.ask("wren", "Which?", root=self.root)
        _, body = self.post("/api/decisions/1/answer", {"answer": "this one"})
        self.assertEqual(body["decision"]["delivery"], "undeliverable")
        with mock.patch.object(decisions, "redeliver", side_effect=AssertionError("wrote")):
            status, body = self.get("/api/decisions")
        self.assertEqual(status, 200)
        row = body["decisions"][0]
        self.assertEqual((row["remembered"], row["delivered"]), (True, False))
        self.assertIn("its delivery is refused", row["undeliverable"])
        toml = home / "cousin.toml"
        toml.write_text(toml.read_text() + RUNNER)
        status, body = self.post("/api/decisions/redeliver", {})
        self.assertEqual(status, 200, body)
        self.assertTrue(decisions.show(1, root=self.root)["delivered"])
        self.assertEqual(len(Inbox(home).open_rows("decision")), 1)

    def test_the_list_is_filtered_searched_and_paged(self):
        self.cousin("wren", operator="Priya", extra=RUNNER)
        self.cousin("sam", operator="Priya")                  # no runner: its turn stays owed
        self.serve()
        for i, slug in enumerate(("wren", "sam", "wren", "sam", "wren")):
            decisions.ask(slug, "Question %d?" % (i + 1), options=["a: keep", "b: drop"],
                          root=self.root)
        for i in (1, 2, 3):
            self.post("/api/decisions/%d/answer" % i, {"option": "b", "answer": "Søren agrees"})
        def ids(query):
            status, body = self.get("/api/decisions?" + query)
            self.assertEqual(status, 200, body)
            self.assertEqual((body["open"], body["owed"]), (2, 1), query)
            return [d["id"] for d in body["decisions"]], body["total"]
        self.assertEqual(ids(""), ([4, 5, 3, 2, 1], 5))
        self.assertEqual(ids("status=open&cousin=sam"), ([4], 1))
        self.assertEqual(ids("q=s%C3%B8ren+DROP"), ([3, 2, 1], 3))
        self.assertEqual(ids("q=%233"), ([3], 1))
        self.assertEqual(ids("q=nowhere"), ([], 0))
        self.assertEqual(ids("status=answered&owed=1"), ([2], 1))
        self.assertEqual(ids("limit=2&offset=1"), ([5, 3], 5))
        for bad in ("limit=0", "limit=x", "offset=-1", "limit=" + "9" * 5000):
            self.assertEqual(self.get("/api/decisions?" + bad)[0], 400, bad)

    def test_withdraw_has_no_console_route(self):
        self.cousin("wren", extra=RUNNER)
        self.serve()
        decisions.ask("wren", "Which?", root=self.root)
        self.assertEqual(self.post("/api/decisions/1/withdraw", {})[0], 404)
        self.assertEqual(decisions.show(1, root=self.root)["status"], "open")

    def test_the_fleet_row_carries_the_open_count(self):
        self.cousin("wren", extra=RUNNER)
        self.cousin("sam", extra=RUNNER)
        self.serve()
        decisions.ask("wren", "One?", root=self.root)
        decisions.ask("wren", "Two?", root=self.root)
        _, body = self.get("/api/cousins")
        rows = {c["slug"]: c for c in body["cousins"]}
        self.assertEqual((rows["wren"]["decisions_open"], rows["sam"]["decisions_open"]), (2, 0))
        self.assertEqual(rows["wren"]["decisions_stops"], [])

    def test_the_register_is_read_once_per_listing(self):
        from cousin_lib.console import routes_fleet
        for slug in ("wren", "sam", "ines"):
            self.cousin(slug, extra=RUNNER)
        server = self.serve()
        decisions.ask("sam", "One?", root=self.root)
        real, here = decisions.open_summary, threading.get_ident()
        calls = []

        def counted(*a, **kw):
            if threading.get_ident() == here:          # not the event poller's
                calls.append(1)
            return real(*a, **kw)
        with mock.patch.object(decisions, "open_summary", side_effect=counted):
            rows = {r["slug"]: r for r in routes_fleet.fleet_rows(server)}
        self.assertEqual(len(calls), 1)
        self.assertEqual(rows["sam"]["decisions_open"], 1)


class TestApprovalRoutes(ConsoleCase):
    """An approval is answered like any decision, with `pattern` for
    remember; the standing approvals and the audit log are listed, and
    one is revoked, from the console (docs/decisions.md, "Approvals")."""

    def _request(self, home, command="git push origin main"):
        from cousin_lib import approvals
        return approvals.request(self.root, "wren", home, tool_name="Bash",
                                 tool_input={"command": command}, rule="Bash",
                                 reason="policy.toml: ask lists Bash", timeout_s=900,
                                 standing_days=7)

    def test_with_no_console_users_an_approval_cannot_be_answered(self):
        """No users: nobody is authenticated, and anything that reaches the
        port (a cousin's curl included) could post the answer."""
        home = self.cousin("wren", extra=RUNNER)
        self.serve()
        row = self._request(home)
        _, body = self.get("/api/decisions")
        self.assertFalse(body["approvals_answerable"])
        status, body = self.post("/api/decisions/%d/answer" % row["id"],
                                 {"option": "remember", "pattern": "*"})
        self.assertEqual(status, 400, body)
        self.assertIn("logged-in user", body["error"])
        self.assertEqual(decisions.show(row["id"], root=self.root)["status"], "open")
        # a cousin's own question still takes an answer here, as before
        decisions.ask("wren", "Which?", root=self.root)
        self.assertEqual(self.post("/api/decisions/%d/answer" % (row["id"] + 1),
                                   {"answer": "this"})[0], 200)

    def _login(self):
        from cousin_lib.console import auth
        auth.Users(self.root / "config" / "console-users.json").set_password("ana", "pw-ana")

    def test_answer_remember_list_and_revoke(self):
        from cousin_lib import approvals
        self._login()
        home = self.cousin("wren", operator="Priya", extra=RUNNER)
        server = self.serve()
        self.assertEqual(self.post("/api/auth/login", {"user": "ana", "password": "pw-ana"})[0], 200)
        seen = []
        server.listeners.append(lambda k, d: seen.append((k, d)))
        self.assertEqual(self.get("/api/approvals"), (200, {"standing": [], "audit": []}))
        row = self._request(home)
        _, body = self.get("/api/decisions")
        self.assertTrue(body["approvals_answerable"])
        [listed] = body["decisions"]
        self.assertEqual((listed["kind"], listed["context"]["target"]),
                         ("approval", "git push origin main"))
        # an approval takes one of its options, never a free answer alone
        self.assertEqual(self.post("/api/decisions/%d/answer" % row["id"],
                                   {"answer": "fine"})[0], 400)
        status, body = self.post("/api/decisions/%d/answer" % row["id"],
                                 {"option": "remember", "answer": "release day",
                                  "pattern": "git push origin *"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["decision"]["delivery"], "runner")
        self.assertEqual(Inbox(home).open_rows("decision"), [])      # no turn owed
        status, body = self.get("/api/approvals")
        self.assertEqual(status, 200)
        [standing] = body["standing"]
        self.assertEqual((standing["match"], standing["pattern"], standing["added_by"],
                          standing["reason"], standing["status"]),
                         ("glob", "git push origin *", "ana", "release day", "active"))
        self.assertEqual([e["event"] for e in body["audit"]], ["answer", "request"])
        self.assertEqual(body["audit"][0]["cousin"], "wren")
        self.assertEqual(self.post("/api/approvals/standing/99/revoke", {})[0], 404)
        self.assertEqual(self.post("/api/approvals/standing/x/revoke", {})[0], 404)
        status, body = self.post("/api/approvals/standing/%d/revoke" % standing["id"], {})
        self.assertEqual(status, 200, body)
        self.assertEqual((body["standing"]["status"], body["standing"]["revoked_by"]),
                         ("revoked", "ana"))
        self.assertIsNone(approvals.match_standing(
            self.root, "wren", rule="Bash", tool_name="Bash", target="git push origin main",
            sha=approvals.input_sha256({"command": "git push origin main"})))
        _, body = self.get("/api/approvals?limit=1")
        self.assertEqual([e["event"] for e in body["audit"]], ["standing_revoked"])
        self.assertEqual(self.get("/api/approvals?limit=x")[0], 400)
        self.assertIn(("decisions-refresh", {"op": "revoke", "standing": standing["id"]}), seen)

    def test_a_cousin_name_that_is_a_path_reads_nothing(self):
        self.cousin("wren", extra=RUNNER)
        self.serve()
        self.assertEqual(self.get("/api/approvals?cousin=../..")[1]["audit"], [])


if __name__ == "__main__":
    unittest.main()
