"""cousin-channel: a tool's live line into the cousin's own inbox (cousin_lib/channel.py)."""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from cousin_lib import channel, delivery
from cousin_lib.runner.base import folds_into_turn, priority
from cousin_lib.runner.inbox import Inbox


class ChannelTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "wren"
        self.home.mkdir()
        (self.home / "cousin.toml").write_text('slug = "wren"\n[agent]\nrunner = "fake"\n', encoding="utf-8")

    def run_cli(self, *argv, env_home=True):
        out, err = io.StringIO(), io.StringIO()
        old = os.environ.get("COUSIN_HOME")
        if env_home:
            os.environ["COUSIN_HOME"] = str(self.home)
        else:
            os.environ.pop("COUSIN_HOME", None)
        try:
            with redirect_stdout(out), redirect_stderr(err):
                rc = channel.main(list(argv))
        finally:
            if old is None:
                os.environ.pop("COUSIN_HOME", None)
            else:
                os.environ["COUSIN_HOME"] = old
        return rc, out.getvalue(), err.getvalue()

    def test_a_posted_line_is_a_channel_chat_row_that_folds_and_ranks_with_an_operator(self):
        rc, out, _ = self.run_cli("post", "novel", "the player wrote: go on")
        self.assertEqual((rc, out.strip()), (0, delivery.QUEUED))
        rows = Inbox(self.home).open_rows("chat")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["thread_id"], row["source"], row["sender"], row["body"]),
                         ("channel:novel", "chat", "novel", "the player wrote: go on"))
        self.assertTrue(folds_into_turn(row["source"], row["thread_id"]))
        self.assertEqual(priority(row["source"], row["thread_id"]), priority("chat", "operator:priya"))

    def test_a_bad_name_an_empty_line_or_no_home_is_refused_and_nothing_is_kept(self):
        for argv, home in ((("post", "Novel!", "x"), True), (("post", "novel", "   "), True), (("post", "novel", "x"), False)):
            with self.subTest(argv=argv, home=home):
                rc, _, err = self.run_cli(*argv, env_home=home)
                self.assertEqual(rc, 2)
                self.assertTrue(err.startswith("cousin-channel: "))
        self.assertEqual(Inbox(self.home).pending(), 0)

    def test_a_line_that_starts_with_a_dash_posts_from_stdin_or_after_two_dashes(self):
        # the review: "-hello there" as a bare argument was read as -h and posted nothing
        real_stdin = sys.stdin
        sys.stdin = io.StringIO("-hello there")
        try:
            rc, out, _ = self.run_cli("post", "novel", "-")
        finally:
            sys.stdin = real_stdin
        self.assertEqual((rc, out.strip()), (0, delivery.QUEUED))
        rc, out, _ = self.run_cli("post", "novel", "--", "-x marks it")
        self.assertEqual((rc, out.strip()), (0, delivery.QUEUED))
        self.assertEqual([r["body"] for r in Inbox(self.home).open_rows("chat")], ["-hello there", "-x marks it"])

    def test_the_channel_kind_is_a_thread_kind(self):
        self.assertIn("channel", delivery.THREAD_KINDS)
        self.assertEqual(delivery.parse_thread("channel:novel"), ("channel", "novel"))
        with self.assertRaises(delivery.DeliveryError):
            delivery.thread_id("channel")


if __name__ == "__main__":
    unittest.main()
