"""Where a console user's own settings live: one JSON file per user,
<root>/data/console-prefs/<user>.json (docs/reference/console-api.md,
"Preferences"). The console writes them (console/routes_prefs.py); this
half has no console in it, so the Telegram bridge can read them too.

With no users file (open mode) everyone shares one file, OPEN_USER's."""
import json
import re
from pathlib import Path

OPEN_USER = "_open"
_SAFE_USER = re.compile(r"^[A-Za-z0-9_.@-]{1,64}$")


def path(root, user):
    """The file of `user`, or ValueError for a name that cannot name one."""
    name = user or OPEN_USER
    if not _SAFE_USER.match(name) or name.startswith("."):
        raise ValueError("user name cannot name a preferences file")
    return Path(root) / "data" / "console-prefs" / ("%s.json" % name)


def read_file(file):
    """The preferences in `file`, {} when it is missing or unreadable."""
    try:
        data = json.loads(file.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def read(root, user):
    """This user's preferences, {} before the first save."""
    return read_file(path(root, user))
