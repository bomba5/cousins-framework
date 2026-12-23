"""The embedded runner under the contract suite, its model in an app: the
shipped client over HTTP, a scripted brain. The reply gates are off here (the
suite's turns answer nobody); tests/runner/test_embedded.py has them."""
import unittest

from cousin_lib.runner.embedded import EmbeddedRunner
from tests._hermetic import HermeticCase
from tests.runner._app import App, ScriptedBrain
from tests.runner.contract.suite import RunnerContract


class TestEmbeddedRunnerContract(RunnerContract, HermeticCase):
    def make_runner(self, home, *, slow=False, fail_first=False):
        toml = home / "cousin.toml"
        toml.write_text(toml.read_text().replace('"sdk"', '"embedded"')
                        + "reply_gate = false\npeer_gate = false\n")
        runner = EmbeddedRunner(home, recorder=lambda payload: None)
        begin = runner.start

        def start():
            begin()
            App(self, runner._door.url, runner._door.token,
                ScriptedBrain(slow=slow, fail_first=fail_first)).wait_connected()
        runner.start = start
        return runner


if __name__ == "__main__":
    unittest.main()
