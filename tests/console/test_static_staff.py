"""The Staff page and the sidebar's teams (staff.jsx), pinned by text and,
where node is installed, by running its pure helpers: the sections of the
page, the order inside a team, a team whose members are all hidden, and how
long a cousin has been there."""
import json
import pathlib
import re
import shutil
import subprocess
import unittest

from cousin_lib import staff

_STATIC = pathlib.Path(__file__).resolve().parents[2] / "cousin_lib" / "console_static"


def _read(name):
    return (_STATIC / name).read_text(encoding="utf-8")


def _helpers():
    text = _read("staff.jsx")
    return text[text.index("// ---- staff helpers"):text.index("// ---- end staff helpers")]


class Markup(unittest.TestCase):
    def test_the_cousins_page_is_the_staff_page_at_its_old_address(self):
        app = _read("app.jsx")
        self.assertRegex(app, r'\{ id: "cousins", +label: "Staff"')
        self.assertIn('cousins: "Staff"', app)

    def test_the_sidebar_and_the_meetings_read_the_teams(self):
        app, meetings = _read("app.jsx"), _read("meetings.jsx")
        for text in (app, meetings):
            self.assertIn("staffGroups(staff", text)
            self.assertIn("staffAssignments(staff)", text)
        self.assertNotIn("/api/prefs/sidebar", meetings)
        self.assertIn('kind === "staff-change"', app)
        self.assertIn('"fw-staff-change"', _read("staff.jsx"))

    def test_the_sidebar_shows_no_grade(self):
        app = _read("app.jsx")
        rows = app[app.index("function SidebarGroups("):app.index("function LoginScreen(")]
        self.assertIn("open chat with @", rows)          # the cousins' rows are in it
        self.assertNotIn("GradeSign", rows)
        self.assertNotIn('"grades"', rows)
        self.assertIn("<GradeSign", app)                 # the chat's header keeps its own

    def test_every_sign_the_server_takes_is_drawn(self):
        text = _read("staff.jsx")
        art = text[text.index("const SIGN_ART = {"):text.index("function GradeSign(")]
        self.assertEqual(sorted(re.findall(r'^  "([a-z0-9-]+)":', art, re.M)), sorted(staff.SIGNS))

    def test_a_medal_needs_a_choice_and_a_motivation(self):
        self.assertIn("disabled={busy || !picked || !why.trim()}", _read("staff.jsx"))


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Helpers(unittest.TestCase):
    STAFF = {"catalog": {"teams": [{"id": "ape", "name": "ape"}, {"id": "owl", "name": "owl"},
                                   {"id": "fox", "name": "fox"}],
                         "grades": [{"id": "general"}, {"id": "captain"}], "medals": []},
             "people": [{"slug": "a", "team": "ape", "grade": "captain", "lead": False},
                        {"slug": "b", "team": "ape", "grade": "general", "lead": False},
                        {"slug": "c", "team": "ape", "grade": None, "lead": True},
                        {"slug": "d", "team": "ape", "grade": None, "lead": False},
                        {"slug": "h", "team": "owl", "grade": None, "lead": False},
                        {"slug": "x", "team": "gone", "grade": None, "lead": False}]}

    def run_js(self, expression):
        code = _helpers() + "\nconst S = %s;\nconsole.log(JSON.stringify(%s));" % (
            json.dumps(self.STAFF), expression)
        out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_sections(self):
        got = self.run_js(
            "(() => { const all = ['d','a','x','b','c','h','new'].map(slug => ({slug}));"
            " const shown = all.filter(c => c.slug !== 'h');"
            " return staffSections(S, shown, all).map(s =>"
            " [s.team && s.team.id, s.members.map(c => c.slug)]); })()")
        # who leads, then by grade, then by name; owl has only a hidden
        # member and is left out, fox has nobody and is shown
        self.assertEqual(got, [["ape", ["c", "b", "a", "d"]], ["fox", []], [None, ["new", "x"]]])

    def test_the_sidebar_keeps_what_this_user_folded(self):
        got = self.run_js("staffGroups(S, {ape: true}).map(g => [g.id, g.collapsed])")
        self.assertEqual(got, [["sessions", False], ["ape", True], ["owl", False], ["fox", False]])
        self.assertEqual(self.run_js("staffAssignments(S).b"), "ape")
        self.assertEqual(self.run_js("staffGroups(null).length"), 1)
        self.assertEqual(self.run_js("NO_TEAM"), staff.NO_TEAM)     # the id the store keeps free

    def test_served_for(self):
        got = self.run_js("['2026-12-10','2026-11-28','2026-11-29','2025-10-01','2024-12-28','',null]"
                          ".map(d => servedFor(d, new Date(2026, 11, 28)))")
        self.assertEqual(got, ["less than a month", "1 month", "less than a month", "1 year 2 months",
                               "2 years", "", ""])


if __name__ == "__main__":
    unittest.main()
