"""The boot module: the generation counter and its start record, the
truncation marker, and the shared tier's rules and index.

The layers' composition, the total ceiling and degraded detection are
pinned on the state digest that reads them (tests/runner/test_digest.py).
"""
import json
import os
import pathlib
import tempfile
import time
import unittest
from unittest import mock

from cousin_lib import boot, distill
from cousin_lib.boot import (
    _truncate,
    bump_generation,
    generation_started,
    mark_generation_start,
    read_generation,
    shared_parts,
)


class BootCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.home = self.root / "cousins" / "wren"
        (self.home / "data").mkdir(parents=True)
        (self.home / "memory").mkdir()
        patcher = mock.patch.dict(os.environ,
                                  {"FRAMEWORK_ROOT": str(self.root)})
        patcher.start()
        self.addCleanup(patcher.stop)


class TestGeneration(BootCase):
    def test_counter_initializes_at_zero_and_bumps(self):
        self.assertEqual(read_generation(self.home), 0)
        self.assertEqual(bump_generation(self.home), 1)
        self.assertEqual(read_generation(self.home), 1)


class TestGenerationStart(BootCase):
    """When the current generation's session started: what the daily flip
    reads to leave a session younger than the day's flip point alone."""

    def stamp(self):
        return json.loads((self.home / "data" / "generation-started.json").read_text())

    def test_a_home_that_never_started_a_generation_has_no_start(self):
        self.assertIsNone(generation_started(self.home))

    def test_a_bump_records_the_new_generations_start(self):
        before = time.time()
        bump_generation(self.home)
        self.assertEqual(self.stamp()["generation"], 1)
        self.assertGreaterEqual(generation_started(self.home), before)
        self.assertLessEqual(generation_started(self.home), time.time())

    def test_a_start_without_a_bump_is_recorded_too(self):
        # a runner's first boot: a session starts, the generation stays 0
        mark_generation_start(self.home, now=1000.0)
        self.assertEqual(self.stamp(), {"generation": 0, "started": 1000.0})
        self.assertEqual(generation_started(self.home), 1000.0)

    def test_a_home_from_before_the_stamp_falls_back_to_its_last_bump(self):
        path = self.home / "data" / "generation.txt"
        path.write_text("4")
        os.utime(path, (2000.0, 2000.0))
        self.assertEqual(generation_started(self.home), 2000.0)

    def test_a_session_on_file_with_no_generation_record_started_at_an_unknown_time(self):
        # a home from before the stamp that never rolled over: started,
        # when unknown, so as old as can be (the daily flip ends it)
        (self.home / "data" / "runner-session.json").write_text(
            json.dumps({"session_id": "s-1", "updated": 9e9}))
        self.assertEqual(generation_started(self.home), 0.0)

    def test_a_torn_stamp_falls_back(self):
        (self.home / "data" / "generation-started.json").write_text("{")
        self.assertIsNone(generation_started(self.home))


class TestTruncate(BootCase):
    def test_marker_counts_inside_the_budget(self):
        # A marker appended beyond the slice re-triggers the overflow
        # loop on the same victim forever - the flip-hang incident.
        out = _truncate("x" * 500, 100, "layer")
        self.assertLessEqual(len(out), 100)
        self.assertIn("truncated", out)


class TestSharedParts(BootCase):
    """Operator rules in the shared tier are quoted in full; the rest of
    the tier is an index line each."""

    def _shared(self, name, text):
        (self.root / "shared").mkdir(exist_ok=True)
        (self.root / "shared" / name).write_text(text)

    def test_rules_in_full_references_as_index_lines(self):
        self._shared("reference_first-principles.md",
                     "---\nname: fp\ndescription: think first\n"
                     "kind: rule\n---\nA cousin MUST decompose first.\n")
        self._shared("reference_lan-map.md",
                     "---\nname: net\ndescription: the LAN map\n---\n"
                     "the router, the switches and many details\n")
        rules, index = shared_parts(self.root)
        self.assertEqual(rules, ["### reference_first-principles\n"
                                 "A cousin MUST decompose first."])
        self.assertEqual(index, ["- `reference_lan-map.md`: the LAN map"])

    def test_pending_proposals_are_never_read(self):
        (self.root / "shared" / "proposed").mkdir(parents=True)
        (self.root / "shared" / "proposed" / "sam__x.md").write_text(
            "---\nkind: rule\n---\nUNREVIEWED RULE\n")
        self.assertEqual(shared_parts(self.root), ([], []))

    def test_no_shared_tier_is_empty(self):
        self.assertEqual(shared_parts(self.root), ([], []))


if __name__ == "__main__":
    unittest.main()


class TestMemoryOrder(BootCase):
    """Meeting 11 E: the budget cut falls on old conclusions, never on this
    week's or on what the operator, the framework or a tool vouched for."""

    VIEW = ("# Decisions\n\n"
            "- [L3_COUSIN_CONCLUSION] June gate closed (1 entry, 2026-06-02; topic: mh1 gate)\n"
            "- [L3_COUSIN_CONCLUSION] this week's call (1 entry, 2026-10-08; topic: fw call)\n"
            "- [L0_OPERATOR] never push to the old repo (1 entry, 2026-09-01; topic: old repo)\n"
            "- [L3_COUSIN_CONCLUSION] the loop's subject (2 entries, 2026-07-01; topic: tins audit)\n"
            "- [L2_TOOL] measured once (1 entry, superseded 1 earlier, 2026-08-01; topic: probe)\n")

    def test_cited_then_vouched_then_newest_first_and_nothing_dropped(self):
        out = boot._order_view(self.VIEW, "- [ ] finish the tins audit by Friday")
        entries = [l for l in out.splitlines() if l.startswith("- [")]
        self.assertEqual([l.rsplit("topic: ", 1)[1].rstrip(")") for l in entries],
                         ["tins audit", "old repo", "probe", "fw call", "mh1 gate"])
        self.assertTrue(out.startswith("# Decisions"))

    def test_a_topic_is_cited_as_a_whole_word_only(self):
        view = ("- [L3_COUSIN_CONCLUSION] a (1 entry, 2026-10-01; topic: air)\n"
                "- [L3_COUSIN_CONCLUSION] b (1 entry, 2026-06-01; topic: tins)\n")
        out = boot._order_view(view, "- [ ] ship the airtoy; count the tins")
        self.assertTrue(out.splitlines()[0].endswith("topic: tins)"))  # cited
        out = boot._order_view(view, "- [ ] ship the airtoy")
        self.assertIn("topic: air)", out.splitlines()[0])         # newest, not cited

    def test_a_topic_with_parentheses_keeps_its_date_and_topic(self):
        view = ("- [L3_COUSIN_CONCLUSION] old (1 entry, 2026-06-01; topic: x)\n"
                "- [L3_COUSIN_CONCLUSION] new (1 entry, 2026-10-01; topic: HA transport (not MQTT))\n")
        self.assertIn("2026-10-01", boot._order_view(view).splitlines()[0])
        out = boot._order_view(view.replace("2026-10-01", "2026-01-01"),
                               "- [ ] fix the ha transport (not mqtt) retries")
        self.assertIn("HA transport", out.splitlines()[0])

    def test_the_recent_raw_lines_leave_out_the_frameworks_own_log(self):
        raw = pathlib.Path(self.home) / "memory" / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        lines = [{"timestamp": "2026-10-09T10:00:00+00:00", "topic": t, "content": c,
                  "truth_level": "L3_COUSIN_CONCLUSION"}
                 for t, c in (("episode:s-1", "nothing came in"),
                              ("job:build", "job #3 done"),
                              ("framework:handoff", "handoff written"),
                              ("tins", "the tins moved"))]
        (raw / "2026-10-09.jsonl").write_text("".join(json.dumps(l) + "\n" for l in lines))
        out = boot._memories(self.home, 20000)
        self.assertIn("the tins moved", out)
        for noise in ("nothing came in", "job #3 done", "handoff written"):
            self.assertNotIn(noise, out)

    def test_a_view_behind_raw_never_hides_the_newer_memory(self):
        def note(hour, text):
            raw = pathlib.Path(self.home) / "memory" / "raw"
            raw.mkdir(parents=True, exist_ok=True)
            with open(raw / "2026-10-09.jsonl", "a") as fh:
                fh.write(json.dumps({"timestamp": "2026-10-09T%02d:00:00+00:00" % hour,
                                     "topic": "valve", "content": text, "source": "remember"}) + "\n")
        note(1, "the host runs with the\n  valve open")
        distill.distill(self.home)
        self.assertEqual(boot._memories(self.home, 20000).count("valve open"), 1)
        note(2, "the host runs with the valve closed")          # and no distill after it
        out = boot._memories(self.home, 20000)
        self.assertIn("valve closed", out)
        distill.distill(self.home)
        out = boot._memories(self.home, 20000)
        self.assertEqual((out.count("valve closed"), out.count("valve open")), (1, 0))

    def test_a_memory_a_view_shows_is_not_shown_again_as_a_raw_line(self):
        view = ("## project-facts.md", ["- [L2_TOOL] the pump runs (2 entries, 2026-10-09; topic: pump (cellar))",
                                        "- [L3_COUSIN_CONCLUSION] the lamp is out (1 entry, 2026-10-08; topic: lamp)"],
                " (in the view)")
        raw = (boot.RAW_HEADING, ["- [pump (cellar)] the pump runs", "- [pump] another pump",
                                  "- [lamp] the lamp is out", "- [pump (cellar)] the pump stood still"],
               " (in raw)")
        out = boot.pack_memories([view, raw])
        self.assertEqual(out.split(boot.RAW_HEADING)[1].split(), "- [pump] another pump".split())
        # a line the cut took out of the view stays in the raw list
        out = boot.pack_memories([view + (150,), raw])
        self.assertNotIn("topic: lamp", out)
        self.assertIn("- [lamp] the lamp is out", out)
        self.assertNotIn("the pump stood still", out)
        # nothing left to say: no empty heading
        self.assertNotIn(boot.RAW_HEADING, boot.pack_memories([view, (raw[0], raw[1][:1], raw[2])]))
