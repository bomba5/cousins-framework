"""An embedded cousin from the console: its key, its app's way in through
the queen, the program to run one, and the end of a key."""
import json
import pathlib
import unittest

from cousin_lib import hive, spawn
from cousin_lib.runner.embedded import EmbeddedRunner
from tests.console.test_hive_console import PUBLIC, HiveConsoleCase
from tests.runner._app import App, ScriptedBrain
from tests.runner.contract.suite import _op, _results, _wait

ROOT = pathlib.Path(__file__).resolve().parents[2]


class EmbedCase(HiveConsoleCase):
    def setUp(self):
        super().setUp()
        self.home = self.cousin("wren")
        self.embed(self.home)

    def embed(self, home):
        toml = home / "cousin.toml"
        text = toml.read_text()
        kept = [line for line in text.splitlines() if not line.startswith("runner")]
        if "[agent]" in kept:
            kept.insert(kept.index("[agent]") + 1, 'runner = "embedded"')
        else:
            kept += ["", "[agent]", 'runner = "embedded"']
        toml.write_text("\n".join(kept) + "\n")

    def key(self, **body):
        status, out = self.post("/api/cousins/wren/embed/key", body)
        self.assertEqual(status, 201, out)
        return out["key"]


class TestTheKey(EmbedCase):
    def test_with_the_hive_off_there_is_no_key_and_it_says_so(self):
        self.serve()
        status, out = self.get("/api/cousins/wren/embed")
        self.assertEqual((status, out), (200, {"hive": False, "queen": None, "key": False, "app": None}))
        self.assertEqual(self.post("/api/cousins/wren/embed/key", {})[0], 409)
        self.assertFalse((self.root / "shared" / "hive").exists())

    def test_it_is_said_once_and_a_second_needs_replace(self):
        self.enable()
        self.serve()
        status, out = self.post("/api/cousins/wren/embed/key", {})
        self.assertEqual((status, out["queen"]), (201, PUBLIC))
        self.assertIn(PUBLIC, out["command"])
        self.assertNotIn(out["key"], out["command"])
        status, state = self.get("/api/cousins/wren/embed")
        self.assertTrue(state["key"])
        self.assertNotIn(out["key"], json.dumps(state))
        self.assertEqual(self.post("/api/cousins/wren/embed/key", {})[0], 409)
        new = self.key(replace=True)
        self.assertNotEqual(new, out["key"])
        self.assertEqual(self.hive("POST", "/hive/embed/open", out["key"], {})[0], 401)

    def test_a_removed_key_opens_nothing(self):
        self.enable()
        self.serve()
        key = self.key()
        self.assertEqual(self.delete("/api/cousins/wren/embed/key")[0], 200)
        self.assertEqual(self.hive("POST", "/hive/embed/open", key, {})[0], 401)
        self.assertEqual(self.delete("/api/cousins/wren/embed/key")[0], 404)

    def test_only_an_embedded_cousin_has_one(self):
        self.enable()
        self.cousin("finch")
        self.serve()
        self.assertEqual(self.get("/api/cousins/finch/embed")[0], 409)
        self.assertEqual(self.post("/api/cousins/finch/embed/key", {})[0], 409)

    def test_it_is_no_node_and_shows_no_card(self):
        self.enable()
        self.serve()
        self.key()
        self.assertEqual(self.store().nodes(), [])
        self.assertEqual(self.get("/api/hive/nodes")[1]["nodes"], [])

    def test_the_program_is_the_one_in_the_checkout(self):
        self.serve()
        status, raw = self.hive("GET", "/api/embed/client")
        self.assertEqual(status, 200)
        self.assertEqual(raw, (ROOT / "templates" / "embed" / "cousin_embed.py").read_bytes())


class TestTheWayIn(EmbedCase):
    def test_the_key_opens_the_embed_routes_and_nothing_else(self):
        self.enable()
        self.serve()
        key = self.key()
        self.assertEqual(self.hive("GET", "/hive/inbox", key)[0], 403)
        for path in ("/hive/msg", "/hive/memory", "/hive/tell-home", "/hive/checkin"):
            self.assertEqual(self.hive("POST", path, key, {"text": "x"})[0], 403, path)
        self.assertEqual(self.hive("GET", "/api/cousins/wren/embed", key)[0],
                         self.hive("GET", "/api/cousins/wren/embed")[0])
        node = self.store().mint_token("kestrel", scope=("own", "shared"))
        self.assertEqual(self.hive("POST", "/hive/embed/open", node, {})[0], 403)

    def test_no_runner_is_a_503_and_an_unknown_verb_a_404(self):
        self.enable()
        self.serve()
        key = self.key()
        self.assertEqual(self.hive("POST", "/hive/embed/open", key, {})[0], 503)
        for verb in ("status", "../msg", ""):      # status is the console's own question
            self.assertEqual(self.hive("POST", "/hive/embed/" + verb, key, {})[0], 404, verb)

    def test_a_whole_turn_through_the_console(self):
        self.enable()
        self.serve()
        runner = EmbeddedRunner(self.home, recorder=lambda payload: None)
        runner.start()
        self.addCleanup(lambda: runner.stop(timeout=10))
        said = []

        def script(turn, content):
            said.append(turn.tool("reply", {"text": "bed 3 is watered"}))
        app = App(self, "http://127.0.0.1:%d" % self.server.port, self.key(),
                  ScriptedBrain(script=script)).wait_connected()
        self.assertTrue(app.cousin.connected, app.failed)
        runner.enqueue(_op("water bed 3"))
        self.assertTrue(_wait(lambda: _results(runner)))
        self.assertEqual(said[0][1], False, said)
        self.assertIn("replied to priya", said[0][0])
        state = self.get("/api/cousins/wren/embed")[1]["app"]
        self.assertEqual((state["connected"], state["app"]), (True, "greenhouse"))


class TestTheEndOfAKey(EmbedCase):
    def test_a_dismissed_cousin_takes_its_key_along(self):
        self.enable()
        self.serve()
        self.key()
        spawn.dismiss_cousin(self.root, slug="wren", stop=lambda home, **kw: None)
        self.assertFalse(self.store().embed_key("wren"))

    def test_no_hive_is_never_created_for_it(self):
        self.assertEqual(hive.drop_embed_key(self.root, "wren"), 0)
        self.assertFalse((self.root / "shared" / "hive").exists())

    def test_the_two_kinds_of_token_never_stand_in_for_each_other(self):
        self.enable()
        self.serve()
        store = self.store()
        store.mint_token("kestrel")
        with self.assertRaises(ValueError):
            store.mint_token("kestrel", scope=("embed",))
        with self.assertRaises(ValueError):
            store.mint_token("robin", scope=("embed", "own"))
        store.mint_token("robin", scope=("embed", "embed"))     # one scope said twice is one
        self.assertEqual(store.drop_embed_key("robin"), 1)
        self.key()
        with self.assertRaises(ValueError):
            store.mint_token("wren")


if __name__ == "__main__":
    unittest.main()
