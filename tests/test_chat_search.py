"""The chat collection: a cousin's search over its own chat history
(cousin_lib.chat_search), the memory tool's and the CLI's way in, and
the rule of which threads a turn may see."""
import contextlib
import io
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from cousin_lib import chat_search, mcp_server
from cousin_lib.delivery import Item
from cousin_lib.runner import tools
from cousin_lib.runner.inbox import Inbox
from cousin_lib.runner.policy import Policy
from cousin_lib.runner.turn import Turn
from cousin_lib.server.storage import ChatStore
from tests._hermetic import HermeticCase


def opt_in(home):
    with open(home / "cousin.toml", "a") as fh:
        fh.write("\n[chat_search]\noperator_sees_persons = true\n")


class ChatCase(HermeticCase):
    """An install with two cousins: wren (operator Ana) and kestrel."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        (self.root / "config").mkdir()
        self.home = self._cousin("wren")
        self.other = self._cousin("kestrel")

    def _cousin(self, slug):
        home = self.root / "cousins" / slug
        (home / "data").mkdir(parents=True)
        (home / "memory").mkdir()
        (home / "cousin.toml").write_text(
            '[cousin]\nslug = "%s"\nname = "%s"\n\n[operator]\nname = "Ana"\n'
            '\n[agent]\nrunner = "fake"\n' % (slug, slug.capitalize()))
        return home

    def say(self, chat_user, user, text, home=None, msg_type="user"):
        store = ChatStore((home or self.home) / "data" / "chat.db")
        try:
            return store.add_message(chat_user=chat_user, user=user, message=text,
                                     msg_type=msg_type)["id"]
        finally:
            store.close()

    def copy(self, message_id, thread, home=None):
        """The inbox copy a delivery puts for a stored chat row."""
        Inbox(home or self.home).put(Item(thread_id=thread, source="chat", body="(copy)",
                                          message_id=message_id))

    def peer_say(self, slug, text):
        self.copy(self.say(slug, slug.capitalize(), text), "peer:%s" % slug)

    def bulk_inbox(self, rows):
        """Done inbox rows (thread, source, body, done_at) in one commit."""
        import sqlite3
        import time
        Inbox(self.home)
        conn = sqlite3.connect(self.home / "data" / "inbox.db")
        now = time.time()
        conn.executemany(
            "INSERT INTO inbox (thread_id, source, body, state, created_at, done_at)"
            " VALUES (?, ?, ?, 'done', ?, ?)",
            [(t, src, b, now, now if d is None else d) for t, src, b, d in rows])
        conn.commit()
        conn.close()

    def turn_row(self, thread, body, *, source="loop", done=True, home=None):
        inbox = Inbox(home or self.home)
        row = inbox.put(Item(thread_id=thread, source=source, body=body))
        if done:
            inbox.claim(limit=10)
            inbox.done(row, "delivered")
        return row

    def search(self, query, audiences=(), top=5):
        hits, _scope = chat_search.search(self.home, query, top=top, audiences=audiences,
                                          root=self.root)
        return hits

    def threads(self, query, audiences=()):
        return [h["thread"] for h in self.search(query, audiences, top=chat_search.TOP_MAX)]

    def bulk(self, chat_user, user, texts):
        """Many rows in one commit (a commit per row is slow on a real disk)."""
        store = ChatStore(self.home / "data" / "chat.db")
        try:
            first = store.conn.execute("SELECT COALESCE(MAX(id), 0) FROM messages").fetchone()[0]
            store.conn.executemany(
                "INSERT INTO messages (chat_user, user, message, timestamp, type)"
                " VALUES (?, ?, ?, '2026-09-18T14:02:00+00:00', 'user')",
                [(chat_user, user, t) for t in texts])
            store.conn.commit()
        finally:
            store.close()
        return list(range(first + 1, first + 1 + len(texts)))


class TestIndex(ChatCase):
    def test_new_messages_are_picked_up_and_deleted_ones_dropped(self):
        self.say("ana", "Ana", "the boiler pressure dropped")
        self.assertEqual(len(self.search("boiler")), 1)
        later = self.say("ana", "Ana", "the boiler was serviced on Tuesday")
        self.assertEqual({h["id"] for h in self.search("boiler")}, {1, later})
        # a pass reads only what changed: nothing new, nothing done
        self.assertEqual(chat_search.sync(self.home),
                         {"chat": 0, "gone": 0, "inbox": 0, "rebuilt": False})
        store = ChatStore(self.home / "data" / "chat.db")
        store.delete_message(later)
        store.archive("ana")
        store.close()
        report = chat_search.sync(self.home)
        self.assertEqual(report["gone"], 1)
        hits = self.search("boiler")
        self.assertEqual([h["id"] for h in hits], [1])
        self.assertTrue(hits[0]["archived"], "an archived row is still found, and marked")

    def test_done_turns_of_other_threads_are_indexed_and_chat_copies_are_not(self):
        self.turn_row("loop:upkeep", "check the descaling schedule")
        self.turn_row("schedule", "descaling reminder", done=False)
        self.turn_row("system", "boot packet mentions descaling", source="boot")
        Inbox(self.home).put(Item(thread_id="operator:Ana", source="chat",
                                  body="descaling copy", message_id=99))
        hits = self.search("descaling")
        self.assertEqual([(h["thread"], h["id"]) for h in hits], [("loop:upkeep", "inbox:1")])

    def test_a_chat_store_whose_counter_went_back_is_indexed_again(self):
        self.say("ana", "Ana", "the kettle is broken")
        self.assertEqual(len(self.search("kettle")), 1)
        for name in ("chat.db", "chat.db-wal", "chat.db-shm"):
            (self.home / "data" / name).unlink(missing_ok=True)
        self.say("ana", "Ana", "the toaster is broken")
        report = chat_search.sync(self.home)
        self.assertTrue(report["rebuilt"])
        self.assertEqual(self.search("kettle"), [])
        self.assertEqual(len(self.search("toaster")), 1)

    def test_the_loops_refresh_syncs_the_chat_index(self):
        from cousin_lib import loops
        self.say("ana", "Ana", "the gate code changed")
        out = loops._refresh_one(self.home)
        self.assertEqual(out["chat"]["chat"], 1)
        self.assertTrue(chat_search.index_path(self.home).exists())
        self.assertIsNone(chat_search.refresh(self.home), "nothing changed since")

    def test_a_home_dismissed_while_it_was_queued_is_not_made_again(self):
        import shutil
        from cousin_lib import loops
        shutil.rmtree(self.home)
        self.assertIsNone(loops._refresh_one(self.home))
        self.assertFalse(self.home.exists())


class TestSearch(ChatCase):
    def test_a_phrase_is_found_with_a_capped_snippet_and_its_metadata(self):
        filler = "lorem ipsum dolor " * 80
        self.say("ana", "Ana", filler + "the spare key is under the blue flowerpot " + filler)
        self.say("ana", "Ana", "the blue door and the key to the shed")
        hits = self.search("spare key under the blue flowerpot")
        self.assertEqual(hits[0]["id"], 1)
        self.assertIn("spare key is under the blue flowerpot", hits[0]["snippet"])
        self.assertLessEqual(len(hits[0]["snippet"]), chat_search.SNIPPET_CHARS + 6)
        self.assertTrue(hits[0]["snippet"].startswith("..."))
        self.assertEqual(hits[0]["thread"], "operator:Ana")
        self.assertEqual(hits[0]["sender"], "Ana")
        self.assertTrue(hits[0]["time"])
        self.assertEqual(set(hits[0]), {"collection", "rank", "id", "thread", "sender", "time",
                                        "snippet", "archived"})

    def test_top_is_capped(self):
        self.bulk("ana", "Ana", ["note %d about the garden" % i for i in range(30)])
        self.assertEqual(len(self.search("garden", top=500)), chat_search.TOP_MAX)

    def test_a_query_with_no_words_finds_nothing(self):
        self.say("ana", "Ana", "anything")
        self.assertEqual(self.search("-- () ''"), [])

    def test_loop_peer_and_system_turns_rank_below_operator_and_person_threads(self):
        opt_in(self.home)
        self.peer_say("kestrel", "the roof gutter needs clearing")
        self.turn_row("loop:upkeep", "the roof gutter needs clearing")
        self.turn_row("system", "the roof gutter needs clearing", source="job")
        self.say("ana", "Ana", "the roof gutter needs clearing")
        self.say("sam", "Sam", "the roof gutter needs clearing")
        threads = self.threads("roof gutter")
        self.assertEqual(set(threads[:2]), {"operator:Ana", "person:sam"})
        # down-ranked, never removed
        self.assertEqual(set(threads[2:]), {"peer:kestrel", "loop:upkeep", "system"})

    def test_memory_search_refuses_the_chat_collection(self):
        from cousin_lib import memory_search
        with self.assertRaises(ValueError):
            memory_search.search("x", home=self.home, collection="chat", root=self.root)


class TestAround(ChatCase):
    def test_around_reads_neighbours_on_the_same_thread_only_and_capped(self):
        ids = self.bulk("ana", "Ana", ["line %d" % i for i in range(30)])
        self.say("sam", "Sam", "not on this thread")
        long = self.say("ana", "Ana", "x" * 5000)
        out = chat_search.around(self.home, ids[15], context=2, root=self.root)
        self.assertEqual(out["thread"], "operator:Ana")
        self.assertEqual([m["id"] for m in out["messages"]], ids[13:18])
        out = chat_search.around(self.home, str(ids[15]), context=99, root=self.root)
        self.assertEqual(len(out["messages"]), 2 * chat_search.AROUND_MAX + 1)
        out = chat_search.around(self.home, long, context=0, root=self.root)
        text = out["messages"][0]["text"]
        self.assertLess(len(text), chat_search.AROUND_MESSAGE_CHARS + 40)
        self.assertIn("more chars", text)

    def test_around_an_inbox_row(self):
        first = self.turn_row("loop:upkeep", "first upkeep pass")
        second = self.turn_row("loop:upkeep", "second upkeep pass")
        self.turn_row("loop:other", "another loop")
        out = chat_search.around(self.home, "inbox:%d" % second, root=self.root)
        self.assertEqual([m["id"] for m in out["messages"]],
                         ["inbox:%d" % first, "inbox:%d" % second])

    def test_no_such_message(self):
        with self.assertRaises(chat_search.NotFound):
            chat_search.around(self.home, 12345, root=self.root)
        with self.assertRaises(chat_search.NotFound):
            chat_search.around(self.home, "nonsense", root=self.root)


class TestPrivacy(ChatCase):
    """A person's thread is never returned in another person's turn."""

    def setUp(self):
        super().setUp()
        self.say("ana", "Ana", "the birthday present is a red bicycle")
        self.say("sam_vimes", "Sam Vimes", "my birthday present idea is a bicycle bell")
        self.say("priya", "Priya", "a bicycle for my birthday please")
        self.peer_say("kestrel", "bicycle parts arrived")
        self.turn_row("loop:upkeep", "oil the bicycle chain")
        self.turn_row("channel:game", "bicycle race lap", source="chat")

    OPERATOR_LEVEL = ((), ("operator:Ana",), ("loop:upkeep",), ("schedule",), ("system",),
                      ("operator:Ana", "system"))

    def test_by_default_an_operator_or_loop_turn_sees_no_person_or_channel_thread(self):
        house = {"operator:Ana", "peer:kestrel", "loop:upkeep"}
        for audiences in self.OPERATOR_LEVEL:
            self.assertEqual(set(self.threads("bicycle", audiences)), house, audiences)
        with self.assertRaises(chat_search.NotFound):
            chat_search.around(self.home, 2, audiences=("operator:Ana",), root=self.root)
        _hits, scope = chat_search.search(self.home, "bicycle", audiences=("operator:Ana",),
                                          root=self.root)
        self.assertIn("operator_sees_persons", scope)

    def test_the_opt_in_lets_an_operator_or_loop_turn_see_every_thread(self):
        opt_in(self.home)
        everything = {"operator:Ana", "person:sam_vimes", "person:priya", "peer:kestrel",
                      "loop:upkeep", "channel:game"}
        for audiences in self.OPERATOR_LEVEL:
            self.assertEqual(set(self.threads("bicycle", audiences)), everything, audiences)
        out = chat_search.around(self.home, 2, audiences=("operator:Ana",), root=self.root)
        self.assertEqual(out["thread"], "person:sam_vimes")
        # a person's turn stays its own thread, opt-in or not
        self.assertEqual(self.threads("bicycle", ("person:Priya",)), ["person:priya"])
        self.assertIsNone(chat_search.scope_line(("operator:Ana",), see_persons=True))

    def test_an_opt_in_that_is_not_a_boolean_is_an_error(self):
        with open(self.home / "cousin.toml", "a") as fh:
            fh.write('\n[chat_search]\noperator_sees_persons = "yes"\n')
        with self.assertRaises(ValueError):
            self.search("bicycle", ("operator:Ana",))

    def test_a_person_turn_sees_its_own_thread_only(self):
        # the live thread spells the name as the sender did; the store keys it
        self.assertEqual(self.threads("bicycle", ("person:Sam Vimes",)), ["person:sam_vimes"])
        self.assertEqual(self.threads("bicycle", ("person:priya",)), ["person:priya"])
        self.assertEqual(self.threads("bicycle", ("person:Mallory",)), [])

    def test_a_turn_with_two_people_live_sees_neither(self):
        self.assertEqual(self.threads("bicycle", ("person:Sam Vimes", "person:Priya")), [])
        self.assertEqual(self.threads("bicycle", ("operator:Ana", "person:Priya")), [])
        opt_in(self.home)
        self.assertEqual(self.threads("bicycle", ("operator:Ana", "person:Priya")),
                         ["person:priya"])

    def test_a_peer_or_meeting_turn_sees_no_person_or_channel_thread(self):
        for audiences in (("peer:kestrel",), ("meeting:7",)):
            self.assertEqual(set(self.threads("bicycle", audiences)),
                             {"operator:Ana", "peer:kestrel", "loop:upkeep"}, audiences)
        self.assertEqual(self.threads("bicycle", ("channel:game",)), ["channel:game"])

    def test_a_thread_id_that_does_not_parse_sees_nothing(self):
        self.assertEqual(self.threads("bicycle", ("gossip:sam",)), [])

    def test_around_another_persons_message_is_refused_as_missing(self):
        with self.assertRaises(chat_search.NotFound) as refused:
            chat_search.around(self.home, 1, audiences=("person:priya",), root=self.root)
        with self.assertRaises(chat_search.NotFound) as missing:
            chat_search.around(self.home, 999, audiences=("person:priya",), root=self.root)
        self.assertEqual(str(refused.exception).replace("1", "N"),
                         str(missing.exception).replace("999", "N"))
        out = chat_search.around(self.home, 3, audiences=("person:Priya",), root=self.root)
        self.assertEqual([m["id"] for m in out["messages"]], [3])

    def test_the_scope_line_says_what_was_searched_and_never_what_was_hidden(self):
        hits, scope = chat_search.search(self.home, "bicycle", audiences=("person:Priya",),
                                         root=self.root)
        text = chat_search.format_hits(hits, scope)
        self.assertIn("scope: person:priya only", text)
        for other in ("Ana", "Sam", "Kestrel", "upkeep", "game"):
            self.assertNotIn(other, text)
        self.assertIsNotNone(chat_search.scope_line(("operator:Ana",)))


class TestReview(ChatCase):
    """The defects an independent review found, one test each."""

    def tool(self, turn, **args):
        os.environ["FRAMEWORK_ROOT"] = str(self.root)
        os.environ["COUSIN_HOME"] = str(self.home)
        ctx = tools.ToolContext(home=self.home, slug="wren", name="Wren", root=self.root,
                                turn=turn, policy=Policy.load(self.home), stream=None)
        ctx.registry = mcp_server.parse_registry(
            mcp_server.shipped_default_registry(self.root), "shipped")
        return tools.call(ctx, "memory", dict({"command": "search", "collection": "chat"},
                                               **args))

    def cli(self, *argv):
        from cousin_lib import memory
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = memory.memory_main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_a_search_between_turns_answers_to_the_last_turn_or_to_nothing(self):
        opt_in(self.home)
        self.say("ana", "Ana", "the alarm code is in the drawer")
        self.say("sam", "Sam", "where is the alarm manual")
        self.say("loop", "x", "irrelevant")
        turn = Turn()
        turn.begin({"id": 1, "thread_id": "person:Sam", "body": "alarm?"})
        turn.end()
        # a background subagent of Sam's turn, after the result
        text, err = self.tool(turn, query="alarm")
        self.assertFalse(err, text)
        self.assertIn("alarm manual", text)
        self.assertNotIn("drawer", text)
        # a runner with no turn yet and nothing claimed: nothing at all
        text, err = self.tool(Turn(), query="alarm")
        self.assertFalse(err, text)
        self.assertNotIn("drawer", text)
        self.assertNotIn("manual", text)
        self.assertIn("scope: nothing", text)

    def test_the_cli_fails_closed_while_a_runner_runs_with_no_turn(self):
        from cousin_lib.runner import main
        self.say("ana", "Ana", "the alarm code is in the drawer")
        os.environ["COUSIN_HOME"] = str(self.home)
        rc, out, _ = self.cli("search", "alarm", "--collection", "chat")
        self.assertEqual(rc, 0)
        self.assertIn("drawer", out, "no runner: the operator's shell")
        with main.hold_lock(self.home):
            rc, out, _ = self.cli("search", "alarm", "--collection", "chat")
        self.assertEqual(rc, 0)
        self.assertNotIn("drawer", out)
        self.assertIn("scope: nothing", out)

    def test_the_cli_refuses_another_cousins_home(self):
        self.say("ana", "Ana", "secret barn", home=self.other)
        os.environ["COUSIN_HOME"] = str(self.home)
        rc, out, err = self.cli("--home", str(self.other), "search", "barn",
                                "--collection", "chat")
        self.assertEqual(rc, 2)
        self.assertNotIn("barn", out)
        self.assertIn("only your own home", err)
        self.assertFalse(chat_search.index_path(self.other).exists())

    def test_no_score_is_printed_and_hidden_messages_change_nothing(self):
        # which of the two comes first rests on how rare each word is: over
        # the visible messages they are equally rare and four pumps win
        self.say("ana", "Ana", "pump pump pump pump")
        self.say("ana", "Ana", "the filter")
        before = self.search("pump filter", ("operator:Ana",))
        self.assertEqual([h["id"] for h in before], [1, 2])
        self.assertNotIn("score", json.dumps(before))
        # forty hidden messages make "pump" common: they must not count
        self.bulk("sam", "Sam", ["pump %d" % i for i in range(40)])
        after = self.search("pump filter", ("operator:Ana",))
        self.assertEqual(after, before)
        text = chat_search.format_hits(after)
        self.assertNotRegex(text, r"\[\d+\.\d+\]")

    def test_reaction_and_hook_notices_are_not_indexed(self):
        self.bulk_inbox([("system", "reaction", "[fw-reaction] msg-id=4 emoji=x user=Priya", None),
                         ("system", "hook", "Priya asked for a price check", None)])
        self.assertEqual(self.search("Priya"), [])

    def test_a_cousin_named_like_a_person_does_not_turn_their_thread_into_a_peers(self):
        self.copy(self.say("sam", "Sam", "my bicycle is blue"), "person:Sam")
        (self.root / "cousins" / "sam").mkdir()
        (self.root / "cousins" / "sam" / "cousin.toml").write_text(
            '[cousin]\nslug = "sam"\nname = "Sam"\n')
        self.assertEqual(self.threads("bicycle", ("person:Sam",)), ["person:sam"])
        self.assertEqual(self.threads("bicycle", ("peer:sam",)), [])

    def test_a_flood_of_loop_rows_does_not_crowd_out_an_operator_message(self):
        filler = " ".join("word%d" % i for i in range(300))
        self.say("ana", "Ana", filler + " the sump pump " + filler)
        self.bulk_inbox([("loop:upkeep", "loop", "pump check %d" % i, None) for i in range(60)])
        # fewer candidates than loop rows: the operator's message is taken
        # in its own weight group, never after the loop rows ran out
        with mock.patch.object(chat_search, "CANDIDATES", 20):
            hits = self.search("pump", top=1)
        self.assertEqual(hits[0]["thread"], "operator:Ana")

    def test_a_body_repeated_on_a_thread_is_one_document_the_newest(self):
        self.bulk_inbox([("loop:upkeep", "loop", "check the pump", None) for _ in range(60)])
        hits = self.search("pump", top=20)
        self.assertEqual([h["id"] for h in hits], ["inbox:60"])

    def test_an_inbox_row_done_before_the_watermark_is_still_taken(self):
        import time
        self.bulk_inbox([("loop:upkeep", "loop", "first pass", None)])
        chat_search.sync(self.home)
        self.bulk_inbox([("loop:upkeep", "loop", "late commit of a gauge reading",
                          time.time() - 60)])
        self.assertEqual(len(self.search("gauge")), 1)

    def test_a_replaced_inbox_is_indexed_again(self):
        self.bulk_inbox([("loop:other", "loop", "an old note", None),
                         ("loop:upkeep", "loop", "the old kettle", None)])
        self.assertEqual(len(self.search("kettle")), 1)
        for name in ("inbox.db", "inbox.db-wal", "inbox.db-shm"):
            (self.home / "data" / name).unlink(missing_ok=True)
        self.bulk_inbox([("loop:upkeep", "loop", "the new toaster", None)])
        self.assertEqual(self.search("kettle"), [])
        self.assertEqual(len(self.search("toaster")), 1)

    def _restore_in_place(self, backup):
        path = self.home / "data" / "chat.db"
        for name in ("chat.db-wal", "chat.db-shm"):
            (self.home / "data" / name).unlink(missing_ok=True)
        with open(path, "r+b") as fh:
            fh.truncate(0)
            fh.write(backup)

    def _backup_then_zebra(self):
        for text in ("one", "two", "three"):
            self.say("ana", "Ana", "note " + text)
        backup = (self.home / "data" / "chat.db").read_bytes()
        self.say("ana", "Ana", "a zebra in the garden")
        self.assertEqual(len(self.search("zebra")), 1)
        return backup

    def test_a_store_restored_in_place_with_its_counter_gone_back(self):
        backup = self._backup_then_zebra()
        self._restore_in_place(backup)
        report = chat_search.sync(self.home)
        self.assertTrue(report["rebuilt"])
        self.assertEqual(self.search("zebra"), [])

    def test_a_store_restored_in_place_then_written_past_the_old_counter(self):
        backup = self._backup_then_zebra()
        self._restore_in_place(backup)
        self.say("ana", "Ana", "a giraffe")
        self.say("ana", "Ana", "an okapi")
        self.assertEqual(self.search("zebra"), [])
        self.assertEqual(len(self.search("giraffe okapi")), 2)

    def test_a_locked_or_broken_index_is_an_error_not_no_hits(self):
        import sqlite3

        class Conn:
            def __init__(self, message):
                self.message = message

            def execute(self, *a):
                raise sqlite3.OperationalError(self.message)

        self.assertEqual(chat_search._run(Conn("fts5: syntax error near x"), "q", ()), [])
        with self.assertRaises(sqlite3.OperationalError):
            chat_search._run(Conn("database is locked"), "q", ())


class TestOwnHomeOnly(ChatCase):
    def test_another_cousins_history_is_never_searched_nor_indexed(self):
        self.say("ana", "Ana", "the wren nest is in the hedge")
        self.say("ana", "Ana", "secret: the kestrel nest is in the barn", home=self.other)
        hits = self.search("nest")
        self.assertEqual([h["id"] for h in hits], [1])
        self.assertNotIn("barn", json.dumps(hits))
        self.assertFalse(chat_search.index_path(self.other).exists())
        # the CLI reads COUSIN_HOME's history and nobody else's
        from cousin_lib import memory
        os.environ["COUSIN_HOME"] = str(self.home)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = memory.memory_main(["search", "barn", "--collection", "chat"])
        self.assertEqual(rc, 0)
        self.assertNotIn("barn", out.getvalue())


class TestTool(ChatCase):
    def ctx(self, turn):
        os.environ["FRAMEWORK_ROOT"] = str(self.root)
        os.environ["COUSIN_HOME"] = str(self.home)
        ctx = tools.ToolContext(home=self.home, slug="wren", name="Wren", root=self.root,
                                turn=turn, policy=Policy.load(self.home), stream=None)
        ctx.registry = mcp_server.parse_registry(
            mcp_server.shipped_default_registry(self.root), "shipped")
        return ctx

    def test_the_memory_tool_searches_chat_as_the_live_turn(self):
        self.say("ana", "Ana", "the alarm code is in the drawer")
        self.say("sam", "Sam", "where is the alarm manual")
        turn = Turn()
        turn.begin({"id": 1, "thread_id": "person:Sam", "body": "alarm?"})
        text, err = tools.call(self.ctx(turn), "memory", {
            "command": "search", "collection": "chat", "query": "alarm"})
        self.assertFalse(err, text)
        self.assertIn("alarm manual", text)
        self.assertNotIn("drawer", text)
        text, err = tools.call(self.ctx(turn), "memory", {
            "command": "search", "collection": "chat", "around": "1"})
        self.assertTrue(err)
        self.assertNotIn("drawer", text)
        turn.end()
        turn.begin({"id": 2, "thread_id": "operator:Ana", "body": "alarm?"})
        text, err = tools.call(self.ctx(turn), "memory", {
            "command": "search", "collection": "chat", "around": "1", "json": True})
        self.assertFalse(err, text)
        self.assertEqual(json.loads(text)["messages"][0]["text"],
                         "the alarm code is in the drawer")

    def test_with_no_live_turn_the_claimed_inbox_rows_are_the_turn(self):
        self.say("ana", "Ana", "the alarm code is in the drawer")
        self.turn_row("person:Sam", "hello", source="chat", done=False)
        Inbox(self.home).claim(limit=1)
        text, err = tools.call(self.ctx(Turn()), "memory", {
            "command": "search", "collection": "chat", "query": "alarm"})
        self.assertFalse(err, text)
        self.assertNotIn("drawer", text)
        # the CLI, which the tmux lane's stdio tools run, reads the same rows
        from cousin_lib import memory
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = memory.memory_main(["search", "alarm", "--collection", "chat"])
        self.assertEqual(rc, 0)
        self.assertNotIn("drawer", out.getvalue())
        self.assertIn("scope: person:sam only", out.getvalue())

    def test_the_cli_thread_flag_only_narrows(self):
        from cousin_lib import memory
        self.say("ana", "Ana", "the alarm code is in the drawer")
        os.environ["COUSIN_HOME"] = str(self.home)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = memory.memory_main(["search", "alarm", "--collection", "chat",
                                     "--thread", "person:Sam"])
        self.assertEqual(rc, 0)
        self.assertNotIn("drawer", out.getvalue())

    def test_the_cli_thread_flag_never_opens_a_thread_the_view_hides(self):
        # from the operator's shell (no runner) a person's thread is hidden
        # by default: naming it with --thread must not open it
        from cousin_lib import memory
        self.say("ana", "Ana", "the alarm code is in the drawer")
        self.say("sam", "Sam", "where is the alarm manual")
        os.environ["COUSIN_HOME"] = str(self.home)

        def run():
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = memory.memory_main(["search", "alarm", "--collection", "chat",
                                         "--thread", "person:Sam"])
            self.assertEqual(rc, 0)
            return out.getvalue()
        text = run()
        self.assertNotIn("manual", text)
        self.assertNotIn("drawer", text)
        # with the opt-in the view holds Sam's thread, and --thread keeps
        # only it
        opt_in(self.home)
        text = run()
        self.assertIn("manual", text)
        self.assertNotIn("drawer", text)

    def test_the_tool_definition_names_chat_and_is_the_same_every_time(self):
        registry = self.ctx(Turn()).registry
        first = json.dumps(tools.tool_definitions(registry), sort_keys=True)
        memory_tool = next(d for d in tools.tool_definitions(registry) if d["name"] == "memory")
        self.assertIn("chat", memory_tool["inputSchema"]["properties"]["collection"]["enum"])
        self.assertIn("around", memory_tool["inputSchema"]["properties"])
        # a search (which syncs an index) changes nothing in the definition
        self.say("ana", "Ana", "anything")
        tools.call(self.ctx(Turn()), "memory", {"command": "search", "collection": "chat",
                                                 "query": "anything"})
        self.assertEqual(json.dumps(tools.tool_definitions(registry), sort_keys=True), first)

    def test_the_stdio_argv_carries_around(self):
        registry = self.ctx(Turn()).registry
        tool = registry["tools"]["memory"]
        argv = mcp_server.build_call(tool, "search", {"collection": "chat", "around": "57"},
                                     resolve=lambda name: name)[0]
        self.assertIn("--around=57", argv)
        self.assertIn("--collection=chat", argv)


if __name__ == "__main__":
    unittest.main()
