"""The memory rubric (cousin_lib/memory_rubric.py): one written set of
rules for what gets saved, carried by every prompt in which the framework
asks a model to store, judge or hand off memory. The tests read the BUILT
prompts, not the constant alone. None of them is in a cached prefix: the
contract's pinned bytes (tests/runner/test_contract_lanes.py) did not move."""
import types
import unittest

from cousin_lib import dream_memory, memory_rubric, review_gate
from cousin_lib.runner import extract, rollover
from tests._hermetic import HermeticCase


class TestTheRubric(HermeticCase):
    def test_it_holds_each_rule_the_framework_writes_by(self):
        keys = [k for k, _ in memory_rubric.RULES]
        self.assertEqual(keys, ["shown", "stated", "dead-ends", "one-claim",
                                "operator-cite", "uncertain"])
        self.assertEqual([k for k, _ in memory_rubric.HANDOFF_RULES], ["unverified", "verbatim"])
        self.assertIn("hypothesis", memory_rubric.rule("uncertain"))
        self.assertIn("cite", memory_rubric.rule("operator-cite"))
        self.assertIn("verbatim", memory_rubric.rule("verbatim"))

    def test_the_texts_are_numbered_ascii_and_free_of_em_dashes(self):
        for text in (memory_rubric.STORE, memory_rubric.HANDOFF):
            self.assertTrue(text.isascii(), text)
            self.assertNotIn(chr(0x2014), text)       # no em dash
        self.assertIn("\n1. Save only what", memory_rubric.STORE)
        self.assertIn("\n7. Mark every claim", memory_rubric.HANDOFF)

    def test_rule_numbers_follow_the_store_order(self):
        self.assertEqual(memory_rubric.numbers("shown", "stated", "dead-ends"), "1, 2 or 3")
        self.assertEqual(memory_rubric.numbers("uncertain"), "6")


class TestEveryPromptCarriesIt(HermeticCase):
    def test_the_review_gates_prompt(self):
        rows = [{"id": "3f9a1c0b27de", "topic": "spare keys", "content": "in the tin",
                 "truth_level": "L0_OPERATOR", "cite": "chat #1180"},
                {"id": "81d2e4f09a3c", "topic": "barn", "content": "probably blue"}]
        text = review_gate.review_prompt(rows)
        self.assertIn(memory_rubric.STORE, text)
        self.assertIn("rule 1, 2 or 3", text)
        # the reviewer never sees the conversation: it drops on what the line
        # itself shows, and otherwise keeps the entry with the rule named
        self.assertIn("not the conversation it came from", text)
        self.assertIn("only when the line itself shows the break", text)
        self.assertIn("When only the conversation could tell, keep it and name the rule", text)
        # the reviewer sees what the level rules are about: each level and cite
        self.assertIn("3f9a1c0b27de [spare keys] (L0_OPERATOR, cite: chat #1180) in the tin", text)
        self.assertIn("81d2e4f09a3c [barn] (L3_COUSIN_CONCLUSION, no cite) probably blue", text)
        # the entries come after the rubric: the brief is a static prefix
        self.assertLess(text.index(memory_rubric.STORE), text.index("3f9a1c0b27de"))

    def test_the_dreaming_prompt(self):
        piece = types.SimpleNamespace(text="(a slice)", tensions=[])
        text = dream_memory.prompt(piece)
        self.assertIn(memory_rubric.STORE, text)
        self.assertIn("written\n  at level hypothesis", text)
        self.assertLess(text.index(memory_rubric.STORE), text.index("Your slice:"))

    def test_the_memory_proposal(self):
        text = extract.proposal_text(["Decided to keep the ledger in SQLite."])
        self.assertTrue(text.startswith(extract.PROPOSAL_MARK))
        self.assertIn(memory_rubric.STORE, text)

    def test_the_handoff_request_carries_the_handoff_rules(self):
        bequest = "You are about to be reincarnated.\nWrite a bequest to your successor."
        for reason in ("max_age", bequest):
            text = rollover.handoff_request_text(reason)
            self.assertIn(memory_rubric.HANDOFF, text)
            self.assertIn("unverified", text)
            self.assertIn("level hypothesis", text)
            self.assertIn("verbatim", text)


if __name__ == "__main__":
    unittest.main()
