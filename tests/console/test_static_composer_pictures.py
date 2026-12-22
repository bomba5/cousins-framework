"""A picture still being read when send is pressed goes with the message.

The failure it holds off: a pick is read by a FileReader, which on a phone
takes seconds. send() took the pictures read so far and then emptied the
strip, so one that finished meanwhile was gone from the message and from the
composer, without a word. One that could not be read never showed at all.
"""
import json
import pathlib
import shutil
import subprocess
import unittest

_CHAT = pathlib.Path(__file__).resolve().parents[2] / "cousin_lib" \
    / "console_static" / "chat.jsx"

# One component's state and a reader that answers when the test says so.
_PROBE = """
let slot; const readers = [];
const React = { useState: v => { if (slot === undefined) slot = v;
                                 return [slot, f => { slot = f(slot); }]; } };
class FileReader {
  readAsDataURL(f) { this.f = f; readers.push(this); }
  abort() { if (this.over) return; this.over = true; this.onabort(); }
  finish() { this.over = true; this.result = "data:" + this.f; this.onload(); }
  fail() { this.over = true; this.onerror(); }
}
const tick = () => new Promise(r => setImmediate(r));
const names = () => slot.map(p => p.name + (p.dataUrl ? "" : p.failed ? " failed" : " loading"));
"""


class PicturesStillLoading(unittest.TestCase):

    def setUp(self):
        self.src = _CHAT.read_text(encoding="utf-8")

    def _run(self, steps):
        start = self.src.index("const MAX_CHAT_IMAGES")
        end = self.src.index("\n}\n", self.src.index("async function picturesRead(")) + 3
        code = _PROBE + self.src[start:end] + "(async () => { const out = [];" + steps \
            + "process.stdout.write(JSON.stringify(out)); })();"
        got = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(got.returncode, 0, got.stderr)
        return json.loads(got.stdout)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_send_waits_for_every_picture_and_keeps_the_picked_order(self):
        self.assertEqual(self._run("""
            const box = usePictures(); box.add("A", "a"); box.add("B", "b");
            out.push(names());                       // both have their place at once
            const picked = slot; let sent = "waiting";
            picturesRead(picked).then(u => { sent = u; });
            readers[1].finish(); await tick(); out.push(sent, names());
            box.add("C", "c");                       // dropped on the box while send waits
            readers[0].finish(); await tick(); out.push(sent);
            box.clear(picked); out.push(names());
        """), [["a loading", "b loading"], "waiting", ["a loading", "b"],
               ["data:A", "data:B"], ["c loading"]])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_one_that_cannot_be_read_stays_marked_and_stops_the_send(self):
        self.assertEqual(self._run("""
            const box = usePictures(); box.add("A", "a"); box.add("B", "b");
            readers[0].finish(); readers[1].fail(); await tick();
            out.push(names(), await picturesRead(slot));
            box.remove(slot[1]); out.push(names(), await picturesRead(slot));
        """), [["a", "b failed"], None, ["a"], ["data:A"]])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_taking_out_a_picture_that_never_loads_lets_the_send_go_on(self):
        self.assertEqual(self._run("""
            const box = usePictures(); box.add("A", "a"); box.add("B", "b");
            readers[0].finish();
            const picked = slot; let sent = "waiting";
            picturesRead(picked).then(u => { sent = u; });
            await tick(); out.push(sent);
            box.remove(picked[1]); await tick(); out.push(sent, names());
        """), ["waiting", ["data:A"], ["a"]])

    def _send(self, steps):
        """send() itself, with a picture, a recording and a reply in the box."""
        send = self.src[self.src.index("const send = async (typed)"):]
        return self._run("""
            const c = {slug: "wren"}, chatUser = "priya", draft = "hi", recording = null, sending = false;
            const box = usePictures(); box.add("A", "a");
            const attachments = slot, clearAttachments = box.clear, replyingTo = {id: 1};
            let heard, reply = replyingTo; const voice = {done: new Promise(r => { heard = r; })};
            const setReplyingTo = f => { reply = typeof f === "function" ? f(reply) : f; };
            const postChatMessage = async b => { out.push(b); return {ok: true}; };
            let error = null; const setError = e => { error = e; if (e) out.push(e); };
            const setSending = () => {}, setDraft = () => {}, discardVoice = () => {};
            const atBottomRef = {}, textareaRef = {};
        """ + send[:send.index("\n  };\n") + 6] + steps)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_send_waits_for_the_recording_and_the_picture(self):
        self.assertEqual(self._send("""
            const over = send(); await tick(); out.push("waiting");
            heard("data:V"); await tick(); out.push("waiting");
            readers[0].finish(); await over; out.push(names(), reply);
        """), ["waiting", "waiting",
               {"cousin": "wren", "user": "priya", "message": "hi", "audio": "data:V",
                "image": "data:A", "reply_to": {"id": 1}}, [], None])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_what_changes_in_the_box_during_the_wait_is_kept(self):
        # the picture is taken out while the recording is still read, and
        # another message is picked to reply to
        self.assertEqual(self._send("""
            readers[0].finish(); const over = send(); await tick();
            box.remove(attachments[0]); setReplyingTo({id: 2});
            heard("data:V"); await over; out.push(reply);
        """), [{"cousin": "wren", "user": "priya", "message": "hi", "audio": "data:V",
                "reply_to": {"id": 1}}, {"id": 2}])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_a_recording_that_cannot_be_read_stops_the_send(self):
        self.assertEqual(self._send("""
            readers[0].finish(); heard(null); await send(); out.push(names(), reply);
        """), ["could not read the voice message", ["a"], {"id": 1}])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_a_send_clears_the_last_error_and_keeps_one_that_comes_meanwhile(self):
        got = self._send("""
            readers[0].finish(); setError("refused before"); const over = send();
            out.push(error); setError("not a picture");       // a file dropped meanwhile
            heard("data:V"); await over; out.push(error);
        """)
        self.assertEqual([x for x in got if not isinstance(x, dict)],
                         ["refused before", None, "not a picture", "not a picture"])


if __name__ == "__main__":
    unittest.main()
