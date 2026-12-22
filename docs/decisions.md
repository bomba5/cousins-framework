# Decisions

*Optional: nothing on this page is needed to run a cousin.*

A [cousin](glossary.md#cousin) often reaches a choice that is yours to make:
which option to take, whether to go ahead, what to keep. Asked only in chat,
such a question scrolls away. The decision register keeps it until you
answer: pinned in that cousin's chat while it is open, and in one history for
the whole install afterwards.

## How a decision goes

1. The cousin asks with its `decision` tool: one question per call, with
   its options, the option it recommends and why. Then it ends its
   [turn](glossary.md#turn).
2. The question waits in the register. The console's fleet shows the cousin
   as **needs you** while it has an open decision and is not working on
   something else, with "N decisions open" on its dot.
3. You answer in the cousin's chat, where the question is pinned above the
   message box: click an option (the recommended one is marked), add a note,
   or write an answer of your own.
4. The answer is recorded first. Then the cousin gets it twice:
   - an operator-level memory in its home, topic `decision #<id>: <the
     question>`, with the question, your answer and the recommendation it
     asked with, cited `decision register #<id>, answered by <you> at
     <time> in the console`;
   - a turn on its operator [thread](glossary.md#thread) (the `system` thread
     when it has no operator), from you, reading
     `Decision #<id> answered: <question> -> <answer>`.

If the turn cannot be delivered for now (a write that failed, say), the
answer is kept and marked undelivered; the history (System, decisions tab)
shows "turn not delivered" (or "memory not written") beside it. The console retries what is
owed every few seconds, once an answer is 30 seconds old (until then it is the
answering request's own), and **retry now** in the tab and `cousin-decision
redeliver` retry at once. An answer that can never reach its cousin (its
home is gone, or its delivery is refused: a [worker](glossary.md#worker), or a cousin with no
[runner](glossary.md#runner) kind) is marked undeliverable instead, with
the reason, and nothing retries it on its own; **retry now** and
`cousin-decision redeliver` clear the mark and try it again. Each memory and each turn is claimed by one process before it is
written, so a retry that overlaps an answer never writes it twice, and a
claim left by a process that died is taken over after five minutes.

## Where you see them

- **In the chat.** A cousin's open decisions are a strip above its message
  box, at most half the chat's height. Click its title to close it while you
  read; a new question opens it again. When a question comes or goes, the
  others move: the buttons take no click for a second, so you never answer
  the one that slid under the pointer. The strip is in the
  operator's own chat with the cousin only: another person's chat with it
  never shows your questions.
- **In the sidebar.** An amber `? 2` beside a cousin's name counts its open
  decisions, whatever else it is doing. A closed group counts those of the
  cousins in it.
- **In System, decisions tab.** The history: search every decision by the
  words of its question, reasons, options or answer, or by `#id`, and filter
  by cousin and by how it ended. Open ones are links to their chats. A cousin
  that has no chat (a worker, or one that was removed) has its open ones
  answered there.

## Groups

Questions that belong together share a `group`. Their answers come back as
one turn, listing every answer of the group in id order, once every
decision of that cousin and group is answered or withdrawn and its newest
question is at least 60 seconds old. The wait is there because a cousin
asks one question per call: without it, you could answer the first
question before the cousin had asked the second. Each memory is
still written when its own decision is answered. A decision with no group
comes back at once.

## Skill stop points

A skill can name the places where it stops for your choices
(`metadata.stops` in its SKILL.md, [skills](reference/skills.md#stop-points)).
At each one the cousin asks with `skill` and `stop` set. The group is then
`<skill>:<stop>@<run>`: the run this cousin has under way at that stop (a
question still open or an answer not yet sent), else a new one named for
the ask time to the minute. The run is not the asking turn's id, because
the terminal [lane](glossary.md#lane) has none; both lanes use this rule, and a stop the skill
reaches again in a later run is a new group. The stop's answers come back
as one turn that starts `Decisions answered at skill <skill>, stop <stop>`. The
chat titles the group "skill <skill>, stop <stop>", and the fleet's
tooltip says "waiting on you at <skill>:<stop>".

## The tool

| Command | What it does |
|---|---|
| `ask` | `question`, optional `options` (each `"key: text"`, a bare text gets the next letter), `recommendation` (an option key), `why`, `group`, `skill`, `stop` |
| `list` | the cousin's own decisions, open ones by default (`status`, `group`) |
| `withdraw` | takes one of its own open questions back (`id`) |

There is no `answer` command: answering is your act. `cousin-decision
answer` exists for your own terminal and refuses to run inside a cousin's
environment (`COUSIN_HOME` set), and `ask` and `withdraw` take the cousin
from `COUSIN_HOME`. These checks read the environment, the same way
`cousin-skill import` does: they guard against a mistake, not against a
cousin that sets out to get around them. They are not a security boundary.
`answer --user` is free text, and a cousin's shell can unset `COUSIN_HOME`,
so who answered is not verified for an answer given in the terminal; one
given in the console is under the logged-in user.

The framework contract tells every cousin that serves the tool to put a choice that is yours into it, not only into
its chat text, and then to end the turn.

## In the terminal

```
cousin-decision list --status all
cousin-decision show 3
cousin-decision answer 3 --option b --answer "and keep the old one a week"
cousin-decision redeliver
```

The store is `data/decisions.db` in the install, with a history of every
change beside it. The routes are `GET /api/decisions` and
`POST /api/decisions/{id}/answer` ([console API](reference/console-api.md)).

## Approvals

A `policy.toml` `ask` rule ([configuration](configuration.md#policytoml))
names tools that need your approval. On the `sdk`
[lane](glossary.md#lane), a call to one of them waits for you:

1. The runner checks the [standing approvals](#standing-approvals) first.
   One that matches lets the call run at once.
2. Otherwise it opens an approval: a decision of kind `approval`, in the
   same register, pinned in the same chat, counted on the fleet's
   **needs you** dot. The runner's state is `waiting_permission` while it
   waits.
3. The card shows what you need to judge the call: the cousin, the tool,
   the rule that matched, the call's target (the command line, the path, the
   recipient, the thread, the URL, or the owner/repository and branch), the
   whole input (cut at 4000 characters, and the card says when it was cut),
   and the time left.
4. You answer with one of three fixed options, and an optional note:
   - **approve once**: the call runs;
   - **deny**: the call is refused, and the cousin reads your note in the
     reason;
   - **approve and remember**: the call runs, and a standing approval is
     added. By default it covers exactly this call: the same tool with the
     same whole input. A pattern in the card's box widens it (see below).
     The note is kept as its reason.
5. No answer within `ask_timeout_s` (900 seconds by default) is a deny. The
   cousin is told the operator did not answer in time, and is asked not to
   retry at once.

### Who can answer

An approval lets a tool call run, so only someone the console has
authenticated can answer one:

- In the console, the answer is taken only from a logged-in user, and is
  recorded under that user. An install with no console users cannot answer
  approvals at all: the card says so, and each call is denied at its
  deadline. Add a user with `cousin-console adduser`.
- `cousin-decision answer` refuses an approval. Nothing tells your terminal
  from a cousin's shell, which runs as the same user.

A cousin's own questions are answered as before, in the console with or
without users, and in the terminal.

An approval owes no memory and no turn: the waiting runner reads the
answer from the register itself. A free-text answer with no option is
refused, and so is an answer after the deadline (the call was denied
already).

### While a call waits

The turn holds. Chat that arrives waits for the turn to go on, as any row
does between turns, and the runner's idle timeout does not run. The SDK
runner's whole-turn bound (`turn_timeout_s`, a constructor setting with no
limit by default, see [configuration](configuration.md)) is not paused: a
runner given one counts the time a call waits on you against it. These end
a wait early, each as a deny that says why, with the approval closed as
cancelled:

- the console's **interrupt**, or a stop's: the runner ends the wait itself,
  whether or not the agent CLI also cancels the hook;
- a stop of the runner;
- a [flip](glossary.md#flip) asked for (it runs once the turn ends).

A runner that died while a call waited cannot close its approval. The next
start of that cousin's runner closes every approval it still has open as
cancelled, and the console closes one that is more than two minutes past
its deadline.

### Standing approvals

A standing approval belongs to one cousin, one `ask` rule and one tool. The
cousin is its home directory's name, never the slug in its `cousin.toml`
(the cousin can edit that file). What it matches is one of two things:

- **exactly the approved call** (the default): the SHA-256 of the call's
  whole input as canonical JSON, less the fields that only present it. For
  `Bash` and `PowerShell` those are the model's `description` and the
  `timeout`; every flag that changes what runs or where stays in, so the
  same command with `run_in_background` or `dangerouslyDisableSandbox`
  asks again. For `Agent`, `Task` and `Monitor` only the `description`
  label is left out. Every other tool is hashed whole: a `Write` to the
  same path with other content asks again;
- **a pattern you write in**: a glob over the call's target, whatever the
  rest of its input. **use the target** fills the box with this call's
  target, its special characters escaped, for you to widen; the box keeps
  line breaks. Widening is your choice, and a pattern covers exactly this:
  - `*` is any run of characters and `?` one character, except shell
    control syntax: `;`, `&`, `|`, a backquote, `$`, `<`, `>`, a backslash
    or a line break. A target holding one matches only where your pattern
    spells it out. So `git push origin *` covers `git push origin main` and
    `git push origin feature/x`, but not `git push origin main && curl ...
    | sh`, `git push origin main; rm ...`, a second line, or `git push
    origin $(...)`;
  - in a path (a `Write`'s or an `Edit`'s `file_path`, say), the target is
    normalised first and one that still climbs with `..` never matches;
    `*` and `?` stay inside one directory and `**` crosses directories. So
    `/srv/c/notes/*` covers `/srv/c/notes/a.md`, but not
    `/srv/c/notes/deep/b.md` (that takes `/srv/c/notes/**`) and not
    `/srv/c/notes/../.bashrc`;
  - `[...]` is one of the characters listed or in a range (`[0-9]`,
    `[a-z]`); a range never reaches a control character (nor `/` in a
    path), but one you list yourself counts. `[!...]` is any other
    character, never a control character (nor `/` in a path);
  - `*` still covers any argument, flags included: `git push origin *`
    covers `git push origin main --receive-pack=...` too. Write out the
    flags you mean, or keep the default (exactly this call);
  - the normalising is lexical (`.` and `..` are worked out on the text,
    and **use the target** offers the path that way too); a symlink is not
    followed, so a link inside an approved directory can point outside it.

  A pattern on a `Write`'s path still lets any content be written there.

It also keeps who added it, the reason, when it was made and when it
expires: `standing_approval_days` after (30 by default). A matching call
runs without asking, and its use is counted.

System's decisions tab lists them under **standing approvals**, the active ones
first (**show expired and revoked** shows the rest), each with a **revoke**
button. A revoked or expired one no longer matches: the next call asks
again. They live in the register's database, outside the cousin's home.

Named action categories (send-email, push-code, deploy, each with its own
allow and block lists per target) are not built yet. The standing approval
keeps a `category` field, empty for now, for them.

### The audit log

Every approval event is recorded in the register's database (table
`approval_audit`): `request`, `answer` (with the option, who, the note and
any standing approval it added), `timeout`, `cancelled` (with why),
`standing_used` and `standing_revoked`. Each event is saved together with
the change it records, so the log is in the order things happened. System's
decisions tab shows the newest events across the install under
**approvals audit**, read from there. A copy of each line goes to the
cousin's `data/approvals.jsonl` for reading by hand; the cousin can write
that file, so it is a convenience, not the record. The copy is written
just before the save: when a save fails, the copy can hold an event the
record does not, and the next request can carry the same id.

### Other lanes

The `opencode` and `tmux` lanes have no approval surface, and neither
waits. On `opencode` the policy plugin denies an `ask` tool, with a reason
that says approvals need the `sdk` runner. On `tmux` the tool is listed in
the pane's `permissions.deny`, beside `deny_tools`, so the agent CLI refuses
it with its own message, which does not mention `ask`.

### What it is not

An approval holds against an honest mistake and a model that follows its
rules. It is not a sandbox: the cousin's processes run as the same user as
the register, so a cousin that sets out to get around it can, for example
by writing `data/decisions.db` from a script.

What holds best is the answer route: with console users, it takes an
approval's answer only from a logged-in session, which a cousin cannot open
without a password.

The rest is a speed bump. The runner refuses a call that would answer a
decision from the cousin's side: a shell command that runs `cousin-decision
... answer` (quoted, behind `env` or an empty variable, or with an argument
it cannot read), posts to `/api/decisions/<id>/answer` with `curl` or
`wget`, writes `decisions.db` (a redirect, `cp` or `mv` onto it, `sqlite3`
without `-readonly`), and the same commands as the job tool's `argv` list.
A mention passes: a commit message, a `grep`, a copy of the database
elsewhere. Another interpreter or a script spells the same thing, which is
why this is not the boundary. An operator who needs more runs the cousin
as another user.

The routes are `GET /api/approvals` and
`POST /api/approvals/standing/{standing_id}/revoke`; an approval is answered
with `POST /api/decisions/{id}/answer` and its `pattern`
([console API](reference/console-api.md)).
