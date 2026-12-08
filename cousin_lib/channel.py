"""cousin-channel: a tool's live line into the cousin it serves.

A tool that talks with someone on the cousin's behalf (a game, a
companion's page, a device) can open a channel: each line it posts is a
`channel:<name>` chat row in the cousin's own inbox, and the runner folds
it into the turn already running, as it folds an operator's or a peer's
message. Without it such a tool could only leave a trigger file for the
loop daemon, whose tick (30 s) is far slower than a conversation.

The cousin answers a channel with the tool that opened it, never with
`reply` or `send`: the line says how. The poster is a process of the
cousin's own (an MCP server it runs, a script of its home): the home comes
from --home or COUSIN_HOME, and nothing crosses to another cousin.

    cousin-channel post <name> -          (the line on stdin: the way for a tool)
    cousin-channel post <name> -- <text>  (the line as an argument)

Pass the line on stdin. As an argument it shows in the process list, and a
line that starts with "-" is read as an option unless "--" comes before it
("-hi" is taken for -h, --help).
"""
import argparse
import os
import re
import sys
from pathlib import Path

from cousin_lib import delivery

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
MAX_BODY = 20000


def post(home, name, text):
    """Post one line on channel `name` of the cousin at `home`. Returns the
    delivery outcome (queued or failed; delivered is never waited for)."""
    if not NAME.match(name or ""):
        raise ValueError("a channel name is 1-32 of a-z, 0-9 and -, starting with a letter or digit")
    body = (text or "").strip()
    if not body:
        raise ValueError("an empty line is not posted")
    if len(body) > MAX_BODY:
        raise ValueError("a line is at most %d characters" % MAX_BODY)
    item = delivery.Item(thread_id=delivery.thread_id("channel", name), source="chat",
                         body=body, sender=name)
    return delivery.deliver(Path(home), item, wait=False)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="cousin-channel", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("post", help="post a line on a channel into the cousin's running turn")
    p.add_argument("name", help="the channel: the tool's own name, e.g. novel")
    p.add_argument("text", help='the line; "-" reads it from stdin (the way for a tool: a line can start with "-",'
                                ' and stdin keeps it out of the process list); else put "--" before it')
    p.add_argument("--home", help="the cousin's home (default: COUSIN_HOME)")
    args = parser.parse_args(argv)
    home = args.home or os.environ.get("COUSIN_HOME")
    if not home or not Path(home, "cousin.toml").is_file():
        print("cousin-channel: no cousin home (--home or COUSIN_HOME)", file=sys.stderr)
        return 2
    text = sys.stdin.read() if args.text == "-" else args.text
    try:
        outcome = post(home, args.name, text)
    except (ValueError, delivery.DeliveryError) as err:
        print("cousin-channel: %s" % err, file=sys.stderr)
        return 2
    print(outcome)
    return 0 if delivery.accepted(outcome, Path(home)) else 1


if __name__ == "__main__":
    sys.exit(main())
