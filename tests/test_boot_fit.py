"""boot.fit, shared_parts, law_text and trace with a root: the pure parts the digest shares."""
import os
import pathlib
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from cousin_lib import boot, trace
from tests._hermetic import HermeticCase

NOWHERE = {"FRAMEWORK_ROOT": "/nonexistent/framework-root"}


class TestFit(HermeticCase):
    BUDGETS = {"a": (10, 50), "b": (10, 50), "c": (10, 50)}

    def test_each_layer_is_cut_to_its_maximum_marker_inside(self):
        out = boot.fit({"a": "x" * 200, "b": "y", "c": "z"}, self.BUDGETS, ["a", "b", "c"], 10_000)
        self.assertLessEqual(len(out["a"]), 50)
        self.assertIn("truncated, a", out["a"])
        self.assertEqual((out["b"], out["c"]), ("y", "z"))

    def test_the_total_governs_over_the_maxima(self):
        out = boot.fit({k: "w" * 50 for k in "abc"}, self.BUDGETS, ["a", "b", "c"], 100)
        self.assertLessEqual(sum(len(v) for v in out.values()), 100)
        self.assertLessEqual(len(out["a"]), 10)      # the first victim gave first

    def test_order_is_respected_and_the_loop_ends_at_the_minima(self):
        out = boot.fit({k: "w" * 50 for k in "abc"}, self.BUDGETS, ["c", "b"], 1)
        self.assertLessEqual(len(out["c"]), 10)
        self.assertLessEqual(len(out["b"]), 10)
        self.assertEqual(out["a"], "w" * 50)          # not a victim: never cut below its max

    def test_a_layer_absent_from_the_budgets_is_never_touched(self):
        law = "1. never truncated. " * 500
        out = boot.fit({"law": law, "a": "x" * 200}, self.BUDGETS, ["a"], 100)
        self.assertEqual(out["law"], law)

    def test_absent_victims_are_skipped_and_input_is_not_mutated(self):
        sections = {"a": "x" * 200}
        out = boot.fit(sections, self.BUDGETS, ["missing", "a"], 20)
        self.assertEqual(sections["a"], "x" * 200)
        self.assertLessEqual(len(out["a"]), 20)

    def test_a_victim_gives_what_the_total_is_over_by_and_no_more(self):
        budgets = {"a": (100, 1000), "b": (100, 1000)}
        out = boot.fit({"a": "x" * 900, "b": "y" * 900}, budgets, ["a", "b"], 1500)
        self.assertEqual((len(out["a"]), len(out["b"])), (600, 900))
        out = boot.fit({"a": "x" * 900, "b": "y" * 900}, budgets, ["a", "b"], 700)
        self.assertEqual((len(out["a"]), len(out["b"])), (100, 600))


class TestPackBlocks(unittest.TestCase):
    """The blocks of a layer share its room."""

    LONG = [("## one", ["- one %02d %s" % (i, "x" * 90) for i in range(40)], " (in one)"),
            ("## two", ["- two %02d %s" % (i, "x" * 90) for i in range(40)], " (in two)"),
            ("## tiny", ["- tiny a", "- tiny b"], " (in tiny)"),
            ("## three", ["- three %02d %s" % (i, "x" * 90) for i in range(40)], " (in three)")]

    @staticmethod
    def shown(text):
        return {name: text.count("- %s " % name) for name in ("one", "two", "tiny", "three")}

    def test_every_long_block_gets_an_even_part_and_a_short_one_is_whole(self):
        shown = self.shown(boot.pack_blocks(self.LONG, 4000))
        self.assertEqual(shown["tiny"], 2)
        self.assertGreater(shown["one"], 8)
        self.assertLessEqual(max(shown[k] for k in ("one", "two", "three"))
                             - min(shown[k] for k in ("one", "two", "three")), 1)

    def test_what_a_short_block_leaves_goes_to_the_long_ones(self):
        text = boot.pack_blocks([self.LONG[2], self.LONG[0]], 4000)
        self.assertGreater(len(text), 3850)         # less than one entry unused
        self.assertEqual(self.shown(text)["tiny"], 2)

    def test_the_blocks_keep_their_order(self):
        text = boot.pack_blocks(self.LONG, 2000)
        at = [text.index(h) for h, *_ in self.LONG]
        self.assertEqual(at, sorted(at))

    def test_a_cap_bounds_its_block_and_the_rest_goes_to_the_others(self):
        capped = self.LONG[0] + (500,)
        text = boot.pack_blocks([capped, self.LONG[1]], 4000)
        self.assertLessEqual(text.index("## two"), 502)
        self.assertGreater(len(text), 3850)
        self.assertLessEqual(boot.pack_blocks([capped, self.LONG[1]]).index("## two"), 502)

    def test_no_room_asked_for_is_ever_exceeded(self):
        for room in range(0, 5000, 7):
            text = boot.pack_blocks(self.LONG, room)
            self.assertLessEqual(len(text), room)
            for line in text.splitlines():          # whole entries only
                self.assertRegex(line, r"^$|^## |^- \w+ \d\d x{90}$|^- tiny [ab]$|^- \.\.\. \d+ more")

    def test_a_heading_longer_than_the_room_takes_nothing_from_the_others(self):
        long = ("## two\n\n" + "p" * 5000,) + self.LONG[1][1:]      # text above its first bullet
        text = boot.pack_blocks([self.LONG[0], long, self.LONG[2], self.LONG[3]], 4000)
        self.assertEqual(text, boot.pack_blocks([self.LONG[0], self.LONG[2], self.LONG[3]], 4000))
        self.assertGreater(len(text), 3700)
        self.assertEqual(boot.pack_blocks([long], 4000), "")

    def test_all_of_it_without_a_limit(self):
        self.assertEqual(self.shown(boot.pack_blocks(self.LONG)),
                         {"one": 40, "two": 40, "tiny": 2, "three": 40})


class RootCase(HermeticCase):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        shared = self.root / "shared"; shared.mkdir()
        (shared / "rule_quiet.md").write_text("---\nkind: rule\n---\nKeep replies short.\n")
        (shared / "ref_host.md").write_text("---\ndescription: the host map\n---\nbody\n")
        (self.root / "config").mkdir()
        (self.root / "config" / "law.md").write_text("1. The law.\n")


class TestExplicitRoot(RootCase):
    def test_shared_parts_reads_the_given_root_not_the_environment(self):
        with mock.patch.dict(os.environ, NOWHERE):
            rules, index = boot.shared_parts(self.root)
        self.assertEqual(rules, ["### rule_quiet\nKeep replies short."])
        self.assertEqual(index, ["- `ref_host.md`: the host map"])

    def test_law_text_reads_the_given_root(self):
        with mock.patch.dict(os.environ, NOWHERE):
            self.assertEqual(boot.law_text(self.root), "1. The law.\n")
        self.assertEqual(boot.law_text(self.root / "nowhere"), "")

    def test_trace_summary_reads_the_given_roots_ledger(self):
        (self.root / "data").mkdir()
        con = sqlite3.connect(self.root / "data" / "trace-ledger.db")
        con.execute("CREATE TABLE trace_ledger (id INTEGER PRIMARY KEY, ts INTEGER, cousin TEXT,"
                    " tool TEXT, args_summary TEXT, result_summary TEXT)")
        con.execute("INSERT INTO trace_ledger (ts, cousin, tool, args_summary, result_summary)"
                    " VALUES (?, 'wren', 'cousin-memory', 'search x', '')", (int(time.time()),))
        con.commit(); con.close()
        with mock.patch.dict(os.environ, NOWHERE):
            self.assertIn("cousin-memory", trace.summary_for_boot("wren", root=self.root))


if __name__ == "__main__":
    unittest.main()
