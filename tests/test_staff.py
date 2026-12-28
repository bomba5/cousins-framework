"""The staff register (cousin_lib/staff.py): teams, grades, medals, who may
write which, and what a cousin may know of the others."""
import contextlib
import io
import json
import os
import pathlib
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock

from cousin_lib import staff

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 40


class StaffCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        (self.root / "config").mkdir()
        env = {k: v for k, v in os.environ.items() if k not in ("COUSIN_HOME", "COUSIN_SLUG")}
        patcher = mock.patch.dict(os.environ, dict(env, FRAMEWORK_ROOT=str(self.root)), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        for slug in ("wren", "sam", "testa"):
            self.cousin(slug)
        self.cousin("quiet", "hidden = true")
        self.cousin("apart", "peer_visible = false")

    def cousin(self, slug, extra=""):
        home = self.root / "cousins" / slug
        (home / "memory" / "raw").mkdir(parents=True)
        (home / "cousin.toml").write_text('[cousin]\nslug = "%s"\n%s\n' % (slug, extra))
        return home

    def medal(self, name="Night watch"):
        return staff.save_entry("medal", {"name": name, "meaning": "a long night"}, root=self.root)

    def person(self, slug, viewer=None):
        rows = staff.register(self.root, viewer)["people"]
        return next(p for p in rows if p["slug"] == slug)

    def refused(self, why, fn, *args, **kw):
        with self.assertRaises(staff.StaffError) as caught:
            fn(*args, root=self.root, **kw)
        self.assertIn(why, str(caught.exception))

    def run_cli(self, *argv, home=None):
        out, err = io.StringIO(), io.StringIO()
        env = {"COUSIN_HOME": str(self.root / "cousins" / home)} if home else {}
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = staff.staff_main(list(argv))
        return code, out.getvalue(), err.getvalue()


class TestTeamsAndGrades(StaffCase):
    def test_reading_makes_no_store(self):
        data = staff.register(self.root)
        self.assertEqual(data["catalog"], {"grades": [], "teams": [], "medals": []})
        self.assertEqual([p["slug"] for p in data["people"]],
                         ["apart", "quiet", "sam", "testa", "wren"])
        self.assertFalse(staff.db_path(self.root).exists())

    def test_a_team_has_a_name_a_department_and_one_lead(self):
        ape = staff.save_entry("team", {"name": "Ape Team", "department": "Command"},
                               root=self.root)
        self.assertEqual(ape, "ape-team")
        staff.set_person("wren", {"team": ape, "lead": True}, self.root)
        staff.set_person("sam", {"team": ape, "lead": True}, self.root)
        self.assertEqual([self.person(s)["lead"] for s in ("wren", "sam")], [False, True])
        staff.save_entry("team", {"department": "Framework"}, ape, root=self.root)
        self.assertEqual(staff.catalog(self.root)["teams"],
                         [{"id": ape, "name": "Ape Team", "department": "Framework",
                           "picture": None}])
        self.refused("already a team called", staff.save_entry, "team", {"name": "ape team"})
        self.refused("a name is required", staff.save_entry, "team", {"name": "  "})
        self.refused("not a field of a team", staff.save_entry, "team", {"name": "x", "sign": "star"})
        staff.delete_entry("team", ape, self.root)          # its members are free again
        self.assertEqual([(self.person(s)["team"], self.person(s)["lead"]) for s in ("wren", "sam")],
                         [(None, False)] * 2)

    def test_leaving_a_team_ends_leading_it(self):
        ape = staff.save_entry("team", {"name": "ape"}, root=self.root)
        staff.set_person("wren", {"team": ape, "lead": True}, self.root)
        staff.set_person("wren", {"team": None}, self.root)
        self.assertFalse(self.person("wren")["lead"])

    def test_a_lead_who_moves_does_not_take_over_the_other_team(self):
        ape, owl = (staff.save_entry("team", {"name": n}, root=self.root) for n in ("ape", "owl"))
        staff.set_person("wren", {"team": ape, "lead": True}, self.root)
        staff.set_person("sam", {"team": owl, "lead": True}, self.root)
        staff.set_person("wren", {"team": ape}, self.root)          # not a move
        self.assertTrue(self.person("wren")["lead"])
        staff.set_person("wren", {"team": owl}, self.root)          # what a drag in the sidebar sends
        self.assertEqual([(self.person(s)["team"], self.person(s)["lead"]) for s in ("wren", "sam")],
                         [(owl, False), (owl, True)])
        staff.set_person("sam", {"team": ape, "lead": True}, self.root)     # asked for, so it leads
        self.assertTrue(self.person("sam")["lead"])

    def test_no_team_gets_the_id_of_the_cousins_with_none(self):
        self.assertEqual(staff.save_entry("team", {"name": "Sessions"}, root=self.root), "sessions-2")
        self.assertEqual(staff.save_entry("grade", {"name": "Sessions"}, root=self.root), "sessions")

    def test_an_id_that_is_not_text_is_refused(self):
        medal = self.medal()
        for changes in ({"team": ["ape"]}, {"grade": 7}):
            self.refused("must be text", staff.set_person, "wren", changes)
        self.refused("must be text", staff.award, ["wren"], medal, "why", "ana")
        self.refused("must be text", staff.award, "wren", [medal], "why", "ana")

    def test_a_grade_somebody_has_stays(self):
        general = staff.save_entry("grade", {"name": "General", "sign": "star"}, root=self.root)
        staff.set_person("wren", {"grade": general}, self.root)
        self.refused("1 cousin(s) have it", staff.delete_entry, "grade", general)
        self.refused("a sign is one of", staff.save_entry, "grade", {"name": "x", "sign": "crown"})
        self.refused("no grade 'admiral'", staff.set_person, "wren", {"grade": "admiral"})
        self.refused("no cousin 'nobody'", staff.set_person, "nobody", {"grade": general})
        self.refused("must be a date", staff.set_person, "wren", {"joined": "last spring"})
        self.refused("not a staff field", staff.set_person, "wren", {"medals": []})

    def test_the_order_names_every_entry_once(self):
        ids = [staff.save_entry("team", {"name": n}, root=self.root) for n in "abc"]
        staff.reorder("team", ids[::-1], self.root)
        self.assertEqual([t["id"] for t in staff.catalog(self.root)["teams"]], ids[::-1])
        for bad in (ids[:2], ids + ids[:1], "abc", None):
            self.refused("names every team once", staff.reorder, "team", bad)

    def test_the_old_groups_become_the_teams_once(self):
        groups = [{"id": "sessions", "name": "Sessions"}, {"id": "ape-team", "name": "ape team"},
                  {"id": "empty", "name": "empty"}]
        put = {"wren": "ape-team", "sam": "sessions", "gone": "ape-team", "testa": "unknown"}
        self.assertTrue(staff.adopt_groups(groups, put, self.root))
        data = staff.register(self.root)
        self.assertEqual([t["name"] for t in data["catalog"]["teams"]], ["ape team", "empty"])
        self.assertEqual({p["slug"]: p["team"] for p in data["people"] if p["team"]},
                         {"wren": "ape-team"})
        self.assertTrue(data["adopted"])
        self.assertEqual(data["former"], [])                # nobody who is gone came along
        for team in ("ape-team", "empty"):
            staff.delete_entry("team", team, self.root)
        self.assertFalse(staff.adopt_groups(groups, put, self.root))    # not a second time

    def test_old_groups_that_share_a_name_can_still_be_changed(self):
        staff.adopt_groups([{"id": "one", "name": "Dev"}, {"id": "two", "name": "dev"}], {}, self.root)
        staff.save_entry("team", {"department": "Tools"}, "two", root=self.root)
        staff.save_entry("team", {"name": "dev", "department": "Build"}, "two", root=self.root)
        self.assertEqual([t["department"] for t in staff.catalog(self.root)["teams"]], ["", "Build"])
        staff.save_entry("team", {"name": "ops"}, "two", root=self.root)
        self.refused("already a team called", staff.save_entry, "team", {"name": "DEV"}, "two")

    def test_since_when_comes_from_the_oldest_memory(self):
        raw = self.root / "cousins" / "wren" / "memory" / "raw"
        for name in ("2026-05-03.jsonl", "2026-04-digest.jsonl", "notes.txt", "2026-13-40.jsonl"):
            (raw / name).write_text("")
        self.assertEqual(self.person("wren")["joined"], "2026-04-01")
        staff.set_person("wren", {"joined": "2026-03-27"}, self.root)
        self.assertEqual(self.person("wren")["joined"], "2026-03-27")


class TestMedals(StaffCase):
    def test_a_medal_carries_the_motivation_and_can_be_taken_back(self):
        medal = self.medal()
        self.refused("a motivation is required", staff.award, "wren", medal, " ", "ana")
        self.refused("no medal 'gold'", staff.award, "wren", "gold", "why", "ana")
        self.refused("no cousin 'nobody'", staff.award, "nobody", medal, "why", "ana")
        row = staff.award("wren", medal, " kept the night build alive ", "ana", root=self.root)
        [got] = self.person("wren")["medals"]
        self.assertEqual((got["motivation"], got["awarded_by"]),
                         ("kept the night build alive", "ana"))
        self.refused("given 1 time(s)", staff.delete_entry, "medal", medal)
        staff.take_back(row["id"], "ana", self.root)
        self.assertEqual(self.person("wren")["medals"], [])
        self.refused("no medal was given", staff.take_back, row["id"], "ana")
        self.refused("given 1 time(s)", staff.delete_entry, "medal", medal)     # still in the record

    def test_a_nomination_waits_and_is_closed_by_the_medal(self):
        medal = self.medal()
        ident = staff.nominate("wren", medal, "found the leak", "sam", "job 12", self.root)
        self.assertEqual(self.person("wren")["medals"], [])
        self.refused("already nominated", staff.nominate, "wren", medal, "again", "sam")
        self.refused("never nominates itself", staff.nominate, "sam", medal, "me", "sam")
        self.refused("a reason is required", staff.nominate, "testa", medal, "", "sam")
        self.refused("not an open one", staff.award, "testa", medal, "why", "ana", nomination=ident)
        self.assertEqual(self.person("testa")["medals"], [])        # nothing half done
        staff.award("wren", medal, "found it first", "ana", nomination=ident, root=self.root)
        self.assertEqual(staff.nominations(self.root), [])
        self.refused("not an open one", staff.award, "wren", medal, "why", "ana", nomination=ident)
        other = staff.nominate("testa", medal, "stayed up", "sam", root=self.root)
        staff.decline(other, "ana", self.root)
        self.refused("no open nomination", staff.decline, other, "ana")
        self.assertEqual(self.person("testa")["medals"], [])

    def test_a_removed_medal_closes_its_nominations(self):
        medal = self.medal()
        staff.nominate("wren", medal, "why", "sam", root=self.root)
        staff.delete_entry("medal", medal, self.root)
        self.assertEqual(staff.nominations(self.root), [])

    def test_a_dismissed_cousin_keeps_its_record(self):
        import shutil
        medal = self.medal()
        staff.award("wren", medal, "why", "ana", root=self.root)
        shutil.rmtree(self.root / "cousins" / "wren")
        folder = self.root / "data" / "dismissed"
        folder.mkdir(parents=True)
        for name in ("wren-20260301-101010.tar.gz", "wren-20260401-101010.tar.gz",
                     "old-one-20250101-101010.tar.gz", "sam-20250101-101010.tar.gz", "note.txt"):
            (folder / name).write_text("")
        former = staff.register(self.root)["former"]
        self.assertEqual([(p["slug"], p["left"], len(p["medals"])) for p in former],
                         [("wren", "2026-04-01", 1), ("old-one", "2025-01-01", 0)])

    def test_pictures_are_named_by_content_and_never_svg(self):
        medal = self.medal()
        name = staff.set_picture("medal", medal, PNG, self.root)
        self.assertEqual(staff.picture(name, self.root), ("image/png", PNG))
        self.refused("a PNG, a JPEG or a WebP", staff.set_picture, "medal", medal, b"<svg></svg>")
        self.refused("at most 2 MB", staff.set_picture, "medal", medal,
                     PNG + b"x" * staff.PICTURE_MAX_BYTES)
        self.refused("a drawn sign", staff.set_picture, "grade", "general", PNG)
        for bad in ("../staff.db", "", None, "0123456789abcdef.svg", "0123456789abcdef.png"):
            self.refused("no such picture", staff.picture, bad)
        self.assertEqual(staff.catalog(self.root)["medals"][0]["picture"], name)
        staff.set_picture("medal", medal, None, self.root)
        self.assertIsNone(staff.catalog(self.root)["medals"][0]["picture"])
        self.refused("no medal 'gold'", staff.set_picture, "medal", "gold", PNG + b"y")
        self.assertEqual([p.name for p in staff.pictures_dir(self.root).iterdir()], [name])


class TestWhatACousinSees(StaffCase):
    """A cousin that is hidden or not visible to its peers is neither named
    nor counted in anything another cousin can read."""

    def setUp(self):
        super().setUp()
        self.medal_id = self.medal()
        secret = staff.save_entry("team", {"name": "badger", "department": "secret"}, root=self.root)
        ape = staff.save_entry("team", {"name": "ape"}, root=self.root)
        for slug, team in (("quiet", secret), ("apart", secret), ("wren", ape)):
            staff.set_person(slug, {"team": team}, self.root)
            staff.award(slug, self.medal_id, "praise of " + slug, "ana", root=self.root)
        staff.nominate("wren", self.medal_id, "a good week", "sam", root=self.root)

    def test_nothing_a_cousin_reads_gives_them_away(self):
        for argv in (("list",), ("list", "--json"), ("medals",), ("medals", "--json")):
            code, out, err = self.run_cli(*argv, home="sam")
            self.assertEqual(code, 0, err)
            for word in ("quiet", "apart", "badger", "secret"):
                self.assertNotIn(word, out)
        self.assertIn("3 cousins", self.run_cli("list", home="sam")[1])
        data = json.loads(self.run_cli("list", "--json", home="sam")[1])
        self.assertEqual(sorted(data), ["catalog", "people"])       # no nominations, nobody who left
        self.assertIn("5 cousins", self.run_cli("list")[1])         # the operator's own terminal

    def test_a_refusal_reads_the_same_as_for_nobody(self):
        said = [self.run_cli("nominate", slug, self.medal_id, "--reason", "x", home="sam")
                for slug in ("quiet", "apart", "nobody")]
        self.assertEqual({(c, o) for c, o, _ in said}, {(1, "")})
        self.assertEqual({e.replace(s, "?") for (_, _, e), s in
                          zip(said, ("quiet", "apart", "nobody"))}, {"cousin-staff: no cousin '?'\n"})

    def test_one_of_them_sees_only_itself(self):
        for slug in ("quiet", "apart"):
            data = json.loads(self.run_cli("list", "--json", home=slug)[1])
            self.assertEqual([p["slug"] for p in data["people"]], [slug])

    def test_a_broken_file_of_theirs_gives_nothing_away(self):
        path = self.root / "cousins" / "quiet" / "cousin.toml"
        for broken in ('[cousin]\nhidden = true\n', '[cousin]\nslug = "quiet"\nhidden = true\nx = = 1\n',
                       '[cousin]\nslug = "quiet"\nhidden = true\n[runtime]\neffort = "silly"\n',
                       'cousin = "quiet"\n', "\udcff"):
            path.write_bytes(broken.encode("utf-8", "surrogateescape"))
            with self.subTest(broken):
                code, out, err = self.run_cli("list", home="sam")
                self.assertEqual((code, err), (0, ""))
                self.assertIn("3 cousins", out)
                self.assertNotIn("quiet", out)
                code, _, err = self.run_cli("nominate", "quiet", self.medal_id, "--reason", "x", home="sam")
                self.assertEqual((code, err), (1, "cousin-staff: no cousin 'quiet'\n"))
                code, _, err = self.run_cli("list")          # the operator hears which file it is
                self.assertEqual(code, 2)
                self.assertIn("quiet", err)

    def test_the_medals_carry_no_running_number(self):
        # it counts every medal, so a gap would tell of one that is not shown
        data = json.loads(self.run_cli("list", "--json", home="wren")[1])
        [medal] = [a for p in data["people"] for a in p["medals"]]
        self.assertEqual(sorted(medal), ["awarded_at", "awarded_by", "cousin", "medal", "motivation"])
        self.assertIn("id", self.person("wren")["medals"][0])       # the operator takes one back by it

    def test_a_cousin_nominates_and_only_a_cousin(self):
        code, out, _ = self.run_cli("nominate", "testa", self.medal_id, "--reason", "all night",
                                    "--proof", "job 7", home="sam")
        self.assertEqual(code, 0)
        self.assertIn("the operator decides", out)
        row = staff.nominations(self.root)[-1]
        self.assertEqual((row["cousin"], row["nominated_by"], row["proof"]), ("testa", "sam", "job 7"))
        code, _, err = self.run_cli("nominate", "testa", self.medal_id, "--reason", "x")
        self.assertEqual(code, 2)
        self.assertIn("Staff page", err)


class TestConcurrentWrites(StaffCase):
    def at_once(self, fn, count=6):
        """fn(0) to fn(count - 1), started together; what each returned or raised."""
        gate, got = threading.Barrier(count), []

        def go(n):
            gate.wait()
            try:
                got.append(fn(n))
            except Exception as err:
                got.append(err)
        threads = [threading.Thread(target=go, args=(n,)) for n in range(count)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        return got

    def test_two_users_open_the_console_together(self):
        got = self.at_once(lambda n: staff.adopt_groups([{"id": "t%d" % n, "name": "mine"}],
                                                        {"wren": "t%d" % n}, self.root))
        self.assertEqual(sorted(got), [False] * 5 + [True])
        [team] = staff.catalog(self.root)["teams"]
        self.assertEqual(self.person("wren")["team"], team["id"])

    def test_one_picture_uploaded_twice_together(self):
        medal, data = self.medal(), PNG + b"z" * 1000000
        for _ in range(5):
            got = self.at_once(lambda n: staff.set_picture("medal", medal, data, self.root))
            self.assertEqual(len(set(map(str, got))), 1, got)
            [path] = staff.pictures_dir(self.root).iterdir()
            self.assertEqual((path.name, path.read_bytes() == data), (got[0], True))
            path.unlink()

    def test_a_refused_write_leaves_nothing_behind(self):
        medal = self.medal()
        with self.assertRaises(sqlite3.ProgrammingError):
            with staff._Write(self.root) as conn:
                conn.execute("UPDATE catalog SET name = 'x' WHERE id = ?", (medal,))
                conn.execute("SELECT ?", ())
        self.assertEqual(staff.catalog(self.root)["medals"][0]["name"], "Night watch")


if __name__ == "__main__":
    unittest.main()
