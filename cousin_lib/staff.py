"""The staff register: which team a cousin is on, its grade, and the
medals it was given (docs/staff.md).

The store is this module's own SQLite database at <root>/data/staff.db;
the pictures of teams and medals are files under <root>/data/staff/. It
belongs to the install, not to a cousin's home, so a dismissed cousin
keeps its grade and its medals in the record. Reading creates nothing.

The teams are the groups of the console's sidebar and of its Staff page:
one list, which either place edits. Until 4.39.0 each console user had
groups of their own; the first user to open the console after the upgrade
brings theirs over, once (adopt_groups).

Three rules hold here, not in a page:

- A grade or a medal is a badge, not a permission. Nothing in the
  framework reads this store to allow or refuse something.
- Grades and medals are the operator's: the console's routes take them
  from a logged-in user only (console/routes_staff.py). A cousin can do
  one thing: nominate another cousin for a medal, never itself. A medal
  always carries the operator's motivation.
- What a cousin reads leaves out every cousin with `peer_visible = false`
  or `hidden = true`, and does not count it: a refusal about one reads
  the same as one about a cousin that does not exist. A cousin whose
  cousin.toml cannot be read is left out as well: the error names it,
  and nobody can tell whether it is hidden.
"""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tomllib
from datetime import date, datetime, timezone

from cousin_lib.config import CousinConfig, FrameworkConfig, MissingConfigError
from cousin_lib.sqlite_util import wal
from cousin_lib.trace import traced_cli

KINDS = ("grade", "team", "medal")
# The sidebar's own group, the cousins with no team: never a team's id.
NO_TEAM = "sessions"
# The drawn signs a grade can wear (console_static/staff.jsx draws them).
SIGNS = ("star", "stars-2", "eagle", "leaf", "bars-2", "bar",
         "stripes-3", "stripes-2", "stripe", "dot")
NAME_MAX = 40
TEXT_MAX = 1000
PROOF_MAX = 300
PICTURE_MAX_BYTES = 2 * 1024 * 1024
_FIELDS = {"grade": {"name", "meaning", "sign"}, "team": {"name", "department"},
           "medal": {"name", "meaning"}}
_ARCHIVE = re.compile(r"^(?P<slug>[a-z][a-z0-9-]*)-(?P<day>\d{8})-\d{6}\.tar\.gz$")
_RAW_DAY = re.compile(r"^(\d{4})-(\d{2})(?:-(\d{2}))?")
_PICTURE = re.compile(r"^[0-9a-f]{16}\.(png|jpg|webp)$")
_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
  slug TEXT PRIMARY KEY, team TEXT, grade TEXT,
  lead INTEGER NOT NULL DEFAULT 0, joined TEXT, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS catalog (
  kind TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL,
  meaning TEXT NOT NULL DEFAULT '', department TEXT NOT NULL DEFAULT '',
  sign TEXT, picture TEXT,
  position INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (kind, id));
CREATE TABLE IF NOT EXISTS awards (
  id INTEGER PRIMARY KEY AUTOINCREMENT, cousin TEXT NOT NULL,
  medal TEXT NOT NULL, motivation TEXT NOT NULL, awarded_by TEXT NOT NULL,
  awarded_at TEXT NOT NULL, nomination INTEGER,
  taken_back_at TEXT, taken_back_by TEXT);
CREATE TABLE IF NOT EXISTS nominations (
  id INTEGER PRIMARY KEY AUTOINCREMENT, cousin TEXT NOT NULL,
  medal TEXT NOT NULL, nominated_by TEXT NOT NULL, reason TEXT NOT NULL,
  proof TEXT NOT NULL DEFAULT '', nominated_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open', closed_at TEXT, closed_by TEXT);
CREATE TABLE IF NOT EXISTS done (what TEXT PRIMARY KEY, at TEXT NOT NULL);
"""


class StaffError(ValueError):
    """A refused call; the message says why."""


class NotFound(StaffError):
    """The cousin, entry, medal or nomination named is not there."""


# -- the store --------------------------------------------------------------

def db_path(root=None):
    """<root>/data/staff.db; root is the flag value, else FRAMEWORK_ROOT."""
    return FrameworkConfig.resolve(root).root / "data" / "staff.db"


def pictures_dir(root=None):
    return FrameworkConfig.resolve(root).root / "data" / "staff"


def _open(root):
    path = db_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    wal(conn)
    conn.executescript(_SCHEMA)
    return conn


class _Write:
    """One write transaction: committed when the block ends, rolled back
    when it raises."""

    def __init__(self, root):
        self.root = root

    def __enter__(self):
        self.conn = _open(self.root)
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, kind, _err, _tb):
        try:
            self.conn.execute("ROLLBACK" if kind else "COMMIT")
        finally:
            self.conn.close()


def _rows(root, sql, args=()):
    """The rows of one SELECT; [] while there is no store yet."""
    if not db_path(root).is_file():
        return []
    conn = _open(root)
    try:
        return [dict(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _text(value, what, most, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise StaffError("%s must be text" % what)
    value = value.strip()
    if required and not value:
        raise StaffError("%s is required" % what)
    if len(value) > most:
        raise StaffError("%s is over %d characters" % (what, most))
    return value


def _ident(value, what):
    """The id of `what` in a call: text, nothing SQLite would choke on."""
    if not isinstance(value, str):
        raise StaffError("the id of a %s must be text" % what)
    return value


def _kind(kind):
    if kind not in KINDS:
        raise NotFound("no %r list: one of %s" % (kind, ", ".join(KINDS)))
    return kind


# -- who there is -----------------------------------------------------------

def _homes(root, viewer=None):
    """{slug: (home, the [cousin] table)} for every cousin of this install.
    A home that cannot be read is an error for the operator, and is left
    out for a `viewer` (the module docstring says why)."""
    out = {}
    for path in sorted((FrameworkConfig.resolve(root).root / "cousins").glob("*/cousin.toml")):
        try:
            slug = CousinConfig.load(path.parent).slug
            table = tomllib.loads(path.read_text())["cousin"]
        except Exception as err:  # whatever is wrong with the file, a viewer must not hear it
            if viewer is None:
                raise MissingConfigError("%s cannot be used: %s" % (path, err)) from err
            continue
        out[slug] = (path.parent, table)
    return out


def _public(table):
    return bool(table.get("peer_visible", True)) and not table.get("hidden", False)


def _remote(root):
    """The slugs of the hive's remote cousins; none without a hive."""
    folder = FrameworkConfig.resolve(root).root / "shared" / "hive"
    if not (folder / "hive.db").is_file():
        return set()
    from cousin_lib import hive
    store = hive.HiveStore(folder)
    try:
        return {n["slug"] for n in store.nodes()}
    finally:
        store.close()


def _known(root, slug):
    if _ident(slug, "cousin") not in _homes(root) and slug not in _remote(root):
        raise NotFound("no cousin %r" % (slug,))
    return slug


def first_day(home):
    """The day of the oldest memory in `home`, ISO, or None. A month's
    digest counts as the first of that month."""
    days = []
    try:
        names = os.listdir(home / "memory" / "raw")
    except OSError:
        return None
    for name in names:
        m = _RAW_DAY.match(name)
        if m:
            try:
                days.append(date(int(m[1]), int(m[2]), int(m[3] or 1)))
            except ValueError:
                pass
    return min(days).isoformat() if days else None


def _left(root, present):
    """{slug: ISO day} of the cousins only their archive is left of."""
    out = {}
    try:
        names = os.listdir(FrameworkConfig.resolve(root).root / "data" / "dismissed")
    except OSError:
        return out
    for name in names:
        m = _ARCHIVE.match(name)
        if m and m["slug"] not in present:
            day = "%s-%s-%s" % (m["day"][:4], m["day"][4:6], m["day"][6:])
            out[m["slug"]] = max(day, out.get(m["slug"], ""))
    return out


# -- reading ----------------------------------------------------------------

def catalog(root=None):
    """{"grades": [...], "teams": [...], "medals": [...]}, each in order."""
    rows = _rows(root, "SELECT * FROM catalog ORDER BY position, name")
    fields = {"team": ("department", "picture"), "grade": ("sign", "meaning"),
              "medal": ("meaning", "picture")}
    return {kind + "s": [{k: r[k] for k in ("id", "name") + fields[kind]}
                         for r in rows if r["kind"] == kind] for kind in KINDS}


def awards(root=None):
    """Every medal that was given and not taken back, oldest first."""
    return _rows(root, "SELECT id, cousin, medal, motivation, awarded_by, awarded_at"
                       " FROM awards WHERE taken_back_at IS NULL ORDER BY id")


def nominations(root=None, status="open"):
    return _rows(root, "SELECT * FROM nominations WHERE status = ? ORDER BY id", (status,))


def register(root=None, viewer=None):
    """The whole register. `viewer` is the slug of the cousin that reads
    it: it gets itself and the cousins it may know of, nothing about the
    rest, no nominations and nobody who left. None is the operator."""
    homes = _homes(root, viewer)
    rows = {r["slug"]: r for r in _rows(root, "SELECT * FROM people")}
    given = {}
    for award in awards(root):
        if viewer is not None:
            del award["id"]     # it counts every medal: a gap tells of one that is not shown
        given.setdefault(award["cousin"], []).append(award)

    def person(slug, home=None):
        row = rows.get(slug) or {}
        return {"slug": slug, "team": row.get("team"), "grade": row.get("grade"),
                "lead": bool(row.get("lead")),
                "joined": row.get("joined") or (first_day(home) if home else None),
                "medals": given.get(slug, [])}

    if viewer is not None:
        me = homes.get(viewer, (None, {}))[1]
        seen = {s for s, (_h, table) in homes.items() if _public(table)} if _public(me) else set()
        people = [person(s, homes[s][0]) for s in sorted(seen | ({viewer} & set(homes)))]
        lists = catalog(root)
        # a team with nobody the viewer may know of would give one away
        lists["teams"] = [t for t in lists["teams"] if t["id"] in {p["team"] for p in people}]
        return {"catalog": lists, "people": people}
    remote = _remote(root)
    present = set(homes) | remote
    gone = _left(root, present)
    for slug in (set(rows) | set(given)) - present:
        gone.setdefault(slug, None)
    return {"catalog": catalog(root),
            "people": [person(s, homes[s][0] if s in homes else None) for s in sorted(present)],
            "former": [dict(person(s), left=day)
                       for s, day in sorted(gone.items(), key=lambda kv: (kv[1] or "", kv[0]),
                                            reverse=True)],
            "nominations": nominations(root),
            "adopted": bool(_rows(root, "SELECT 1 FROM done WHERE what = 'groups'"))}


# -- the operator's writes --------------------------------------------------

def set_person(slug, changes, root=None):
    """Write `changes` (team, grade, lead, joined; None clears) for one
    cousin. A team has one lead: a new one takes over from the old. Who
    changes team leads the new one only when the call says so."""
    _known(root, slug)
    unknown = set(changes) - {"team", "grade", "lead", "joined"}
    if unknown:
        raise StaffError("not a staff field: %s" % ", ".join(sorted(unknown)))
    if "lead" in changes and not isinstance(changes["lead"], bool):
        raise StaffError("lead must be true or false")
    if changes.get("joined") is not None:
        try:
            changes = dict(changes, joined=date.fromisoformat(changes["joined"]).isoformat())
        except (TypeError, ValueError):
            raise StaffError("joined must be a date, YYYY-MM-DD") from None
    with _Write(root) as conn:
        for kind in ("team", "grade"):
            if changes.get(kind) is not None and not conn.execute(
                    "SELECT 1 FROM catalog WHERE kind = ? AND id = ?",
                    (kind, _ident(changes[kind], kind))).fetchone():
                raise NotFound("no %s %r" % (kind, changes[kind]))
        row = conn.execute("SELECT * FROM people WHERE slug = ?", (slug,)).fetchone()
        new = dict(row) if row else {"slug": slug, "team": None, "grade": None, "lead": 0,
                                     "joined": None}
        was = new["team"]
        new.update(changes, updated_at=_now())
        if not new["team"] or (new["team"] != was and "lead" not in changes):
            new["lead"] = False
        if new["lead"]:
            conn.execute("UPDATE people SET lead = 0 WHERE team = ? AND slug != ?",
                         (new["team"], slug))
        conn.execute("INSERT OR REPLACE INTO people (slug, team, grade, lead, joined, updated_at)"
                     " VALUES (:slug, :team, :grade, :lead, :joined, :updated_at)",
                     dict(new, lead=int(bool(new["lead"]))))


def save_entry(kind, entry, ident=None, root=None):
    """Add an entry to a list (no ident) or change the one it names.
    Returns the id. Fields left out keep their value."""
    _kind(kind)
    unknown = set(entry) - _FIELDS[kind]
    if unknown:
        raise StaffError("not a field of a %s: %s" % (kind, ", ".join(sorted(unknown))))
    if entry.get("sign") is not None and entry["sign"] not in SIGNS:
        raise StaffError("a sign is one of %s" % ", ".join(SIGNS))
    with _Write(root) as conn:
        taken = {r["id"]: dict(r)
                 for r in conn.execute("SELECT * FROM catalog WHERE kind = ?", (kind,))}
        if ident is None:
            name = _text(entry.get("name"), "a name", NAME_MAX, required=True)
            base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or kind
            ident, n = base, 1
            while ident in taken or (kind == "team" and ident == NO_TEAM):
                n += 1
                ident = "%s-%d" % (base, n)
            row = {"meaning": "", "department": "", "sign": None, "picture": None,
                   "position": 1 + max([r["position"] for r in taken.values()] or [0])}
        elif ident in taken:
            row = taken[ident]
        else:
            raise NotFound("no %s %r" % (kind, ident))
        was = row.get("name", "")
        if "name" in entry:
            row["name"] = _text(entry["name"], "a name", NAME_MAX, required=True)
        if "meaning" in entry:
            row["meaning"] = _text(entry["meaning"], "the meaning", TEXT_MAX)
        if "department" in entry:
            row["department"] = _text(entry["department"], "the department", NAME_MAX * 2)
        if "sign" in entry:
            row["sign"] = entry["sign"]
        # Only a new name is checked: groups that were taken over may share one.
        if row["name"].lower() != was.lower() and any(
                r["name"].lower() == row["name"].lower() for r in taken.values() if r is not row):
            raise StaffError("there is already a %s called %s" % (kind, row["name"]))
        conn.execute("INSERT OR REPLACE INTO catalog (kind, id, name, meaning, department, sign,"
                     " picture, position) VALUES (:kind, :id, :name, :meaning, :department,"
                     " :sign, :picture, :position)", dict(row, kind=kind, id=ident))
    return ident


def reorder(kind, idents, root=None):
    """Put a list in the order of `idents`: every id of it, once each."""
    _kind(kind)
    with _Write(root) as conn:
        have = [r["id"] for r in conn.execute("SELECT id FROM catalog WHERE kind = ?", (kind,))]
        if not isinstance(idents, list) or sorted(map(str, idents)) != sorted(have):
            raise StaffError("the order names every %s once" % kind)
        for position, ident in enumerate(idents, 1):
            conn.execute("UPDATE catalog SET position = ? WHERE kind = ? AND id = ?",
                         (position, kind, ident))


def adopt_groups(groups, assignments, root=None):
    """Make a console user's old sidebar groups the teams, once: only while
    there is no team and it was never done before. `groups` is in the
    sidebar's own shape; the NO_TEAM group is the cousins with no team.
    Returns whether it did."""
    present = set(_homes(root)) | _remote(root)
    with _Write(root) as conn:
        if conn.execute("SELECT 1 FROM done WHERE what = 'groups'").fetchone() \
                or conn.execute("SELECT 1 FROM catalog WHERE kind = 'team'").fetchone():
            return False
        teams = [g for g in groups if g["id"] != NO_TEAM]
        for position, group in enumerate(teams, 1):
            conn.execute("INSERT INTO catalog (kind, id, name, position) VALUES ('team', ?, ?, ?)",
                         (group["id"], group["name"].strip()[:NAME_MAX] or group["id"], position))
        ids = {g["id"] for g in teams}
        for slug, team in assignments.items():
            if slug in present and team in ids:
                conn.execute("INSERT INTO people (slug, team, updated_at) VALUES (?, ?, ?)"
                             " ON CONFLICT (slug) DO UPDATE SET team = excluded.team",
                             (slug, team, _now()))
        conn.execute("INSERT INTO done (what, at) VALUES ('groups', ?)", (_now(),))
    return True


def delete_entry(kind, ident, root=None):
    """Remove an entry. A team's members are on no team then. A grade
    somebody has stays, and so does a medal that was ever given: the record
    names it."""
    _kind(kind)
    with _Write(root) as conn:
        if kind == "medal":
            used = conn.execute("SELECT count(*) FROM awards WHERE medal = ?", (ident,))
            why = "it was given %d time(s), and the record names it"
        elif kind == "grade":
            used = conn.execute("SELECT count(*) FROM people WHERE grade = ?", (ident,))
            why = "%d cousin(s) have it: change those first"
        else:
            used, why = None, ""
            conn.execute("UPDATE people SET team = NULL, lead = 0 WHERE team = ?", (ident,))
        count = used.fetchone()[0] if used else 0
        if count:
            raise StaffError("not removed: " + why % count)
        if not conn.execute("DELETE FROM catalog WHERE kind = ? AND id = ?",
                            (kind, ident)).rowcount:
            raise NotFound("no %s %r" % (kind, ident))
        conn.execute("UPDATE nominations SET status = 'declined', closed_at = ?, closed_by = ?"
                     " WHERE ? = 'medal' AND medal = ? AND status = 'open'",
                     (_now(), "the medal was removed", kind, ident))


def _extension(data):
    """The type of a picture by its first bytes. Never SVG: it can carry a
    script."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    raise StaffError("a picture is a PNG, a JPEG or a WebP file")


def set_picture(kind, ident, data, root=None):
    """Store `data` as the entry's picture; None removes it. Returns the
    file name. The file is named after its content, so an address never
    changes what it shows."""
    if _kind(kind) == "grade":
        raise StaffError("a grade wears a drawn sign, not a picture")
    name = None
    if data is not None:
        if len(data) > PICTURE_MAX_BYTES:
            raise StaffError("a picture is at most %d MB" % (PICTURE_MAX_BYTES // 1024 ** 2))
        name = "%s.%s" % (hashlib.sha256(data).hexdigest()[:16], _extension(data))
    with _Write(root) as conn:
        if not conn.execute("UPDATE catalog SET picture = ? WHERE kind = ? AND id = ?",
                            (name, kind, ident)).rowcount:
            raise NotFound("no %s %r" % (kind, ident))
        path = pictures_dir(root) / (name or "")
        if name and not path.is_file():
            # inside the transaction: one writer at a time, and no file for
            # an entry that is not there
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(name + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
    return name


def picture(name, root=None):
    """(content type, bytes) of a stored picture."""
    m = _PICTURE.match(name or "")
    try:
        if m:
            return _TYPES[m[1]], (pictures_dir(root) / name).read_bytes()
    except OSError:
        pass
    raise NotFound("no such picture")


def award(cousin, medal, motivation, by, nomination=None, root=None):
    """Give `medal` to `cousin` with the operator's motivation. From a
    nomination, that nomination is closed with it. Returns the award."""
    _known(root, cousin)
    motivation = _text(motivation, "a motivation", TEXT_MAX, required=True)
    by = _text(by, "who gives it", NAME_MAX * 2, required=True)
    with _Write(root) as conn:
        if not conn.execute("SELECT 1 FROM catalog WHERE kind = 'medal' AND id = ?",
                            (_ident(medal, "medal"),)).fetchone():
            raise NotFound("no medal %r" % medal)
        now = _now()
        if nomination is not None and not conn.execute(
                "UPDATE nominations SET status = 'awarded', closed_at = ?, closed_by = ?"
                " WHERE id = ? AND status = 'open' AND cousin = ? AND medal = ?",
                (now, by, nomination, cousin, medal)).rowcount:
            raise StaffError("nomination #%s is not an open one for this cousin and medal"
                             % nomination)
        ident = conn.execute(
            "INSERT INTO awards (cousin, medal, motivation, awarded_by, awarded_at, nomination)"
            " VALUES (?, ?, ?, ?, ?, ?)", (cousin, medal, motivation, by, now, nomination)).lastrowid
    return {"id": ident, "cousin": cousin, "medal": medal, "motivation": motivation,
            "awarded_by": by, "awarded_at": now}


def take_back(ident, by, root=None):
    """Take a medal back (given to the wrong cousin, say). The row stays."""
    with _Write(root) as conn:
        if not conn.execute("UPDATE awards SET taken_back_at = ?, taken_back_by = ?"
                            " WHERE id = ? AND taken_back_at IS NULL",
                            (_now(), by, ident)).rowcount:
            raise NotFound("no medal was given as #%s" % ident)


def decline(ident, by, root=None):
    with _Write(root) as conn:
        if not conn.execute("UPDATE nominations SET status = 'declined', closed_at = ?,"
                            " closed_by = ? WHERE id = ? AND status = 'open'",
                            (_now(), by, ident)).rowcount:
            raise NotFound("no open nomination #%s" % ident)


# -- the one thing a cousin writes ------------------------------------------

def nominate(cousin, medal, reason, by, proof=None, root=None):
    """`by` puts `cousin` forward for `medal`; the operator decides."""
    known = {p["slug"] for p in register(root, viewer=by)["people"]}
    if by not in known:
        raise StaffError("only a cousin of this install nominates")
    if cousin == by:
        raise StaffError("a cousin never nominates itself")
    if cousin not in known:
        raise NotFound("no cousin %r" % (cousin,))
    reason = _text(reason, "a reason", TEXT_MAX, required=True)
    proof = _text(proof, "the proof", PROOF_MAX)
    with _Write(root) as conn:
        if not conn.execute("SELECT 1 FROM catalog WHERE kind = 'medal' AND id = ?",
                            (medal,)).fetchone():
            raise NotFound("no medal %r: `cousin-staff medals` lists them" % (medal,))
        if conn.execute("SELECT 1 FROM nominations WHERE status = 'open' AND cousin = ?"
                        " AND medal = ? AND nominated_by = ?", (cousin, medal, by)).fetchone():
            raise StaffError("you already nominated %s for it, and it is still open" % cousin)
        return conn.execute(
            "INSERT INTO nominations (cousin, medal, nominated_by, reason, proof, nominated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)", (cousin, medal, by, reason, proof, _now())).lastrowid


# -- cousin-staff -----------------------------------------------------------

def _viewer():
    """The slug this command runs as: a cousin's, or None in the
    operator's own terminal."""
    home = os.environ.get("COUSIN_HOME")
    if not home:
        return None
    try:
        return CousinConfig.load(home).slug
    except ValueError as err:       # its own file, so it may hear what is wrong
        raise MissingConfigError("%s/cousin.toml cannot be used: %s" % (home, err)) from err


def _print_list(data):
    names = {kind: {e["id"]: e["name"] for e in data["catalog"][kind]}
             for kind in ("teams", "grades", "medals")}
    departments = {e["id"]: e["department"] for e in data["catalog"]["teams"]}
    order = [e["id"] for e in data["catalog"]["teams"]] + [None]
    ranks = {e["id"]: i for i, e in enumerate(data["catalog"]["grades"])}
    for team in order:
        members = [p for p in data["people"] if p["team"] == team]
        if not members:
            continue
        print(names["teams"].get(team, "no team")
              + (" (%s)" % departments[team] if departments.get(team) else ""))
        for p in sorted(members, key=lambda p: (not p["lead"], ranks.get(p["grade"], 99),
                                                p["slug"])):
            medals = ", ".join(names["medals"].get(a["medal"], a["medal"]) for a in p["medals"])
            print("  %-14s %-12s%s%s" % (p["slug"], names["grades"].get(p["grade"], "-"),
                                         " leads" if p["lead"] else "",
                                         "  medals: " + medals if medals else ""))
    print("%d cousins" % len(data["people"]))


@traced_cli("cousin-staff")
def staff_main(argv=None):
    parser = argparse.ArgumentParser(
        prog="cousin-staff",
        description="teams, grades and medals: read them, nominate a cousin for a medal")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--json", action="store_true")
        p.add_argument("--root", default=None, help="framework root (else FRAMEWORK_ROOT)")
        return p

    common(sub.add_parser("list", help="who is on which team, with grade and medals"))
    common(sub.add_parser("medals", help="the medals there are, and what each is for"))
    p = common(sub.add_parser("nominate", help="put another cousin forward for a medal;"
                                               " the operator decides"))
    p.add_argument("cousin")
    p.add_argument("medal", help="its id, from `cousin-staff medals`")
    p.add_argument("--reason", required=True, help="what it did, in plain words")
    p.add_argument("--proof", help="where that can be checked: a job, item or message number")
    args = parser.parse_args(argv)
    try:
        root = str(FrameworkConfig.for_command(args.root).root)
        viewer = _viewer()
        if args.cmd == "nominate":
            if viewer is None:
                raise StaffError("a cousin nominates; give a medal yourself on the console's"
                                 " Staff page")
            ident = nominate(args.cousin, args.medal, args.reason, viewer, args.proof, root)
            out, line = {"nomination": ident}, "nominated %s for %s (#%d): the operator" \
                                               " decides" % (args.cousin, args.medal, ident)
        elif args.cmd == "medals":
            out = catalog(root)["medals"]
            line = "\n".join("%-20s %s%s" % (m["id"], m["name"],
                                             ": " + m["meaning"] if m["meaning"] else "")
                             for m in out) or "no medals yet"
        else:
            out, line = register(root, viewer), None
    except (StaffError, MissingConfigError) as err:
        print("cousin-staff: %s" % err, file=sys.stderr)
        return 1 if isinstance(err, NotFound) else 2
    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
    elif line is None:
        _print_list(out)
    else:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(staff_main())
