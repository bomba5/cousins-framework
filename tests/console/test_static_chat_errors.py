"""The composer's error line outlives the chat's next poll.

The failure it holds off: the poll runs every 3.5 s and cleared the one error
line there was, so a refused send, a picture too large or a missing
microphone could be gone before it was read.
"""
import json
import pathlib
import re
import shutil
import subprocess
import unittest

_CHAT = pathlib.Path(__file__).resolve().parents[2] / "cousin_lib" \
    / "console_static" / "chat.jsx"

# The pane's state as the poll and the box see it, and a server whose answer
# the test sets.
_PROBE = """
const out = []; let error = null, pollError = null, answer;
const setError = e => { error = e; }, setPollError = e => { pollError = e; };
const shown = () => { SHOWN return shownError; };
const fetch = async () => answer();
const good = () => ({ok: true, json: async () => ({messages: [], rev: 1})});
const c = {slug: "wren"}, chatUser = "priya", search = "", searchActive = false;
let cancelled = false, fresh = true, rev = null, showArchived = false;
const setMessages = () => {}, setTotalCount = () => {}, setLoaded = () => {};
const setReading = () => {};
const MAX_CHAT_IMAGES = 2, attachments = [], picked = [];
const addAttachment = (f, name) => { picked.push(name); };
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class ComposerErrors(unittest.TestCase):

    def _run(self, steps):
        src = _CHAT.read_text(encoding="utf-8")
        def cut(start, end):
            at = src.index(start)
            return src[at:src.index(end, at) + len(end)]
        code = _PROBE.replace("SHOWN", cut("const shownError =", ";\n")) \
            + "const setDraft = () => {}, type = " \
            + re.search(r"onChange=\{(e => \{ setDraft\(.*\})\}\n", src).group(1) + ";\n" \
            + cut("async function pull() {", "\n    }\n") \
            + cut("const acceptImageFile = (", "\n  };\n") \
            + cut("const acceptImageFiles = (", "\n  };\n") \
            + "(async () => {" + steps \
            + "process.stdout.write(JSON.stringify(out)); })();"
        got = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(got.returncode, 0, got.stderr)
        return json.loads(got.stdout)

    def test_a_poll_leaves_the_composers_error(self):
        self.assertEqual(self._run("""
            answer = good; setError("message too long");
            await pull(); out.push(shown());
        """), ["message too long"])

    def test_a_polls_own_error_goes_with_the_next_good_one(self):
        self.assertEqual(self._run("""
            answer = () => ({ok: false, status: 502}); await pull(); out.push(shown());
            answer = good; await pull(); out.push(shown());
        """), ["HTTP 502", None])

    def test_a_failing_poll_shows_beside_the_composers_error(self):
        # or an old error in the box hides that the chat stopped refreshing
        self.assertEqual(self._run("""
            setError("message too long");
            answer = () => ({ok: false, status: 502}); await pull(); out.push(shown());
            answer = good; await pull(); out.push(shown());
        """), ["message too long · refresh failed: HTTP 502", "message too long"])

    def test_an_emptied_box_clears_the_error_and_typing_does_not(self):
        self.assertEqual(self._run("""
            setError("message too long");
            type({target: {value: "shorter"}}); out.push(shown());
            type({target: {value: ""}}); out.push(shown());
        """), ["message too long", None])

    def test_the_next_pick_clears_the_last_ones_error(self):
        self.assertEqual(self._run("""
            const png = {type: "image/png", size: 10, name: "a.png"};
            acceptImageFiles([{type: "text/plain", size: 10}]); out.push(shown());
            acceptImageFiles([]); out.push(shown());         // a pick called off
            acceptImageFiles([png]); out.push(shown(), picked.length);
            acceptImageFiles([png, png, png]); out.push(shown());
        """), ["only image files supported here", "only image files supported here",
               None, 1, "at most 2 pictures in one message"])


if __name__ == "__main__":
    unittest.main()
