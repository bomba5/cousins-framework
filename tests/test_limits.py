"""Usage windows are the account's: one record for every cousin on it, the
last number kept while the window lasts, and one notice per stop."""
import fcntl
import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from cousin_lib import limits
from cousin_lib.server.storage import ChatStore

T = 1_790_000_000.0
RESET = T + 3600


class LimitsCase(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.told = []

    def see(self, status, *, account="host", window="seven_day", resets_at=RESET, at=T, **kw):
        return limits.observe(self.root, account, window=window, status=status,
                              resets_at=resets_at, at=at, tell=self.told.append, **kw)

    def row(self, now=T, account="host"):
        return limits.view(self.root, now)[account][0]


class Record(LimitsCase):
    def test_an_event_without_a_number_keeps_the_last_one(self):
        self.see("allowed_warning", utilization=0.95)
        self.see("allowed", at=T + 60)
        row = self.row(T + 60)
        self.assertEqual((row["status"], row["utilization"], row["utilization_at"], row["at"]),
                         ("allowed", 0.95, T, T + 60))

    def test_a_new_window_starts_without_the_old_number(self):
        self.see("allowed_warning", utilization=0.95)
        self.see("allowed", resets_at=RESET + 7 * 86400, at=RESET + 1)
        self.assertIsNone(self.row(RESET + 1)["utilization"])

    def test_a_window_that_reset_is_gone_from_the_view(self):
        self.see("rejected")
        self.assertTrue(self.row(RESET - 1)["stopped"])
        self.assertEqual(limits.view(self.root, RESET), {})

    def test_accounts_and_windows_are_apart_and_a_stop_comes_first(self):
        self.see("allowed", window="five_hour")
        self.see("rejected", window="seven_day_opus", model="m-1")
        self.see("allowed", account="fleet")
        seen = limits.view(self.root, T)
        self.assertEqual([(r["type"], r["stopped"], r["whole_account"]) for r in seen["host"]],
                         [("seven_day_opus", True, False), ("five_hour", False, True)])
        self.assertEqual([r["stopped"] for r in seen["fleet"]], [False])

    def test_an_older_event_does_not_undo_a_newer_one(self):
        self.see("rejected", at=T + 5)
        self.see("allowed", at=T)
        self.assertEqual(self.row()["status"], "rejected")
        self.see("allowed", resets_at=T - 600, at=T + 6)       # a window already gone
        self.assertEqual((self.row()["status"], self.row()["resets_at"]), ("rejected", RESET))

    def test_a_reset_that_moved_earlier_is_the_window_now(self):
        self.see("allowed_warning", utilization=0.9, resets_at=RESET + 5 * 86400)
        self.assertTrue(self.see("rejected", at=T + 60))
        row = self.row(T + 60)
        self.assertEqual((row["stopped"], row["resets_at"], row["utilization"]),
                         (True, RESET, None))
        # an event from before the move does not bring the old reset back
        self.see("allowed", resets_at=RESET + 5 * 86400, at=T + 30)
        self.assertEqual(self.row(T + 60)["resets_at"], RESET)

    def test_a_broken_file_reads_as_nothing_and_is_replaced(self):
        path = self.root / "data" / "limits.json"
        path.parent.mkdir()
        for text in ("{", "[]", '{"host": 3}', '{"host": {"seven_day": 1}}',
                     '{"host": {"seven_day": {"status": "allowed", "resets_at": "x", "at": 1}}}',
                     '{"host": {"seven_day": {"status": "allowed", "resets_at": %d, "at": null}}}'
                     % RESET):
            path.write_text(text)
            self.assertEqual(limits.view(self.root, T), {}, text)
        self.see("allowed")
        self.assertEqual(self.row()["status"], "allowed")


class Told(LimitsCase):
    def test_one_notice_per_stop_however_many_cousins_meet_it(self):
        self.assertTrue(self.see("rejected"))
        self.assertFalse(self.see("rejected", at=T + 1))
        self.assertFalse(self.see("rejected", at=T + 2))
        self.assertEqual(len(self.told), 1)
        # the next window's stop is news again
        self.assertTrue(self.see("rejected", resets_at=RESET + 9000, at=RESET + 1))

    def test_cousins_stopped_at_the_same_moment_tell_once(self):
        gate = threading.Barrier(8)

        def one():
            gate.wait()
            self.see("rejected")
        threads = [threading.Thread(target=one) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(self.told), 1)

    def test_a_stop_without_a_reset_time_belongs_to_the_window_known(self):
        self.see("allowed_warning", utilization=0.95)
        self.assertTrue(self.see("rejected", resets_at=None, at=T + 60))
        row = self.row(T + 60)
        self.assertEqual((row["stopped"], row["resets_at"], row["utilization"]),
                         (True, RESET, 0.95))
        self.assertFalse(self.see("rejected", at=T + 120))

    def test_a_stop_told_without_its_reset_time_is_not_told_again_with_it(self):
        self.assertTrue(self.see("rejected", resets_at=None))
        self.assertFalse(self.see("rejected", at=T + 60))
        self.assertEqual(self.row(T + 60)["resets_at"], RESET)

    def test_a_lock_that_is_never_given_back_is_an_error_not_a_wait(self):
        (self.root / "data").mkdir()
        with open(self.root / "data" / "limits.json.lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            with mock.patch.object(limits, "LOCK_WAIT_S", 0.2), self.assertRaises(TimeoutError):
                self.see("rejected")
        self.assertTrue(self.see("rejected"))

    def test_a_warning_and_an_absorbed_rejection_tell_nobody(self):
        self.see("allowed_warning", utilization=0.9)
        self.see("rejected", overage=True)
        self.assertEqual(self.told, [])
        self.assertFalse(self.row()["stopped"])

    def test_a_notice_that_failed_is_the_next_cousins(self):
        def broken(row):
            raise OSError("disk full")
        with self.assertRaises(OSError):
            limits.observe(self.root, "host", window="seven_day", status="rejected",
                           resets_at=RESET, at=T, tell=broken)
        self.assertTrue(self.row()["stopped"])      # noted all the same
        self.assertTrue(self.see("rejected", at=T + 1))
        self.assertEqual(len(self.told), 1)

    def test_a_stop_without_a_reset_time_is_told_again_much_later(self):
        self.see("rejected", resets_at=None)
        self.see("rejected", resets_at=None, at=T + 60)
        self.assertEqual(len(self.told), 1)
        self.see("rejected", resets_at=None, at=T + 60 + limits.UNDATED_S)
        self.assertEqual(len(self.told), 2)

    def test_events_in_between_do_not_keep_an_undated_notice_alive(self):
        for later, reset in ((48, None), (20, T + 100 * 3600)):
            with self.subTest(reset=reset):
                account = "a%d" % later
                self.assertTrue(self.see("rejected", account=account, resets_at=None))
                for hour in range(1, later):
                    self.assertFalse(self.see("allowed", account=account, resets_at=None,
                                              at=T + hour * 3600))
                self.assertTrue(self.see("rejected", account=account, resets_at=reset,
                                         at=T + later * 3600))


class Notice(LimitsCase):
    def test_the_whole_accounts_window_names_the_reset(self):
        text = limits.notice("host", "seven_day", {"resets_at": RESET, "model": "m-1"})
        self.assertIn("Account host has reached its 7-day usage limit. It resets 20", text)
        self.assertIn("Every cousin on this account waits", text)
        self.assertNotIn("m-1", text)

    def test_another_window_does_not_claim_the_whole_account(self):
        text = limits.notice("host", "seven_day_opus", {"resets_at": None, "model": "m-1"})
        self.assertIn("(seven day opus) on m-1. The reset time is not known.", text)
        self.assertIn("another model may still answer", text)
        self.assertNotIn("Every cousin", text)

    def home(self, operator):
        home = self.root / "cousins" / "wren"
        (home / "data").mkdir(parents=True)
        (home / "cousin.toml").write_text('[cousin]\nslug = "wren"\nname = "Wren"\n%s' % (
            '\n[operator]\nname = "%s"\n' % operator if operator else ""))
        return home

    def test_it_is_one_row_on_the_operators_chat(self):
        home = self.home("Priya")
        limits.tell_operator(home, "wren", "host", "seven_day", {"resets_at": RESET})
        store = ChatStore(home / "data" / "chat.db")
        self.addCleanup(store.close)
        rows = store.history("priya")
        rows = rows.get("messages") if isinstance(rows, dict) else rows
        self.assertEqual([(r["user"], r["type"]) for r in rows], [("cousin-runner", "wren")])
        self.assertIn("7-day usage limit", json.dumps(rows))

    def test_without_an_operator_there_is_nobody_to_tell(self):
        home = self.home(None)
        limits.tell_operator(home, "wren", "host", "seven_day", {"resets_at": RESET})
        self.assertFalse((home / "data" / "chat.db").exists())


if __name__ == "__main__":
    unittest.main()
