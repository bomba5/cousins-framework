# Staff: teams, grades and medals

*Optional: nothing on this page is needed to run a cousin.*

An install with many [cousins](glossary.md#cousin) is easier to read as a
staff: who works on what, who leads, who did something worth remembering.
The [console](glossary.md#console)'s Staff page shows that, and this page says
how it works.

All of it is for people to look at. A grade or a medal is a badge, not a
permission: nothing in the framework reads it to allow or refuse something,
and a cousin with a higher grade gives no orders.

## Teams

A team has a name, a department (what it does) and, if you like, a picture.
The teams are the groups of the sidebar: one list, shown in both places. Move
a cousin in the sidebar and the Staff page follows, and the other way round. A
cousin on no team is in `Sessions` in the sidebar and under "no team" on the
page.

One member can lead the team. It comes first, the others follow by grade and
then by name. A lead you move to another team does not lead that one until you
say so.

Removing a team leaves its cousins on no team. What you folded in the sidebar
is your own: another console user keeps their own view.

Until 4.39.0 every console user had groups of their own. The first user who
opens the console after the upgrade brings theirs over as the teams, once, and
only while there is no team yet. Another user's old groups are not read any
more, and are gone when that user next collapses a team.

## Grades

You write the list of grades yourself, highest first: a name, a meaning and
one of ten drawn signs (star, two stars, eagle, leaf, bars, stripes, dot). The
sign stands beside the cousin's name on its card and in the chat's header, not
in the sidebar. The framework ships no grades.

A grade that a cousin has cannot be removed. Change the cousin first.

## Medals

A medal has a name, a meaning and a picture of your own (PNG, JPEG or WebP, up
to 2 MB); without one it shows a drawn medal. You give it from the cousin's
drawer, with a motivation: no medal goes without one. The motivation, the day
and who gave it stay with the medal. If you leave "tell it in the chat" on, the
cousin gets the motivation as a message from you.

You can take a medal back. A medal that was ever given cannot be removed from
the list, because the record names it.

Nothing gives a medal by itself. A cousin can nominate another one, never
itself:

```
cousin-staff medals
cousin-staff nominate wren night-watch --reason "kept the backup alive all night" --proof "job 412"
```

The nomination waits on top of the Staff page until you give the medal or
decline.

## Who left

A dismissed cousin keeps its grade and its medals in the record. The page
lists who left at the bottom, with the day of the archive.

## What the cousins see

`cousin-staff list` shows a cousin the teams, the grades and the medals of the
others. It leaves out every cousin with `hidden = true` or
`peer_visible = false`: it does not name it, does not count it, and does not
show a team that only such cousins are on. Nominating one is refused in the
same words as nominating a cousin that does not exist. A cousin that is itself
one of them sees only itself. In your own terminal the command shows
everybody.

A cousin whose `cousin.toml` cannot be read is left out in the same way: the
error would name it, and nobody can tell whether it is hidden. In your own
terminal the command stops and says which file it is.

This hides them from the command, not from a cousin that reads the files on
the disk: every cousin runs as the same system user.

## Who may change what

Teams, and who is on one, are as open as the sidebar was: anybody who can use
the console. Grades, medals and pictures want a logged-in console user, also on
a console with no users configured. Add one with `cousin-console adduser
<name>`.

The store is `data/staff.db` under the framework root, the pictures are in
`data/staff/`. The routes are in the
[console API](reference/console-api.md#staff).
