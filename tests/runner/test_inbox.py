"""The inbox: durable, thread-keyed, claimed in priority order."""
import multiprocessing
import sqlite3
import time
import types
import unittest
from unittest import mock

from cousin_lib.delivery import Item
from cousin_lib.runner.inbox import Inbox, RunnerInbox
from tests._hermetic import HermeticCase
from tests.runner._home import temp_home


def _item(thread="operator:priya", source="chat", body="hello", **kw):
    return Item(thread_id=thread, source=source, body=body, **kw)


class InboxCase(HermeticCase):
    def setUp(self):
        super().setUp()
        self.home = temp_home(self)
        self.inbox = Inbox(self.home)


class TestReading(InboxCase):
    """What the chat shows beside a sent message (Inbox.reading)."""

    def state(self, message_id, user="Priya"):
        return (self.inbox.reading(user).get(message_id) or {}).get("state")

    def test_a_claimed_row_waits_until_the_model_has_it(self):
        row = self.inbox.put(_item(message_id=5))
        self.assertEqual(self.state(5), "waiting")
        self.inbox.claim()
        self.assertEqual(self.state(5), "waiting")
        self.inbox.seen([row])
        self.assertEqual(self.state(5), "seen")
        at = self.inbox.reading("priya")[5]["at"]
        self.inbox.seen([row])
        self.inbox.done(row, "failed")      # the turn failed later: it was read all the same
        self.assertEqual(self.inbox.reading("priya")[5], {"state": "seen", "at": at})

    def test_a_row_put_back_waits_again(self):
        row = self.inbox.put(_item(message_id=5))
        for back in (lambda: self.inbox.requeue(row),
                     lambda: self.inbox.requeue_claimant("me"),
                     lambda: self.inbox.requeue_stale(-1)):
            self.inbox.claim(claimant="me")
            self.inbox.seen([row])
            self.assertEqual(self.state(5), "seen")
            back()
            self.assertEqual(self.state(5), "waiting")

    def test_a_mark_that_comes_after_the_way_back_is_none(self):
        row = self.inbox.put(_item(message_id=5))
        self.inbox.claim()
        self.inbox.requeue(row)
        self.inbox.seen([row])              # late: the row is queued again
        self.assertEqual(self.state(5), "waiting")
        self.inbox.claim()
        self.inbox.seen([row])
        self.assertEqual(self.state(5), "seen")

    def test_a_row_closed_with_no_seen_time_is_seen_or_failed(self):
        self.inbox.done(self.inbox.put(_item(message_id=6)), "delivered")
        self.inbox.done(self.inbox.put(_item(message_id=7)), "failed")
        self.assertEqual((self.state(6), self.state(7)), ("seen", "failed"))

    def test_only_the_users_own_chat_is_named(self):
        self.inbox.put(_item(message_id=8))
        self.inbox.put(_item(thread="person:Sam", message_id=9))
        self.inbox.put(_item(thread="peer:testa", message_id=10))
        self.inbox.put(_item(thread="loop:x", source="loop"))
        self.assertEqual(set(self.inbox.reading("sam")), {9})
        self.assertEqual(set(self.inbox.reading("priya")), {8})

    def test_a_store_another_process_holds_costs_the_mark_only(self):
        row = self.inbox.put(_item(message_id=11))
        self.inbox.claim()
        with mock.patch("cousin_lib.runner.inbox.LOOK_WAIT_S", 0.05):
            held = sqlite3.connect(self.inbox.path, isolation_level=None)
            held.execute("BEGIN IMMEDIATE")
            try:
                self.inbox.seen([row])
            finally:
                held.execute("ROLLBACK")
                held.close()
        self.assertEqual(self.state(11), "waiting")


class TestPutAndClaim(InboxCase):
    def test_put_returns_a_growing_id_and_claim_is_oldest_first(self):
        a = self.inbox.put(_item(body="one"))
        b = self.inbox.put(_item(body="two"))
        self.assertLess(a, b)
        rows = self.inbox.claim(limit=2)
        self.assertEqual([r["body"] for r in rows], ["one", "two"])
        self.assertEqual(rows[0]["state"], "claimed")

    def test_claim_orders_by_source_priority_before_age(self):
        self.inbox.put(_item(thread="loop:heartbeat", source="loop", body="loop"))
        self.inbox.put(_item(thread="peer:testa", source="chat", body="peer"))
        self.inbox.put(_item(thread="meeting:7", source="meeting", body="meeting"))
        self.inbox.put(_item(thread="operator:priya", source="chat", body="op"))
        self.inbox.put(_item(thread="system", source="flip", body="flip"))
        rows = self.inbox.claim(limit=5)
        self.assertEqual([r["body"] for r in rows],
                         ["flip", "op", "meeting", "peer", "loop"])

    def test_a_claimed_row_is_not_claimed_twice(self):
        self.inbox.put(_item())
        first = self.inbox.claim()
        second = self.inbox.claim()
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])

    def test_pending_counts_queued_only(self):
        self.inbox.put(_item()); self.inbox.put(_item())
        self.assertEqual(self.inbox.pending(), 2)
        self.inbox.claim()
        self.assertEqual(self.inbox.pending(), 1)

    def test_attachments_and_context_round_trip(self):
        i = self.inbox.put(_item(attachments=("/tmp/a.png",), context="[recall] x",
                                 sender="Priya", message_id=42))
        row = self.inbox.get(i)
        self.assertEqual(row["attachments"], ["/tmp/a.png"])
        self.assertEqual(row["context"], "[recall] x")
        self.assertEqual(row["sender"], "Priya")
        self.assertEqual(row["message_id"], 42)


class TestKeyed(InboxCase):
    """delivery.keyed: one row per key, whatever happened to the first."""

    def test_a_second_put_under_a_key_is_the_first_row(self):
        from cousin_lib import delivery
        first = self.inbox.put(Item("schedule", "schedule", "water the tins"), key="schedule:7")
        self.inbox.done(first, "delivered")
        again = self.inbox.put(Item("schedule", "schedule", "water the tins"), key="schedule:7")
        self.assertEqual(again, first)
        self.assertEqual(self.inbox.unfinished(), 0)
        self.assertEqual(self.inbox.keyed_id("schedule:7"), first)
        outs = []
        for _ in range(2):          # a repeat after a crash: the same row
            with delivery.keyed("schedule:8"):
                outs.append(delivery.deliver(self.home, Item("schedule", "schedule", "x"),
                                             wait=False))
        self.assertEqual(outs, [delivery.QUEUED, delivery.QUEUED])
        self.assertEqual(self.inbox.unfinished(), 1)

    def test_only_the_first_put_inside_keyed_carries_the_key(self):
        from cousin_lib import delivery
        with delivery.keyed("peer:kestrel:m-1"):
            delivery.deliver(self.home, Item("operator:wren", "chat", "message"), wait=False)
            delivery.deliver(self.home, Item("system", "hook", "a hook's inject"), wait=False)
        self.assertEqual(self.inbox.unfinished(), 2)
        with delivery.keyed("peer:kestrel:m-1"):
            delivery.deliver(self.home, Item("operator:wren", "chat", "message"), wait=False)
        self.assertEqual(self.inbox.unfinished(), 2)

    def test_unkeyed_puts_never_collide(self):
        self.inbox.put(Item("schedule", "schedule", "a"))
        self.inbox.put(Item("schedule", "schedule", "a"))
        self.assertEqual(self.inbox.unfinished(), 2)
        self.assertIsNone(self.inbox.keyed_id("schedule:1"))


class TestDone(InboxCase):
    def test_done_records_outcome_and_is_idempotent(self):
        i = self.inbox.put(_item())
        self.inbox.claim()
        self.inbox.done(i, "delivered", "turn 1")
        self.inbox.done(i, "delivered", "turn 1")
        row = self.inbox.get(i)
        self.assertEqual((row["state"], row["outcome"], row["detail"]),
                         ("done", "delivered", "turn 1"))

    def test_one_result_closes_two_rows(self):
        # a message sent mid-turn is folded into the running
        # turn and ONE result closes both. done() per consumed row.
        a = self.inbox.put(_item(body="first"))
        b = self.inbox.put(_item(body="second, mid-turn"))
        claimed = self.inbox.claim(limit=2)
        for row in claimed:
            self.inbox.done(row["id"], "delivered", "result #1")
        self.assertEqual(self.inbox.get(a)["state"], "done")
        self.assertEqual(self.inbox.get(b)["state"], "done")
        self.assertEqual(self.inbox.pending(), 0)

    def test_requeue_resets_a_claimed_row_to_queued(self):
        i = self.inbox.put(_item())
        self.inbox.claim()
        self.inbox.requeue(i)
        row = self.inbox.get(i)
        self.assertEqual(row["state"], "queued")
        self.assertEqual(len(self.inbox.claim()), 1)


class TestARunnersOwnRowsOnABusyStore(InboxCase):
    """A runner closes and puts back rows it holds: another writer's lock
    delays that, it never fails the turn."""

    def setUp(self):
        super().setUp()
        from cousin_lib.runner.base import StoreBusy
        self.said = []
        stream = types.SimpleNamespace(append=lambda kind, payload: self.said.append(payload))
        self.mine = RunnerInbox(self.home, StoreBusy(stream))
        self.writer = sqlite3.connect(self.mine.path, isolation_level=None)
        self.addCleanup(self.writer.close)

    def _claimed(self, n):
        for _ in range(n):
            self.mine.put(_item())
        return [r["id"] for r in self.mine.claim(limit=n)]

    def test_a_close_waits_its_turn_and_lands_before_the_next_claim(self):
        ids = self._claimed(6)
        self.writer.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        for i in ids[:5]:
            self.mine.done(i, "delivered", "turn x")
        self.mine.requeue(ids[5])
        self.assertLess(time.monotonic() - started, 5.0)     # one wait, not one per row
        self.assertEqual({self.mine.get(i)["state"] for i in ids}, {"claimed"})
        with self.assertRaises(sqlite3.OperationalError):
            self.mine.claim()                                # still held: the caller's to wait out
        self.writer.execute("ROLLBACK")
        self.assertEqual([r["id"] for r in self.mine.claim()], [ids[5]])
        self.assertEqual({(self.mine.get(i)["outcome"], self.mine.get(i)["detail"])
                          for i in ids[:5]}, {("delivered", "turn x")})
        self.assertEqual([p["ongoing"] for p in self.said], [True, False])

    def test_the_later_write_of_a_row_is_the_one_that_lands(self):
        [i] = self._claimed(1)
        self.writer.execute("BEGIN IMMEDIATE")
        self.mine.requeue(i)
        self.mine.done(i, "failed", "gone")
        self.writer.execute("ROLLBACK")
        self.assertEqual(self.mine.claim(), [])
        self.assertEqual(self.mine.get(i)["outcome"], "failed")

    def test_any_other_error_is_still_raised(self):
        [i] = self._claimed(1)
        with mock.patch.object(Inbox, "done", side_effect=sqlite3.OperationalError("disk I/O error")):
            with self.assertRaises(sqlite3.OperationalError):
                self.mine.done(i, "delivered")
        self.assertEqual(self.said, [])

    def test_the_last_try_at_a_stop_lands_it_or_leaves_it_to_the_next_start(self):
        [i] = self._claimed(1)
        self.writer.execute("BEGIN IMMEDIATE")
        self.mine.done(i, "delivered")
        self.writer.execute("ROLLBACK")
        self.mine.last_try()
        self.assertEqual(self.mine.get(i)["outcome"], "delivered")

    def test_a_wait_that_makes_no_claim_lands_it_too(self):
        [i] = self._claimed(1)
        self.writer.execute("BEGIN IMMEDIATE")
        self.mine.requeue(i)
        self.mine.try_settle(wait_s=0)                       # still held: nothing raised, kept
        self.assertTrue(self.mine.owes())
        self.writer.execute("ROLLBACK")
        self.mine.try_settle(wait_s=0)
        self.assertEqual((self.mine.owes(), self.mine.get(i)["state"]), (False, "queued"))
        self.assertEqual([p["ongoing"] for p in self.said], [True, False])

    def test_an_error_in_that_wait_is_said_once_not_every_second(self):
        [i] = self._claimed(1)
        self.writer.execute("BEGIN IMMEDIATE")
        self.mine.requeue(i)
        self.writer.execute("ROLLBACK")
        with mock.patch.object(Inbox, "requeue", side_effect=sqlite3.OperationalError("disk I/O error")):
            self.mine.try_settle()
            self.mine.try_settle()
        self.assertEqual([p["error"] for p in self.said if "subtype" not in p],
                         ["inbox: OperationalError: disk I/O error"])


class TestAFinishedTurnsRows(InboxCase):
    """What a runner that is gone had finished is closed, not run again."""

    def _finished(self, claimant):
        from cousin_lib.runner.stream import EventStream
        self.inbox.put(_item())
        [row] = self.inbox.claim(claimant=claimant)
        EventStream(self.home, claimant).append("result", {"inbox_ids": [row["id"]]})
        return row["id"]

    def test_one_claimants_rows_are_closed_and_a_live_ones_left(self):
        gone, live = self._finished("sdk-gone"), self._finished("sdk-live")
        self.assertEqual(self.inbox.close_recorded("sdk-gone"), [gone])
        self.assertEqual(self.inbox.get(live)["state"], "claimed")
        self.assertEqual(self.inbox.close_recorded(), [live])

    def test_a_busy_store_is_raised_never_kept_for_later(self):
        # the caller requeues next: a close kept for later would run the turn again
        from cousin_lib.runner.base import StoreBusy
        from tests.runner._held import hold
        i = self._finished("sdk-gone")
        mine = RunnerInbox(self.home, StoreBusy(types.SimpleNamespace(append=lambda *a: None)))
        hold(self, "done")
        self.assertEqual(mine.close_recorded("sdk-gone"), [i])
        self.assertEqual((mine.owes(), mine.get(i)["outcome"]), (False, "delivered"))


class TestALookThatFindsNothing(InboxCase):
    """A runner looks for work several times a second: a look that finds
    nothing must not wait for, or take, the store's write lock."""

    def test_it_never_waits_for_another_writer(self):
        self.inbox.put(_item())
        self.inbox.done(self.inbox.claim()[0]["id"], "delivered")
        writer = sqlite3.connect(self.inbox.path, isolation_level=None)
        self.addCleanup(writer.close)
        writer.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        self.assertEqual(self.inbox.claim(), [])
        self.assertLess(time.monotonic() - started, 5.0)     # the busy timeout is 30 s
        writer.execute("ROLLBACK")

    def test_source_and_kinds_pick_the_rows_a_live_turn_folds(self):
        from cousin_lib.runner.base import FOLDED_KINDS, FOLDED_SOURCE, folds_into_turn
        rows = [("operator:sam", "chat"), ("peer:ada", "chat"), ("channel:game", "chat"),
                ("operator:sam", "reaction"), ("operator:sam", "decision"), ("meeting:4", "chat"),
                ("system", "job"), ("loop:beat", "loop"), ("system", "interrupt")]
        ids = [self.inbox.put(Item(thread_id=t, source=s, sender="", body="b")) for t, s in rows]
        got = {r["id"] for r in self.inbox.claim(limit=20, kinds=FOLDED_KINDS,
                                                 source=FOLDED_SOURCE)}
        self.assertEqual(got, {i for i, (t, s) in zip(ids, rows) if folds_into_turn(s, t)})
        self.assertEqual(self.inbox.pending(), len(rows) - 3)


class TestUnfinished(InboxCase):
    def test_unfinished_counts_queued_and_claimed(self):
        self.inbox.put(_item())
        self.inbox.put(_item())
        claimed = self.inbox.claim()
        claimed_id = claimed[0]["id"]
        self.assertEqual(self.inbox.pending(), 1)
        self.assertEqual(self.inbox.unfinished(), 2)
        self.inbox.done(claimed_id, "delivered")
        self.assertEqual(self.inbox.unfinished(), 1)


class TestDurability(InboxCase):
    def test_requeue_stale_returns_a_row_claimed_by_a_dead_runner(self):
        i = self.inbox.put(_item())
        self.inbox.claim(claimant="pid:99999")
        self.assertEqual(self.inbox.requeue_stale(older_than_s=0.0), 1)
        self.assertEqual(self.inbox.get(i)["state"], "queued")
        self.assertEqual(len(self.inbox.claim()), 1)

    def test_requeue_stale_leaves_a_fresh_claim_alone(self):
        self.inbox.put(_item())
        self.inbox.claim()
        self.assertEqual(self.inbox.requeue_stale(older_than_s=3600.0), 0)

    def test_a_row_survives_process_death_between_put_and_claim(self):
        self.inbox.put(_item(body="survivor"))
        del self.inbox
        again = Inbox(self.home)
        self.assertEqual([r["body"] for r in again.claim()], ["survivor"])


def _claim_in_child(home_str, out):
    inbox = Inbox(home_str)
    rows = inbox.claim(limit=1, claimant="child")
    out.put([r["id"] for r in rows])


class TestTwoProcesses(InboxCase):
    def test_two_processes_never_claim_the_same_row(self):
        ids = [self.inbox.put(_item(body=str(n))) for n in range(20)]
        ctx = multiprocessing.get_context("fork")
        out = ctx.Queue()
        procs = [ctx.Process(target=_claim_in_child, args=(str(self.home), out))
                 for _ in range(8)]
        for p in procs: p.start()
        for p in procs: p.join(10)
        got = []
        while not out.empty():
            got.extend(out.get())
        self.assertEqual(len(got), 8)
        self.assertEqual(len(set(got)), 8, "a row was claimed twice")
        self.assertTrue(set(got) <= set(ids))


class TestClaimIdAndOpenRows(HermeticCase):
    def test_claim_id_takes_that_row_only_while_queued(self):
        inbox = Inbox(temp_home(self))
        a = inbox.put(Item("operator:priya", "chat", "older", sender="Priya"))
        b = inbox.put(Item("system", "boot", "digest", sender="runner"))
        self.assertEqual(inbox.claim_id(b, claimant="x")["body"], "digest")
        self.assertIsNone(inbox.claim_id(b, claimant="x"))           # already claimed
        self.assertEqual(inbox.claim(limit=5)[0]["id"], a)            # the rest is untouched

    def test_open_rows_lists_queued_and_claimed_of_one_source(self):
        inbox = Inbox(temp_home(self))
        f1 = inbox.put(Item("system", "flip", "one", sender="runner"))
        inbox.put(Item("operator:priya", "chat", "x", sender="Priya"))
        f2 = inbox.put(Item("system", "flip", "two", sender="runner"))
        inbox.done(f2, "delivered")
        inbox.claim_id(f1, claimant="x")
        self.assertEqual([r["id"] for r in inbox.open_rows("flip")], [f1])


    def test_done_if_queued_closes_only_a_queued_row_with_that_body(self):
        inbox = Inbox(temp_home(self))
        a = inbox.put(Item("system", "flip", "max_age", sender="runner"))
        self.assertFalse(inbox.done_if_queued(a, "delivered", "d", body="another body"))
        self.assertTrue(inbox.replace_body(a, "a bequest"))
        self.assertFalse(inbox.done_if_queued(a, "delivered", "d", body="max_age"))   # rewritten
        self.assertEqual(inbox.get(a)["state"], "queued")
        inbox.claim_id(a, claimant="x")
        self.assertFalse(inbox.done_if_queued(a, "delivered", "d", body="a bequest"))  # claimed
        b = inbox.put(Item("system", "flip", "max_age", sender="runner"))
        self.assertTrue(inbox.done_if_queued(b, "delivered", "d", body="max_age"))
        self.assertEqual((inbox.get(b)["state"], inbox.get(b)["outcome"]), ("done", "delivered"))


if __name__ == "__main__":
    unittest.main()
