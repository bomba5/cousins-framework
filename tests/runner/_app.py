"""An app for the embedded runner's tests: the shipped client
(templates/embed/cousin_embed.py) with a scripted model. Invented cast only."""
import importlib.util
import pathlib
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "cousin_embed", ROOT / "templates" / "embed" / "cousin_embed.py")
client = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(client)


class ScriptedBrain(client.Brain):
    """Answers each turn with one tool of its own and one text. `slow` holds
    the first turn 3 s; `fail_first` raises in it; `script(turn, content)`,
    when given, runs in every turn and its dict is the result."""

    loads_s = 0.0        # how long the model takes to come back to a session

    def __init__(self, *, slow=False, fail_first=False, script=None):
        self.slow, self.fail_first, self.script = slow, fail_first, script
        self.stopped = threading.Event()
        self.started, self.asked, self.count, self.closed = [], [], 0, False

    def start(self, boot, session=None):
        self.started.append((session, boot["system"]))
        if session:
            time.sleep(self.loads_s)
        self.session = session or "model-%d" % len(self.started)

    def ask(self, content, turn):
        self.count += 1
        self.asked.append("\n".join(b.get("text") or "" for b in content))
        self.stopped.clear()
        turn.event("tool", id="own-%d" % self.count, name="lamp", input={"on": True})
        if self.count == 1 and self.fail_first:
            raise RuntimeError("scripted failure")
        until = time.monotonic() + (3.0 if self.slow and self.count == 1 else 0.0)
        while time.monotonic() < until and not self.stopped.wait(0.05):
            for message in turn.messages():
                self.asked.append("\n".join(b.get("text") or "" for b in message))
        turn.event("tool_result", id="own-%d" % self.count, text="on")
        out = self.script(turn, self.asked[-1]) if self.script else None
        turn.text("done")
        return out or {"usage": {"input_tokens": 10, "output_tokens": 2}, "turns": 1}

    def interrupt(self):
        self.stopped.set()

    def close(self):
        self.closed = True


class App:
    """The client running in a thread against `url`, stopped with the test."""

    def __init__(self, case, url, token, brain, *, name="greenhouse", state=None, **kw):
        self.brain, self.stop, self.failed, self.log = brain, threading.Event(), None, []
        self.cousin = client.Cousin(url, token, name, state=state, log=self.log.append, **kw)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        case.addCleanup(self.close)

    def wait_connected(self, timeout=20):
        until = time.monotonic() + timeout
        while not self.cousin.connected and not self.failed and time.monotonic() < until:
            time.sleep(0.02)
        return self

    def _run(self):
        try:
            self.cousin.run(self.brain, self.stop)
        except client.Refused as err:
            self.failed = err

    def close(self):
        self.stop.set()
        self.thread.join(20)
