"""An inbox another writer holds, as a runner's own closes and put-backs
meet it: held, they raise what sqlite raises; every other write goes through."""
import sqlite3
from unittest import mock

from cousin_lib.runner.inbox import Inbox


def hold(case, write):
    """Hold `write` ("done" or "requeue") of every RunnerInbox (the only
    caller that names its wait). Returns a call that frees it."""
    real, held = getattr(Inbox, write), [True]

    def call(self, *a, wait_s=None, **kw):
        if held and wait_s is not None:
            raise sqlite3.OperationalError("database is locked")
        return real(self, *a, wait_s=wait_s, **kw)
    patch = mock.patch.object(Inbox, write, call)
    patch.start()
    case.addCleanup(patch.stop)
    return held.clear
