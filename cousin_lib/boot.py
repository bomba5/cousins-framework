"""The boot packet's layers and budget engine.

What a fresh session boots from is the runner's system prompt and its
state digest (runner/prompt.py); the digest reads its layers through
the readers here and fits them with fit(), within a hard total budget.
The generation counter and its start record live here too. Three rules
shape this module, each earned against a real incident in an earlier
version:

- The TOTAL ceiling governs. Per-layer maxima exist, but their sum is
  allowed to exceed the ceiling and the composed packet still may not:
  enforcing only per-layer caps let a multi-bloated home blow well
  past the documented budget.
- A truncation marker counts INSIDE the budget it truncates to. A
  marker appended beyond the slice leaves the section longer than its
  budget, and the packet over its total.
- A cut takes what is needed, from where it hurts least. A layer over
  the total gives what the total is over by, not all it has above its
  minimum, and inside a layer the blocks share the room: first come,
  first served showed a new session two memory views and four empty
  headings, and a long list of open loops without the handoff's position.
- Degraded detection is per-layer explicit logic, never a substring
  scan over section text: the scan flagged healthy cousins every
  morning on legitimate fallback strings.
- The law is a HARD layer: fit() never cuts it, at any maximum and at
  any total. A number for it would be wrong the day someone adds a
  rule, and a truncated law is a cousin that boots having never read the
  rules that bind it - including the two that keep one cousin's memory
  out of another's. The per-layer cap used to cut it silently: the cap
  was applied by the loop that runs before the overflow loop, so the
  one layer TRUNCATE_ORDER excludes was still cut by the layer above it.
"""
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

from cousin_lib import distill, memory, status_sections
from cousin_lib.config import FrameworkConfig

CHARS_PER_TOKEN = 4
TOTAL_MAX_CHARS = 9000 * CHARS_PER_TOKEN

LAYER_BUDGETS = {
    # The law is in here for the record only: HARD_LAYERS takes it out of
    # both cut passes below, so its floor is never used and its maximum
    # is never applied. See HARD_LAYERS and the module docstring.
    "law": (500 * CHARS_PER_TOKEN, 800 * CHARS_PER_TOKEN),
    # Operator rules every cousin follows, in full, then a one-line
    # index of the rest of the shared tier.
    "shared": (400 * CHARS_PER_TOKEN, 2000 * CHARS_PER_TOKEN),
    "self_portrait": (800 * CHARS_PER_TOKEN, 1500 * CHARS_PER_TOKEN),
    # Whole entries, newest first (the runner's calibration packer): the
    # floor is the old ceiling, so an overflow pass keeps what it used to.
    "calibration": (800 * CHARS_PER_TOKEN, 2000 * CHARS_PER_TOKEN),
    # The open loops and the whole handoff: what the next session goes on from.
    "active_state": (1000 * CHARS_PER_TOKEN, 3000 * CHARS_PER_TOKEN),
    "trace_summary": (500 * CHARS_PER_TOKEN, 1500 * CHARS_PER_TOKEN),
    "memories": (1000 * CHARS_PER_TOKEN, 4000 * CHARS_PER_TOKEN),
}

# Layers fit() may never cut, per-layer or by overflow. A law trimmed to
# fit is a cousin that never read rules 9-14: the total ceiling is not
# met by amputating the one layer whose content is the framework's own.
HARD_LAYERS = ("law",)

# Overflow victims first to last; law is never truncated.
TRUNCATE_ORDER = [
    "memories", "trace_summary", "calibration",
    "active_state", "shared", "self_portrait",
]


def _read(path):
    try:
        return Path(path).read_text()
    except (FileNotFoundError, OSError):
        return ""


def _truncate(text, max_chars, label):
    """Truncate to max_chars INCLUDING the overflow marker."""
    if len(text) <= max_chars:
        return text
    marker = "\n\n... (truncated, %s, budget hit)" % label
    if max_chars <= len(marker):
        return marker[:max_chars]
    return text[:max_chars - len(marker)] + marker


# A layer that gives way by whole entries closes each block it shortened
# with this line: how many entries it left out and where they are, so the
# next session knows what it did not see and how to read it.
MORE = "- ... %d more not shown%s"


def _block(heading, kept, more, where):
    lines = ([heading, ""] if heading else []) + list(kept)
    if more:
        lines.append(MORE % (more, where))
    return "\n".join(lines)


def _block_size(heading, kept_chars, kept_n, more, where):
    """len(_block(...)) without building it: the packer asks once per
    entry, and a layer can hold thousands."""
    chars = (len(heading) if heading else 0) + kept_chars
    count = (2 if heading else 0) + kept_n
    if more:
        chars += len(MORE % (more, where))
        count += 1
    return chars + max(count - 1, 0)


def pack_blocks(blocks, max_chars=None):
    """A layer as blocks of whole entries, within max_chars (None: all of
    it). A block is (heading, entries, where[, cap]): each keeps its
    first entries while they fit, never an entry cut in the middle, and a
    block that left some out closes with the MORE line naming how many
    and `where` they are. The room is shared: every block has its heading
    and that line, the rest is split evenly, and what a short block does
    not need goes to the longer ones, so no block silences another,
    whichever comes first. When the headings alone are too much, the
    longest go first and hold no room from the others. `cap` bounds one
    block on its own. "" when nothing fits. Put the entries a session
    needs most first."""
    blocks = [tuple(b) + (None,) * (4 - len(b)) for b in blocks]
    asks = []
    for n, (heading, entries, where, cap) in enumerate(blocks):
        full = _block_size(heading, sum(len(e) for e in entries), len(entries), 0, where)
        bare = min(full, _block_size(heading, 0, 0, len(entries), where))
        asks.append(((full if cap is None else min(full, cap)) - bare, n, bare))
    # each block costs its text and a blank line; the first needs no blank line
    left = (float("inf") if max_chars is None else max_chars) + 2
    asks.sort(key=lambda ask: ask[2])
    floors = sum(bare + 2 for _need, _n, bare in asks)
    while floors > left:
        floors -= asks.pop()[2] + 2
    packed = {}
    # the smallest need first: what it leaves is there for the next
    for done, (_need, n, bare) in enumerate(sorted(asks)):
        spare = max(left - floors, 0) / (len(asks) - done)
        floors -= bare + 2
        text = _pack_block(blocks[n], min(bare + spare, left - 2))
        if text:
            packed[n] = text
            left -= len(text) + 2
    return "\n\n".join(packed[n] for n in sorted(packed))


def _pack_block(block, room):
    """One block within `room` characters and its own cap; "" when not
    even its heading and MORE line fit."""
    heading, entries, where, cap = block
    if cap is not None:
        room = min(room, cap)
    kept, kept_chars = [], 0
    for i, entry in enumerate(entries):
        if _block_size(heading, kept_chars + len(entry), len(kept) + 1,
                       len(entries) - i - 1, where) > room:
            break
        kept.append(entry)
        kept_chars += len(entry)
    text = _block(heading, kept, len(entries) - len(kept), where)
    return text if len(text) <= room else ""


def _entries(text):
    """Markdown as its leading lines and its list entries: a line starting
    "- " or "* " opens an entry, and the lines under it up to the next one
    belong to it, so the entries joined back with the lead give the text."""
    lead, entries = [], []
    for line in text.splitlines():
        if line.startswith(("- ", "* ")):
            entries.append(line)
        elif entries:
            entries[-1] += "\n" + line
        else:
            lead.append(line)
    return "\n".join(lead).strip(), entries


def _paragraphs(text):
    """Text as its paragraphs, each whole, the blank line between them kept."""
    paras = [p.strip("\n") for p in re.split(r"\n\s*\n", text.strip())]
    paras = [p for p in paras if p.strip()]
    return [p + "\n" for p in paras[:-1]] + paras[-1:]


def read_generation(home):
    try:
        return int((Path(home) / "data" / "generation.txt")
                   .read_text().strip())
    except (FileNotFoundError, ValueError):
        return 0


def bump_generation(home):
    """The next generation, written through a tmp file and a rename: a
    reader in another session (a side session's boundary) sees the old
    number or the new one, never an empty file read as 0. A bump is a
    generation start, so it records one (mark_generation_start); that
    record failing never fails the bump, which has happened."""
    path = Path(home) / "data" / "generation.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    generation = read_generation(home) + 1
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(str(generation))
    os.replace(tmp, path)
    try:
        mark_generation_start(home, generation=generation)
    except OSError:
        pass        # generation_started falls back to generation.txt
    try:
        # a cousin dreaming "rollover" gets a pass after each generation:
        # the loops daemon picks the request up at its next tick
        from cousin_lib import dreaming
        if dreaming.settings(home)["mode"] == "rollover":
            dreaming.request(home)
    except OSError:
        pass        # a missed request is a missed pass, never a failed bump
    return generation


GENERATION_STARTED = "generation-started.json"


def mark_generation_start(home, *, generation=None, now=None):
    """Record that the current generation's session started now:
    data/generation-started.json, {"generation", "started"} (epoch
    seconds), through a tmp file and a rename. The framework writes it
    at every generation start: a bump (a rollover or a flip, every
    runner kind) and a runner's fresh start of its primary session (a
    first boot, a resume that came back as a new session), which moves
    no generation. The daily flip reads it (generation_started). Raises
    OSError; a caller that must not fail says so."""
    path = Path(home) / "data" / GENERATION_STARTED
    path.parent.mkdir(parents=True, exist_ok=True)
    if generation is None:
        generation = read_generation(home)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"generation": generation,
                               "started": time.time() if now is None else now}))
    os.replace(tmp, path)


def generation_started(home):
    """When the current generation's session started, as epoch seconds,
    or None when the cousin has never started one. The record
    mark_generation_start keeps; a home from before it falls back to
    generation.txt's last change (its last bump), then to a primary
    session on file, started at a time nobody recorded: 0.0, as old as
    can be."""
    data = Path(home) / "data"
    try:
        record = json.loads((data / GENERATION_STARTED).read_text())
        return float(record["started"])
    except (OSError, ValueError, TypeError, KeyError):
        pass
    try:
        return (data / "generation.txt").stat().st_mtime
    except OSError:
        pass
    try:
        on_file = json.loads((data / "runner-session.json").read_text())
    except (OSError, ValueError):
        return None
    if isinstance(on_file, dict) and on_file.get("session_id"):
        return 0.0
    return None


def _cut(cutters, name, text, max_chars, label):
    """`text` cut to max_chars: by the layer's own cutter when it has one
    (whole entries, never a slice), else by _truncate. A cutter that
    returns more than it was given is sliced after all, or the packet
    would end over its total."""
    cutter = (cutters or {}).get(name)
    if cutter is None:
        return _truncate(text, max_chars, label)
    out = cutter(max_chars)
    return out if len(out) <= max_chars else _truncate(out, max_chars, label)


def fit(sections, budgets, order, total_max, cutters=None):
    """The budget engine. Every layer `budgets` names is cut to its
    maximum; then victims in `order`, first to last, give what the total
    is over by, each down to its minimum at most, until the total fits or
    every victim is at its minimum. Pure: returns a new dict and never
    mutates `sections`; a layer `budgets` does not name is never touched
    (the runner's law). A layer in `HARD_LAYERS` is never cut. `cutters`
    maps a layer to a function of a character budget that rebuilds it
    within it (the calibration layer drops whole entries); any other
    layer is sliced.
    The module docstring's rules hold here; the runner's state digest
    calls this with the numbers and order above."""
    out = dict(sections)
    for name, (_min, max_chars) in budgets.items():
        if name in HARD_LAYERS:
            continue
        if name in out and len(out[name]) > max_chars:
            out[name] = _cut(cutters, name, out[name], max_chars, name)
    for victim in order:
        over = sum(len(v) for v in out.values()) - total_max
        if over <= 0:
            break
        if victim not in out or victim not in budgets:
            continue
        room = max(budgets[victim][0], len(out[victim]) - over)
        if len(out[victim]) > room:
            out[victim] = _cut(cutters, victim, out[victim], room, victim + " (overflow)")
    return out


def _root(root=None):
    return Path(root) if root is not None else FrameworkConfig.from_env().root


def _law_path(root=None):
    return _root(root) / "config" / "law.md"


def law_text(root=None):
    """The law as written; "" when the install has none."""
    return _read(_law_path(root))


def shared_parts(root=None):
    """(rules, index) of the canonical shared tier, every cousin's
    regardless of its own memory scope. A `kind: rule` entry is quoted
    in full (an operator rule a cousin never sees is not followed);
    every other entry is one index line. The runner puts the rules in
    its byte-stable system prompt and the index in the digest: they
    change at different rates. `root=None` reads the environment's root."""
    base = _root(root) / "shared"
    rules, index = [], []
    for path in sorted(base.glob("*.md")) if base.is_dir() else []:
        fields, body = _frontmatter(_read(path))
        if fields.get("kind") == "rule":
            rules.append("### %s\n%s" % (path.stem, body.strip()))
        else:
            index.append("- `%s`: %s" % (path.name, fields.get("description") or path.stem))
    return rules, index


def _staleness_header(home):
    """Warn when decisions were logged after STATUS's last edit. The
    next session anchors on STATUS as authoritative; silent drift
    there poisons the whole orientation."""
    home = Path(home)
    try:
        status_mtime = (home / "STATUS.md").stat().st_mtime
    except OSError:
        return ""
    newer = 0
    try:
        with open(home / "data" / "decisions.jsonl") as fh:
            for line in fh:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                ts = entry.get("timestamp") or entry.get("ts") or ""
                try:
                    when = datetime.fromisoformat(
                        ts.replace("Z", "+00:00")).timestamp()
                except ValueError:
                    continue
                if when > status_mtime:
                    newer += 1
    except OSError:
        pass
    if not newer:
        return ""
    age_h = (datetime.now().timestamp() - status_mtime) / 3600.0
    return (
        "> STALE WARNING: STATUS.md mtime is %.1fh old; %d decision(s)"
        " logged after. Verify against data/decisions.jsonl before"
        " acting on it.\n\n" % (age_h, newer)
    )


def _open_loops_section(status):
    """STATUS.md's live open loops, read the way the handoff writes them
    (cousin_lib.status_sections): the first bare "## Open loops" heading
    up to the next level-1 or level-2 heading; None when there is none.
    The digest reads the same section."""
    return status_sections.open_loops_section(status)


ACTIVE_STATE_DEGRADED = "(no active state - degraded boot)"
# The most the handoff's next action takes of its block: a longer one is cut
# to it (_handoff_entries), so it fits even with the layer at its minimum.
HANDOFF_RESERVE = 1200
# The handoff's block in the active-state layer: its heading, where the rest
# is, and its cap. An emergency handoff sizes its operator quotes by these
# (handoff_room), so what it promises the digest shows is what it shows.
HANDOFF_HEADING = "### handoff.md (most recent snapshot)"
HANDOFF_WHERE = " (in data/handoff.md)"
HANDOFF_CAP = 3000
HANDOFF_FIRST = "Next action"       # tools.handoff's section, shown first
_MORE_WORST = 10 ** 6       # a MORE line's count, sized for any file


def handoff_room(lead):
    """How many characters of paragraphs the handoff block still shows
    after `lead`, its first paragraphs, within HANDOFF_CAP: what is left
    once the heading, the lead and a MORE line for the rest are counted.
    A paragraph that is not the file's last costs its length plus 2 (its
    own line break and the one joining it). Valid when the block gets its
    full cap: it does, beside any list of open loops, unless the layer
    itself is cut to less than about twice that."""
    lead_chars = sum(len(p) + 1 for p in lead)
    used = _block_size(HANDOFF_HEADING, lead_chars, len(lead), _MORE_WORST, HANDOFF_WHERE)
    return HANDOFF_CAP - used - 1


def _cut_handoff(text, room):
    """`text`, cut to `room` characters with a note that says so."""
    if len(text) <= room:
        return text
    note = "\n[... cut here%s]" % HANDOFF_WHERE
    return text[:room - len(note)].rstrip() + note


def _handoff_entries(text):
    """data/handoff.md as the entries of its block, what the next session
    does first in front: the `## Next action` section whole (cut with a
    note past HANDOFF_RESERVE, so it is there whatever else is dropped),
    then the other sections by paragraph, each heading with its first
    one; the first of them, the position's, is cut the same way when it
    is longer than what the block has left. The title and
    `degraded_state: false` are left out: they held the reserve that was
    meant for the text. A handoff without that section (an emergency one,
    sized by handoff_room; a hand-written one) goes by paragraph in its
    own order."""
    _lead, *sections = re.split(r"(?m)^## +", text)
    first, rest = None, []
    for section in sections:
        title, _, body = section.partition("\n")
        paras = [p.rstrip("\n") for p in _paragraphs(body)]
        if not paras:
            continue
        paras[0] = "## %s\n\n%s" % (title.strip(), paras[0])
        if first is None and title.strip() == HANDOFF_FIRST:
            first = "\n\n".join(paras)
        else:
            rest += paras
    if first is None:
        return _paragraphs(text)
    first = _cut_handoff(first, HANDOFF_RESERVE - 1)
    if rest:
        left = HANDOFF_CAP - _block_size(HANDOFF_HEADING, len(first) + 1, 2,
                                         len(rest) - 1, HANDOFF_WHERE)
        rest[0] = _cut_handoff(rest[0], left - 1)
    entries = [first] + rest
    return [e + "\n" for e in entries[:-1]] + entries[-1:]


def active_state_blocks(home, *, open_loops=_open_loops_section):
    """The active-state layer as pack_blocks blocks: the stale warning,
    STATUS.md's open loops one loop per entry (or the whole STATUS.md by
    paragraph when it has no live section), then the handoff, its next
    action first (_handoff_entries). Each names its file, so a loop or
    paragraph left out is one read away."""
    blocks = []
    stale = _staleness_header(home)
    if stale:
        blocks.append(("", [stale.rstrip()], ""))
    status = _read(Path(home) / "STATUS.md")
    if status:
        section = open_loops(status)
        if section and section.strip() != "## Open loops":
            lead, loops = _entries(section.strip())
            heading = "### STATUS.md (open loops)" + ("\n\n" + lead if lead else "")
            blocks.append((heading, loops, " (in STATUS.md)"))
        else:
            blocks.append(("### STATUS.md", _paragraphs(status), " (in STATUS.md)", 1500))
    handoff = _read(Path(home) / "data" / "handoff.md")
    if handoff:
        blocks.append((HANDOFF_HEADING, _handoff_entries(handoff), HANDOFF_WHERE, HANDOFF_CAP))
    return blocks


def _active_state(home, *, open_loops=_open_loops_section, max_chars=None):
    text = pack_blocks(active_state_blocks(home, open_loops=open_loops), max_chars)
    return text or ACTIVE_STATE_DEGRADED


def _distilled_body(path):
    """A distilled file as the packet should quote it: the auto marker
    and generated header stripped; the stub reads as empty."""
    text = _read(path)
    if not text or memory.STUB_TEXT in text:
        return ""
    return distill.strip_auto_marker(text)


_LINE_LEVEL = re.compile(r"^- \[(L\d)_")
# The trailing "(N entries, ..., YYYY-MM-DD; topic: T)" of a view line; a
# topic may hold parentheses of its own ("HA transport (not MQTT)").
_LINE_META = re.compile(r"\([^()]*?(\d{4}-\d{2}-\d{2})(?:; topic: (.*))?\)\s*$")


def _order_view(body, cited=""):
    """A distilled view's lines in the order the packet reads them: a line
    whose topic an open loop names first, then the levels the operator,
    the framework or a tool vouch for (L0-L2), then the rest newest first.
    Nothing is dropped: the budget cut falls on old conclusions, never on
    this week's. The lines before the first entry stay where they are."""
    lines = body.splitlines()
    head = []
    while lines and not lines[0].startswith("- ["):
        head.append(lines.pop(0))
    cited = cited.lower()

    def rank(line):
        meta = _LINE_META.search(line)
        topic = ((meta and meta.group(2)) or "").strip().lower()
        # a whole-word match: "rule" is not cited by "rules", nor "air" by
        # "airtoy"
        if topic and re.search(r"(?<!\w)%s(?!\w)" % re.escape(topic), cited):
            return 0
        level = _LINE_LEVEL.match(line)
        return 1 if level and level.group(1) in ("L0", "L1", "L2") else 2

    def date(line):
        meta = _LINE_META.search(line)
        return meta.group(1) if meta else ""

    # two stable sorts: newest first, then by rank; equal keys keep the
    # distiller's order
    entries = sorted(sorted(lines, key=date, reverse=True), key=rank)
    return "\n".join(head + entries)


RAW_HEADING = "### recent raw memory (newest first)"


def _not_shown(entries, shown):
    """The raw entries, newest first, without the topics a view line in
    `shown` ({"- [topic] ": the line}) already tells: those whose newest
    text is in that line. A view left behind by a failed distill hides
    nothing newer."""
    out, told = [], {}
    for entry in entries:
        head = next((h for h in shown if entry.startswith(h)), None)
        if head is not None and head not in told:
            told[head] = " ".join(entry[len(head):].split()) in shown[head]
        if not told.get(head):
            out.append(entry)
    return out


def pack_memories(blocks, max_chars=None):
    """memory_blocks within max_chars, the recent raw entries without
    those a view line in the packet already tells (_not_shown): they are
    the same memory, and shown twice they cost another one its line."""
    shown = {}
    for line in pack_blocks(blocks, max_chars).splitlines():
        meta = _LINE_LEVEL.match(line) and _LINE_META.search(line)
        if meta and meta.group(2):
            shown["- [%s] " % meta.group(2)] = line
    lean = []
    for heading, entries, *rest in blocks:
        if heading == RAW_HEADING:
            entries = _not_shown(entries, shown)
            if not entries:
                continue
        lean.append((heading, entries, *rest))
    return pack_blocks(lean, max_chars)


def memory_blocks(home):
    """The memories layer as pack_blocks blocks: the durable floor
    (memory/distilled, regenerated from raw by its consumer, the state
    digest) one entry per line, recent raw-memory entries newest first
    (the decide bridge is their producer), the review gate's held count
    and the memory index head. Empty is the legitimate starting condition
    of a new cousin. Each view is ordered (_order_view) so the cut falls
    on old conclusions, and each block names where the rest are."""
    blocks = []
    loops = status_sections.open_loops_body(_read(Path(home) / "STATUS.md") or "")
    for fname in memory.DISTILLED_FILES:
        if fname == "operator-calibration.md":
            continue  # the calibration layer carries it
        body = _distilled_body(Path(home) / "memory" / "distilled" / fname)
        if body:
            lead, entries = _entries(_order_view(body, loops))
            heading = "## %s" % fname + ("\n\n" + lead if lead else "")
            blocks.append((heading, entries,
                           " (in memory/distilled/%s; the memory tool's search finds them)" % fname))
    raw_dir = Path(home) / "memory" / "raw"
    if raw_dir.is_dir():
        # the same exclusions as the distilled views: a retired or held
        # entry, an entry-level mark, the review gate's records
        from cousin_lib import review_gate
        try:
            history = memory._all_raw(home)
            hidden = memory.hidden_ids(history)
            # held entries that exist: one removed from raw (the trash) is
            # no longer held by anything, so it is not counted
            waiting = review_gate.pending_ids(history)
            held = len({memory.entry_id(e) for e in history} & waiting)
        except Exception:  # noqa: BLE001 - the digest still composes
            hidden, held = set(), 0
        lines = []
        for path in sorted(raw_dir.glob("*.jsonl"))[-14:]:
            for line in _read(path).splitlines():
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                # a standing instruction is in the system prompt, whole; the
                # framework's own log (episodes, job closes, handoffs) is not
                # memory the packet has room for
                if not isinstance(entry, dict) or memory.view_noise(entry) \
                        or memory.entry_id(entry) in hidden \
                        or distill.standing_instruction(entry) \
                        or str(entry.get("topic", "")).startswith(distill.MACHINE_PREFIXES):
                    continue
                lines.append("- [%s] %s"
                             % (entry.get("topic", "?"),
                                entry.get("content", "")[:200]))
        if lines:
            blocks.append((RAW_HEADING, lines[::-1],
                           " (in memory/raw/; the memory tool's recall lists them)"))
        if held:
            blocks.append(("", ["%d memory entr%s held by the review gate, out of this"
                                " packet until the operator keeps or drops %s"
                                " (`cousin-memory review`)."
                                % (held, "y is" if held == 1 else "ies are",
                                   "it" if held == 1 else "them")], ""))
    index = _read(Path(home) / "MEMORY.md").strip()
    if index:
        blocks.append(("### memory index (head)", index.splitlines(), " (in MEMORY.md)", 1000))
    return blocks


def _memories(home, max_chars):
    return pack_memories(memory_blocks(home), max_chars)


_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n?", re.DOTALL)


def _frontmatter(text):
    """(fields, body) of a shared entry; flat `key: value` lines only."""
    m = _FRONTMATTER.match(text)
    if not m:
        return {}, text
    fields = {}
    for line in m.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    return fields, text[m.end():]


def _is_degraded(name, content, sections):
    """Per-layer explicit rules; see the module docstring for why this
    is never a substring scan."""
    if name == "law":
        # Empty is the whole of it: an absent law file is an install
        # problem (seed_law never ran, or was deleted), and a cousin
        # booting with no Framework Law is the worst boot there is, so it
        # is reported rather than filed as somebody else's problem.
        return not content
    if name in ("shared", "trace_summary", "memories"):
        # The trace idle marker and empty memories are a new cousin's
        # legitimate starting condition, not a gap.
        return False
    if name == "self_portrait":
        return not content or content.startswith(
            "(no committed self-portrait yet")
    if name == "calibration":
        return not content or content.startswith(
            "(no operator calibration distilled yet")
    if name == "active_state":
        return not content or content.startswith(
            "(no active state - degraded boot)")
    return not content
