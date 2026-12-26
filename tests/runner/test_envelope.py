"""The envelope: header, verbatim body, context marked as not the sender's."""
import base64
import pathlib
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

from cousin_lib.delivery import Item
from cousin_lib.runner import envelope
from tests._hermetic import HermeticCase

NOW = datetime(2026, 9, 23, 8, 0, tzinfo=timezone.utc)


class TestRender(HermeticCase):
    def test_header_names_thread_source_sender_and_time(self):
        text = envelope.render(Item("operator:priya", "chat", "hi", sender="Priya"), now=NOW)
        self.assertTrue(text.startswith("[operator:priya] chat from Priya at 2026-09-23 08:00 UTC"), text)

    def test_a_multi_line_body_survives_intact(self):
        body = "line one\n\n    indented\nline three"
        text = envelope.render(Item("peer:testa", "chat", body, sender="Testa"), now=NOW)
        self.assertIn("\n\n" + body, text)

    def test_a_quote_is_the_line_under_the_header(self):
        quote = '[in reply to #4 from Wren at 2026-09-23 07:58 UTC: "which name?"]'
        text = envelope.render(Item("operator:priya", "chat", "that one", sender="Priya",
                                    quote=quote), now=NOW)
        self.assertEqual(text, "[operator:priya] chat from Priya at 2026-09-23 08:00 UTC\n"
                               + quote + "\n\nthat one")
        self.assertTrue(envelope.is_envelope(text))

    def test_context_is_marked_and_never_inside_the_body_block(self):
        item = Item("operator:priya", "chat", "the body", sender="Priya",
                    context="[fw-recall] maybe relevant: notes/x.md")
        text = envelope.render(item, now=NOW)
        head, sep, tail = text.partition("--- context (not the sender's words) ---")
        self.assertTrue(sep)
        self.assertIn("the body", head)
        self.assertNotIn("fw-recall", head)
        self.assertIn("notes/x.md", tail)

    def test_no_context_means_no_context_block(self):
        text = envelope.render(Item("schedule", "schedule", "tick"), now=NOW)
        self.assertNotIn("context", text)

    def test_unknown_sender_is_named_as_such(self):
        text = envelope.render(Item("schedule", "schedule", "tick"), now=NOW)
        self.assertIn("from unknown at", text)


class TestQuoteOnEveryLane(HermeticCase):
    """Each runner kind builds its own item from the claimed row."""
    QUOTE = '[in reply to #4 from Wren at 2026-09-23 07:58 UTC: "which name?"]'

    def test_the_quote_reaches_the_model(self):
        from cousin_lib.runner import embedded, opencode, sdk, tmux_runner
        from cousin_lib.runner.inbox import Inbox
        inbox = Inbox(pathlib.Path(self.tmp_home()))
        inbox.put(Item("operator:priya", "chat", "that one", sender="Priya", quote=self.QUOTE))
        [row] = inbox.claim()
        fake = SimpleNamespace(_given=set(), _cut_prefix=None)
        texts = {
            "sdk": envelope.render(sdk.SdkRunner._row_item(fake, row)),
            "opencode": envelope.render(opencode.OpencodeRunner._row_item(fake, row)),
            "embedded": embedded.EmbeddedRunner._content(fake, row)[0]["text"],
            "tmux": tmux_runner.TmuxRunner._render(fake, row, "ab12")[1],
        }
        for lane, text in texts.items():
            self.assertIn(self.QUOTE + "\n\nthat one", text, lane)

    def tmp_home(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return tmp.name


class TestWaited(HermeticCase):
    PUT = datetime(2026, 11, 24, 19, 0, tzinfo=timezone.utc).timestamp()

    def row(self, waited):
        return {"created_at": self.PUT, "claimed_at": self.PUT + waited}

    def test_a_row_that_waited_says_since_when(self):
        self.assertEqual(envelope.waited_note(self.row(7 * 3600 + 185)),
                         "[runner] this waited 7 h 3 min in the inbox: it came in at"
                         " 2026-11-24 19:00 UTC, so what it says may be out of date.")

    def test_a_row_taken_soon_or_without_its_times_says_nothing(self):
        for row in (self.row(envelope.WAITED_S - 1), {}, {"created_at": 1.0, "claimed_at": None}):
            self.assertEqual(envelope.waited_note(row), "")

    def test_the_span_is_said_in_its_own_unit(self):
        for seconds, said in ((600, "10 min"), (3600, "1 h 0 min"), (3 * 86400, "3 days")):
            self.assertIn("waited %s in" % said, envelope.waited_note(self.row(seconds)))

    def test_the_note_is_under_the_body_and_outside_the_context(self):
        item = Item("operator:priya", "chat", "the body", sender="Priya", note="[runner] n")
        self.assertTrue(envelope.render(item, now=NOW).endswith("\n\nthe body\n\n[runner] n"))
        text = envelope.render(replace(item, context="[fw-recall] x"), now=NOW)
        head, mark, tail = text.partition(envelope.CONTEXT_MARK)
        self.assertTrue(mark)
        self.assertIn("the body\n\n[runner] n", head)
        self.assertEqual(tail.strip(), "[fw-recall] x")

    def test_the_cost_caps_line_comes_first(self):
        row = dict(self.row(7200), note="[runner] cap")
        self.assertEqual(envelope.row_note(row), "[runner] cap\n" + envelope.waited_note(row))
        self.assertEqual(envelope.row_note(dict(self.row(1), note="[runner] cap")), "[runner] cap")
        self.assertEqual(envelope.row_note(self.row(1)), "")

    def test_every_lane_carries_it(self):
        from cousin_lib.runner.opencode import OpencodeRunner
        from cousin_lib.runner.tmux_runner import TmuxRunner
        row = dict(self.row(7200), id=1, thread_id="peer:toki", source="chat", sender="Toki",
                   body="hi", attachments=[], message_id=None, context="[fw-recall] x")
        note = envelope.waited_note(row)
        item = OpencodeRunner._row_item(None, row)
        self.assertEqual((item.note, item.context), (note, "[fw-recall] x"))
        _first, body = TmuxRunner._render(SimpleNamespace(_cut_prefix=None), row, "n1")
        self.assertEqual(body, "hi\n\n%s\n\n%s\n[fw-recall] x" % (note, envelope.CONTEXT_MARK))


class TestRenderMessage(HermeticCase):
    def test_an_image_attachment_is_an_image_block_not_a_path(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        png = pathlib.Path(tmp.name) / "shot.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        item = Item("operator:priya", "chat", "look", sender="Priya", attachments=(str(png),))
        msg = envelope.render_message(item, now=NOW)
        self.assertEqual(msg["type"], "user")
        blocks = msg["message"]["content"]
        kinds = [b["type"] for b in blocks]
        self.assertEqual(kinds, ["text", "image"])
        img = blocks[1]["source"]
        self.assertEqual(img["media_type"], "image/png")
        self.assertEqual(base64.b64decode(img["data"]), b"\x89PNG\r\n\x1a\nfake")
        self.assertNotIn(str(png), blocks[0]["text"])

    def test_a_non_image_attachment_is_named_in_text(self):
        item = Item("operator:priya", "chat", "see", attachments=("/tmp/report.pdf",))
        msg = envelope.render_message(item, now=NOW)
        blocks = msg["message"]["content"]
        self.assertEqual([b["type"] for b in blocks], ["text", "text"])
        self.assertIn("report.pdf", blocks[1]["text"])

    def test_an_image_suffix_without_a_file_is_an_attachment_not_an_image(self):
        item = Item("operator:priya", "chat", "see", attachments=("/tmp/missing.png",))
        text = envelope.render(item, now=NOW)
        self.assertIn("[attachment: missing.png]", text)
        self.assertNotIn("[image:", text)
        msg = envelope.render_message(item, now=NOW)
        blocks = msg["message"]["content"]
        self.assertEqual([b["type"] for b in blocks], ["text", "text"])
        self.assertIn("missing.png", blocks[1]["text"])


class TestOversizedImage(HermeticCase):
    """An image too large to inline is handed over by path, never base64."""

    def _big(self, size):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        jpg = pathlib.Path(tmp.name) / "phone.jpg"
        jpg.write_bytes(b"\xff\xd8\xff" + b"\0" * (size - 3))
        return jpg

    def test_an_image_over_the_limit_is_a_read_marker_with_its_full_path(self):
        jpg = self._big(envelope.INLINE_IMAGE_MAX_BYTES + 1)
        item = Item("operator:priya", "chat", "look", sender="Priya", attachments=(str(jpg),))
        blocks = envelope.render_message(item, now=NOW)["message"]["content"]
        self.assertEqual([b["type"] for b in blocks], ["text", "text"])
        self.assertIn("Read %s" % jpg, blocks[1]["text"])
        self.assertNotIn("data", str(blocks[1]))

    def test_an_image_at_the_limit_is_still_inlined(self):
        jpg = self._big(envelope.INLINE_IMAGE_MAX_BYTES)
        item = Item("operator:priya", "chat", "look", sender="Priya", attachments=(str(jpg),))
        blocks = envelope.render_message(item, now=NOW)["message"]["content"]
        self.assertEqual([b["type"] for b in blocks], ["text", "image"])

    def test_the_limit_keeps_the_encoded_image_under_the_api_cap(self):
        # base64 grows a payload by 4/3; the API refuses an image over 5 MB.
        self.assertLessEqual(envelope.INLINE_IMAGE_MAX_BYTES * 4 / 3, 5 * 1024 * 1024)

    def test_the_text_render_names_it_as_an_image_to_read(self):
        jpg = self._big(envelope.INLINE_IMAGE_MAX_BYTES + 1)
        item = Item("operator:priya", "chat", "look", sender="Priya", attachments=(str(jpg),))
        self.assertIn("Read %s" % jpg, envelope.render(item, now=NOW))


if __name__ == "__main__":
    unittest.main()
