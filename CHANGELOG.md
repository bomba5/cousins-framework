# Changelog

The version lives in `pyproject.toml`. `cousin-version` prints it and
`cousin-version bump [major|minor|patch]` changes it. Newest first.

## 4.41.0 - 2026-12-30

### Added

- **A slow command no longer holds your message back** (`sdk`). A cousin reads a message
  that comes while it works only when every call of the running step is over. A shell
  command or an MCP tool call that runs longer than 30 seconds now moves to the
  background, where it runs on and reports its result later. `[agent]
  background_commands_after_s` and `background_tools_after_s` change that for one cousin
  or, in `config/harness.toml`, for all. With `0` a tool call never moves, and a command only
  when its own timeout runs out, as before. Both are in the console, on the
  cousin's agent panel and under System.
- **Your message says whether the cousin has read it.** Beside its time stands *waiting*,
  then *seen*, until the cousin answers. `GET /api/messages` carries it as `reading`.
- The reasoning pane shows a message where it arrived, marked *waiting* and then *seen
  after*, and a line where the cousin read it. Until now it appeared only once it was
  read. A new stream event, `folded`, carries it.

### Changed

- **A cousin answers a message that comes while it works before it goes on.** The contract
  every cousin runs under now says so. The prompt cache starts over once with it.
- The reasoning pane shows the time of a message on your device's clock, like the chat. It
  was UTC.

## 4.40.1 - 2026-12-28

### Fixed

- **An open chat reconnects too when the page wakes up with an error.** After a sleep the
  page's live stream can end with an error instead of silence. It reconnected, but did not
  tell the open chat, whose own stream could stay open and silent.

## 4.40.0 - 2026-12-28

### Added

- **A cousin's dot follows within about two seconds.** The console sent the states with
  the fleet, every 15 seconds, so a short turn could start and end unseen. A new
  `cousin-state` event on `GET /api/events` carries each change by itself.

### Fixed

- **A page no longer keeps old states when its live updates go silent.** A phone that
  slept or changed network could show every cousin as idle until the page was loaded
  again: its stream was open, without data and without an error. The page now connects
  again after 40 seconds of silence, and at once when you come back to it.

## 4.39.1 - 2026-12-28

### Changed

- The sidebar shows no grades. A grade's sign stays beside the name in the chat's header
  and on the Staff page.

## 4.39.0 - 2026-12-28

### Added

- **Teams, grades and medals.** A team has a name and a department, a grade has a sign
  beside the cousin's name, and a medal has a picture and is given by the operator with a
  motivation. You write the lists yourself: the framework ships none. All of it is for
  show: nothing reads a grade to allow something. See `docs/staff.md`.
- `cousin-staff`: a cousin reads the teams, grades and medals, and nominates another
  cousin for a medal. It never names or counts a hidden cousin.

### Changed

- **The Cousins page is now called Staff**, with the cousins by team. Its address is the
  same.
- **The sidebar's groups are the teams, one list for the whole install.** They were kept
  per console user. The first user to open the console after the upgrade brings theirs
  over, once, if there is no team yet; another user's old groups are not read any more.
  What is folded stays per user.

## 4.38.1 - 2026-12-25

### Fixed

- A turn that `opencode` ends without any answer closes `failed` with opencode's error,
  not `delivered`.
- When `opencode` compacts a session in the middle of a turn, what the model does after it
  is recorded, and its replies count for the reply gate. All of it was left out.
- A message that waited behind an interrupted turn on `opencode` is in the session once
  when it goes again, not twice.
- Two sessions of a cousin that start at the same moment both get their skills. They
  export into the same folder, and one could delete it while the other wrote.

## 4.38.0 - 2026-12-25

### Added

- **A skills repository past its approval can be approved in the console.** One commit
  made outside it stopped every skill in the repository, with no way back but by hand.
  System > skills and the inspector show the commits and their diff, and approve exactly
  what was shown.
- **The skills a dismissed cousin leaves can be removed.** System > skills marks the
  folder and removes it in one go. Until now they showed there with buttons that failed.

### Fixed

- An approval or a removal in the console commits that skill alone. A file somebody had
  staged by hand in the repository went into the commit and counted as approved.
- The console approves and removes nothing while another branch is checked out there: the
  commit landed on that branch, and the record named main.
- An approval stores exactly the files the diff showed. One that a `.gitignore` names was
  left out and then deleted with the draft, and a `.gitattributes` could change one.
- When git refuses the commit of an approval or a removal, nothing in the repository has
  changed. The files stayed changed and staged. Both are also refused during a merge.
- A commit made by hand while an approval runs is no longer approved along with it.
- An approval no longer overwrites what somebody changed by hand in the skill's folder in
  the repository. It is refused, as a removal already was.
- A skill loads exactly as it is stored. A `.gitattributes` in the repository could leave
  a file out, or fill in text the approval never showed.

## 4.37.0 - 2026-12-25

### Added

- **Side sessions on `opencode`.** `[agent.sessions]` works there as on the `sdk` kind: a
  peer or a meeting is answered in a session of its own while the primary works. Each one
  is an `opencode serve` more on the same account, about 500 MB of memory.

## 4.36.0 - 2026-12-25

### Added

- **Memory after a turn on `opencode`, as on the `sdk` kind.** What a turn concluded is
  mined, the cousin is asked whether to keep it, and a bulk of new entries is held until
  a second model has reviewed it. `[memory] review_model` is a `<provider>/<model>` there,
  and the console refuses one the cousin's account cannot run.

### Fixed

- The cost of a memory review on the `sdk` kind counts in full. Each one after the first
  counted only what it cost more than the one before.

## 4.35.0 - 2026-12-25

### Added

- **The `opencode` kind loads skills.** Each start exports the approved skills and names
  them to opencode (`shared:<name>` and so on). The stream says which ones opencode took.
- **Recall and the skills hint on `opencode`**, beside each chat message from the operator
  or a person, as on the `sdk` kind.
- **A subagent's work on `opencode` is recorded:** its tool calls are on the stream and in
  the activity log, marked with its session, and its tokens and cost count for the turn.

### Fixed

- **`opencode` read skills nobody approved.** It looks in `.claude/skills` and
  `.agents/skills`, in the cousin's home and the account's folder. That is off now, and
  only approved skills are allowed.
- **An interrupt at the first message no longer kills an `opencode` session.** opencode
  loads its providers when first asked, for some seconds, and an interrupt during that
  load broke it until the next start. The runner now has them loaded before the first
  message.
- On `opencode`, a subagent's `reply` must name its thread. Before, it went to the thread
  of the turn.
- A long subagent on `opencode` no longer counts as a silent turn.
- A skill draft's trigger test marks a prompt that got no answer as not passed, and says
  why. For a cousin on `opencode` it says that the test does not run there yet. Before, it
  started the Claude agent with the wrong account.

## 4.34.0 - 2026-12-25

### Added

- **The `opencode` kind sends pictures.** An image in a message goes to the model as a
  picture, no longer as its name alone. One too large to send is named by its path. When
  sending a picture fails, the message goes once more without it. An account with an
  `endpoint` says with `endpoint_images = true` that its model reads them.
- **`[agent] effort` works on `opencode`**, also in the console and with `cousin-spawn
  --effort`. It is sent when the model has a level of that name; if not, the stream says
  so once per start, with the levels there are.
- **`rate_limited` on `opencode`.** While opencode waits out a usage limit, the state says
  so and names the time it asks again. The turn stays open, the wait no longer counts as
  a stalled stream, and an interrupt ends it.

### Fixed

- When opencode did not answer the question for a model's context limit once, context
  pressure stayed off until the next start. The next turn asks again now.

## 4.33.2 - 2026-12-25

### Fixed

- **A Telegram bridge switched on again does not send its backlog.** It starts at the
  newest message of each thread. After weeks off it sent every old reply.
- **A dismissed cousin's folder stays gone.** An index refresh that was already queued
  made it again, with empty indexes.
- **A job start waits up to 15 s for each write to the job store**, 5 s before, and the
  `job` tool gives it the time (55 s in all, 15 s before). A stalled disk made it fail
  with "database is locked". The check for lost jobs no longer holds the store while it
  reads `/proc`.
- **The console's model check always ends.** When the console restarted during the check,
  the field stayed on "checking..." with save and cancel off.
- `rollover_at_percent` refuses `true`, `nan`, `inf` and numbers too large to be one. The
  first meant 1 %, the next two never rolled over, the last stopped with a traceback.
- The rollover reason writes tokens the same way with and without a percentage:
  `context pressure 300,000 tokens`.
- A stack dump (`SIGUSR1`) is taken again when a thread ended under it, which could
  leave the other threads out.
- Four tests that failed on a busy machine wait for the state itself, not for a clock.

### Documentation

- `docs/reference/skills.md` names the `dry-run`, `import` and `trigger-test` commands
  and the folder part of `source`.

## 4.33.1 - 2026-12-24

### Fixed

- **A reply with a bad link still arrives.** A `reply_to` id too large to be one made
  the delivery fail, and held up the cousin's other messages waiting to be put again.
- **`rollover_at_tokens` works without a context limit from opencode.** A local model
  whose account sets no `endpoint_context` never rolled over on it.
- A bad `rollover_at_tokens` or `rollover_at_percent` in `cousin.toml` stops the
  runner with the reason, exit 2. It was started again and again before.
- The runner pane's line for a turn shows the words of a reply, not the message it
  quotes.

## 4.33.0 - 2026-12-24

### Added

- **A rollover limit in tokens.** `[agent] rollover_at_tokens` (also in the console's
  agent settings, `sdk` and `opencode` runners) rolls a cousin over once its context
  holds that many tokens. A percentage is of the window the agent CLI counts against,
  and CLI 2.1.354 counts Opus against 400k, not 1M: 25 percent is 100k there. With
  both limits set, the first one reached counts.

### Changed

- The reason of a pressure rollover names the tokens and the window beside the
  percentage: `context pressure 63%, 252,143 of 400,000 tokens`.

## 4.32.2 - 2026-12-24

### Fixed

- **A cousin sees which message you reply to.** The console stored it, but the cousin
  got only the bare text of the reply. The message now comes with a line that quotes
  the one it answers, on every kind of runner. A reply sent from Telegram still
  arrives without its quote.

## 4.32.1 - 2026-12-23

### Fixed

- **An emergency handoff names a timeout as a timeout.** When the runner stood still
  for a moment just as the handoff's deadline passed, the file and the console gave
  the reason as `handoff turn failed: RunnerError: handoff deadline`. It is
  `handoff timeout` now, as for any other handoff that took too long.

## 4.32.0 - 2026-12-23

### Added

- **A standby on a machine that is not always on.** `[standby] best_effort = true`
  (`cousin-standby setup --best-effort`, and a checkbox in the console) says that
  the other machine may be off. While it is, a failed sync is no fault in health
  until the copy there is a week old. Any other failed sync is a fault as before,
  also one where that machine answers and refuses. See
  [a standby](docs/operations.md#a-standby).

### Fixed

- When the first machine died in the middle of a sync, the mirror stayed locked
  until sshd noticed, by default after more than two hours, and a promote was
  refused all that time. A sync that sends nothing for two minutes now ends.
- A `[standby]` changed by hand to another machine or folder kept the date of the
  last sync to the old one.
- A sync opens its own ssh connection. One shared through `ControlMaster` hangs
  after the other machine slept.

## 4.31.1 - 2026-12-23

### Fixed

- **An embedded cousin's late `done` gets its answer in the next turn too.** After a
  turn that a person's interrupt or a time limit had ended, a `done` that came once
  the next turn had begun was answered `409`, as if its messages came again. They do
  not, and it now answers `{"ok": true}`, as the
  [hive API](docs/reference/hive-api.md#embedded-cousins) says.
- A program that speaks about a turn without having asked `next` for it now has that
  turn: its time limits run, and losing the program counts.

## 4.31.0 - 2026-12-23

### Added

- **A cousin inside your own program.** The new runner kind `embedded` is a
  regular cousin (home, memory, tools, chat, loops, handoffs) whose model runs
  in a program on any machine. The program calls out over the hive with a key of
  its own and takes one turn at a time. A restart of either side loses no message,
  and a program that comes back goes on in its session. `templates/embed/cousin_embed.py`
  is that program with Claude through the Agent SDK, on its machine's own login,
  and the library to put a cousin in yours, with any model. The console has the
  lane in the spawn dialog and the key, the state and the file in the cousin's
  app panel. See [runners](docs/reference/runners.md#the-embedded-kind) and, for
  the protocol, the [hive API](docs/reference/hive-api.md#embedded-cousins).
- Hive tokens have a third scope, `embed`: one cousin's program, and no other
  hive route. A dismissed cousin's key ends with it.

## 4.30.0 - 2026-12-23

### Added

- **A standby on another machine.** `cousin-standby setup <slug> <user@host>`
  keeps a mirror of a cousin there over ssh, synced every 15 minutes by the
  loops daemon, and lays the framework down beside it. When this machine is
  gone, `standby.py promote <slug>` on that one brings the cousin up as of the
  last sync. `cousin-standby handover <slug>` does the planned move and loses
  nothing. Only what changed is sent, and a damaged mirror is sent again. A
  promoted standby is a fence: the original asks at every sync and start, and
  stays stopped. A promote survives a closed terminal, and one that was killed
  is taken up by the next. The mirror is files, no cousin, so it cannot start by accident.
  Secrets stay behind and are named, unless `secrets = true`. The console has
  it on the System page's backup tab, and
  [operations](docs/operations.md#a-standby) has the steps.
- `cousin-import --replace` sets a stopped cousin's old home aside, under
  `data/replaced/`, and takes the file's.

### Changed

- An imported cousin drops its `[standby]` table: that mirror is the original's.
- An import that was killed leaves nothing for good: the next one of that cousin
  clears the folder it unpacked in.

## 4.29.1 - 2026-12-23

### Fixed

- **Recall answers in time.** A recall has 4 seconds, and it spent them
  bringing the search index up to date: one call to the embedding service for
  each thing written since the last lookup. On one install a third of all
  recalls ran out of time. A recall now searches the index as it stands, and
  the loops daemon keeps that up to date, also after the embedding service was
  down. In a memory of more than
  1,000 chunks it scores only the likeliest 1,000, which took a warm lookup
  over 11,000 chunks from 2 to 3 seconds down to 0.4. The memory tool's search still
  updates the index first and compares everything.

## 4.29.0 - 2026-12-23

### Added

- **A cousin as one file.** `cousin-export <slug>` writes the framework and the
  cousin's home into one file. On another machine `python3 <file>` installs
  both, or adds the cousin to an install that is there (`cousin-import`). The
  cousin may keep running while the file is written. Its secrets are named and
  left out, unless `--with-secrets` carries them encrypted; a rule decides what
  is one, so read the report. The login and the approved skills never travel. The
  imported cousin is held until you start it, so two live copies never answer at
  once, and it is told that it was moved. An import that fails is undone.
  `cousin.toml` `[export]` says what to carry or leave out for good. The
  console's System page has it under the backup tab, and
  [operations](docs/operations.md#move-a-cousin) has the steps.

## 4.28.4 - 2026-12-22

### Fixed

- **A stopped cousin's start button is lined up.** It followed the text in the
  bar under the chat. It now stands at the right edge, under the toolbar's
  buttons, also when a long name puts it on a line of its own.

## 4.28.3 - 2026-12-22

### Fixed

- **Two processes can create a cousin's chat file at the same moment.** One of
  them failed at once with "database is locked", and what it was about to write
  was lost. A test run lost a notice to the operator that way; no real cousin is
  known to have lost one. The second one now waits. The log of tool calls and
  the requests to the loops daemon had the same gap.
- **The chat's error line stays.** A refused send, a picture too large or a
  missing microphone was wiped by the next refresh, within 3.5 seconds. It now
  stays until you send, record, empty the box or change what is attached. When
  the refresh itself fails meanwhile, the line says both.

## 4.28.2 - 2026-12-22

### Fixed

- **A picture still loading when you press send goes with the message.** Send
  took the pictures read so far and then emptied the box, so one that finished
  loading meanwhile was lost without a word. Every picture now has its place in
  the box from the pick on, in the order you picked them, and send waits for
  it. Taking it out with the x lets the message go without it.
- **A picture that cannot be read says so.** It never showed up in the box. It
  now stays there, marked "not read", until you take it out.
- **A voice message sent right after stop goes out.** It had the same gap while
  the recording was read.

## 4.28.1 - 2026-12-22

### Fixed

- **A cousin held by a usage limit no longer reads as idle.** When background
  work or a handoff met the limit, the runner held every message until the
  reset, for up to 23 hours, and its state said `idle`: the overview showed it
  as fine and left it out of the cousins that wait. It now says `rate_limited`
  with the reset time.
- **Background work goes on during a usage limit, and the stop button reaches
  it.** When a turn had met the limit, nothing read the agent CLI until the
  reset. The stop button did nothing to background work, and then stopped
  whatever ran by then.
- **A reset time that makes no sense no longer holds a cousin for good.** One in
  milliseconds meant a wait of some 50,000 years, and no message about the
  limit. The cousin now tries again after a minute, and you are told.
- **An open decision shows during a usage limit.** The overview said only "rate
  limited", and not that the cousin waits on you.
- **A bare failure is no longer remembered as a conclusion.** The miner that
  keeps sentences from a cousin's turns stored "tool X does not work" as
  something the cousin had concluded. With no reason and no fix in the sentence
  it is now a hypothesis, as the memory rubric asks.
- **A test gives a loaded host more time.** The test of a message folded into a
  stopped turn gave up after 10 s, and names what it saw when it fails.

## 4.28.0 - 2026-12-22

### Added

- **What a cousin learned keeps its details through a handoff.** A `learned`
  item in the `handoff` tool now takes `scope`, `valid_until` and
  `derived_from`, like `remember` does. An item with one of them was refused,
  and the whole handoff with it. An item that cannot be stored now never costs
  the rest of the handoff.

### Fixed

- **`derived_from` takes `raw:` before a path.** `search` prints
  `memory/raw/<file>#<line>` and a recall line `raw:<file>#<line>`. The two
  joined, `raw:memory/raw/<file>#<line>`, were refused.
- **`valid_until` past the calendar says so.** `9999-12-31`, written for "no
  end", ended in a bare `OverflowError`. Leave the field out for a fact with no
  end.

## 4.27.2 - 2026-12-22

### Fixed

- **`cousin-upgrade --switch` works in a venv made by uv.** Such a venv has no
  pip, so the switch moved the checkout, failed at the install and restarted
  nothing. It now installs with `uv pip install`. With no uv on `PATH` either,
  it is refused before anything moves. The switch runs the code you upgrade
  from, so the first upgrade it helps is the one after this release.
- **A failed install shows the command that failed,** so you can run it by hand.
  It is quoted for the shell, in the plan and the rollback too: with `--deps`,
  zsh refused the brackets in `-e <checkout>[mcp,sdk]`.

## 4.27.1 - 2026-12-22

### Fixed

- **A cousin whose reply the safety filter stopped answers again.** With no
  fallback model to take over, every later message in that session was stopped
  too, a restart did not help, and nothing in the chat said why. The runner now
  starts a new session at the end of that turn, at most twice in an hour
  together with those off a fallback model. Only on the `sdk` runner.
- **The chat says when the filter left a message without an answer.** One
  line says that a new session starts, or when the next one can, and that the
  message is not sent again. It also comes when the fallback model took over
  and failed.

## 4.27.0 - 2026-12-22

### Added

- **Open decisions are pinned in the chat of the cousin that asked.** They
  sit in a strip above the message box and are answered there, held tool
  calls included. A click closes the strip while you read, and a new question
  opens it again. It shows in the operator's own chat with the cousin, never in
  another person's. When a question comes or goes, the buttons take no click
  for a second, so an answer never lands on the card that slid under the
  pointer. An amber `? 2` beside a cousin's name in the sidebar counts what it
  waits on, also while it works on something else.
- **Decisions have a history you can search.** System has a decisions tab:
  a search over questions, reasons, options, answers and `#id`, with a
  cousin and a status to filter by. `GET /api/decisions` takes `cousin`,
  `q`, `owed`, `limit` and `offset`, and answers `total` and `owed` too.
- **A stopped cousin's chat opens.** It is greyed out, with its history to
  read and a start button in place of the message box. From the sidebar and
  from Overview. A short restart leaves the message box where it is.

### Changed

- **The Decisions page is gone from the sidebar.** Its old address opens
  System's decisions tab. There, open decisions are links to their chats;
  only those of a cousin with no chat are answered in the tab.

## 4.26.0 - 2026-12-22

### Added

- **A session can start without what the agent CLI brings along.** Three
  new `[agent]` keys for cousins on the `sdk` runner: `connectors` (the
  claude.ai connectors of the login), `bundled_skills` (the skills the CLI
  ships with) and `tools_off` (tools left out by name). Each is set for the
  whole install in `config/harness.toml` or for one cousin in its
  `cousin.toml`, and the console has both: system, agent defaults, and the
  cousin's agent settings. With all of it off a bare session starts at
  about 10,400 tokens instead of 21,000, and every call reads that part
  again. Nothing changes until you set one. The runner's head stream event
  says what a running cousin started without.

### Fixed

- **A cousin with a session of its own for some threads starts again.** With
  `[agent.sessions]` set, the runner died at start: it looked for the
  install's directory on an object that did not have it.
- **A wrong value no longer takes the cousin's agent panel down.** A plain
  string where a list belongs (`env_allow`, `env_secrets`) left an error in
  place of the whole panel, with the reason and the unset button gone too.
- **Unset shows what you go back to.** After a click on unset, a checkbox
  and a list show the default, not "false" or an empty list.

## 4.25.0 - 2026-12-22

### Added

- **A cousin moved to a fallback model comes back by itself.** When the
  safety filter stops a reply, the agent CLI answers with another model and
  keeps the whole session on it. A cousin whose account has no allowance
  for that model then failed every turn until somebody flipped it, and any
  other went on as the wrong model for hours. The runner now asks for the
  handoff at the end of that turn and starts a new session on the cousin's
  own model, at most twice in an hour. The stopped message is not sent
  again. A usage limit of the fallback model alone does not hold this back;
  a limit of the whole account does. Only cousins on the `sdk` runner are
  moved this way.
- **The runner pane says what happened.** One line each for a stopped
  reply and the model the session moved to, for a new session held back by
  the limit of two, and for the switch back before the handoff. The
  stream's `model_refusal_fallback` event names both models and the
  category, never the text.

### Fixed

- **A usage limit names the model it refused.** On a session moved to a
  fallback model, the notice in the chat named the cousin's own model.

## 4.24.1 - 2026-12-22

### Fixed

- **A message is not answered twice when a side session ends.** A side
  session that ended while another process held the inbox left the message
  it had just answered marked as in progress, and the next one answered it
  again. A message whose answer is on record is closed now.
- **A message put back in the inbox shows as waiting.** While a cousin
  waited for a login or for a usage limit to reset, a message it had put
  back on a busy inbox still read as in progress, for as long as the wait
  took.
- **A message over the daily cost cap keeps its memory recall.** The note
  about the cap took the place where recall goes, so the cousin answered
  without it. The note has a line of its own now.
- **A usage limit without a reset time is told again.** Its notice held for
  as long as events kept coming, so a new stop days later could go untold.
  It holds for 6 hours now.

## 4.24.0 - 2026-12-22

### Added

- **You are told when an account reaches its usage limit.** Its cousins
  went quiet until the reset, for up to a day, and nothing said why. The
  first one it stops now writes one chat message with the reset time, and
  the overview names the account and the cousins that wait. Only cousins
  on the `sdk` runner report a limit.
- **The usage bar is the account's.** It was shown only on the cousin that
  had last heard of the limit, and it lost its number as soon as the
  warning ended. Every cousin on the account shows it now, with the last
  number seen, and so does the accounts page.

### Fixed

- **A message that waited says so.** A cousin read a message or a schedule
  that had been in its inbox for hours as if it had just come in. After 10
  minutes or more it now carries a note with the time it came in.

## 4.23.3 - 2026-12-22

### Fixed

- **A new session sees every part of its memory.** The first parts of the
  start packet's memory section used up its room, so the later ones were
  an empty heading and "40 more not shown". The parts share the room now,
  and the list of recent memories leaves out what a part above it already
  shows.
- **A long list of open loops no longer hides where the work stands.**
  The handoff's position has its place beside the list, like its next
  action already did.
- **A start packet that is too long is cut by what it is over, not more.**
  The memory section went down to its minimum even when a small cut was
  enough, with up to a fifth of the packet left unused.

## 4.23.2 - 2026-12-22

### Fixed

- **The tokens view no longer counts new lines twice.** When a page and
  the console's own poller read a cousin's transcript at the same moment,
  both added the new lines, and the day's total could be wrong, sometimes
  until the console restarted. One reads at a time now. Cousins on the
  `sdk` and `opencode` runners were never affected.
- **The approvals audit keeps the order things happened in.** An approval
  answered the moment it was asked could be logged as answered first,
  asked second. Every approval event is now saved in one step with the
  change it records, and the cousin's own copy (`data/approvals.jsonl`)
  follows the same order.

## 4.23.1 - 2026-12-22

### Fixed

- **A redirect no longer takes a key to another host.** A request with a
  bearer key followed a redirect with the key still on it, wherever it
  pointed: the media providers (the request itself and a `data[0].url`
  answer), `[transcribe]`, the check of an OpenRouter key, the hive
  client, the console's calls to a hive node and a node's calls to the
  queen. The key now stays on the origin it is for; a redirect inside
  that origin still carries it. A node gets this with runtime 0.3.1:
  [update it](docs/remote-cousins.md#update-rotate-remove) on each one.

## 4.23.0 - 2026-12-22

### Added

- **Each user sets the languages they speak.** Settings has a "voice
  messages" panel, kept per login (`GET` and `POST /api/prefs/speech`). A
  voice message, in the console's chat or as a Telegram voice note, is
  then transcribed in one of those languages instead of any: one is sent
  as `language`, several as `languages` (`it,en,da`), which the provider
  has to know. With none set nothing changes.

## 4.22.0 - 2026-12-22

### Added

- **A message to a stopped cousin says so.** `cousin-chat send` and the
  `send` tool still store it and answer `ok`, now with a `note`: since
  when the cousin is stopped, or that its runner is not up, and that the
  message waits unread. `cousin-chat list` marks a cousin a stop holds
  down `STOPPED (since ...)`.

### Changed

- **The state digest has room for the whole handoff.** The Active State
  layer goes from 1500 to 3000 tokens (floor 500 to 1000), the
  handoff's block from 1500 to 3000 characters and the digest's ceiling
  from 8000 to 9000 tokens.
- **A run of thinking is one stream event, then one every 10 s.** The
  CLI sends an empty `thinking_tokens` message per chunk, and each was a
  line of `data/stream/*.jsonl`: four lines of five. The console's
  "thinking" line is unchanged.

### Fixed

- **A busy inbox no longer fails the live turn** (`sdk`, `opencode`). A
  running turn looks for messages to fold in and for an interrupt; when
  another process held `inbox.db` past the busy timeout, that look
  failed the whole turn: its messages were closed `failed` and its tool
  call was cut. A look now waits 1 s for the store, is given up and
  tried again 2 s later, and the turn goes on. On the `sdk` lane it runs
  off the event loop, so the reader and the hooks keep running
  meanwhile.
- **A row closed while the inbox is busy is not lost** (`sdk`,
  `opencode`). Closing a turn's messages, or putting them back, failed
  the turn in the same way. The runner now keeps that write and lands it
  before its next claim, or at its stop.
- **A message that arrived while a look waited is not silence.** After
  such a wait the turn could fail with `no message for 600.0s` although
  the stream had spoken.
- **A row that waits for the next turn costs no writes.** Every look of
  a running turn claimed the waiting job, loop or schedule row and
  handed it back: two commits, five times a second, until the turn
  ended. A turn now claims only what folds, and a look that finds
  nothing takes no write lock.
- **The next session sees the handoff's next action.** The digest quoted
  `data/handoff.md` from its title on and stopped at the first paragraph
  that did not fit, so a long position dropped the next action. The next
  action now comes first and is always there, cut with a note past 1200
  characters; a position whose first paragraph is too long for the room
  left is cut with a note too, not dropped; the title and `degraded_state: false` are left out.

## 4.21.0 - 2026-12-21

### Added

- **Claude Opus 5.6 and Sonnet 5.6.** `claude-opus-5-6` and
  `claude-sonnet-5-6` join the model catalogue (`DEFAULT_MODELS` and the
  harness lock's `[models] claude`), so the spawn dialog and the cousin
  settings offer them. `claude-opus-5-6` is now the first entry, the
  fallback default for a cousin whose `[agent]` names no model; a cousin
  with a model set keeps it. Both ids answered a live turn on the new
  bundled CLI.

### Changed

- **The Agent SDK moves to 0.2.201** (bundled Claude Code CLI 2.1.354,
  from 0.2.180 and 2.1.321): `pyproject.toml`'s `sdk` extra,
  `docker/requirements.txt` and `config/harness.lock.toml`. A runner
  started on the old wheel reports the mismatch in its `harness` event
  until the install is upgraded.

## 4.20.0 - 2026-12-20

### Added

- **The console serves https itself.** `config/console.toml [tls]`
  names a certificate chain and key under the root and a port: the
  console then runs a second listener there, the same pages and routes
  (the live events stream too) over TLS 1.2 or later, with
  `Strict-Transport-Security: max-age=31536000` and a `Secure` session
  cookie. Browsers allow microphone recording only in a secure context,
  so this is what voice messages from a phone need. Plain http stays
  for local tools; with `redirect_http = true` a client that is not
  loopback gets a `308` to the https URL (`/hive/` and `/peer/` are
  never redirected). `--tls-cert`, `--tls-key` and `--tls-port`
  override the file. No file, or no `[tls]`: nothing changes. A pair
  that does not load stops the start with the reason. See
  [console](docs/console.md#https).
- **Certificate renewal without a restart.** The console re-reads the
  cert and key when their files change (checked about every 60 s, or at
  once on a `SIGHUP`); new connections get the new certificate. A new
  pair that does not load keeps the old one serving and logs why.
- **console.toml in System.** The install config tab edits
  `console.toml` (a pair that does not load is refused) and shows what
  the running console serves: the certificate's names, expiry, whether
  the key matches, the last reload and its error. Never key material.
## 4.19.0 - 2026-12-20

### Added

- **Several pictures in one chat message.** The console's composer takes
  up to 10 pictures at once (pick several, paste several, drop several),
  shown as a strip of thumbnails, each removable. The send carries them
  as `images: [...]`; one picture still goes as `image`, as before, and
  both together is `400`. They are saved as `chat/inbound/<id>.<ext>`
  and `<id>.<n>.<ext>`, delivered as one image each in order (and
  redelivered and removed the same way), and the history shows them side
  by side, each opening the viewer. History rows with several files carry
  `attachments: [{url, kind}, ...]` beside `attachment`, the first.
- **Voice messages from the console.** A microphone button in the chat
  composer records one (the browser's MediaRecorder, Opus in WebM where
  it can, up to 5 minutes), with a preview to play or discard before it
  goes, alone or with text and pictures. The send carries it as
  `audio: "data:audio/...;base64,..."` (webm, ogg, mp4, mpeg or wav, at
  most 15 MB, `413` over). It is transcribed through `[transcribe]`
  before it is stored: the cousin gets, and the history shows under the
  player, `[voice message] <transcript>` after any typed text, or
  `[voice message, not transcribed: <reason>]` without a provider or when
  it fails. The audio is saved as `chat/inbound/<id>.voice.<ext>` and
  attached either way. See [chat.md](docs/chat.md#in-the-console).

### Changed

- `transcribe()` takes the cousin it transcribes for (`slug`), so a
  per-cousin `{cousin}` key file works from the console as well.
- `cousin-chat-import` moves a renumbered message's later pictures and
  voice file with it.

## 4.18.0 - 2026-12-20

### Added

- **Named media providers.** Besides its default (`[image]`), a media
  kind can declare named alternatives, `[image.providers.<name>]` (also
  for voice and video). `cousin-image`, `cousin-voice` and
  `cousin-video` take `--provider <name>` on `gen` and `chat`. An
  undeclared name is refused and nothing is sent: never a fall back to
  the default. The console's media panel lists, adds, edits and removes
  named providers and their keys. See [media.md](docs/media.md).
- **OpenAI-style media answers.** A provider may answer with
  `application/json` as the OpenAI images API does: `data[0].b64_json`
  is decoded, `data[0].url` is fetched (with the key only on the
  provider's own origin). Raw bytes still work as before. A refusal now
  names the provider's own reason.
- **A media key per cousin.** A media `key_file` may hold `{cousin}`:
  each call sends the calling cousin's own key, for a provider that
  keeps one key per caller. A missing file sends no key, never another
  cousin's. The console shows which cousins have theirs.
- **A key for an opencode endpoint account.** `kind = "opencode"` with
  `endpoint` takes an optional `secret_file`: the endpoint's key, which
  opencode reads from the file itself (the rendered config holds only a
  `{file:...}` reference). Without the file the account is not logged
  in; the console's Accounts page saves it. See
  [configuration.md](docs/configuration.md).

## 4.17.0 - 2026-12-13

### Added

- **Search your own chat history.** The memory tool's `search` (and
  `cousin-memory search --collection chat`) gains a `chat` collection
  over the cousin's own threads, kept in a full-text index in
  `data/chat-search.db` that follows `chat.db` and the inbox. Hits give
  thread, sender, time and a short snippet; `around` reads the few
  messages around a hit. People's threads stay private: a person's turn
  sees only that person's thread, operator, loop and system turns see
  no person or channel threads unless `[chat_search]
  operator_sees_persons = true`, and between turns nothing comes back
  while a runner is running. Ranking uses only the threads the turn may
  see and shows no scores; operator and person threads come first. The
  console's memory explorer searches it too. Existing homes need their
  registry synced (`cousin-upgrade --apply-homes`) before the new
  collection is accepted. See [memory.md](docs/memory.md).

## 4.16.0 - 2026-12-13

### Added

- **Approvals: `ask` rules ask the operator.** On the `sdk` runner a
  `policy.toml` `ask` rule no longer acts as a deny. The call opens an
  approval on the Decisions page and the turn waits in
  `waiting_permission`: approve once, deny with a note, or approve and
  remember. A timeout (`ask_timeout_s`, 900 by default) is a deny with
  the reason given to the model, and a stop, a flip or an interrupt ends
  the wait as a deny. Only a logged-in console user can answer an
  approval; with no console users, approvals cannot be answered and
  every `ask` call is denied at its deadline. `cousin-decision answer`
  refuses approvals. A standing approval (`standing_approval_days`, 30
  by default) covers the exact call that was approved unless the
  operator widens it to a pattern over the target; it is keyed on the
  cousin's home and can be revoked from the console. Every request,
  answer, timeout and use is kept in an audit table in the decision
  register. See [decisions.md](docs/decisions.md#approvals).

### Changed

- **`ask` on the tmux lane is now a deny.** It used to be left out of
  the tmux CLI's settings, so the tool ran without asking; it is now
  written into `permissions.deny`. The opencode lane still denies with
  "approvals need the sdk runner".

## 4.15.0 - 2026-12-13

### Added

- **A written memory rubric.** One set of rules for what a memory may
  say and at which truth level now goes into every prompt that decides
  what gets kept: the review gate, dreaming, memory proposals and the
  handoff request. Save only what the conversation or a tool showed; no
  guessed traits; dead ends are not lessons; one claim per topic;
  operator level needs the operator's cite; uncertain claims are
  hypotheses. The review gate drops an entry only when its own line
  shows the break, otherwise it keeps it and names the rule. None of
  this text is in the system prompt or a tool description, so the
  cached prefix is unchanged. See
  [memory.md](docs/memory.md#what-gets-saved).

### Changed

- **The emergency handoff quotes the operator.** When a cousin ends
  without its own handoff, the fallback now quotes the operator's last
  three delivered chat messages, read from the inbox store (operator
  thread, chat source, the configured operator as sender), ahead of the
  transcript tail. Nothing is taken from transcript text, so a header
  written inside another message cannot pass as the operator's.

## 4.14.0 - 2026-12-13

### Added

- **Monitor loops.** A `[[loops]]` entry may name a `monitor` script, a
  file under the cousin's home, with an optional `monitor_timeout`
  (60 s by default). When the loop is due, the loops daemon runs the
  script first and hashes its output. The same output as last time
  delivers nothing and is logged as `no_change`; changed output, or the
  first run, delivers the loop's prompt with a `MONITOR CHANGE
  DETECTED` block holding the diff. A failed run (non-zero exit,
  timeout, missing or non-executable file) is an error, never a change,
  and is retried within five minutes. The script gets a small
  environment, and a cousin whose `policy.toml` would not let it run the
  script through Bash cannot have one. The console's loops tab sets the
  script and shows the last result. See
  [jobs-and-loops.md](docs/jobs-and-loops.md#monitor-loops).

## 4.13.0 - 2026-12-08

### Added

- **A tool's live channel into the running turn (`cousin-channel`).** A
  tool a cousin runs that talks with someone on its behalf (a game, a
  companion's page) posts each line with `cousin-channel post <name>
  <text>`: a `channel:<name>` chat row in the cousin's own inbox, folded
  into the turn already running and ranked with an operator's chat at a
  turn boundary. Before, such a tool could only leave a trigger file for
  the loop daemon, picked up on its 30 s tick and run as a turn of its
  own after the one in progress, so a quick answer from the player
  reached the cousin up to a minute late. `reply` refuses a channel
  thread (the cousin answers with the tool), and no reply or peer gate
  runs for it. The contract's thread list names `channel:<name>`.

## 4.12.0 - 2026-11-28

### Changed

- **The state digest never cuts an entry in the middle.** Every layer
  (active state, tool trace, memories, shared index) now gives way the
  way the calibration did: whole entries are left out from the end and
  the block closes with `- ... N more not shown (<where>)`, naming the
  file or command that has the rest. Before, those layers were sliced
  mid-text with `(truncated, <layer>, budget hit)`, so a fresh session
  lost the tail of its memories without knowing what or where. The
  handoff keeps its first paragraph beside a long list of open loops,
  and recent raw memory is listed newest first.

## 4.11.1 - 2026-11-23

### Fixed

- **The plain-language check reads a chat message as a message.** A
  `reply` or `send` that opens with `---` was read as YAML front matter,
  so everything up to the next `---` went unchecked and unfixed; a message
  is now checked whole (files keep their front matter skip).
- **Indented code is code.** A block indented four spaces or a tab, after
  a blank line and outside a list, is skipped like a fenced one; in the
  `fix` reply mode it was being "fixed". A list item's indented
  continuation is still prose.
- **The `send` tool no longer promises "verbatim".** The shipped
  registry's `text` description now says the `fix` reply mode fixes what
  it can first.

## 4.11.0 - 2026-11-23

### Added

- **Per-cousin secret variables.** `[agent] env_secrets` (the `sdk`
  kind) names variables whose values live in the cousin's own
  `.secrets/env/<NAME>` (0600). The runner reads them at start and adds
  them to the agent CLI's environment only, so a `${NAME}` in that
  cousin's `.mcp.json` reaches its server while the value stays out of
  `.mcp.json`, the supervisor's environment and every other cousin. A
  listed name without its value file is refused where it is set, and the
  runner refuses to start without it (exit 2, naming the file). Names the
  framework sets itself (account variables, `CLAUDE*`, `ANTHROPIC*`,
  `COUSIN_*`, `PATH` and the like) are refused.
- **The console writes the values.** The agent settings show one
  write-only box per listed name (`POST /api/cousins/<slug>/env-secrets/<NAME>`,
  a logged-in user, audited without the value), and a value file no name
  lists can be removed (`DELETE`, refused while listed). The MCP page no
  longer flags a `${NAME}` the cousin's `env_secrets` lists as unset.

## 4.10.0 - 2026-11-23

### Added

- **A decision register.** A cousin puts a question that is the
  operator's to answer into the new `decision` tool (`ask`, `list`,
  `withdraw`; CLI `cousin-decision`), one question per call, with its
  options and a recommendation. The console's new Decisions page lists
  the open ones of every cousin; the operator answers with an option or
  a note. The answer becomes an operator-level memory in the asking
  cousin's home, with a cite, and comes back to the cousin as a turn on
  the operator's thread (source `decision`, operator-chat priority, never
  folded into a running turn). Store: `data/decisions.db`. See
  `docs/decisions.md`.
- **Grouped decisions.** Questions asked with one group come back as one
  turn, once every one is settled and the newest is at least 60 s old.
- **Nothing is lost or sent twice.** The answer is recorded first; the
  memory and the turn are each claimed under a lease, and a failed one is
  retried by the console's event poller or at once with
  `POST /api/decisions/redeliver`. The page shows "memory not written" or
  "turn not delivered" for rows still owed.
- **The fleet shows "needs you"** for a running cousin with open
  decisions, with the count (and the skill stop, when there is one) in the
  tooltip.
- **Skill stop points.** A skill's `metadata.stops` names the points where
  it waits for the operator (`cousin-skill draft --stops`, the `skill`
  tool's `stops`). The exported copy tells the cousin to ask its questions
  there with the decision tool and end the turn; they form one group per
  run of the skill, titled "skill X, stop Y" in the console.

### Changed

- **The stdio lane passes a long-flag tool argument as `--flag=value`.** A
  value that starts with `-` no longer fails as an unknown flag. Only an
  option whose flag starts with `--` takes this form; a short flag (`-n`)
  still goes as two elements, so a CLI an install registered sees no change
  there.
- The cousin contract has one more paragraph (on the decision tool), so
  each cousin's cached prompt prefix changes once.

## 4.9.0 - 2026-11-23

### Added

- **A plain-language check.** `cousin-lint` checks Markdown text for em
  dashes, sentences over a length limit (20 words for steps, 25 for
  descriptions), banned words, words a glossary says not to use, and
  (as a note only) the passive voice. It skips code, URLs, link targets
  and HTML comments, prints `path:line:col rule message`, and with
  `--fix` replaces the em dashes it can fix safely. Limits, rules and the
  banned list live in `config/plain-language.toml`. See
  `docs/plain-language.md`.
- **The check on what a cousin sends.** `cousin.toml`
  `[plain_language] reply = "off" | "note" | "fix"` (default off) runs it
  on `reply`, on `send` to a peer and on `cousin-reply`: `note` shows the
  findings to the cousin in the tool's result, `fix` also replaces em
  dashes before the text goes out. It never blocks a message, and texts
  over 64,000 characters are not checked.
- **A glossary from the code.** `cousin-glossary terms` lists the most
  used terms of a repository (code and docs counted apart),
  `cousin-glossary groups` counts each glossary entry against its
  do-not-use words and flags an entry whose preferred term is not the one
  the code uses most, and `cousin-glossary derive` writes the glossary as
  a table (Term, Meaning, Do not use, Uses). `cousin-lint` reads that
  table, or the `### term` format of `docs/glossary.md`.
- **A Language page in the console.** Check a text, see the findings and
  the fixed text, edit the limits and the banned words (saving rewrites
  the file, so its comments go), find terms and check glossary groups for
  a path inside the install, a cousin's home or the framework checkout.
  The inspector sets each cousin's `reply` mode.

## 4.8.3 - 2026-11-22

### Fixed

- **4.8.2's check never saw a changed tool.** It took the servers' tools
  from the agent CLI's MCP status, which (measured on CLI 2.1.321) names
  each tool and its annotations but carries no description and no input
  schema, so a reworded tool or a new parameter still never reached a
  restarted cousin. The runner now starts each of the cousin's own MCP
  servers once more, as the CLI does, lists every tool's name,
  description, input schema and annotations itself, and records that per
  session (`data/runner-served.json`, format 2), `${NAME}` expanded as
  the CLI expands it. A server it cannot list in 20 s, or one that holds
  a resource only one instance can, is left out and never rolls anything.
- **A session that was already stale gets fresh tools.** A resumed
  session with own MCP servers and no record of its own (one from before
  the check, or from 4.8.2) cannot say what it loaded, so it rolls over
  once, as a missing prompt record already did. Expect one rollover per
  cousin with own servers at its first restart on this version.
- **A late listing no longer overwrites the next session's record.** A
  slow listing for a session that was rolled over since is dropped, and
  every write goes through a temp file of its own.

## 4.8.2 - 2026-11-22

### Fixed

- **A resumed session gets an MCP server's new tools.** The agent CLI
  records the tool definitions on a session's first request and sends
  that record on every resume. The runner rolled a resume over when its
  fingerprint moved, but that fingerprint counts `.mcp.json` as text, so
  new code behind the same server line (a new parameter, a reworded tool)
  never reached the cousin: after a restart it still saw the old tool.
  The runner now asks the CLI what each connected server serves (each
  tool's name, description and annotations), records it per session in
  `data/runner-served.json`, and rolls a resume over when a server's
  tools moved. The CLI reports no input schema, so a parameter added
  without a word in the description still goes unseen.

## 4.8.1 - 2026-11-11

### Fixed

- **A Claude account's model list follows a harness upgrade.** The
  cached list (`data/models/<account>.json`) was fetched again only once
  it was a day old, so after an upgrade the agent panel could offer the
  old agent CLI's list for up to a day, without a model the new CLI
  runs. The cache now records the CLI version whose list it is, and a
  list from another CLI is fetched again the next time a view asks.
- **The agent panel re-reads the model list when a background fetch
  ends.** Opening the panel starts the fetch of a stale list, but the
  panel kept showing the list from before it. Every fetch the console
  starts on its own is now announced as `accounts-change` `models`, and
  the panel reloads its suggestions, keeping a draft.
- **The inspector's model edit waits for the model check.** Saving a new
  model on a runner cousin answers 202 while one model turn checks it.
  The fleet inspector read that answer as a finished save without a
  value: the field went back to the old model, and a check that failed
  never showed why. It now waits for the check ("checking..."), then
  shows the new model with the restart hint, or the check's own error.
- **A failed console operation leaves its reason in the console log.**
  An operation lives only in the console's memory, and the next one on
  the cousin replaces it. One that ended with a refusal or an operation
  error (not a crash, which was already logged) left no trace once it
  was gone.
- The `docker/image-size.sh` example line shows the 4.8.0 budget
  (300.0 MB) instead of the old 240.0 MB.

## 4.8.0 - 2026-11-09

### Added

- **Claude Fable 5.2 in the model catalogue** (`claude-fable-5-2`), so
  the spawn dialog and the console's model picker offer it. Fable 5.1
  stays listed, since Anthropic still serves it. There is no `[1m]`
  variant, as with 5.1: the 1M context window is Fable's default.

### Changed

- **The harness moves to the Agent SDK 0.2.180, which bundles Claude Code
  2.1.321.** The live matrix passes on the new pair, every catalogue
  model included, and a direct turn on `claude-fable-5-2` reports that
  model at init and on the reply. The image's lock was re-resolved with
  it (starlette 1.10.0, sse-starlette 3.7.0, httpx2 2.16.0 and a few
  patch releases ride along).
- **The image budgets grow by 60 MB, to 300 MB and 240 MB slim.** The
  0.2.180 wheel is 152 MB against 0.2.166's 113 MB, all of it the
  bundled Claude CLI, which put the compressed image at 280.0 MB and the
  slim one at 218.4 MB, over the old 240 MB and 180 MB.

## 4.7.1 - 2026-11-08

### Fixed

- **Sonnet cousins call the shell by its right name.** A Sonnet model
  sometimes called the shell tool `bash`, lowercase, or by a placeholder
  name, right after a thinking block, and the CLI refused the call: 41
  of the tool faults log's `unknown_tool` rows in three days, none on
  Opus. The contract on the SDK lane and in the tmux pane now says
  shell commands run through `Bash`, with its capital B, and on the SDK
  lane a `SubagentStart` hook opens every subagent with the same line,
  since a subagent never sees the contract. The opencode lane, whose shell tool
  is lowercase, is unchanged. The contract's bytes move once, so each
  `sdk` cousin starts one cold prompt cache at its next start.

## 4.7.0 - 2026-11-05

### Added

- **The reasoning pane shows a summary of the reasoning.** An `sdk`
  cousin's thinking blocks used to come back empty, apart from short
  notes between tool calls. A new `[agent] thinking_display` setting
  asks for summaries, and `summarized` is now the default. Anthropic
  bills the same either way. Set it to `omitted` for the notes alone,
  for the install on the System page's agent defaults tab or for one
  cousin in its inspector. A foreground subagent's thinking shows too,
  and reads as the cousin's own in the pane. An `openrouter` account
  keeps the CLI's own display.

## 4.6.1 - 2026-11-05

### Fixed

- **The tool faults tab leaves out a cousin it cannot check.** A cousin
  whose `[skills] repos` list does not parse may still load the private
  repository, so it no longer shows on the tab.

## 4.6.0 - 2026-11-05

### Added

- **A log of failed and odd tool calls.** The `sdk` kind now writes one
  row to `data/tool-faults.jsonl` for each tool name that does not
  exist, each ToolSearch call sent under another tool's name, each call
  refused by its schema, each other failed call and each foreground
  shell wait of a minute or more. A subagent's calls count too, and every
  row says which agent and model made the call, which the stream does
  not. The System page has a tool faults tab, with counts by cousin and
  kind and the newest rows, and `GET /api/tool-faults` serves the same.

## 4.5.7 - 2026-11-04

### Fixed

- **The accounts tab lists the lanes an account really runs on.** A
  token or API-key account showed the tmux lane, which the tmux kind
  refuses. The list now uses the runner's own check, and so does an
  account edit: changing an account to a kind that a cousin on it can't
  run on is refused, the tmux kind included.
- **An account's models read "not fetched" until the first fetch.**
  Saving a key before any fetch left a models summary with no lists in
  `GET /api/accounts`, where the docs say null. It is null now.

## 4.5.6 - 2026-11-04

### Fixed

- **Dreaming no longer stops for good on an undated raw file.** The
  decisions backfill puts a decision with no valid day into
  `memory/raw/undated.jsonl`. That file sorted after every day, so a
  pass that reached the end of the store ended in it, and the next pass
  refused its position, and so on forever. A pass now leaves out every
  raw file whose name is not a day or a month, as it already did for the
  monthly digests. No home on the fleet had such a file.

## 4.5.5 - 2026-11-04

### Fixed

- **A job that ends normally is no longer closed as lost.** When its
  command exits, a job's runner records the exit code in the job store.
  On a loaded host that write could find the store locked past its
  5-second wait, and the error was dropped silently: the row stayed
  running, and the next reader marked it lost ("its process is gone",
  no exit code). The runner now retries the close for up to a minute.
  If it still can't record the exit code, it writes the code and the
  error into the job's log.

## 4.5.4 - 2026-11-04

### Fixed

- **Deleting a cousin removes its whole home again.** The skills a
  cousin loads are exported read-only under `run/skills/`, so the delete
  stopped halfway on them: the archive was written and `cousin.toml` was
  gone, but the rest of the home stayed on disk, and the supervisor was
  never asked to rescan. The cousin's runner then stayed as a stopped
  child, counted as failing in the console's health badge until the next
  reload. The delete now makes every directory in the home writable
  first (a symlink is never followed), then removes it and rescans.
  A home that is itself a symlink is refused before the cousin is
  stopped: its archive would hold only the link.

## 4.5.3 - 2026-10-30

### Fixed

- **On a phone, the message menu no longer covers the message.** A
  long-press opened the menu (Reply, Copy, the reactions) where the
  finger was, over the text, and held back the phone's own text
  selection. Now the menu opens above the message, below it when there's
  no room above, or at the screen's edge away from the finger when the
  message is taller than the screen. A long-press on text keeps the
  phone's own selection, so part of a message can be selected and copied
  with the phone's Copy; on a link or a picture the phone's own menu is
  still held back, so it doesn't cover ours. The menu keeps its full
  width next to a message on the right, and stays above an open keyboard.

## 4.5.2 - 2026-10-30

### Fixed

- **Right-clicking a chat message gives the browser's menu again.** The
  console took every right-click on a message for its own popup (Reply
  and the reactions), so there was no way to copy a selection, a link or
  an image from a message. Now a mouse right-click is left to the
  browser. The popup opens from a small button in the message's corner,
  shown while the mouse is over the message, and on a phone from a
  long-press as before (a long-press the phone reports as a right-click
  still opens the popup). The popup has a new **Copy** item, which copies
  the whole message as written, Markdown included, and works on a console
  served over plain http too.

## 4.5.1 - 2026-10-29

### Fixed

- **The stop button stops a turn the CLI started on its own.** Since
  4.5.0 such a turn (a background task finished) reads `running`, so the
  console's interrupt button is live during it, but the runner handed the
  turn over to the interrupt row and closed the row "no turn was
  running" while the turn went on; the runner's own `interrupt()` was
  dropped the same way. Now an interrupt row during that turn sends the
  interrupt to the client where the turn runs, the between-turns reader
  goes on to its result, the row closes `delivered` (`failed` with the
  refusal when the agent refuses), and the turn's result says
  `interrupted`, as a runner turn's does.

## 4.5.0 - 2026-10-29

### Changed

- **A cousin's dot says what it is doing, the same everywhere.** Green
  while it works (the dot pulses), amber idle (rate limited or starting
  too), red errored or waiting on you, gray stopped. The sidebar, the
  cards, the inspector and a meeting's pick list drew their dot from the
  process status alone, so every running cousin was green, idle or not,
  and could disagree with the chat header beside it. They now read the
  same state as the header and the overview table (`fleetState`),
  through one component, `CousinLed`. "Needs you" turns red instead of
  amber, and idle turns amber instead of green.

## 4.4.5 - 2026-10-29

### Fixed

- **A turn the CLI starts on its own counts as running.** When a
  background task (a background shell, a subagent) finishes, the CLI
  starts a turn of its own. The SDK runner recorded it (a
  `background_turn` start, a background result) but left its state
  `idle`, so the console's header and cards said idle while the cousin
  worked through the whole turn, and only the reasoning pane's activity
  line said working. The state now goes `running` at that turn's first
  message and back to `idle` after its result, or when the stream ends
  or fails mid-turn. A row that lands mid-turn is handed over as before:
  the state goes idle first, then the row's own turn runs (running to
  running is no legal move). A permission the background turn waits on
  is settled by its next message, as in a turn.

## 4.4.4 - 2026-10-28

### Fixed

- **Dreaming no longer skips a day file written again after its fold.**
  Dreaming's cursor is a file name and a line count. When raw fold had
  moved the day the cursor stood in into its month's archive and that
  day file was then written again (the decisions backfill writes old
  days), the next pass took the new file for the one it had counted and
  resumed on its line count there: the rest of the folded day, the
  archive's later days and the new file's first lines were never
  dreamed. The ledger now keeps a key of the last line the cursor took
  (`through_key`, beside the cursor), and a pass resumes after that line
  wherever it is now: in its day file, further up it when a trash
  removed lines before it (which skipped lines too), or in the archive.
  A pass whose last line was itself trashed reads that day again. A
  ledger from before this version has no key, and its pass starts a day
  written again after its fold in the archive, where the day map says
  the day landed. The cursor keeps its shape, so an older version still
  reads the ledger and ignores the key. The key is kept with the cursor
  it was taken at, so one an older version left behind is not believed.

## 4.4.3 - 2026-10-27

### Fixed

- **Proactive recall answers inside its budget again.** Each turn's
  recall read the whole memory store anew: every raw file parsed four
  times and chunked twice, every stored vector unpacked twice, and both
  norms worked out again for every chunk. On a home of 6,200 chunks a
  lookup took 4.5 to 5.6 s against the runner's 4 s budget, so 48 of
  77 turns went without recall. A long-lived process now keeps what a
  lookup read (the vectors with their norms, each memory file parsed
  and chunked) and reads a file again only when its stat changes, and
  then only that file. On a copy of that home a repeat lookup takes 1.2
  to 1.5 s instead of 4.7 to 5.5 s, and the first one in a process 2.3
  to 3.0 s. Hits and scores are the same to the last bit, and the files
  on disk are written as before.

## 4.4.2 - 2026-10-27

### Fixed

- **The recall line points to the memory tool.** On the SDK lane the
  per-turn recall line ended with "cousin-memory search for details",
  sending the cousin to the CLI the contract says never to use for
  memory. It now says the memory tool's search has the details.
- **The contract names `remember` as the memory tool's command.** Its
  Memory section said "`remember` with `level=operator`", a bare name a
  cousin can take for a tool of its own: cousins called a
  `mcp__cousin__remember_placeholder` or `mcp__cousin__remember` that
  does not exist, next to their real memory writes. It now says the
  `memory` tool's `remember` command. The SDK and opencode contract
  bytes move with it, so each of those cousins' prompt cache starts over
  once.

## 4.4.1 - 2026-10-27

### Fixed

- **`in 2h` is two real hours across a clock change.** A prompt
  scheduled `in 2h` on the night summer time ended fired three hours
  later: the add passed a naive local time, so the sum ran on the wall
  clock. The time now carries its offset, and `in` adds real time.
- **A `live:` item never makes a skill stale.** Since 4.2.0 a `rests-on`
  item marked `live:` was checked only for being there, but its going
  missing still flagged the skill as stale. It never does now, not even
  by going missing; the check still shows whether it is there.
- **The skills hint asks a new embedding service afresh.** A skill's
  vector was kept per model name and text, so after the service changed
  the hint compared the new service's message vectors with the old one's
  skill vectors. The cache keys on the service too.
- **Editing a skill keeps its scripts.** A draft was written as SKILL.md
  alone and approval replaces the whole folder with the draft, so
  approving an edit of a skill with scripts deleted them, unless the
  cousin had copied them in by hand. A new draft of an approved skill now
  starts with its other files, executable bit kept; a file the cousin
  takes out shows as removed in the diff.

## 4.4.0 - 2026-10-27

### Added

- **A runner says where it waits.** A runner was seen idle-hung after a
  clean turn: its turn never came back after the result, nothing reached
  its stream for seven minutes, and the rows queued behind it waited for
  a restart, with no stack to say where (ptrace is off). Every wait after
  a turn's result (the session file, usage, extraction, the proposal, the
  context reading, closing the response stream) and the reconnect for
  carried rows is now a named site: past 30 s the stream gets a `stall`
  event with its name, and another when it ends. `kill -USR1` on a
  runner writes `data/runner-stacks.txt` in its home: every thread's
  Python stack, then, from the event loop's own thread, every asyncio
  task's stack and the sites the turn waits at. A loop too stuck to run
  that shows in the thread stacks instead, and the `stacks` event says
  so (`tasks: false`). A second signal waits for the dump before it.

### Fixed

- **A dreaming pass keeps its result when its directory will not go.**
  Since 4.3.0 each pass removes its working directory when the session
  ends; an error while removing it (a busy mount, say) replaced the
  pass's own result or error. The removal now ignores its own errors.
- **A busy store keeps a runner idle.** A disk saturated by another
  writer held the inbox past its 30 s busy timeout, and each claim that
  failed on it turned the runner `errored`, then back to idle, every 30 s:
  the console showed a fault for a wait. A claim that fails on a locked or
  busy store now leaves the runner idle and is tried again a second
  later; the stream says it once (`system` `store_busy`) and once more
  when a claim gets through, with how long it took. Any other store
  failure is reported as before. The SDK, opencode and test runners all
  do this.

## 4.3.0 - 2026-10-27

### Added

- **Several memory topics retire in one call.** A cleanup that marked 35
  topics obsolete ran 35 full rebuilds of the distilled views, one per
  call. `cousin-memory obsolete` now takes one or more topics with one
  reason, and the memory tool's `obsolete` takes `topics` beside
  `topic`; the views are rebuilt once, after the last mark. A refused
  topic (no raw entries, no `--force`) stops the batch there: the topics
  before it stay marked, the views are rebuilt for them, and the error
  names both. `--entry`, which retires one claim, still takes a single
  topic.

### Fixed

- **The memory tool says one claim per topic.** The distilled views show
  the newest entry of a topic, so a topic holding several independent
  facts showed one and read the rest as superseded. The `topic`
  description now says so; a home still holding the earlier wording
  gets it on its next registry sync.
- **A new cousin records the release its registry came from.**
  `cousin-spawn` wrote no `data/template-sync.json`, so the home's first
  `cousin-upgrade` planned it from the running code, which after
  `--switch` is already the target, and missed the entries that release
  retired. Spawn now writes the record `cousin-upgrade` writes, for the
  checkout it rendered from.
- **`cousin-spawn --sync-template` says what syncs a CLAUDE.md.** Its
  help and its dry run said every start and flip syncs it. Nothing does
  by itself: `--apply` here writes it, and `cousin-upgrade --apply-homes`
  brings only the registry.
- **A dreaming pass removes its working directory.** Each pass ran its
  session in a new empty `/tmp/cousin-dream-*` directory and left it
  there, hundreds of them on a busy host. It now goes when the session
  does, a failed one included.
- **A skill draft that edits an approved skill passes its trigger test
  when it should.** The test loaded the approved copy, with the same
  name and description, beside the draft, so the copy took the
  should-trigger prompt and a sound edit failed. The copy the draft would
  replace is left out of the test; everything else the cousin loads is
  still there.

## 4.2.1 - 2026-10-26

### Fixed

- **Dreaming no longer gets stuck after the raw fold moves the day it had
  reached.** The cursor counts lines of the day file it got to. After the
  fold moved that day into its month's archive, the next pass resumed in
  the archive, and the commit compared the archive line it stopped at
  with the day file's line count: a pass that stopped at archive line 754
  was refused as behind a cursor at line 2040 of its day, and every later
  pass took the same slice and was refused the same way. Two cursors on
  different files are now compared by where each one resumes.
- **A pass resumes on its own line after a fold.** An archive the fold
  starts now gets a day map beside it,
  `memory/raw/archive/<YYYY-MM>.days.json`: where each day file landed
  (its first line, its lines, and a key of that first line). A cursor in
  a folded day resumes right after the last line it took instead of a
  day early, which on a long day (an import) meant re-reading thousands
  of lines. A map is believed only while it covers its archive from the
  first line and agrees with it at that day; otherwise, and in an archive
  started before 4.2.1, the pass still starts a day early. The memory
  export moves each map with its archive.

## 4.2.0 - 2026-10-25

### Added

- **The operator can review a stale skill as still fine.** A stale skill
  stayed stale until it was edited and approved again, so a change the
  operator had looked at and found harmless kept showing. Opened in
  System > skills or the inspector, a stale skill now offers **reviewed,
  still fine...**: the page shows what its last check found changed or
  missing, then and now, and the confirm makes that its baseline (an item
  that changed takes the value the check read; one that went missing has
  none, and takes the value found if it comes back; a pin is compared
  with the reviewed value from then on). The review is recorded like an
  approval, in the same file: `action` `rebaseline`, the console user,
  the items, and the sha256 of the staleness shown, which the route
  takes back and refuses when the check changed since, while a check of
  the skill runs, or when the repository's approval moved meanwhile. A
  check and a review of one skill never overlap (a lock per skill, which
  every check takes). New routes: `GET
  .../staleness` and `POST .../rebaseline`, for a shared skill and for one
  a cousin loads. An edit of the skill takes a new baseline, as before.
- **A rests-on item can be marked read live.** A skill that reads its
  facts afresh each time it runs (a host-facts memory topic, a living
  note) went stale on every new entry or edit, though nothing it does had
  changed. `live:` before a `rests-on` item (`live:build host facts`,
  `live:notes/watch-plan.md`) now says so: the check looks only at
  whether the item is there, so a change never makes the skill stale and
  its going missing still does (the skill would find nothing to read).
  The mark works on every `rests-on` form; a pin in `reads` is never
  live. Check rows of a live item carry `"live": true`.

- **Each chat message names the skills that match it.** A loaded skill
  is used only when the agent thinks of it: a cousin did a release check
  from memory with the skill for it loaded, and 17 of 32 approved skills
  had never been used. On the `sdk` lane, after recall,
  the runner now adds one `[fw-skills]` line naming up to three skills the
  cousin loads whose name and description are near the message (the
  recall embedding service, cosine 0.62 or more, best first; no model
  call), and the contract says to use the one that fits instead of
  working from memory. It reads the skills exported for this connect at
  every message (a rollover or a reconnect exports afresh) and keeps each
  skill's vector once taken; it runs side by side with recall, waits at
  most 4 seconds, and a failure only drops it. The reasoning
  pane shows it (event `skills_hint`). `opencode` and the `tmux` kind get
  no line, and their contract bytes do not move; the SDK lane's contract
  gains the one paragraph, so its prompt cache starts over once.

### Changed

- **A draft names only memory topics its check can find.** A `rests-on`
  item with no other form is a memory topic, and 71 of the 97 items the
  staleness check could never check were topics no memory had: a
  `memory:` or `memory topic:` put before the name, a topic cut at its
  comma (the list splits there), a tool written another way. Writing a
  draft (the `draft` tool, `cousin-skill draft`) or importing one now
  refuses a topic the cousin's memory lacks, naming each with the topics
  it likely meant (itself without the prefix, the whole topic a part
  before a comma belongs to, a close spelling), and refuses any memory
  topic in a shared skill, which has no owner whose memory is read. An
  item that holds a comma goes in double quotes (`"rule: plans, then
  reports"`); a quote inside it is doubled; any other list splits as
  before. Approved skills keep loading as they are: an old one with such
  an item is refused only when its next edit is written.

## 4.1.1 - 2026-10-24

### Fixed

- **The SDK runner no longer stalls on a row the CLI replays its own way.**
  A row is closed by the first result after its echo, and the echo was
  matched byte for byte. The CLI trims a replayed text, so a photo with no
  caption (its envelope ends in a blank line) never matched; and it
  replays rows queued back to back in one message, so only the first was
  matched. The turn then waited on an echo that had already come, hit
  the 600 s idle bound, went `errored` and failed the rows: their
  messages got no answer. Now a row matches when its trimmed text is one
  of the message's trimmed text blocks, or, for a row with a body, when
  it stands as whole lines in the message. One block closes one row (two
  rows that render alike need two), and as the CLI takes rows up in the
  order written, a row written before a matched one is closed too, except
  in a turn an interrupt reached (it may make the CLI drop a queued row).
  Every row one message carries is closed, and the `user` event lists
  them in `echoes`.
- **A carried row is never failed on the idle bound.** A row written whose
  echo had not come by the result is closed by the result of the CLI turn
  the CLI then runs on a row's replay nothing matched (it took the row up,
  so it is not answered twice); a prompt the CLI writes itself, such as a
  stop hook's feedback or a background task's notification, never counts
  as one. When the CLI says nothing at all for
  `carry_idle_s` (60 s), the rows go back to the queue on a fresh client
  resuming the session, as a dropped carried row after an interrupt
  already did. Once the CLI is at work again, the usual 600 s bound
  applies, so a long think is never cut.
- **`tomorrow HH:MM` keeps its wall time across a clock change.**
  `parse_when` (the `schedule` tool's `when`) built tomorrow's time at
  today's UTC offset, so on the eve of a clock change a one-shot set for
  `tomorrow 06:30` fired at 05:30. It now takes tomorrow's date at that
  day's own offset.

## 4.1.0 - 2026-10-23

### Added

- **An `openrouter` account kind: one OpenRouter API key for both lanes**
  ([configuration](docs/configuration.md#accountstoml)).
  - On the `sdk` lane the agent CLI goes to OpenRouter's
    Anthropic-compatible endpoint: `ANTHROPIC_BASE_URL=https://openrouter.ai/api`,
    the key as `ANTHROPIC_AUTH_TOKEN`, an empty `ANTHROPIC_API_KEY` and the
    no-login config dir. The cousin keeps everything the SDK lane gives
    (memory, skills, side sessions, the review gate). Its usage is recorded
    on lane `openrouter`, as estimates.
  - On the `opencode` lane it runs as an `opencode` account with the one
    provider `openrouter`: its data dir is `.secrets/accounts/<name>.opencode`,
    the key is copied into that dir's `auth.json` before each turn, and its
    models are `openrouter/<vendor>/<model>`, never one that names Claude.
  - `cousin-account status` and the console's check ask OpenRouter about the
    key (`GET /api/v1/key`; no model call). The console's key box takes
    it as it takes an Anthropic key. The `tmux` lane never runs it.
- **Each account's model list, asked of its own source**
  ([configuration](docs/configuration.md#datamodelsaccountjson)), cached in
  `data/models/<account>.json`:
  - a Claude account: the agent CLI's own list, read off a bare client when
    it connects (no prompt is sent);
  - `openrouter`: OpenRouter's public list (its `anthropic/` models) for the
    sdk lane, `opencode models openrouter` for the opencode lane;
  - `opencode`: `opencode models <provider>`, or a local endpoint's `/models`.

  A read never fetches. The console's accounts tab shows each account's
  lists (models per lane, age, the last error) with **refresh models**
  (`POST /api/accounts/<name>/models/refresh`), and the console fetches a
  list older than a day in the background. `cousin-account models <name>
  [--refresh] [--lane sdk|opencode]` prints one. A fetch runs in a child
  with no Claude variable in its environment; a failed one keeps the last
  lists. The spawn dialog (`models_by_lane` in `GET /api/spawn/options`),
  the cousin settings (`suggestions_from`) and the agent defaults offer the
  account's own list before the hand-kept catalogue, and say when a typed
  model is not in it; it is never refused.

### Fixed

- An opencode account's data dir is made 0700 with every parent it needs,
  `.secrets/accounts` included, whatever the umask. Only the last directory
  was: under umask 022 the key check of an openrouter account on the
  `opencode` lane failed with "open to group or others" before a key was
  saved.

## 4.0.1 - 2026-10-23

### Fixed

- **The skills views are easy to read.** In System > skills and in a
  cousin's inspector, each skill sat on one line as name, pill and
  description side by side, so a long description wrapped in a narrow
  column, and one skill's text ran into the next. In the inspector that
  column was about 180px wide. Each skill is now a card of its own:
  the name and pills on top, the description full width under them, and
  its health on a small line at the bottom. In System > skills the
  folders are headings.

## 4.0.0 - 2026-10-22

Skills governance, agreed with the operator ([who does what](docs/reference/skills.md#who-does-what)):
importing a skill from outside is the operator's act.

### Removed (breaking)

- **A cousin cannot import a skill from outside.**
  - The `skill` tool has no `import` command any more.
  - `cousin-skill import` refuses to run where `COUSIN_HOME` is set (a
    cousin's environment, on every lane), and the policy guard refuses it
    from a cousin's shell on the sdk lane.
  - A cousin suggests an import to the operator, naming its source.
  - An existing home's registry still lists the old command until
    `cousin-upgrade --apply-homes --prune-retired`. Calling it on the sdk
    lane is an unknown command; elsewhere `cousin-skill` refuses it.

### Added

- **The operator imports in the console:** the cousin's inspector, skills,
  *import a skill from outside* (`POST /api/cousins/<slug>/skills/import`).
  - The source is pinned to a full commit, with the draft's own keys:
    the scope, the trigger prompts, the dry-run task, `hosts`, `reads`,
    `rests-on` and the licence.
  - The form offers only the scopes and repositories the import takes for
    that cousin: `import_targets` in `GET /api/cousins/<slug>/skills`.
  - The draft then goes through the same review, dry run and approval as
    before.
  - `cousin-skill --home <home> import` in the operator's own terminal
    stays.
- **"Who does what"** in the skills reference: who proposes, says yes,
  drafts, suggests and imports, allows the dry run, approves, owns, and
  decides what a stale or unused flag means.

### Changed

- The `skill` tool's description and parameters no longer mention
  `import`, which moves the contract bytes: each SDK and opencode cousin's
  prompt cache starts fresh once, at its next start.

## 3.61.0 - 2026-10-22

### Added

- **Skills: staleness and use, phase 4** ([reference](docs/reference/skills.md#staleness-and-use)).
  - Each approved skill gets a baseline at approval: the value of every
    `reads` pin and `rests-on` item it declares, kept until the skill's own
    folder changes.
  - A check compares them with now, item by item (`same`, `changed`,
    `missing`, `unknown`). A skill whose pin or dependency changed or went
    missing is stale. One imported from outside also shows when its source
    folder changed upstream.
  - The check is read-only: files, memory, `<tool> --version` with no
    shell, and https fetches at depth 1 with the import's hardening and a
    user agent naming the framework. An item it cannot check is unknown,
    never stale.
  - The loops daemon runs it every 20 hours (health row `skills-check`).
    System > skills has **check now** (`POST /api/skills/check`, at most
    every 5 minutes). One run at a time.
  - The tool hook records each skill use in the using cousin's own home.
    A skill unused for 30 days is flagged for removal.
  - System > skills and the inspector show each skill's last check, last
    use and its flags. `cousin-skill check` and the `skill` tool's `check`
    check a cousin's own skills; `cousin-skill list` marks stale, updated
    and unused ones; `cousin-doctor skills` warns about a stale skill, a
    repository moved past its approval and an overdue run.
  - The `skill` tool's description now names `check`, which moves the
    contract bytes: each SDK and opencode cousin's prompt cache starts
    fresh once, at its next start.

### Fixed

- **An exported skill's scripts run.** The export that loads a cousin's
  skills wrote every file 0644 and then made it read-only (0444), so a
  script the skill's steps say to run was refused (`Permission denied`).
  A file git keeps executable now exports 0555, still read-only.

## 3.60.1 - 2026-10-22

### Fixed

- **The skills repositories no longer show as untracked.** On an install
  whose root is also the checkout, `git status` listed `skills/` (the
  personal, work and private skills repositories) as untracked, because
  `.gitignore` did not name it. It is ignored now, anchored at the root
  like `data/`, `run/` and `shared/`. Upgrades were never affected: the
  switch's clean check skips untracked files.

## 3.60.0 - 2026-10-21

### Added

- **Skills from outside, phase 2** ([reference](docs/reference/skills.md#installing-a-skill-from-outside)).
  A cousin imports a skill someone else published with the `skill` tool's
  `import` or `cousin-skill import <https url>@<full commit>:<folder>`.
  Exactly that commit is fetched (depth 1, no credentials, hooks,
  submodules, global git settings or git variables of ours, every object
  checked by git), and the folder becomes a draft as published: only its `SKILL.md` frontmatter is written by the framework,
  under a line saying so. Upstream's `allowed-tools` and other keys are not
  kept and are named.
  - Refused at import: a path with an empty, `.`, `..` or `.git` part, a
    backslash or a control character, a symlink or a submodule, no
    `SKILL.md`, over 2 MiB, no licence file, a licence the repository does not take, `outward`,
    and the `work` repository. `personal` and `private` take open
    licences only (Apache-2.0, BSD, MIT, ISC, Unlicense, CC0, CC-BY), each
    found from the licence file and stated as its SPDX id.
  - The approve view shows where it came from, the licence file to read,
    the files an agent could run, and the source fetched again, as
    published past the frontmatter or not.
  - A dry run before approval. The operator allows it after reading the
    scripts. The cousin is told on its system thread, does the draft's
    `dry-run-task` once as a job, and records it with `skill dry-run NAME
    --job ID`. The framework reads the job row (its owner, its end, its
    exit code), so the result is the job's. One allow takes one run.
  - Approval fetches the source again, refuses any change past the
    frontmatter, needs the dry run on the diff shown (a failed one is the
    operator's call), and records `source` and `dry_run`.
- Console routes `GET .../skills/drafts/<name>/upstream` and `POST
  .../skills/drafts/<name>/dry-run/allow`, and the draft's `outside` view.
  A new delivery source, `skill`, carries the dry-run notice.

### Changed

- `metadata.source` takes an optional `:<folder>` after the commit.
- A draft with a `source` answers to the rules for a skill from outside
  (its folder named, an open licence its licence file reads as, a
  `dry-run-task`), whether imported or written by hand.

## 3.59.0 - 2026-10-21

### Added

- **A cousin's skills repositories in the console.** The inspector's
  cousin settings gain "skill repos": `personal`, `work` and `private` as
  checkboxes, and a reset to the default (`personal`). It writes
  `cousin.toml` `[skills] repos` through the settings route
  (`skills.repos`, a list of known names, each at most once, `[]` for
  none) and takes effect at the cousin's next start. Until now it was
  read-only in the inspector and had to be edited by hand.
- **The rest of the skill metadata in the draft tool.** The `skill` tool's
  `draft` and `cousin-skill draft` take `hosts`, `reads`, `rests-on`,
  `source` and `license` (`--hosts`, `--reads`, `--rests-on`, `--source`,
  `--license`). A key left out is not declared, and an empty one declares
  none (`hosts: ""` contacts no host). The draft tool and approval refuse
  a malformed host, `reads` pin or source (each pinned to a full commit)
  or licence, and a `source` with no `license`; loading does not check
  them. A key with nothing after the colon is not declared, as YAML reads
  it. The approve view always shows
  the hosts and the `reads` pins, as "not declared" or "none" when so.
  Existing homes get the new tool properties with
  `cousin-upgrade --apply-homes`.

### Fixed

- **SKILL.md values round-trip.** The draft tool wrote a metadata value
  with a colon as an ASCII-escaped JSON string and read it back with the
  escapes left in, so a prompt with a quote or a non-ASCII letter (`æ`,
  `è`) reached the trigger test as `\"` or `\u00e6`; and it wrote the
  description unquoted, which a YAML reader refuses when it holds `: `.
  Every value but the name is now written double-quoted (UTF-8 kept) and
  read back with its escapes decoded; a double-quoted value with an escape
  JSON lacks is refused rather than kept as written.

## 3.58.0 - 2026-10-21

### Added

- **Skills, phase 1** ([reference](docs/reference/skills.md)). A cousin
  can load skills: procedures with a trigger, each a folder with a
  `SKILL.md`, kept in git repositories under `<install>/skills/`
  (`personal` with `shared/` and a folder per cousin, `work`, `private`).
  A cousin's `cousin.toml` `[skills] repos` names the ones it loads (default
  `personal`); it loads `shared/` and its own folder, never another
  cousin's, as `shared:<name>`, `personal:<name>`, `work:<name>` or
  `private:<name>`.
  - Cousins draft skills as plain files in `<home>/skill-drafts/`, through
    a new `skill` tool (list, show, draft, diff) or `cousin-skill`. Only the
    console approves, rejects or removes: System > skills and a skills
    panel in each inspector show the draft's side-effect class, its
    problems, its diff and its trigger test, and an approval commits on
    `main` and records the console user, the commit and the sha256 of the
    diff shown. A repository whose `main` moved past its last approval
    loads nothing.
  - The trigger test runs a draft's `should-trigger` and `must-not-trigger`
    prompts on the cousin's own model, with only the `Skill` tool. Approval
    needs a result on the diff shown, kept where the tool gate refuses
    writes; a failed one can still be approved, after a confirm that says
    so, and the record keeps the outcome.
  - The runner exports the approved skills afresh, read-only, at every
    start and passes them to the agent as local plugins; settings files
    stay unread. The tmux launcher passes them as `--plugin-dir` and refuses
    a home with a `.claude/skills/` folder, which would load skills without
    approval. The sdk lane's tool gate refuses, for every session, writes
    to the repositories, the exports and the approval records, and any git
    command there but a read.
  - A cousin that loads `private` keeps its own skills there: a draft of
    its own for `personal` or `work` is refused, even when the cousin lists
    `personal` to load `shared/`. Its approval records and trigger results
    have their own files, and System never lists it.
  - Once `cousin-upgrade --apply-homes` has synced each home's tool
    registry (a copy made at spawn), every cousin's framework contract
    lists the `skill` tool, and its cached prompt rebuilds once at its next
    start.

## 3.57.0 - 2026-10-21

### Changed

- **Loops, Accounts and Settings are tabs of System.** The sidebar keeps
  the everyday pages, and System holds nine tabs: supervisor, loops,
  schedules, accounts, users, agent defaults, install config, backup and
  settings. An old address (`?view=loops`, `?view=accounts`,
  `?view=settings`, as a bookmark or the phone app's last page) opens its
  tab, Ctrl/Cmd + 5 and + 0 still open loops and settings, and the open
  tab is in the address (`&tab=`), so a reload comes back to it. On a
  phone the tabs wrap onto a second row. A package adds a tab through
  the new `system.tabs` slot, as Accounts now does; a package view gets
  `loops`, `auth` and `setAuth` in its props too.

## 3.56.1 - 2026-10-21

### Fixed

- **A removed cousin leaves the supervisor too.** Dismissing a cousin
  (the console's delete) stopped its runner, archived the home and
  deleted it, but never told the supervisor, so the System view kept
  listing its runner, stopped and with a start button, until something
  reloaded the supervisor. The dismiss now ends with the supervisor's
  rescan (its `reload`), and the result says how that went under
  `supervisor`. It works with a supervisor already running an older
  release. The rescan is the same reload System's button and the
  plugins route run, so it also retries any failing runner, bridge or
  plugin.

## 3.56.0 - 2026-10-21

### Added

- **Unread counts on the sidebar, the same on every device.** A cousin's
  pink dot is now a number: its replies since you last had its chat on
  screen, 9+ above nine. What you have read is a message id the server
  keeps per console user, in `data/console-prefs/<user>.json` under
  `chat_read`, so reading a chat on the laptop clears it on the phone
  too. Before, each browser kept its own "seen" time in local storage,
  and a chat read in one stayed unread in the others. New routes:
  `GET /api/chat/unread` (your counts) and `POST /api/chat/read` (the
  chat pane moves your mark forward, never back), and a `chat-read`
  event, with no user or cousin in it, that makes every open page ask
  for its own counts again. Fleet rows carry `lastMsgId`. The first
  time a browser loads this version it sends the server what its old
  local mark said it had seen, so a dot you had cleared stays cleared.
  Counts cover the runner cousins on this machine, any `[agent] runner`
  kind. A cousin with a chat host, which the console forwards, loses
  the per-browser dot it had; a hive node and a local cousin with no
  runner kind never had one.

## 3.55.1 - 2026-10-20

### Fixed

- **`?embed=1` hides the console's chrome again.** app.jsx put
  `chat-fullscreen` on the body, then ChatView's own effect (which owns
  the class and runs after it, ChatView mounting later) took it off, so an embedded chat showed the
  top bar and the chat header. ChatView now holds the class while
  embedded and does not save that as your full-screen choice. The
  phone app's bubbles load a cousin's chat this way.

## 3.55.0 - 2026-10-20

### Added

- **The console's JSX is compiled ahead of time.** A pinned esbuild
  compiles each `.jsx` into `console_static/compiled/`, committed with
  a manifest of content stamps; `python -m cousin_lib.console.build`
  makes it, `check` and `verify` test it (docs/development.md, "The
  console build"). In headless Chromium the console's first render went
  from about 12 s to 0.2 s: Babel compiling 745 KB in the browser was
  nearly all of the load.
- **The page no longer needs a CDN to open.** React, marked and xterm
  are kept in `console_static/vendor/` at pinned versions with their SRI
  hashes checked by `build vendor`. A console with no internet works,
  and a CDN outage no longer breaks it. mermaid still comes from
  jsdelivr, pinned with its SRI hash, on the first diagram only: its
  minified identifiers trip the publish gate.

### Changed

- **An edited `.jsx` still shows on the next reload.** While the
  compiled copy does not match the sources, the console serves the page
  as written and the browser compiles it with Babel, as before; it says
  so once on stderr. A stale build is never served.
- CI has a `console build` job: a fresh compile must match the committed
  one.

## 3.54.1 - 2026-10-20

### Fixed

- **The console opens faster.** A cold open took about 5 s on a phone,
  on the LAN and over a VPN alike. Every load downloaded every file again
  (`no-store` on all of them), ran React's development build and parsed
  3.6 MB of mermaid and xterm that most opens never use.
- **Files are cached until they change.** `index.html` now stamps each
  local file with a content hash (`?v=<hash>`) instead of its mtime.
  A file asked for with its current stamp is cached for good
  (`immutable`); a changed file gets a new stamp, so a redeploy still
  shows on the next load. The page itself stays `no-store`.
- **Text is gzipped** when the browser accepts it.
- **React production builds**, and marked pinned to 15.0.12 with an
  SRI hash (it was the one unpinned library).
- **mermaid and xterm load on first use** (a diagram in a message, the
  live pane) through `window.loadLib`, pinned with SRI hashes.

## 3.54.0 - 2026-10-19

### Added

- **Telegram voice notes become text.** A voice note, an audio file or
  a round video note is downloaded and sent to the new `[transcribe]`
  provider in `config/media.toml`. The cousin gets the transcript with
  its length: `[voice note 0:42] what was said`. Before this, the bridge
  dropped every voice note with only a log line, so the sender got no
  answer at all.
- **A sound message is never silent.** When there is no transcript (no
  provider, provider down, over 10 MB, nothing heard), the cousin gets
  `[voice note 0:42, not transcribed: <reason>]` and can ask for text.
  A failed download is retried like a photo; a failed transcription is
  not, so it never holds up the messages behind it.
- **`[transcribe]` media kind** (`cousin_lib/transcribe.py`). It speaks
  the OpenAI transcription request (multipart `file`, `model`,
  `language`, `prompt`, `response_format=json`) and takes `{"text"}` or
  a plain-text answer. OpenAI's endpoint, whisper.cpp's whisper-server
  and a local shim all fit. `language` and `prompt` are new keys of
  this kind. The audio goes to its `url` and nowhere else.
- **Console:** the System view's media panel has a `transcribe` kind
  with `language` and `prompt` fields, and its key.

## 3.53.3 - 2026-10-17

### Fixed

- **A caption-less picture that does not decode is refused.** Since
  3.53.2 a send without text could carry an image that was not a
  decodable `data:image` URI; it stored an empty row and delivered the
  cousin a message with nothing in it. Such a send is now `400` before
  anything is stored. An `image` that is not a string was a `500`
  (`TypeError`) and is now `400`.

## 3.53.2 - 2026-10-17

### Fixed

- **A picture sends without a caption.** The chat page turned send on for
  an attached picture with no text, but the send refused a message
  without text ("user and a non-empty message are required"), so the
  picture never went. A send now takes text, a picture, or both; a
  caption-less picture is stored with empty text, delivered with its file,
  and never read as a login code. A hive node still needs text: it takes
  no picture.

## 3.53.1 - 2026-10-17

### Fixed

- **Host CPU is CPU time, not the load average.** The console's cpu meter
  was the 1-minute load over the core count. In an LXC the load average is
  the host's, so a 4-core container on a busy 12-core host read 100% while
  it used under 3% of one core. `pct` is now the CPU time used since the
  previous read over what the system may use: the cgroup's `cpu.stat`
  against its `cpu.max` quota or the CPUs it may run on, else
  `/proc/stat`. The load average is still shown, as load (#335).

## 3.53.0 - 2026-10-17

### Added

- **A chat poll asks only for what changed.** The console read the newest
  500 rows of a thread every 3.5 s (about 415 KB a poll on a busy chat).
  `chat.db` now keeps a change log: one counter, a `rev` on each message
  set by triggers on every change a reader sees (a new row, an edit, an
  archive mark, a reaction added, bumped or removed), and a tombstone per
  deleted row. `/api/messages` answers `rev`, and with `changed=<rev>` it
  returns only the thread's rows changed since, whatever their archive
  mark, plus the ids deleted (`gone`); more than `limit` changes is
  `reset`, and the page reads the window again. A quiet poll is now a few
  bytes. A store that answers no `rev` (a remote node) is still polled
  for the whole window. The migration only adds things (#316).

## 3.52.6 - 2026-10-17

### Fixed

- **The suite runs on Python 3.11.0-3.11.3.** One test unpacked a tarball
  with `extractall(filter="data")`, which those releases don't have, so
  the install check failed there with a `TypeError` (seen on Debian 12's
  3.11.2). The test passes the filter only where `tarfile` has it (#333).

## 3.52.5 - 2026-10-15

### Fixed

- **Older chat rows stay after a poll.** In a thread longer than the
  500 rows a poll fetches, the rows scrolling up paged in were replaced
  by the next poll (every 3.5 s), so the pane shrank back under a reader
  in the older part. A poll now keeps the rows older than its window;
  the first fetch of a chat still replaces (#315).

## 3.52.4 - 2026-10-15

### Fixed

- **A role paragraph's own headings reach the prompt.** A `##` heading in
  a spawn's role paragraph or voice guide started a section of its own,
  and the runner prompt keeps only `## Identity` and `## Voice` above the
  template marker, so the text under it was silently left out. Spawn now
  makes those headings `###`, and `cousin-doctor identity` has a `dropped`
  rule for such a section already on disk (#326).

## 3.52.3 - 2026-10-15

### Fixed

- **`cousin-upgrade --switch --deps` installs the extras' pins too.** It
  ran `pip install -e <checkout>` without the extras, so a pin moved in
  the `sdk` extra (the Agent SDK) was never installed, and the check
  still passed. It now installs `-e <checkout>[<extras>]` with the
  extras the venv has, and the check fails, before any restart, when an
  exact pin of the dependencies or of those extras is not the installed
  version (#325).

## 3.52.2 - 2026-10-14

### Fixed

- **A phone's send key sends the whole message.** The send key could
  arrive before the keyboard committed the last word to the box's state,
  so that word could be left out; the send now reads the box's own text
  (#327). The docs now say that on a phone the send key always sends and
  a new line needs a hardware keyboard's Shift+Enter. (3.52.1's entry
  says a phone keyboard; it is an Android keyboard's Enter that arrives
  as an input event.)

## 3.52.1 - 2026-10-14

### Fixed

- **Enter sends from a phone keyboard too.** The console's message box
  sent on an Enter keydown, but a phone keyboard's Enter reaches the
  textarea as an input event (keyCode 229), so it inserted a new line
  instead. The box now shows a send key (`enterKeyHint="send"`) and sends
  on the line break the keyboard would insert; Shift+Enter on a hardware
  keyboard still makes a new line (#327).

## 3.52.0 - 2026-10-14

### Added

- **Claude Haiku 5.5 and Sonnet 5.5 in the model catalogue**
  (`claude-haiku-5-5`, `claude-sonnet-5-5`), so the spawn dialog and the
  console's model picker offer them (#324).

### Changed

- **The harness moves to the Agent SDK 0.2.166, which bundles Claude Code
  2.1.299.** The CLI that 0.2.163 bundled (2.1.286) answered on
  `claude-haiku-5-5` but flagged it as an unrecognized model, so its token
  counts and cost were wrong; Haiku 5.5 arrived in 2.1.293. The live
  matrix passes on the new pair, every catalogue model included. The
  image's lock was re-resolved with it (mcp 2.3.0, pydantic 2.14.1,
  starlette 1.8.0 and a few patch releases ride along) (#324).

## 3.51.0 - 2026-10-14

### Changed

- **The console's address follows the view and the cousin.** Every page
  load landed on Overview, so a reload, or a phone app's WebView restored
  after the system reclaimed it, lost the chat you had open. Picking a
  view or a cousin now rewrites `?view=` and `?cousin=` in place with
  `history.replaceState` (no extra back-button entries); `?user=` and
  `?embed=` stay as given. The meetings view does the same for
  `?meeting=` (the open meeting), and it is dropped off that view (#317).

## 3.50.4 - 2026-10-12

### Fixed

- **The newest video in a long chat thread shows at once.** Every inline
  video got its source as soon as its bubble rendered, so opening a thread
  with 151 clips queued all of them, oldest first, and the newest one at
  the bottom waited about 20 s behind the rest (45 s on a reopen, since
  the cache didn't save it). A clip now loads only when it scrolls within
  600 px of the chat's view, and stays loaded; a clip already on screen
  plays as soon as it has its source. Inline audio loads on play. Without
  IntersectionObserver the old eager loading stays (#314).
- **Chat media is streamed and cached properly.** The media and inbound
  image routes read the whole file into memory per request (a browser's
  `bytes=0-` asked for all ~7 MB of a clip). They now stream it in 64 KiB
  chunks and send an `ETag` and `Last-Modified`, and answer a current
  copy with `304`; the media route also honours `If-Range` (#314).

## 3.50.3 - 2026-10-10

### Fixed

- **An opencode cousin's new generation reads its identity files as they
  are.** The opencode lane composed its system prompt once, at runner
  start, and kept it through every rollover, so a portrait or CLAUDE.md
  edit followed by a flip never reached the session. The prompt is now
  recomposed at each rollover (a failure keeps the old one and says so in
  the rollover's problems), and `runner-session.json` names the new
  generation instead of the one that just ended (#311).
- **`cousin-self-portrait synthesize` never cuts the authored Voice.** It
  cut a long Voice at 500 characters mid-sentence, and `commit` took the
  stub as the authored text. Voice is now drafted whole. Temperament and
  Working Style drafts over their cap are cut at a paragraph break (a
  line break when there is none), with a
  `(trimmed - review)` line saying how much is left out, and `commit`
  refuses a candidate that still holds it (the CLI exits 1, the console
  answers `409`) (#310).
- **`--prune-retired` removes only the template's own text.** It pruned
  the five retired CLAUDE.md sections by title alone, so a cousin's own
  lines under Memory or Meetings went too. The sections' last rendering
  ships as `templates/retired-CLAUDE-sections.md`; a copy that still
  matches it is pruned, one that differs is kept with a note to review it
  by hand (#304).
- **The console's heartbeat row no longer reads "due now" forever.** Since
  3.48.0 a due beat with nothing changed sends nothing, so `last_beat`
  stayed and the next fire was always now. The daemon records that look
  (`beat_checked` in `loops-state.json`) and the row shows `quiet`, with
  no countdown: it beats on the next change (#305).

## 3.50.2 - 2026-10-10

### Fixed

- **`cousin-self-portrait synthesize` drafts the trim it was meant to.**
  It put the template's generic Identity boilerplate under Temperament
  and left Working Style a TODO on every home. A candidate now starts
  from the committed portrait's Temperament, Working Style and Voice,
  kept whole. Without one, it reads the cousin's own part of CLAUDE.md
  (below the append marker: Who I am, How I work, Voice) before the
  template's part, and only the role paragraph of the template's
  Identity (#308).

## 3.50.1 - 2026-10-10

### Fixed

- **The idle-turn check no longer reads writing commands as reads.** A
  command substitution (`$(...)`, backticks, `<(...)`), `sed` editing in
  place (`--in-place`, `-i` alone or bundled as `-ni`), `git branch -D` or
  `git remote add` (branch and remote now read only bare or with listing
  flags), `find` with `-fprint`/`-fls`/`-ok`, `awk` calling `system()` or
  editing in place, `sed` scripts that write (`w`, after an address too)
  or run (`e`), `sort -o` (bundled too, as in `-uo`), `uniq IN OUT`,
  `git --output=`, `rg --pre`, a lone `&` before another command, and
  `&>`/`&>>` into a file all count as work, so the turn is mined (#306).

## 3.50.0 - 2026-10-09

### Changed

- **Law 1.4: rule 9 records reasoning with the memory tool's `decide`.**
  A reasoning capsule held a conclusion, its evidence, the rejected
  alternatives and a confidence: what a decision holds too (its
  reasoning, `derived_from`). The fleet had four capsules, the newest
  weeks old. The shipped law changes; an install's own `config/law.md` is
  the operator's to update (#300, meeting 11 F).

### Deprecated

- **Reasoning capsules.** `cousin-reason capsule` still writes one and
  warns on stderr, naming `decide`; `cousin-reason list`, the console's
  capsule view and its route still read them. The boot packet no longer
  reads capsules. All of it is removed in 4.0.0.

## 3.49.0 - 2026-10-09

### Changed

- **The self-portrait holds voice and how the cousin works, nothing
  else.** `synthesize` drafts Temperament, Working Style and Voice. It no
  longer copies the role, the hard rules ("Operator Calibration",
  "Identity Invariants") or old decisions ("Recurring Risks"). Those
  copies went stale beside their sources and loaded at boot with the same
  weight: a superseded diode pinout, a reversed billing rule. A committed
  portrait keeps its sections until the operator reviews a new candidate
  (#298, meeting 11 D).
- **The CLAUDE.md template carries no lane mechanics.** Chat handling,
  the memory commands, tools, session bookends and meetings are the
  generated contract's, per lane, and were stale on the SDK lane (the
  terminal lane's `cousin-reply`, `(Chat <Name>):` lines). The template
  keeps Identity, a pointer to the contract, the CLI table (tools first),
  Hard rules and Voice: 273 lines down to 126.

### Added

- `cousin-spawn <slug> --sync-template --prune-retired`: a section the
  template retired is reported by the sync and removed only when asked.

### Removed

- `cousin_lib/audits.py`, which nothing imported or ran.

## 3.48.0 - 2026-10-09

### Changed

- **A heartbeat with nothing to say is not sent.** When no identity file
  (STATUS.md, CLAUDE.md, MEMORY.md) changed, the scheduled context beat
  is skipped and the next tick looks again. Those beats were 70-100% of
  a quiet cousin's spend: a turn to read the inbox, find nothing and
  write that down. A change, an operator's edit included, still reaches
  the cousin as soon as the period has passed. A beat fired by hand is
  always sent (#297, meeting 11 C).

## 3.47.0 - 2026-10-09

### Changed

- **STATUS.md is the one copy of the open loops.** A cousin carried the
  same list three or four times: STATUS.md, `data/active-threads.md`,
  `data/state.json` and the per-turn `data/session-checkpoint.md`, all
  rewritten every rollover, and one reader preferred the stale copy
  (#295, meeting 11 A).
  - The handoff tool no longer writes `data/active-threads.md`, and the
    rollover no longer archives it. `active_threads` is still accepted
    for one release; it writes nothing and the result says so.
  - The digest's "Current Task Packet" layer is gone. It held the
    threads, which are gone, and the newest capsules, which the
    memories layer already carries.
  - The per-turn Stop checkpoint is gone on every lane. The
    pre-compaction checkpoint stays.
  - `data/state.json` is no longer written, and the checkpoint reads
    STATUS.md only.

### Deprecated

- `cousin-sync-state` still renders `data/state.json` on demand and warns
  on stderr that it is deprecated; the handoff no longer runs it and
  nothing reads the file. It is removed in 4.0.0.
- `hooks/session_checkpoint.sh` is a no-op. A settings apply recognises
  it as the framework's own and removes it from a home's
  `.claude/settings.json`, but an upgrade does not re-apply settings, so
  the script stays until no home names it: run `cousin-spawn <slug>
  --repair-settings` on each home after upgrading.

## 3.46.0 - 2026-10-09

### Changed

- **Idle turns are not mined.** A turn nobody in the chat started (a
  heartbeat, a job notice, a schedule) whose every call only read (files,
  searches, memory search/recall/activity/why, job and schedule lists,
  shell commands known to read, with no redirect into a file) is neither
  mined into `episode:` entries nor proposed about. Any other call counts
  as work, so a doubt mines. Those entries were records of the cousin's
  own idleness (#296, meeting 11 B).
- **Only failed jobs are copied into memory.** A job that ends done is in
  its row, its log and its close notice; the `job:` raw copy was half of
  some cousins' raw memory. Failures are still copied. `why` resolves
  `job:<id>` against the jobs table, as before.
- **A review-gate hold or keep is no longer "memory written by someone
  else".** Only a drop, which changes what the cousin knows, reaches the
  running session's note.

### Removed

- **The corrections layer.** The regex that labelled the operator's chat
  lines ("instead" = redirect, no match = acceptance) mislabelled nearly
  every line it kept, and its boot block cost packet space every
  generation. Nothing records `data/corrections.jsonl` or reads it any
  more; standing orders belong in L0 memory (each cousin moved its real
  ones there first).

## 3.45.0 - 2026-10-09

### Changed

- **The boot packet's memories spare this week's conclusions.** Each
  distilled view's lines are ordered: what an open loop in STATUS.md
  names, then operator, framework and tool lines, then the rest newest
  first. Old closed conclusions no longer push recent ones past the budget
  cut. Nothing is dropped (#299, meeting 11 E).
- **The recent raw lines leave out the framework's own log.** Episode,
  job-close and handoff entries (`episode:`, `job:`, `framework:`) no
  longer fill the packet's recent raw memory (meeting 11 B5).

## 3.44.0 - 2026-10-09

### Changed

- **A reply on a turn nobody in the chat started reaches the operator.** A
  job notice, a task notification, a schedule, a loop or the boot left
  `reply` with no chat thread, and a bare reply was refused ("system is not
  a chat-surface thread"). It now goes to the cousin's operator. A live
  peer or meeting thread still refuses it, and so does a cousin with no
  `[operator] name`. With no turn live at all a bare reply is still
  refused, so a late reply meant for a person never reaches the operator
  (#301, meeting 11 G).

## 3.43.2 - 2026-10-09

### Fixed

- **An inbound chat message is no longer lost to a crash between its
  chat row and its inbox row.** The row is stored pending and its put
  runs under a key (random per row, the peer's own, or the Telegram
  message's); the loops daemon puts every row still pending after two
  minutes again, under the same key, so the cousin gets it once. A
  peer's retry, or Telegram handing the bridge the same update again,
  delivers the stored row: no second chat line, no second turn. A row
  the inbox won't take stays pending and fails `chat-redelivery`. New health
  component `chat-redelivery`.
- **A whole file the framework rewrites is replaced in one step.** The
  handoff tool's STATUS.md, active-threads.md and handoff.md, the
  emergency handoff, a reincarnation's CLAUDE.md, a merge's MEMORY.md,
  the Telegram token, a supervised pid file, a new cousin's registry
  and `.mcp.json`, and the distilled stubs went through an in-place
  write; a kill could leave any of them torn or empty.
- **A memory removal killed half way loses nothing.** The trash batch's
  manifest, with each removed line's text, is written before anything
  moves, marked `moving`, and the move holds the memory write lock; a
  removal killed between is settled by the next reader that gets the
  lock, by line counts (a removed line with a twin left is kept).

### Added

- `tests/crash_nightly.py` and the `nightly` workflow: one scenario
  through every producer of a home, killed at a crash point and hit the
  seed picks, 40 rounds a night on tmpfs (#294). Crash points
  `chat.stored`, `chat.put`, `atomic.written`, `trash.moving`.

## 3.43.1 - 2026-10-09

### Fixed

- **A peer message is no longer lost to a console crash.** The gate
  recorded a message's id as seen before delivering it, so a console
  killed in between never delivered it, and the sender's retry heard
  `409` (already delivered) and counted it delivered. An id now stays
  unsettled until its delivery returns; the retry of an unsettled id
  delivers it, unless the cousin's inbox already holds it. A replay
  while the first delivery is still running answers `503` (retry), not
  `409`: that delivery may still fail and free the id. A chat hook's
  inject on a peer message stays its own row.
- **A runner killed after a turn's result no longer runs the turn
  again.** The result is written to the stream before the rows it names
  close; a runner that died in between left them claimed, and the next
  start requeued them. The start now closes them as the recorded result
  says.
- **A snapshot copies the streams before the other databases.** The
  inbox comes first, then the streams, then `chat.db` and the rest. A
  claimed row whose result is in the copied stream is now closed on
  restore, and this order keeps its reply in the copy.
- **A one-shot is delivered once across a loops daemon crash.** A crash
  between the inbox put and the fired mark refired it as a second row;
  the put now carries the key `schedule:<id>`, and the inbox keeps one
  row per key.
- New crash points and tests for the sdk lane's write, a runner's
  recorded result, the tmux lane's transcript cursor, the peer gate, the
  outbox and one-shots (#286). The outbox and the tmux cursor already
  held: their tests pin it.

## 3.43.0 - 2026-10-09

### Added

- **A job names the commit it ran against.** `cousin-job start --commit
  SHA` (the job tool's `run` with `commit`) is kept on the job's row,
  shown on it in the console and by `why job:N`, and still given to each
  artifact the job records. It no longer needs artifacts: a test suite
  builds nothing, but its verdict is about a commit. `--artifact-commit`
  stays as the older name.
- **A launched job ends with its last log line.** With no summary of its
  own, the row closes with the command's last non-empty output line,
  labelled as such (`last log line: OK (skipped=69)`), so a suite's
  verdict sits on the row instead of only in its log. The exit code
  stays the verdict; a summary given at `done` or `fail` replaces it.
- The job tool's `run` passes `commit` as `--commit` on every lane (the
  registry's options said `--artifact-commit`, the same option).

## 3.42.6 - 2026-10-09

### Fixed

- **The job tool's `run` honours `notify`.** The option was in the
  tool's schema from 3.42.2 on, but the in-process tool never passed it
  to the launcher: every row was stored without it and its owner got no
  notice when the job ended.

## 3.42.5 - 2026-10-09

### Fixed

- **A hidden cousin's jobs and artifacts follow the show-hidden
  toggle.** The Jobs view listed them, and the artifacts tab listed and
  counted them, while the same cousin's sidebar row and loops were
  hidden. They now show only with the toggle on; each list says how many
  it leaves out.

## 3.42.4 - 2026-10-08

### Fixed

- **A rollover's handoff is no longer cut short by a result from
  before its request.** On resume the CLI can run a turn of its own (the
  notice for background tasks the old process left behind); its result
  was still unread when the handoff request went in, and the exchange
  took it as the answer within a fraction of a second, so the generation
  ended on an emergency handoff. The request is now answered by the
  first result after its echo, the rule every turn already follows.

## 3.42.3 - 2026-10-08

### Changed

- **Artifacts have their own tab in the Jobs view**, with their count,
  instead of a panel under the job list that nobody scrolled to. An
  empty list says how rows get there (a job started with artifacts, a
  media render from 3.42.2 on, `cousin-artifact add`). Past the list's
  100 rows the tab says "100+".

## 3.42.2 - 2026-10-08

### Fixed

- **A job's end notice comes from a reserved sender** (3.39.0's
  `notify`): it said `cousin-job`, which is not one of
  `delivery.FRAMEWORK_SENDERS`, so a peer could have passed for it; it
  says `framework` now. Its transport branch is classified in the lane
  audit like the meetings and loops ones.

3.38.0 through 3.42.1 were never tagged: they ship together in this
release (the notice above was wrong in 3.39.0 to 3.42.1).

## 3.42.1 - 2026-10-08

### Fixed

- **A runner killed mid-rollover finishes that rollover once** (#286,
  point 4). Killed after the handoff, the restart resumed the old
  session and asked it for a second handoff, overwriting the first.
  Killed after the new session existed, the restart started a fresh
  session with its own boot, then ran the rollover again with an
  emergency handoff and a second boot. Killed after the generation
  moved, the restart archived and bumped it again; killed with the
  digest queued, it put a second digest. `data/rollover.json` now
  records the rollover's phase until the flip row closes (handed off,
  bumped, digest queued): the restart takes the ended generation from
  it and skips what is done, so the handoff stays (`"handoff": "kept"`),
  the generation moves once, one digest boots the new session, and a
  start whose old session was already ended makes no boot of its own.
  A digest put just before a kill (its journal write not yet done) is
  adopted, not put twice. The start hooks run again on a rerun, so they
  are assumed idempotent. Shown by real processes killed at
  `rollover.handed_off`, `rollover.connected`, `rollover.bumped`,
  `rollover.digest_put` and `rollover.digest_queued`
  (`tests/runner/test_crash_rollover.py`).

## 3.42.0 - 2026-10-08

### Added

- **The upkeep headline counts a cousin's own schedules, and has an
  alarm** (#288). `cousin-upkeep` and the console's Tokens page lead
  with upkeep plus self (`headline_share`): heartbeats, boots and
  memory proposals plus the prompts a cousin scheduled for itself and
  the job notices it asked for, with the framework's share alone after
  it, because the framework's share alone hid a cousin's polling. A new
  `[agent] upkeep_alarm_percent` (0 is off; the console's agent
  settings edit it): hourly, the loops daemon measures the last 7 days,
  and over the alarm (on a spend of at least $1) the `upkeep:<slug>`
  health row fails with the numbers; the Tokens page marks the cousin
  on its 7-day view.

## 3.41.2 - 2026-10-08

### Docs

- **The README says what a cousin is for** (#289): an AI session is
  disposable, the cousin is not; and the boundary table's three
  conclusions in plain words (reads are never stopped, the primary
  session's writes are never gated, on `opencode` and `tmux` every
  write is policy).

## 3.41.1 - 2026-10-08

### Fixed

- **A job whose starter died before the fork no longer stays running
  forever** (#286). Its row had no pid, which the lost-job check skips,
  so it stayed `running` until the 24-hour reap. A row `cousin-job
  start` forks itself (a new `launched` column) with no pid 60 seconds
  after it started is now marked `lost` (`[lost: its command was never
  started]`), and a `notify` job tells its owner. A hook-tracked
  background shell, which never records a pid, is not such a row.

### Added

- **Crash points** (#286): `crashpoint("name")` SIGKILLs the process
  when `COUSIN_CRASH_AT` names the point (`name:n` for the nth hit),
  read once at import. Tests run a real `cousin-job` killed after the
  row is registered, after the command exited and after its artifacts
  are recorded, and check the stores: no row stays `running`, the lost
  notice comes once, a lost job's artifacts still name it.
- **`test (tmpfs)` in CI**: the suite's three shards with every
  temporary file on `/dev/shm`, so a race that needs a fast disk shows
  by design.

## 3.41.0 - 2026-10-08

### Added

- **The tool gate refuses the usual ways around a repository's git
  hooks** (#287). Before any policy.toml pattern, and with no policy.toml
  at all, on the `sdk` kind and the `opencode` kind (the opencode plugin
  gets the same rules first; the `tmux` pane does not), the framework
  denies `git commit`/`push` with `--no-verify` or a prefix of it, `git
  commit -n` alone or bundled, setting `core.hooksPath` in any case or
  quoting, `GIT_CONFIG_*` in the environment, `SKIP=` and `HUSKY=`, and
  changes under `.git/hooks`. A policy.toml cannot turn them off. It is a
  speed bump against an honest mistake, not a wall (an alias or a script
  spells the same thing); the gate that holds is the remote's, required
  CI and branch protection.

## 3.40.1 - 2026-10-08

### Docs

- **What is authoritative** (#285): `docs/reference/state.md` lists
  every store the framework writes (a cousin's memory, its active
  state, its runner and transport, the install), its level (raw event,
  transactional, projection, context, authored, config), its writer,
  what it is rebuilt from and which one wins on conflict.
  `tests/test_state_doc.py` fails for a `.db`, `.jsonl` or `.json` name
  in `cousin_lib` the page does not name and its not-a-store list (config,
  another program's files) does not list.

## 3.40.0 - 2026-10-08

### Added

- **A claim can name the job or artifact it was built from** (#284).
  `derived_from` takes `job:<id>` and `artifact:<id>` (checked to
  exist, kept as written), and one named in a decision's reasoning or
  a cite is linked on its own. `why`, its CLI print and the console's
  why tree show each as an L2 node: an artifact with its path (never a
  private one's), sha256 and commit, leading to the job that built it;
  a job with its status, exit code, title, summary and artifacts. A
  media render is now a private artifact of its job: its path stays
  with its owner, the chain shows its sha256 and job. The memory tool's
  `derived_from` description says so; `--apply-homes` updates it.

## 3.39.0 - 2026-10-08

### Added

- **Push instead of polling** (#282). A job started with `--notify`
  (the job tool's `run` with `notify`) puts one row in its owner's
  inbox when it ends, done, failed or lost, with its status, exit code
  and log path: source `job`, on the `system` thread, ranked with a
  schedule. A meeting with a facilitator tells the facilitator when the
  floor comes back after a round, so a meeting the user only listens to
  needs no polling. A job marked lost and closed later by its runner
  notifies again, saying it was marked lost and how it really ended.
  `cousin-upkeep` counts a `job` notice as self, like
  a schedule. The registry's job tool gains `notify`; `cousin-upgrade
  --apply-homes` adds it to existing homes.

## 3.38.0 - 2026-10-08

### Changed

- **An idle generation skips its daily flip** (#280). When every inbox
  row since the generation started is upkeep (heartbeats, its boot, a
  flip, memory proposals), the daily flip would buy a handoff and a
  boot and carry nothing. It is skipped, its day is marked done, and the
  tick reports it in `idle_flips`; the generation flips at the first
  daily point after it does any work. A flip by hand, a timed flip and
  a rollover on context pressure are unchanged. `upkeep.generation_idle`
  is the test; a missing or unreadable inbox is never idle. An idle
  generation whose recorded prompt snapshot no longer matches (a new
  rule, a law line, a registry change) flips anyway, so the edit reaches
  it; the fingerprint is `runner/snapshot.fingerprint`, shared with the
  runner. The daemon prints each skip.
## 3.37.12 - 2026-10-08

### Fixed

- **A torn line in a JSONL log no longer takes the next entry with it.**
  A writer killed mid-append leaves a line with no newline; the next
  append wrote straight after it, gluing a good entry onto the
  fragment, and readers lost both (shown on a live install: entries a,
  b, c written around a torn line read back as a, c). Every line log
  appends through `jsonl.append_line` now (the archives, job logs and
  the memory import keep their own appends, listed with why in
  `tests/test_jsonl.py`): a newline first when the file does not end
  with one, then the whole line in one write, and a short write raises
  instead of passing for a landed entry. A kill now costs at most the
  line it cut. This is atomicity against a kill, not durability against
  a power loss: only a caller that asks gets an fsync (the dream
  journal does).

## 3.37.11 - 2026-10-08

### Fixed

- **A resumed sdk session no longer keeps an old system prompt or tool
  list.** The CLI's prompt snapshot records the system prompt and the
  tools on a session's first request and sends that record on every
  resume. A session started before an edit kept the old text and
  schemas across restarts: a cousin could not set `scope`,
  `valid_until` or `depth` though the registry had them and the
  handler took them, and a new law line or operator rule did not reach
  it until its next rollover, though 3.21.0 called rules effective at
  the next start. `data/runner-session.json` now records a hash of
  what the session started with (`snapshot`: the composed system
  prompt with the version held fixed, the registry's tools and the
  cousin's own MCP servers). When the first init proves a resume and
  what the runner serves now differs, or the file has no record, the
  runner asks for a rollover: a handoff, then a fresh session that
  records the new snapshot. A lost resume starts fresh as before. The
  first turn after such a resume still runs with the old snapshot; the
  rollover follows it. A release's version number alone moves no
  snapshot; a release that changes the contract text or the shipped
  registry (after `--apply-homes`) rolls sdk sessions over once.
- **The upgrade to this version rolls every sdk session over once.** No
  session file on file has a record yet, so each sdk cousin (side
  sessions included) hands off and boots fresh after its first turn:
  one handoff and one boot per sdk cousin and per side session. A switch from `tmux` to `sdk`
  rolls over once too: the tmux session's file has no record, and its
  recorded tools were the tmux kind's.

## 3.37.10 - 2026-10-08

### Fixed

- **A hive node's check-in and inbox poller stop together.** `stop()`
  stopped them one after the other, each given up to 5 s, and either
  can be inside a call to the queen when it is asked, so a slow queen
  could make a SIGTERM take the sum of both. Both are told first and
  joined after, so they wind down together; the server, the replies in
  flight and the retrier still stop in turn after them.

## 3.37.9 - 2026-10-08

### Fixed

- **A tmux runner that starts while the CLI writes reads that line
  whole.** It started reading the transcript at its size, which can
  fall in the middle of a line the CLI is still writing; the rest of
  that line then read as an unparsed fragment. It starts just past the
  last complete line now.

## 3.37.8 - 2026-10-08

### Fixed

- **A cousin that starts idle reads as idle, not "starting".** A
  runner's state machine reports only changes, and it starts in idle,
  so a runner that came up (a restart, a deploy) and waited for work
  wrote no state at all: the fleet table and the reasoning pane showed
  it "starting" until its first turn. The state it starts in is written
  once at start now.

## 3.37.7 - 2026-10-08

### Fixed

- **An interrupt right after a result reaches a carried message every
  time.** When a message was written to the CLI before a turn's result
  but its turn had not started yet, an interrupt is meant to reach it.
  The runner marked the message carried only on its next read, after
  the turn's bookkeeping (usage, the result's memory), so an interrupt
  that arrived during that bookkeeping was dropped, and the same one a
  moment later went through: which one won depended on how fast the
  disk wrote. It is marked carried at the result now.

## 3.37.6 - 2026-10-08

### Fixed

- **A tmux cousin's restart no longer delivers a message twice.** A
  runner that starts up while the CLI is mid-way through taking a
  message it adopted from the runner before could handle that turn's
  start twice (once in its recovery scan, once in its normal read),
  or decide the CLI had not taken the message, put it back in the
  queue and type it again. The recovery scan now stops where the
  normal read begins, and a message stays claimed while the transcript
  has grown past what the runner has read.

## 3.37.5 - 2026-10-08

### Fixed

- **A cousin with an accented name reaches an external peer.** 3.36.3
  let Totò send under its own name, but the receiving install's
  display-name check was ASCII only, so the message was refused there.
  A display name may now carry ASCII letters with accents and the
  Latin letters ø, æ, œ, ß, ł, đ, þ and ð, on both sides. Every other
  letter is still refused, since it passes for an ASCII one (a Cyrillic
  "А", a small capital "ᴊ", an IPA "ɑ", a fullwidth "Ａ"); and the
  receiver compares a name with its operator's, its cousins' and the
  framework's own with the accents dropped and those letters spelled
  out, so an accent alone never passes for one of them.

## 3.37.4 - 2026-10-08

### Fixed

- **A name keys one thread however its accents were typed.** The
  thread key lowercased the name and replaced spaces but kept its
  Unicode form, so "Totò" sent composed and sent decomposed (as some
  terminals and keyboards do) landed in two threads. Names are
  normalized to NFC first, in the framework and in the hive node alike.
  A thread already stored under a decomposed key keeps that key.

## 3.37.3 - 2026-10-08

### Fixed

- **The opencode sweep no longer misses a child caught mid-exec.** A
  process's environment reads empty for a moment while the kernel
  sets up the program it exec'd, so the marker sweep could not see a
  child the server was starting at that instant, and one empty pass
  ended the sweep for good (the leftover's pidfile is already gone by
  then). A pass that kills nothing is now confirmed by one more, 50 ms
  later; two empty passes end it.

## 3.37.2 - 2026-10-08

### Fixed

- **A hive node stops cleanly, and retries what it could not tell
  home.** The node's `main` served until killed: a SIGTERM (a restart,
  `systemctl stop`) ended the process mid-whatever, a reply being
  written included, and it never started the node's retrier, so a
  tell-home that failed once (3.33.0's retry) was never tried again on
  a real node. `main` now starts the whole node and turns SIGTERM and
  Ctrl-C into `node.stop()`, which stops taking sends and waits up to
  30 s for the replies in flight (looking again for one a late send
  started), and logs any still running.

## 3.37.1 - 2026-10-08

### Fixed

- **The console loads on Safari before 16.4 again.** 3.36.4's table
  rows were split with a regex lookbehind, which those browsers cannot
  parse: the whole chat page failed to load there, not just the
  tables. The cells are split by a plain scan now, and a test refuses a
  lookbehind in any console script.

## 3.37.0 - 2026-10-08

### Added

- **A job records what it built.** `cousin-job start shell --artifact
  PATH` (repeatable) with `--artifact-commit SHA`, and the job tool's
  `run` with `artifacts` and `commit`, name the files the command
  builds. When it exits 0, each one is recorded as an artifact of the
  job (path, sha256, size, the commit) before the row closes, with a
  line per file in the job's log; one that is not there fails the job
  with the reason, though the command exited 0. A cousin building an
  image names it once and the artifacts store fills itself, instead of
  waiting for a `cousin-artifact add` nobody remembered to run.

## 3.36.5 - 2026-10-08

### Fixed

- **The marker sweep kills a dying process once.** A process SIGKILLed
  in one pass but not yet scheduled to exit (a loaded or stalled CPU,
  or an uninterruptible sleep) was still listed in the next, so
  `kill_marked` signalled and counted it again, spent every pass on
  it, and `reap_leftover` reported its pid up to five times.
  A pid the sweep already signalled is now dying, not new: it is not
  killed or counted again, and a pass that finds only such pids ends
  the sweep.

## 3.36.4 - 2026-10-08

### Fixed

- **A cousin on its lane's default model names it.** The Overview table
  and the cousin's card showed `-` for a runner cousin with no
  `[agent] model`. They show the model its session reported at start,
  marked `(default)` (the sdk lane reports one; an opencode cousin with
  no model of its own, or one that has not run yet, shows "lane
  default"); the fleet
  row carries it with `modelDefault` true.
- **The dreaming line says "2m ago", not "2m ago ago".**
- **Tables read on a phone.** A wide table in a chat message scrolls
  sideways instead of wrapping each cell letter by letter, and the
  reasoning pane renders a markdown table as a table instead of raw
  pipes.
- **Recall links stay home-relative for a home reached through a
  symlink**, so the pane's link to a recalled file opens it; and the
  note for a stream from an older runner that did not list its recall
  hits says so.

## 3.36.3 - 2026-10-08

### Fixed

- **A cousin whose own name has an accent can send under it.** The
  check on `--from` ran the plain-name pattern, which is ASCII only,
  before it compared the name with the cousin's own, so Totò was
  refused its own name and the opencode send tool, which always passes
  `--from`, could not send at all. The cousin's own name and slug pass
  whatever their letters; any other name is checked as before: refused
  to a local cousin, and to an external peer allowed only as a plain
  ASCII display name.

## 3.36.2 - 2026-10-08

### Fixed

- **A stale registry refuses a `depth` of 0 too.** The 3.36.1 check
  skipped every value equal to `False`, and `0` is: `why` with `depth`
  0 on a copy that maps no `depth` was still dropped. Only an unset
  value (none, false, an empty string or list) is skipped now.
- **Correction to 3.36.1's notes.** The values it migrated were dropped
  only on the `tmux` kind, the one that reaches tools through the stdio
  server; the `sdk` and `opencode` kinds call the library in process
  and never lost them. And nothing syncs a registry at a start: a home's
  copy is updated by `cousin-upgrade --apply-homes` or `cousin-spawn
  SLUG --sync-template --apply`.

## 3.36.1 - 2026-10-08

### Fixed

- **A cousin's registry gets the framework's changed text, not only its
  new keys.** The registry sync corrected only a hand-kept list of old
  descriptions, so `options` and `argv` a release changed never reached
  an existing cousin: `remember` still mapped no `scope` or
  `valid_until`, `why` no `depth`, `obsolete` no `entry`, the operator
  send no `video`, `job start` had no `--` before its title, and the
  job `kind` still offered the retired `shell`. On the
  stdio MCP path (the opencode and tmux lanes) a call with those
  replied as done and dropped them. The old values now come from the
  registry's git history, a property's whole table as well as its
  string fields (`cousin_lib/registry_history.py`, regenerated
  with `python -m cousin_lib.registry_history --write`; a test fails
  while one is missing), and `cousin-upgrade --apply-homes` or the next
  start rewrites each one that is still exactly what a release shipped.
- **A `#` inside a quoted string no longer hides the rest of a table
  from the sync.** The 3.36.0 `derived_from` description names
  `raw:<file>#<line>`; the sync read that `#` as a comment, and every key
  after it in the shipped table was invisible to it.
- **The stdio MCP path refuses a property it cannot pass on.** A value
  the tool's schema offers but no command of the tool maps is an error
  naming `cousin-upgrade --apply-homes`, never a silent drop.

## 3.36.0 - 2026-10-08

### Added

- **A claim links to what it was built from without the cousin looking
  up ids.** `derived_from` (the memory tool's list, `--derived-from` on
  `remember` and `decide`) takes the refs recall and search show,
  `raw:<file>#<line>` or a `memory/raw/<file>#<line>` path in the
  cousin's own home, and stores the id of the entry each one names; a
  ref to a missing line or to another cousin's home is refused. Every
  raw ref, and every entry id of the cousin's raw memory, named in a
  decision's reasoning or cite or in a fact's cite joins `derived_from`
  on its own (a commit sha of the same length is not linked). A recall
  line shows the entry's id beside its ref, and the system prompt's
  memory section tells the cousin to pass the ref when a decision rests
  on a recalled entry. The console's "why" button walks what this
  links.

## 3.35.1 - 2026-10-08

### Fixed

- **The reasoning pane reads every event the runners send.** A reply or
  send gate that sends a turn back is now a line naming the threads
  (`reply gate · sent back once, no reply to ...`), and the send-back
  message after it is that line's tooltip instead of a new turn divider.
  The opencode lane's repeat nudge, the runner's SDK and CLI version
  check, and the opencode lane's boot report (MCP, policy plugin,
  perimeter) go into the boot group when they hold and show as a line
  when they don't. A gate line says when a reply was written as text,
  and a repeat gate that ended the turn says so. The rest of what the
  lanes send reads as a line too: a compacted context, a reconnect, a
  restart note, a retry, a stall, a denied or asked permission, a hook
  error, a memory update, a config change, a failed resume or connect,
  a cost cap, and the tmux lane's pane events; the CLI's bare notices
  (status, informational, notification) are no row. Every subtype and
  kind the runners emit has a reading, and a test reads that list from
  the runners' sources, so a new one cannot land as raw JSON unnoticed.

## 3.35.0 - 2026-10-07

### Added

- **Build outputs as rows.** `cousin-artifact add FILE --job N --commit
  SHA --note TEXT` records what a job built: the file's path, sha256 and
  size, measured then, with the job and the commit it came from. `list`
  shows them (by owner, path or job), and `verify` or `list --verify`
  says whether each file is still the recorded one (`ok`, `changed`,
  `missing`, `unreadable`); `rm` drops a row. A file on a build host is
  recorded with `--host H --sha256 X --size N` and hashed over ssh only
  on `--remote`. A private row (`--private --label L`) keeps its path and
  host in the owner's home (no note or commit), and only the owner can
  verify it. The console's Jobs page lists them with a quick check (size
  and mtime, no hashing), a per-row hash and remove (`GET
  /api/artifacts`, `GET /api/artifacts/<id>/verify`, `DELETE
  /api/artifacts/<id>`). It replaces the path-plus-checksum notes that
  went stale in STATUS.md. The store is `data/artifacts.db`, readable by
  every cousin: a path there is visible to the whole install.

## 3.34.0 - 2026-10-07

### Added

- **How much each cousin spends on keeping itself going.** The new
  `cousin-upkeep` (and a panel on the console's Tokens page, from
  `GET /api/tokens/upkeep`) splits each cousin's spend over the last N
  days into upkeep (turns that only answered the context heartbeat, a
  boot or flip digest, or a memory proposal), self (prompts
  the cousin scheduled for itself, shown apart because a self-set
  heartbeat looks like a reminder: upkeep is a floor, upkeep + self a
  ceiling), work (chat, meetings, reactions, hooks, loops, background-task
  turns, and any heartbeat a message joined) and other. It is measured
  from what the runner already wrote, its stream's `result` and `usage`
  events and the inbox rows, so history counts too. Tokens include cache
  reads; dollars on a login lane are the usual estimate.

## 3.33.0 - 2026-10-07

### Added

- **Messages between machines are retried instead of dropped.** A hive
  node (runtime 0.3.0) used to send a tell-home or a `/hive/msg` once:
  with the queen away, the message was lost. Now it holds what the queen
  did not take for now and sends it again under the same id (at least
  15 s, 30 s, 1, 2, 4 and 5 minutes apart, nothing after 14 minutes), and
  the queen shows it once even if an earlier try landed. A node's
  `/api/send` takes an optional `msg_id` and answers a repeat, even two
  arriving at once, with the row it already stored (`duplicate: true`).
  The console puts one `msg_id` in each send it proxies to a remote node
  and tries again after 1 s and 2 s on no answer or a 5xx, and
  `cousin-hive send` retries no answer or a 5xx the same way (not a
  refusal). Update the runtime on each node: an older node ignores
  `msg_id`, so a slow send tried again is stored twice there. A node's
  held messages live in its memory: a node restart drops them, and its
  log names them.

## 3.32.2 - 2026-10-07

### Fixed

- **A restart says how to check a call that left no result.** When a
  cut turn's list has a call marked `STARTED, NO RESULT`, the note now
  says how to look at its effect instead of running it again: compare
  `git ls-remote` after a push, read the remote state over ssh first,
  read the chat history after a send, read the file after a write.

## 3.32.1 - 2026-10-07

### Fixed

- **The heartbeat sends the open loops, not whole files.** It pasted
  every changed `CLAUDE.md`, `STATUS.md` and `MEMORY.md` up to 6000
  characters and called that the "AUTHORITATIVE current contents", so a
  cousin got STATUS.md's stale headers and archived sections as current,
  and a long STATUS.md lost its open loops past the cut. Now a changed
  `STATUS.md` sends only its live `## Open loops` section (cut with a
  pointer past 6000 characters), and a changed `CLAUDE.md` or
  `MEMORY.md` gets a one-line pointer instead of its body.

## 3.32.0 - 2026-10-07

### Added

- **`why` walks the whole provenance chain, and the console shows it.**
  `cousin-memory why ID` (and the memory tool's `why`) used to stop one
  hop from the entry. It now follows `derived_from` back to the chain's
  roots and forward through everything built on it, indented by hop, up
  to 12 hops; `--depth N` (the tool's `depth`, held to 1-12) stops
  sooner. An entry a limit cut says `(and further)`, and one already on
  the same path is shown as a cycle, never walked again. In `--json`
  each entry carries its next hop as `built_from` / `built_on_by`. On
  the console every claim card under history and tensions has a "why"
  button that opens the same chain, read from the new
  `GET /api/memory/<slug>/why`. An existing cousin gets the tool's
  `depth` once its own `mcp-registry.toml` is updated.

## 3.31.0 - 2026-10-07

### Added

- **A fact can say what it holds for and until when.** `remember` takes
  `--scope` ("board rev A") and `--valid-until` (a `YYYY-MM-DD` date,
  through that day, or a time), as do the memory tool (`scope`,
  `valid_until`) and the console's memory write form. Past its end (or
  an obsolete mark, whichever comes first) the fact leaves `tensions`,
  and the distilled views and the boot packet from their next rebuild,
  as a retired claim does, with nothing written: raw keeps it.
  Proactive recall, `cousin-memory recall` and `history` label it
  `expired`; a live one shows its scope and end in its distilled line,
  on its claim card and in a dreaming pass's slice. An existing cousin
  gets the tool's two new arguments once its own `mcp-registry.toml` is
  updated.

## 3.30.0 - 2026-10-07

### Added

- **A message to another install is retried instead of lost.** A send
  to a signed external peer used to be one attempt: a network blip, a
  timeout or a peer restarting lost the message. Now a send that can't
  be confirmed (5xx, 429, a connection error, a broken-off answer, a
  timeout) goes to an outbox and answers `queued: true` with its
  `msg_id`. The loops daemon sends it again (at least 15 s, 30 s, 1, 2,
  4, then 5 minutes apart) under the same id, re-signed with a fresh
  time, so the peer's gate shows it once even if an earlier try had
  landed (a 409 counts as delivered). Nothing is sent more than 14
  minutes after the first try started; any other 4xx ends it at once.
  The sending cousin gets a `system` item saying whether it was
  delivered. A pass sends for at most 20 s and stops trying a peer after
  its first failure, so a dead peer never holds the loops tick. See the
  outbox with `cousin-chat outbox`, on the console's System page, or at
  `GET /api/system/outbox`. A legacy peer (no `token_file`) is still
  sent once. The gate now answers 404 (final) instead of 502 for a
  cousin with no runner kind.

## 3.29.0 - 2026-10-07

### Added

- **A job whose process died is marked `lost` at once.** A job started
  with a command closes its own row when the command exits, so a row
  still `running` with no live runner means it was killed, ran out of
  memory or the machine rebooted. Until now it stayed `running` for 24
  hours. `cousin-job list`, `show` and `tail -f`, the `job` tool's
  `list` and `show`, and the console (within seconds, from its event
  stream) now mark it `lost`, with `[lost: its process is gone]` on its
  summary. The runner's pid is checked against its stored start time and
  boot, so a reused pid or a clock step is never taken for the job, and a
  runner that does finish later still closes the row. Worker loops now
  record their runner's pid too. `lost` is a new job status: amber with
  its own filter on the Jobs page. A row with no recorded pid (a `start`
  with no command, a hook-tracked background shell) is never marked lost.

## 3.28.2 - 2026-10-07

### Fixed

- **A message the cousin will never see no longer answers ok.** When a
  send stored its row but the cousin's inbox did not take it (the inbox
  write failed), the sender still got `ok: true` and the message sat
  unread. Now nothing is kept (the row is removed again, no chat hook
  fires) and the sender is told: the console answers `503` with
  `stored: false`, `cousin-chat send` exits 1, the runner's `send` tool
  fails with the reason, the Telegram bridge tells the sender "Not
  delivered: ...", and an external peer's `/peer/send` answers 502 with
  its id freed so its retry is delivered. A send again leaves one row.

## 3.28.1 - 2026-10-07

### Fixed

- **A clone made under a strict umask builds a working image.** `COPY`
  kept the checkout's modes, so a clone under `umask 077` gave the
  container user an entrypoint it could not read and the container
  restarted in a loop. The build now makes the source tree world-readable
  (0755 directories and executables, 0644 the rest) before installing it.

## 3.28.0 - 2026-10-06

### Added

- **The reasoning pane shows what was recalled, not only how much.** A
  turn's "recall N" chip names the memories, and an open turn lists them:
  name, where it lives, truth level and similarity, each one opening to the
  memory itself. A message recall skipped says why. The runner's `recall`
  stream event now carries `text` (the `[fw-recall]` line the cousin got)
  and `items` (`name`, `collection`, `rel` as the console's memory search
  gives it, `similarity`, a raw entry's `level`) next to `hits`.

## 3.27.3 - 2026-10-06

### Fixed

- **A cousin you stopped no longer counts as failing.** `cousin-health`
  and the console's top-bar count listed every supervisor child that was
  not running, so each runner held down by a `stop` showed as a failure.
  A child stopped because its cousin is held (`<home>/run/held`) is now
  left out; a runner stopped for a login still counts. Each row of
  `cousin-supervisor status` gains `held`.

## 3.27.2 - 2026-10-06

### Fixed

- **A cousin reading a large image no longer loses its turn.** On the
  `sdk` lane, a `Read` of an image comes back as one stream message
  holding the whole file, and the Agent SDK refuses any message over
  1 MiB by default: an image over about 750 KB ended the turn with
  "JSON message exceeded maximum buffer size", the drain timed out and
  the runner reconnected, leaving the message that started the turn
  unanswered. The runner now sets the SDK's `max_buffer_size` to 32 MiB.

## 3.27.1 - 2026-10-06

### Fixed

- **The handoff refuses a wrong-shaped `active_threads` or `learned`
  instead of writing it.** `active_threads` given as one string was
  iterated per character, so the next generation's task packet read
  "- p", "- e", one line per letter. `learned` given as a string failed
  only after STATUS.md was already rewritten. Both are now checked
  before any file is written, each `learned` item for a `topic` and a
  `fact` too, and the tool error says the expected shape. The framework
  contract and the handoff request now state both shapes, so the model
  is told them, not only refused. The contract's bytes change, so each
  `sdk` or `opencode` cousin's prompt cache starts over once, at its
  restart.

## 3.27.0 - 2026-10-04

### Added

- **The peer gate: a peer's message gets an answer, or a deliberate
  silence.** On the `sdk` and `opencode` lanes, a turn on a peer cousin's
  message that ends without `send` to that peer is sent back once, the way
  the reply gate sends back an unanswered operator or person turn: answer
  with `send` now, or end the turn again if no answer is due. The reason
  says not to send a thanks back, so two cousins never trade
  acknowledgements. A text-only answer to a peer used to vanish. The new
  `[agent] peer_gate` key (default on, in the console's agent settings)
  switches it independently of `reply_gate`. A send-back owed to both an
  operator and a peer is one prompt naming both, with one `gate` event per
  gate (`"gate": "send"` for the peer's).

## 3.26.7 - 2026-10-04

### Fixed

- **A bare `reply` beside a system thread goes to the one chat thread.**
  When a turn held one operator or person thread and a thread nothing can
  reply to (system, a loop, a schedule, a meeting), a `reply` that named
  no thread was refused as ambiguous, though the reply gate already
  counted such a reply as covering the turn. It now goes to the operator
  or person thread. With a peer live, or a second operator or person
  thread, it is still refused.

## 3.26.6 - 2026-10-04

### Fixed

- **A live turn always reports when it started.** For a moment after an
  Agent SDK turn began, a session's activity (shown in another session's
  digest) said it was running a turn on some threads with no start time,
  and a new turn could briefly show the previous turn's start. The turn now
  stamps its start as it begins, and activity reads the state, the thread
  kinds and the start together.

## 3.26.5 - 2026-10-04

### Fixed

- **Commands close the databases they open.** `cousin-hive` (`mint`,
  `revoke`, `forget`, `nodes`, `import-legacy`) and `cousin-chat-import`
  left their SQLite connections to the garbage collector; they now close
  them when the command is done. Dropping a connection does not close it:
  it sits in a reference cycle, so it and its file descriptor stay open
  until the next collection. A chat store that fails to open (a file
  that is not a database) closes its connection before raising.

- **The test suite reports a leaked resource against the test that leaked
  it.** Each test's garbage is collected when the test ends, so a socket,
  database or file it left open warns there instead of inside a later
  test's captured output. With tracemalloc on (`PYTHONTRACEMALLOC=20`) a
  leak allocated in `cousin_lib` fails its test. An unclosed sqlite
  connection warns only from Python 3.13; sockets and files warn on every
  version.

## 3.26.4 - 2026-10-04

### Fixed

- **Every command finds the framework root from inside the checkout, or
  says what to set.** With `FRAMEWORK_ROOT` and `COUSIN_HOME` unset,
  `cousin-loops` (`flips`, `status`, `requests`, `fire`), `cousin-shared`,
  `cousin-meeting list` and `cousin-migrate` stopped with a traceback, and
  `cousin-watch`, `cousin-chat`, `cousin-job`, `cousin-tracker`,
  `cousin-schedule tick`, `cousin-hive`, `cousin-chat-import` and
  `cousin-mcp --list-tools` refused even when run from the checkout. They
  now use the same discovery as `cousin-supervisor` (a `--root` flag, else
  `FRAMEWORK_ROOT`, else the root a `COUSIN_HOME` names, else the checkout
  you are in) and, outside any install, exit 2 with one line naming what to
  set. `cousin-image`, `cousin-voice` and `cousin-video` report a missing
  root as that instead of "no provider configured". The quick starts keep
  `export FRAMEWORK_ROOT=$PWD`, now described as optional in the checkout
  and needed only to run the commands from elsewhere.

- **The media commands refuse in a different order.** `cousin-image`,
  `cousin-voice` and `cousin-video` now resolve the root before the
  provider, so with neither a root nor a provider the message is the root
  one (still exit 2); with a root, the provider message is unchanged. A
  missing cousin config there is now one line and exit 2 instead of a
  traceback. A command that finds the root this way exports it as
  `FRAMEWORK_ROOT`, so the processes it starts see the same install.

## 3.26.3 - 2026-10-04

### Fixed

- **On `opencode`, the reply gate's send-back names the tool and the call
  form.** A free model wrote the reply as text shaped like a call
  (`cousin_reply({text: "hi", thread: "operator:ana"})`), and the same again
  after the send-back, so nothing reached the person and the quick start's
  tier 2 check went red. The lane's send-back now says the tool is
  `cousin_reply` here, that a call written out as text does nothing, and to
  call it with `text` (and `thread` when two threads are live). When the
  run's text held such a call, it opens with "You wrote the `cousin_reply`
  call as text: it was not sent." and the `gate` event carries
  `"written_call": true`. The runner never makes the written call itself:
  only a real tool call acts. The opencode contract says the same up front,
  in one paragraph after "How you answer". The `sdk` lane's send-back and
  contract bytes do not change.

## 3.26.2 - 2026-10-04

### Fixed

- **`cousin-doctor identity` skipped lines that merely said "verify" or
  "shape".** Both counted as words about a command's syntax wherever they
  stood, so a line that verified a backup and then told the cousin to run a
  terminal command was never reported. "shape" now counts only as a
  command's shape ("a CLI's shape", "the shape of `cousin-chat send`"), and
  "verify" no longer counts alone.

### Changed

- **A distinction fix keeps its audience.** When an identity line gives a
  command to the operator or to peers ("`cousin-reply` = operator only",
  "for peer cousins"), the fix now names the audience with the tool:
  "rewrite the distinction in tool terms: operator: the `mcp__cousin__reply`
  tool; peers: the `mcp__cousin__send` tool".

## 3.26.1 - 2026-10-03

### Fixed

- **The supervisor could hang on SIGTERM or SIGHUP.** Its signal handlers
  set a `threading.Event`, which takes a lock; a signal that arrived while
  the main thread held that lock (inside its own wait or clear) left the
  handler waiting on itself, and the supervisor never exited. The handlers
  now only set flags, which the loop reads within a tick.

## 3.26.0 - 2026-10-03

### Added

- **`cousin-doctor identity` checks a cousin's identity text against the
  facts the framework owns.** It reads the authored part of `CLAUDE.md`, the
  self-portrait and the open loops of `STATUS.md`, and reports each line that
  contradicts the cousin's lane (a `cousin-*` command a served tool replaces,
  mapped from the registry), its account (a subscription or API-key claim
  against the account kind), its peers (a cousin said to be unable to message
  it when it can) or its tools (an `mcp__cousin__` tool the registry does not
  serve), with the line number, the fact and its source, and the fix. Negated,
  dated, conditional and fallback lines are not reported.
  Lines about a command's syntax are not reported, a line stating a
  distinction between commands gets a fix that keeps it in tool terms, a long
  line is shown around the matched phrase, and the summary counts a claim
  repeated across files once more as distinct (`billing 4 (1 distinct)`).
- **`cousin-doctor --cousin SLUG`** limits every check to one cousin.

## 3.25.1 - 2026-10-03

### Changed

- **The house rules in `templates/shared/` gained what installs had added
  to them.** First principles applies in every domain, not only code;
  SHOULD NOT has its own definition; the boot check covers every host and
  the STATUS narrative is dated and never edited; each entry point gets a
  test that runs it as a subprocess, and a probe is checked before a defect
  is declared; elimination experiments are not evidence, and a degraded
  surface that still works is a defect to report; a killed wrapper leaves
  its children running. The seven take about 5000 characters, and
  the shared layer's limit rises from 6000 to 8000 (about 2000 tokens) so an
  install keeps room for rules of its own. An existing install keeps its own copies:
  `cousin-shared templates --full` shows the difference.
- **The README says isolation is policy, not permission.** Every cousin
  runs as one OS user; the sdk lane's tool gate on a subagent is what
  separates them, and 0700 homes and the 077 umask keep out other users
  and uids, not one cousin from another.

## 3.25.0 - 2026-10-03

### Added

- **`cousin-upgrade --switch` moves the code and restarts every process on
  it, in order.** It fetches, refuses a checkout with tracked changes,
  checks the target out detached, reinstalls with `pip --no-deps -e`
  (changed dependencies need `--deps`) and checks a fresh interpreter
  imports the target. It then restarts the loops daemon, the console and
  each runner through the supervisor, each confirmed by the release it
  reports before the next; a runner mid-turn is waited for, then left
  pending, and the calling cousin's own runner restarts last, detached,
  with its environment passed explicitly. The first failure stops the run
  with rollback steps; `data/upgrade.json` records the from-ref and every
  restart, and `cousin-upgrade --restart` finishes what was left.
- **Each long-running process says which release it runs:** the console,
  the loops daemon and each runner write `run/versions/<name>.json` (pid,
  version, commit, checkout) at start.

## 3.24.0 - 2026-10-03

### Added

- **The tracker keeps a history and appends notes.** `cousin-tracker
  update ID --add-note TEXT` appends a dated, signed line
  (`YYYY-MM-DD HH:MM UTC who: text`); `cousin-tracker show ID --history`
  prints every change to the item, oldest first. The database gains a
  history table on first open. The console returns the history from
  `GET /api/tracker/<id>`, accepts `add_note`, and shows the history and an
  add-note box in the edit panel; the tracker tool accepts `add_note` and
  `history` (an install's tool registry lists them, see docs/mcp.md).

### Fixed

- **A tracker update no longer loses data.** `--notes` still replaces, but
  the old text, like every field change, is kept in the history with who
  changed it and when. The console's edit form sends only the fields you
  changed, so it no longer overwrites a note added while it was open, and
  `--add-tag` appends in the same transaction as the rest of the update.

## 3.23.2 - 2026-10-03

### Fixed

- **opencode: a long tool call is no longer cut at 600 s.** The runner's
  no-event bound settled the turn failed and aborted the session after
  600 s of silence, and opencode is silent while a command runs; a message
  folded in only looked like the cause. While a call runs the bound is now
  3600 s, as on the sdk lane, and a call still running when a turn ends
  gets its activity line and job close, recorded as an interruption.
- **opencode: a run that keeps making the same tool call is bounded.** At
  three identical calls (a handoff counts by name; a file write resets the
  count) the runner sends one nudge, and a further repeat ends the turn as
  an interruption without losing rows. Each step is a `gate` event with
  `"gate": "repeat"`.

## 3.23.1 - 2026-10-03

### Security

- **`cousin-shared` refuses a path-shaped name.** A slug, proposer or
  file name with `/` or `\` or a leading `.` is refused (exit 2; the
  console answers 400). Before, a `../` slug wrote outside
  `shared/proposed/` and a `../` file read another cousin's home.
- **A cousin sends only under its own name.** `cousin-chat send --from`
  and the `send` tool accept, for a local cousin, only the sender's own
  name or slug; a name that is the target's operator or a framework
  sender is refused for any target, so a cousin can no longer reach
  correction capture or the login-code divert. To an external peer
  `--from` may still be a free-form display name.
- **A cousin closes only its own jobs.** The `job` tool's `done` and
  `fail`, and `cousin-job done`, `fail` and `cancel` run as a cousin,
  refuse a job another cousin started (exit 3); nothing is closed or
  signalled. The console and a shell with no cousin home still close any
  job.

### Fixed

- **Law 11 holds for shared-memory proposals with no filter file.**
  `cousin-shared propose` refuses (exit 3) a proposal whose file name,
  reason or body names a private cousin (`[memory] scope = "private"` set
  in its `cousin.toml`, plus the filter file's protected slugs), and any
  proposal from one. The refusal names the rule, never the name.

## 3.23.0 - 2026-10-03

### Added

- **The gate's allow list is one tested table**
  (`tests/runner/test_gate_allowlist.py`): each surface, each actor
  (primary session, subagent, framework writer) and each way of writing.
  Every read of every path in it must pass, and the known Bash blind
  spots are pinned as allows, so a fix flips them on purpose.
- **An opencode or tmux runner says "no perimeter on this lane" at
  start**, as a stderr line and a `system` `perimeter` event; the cousin
  still runs.

### Security

- **On the sdk lane a subagent may no longer write** another cousin's
  proposal in `shared/proposed/`, the tier's `shared/audit.jsonl`, its own
  cousin's `policy.toml`, `cousin.toml`, `.mcp.json`, `mcp-registry.toml`,
  `chat-hooks.json`, `.claude/settings.json` or
  `.claude/settings.local.json`, or anything under another cousin's home.
  The primary session and the framework's writers are unchanged.

## 3.22.0 - 2026-10-03

### Added

- **`cousin-doctor`**, with one check, `homes`: every cousin home open to
  group or other, each with the `chmod 700 <home>` that closes it. It only
  reads, and says what it buys: on one uid, homes closed to other host
  users and other uids, not one cousin to another.

### Changed

- **New homes are 0700.** `cousin-spawn` creates the home 0700 whatever
  the umask; the runner makes a missing `run/` 0700 before taking its
  lock. Existing homes keep their mode (`cousin-doctor homes` lists them).
- **The supervisor runs under umask 077**, set before it seeds or starts
  anything and inherited by the console, the loops daemon, the runners and
  their tools. In Docker, files the container writes to a bind mount are
  no longer readable by a different host uid.

## 3.21.3 - 2026-10-03

### Fixed

- **A handoff no longer demotes a memory silently.** An entry in the
  `handoff` tool's `learned` list with a framework or tool level and no
  cite was written as a conclusion (law 10) without a word; the handoff's
  result now carries the same `demoted:` line `remember` prints.

## 3.21.2 - 2026-10-03

### Fixed

- **The README's first-user path lost text-only answers.** On the
  `opencode` lane (the quick start's free model) a model that answered an
  operator or person in plain text, without calling `reply`, ended the turn
  and nothing reached the chat surface. The reply gate (`[agent]
  reply_gate`, default on) now applies to `opencode` as it does to `sdk`:
  a run about to end with an operator or person thread unanswered gets one
  more prompt in the same session and turn, with the same reason the `sdk`
  lane's `Stop` hook gives, and a `gate` event; the end after that always
  passes. Both lanes call one decision (`hooks.unanswered_threads`), and
  the console offers the key on `opencode` cousins. A `cousin_reply` whose
  result is an error does not count. The `tmux` lane is still not gated.

## 3.21.1 - 2026-10-03

### Fixed

- **An uncited framework or tool level is demoted, as law rule 10 says.**
  `decide` and `remember` (the CLI, the `memory` tool, the console) write
  a `framework` or `tool` entry that has no `--cite` at `conclusion` (L3)
  and print one `demoted:` line saying which level was asked and why. The
  law's "auto-demote" now holds for framework and tool; an uncited
  `operator` level stays refused, as before, which is stricter than the
  law. The framework's own entries (`framework:<kind>` state changes, job
  closes at `tool`) are written by `record_event`, which does not take
  this path, and keep their level. Law rule 10 is now marked enforced in
  the rules inventory.

## 3.21.0 - 2026-10-03

### Added

- **The operator's standing instructions are in the system prompt.** An
  operator-level (L0) entry whose topic or source carries one of the words
  that file an entry under `preferences.md` ("rule:", "feedback",
  "preference", "prefers", "tone", "register", "style", whole words) is a
  rule for how the cousin works. The newest entry of each such topic goes
  into the system prompt in full, sorted by topic, under "# Your
  operator's standing instructions", after the operator rules every
  cousin follows, on the runner and in the tmux kind's context block. It
  carries topic and text only, so the prompt's bytes change when one of
  those entries changes and at no other time; a retired topic leaves it.
  These entries are no longer repeated in the state digest (neither the
  calibration layer nor the recent raw lines).

### Changed

- **The digest's calibration layer gives way by whole entries.** Its
  ceiling is 2000 tokens (was 800) and its floor 800 (was 300). It holds
  the curated text of `operator-calibration.md`, the other operator
  entries newest first (one line per topic, as in the view), then the
  recent corrections; what does not fit is left out whole and counted in a
  closing `- ... N more not shown` line, in place of the old cut in the
  middle of an entry. `boot.fit` takes an optional per-layer cutter for
  this; every other layer is cut as before.

## 3.20.1 - 2026-10-03

### Changed

- **The shipped law is version 1.3.** Rule 3a now names what the plain
  professional register leaves out when a cousin boots without its
  persona (no pet names, no invented intimacy, no flirtation, no
  in-character flourish), and rule 8 says discretion is for guideline
  rules only: invariants are carried out by the framework or checked
  afterwards. An existing install keeps its own `config/law.md`;
  `cousin-shared templates` shows the difference.

## 3.20.0 - 2026-10-03

### Added

- **`cousin-memory export` and `cousin-memory import` move a cousin's
  memory byte for byte.** Export writes one tar.gz: raw day files, digests
  and monthly archives (the archives not recompressed), the knowledge
  files, `memory/distilled/`, `memory/imported/`, `memory/.trash/`, the
  dream ledger and `data/dreams/`, the decisions log and its archives, and
  `data/template-sync.json`, with a `MANIFEST.json` holding the format and
  framework versions, the source slug, when, and each file's path, kind,
  size and sha256. Search indexes, recall logs, the distiller's stamp and
  the backfill's mark are left out and listed with the reason. Import
  checks every file against the manifest first and refuses on any
  mismatch, refuses a home that already has raw memory unless `--merge`,
  and is a dry run unless `--yes`. A merge appends, as their bytes, the
  lines the home doesn't hold to the file they came from, compares lines
  as bytes and never as JSON, refuses an archive of the same name with
  other bytes and leaves a whole file that differs as the home has it.
  The distiller runs afterwards. Nothing is re-serialized or re-stamped,
  so every entry id, obsolete mark and `derived_from` resolves the same
  in the new home.

## 3.19.0 - 2026-10-03

### Added

- **A daily cost cap per cousin, `[agent] daily_cost_cap_usd`.** US
  dollars a UTC day, off at `0` (the default), on the `sdk`, `opencode` and
  `fake` lanes. The measure is the day's `cost_usd` in the cousin's
  `data/usage.db` (on a login, the API-equivalent price the SDK reports).
  The runner reads the key at every turn start, so a change applies without
  a restart. At or over the cap a turn started by an operator or a person
  runs, with a runner note in its message and a `cap` stream event; any
  other turn (loop, peer, schedule, meeting, system) does not start: its
  message is closed `failed` with `daily cost cap reached: spent $X.XX of
  $Y.YY today (UTC)`, a `cap` event says it was refused, the cousin's
  `cap:<slug>` health row is failing, and the first refusal of the day
  writes `data/cost-cap.json`, which the Telegram bridge sends to the
  operators once that day. A message folded into a running turn, a flip,
  the boot digest and an interrupt are never refused. A dreaming pass and
  other side sessions that write no `usage.db` row are not counted; the
  `tmux` kind writes none and does not read the key.
- **Dollars per day in the console's tokens view.** `GET /api/tokens`
  carries `cost_usd` per day (null for a cousin with no dollar measure) and
  per cousin `cap: {"limit", "spent_today"}`. The view shows dollars today,
  over 14 days and per day, and the cap's spent and limit today, red once
  it is reached. The agent panel edits the cap.

## 3.18.0 - 2026-10-03

### Added

- **`cousin-upgrade --apply-homes` brings each home's registry and
  `.mcp.json` to a release.** It computes the same plan as `--dry-run`, from
  git, prints the homes' part and asks (`--yes` skips the question; without
  a terminal and without `--yes` it exits 2). Per home: the registry is
  copied to `data/mcp-registry.toml.pre-<version>` first (an existing copy
  is never overwritten), then the structural sync adds the missing tables
  and keys and migrates framework values, never a value of the home's own;
  the result must parse strictly and build its tool definitions, else the
  old bytes go back and the home is reported failed. `.mcp.json` is
  refreshed when it would change, CLAUDE.md is still reported only, and the
  code is not switched and nothing restarts. `--home SLUG` limits the set,
  `--prune-retired` removes the entries the release retired instead of
  reporting them. Exit 0 all done, 1 a home is left for a person, 2
  refused.
- **Each home records what its registry was synced to.**
  `data/template-sync.json` holds the release, its commit, when, and
  whether the registry was applied, in step or failed (with the commit it
  started from). The plan starts each home there: an applied home plans as
  in step, a failed one is planned again from where it was.

## 3.17.0 - 2026-10-03

### Added

- **`cousin-upgrade --dry-run` plans an upgrade and changes nothing.** It
  resolves the target (`--to REF`, else the newest release tag in version
  order; an older one only when named) and reads every shipped text from git
  at both refs, so the plan holds before the checkout moves. The report: the
  changelog headings and bold leads in between, whether the dependencies
  changed, the seeded files against the target's templates, and for each
  home the registry keys it would add, the framework values it would migrate
  and the entries the target retired (reported, never removed), whether
  `.mcp.json` would be rewritten, `policy.toml` named and left alone, and the
  CLAUDE.md diff; then the restarts it would do, in order, the caller's own
  runner last. `--json` prints the same plan. Without `--dry-run` it exits 2:
  the apply path comes in a later release.
- **The registry sync takes its texts as arguments.** The shipped registry
  and the CLAUDE.md template can be given as text (a release's, read from
  git) instead of the installed files, and the sync reports the entries the
  release it last synced from had and the new one retired. The table of
  framework-owned values it may migrate is keyed by table and key with the
  old and new value, and covers any value, not only a description.

## 3.16.1 - 2026-10-03

### Fixed

- **The console answers a route's refusal with its own status when it
  runs as `python -m cousin_lib.console.app`**, the way the supervisor
  and the image start it. The module ran twice, as `__main__` and as the
  package module the routes import, so the server caught one `HttpError`
  class and the routes raised the other: a wrong password, a missing
  field or an unknown cousin came back as a 500. `cousin-console` was not
  affected.

## 3.16.0 - 2026-10-03

### Added

- **One lockfile for the agent harness.** `config/harness.lock.toml` names
  the versions the framework is tested with: the Agent SDK, the Claude Code
  CLI its wheel bundles, opencode and the model ids. The unit suite is red
  while `docker/requirements.txt`, the Dockerfile's opencode stage, the
  `sdk` extra, `DEFAULT_MODELS` or the README's opencode model disagree
  with it, so a harness version changes in a pull request of its own.
- **The runner checks the harness at start.** `cousin-runner` compares
  what its kind runs (the installed SDK and its bundled CLI, `claude` on
  PATH, the opencode binary) with the lock, once: a `harness` stream event
  with the versions, and the cousin's `harness:<slug>` row in the health
  record. A mismatch, or a CLI whose version cannot be read ("unpinned
  CLI"), is a warning naming the installed and the locked version, and the
  runner starts. The new `[agent] strict_harness = true` (default `false`)
  refuses it instead, exit 2.
- **A live harness matrix, opt-in.** `COUSIN_LIVE=1 python -m tests.live`
  runs real turns on the host's login (the init tool list of a tool-less
  session, the usage shape with thinking on, the transcript, every locked
  model, one opencode turn) and prints a "tested with" block for a lock
  bump's pull request. It never runs in public CI; without the variable
  every item is a visible skip.

### Install notes

- **The `sdk` extra is pinned exactly.** `pip install -e ".[sdk]"` now
  installs `claude-agent-sdk==0.2.163`, the version the lock names and the
  image runs, instead of the newest 0.2.x of the day. A bare host on
  another SDK version warns at every runner start until it reinstalls.

## 3.15.0 - 2026-10-03

### Added

- **The loops daemon keeps a record of what keeps failing.** After each
  tick it writes `data/health.json`: per component (each cousin's walk, a
  loop's due check, a delivery, distill, requests, one-shot schedules, the
  index refresh, each cousin's dreaming passes, meetings, the tick itself)
  whether it is ok or failing, how many times in a row, since when, and the
  last error. Before, a pass that failed on every tick for an hour was a
  line per tick in the daemon's log and nothing else. `cousin-health` prints
  the failing components first, then a count of the ok ones, plus any
  supervisor child that is not running; it exits 1 when something is
  failing. The console serves the same at `GET /api/health` and shows a red
  count in its top bar that opens the list.

## 3.14.0 - 2026-10-03

### Added

- **`cousin-gate --commits RANGE` checks what a push publishes besides
  the tree.** Each commit message in the range is scanned like a file
  (denylisted names, private addresses, home paths, secret shapes), a
  `Co-authored-by` trailer is a hit, and `--expect-author` makes any other
  author or committer one. The author is checked against that identity,
  not the denylist, because the one legitimate author may be a listed
  name.

### Changed

- **The tests use the invented cast only.** A few tests and a comment
  still carried real names from the install they were written on; they
  now use the cast `docs/development.md` names.

## 3.13.0 - 2026-10-03

### Fixed

- **An sdk cousin's own MCP servers are no longer on the CLI's command
  line.** The SDK wrote every server inline as `--mcp-config <json>`, so a
  value written literally in `.mcp.json` (an `env` value, a header) was
  readable by every local user (`ps`, `/proc/<pid>/cmdline`). The home's
  and the plugins' servers now go to a private file,
  `data/run/mcp-config.json` (0600 in a 0700 directory; a side session's
  is `mcp-config-<kind>.json`), named by a second `--mcp-config`; only
  `cousin`, a name, stays inline (the SDK serves an in-process server
  only from there). The file is rewritten at every start and removed when
  the runner stops. The tmux and opencode lanes never passed servers on
  an argv.
- **No value is on an argv when a tmux pane starts.** The pane ran
  `exec env -i NAME=value ...`, so the allowlisted values sat on `env`'s
  argv until its exec. The pane's first program is now a tiny
  `python -I -S -c` (`tmux_pane.KEEP_ONLY`) that takes the names only,
  keeps those of the login shell's environment, drops the rest and execs
  the launcher: the same variables and values, none on a command line.

### Added

- **`--token-file PATH` for `cousin-spawn-node`, `cousin-hive send` and
  `cousin-hive recall`** (`-` reads standard input). `send` and `recall`
  also read `HIVE_TOKEN` when no token is given, as a node's `node.env`
  sets it.

### Deprecated

- **`--token T` on `cousin-spawn-node`, `cousin-hive send` and
  `cousin-hive recall`.** It puts the token on the command line, where
  every local user can read it. It still works and prints a one-line
  warning on stderr; removing it is a major change.

## 3.12.1 - 2026-10-03

### Removed

- **The legacy tmux lane's clean stop and boot packet**, unreachable since
  2.0.0 refuses a cousin with no runner kind before any of it runs:
  `flip.close_session` and its handoff helpers, the console stop route's
  background close (`close_fn`), `spawn.start_cousin`'s tmux session code
  and the pending boot it typed in (`data/pending-boot.json`, never written
  any more), `cousin-migrate`'s pending-boot write on rollback, and
  `boot.assemble` with the layers only it read: the tool-surface quote, the
  MCP warning and the boot actions. `cousin-tool-surface` still writes
  `data/tool-surface.md` for a cousin to read. No behaviour changes: a
  runner cousin starts, stops and boots on its system prompt and state
  digest as before.

## 3.12.0 - 2026-10-03

### Added

- **A drop at the review gate says why.** The runner's reviewer now
  answers each held entry with a verdict and a short reason
  (`{"<id>": {"verdict": "drop", "why": "..."}}`), and a drop's obsolete
  mark records it as "the review gate's reviewer: <reason>". Before, every
  drop said only "the review gate's reviewer", so the entry's owner could
  not tell a duplicate from status chatter from a misread (a fresh,
  correct decision was dropped with no reason given). The reason is model
  output kept as data: one line, at most 200 characters. The older bare
  `{"<id>": "keep"}` reply is still read, and a reply with no usable
  reason keeps the old text. `review_gate.settle` takes either a verdict
  or `{"verdict", "why"}` per id.

## 3.11.0 - 2026-10-03

### Added

- **`cousin-shared templates` says where the seeded files and what ships
  part.** `config/law.md` and the house rules in `shared/` are seeded once
  and never touched by an upgrade, so an install never learned that a
  release changed them. The new subcommand compares each with its template
  in the installed version and prints one line per file (`same`, `differs`,
  `missing in install`, `not shipped any more`); `-v`/`--full` adds a
  unified diff from the install's text to the shipped one. It writes
  nothing and merges nothing, and exits 1 when any file does not match.
  The library call is `shared_tier.compare_templates(root)`.

## 3.10.3 - 2026-10-03

### Fixed

- **Dreaming resumes inside a monthly archive at the right day.** When
  raw fold folded the day file a dreaming cursor named, the next pass
  started at the beginning of that month's archive and read the whole
  month again; a first pass whose starting day had been folded early (a
  compact with fewer hot days than 30) skipped the archive and never
  dreamed those days. Both now start at the first archived line stamped on
  or after the day before (`dream_memory._archive_offset`): at most a day
  is read again, and nothing is skipped.

## 3.10.2 - 2026-10-03

### Fixed

- **`cousin-version bump` edits the checkout it runs in.** It looked at
  the checkout the package runs from first, so a bump in a git worktree
  edited the live install's pyproject.toml instead of the worktree's. It
  now takes the nearest pyproject naming the framework from the working
  directory up, and only then the running checkout.

## 3.10.1 - 2026-10-03

### Fixed

- **A dreaming pass that ended on its own commits, even past its budget.**
  A streamed message carries its response's usage from before the output
  was written, so the in-flight check saw thinking tokens late, and only
  the run's final total crossed the budget. The pass had read its whole
  slice and made its changes, yet was recorded `budget` and abandoned,
  and the next pass was handed the same slice and paid for it again (a
  real pass on a dense home: 67k, then 41k for nothing). `budget` now
  means the budget interrupted the pass; `tokens` still says what a pass
  spent.

## 3.10.0 - 2026-10-03

### Changed

- **A dreaming pass has a budget of 64,000 tokens** (was 32,000). With its
  memory tools alone a pass over a 40,000-character slice spent about
  45,000, so every pass ended `budget` and the next was handed the same
  slice again.
- **A cousin's first dreaming pass starts 30 days back**
  (`dreaming.FIRST_PASS_DAYS`; `dream_memory.slice_for` takes `since`).
  A long history was otherwise walked one slice a night, slower than a
  busy cousin writes. Older memory is left undreamed. Once a pass has
  committed, the cursor alone decides where the next slice starts.

## 3.9.2 - 2026-10-03

### Fixed

- **A pass that dies mid-run no longer stops dreaming for that cousin.**
  A pass killed at the harness's timeout, by a loops restart or by a
  reboot never gave its attempt back, and every later pass refused
  behind it. A held attempt older than the age at which `passes()` calls
  a pass `lost` is now released before the next slice
  (`dream_memory.release_stale`); the cursor stays, and what the dead pass
  changed stays on its journal.
- **A lost pass can be undone.** A pass with no end line listed no
  changes, so the console offered no undo and `undo` refused it. A lost
  pass now reads its changes from its journal, in the view and for undo.
  A pass that is still running is never undone.
- **New memory is dreamed after a walk that reached an archive.** The
  pass walked hot day files first and the monthly archives last, so a
  slice that ran to the end of the store left the cursor in an archive,
  and every new day file sorted behind it: each later pass found nothing
  new. The walk is now oldest first (`YYYY-MM` archives before the
  month's remaining `YYYY-MM-DD` days). A cursor whose day raw_fold has
  folded away resumes at the start of that month's archive: the month is
  dreamed again rather than the day's remaining lines skipped.

## 3.9.1 - 2026-10-03

### Fixed

- **A dreaming pass has its memory tools and nothing else.** `tools=[]`
  and `setting_sources=[]` did not stop the CLI from attaching the
  account's claude.ai connectors (mail, drive, calendar, docs): the first
  real pass ran with 62 tools under `bypassPermissions`, and their ~42k
  tokens of definitions, re-read every turn, spent the 32k budget before
  the pass changed anything. The pass now runs with `--strict-mcp-config`:
  4 tools, ~1.9k tokens of overhead. The review gate's reviewer and
  `cousin-runner --check-auth --validate` get the same flag; they had the
  connectors too, at ~42k tokens read per call.

## 3.9.0 - 2026-10-03

### Added

- **The memory side of a dreaming pass** (`cousin_lib/dream_memory.py`),
  the library `cousin_lib/dreaming.py` drives. `slice_for(home, chars)`
  hands out the next bounded slice of raw memory - the lines no pass has
  taken, plus the live claims of the topics they touch and the open
  `tensions` among them - and reports what it covered and what it left
  out. `prompt(slice)` is the doctrine: prefer no change over a new
  claim, report an unresolved conflict instead of picking a side.
  `OPERATIONS` are the four tools the pass is given (`merge`, `retire`,
  `settle`, `remember`), and their refusals are in code, not in the
  prompt: a pass may only touch claims its own slice showed it, by id
  and stamped before it began, and may never retire an operator,
  framework or tool claim whatever the model asks for. `begin` /
  `commit` / `abandon`
  are the attempt token in `memory/.dream-ledger.json`, so a pass that
  died is neither re-applied nor silently skipped, and `undo(home,
  pass_id, changes)` reverses a pass by trashing its own lines. The
  cursor is `{"month", "lines"}` and refuses to be a timestamp (raw
  entries carry write time, so an out-of-order stamp would re-dream
  forever) or an entry id (`entry_id` is a sha1 over the entry's text
  and carries no order). Every change is journalled with an fsync after
  the write it describes landed, so a lost pass is still readable.
  Every file it writes goes through the memory perimeter, so a pass
  writes `memory/` and `data/dreams/` and nothing else. Nothing runs it
  by itself: a pass starts only when the operator turns dreaming on for
  a cousin, which is off by default. 59 tests.
- `memory_trash.can_trash_line(rel)`: whether a line may be moved into
  a trash batch. The gzip archive is forensic and is never rewritten;
  `dream_memory.undo` asks first, so one untrashable line cannot fail a
  whole batch.
- **`memory.remember_entry` (`cousin_lib/memory.py`).** The raw entry a `remember` writes, as written. `remember` is now a formatting wrapper over it, so there is one storage format for a claim and one place that validates `derived_from`, `level` and `source`. `remember` and `remember_entry` both take a `source`, so a writer that is not the operator's own memory tool (a dreaming pass writes `dream`) no longer has to leave its claim stamped `remember`. A caller that journals what it changed needs the entry rather than the printed line, because `entry_id` is a sha1 over the entry's own timestamp, topic and content.

### Changed

- **A dreaming pass records what it built from.** `merge` with `fact` stamps the consolidated claim with the ids of the claims it retired; `remember` takes an optional `derived_from`. The claim is written through `memory.remember_entry`, so `why <id>` walks back from a dream-written claim to its sources with no special-casing. Retirement stays restricted to L3/L4 (a pass never retires what the operator, the framework or a tool said); derivation is open at any truth level, because a pass concluding something out of what the operator said is the most legitimate thing it can do. Nothing is inherited along the hop: the claim keeps the level the pass wrote it at. A source must still be in the slice, live, and stamped before the pass began. Undo takes the derivation with the entry: `memory_trash` moves whole raw lines, so a retracted claim leaves no `derived_from` pointing at it.

## 3.8.1 - 2026-10-03

### Fixed

- **A dreaming pass that fails before it starts is no longer run again on
  every loops tick.** The pass loaded its memory side before writing its
  start record, so a failure there (an import error, for one) left no
  attempt on record and `due()` fired the nightly pass every tick until
  midnight. The start record is now written first; the failure is an
  `error` pass like any other, and the next attempt is the next night.

## 3.8.0 - 2026-10-02

### Added

- **One-hop derivation.** `remember` and `decide` take `derived_from`, the
  entry ids a claim was built from (`cousin-memory remember ...
  --derived-from ID`, repeatable; the memory tool's `derived_from` list).
  `cousin-memory why ID` (and the memory tool's `why`) shows the entry,
  what it was built from, what was built from it, and the mark that
  retired it: one hop each way, and nothing inherited along it (each entry
  keeps its own truth level).
- **Recall's read receipt.** Every proactive recall appends to
  `data/recall-receipts.jsonl` what it returned and what it left out, each
  with its similarity and, for a raw entry, its id, and the reason a hit
  was excluded or a recall was gated. A recall that surfaced the wrong
  claim, or hid the right one, can be traced afterwards. The file rotates
  past 2 MB.

The shipped `config/mcp-registry.toml.example` carries `why` and
`derived_from`. A cousin's own registry copy, made at spawn, gets them
when it is updated.

## 3.7.0 - 2026-10-02

### Added

- **Memory written from outside reaches a live session.** The sdk runner
  keeps how far each raw memory day file had grown when the session
  started. At each submitted prompt, entries appended since then by
  someone other than the session (a console write, a review-gate verdict,
  a dreaming pass) reach the model as one `[runner] memory written since
  this session started, not by you` note, each with its entry id, said
  once, at most 12 entries and 2500 characters (what is left out is
  counted). The session's own writes are never echoed back to it.

### Fixed

- **The config note no longer says a restart is needed for the dreaming
  keys.** A `cousin.toml` change that only touches `[agent] dreaming` or
  `dreaming_at` now says they apply without a restart.

## 3.6.1 - 2026-10-02

### Fixed

- **The reply gate no longer blocks an answered turn when a peer's
  message folds into it.** Every submitted prompt reset the answered state
  of every thread, so a peer message folded into an operator's turn after
  the reply sent the turn back to answer the operator again. A prompt now
  resets only its own thread; one the runner cannot place still resets
  them all.

## 3.6.0 - 2026-10-02

### Added

- **Dreaming, the harness.** A background pass that consolidates a
  cousin's memory, off unless the operator turns it on: `[agent] dreaming`
  is `off` (the default), `nightly` (at `[agent] dreaming_at`, default
  03:00 host time) or `rollover` (after each generation), set on the
  console's Agent panel, and applied without a restart. The loops daemon
  runs due passes one at a time. A pass is its own short Sonnet session in
  a child process on the cousin's account, with no built-in tools at all,
  only memory operations, under a 32k-token budget. Each pass leaves a
  record in `data/dreams/`, and the memory page's **dreaming** view lists
  the passes with their changes, runs one on demand, and undoes one. The
  memory operations themselves (`dream_memory`) follow; until they land, a
  pass ends in `error` and changes nothing.

## 3.5.0 - 2026-10-02

### Added

- **The memory perimeter, in code.** Three surfaces are now refused to
  every agent-initiated write: `config/law.md`, a cousin's committed
  `self-portrait.md`, and a canonical file in the shared tier
  (`shared/*.md`). The framework's own memory writers refuse them
  outright. A subagent's tool calls are refused by the runner's PreToolUse
  gate: Write, Edit, MultiEdit and NotebookEdit by their exact path, and
  Bash by the paths it writes to (a redirect, the destination of cp or mv,
  tee, rm, `sed -i`, `dd of=`, and so on), which is best-effort. Reading
  those files is never refused, and only paths under the framework root
  count: a subagent working in another repository writes its own files.
  The primary session keeps the operator's own edits (policy.toml can deny
  Write and Edit only as whole tools, and Bash commands by pattern).
  `shared/proposed/` (where a cousin proposes to the shared tier) and the
  portrait candidate stay writable.

### Changed

- **The law is never cut from a boot packet.** It was capped at 800 tokens
  per layer and lost its last rules when it grew past that, without saying
  so. The law is now a hard layer with no cap; a packet that cannot fit it
  says LAW INCOMPLETE and records a framework event, and an empty law
  counts as a degraded layer.

## 3.4.0 - 2026-10-02

### Added

- **Config edited under a live session is announced at the next prompt.**
  The sdk runner keeps config/law.md, policy.toml, cousin.toml and .mcp.json
  as the session started. At each submitted prompt, anything changed reaches
  the model as one `[runner] configuration changed` note ahead of recall.
  A law change carries its diff (the system prompt keeps the old text until
  the next generation; the new text wins). cousin.toml and .mcp.json say a
  restart applies them.

### Changed

- **A policy.toml edit tightens a live session at once and never loosens
  it.** What the edit adds (a denied tool, a command pattern, an ask, the
  outbound filter back on) is enforced from the next prompt. What it removes
  stays enforced until the next runner start, so a model cannot loosen its
  own rules by editing the file. An entry that would deny the handoff is
  left out, and a file that no longer parses keeps the session on the policy
  it has; the note says the next start will refuse it.

## 3.3.0 - 2026-10-02

### Added

- **A restart does not make a cousin repeat what its cut turn already did.**
  The sdk runner writes each tool call of the live turn to
  `data/turn-tools.jsonl` as it sees it (read-only tools left out). When a
  stop or a death cuts a turn, the next start's runner line lists those
  calls: finished, failed, or started with no result (it may or may not have
  happened). After a death the cut turn's rows are requeued and the line
  says the message comes again; after a stop they are closed as delivered,
  and the line quotes the message instead. Either way a push or a send is
  not run twice.
- **A fresh session is told too.** A session that could not be resumed has
  nothing of the cut turn in its transcript. When that turn had run tools,
  it now gets the line (`a restart cut your last turn before this session
  began`) instead of nothing.

## 3.2.0 - 2026-10-02

### Added

- **The reply gate.** On the sdk lane, a turn on operator or person chat
  that ends without a successful `reply` on that thread is sent back once
  with the reason: answer now, or end the turn again if no answer is due.
  The second stop always passes, so the gate costs at most one more model
  step and never loops. A subagent's reply does not count; with two live
  threads each needs its own. It is on by default; `[agent] reply_gate =
  false` in cousin.toml turns it off; a value that is not true or false (a
  quoted `"false"`) is refused at runner start. The runner's event stream
  records each block as a `gate` event.

## 3.1.0 - 2026-10-02

### Added

- **A scheduled prompt says what it is and when it fired.** It arrives as
  `[cousin-schedule] #<id>, set <time>, due <time>, fired <time> (on time |
  N min late)`, then the prompt verbatim. The header says it is the cousin's
  own scheduled prompt and nobody is waiting on the turn. A job that fires 30
  minutes or more late (the cousin or the loops daemon was down) is still
  delivered, never dropped, and says that what it was set for may already be
  settled.
- **A cousin holds at most 20 pending scheduled prompts.** `cousin-schedule
  add` and the `schedule` tool refuse the 21st until one fires or is
  cancelled, so a runaway self-scheduling loop stops there.

## 3.0.0 - 2026-10-01

The first public release. It removes the commands, flags and routes the
retired legacy lane left behind (see Removed), ships an example plugin and
a set of house rules, and fixes the bugs a full audit of the docs against
the code turned up.

### Added

- **The Framework Law ships with the framework** (`templates/law.md`) and is
  written to `config/law.md` on the supervisor's first start, once, like the
  house rules: an existing law is never overwritten and a deleted one stays
  deleted. Until now a fresh install booted its cousins with no law at all.
- **House rules.** A fresh install comes with seven generic `kind: rule`
  files every cousin follows (first principles, RFC 2119 wording, SemVer,
  verify it fires, keep what a boundary discards, state hygiene, process
  hygiene), shipped under `templates/shared/`. The supervisor seeds them into
  `shared/` at its start, outside the propose/promote review, with a `seed`
  row each in `shared/audit.jsonl`; an existing file is never overwritten and
  a deleted one is never seeded again. An existing install gets the ones it
  lacks at its first start on this release: delete any you do not want. A
  Scrum team example sits in `templates/shared/examples/`, not active until
  copied into `shared/`. See docs/house-rules.md.
- **An example plugin**, `examples/plugins/hello`: one MCP tool, a small
  service and a console page, the plugin the plugins guide walks through.

### Removed

- **`cousin-auth`**, with the console's auth control on the cousin card and
  its routes `GET`/`POST /api/cousins/<slug>/auth` and
  `POST /api/cousins/<slug>/auth/key` (now 404), and the `auth` field of a
  fleet row. They switched the legacy lane's auth mode (`[runtime] auth`,
  `[auth.api_key]`), which 2.0.0 removed. A runner cousin authenticates
  through its `[agent] account`; manage accounts on the console's accounts
  page or with `cousin-account`.
- **`cousin-ui`**, the alias of `cousin-console`. Run `cousin-console` with
  the same flags.
- **`cousin-spawn --resume`.** A runner resumes its own session at every
  start; `cousin-spawn <slug> --start` starts it.
- **`cousin-migrate plan`/`apply` `--account` and `--validate`, and
  `rollback --force`.** Only the legacy migration read them, and 2.0.0 runs
  none; a `--to` switch runs on the cousin's own `[agent] account`.
  `cousin-migrate check` no longer prints a `chat server:` line, and its
  `--json` no longer carries `chat` or `chat_ok`.
- **`cousin-flip --confirm`**, and `confirm` in the body of
  `POST /api/cousins/<slug>/flip`. A runner's new generation was never asked
  to announce itself; the flip's result and the console's flip events say
  when it is done.
- **`cousin-reincarnate --timeout`**, the console's "bequest wait" field,
  `timeout` in the body of `POST /api/cousins/<slug>/reincarnate`, and
  `timeout`/`timeout_range` in `GET /api/lifecycle/modes`. The bequest rides
  the flip's own handoff request, under the runner's handoff deadline.

### Fixed

- **Removed configuration keys are inert, as documented.** A leftover
  `flip_when_transcript_mb` or `attention_patterns` with a malformed value
  in `config/harness.toml` no longer stops everything that reads the file.
  A leftover `flip_when_transcript_mb` no longer queues timed flips (the
  loops daemon's transcript-size guard is gone), a leftover
  `attention_patterns` no longer flags a cousin as needing attention (a
  fleet row's `attention` is always null), and a leftover `[chat] host` no
  longer makes a cousin "remote" and refused by meetings or skipped by the
  memory index refresh.
- **The shipped example cousin starts.** `examples/wren/cousin.toml` names
  its runner kind (`sdk`); without it every command refused the example.
- **`cousin-transplant` refuses a cousin with no runner before touching
  anything** and exits 2, as documented. It used to snapshot and change
  both cousins' files first, then fail at the flip.
- **A bad `cron` field no longer silences a cousin's other loops.** A
  weekday name like `mon`, a value out of range or a zero step is refused
  when the loops are saved, naming the entry; one written by hand is
  skipped and reported, and the cousin's other loops and heartbeat keep
  firing. The loops reference's examples now use numeric weekdays.
- **A blocked media caption leaves nothing behind.** `cousin-image`,
  `cousin-voice` and `cousin-video` `chat --caption` check the caption
  against the outbound filter before generating: a blocked caption exits 3
  with no file and no job.
- **The memory scope route answers with what it stored.** Setting the
  older scope name `both` stores `shared`, and the answer now says `shared`.
- **A loops request never fires late.** The first tick after the daemon was
  down expires requests past their TTL before it fires anything, so an
  over-age timed flip or manual fire is marked `expired` instead of run.
- **The systemd unit guide matches the install guide.** It enables
  `cousin-supervisor.service`, which runs the console and the loops daemon,
  keeps `cousin-console.service` and `cousin-loops.service` disabled, adds
  the console's first user before the start, and its removal steps stop the
  supervisor too.
- **Both `config/harness.toml` examples show every documented key**,
  `host_label` among them, the defaults commented out at their documented
  values.

## 2.5.1 - 2026-10-01

### Security

- **A cousin's system prompt is no longer on the agent CLI's command line.**
  The `sdk` runner passed the whole composed prompt (the law, the generated
  contract, the cousin's identity and self-portrait, the operator rules) as
  `--append-system-prompt <text>`, and the `tmux` launcher did the same with
  its context block, so every local user could read it with `ps` or
  `/proc/<pid>/cmdline`, and it landed in process listings and crash
  reports. Both now write the text to a file only the cousin's user can read
  (`data/run/system-prompt.md` and `data/run/tmux-context.md`, mode 0600 in
  `data/run/`, now mode 0700), replaced atomically before every start, and
  pass the CLI `--append-system-prompt-file <path>`. The `sdk` runner keeps
  the `claude_code` preset and its `exclude_dynamic_sections` and `snapshot`
  switches. The `opencode` runner was not affected: it sends the prompt over
  its loopback HTTP API. See
  [the system prompt is a private file](docs/reference/runners.md#the-system-prompt-is-a-private-file).

## 2.5.0 - 2026-10-01

### Changed

- **Semantic memory search is on from the first `docker compose up`.** The
  `embeddings` service (Ollama) is no longer a profile: it runs by default,
  pulls `nomic-embed-text:v1.5` onto the `embeddings-models` volume on its
  first start (retrying every minute with no network), and is healthy once
  the model is there. The framework's entrypoint writes
  `config/embedding.toml` from the new `COUSIN_EMBEDDING_URL` and
  `COUSIN_EMBEDDING_MODEL`, which `compose.yml` points at that service, on any
  start that finds no such file; an existing file is never overwritten. The
  framework does not wait for the service: until the model is pulled, search
  is keyword only with a notice, as before. The first start now also pulls
  the Ollama image (a 3.8 GB download on x86-64) and the model (274 MB).
  `compose.own-ollama.yml` leaves the bundled service out and points the
  framework at your own Ollama (on the Docker host through
  `host.docker.internal`, or anywhere by URL), or at none with an empty
  `COUSIN_EMBEDDING_URL` (keyword search only). The manual steps
  (`--profile embeddings`, `ollama pull`, writing the file) are gone from the
  Docker path; the bare-host path is unchanged.

### Fixed

- **An opencode cousin's tokens and cost are counted.** The opencode runner
  recorded no usage: its cousins showed nothing on the console's tokens page
  and in the reasoning pane's token strip, and its `result` carried only the
  last answer's tokens in opencode's own shape. Each result is now recorded
  in `data/usage.db` with lane `opencode` and announced as a `usage` event,
  as on the SDK lane: every answer of the turn summed once per message (opencode
  re-sends a message as it updates), reasoning tokens counted as output,
  the cost opencode reported (0 on a free model, shown as an estimate). The
  tokens page reads an opencode cousin's `usage.db` with no transcript seam.
  Context pressure still measures the last answer alone.

- **A cousin started after the day's flip time is no longer flipped at
  once**. The daily flip catches up late, once a day, and a cousin
  the loops daemon had no record of (a new one, say) whose day's `flip_at`
  had already passed was flipped seconds after its first boot, its first
  turn followed by "Your generation is ending (max_age)". The daily flip now
  ends only a session that started before the day's flip time (still late
  when the daemon was down at it): a cousin whose session started at or
  after it, or that has never started one, is not flipped that day and its
  day is marked done. The framework records when the current generation's
  session started in a new file, `data/generation-started.json`, written at
  every rollover or flip and at a runner's fresh start of its session (a
  first boot moves no generation), on the `sdk`, `opencode` and `tmux`
  kinds; a home from before it falls back to `data/generation.txt`'s last
  change.

- **STATUS.md's open loops read the same everywhere, and the handoff no
  longer strands them**. The handoff writes the bare `## Open loops`
  section, but the boot packet took the first "## Open loops" substring
  anywhere (also a "### Open loops archive" or prose quoting it),
  `data/state.json` took the first heading starting with "open loops", the
  session-end baseline took every heading containing it and stopped at a
  `---`, and the checkpoints took any suffixed heading; a file with an
  empty bare stub above a suffixed `## Open loops (...)` section parsed
  differently in each. Every reader now uses the writer's own definition,
  in one new module, `cousin_lib/status_sections.py`: the first bare
  `## Open loops` heading on a line of its own, up to the next `#` or `##`
  heading, is the live section; a suffixed heading is history. The writer
  half: a handoff `status` that began with its own heading
  (`## Open loops (reconciled ...)`) left the bare section empty and the
  loops under that heading right below it, so they read as zero. The
  handoff now drops a leading "Open loops" heading of any level from
  `status` and turns a `#` or `##` heading inside it into `###`, and the
  tool's `status` description says the body only, no `#` or `##` headings.
  Homes written before the fix are read through one narrow rule: when the
  bare section is empty and the very next heading is a suffixed open-loops
  heading, that section is read as the live one; STATUS.md is not edited,
  and the next handoff writes a proper bare section above it.

### Documentation

- **Claude logins and Anthropic's terms**: a new page,
  `docs/terms-risk.md`, quotes what Anthropic's Claude Code legal page and
  Help Center say about subscription logins and the Agent SDK (checked
  2026-10-01), lists plainly where a cousin on a subscription meets those
  terms (an Agent SDK product, a stored subscription token, a sign-in relayed
  through chat, fleet usage), and states that the risk is the user's and the
  project is not affiliated with Anthropic. The README gets a short section
  ahead of the quick start, and every place that mentioned the terms risk
  (install, configuration, commands, operations, the runners reference) links
  to it.

## 2.4.0 - 2026-10-01

### Changed

- **The default Docker image carries opencode.** A plain
  `docker compose up -d --build` now runs an opencode cousin on a free
  model with no extra step: the Dockerfile's default (last) stage is the
  one that adds the pinned opencode binary (the same pins and checks; still
  no node, no bun, no npm). The `opencode` target still builds, as a name
  for that same image, and `compose.opencode.yml` still works but is no
  longer needed. A new `slim` target, picked by the new `compose.slim.yml`
  override (`cp compose.slim.yml compose.override.yml`), is the image
  without opencode, for a Claude-only install that wants the smaller image.
  The compressed size budget is now 240 MB (`docker/image-size.sh`'s
  default and the image job), up from 180 MB, to cover the binary:
  measured 224.8 MB for the default image, 164.2 MB for the slim one,
  which the image tests still hold to 180 MB. Inside the image, an
  opencode cousin whose binary is missing is now only possible on the slim
  image, and the refusal says so: run the default image (drop
  `compose.slim.yml`, then `docker compose up -d --build`). The install
  page's quick start and first-cousin example lose their
  `cp compose.opencode.yml compose.override.yml` step.

## 2.3.6 - 2026-10-01

Maintenance release; no user-facing changes.

## 2.3.5 - 2026-10-01

### Fixed
- **A runner waiting for a login notices the fix within about a second.**
  It looked at the account only on the doubling backoff (1, 2, 4 ... 300
  seconds), so a login finished between two looks waited up to minutes and
  the cousin stayed `errored`. Between two looks the `sdk` and `opencode`
  runners now read the cheap signals about once a second: the credential
  file's mark (a stat and a small hash) and whether
  `data/login-required.json` is still there. A changed credential or a
  deleted file ends the wait at once; `claude auth status`, which starts
  the CLI, stays on the backoff, and a retry that fails for another reason
  is not repeated every second on the same credential.
- **A good `cousin-account login <name> --via <slug>` wakes that cousin.**
  The `--via` cousin's `data/login-required.json` is deleted when it names
  the account just logged in (also `token ... --via` and an opencode OAuth
  `--method ... --via`), so its runner retries at once, as on a manual
  retry. Only after a good login, only the `--via` cousin's file, and
  never a file naming another account.
- **A missing opencode binary says what to do.** An opencode cousin on the
  default image (which has no opencode) failed every start with only
  "opencode binary not found or not executable: opencode". Inside the
  framework's image the error now says the image has no opencode and names
  the fix on the Docker host: `cp compose.opencode.yml compose.override.yml
  && docker compose up -d --build`. Outside it, the error says to install
  opencode on `PATH` or name the binary in `COUSIN_OPENCODE_BIN` or
  `[agent] opencode_bin`. `cousin-spawn --runner opencode` and the
  console's spawn dialog now refuse a new opencode cousin with the same
  message when the binary is not found, before anything is written.
  docs/install.md makes switching to the opencode image a separate first
  step.

## 2.3.4 - 2026-10-01

### Fixed
- **A `host` cousin's login line in the container names the way in the
  container.** A cousin on `host` with no login said "run `claude auth
  login` as the host user on <container id>": inside the image there is no
  host user, no `claude` on `PATH`, and the hostname is the container's id.
  The image now sets `COUSIN_IN_CONTAINER=1`, and there the line (the
  runner's login-required file and `auth` event, `cousin-account status`,
  the console's account status) says to run `docker compose exec framework
  cousin-account login host --via <slug>` on the Docker host, with no host
  named. The login lands in the image user's `~/.claude`, on the volume
  (`HOME=/data/home`), so it stays across a restart. Outside the image the
  line is unchanged.
- **The fleet row's `tmuxSession` and `auth` say what a runner cousin
  has.** `GET /api/cousins` gave every cousin `[chat] tmux_session` (default
  the slug) and the legacy lane's `[runtime] auth` mode (default `claude`),
  so an opencode cousin read as a Claude login in a tmux session. Both keys
  stay; on a runner cousin `auth` is now null (no runner reads the mode;
  the credential is the row's `account`) and `tmuxSession` is null, except
  on the `tmux` kind, where it is the runner's own `tmux-<slug>` (the row
  said the slug, a session that does not exist). `tmux-legacy` rows are
  unchanged. The inspector shows "none" for a null session.

### Changed
- **The image build is pinned.** The base image is
  `python:3.13-slim@sha256:...` (its multi-arch index digest, so arm64
  still builds), named by one `ARG PYTHON_IMAGE` that every `FROM` uses.
  The Python packages come from `docker/requirements.txt`: the sdk extra,
  what it pulls and the build backend, at exact versions with the sha256
  of every file, installed with `--require-hashes` before the framework
  goes in place with `--no-deps --no-build-isolation` and `pip check`
  (the build backend leaves the venv with pip). Before, the tag floated
  and pip resolved pyproject.toml's ranges on the day of the build.
  pyproject.toml keeps its ranges for pip users. `sh docker/lock.sh`
  re-resolves the lock in the pinned base image;
  `docs/development.md` says when and how. `docs/install.md` no longer
  calls the build not reproducible: nothing in it floats (no stage
  installs a system package); only the optional embeddings service's
  ollama image is pinned by tag alone.

## 2.3.3 - 2026-10-01

### Fixed
- **A killed pane's CLI is SIGKILLed before the tmux runner gives up on
  it**. The runner waits for an old or refused pane's CLI to be gone
  before it starts another on the same session: SIGKILL after
  `kill_grace_s`, give up at `kill_bound_s`. It checked the bound first, so
  a poll a loaded host returned past both gave up without ever sending the
  SIGKILL, and the reopen failed with "the old CLI is still running"
  against a CLI nobody had killed. The SIGKILL now comes first and is
  polled once more before the runner gives up.
- The between-turns reader (2.3.2) opened a `background_turn` for a
  subagent's own messages, which the CLI forwards to the parent's stream
  (a "turn" that never ended, handed over at the next row). A
  background turn is now opened only by the model's own message (no
  `parent_tool_use_id`); task progress and subagent messages open none.
- An opencode account whose `providers` names `opencode` (opencode's own
  hosted service, OpenCode Zen) no longer reads as logged out without a
  key. 1.26.0 said Zen needs its own API key; its free models need none
  (measured on opencode 1.18.31: `opencode run -m opencode/big-pickle`
  answered with no `auth.json` at all). `cousin-account status`,
  `cousin-runner --check-auth`, the console's accounts page and check-auth,
  and `cousin-migrate`'s auth check now count `opencode` as logged in with no
  key, and list it under `providers`, never under `missing`; a key stored
  for it is still used (the paid models). Every other provider still needs
  its key. Most free models let the vendor use the prompts to improve or
  train models (docs/configuration.md names where Zen lists the ones that
  keep nothing).
- Install docs, from a fresh-clone Docker run. `docs/install.md` now opens
  the Docker section with a worked cousin on opencode's free model, no key
  and no Claude account: the opencode image through `compose.override.yml`,
  an `opencode` account with `providers = ["opencode"]`, and
  `cousin-spawn --runner opencode --account <name> --model
  opencode/big-pickle --start`, each command run with
  `docker compose exec -T`. It says to repeat the same `-f` files on every
  compose command (a plain `up` falls back to the default image, which has
  no opencode), that one opencode account serves one cousin, and how to
  pipe `cousin-console adduser` without a terminal. The spawn dialog does
  have kind and account fields (the environment only preselects them); the
  container shows no commit; the build is not reproducible (only the
  opencode binary is pinned). The bare-host section drops the
  `config/agent-cmd` steps 2.0.0 removed, installs the `sdk` extra, enables
  `cousin-supervisor.service` before the first cousin is started (a start
  needs a running supervisor) and moves the LAN drop-in, update and
  uninstall steps to it. The README gains a Docker quick start, says a
  Claude account is optional, and its bare-host quick start runs the
  supervisor instead of writing `config/agent-cmd`. `compose.yml` names the
  opencode lane; `docs/reference/runners.md` no longer says
  `cousin-spawn --runner opencode` skips the model; the entrypoint's
  first-start checklist no longer suggests an editor the image does not
  have.

## 2.3.2 - 2026-10-01

### Fixed

- **The SDK runner reads the CLI between turns**. It read the CLI's
  stream only inside a turn, on the assumption that the CLI is quiet
  between turns. It is not when a background task runs: a subagent or a
  background shell streams its progress after the turn that started it has
  ended, and each completion starts a CLI turn of its own (a task
  notification). Unread, the SDK's message buffer (100 messages) filled,
  its reader blocked, and the control requests queued behind it were never
  answered: about ten minutes after the turn ended, every hook and
  in-process tool call of the background task failed ("PreToolUse hook did
  not respond before its timeout"), and the task notifications were
  dropped ("UserPromptSubmit hook callback timed out"). The runner now
  reads between turns and records what it reads like a turn's own
  messages. A CLI turn of its own is a `system` event
  `{"subtype": "background_turn", "phase": "start"}` and a `result` with
  `background: true` and no inbox ids, followed by the usual usage record,
  extraction and memory proposal; the console's reasoning pane shows it as
  a turn headed "background". A row that arrives while one is open is
  written into it (`background_turn` phase `handed_over`) and closed by the
  result its echo precedes. A stream that ends between turns is a
  `background_end` event; the next turn finds the dead CLI and recovers as
  before.

## 2.3.1 - 2026-09-30

### Changed

- **One model catalogue and one effort list**: `DEFAULT_MODELS` and
  `EFFORT_LEVELS` in `cousin_lib/config.py` are the only copies; every
  command and route already imported them, and a test now fails when a
  module spells either out again, when a doc or shipped example lists an
  effort sequence that is not `EFFORT_LEVELS`, or names a model id outside
  `DEFAULT_MODELS`. `docs/configuration.md` names both as the source.
  `config/harness.toml.example` said the built-in list held three names (it
  holds seven); it now points at `DEFAULT_MODELS`.

### Fixed

- **Console start and stop around the supervisor**:
  - A stop with no supervisor running and a runner started by hand still
    holding the lock answered `502 cousin-supervisor refused the stop: no
    reason given`; nothing had refused. It is `503` saying that no
    supervisor runs, the runner was started outside one and cannot be
    stopped from here, and that the hold is written.
  - A start the supervisor refused as "still stopping" (transient) was a
    `500`; it is a `409` (`spawn.StillStopping`).
  - A start while the cousin is held and a runner the supervisor did not
    start holds its lock answered `started` for a second runner that only
    waited for the lock in the supervisor's backoff. The live supervisor's
    snapshot is read first: with no running child of its own for the
    cousin the start is refused (`spawn.ForeignRunner`, `409` in the
    console, exit 1 from `cousin-spawn --start`) and nothing is started.
  - A refused start emitted `starting` and nothing after it; it now
    emits `start failed` with the error.
  - The loops lock's at-fork handler checked device and inode only; a
    recycled inode under another path (a later temporary root in a test
    run) could have it close a descriptor that was not its own. It checks
    the path too, where `/proc/self/fd` says.
- **Runner fixes**:
  - `cousin-runner --once` gave up after 10 s on a runner `errored` inside
    its resync, whose drain may take its `drain_timeout_s` (30 s), and
    exited 3 on a runner about to recover. The drain now comes on top of
    the 10 s; a login or a stalled side session keeps the plain 10 s.
  - `--once` read the inbox unguarded: one busy or broken read ended it
    with a traceback. A read that raises is retried, and one that keeps
    raising for 10 s is exit 3 naming the error.
  - A silent tool call longer than the idle timeout (600 s: a build, a
    10-minute Bash) failed its turn as a stalled stream, and the resync
    interrupted it. While a tool call is open (its `tool_use` seen, its
    `tool_result` not yet) the bound is `tool_idle_timeout_s` (an hour).
  - A live turn's interrupt poll (5 times a second) read the inbox on the
    event loop thread, where a busy inbox (sqlite waits up to 30 s) froze
    the reader and the hooks; the read runs off the loop.
- **The runner pane marks where markdown stops**: past the first
  20 000 characters a text is not parsed, and the rest (`.rp-md-rest`) had
  no style, so a raw `**` there looked like a rendering bug. It now sits
  under a thin dashed rule with a muted "raw text from here" note.
- **The runner contract names only the tools it serves**: the
  doctrine prose ("How you answer", "Memory", "Tools, not the terminal
  CLIs") named `send`, `memory`, `job`, `schedule` and `meeting` from a
  fixed text, so a cousin whose registry disables one was told to use a
  tool it does not have. Each mention now follows `tool_definitions`: a
  disabled tool's sentences, bullets and section go, and the paragraph
  that held them is re-wrapped. With every tool served the contract is
  byte for byte what it was (the prompt cache keys on it).

## 2.3.0 - 2026-09-30

### Changed
- Console chat: the compact one-row chat header (2.2.1's phone header) now
  also shows whenever the chat column is narrower than 740 px, measured on
  the column with a `ResizeObserver` (the reasoning pane open beside it on a
  desktop), where the wide header wrapped onto two or three rows. A wider
  column keeps the desktop header as it was. The status line under the
  chat's title no longer wraps: it is cut with an ellipsis, the path first.

### Added
- Console chat: the divider between the chat and the reasoning pane snaps.
  It still drags; let go within 40 px of the chat's left edge and the
  chat collapses, the pane covering the whole area, and a thin handle at that
  edge brings it back at its last width; let go within 40 px of the right
  edge and the pane closes. The collapse is kept per browser
  (`fw_chat_collapsed`, beside `fw_pane_w`), and closing the pane brings the
  chat back. A chat-placement plugin strip hides with the collapsed chat.
- While the chat is collapsed, the pane's say box has a "send as chat"
  toggle: the text is posted as a normal stored chat message, through the
  composer's own send, instead of being said to the running turn.

## 2.2.2 - 2026-09-30

### Fixed
- Plugins: a plugin's event stream through the console's `/plugins/<name>/`
  proxy no longer ends after 5 quiet seconds. The proxy asks the service for
  `Connection: close`, so the connect timeout stayed on the socket the relay
  reads; a page reconnected every few seconds and missed events sent in the gaps.

- `cousin-runner`: a status probe of a runner's lock no longer takes it.
  `hold_lock` now also holds an open-file-description lock on
  `run/runner.lock` beside its flock, and `is_running` reads it with
  `F_OFD_GETLK`, which takes nothing, so a runner starting while the
  fleet poll, the loops tick or the console probes it is never refused.
  The flock still keeps a second runner out, one of an older version
  included; a runner started before the upgrade reads as stopped to the
  new probe until it restarts.
- The runner's event stream reader (`EventStream.tail()`) no longer
  raises `UnicodeDecodeError` when the stream file ends inside a
  multi-byte character (a writer that died mid-write): it reads bytes
  and decodes each complete line, and the partial last line is skipped
  as before.
- Chat hooks: a `shell:` handler no longer inherits the chat server's
  credentials. Its environment is the server's minus the auth
  variables (`accounts.AUTH_VARS`) and every credential-shaped name
  (`*SECRET*`, `*_KEY`, `*_TOKEN`, `*_PASSWORD`), the rule the runner
  already applies to the cousin's own tools.
- Semantic memory search: a file's last chunk that would add fewer new
  characters than `chunk_overlap` now joins the chunk before it instead
  of standing alone as a fragment that is mostly overlap; such
  fragments ranked erratically. Nothing is re-embedded at upgrade:
  existing indexes pick it up at their next rebuild or refresh, which
  re-embeds only the affected files' last chunk.

## 2.2.1 - 2026-09-30

### Fixed

- **The chat header on a phone** ([docs/console.md](docs/console.md#chat)):
  below the console's 820 px breakpoint the chat toolbar took three rows and
  the status line under the name wrapped mid-line, so a third of the screen
  went before the first message. The toolbar is now one row of 36 px
  targets: the effort select, a search button that opens the search field
  (with a close x), a "⋯" menu holding archive, archived / live and
  media on / off (and the "@slug as user" line), then the pane and
  fullscreen toggles as icons. The status line is one line: dot, state and
  model (cut with an ellipsis); the slug (the title above) and the heartbeat
  are left out there. The desktop header and the embed are unchanged.

## 2.2.0 - 2026-09-30

### Added

- **A plugin page over the chat** ([docs/plugins.md](docs/plugins.md#what-happens)):
  `[console] placement` in `plugin.toml`, `"pane"` (the default: the 2.1.0 tab
  over the pane, unchanged) or `"chat"`: a strip on top of the chat's messages,
  like a video call, with a bar (title, pop out, collapse) and a bottom edge to
  drag its height (120 px to 70% of the column), both kept per cousin and
  plugin in the browser. The messages and composer stay below it and the chat
  keeps following its latest message. Any other value skips the plugin with
  the reason. `GET /api/plugins` rows and the fleet row's `plugins[].tab` carry
  `placement`. Without a `"chat"` plugin the chat view is as before.

## 2.1.0 - 2026-09-30

### Added

- **Plugins** ([docs/plugins.md](docs/plugins.md)): the framework learns to run
  install-level extensions it does not ship. A plugin is a directory with a
  `plugin.toml` declaring any of an `[mcp]` server, a `[service]` and a
  `[console]` page; the install declares it in the new, optional
  `config/plugins.toml`, and a cousin turns it on with `[plugins] enabled` in
  its `cousin.toml` (or the inspector's new "plugins" list). Parsing is strict
  and a bad plugin is named and skipped, never fatal (`cousin_lib/plugins.py`).
- The runner adds each enabled plugin's MCP server beside the home's
  `.mcp.json` servers on the `sdk` and `opencode` kinds (a `.mcp.json` server
  of the same name wins); the `mcp_config` event marks them
  `"source": "plugin"`. The `tmux` kind does not get them yet (a documented gap).
- `cousin-supervisor` runs each plugin service some cousin enables as a child
  `plugin:<name>` (restart with backoff, `data/plugins/<name>/service.log`,
  picked up or dropped by `reload`); `status` names a plugin that does not load.
- Console: `GET /api/plugins`, `GET`/`POST /api/cousins/<slug>/plugins`, the
  fleet row's `plugins`, and the `/plugins/<name>/...` proxy to a service's
  loopback port behind the console login, streaming (an event stream stays
  open). A cousin with a plugin page gets a tab beside its chat pane. An
  install without plugins shows no plugin UI at all.

## 2.0.0 - 2026-09-30

The legacy tmux lane is retired: every cousin is a runner kind (`sdk`,
`tmux`, `opencode` or `fake`), and no cousin runs a chat server of its own.
The tmux **kind** (Claude Code in a pane, driven by `cousin-runner`) stays.

### Upgrading from 1.x

Do these in order.

1. **Move every cousin to a runner kind first, on 1.x.** `cousin-migrate plan
   <slug>` says `on the tmux lane` for a legacy one; move each with
   `cousin-migrate apply <slug> --validate --yes`, one at a time. 2.0.0 keeps
   no conversion: a cousin with no `[agent] runner` is refused by name
   everywhere. Missed one? docs/migrating.md, "A cousin with no runner", has
   the steps by hand.
2. **Hive nodes:** a node with `HOME_CHAT_URL` set moves to `TELL_HOME=1`, with
   `home_cousin` named in the queen's `config/hive.toml`.
3. **Units:** disable what only the legacy lane used:
   `systemctl --user disable --now cousin-chat-watchdog.timer
   cousin-chat-server@<slug>.service cousin-start@<slug>.service`.
4. **Upgrade:** pull, `pip install -e '.[sdk]'`, restart `cousin-supervisor`,
   `cousin-console` and `cousin-loops`. No store changes schema; runners
   resume their sessions.
5. **Stop the old chat servers** still running from 1.x, and remove the keys
   2.0.0 no longer reads: `cousin-migrate tidy --all` lists them,
   `cousin-migrate tidy --all --yes` removes them (each file's prior bytes are
   kept as `.pre-2.0.0`) and stops a 1.x chat server still running for a cousin.

**Rolling back:** check out the last 1.x tag, `pip install -e '.[sdk]'`,
restart the supervisor, console and loops. Runner cousins resume their
sessions. A cousin.toml `tidy` edited has its prior bytes in
`data/cousin.toml.pre-2.0.0`; the chat-server units can be re-enabled by hand.

### Removed (breaking)

- The legacy tmux lane. A cousin with no `[agent] runner` is refused with one
  line naming the way out, by `cousin-spawn --start` (exit 2), the console's
  start/stop/restart (409), `cousin-runner` (exit 2), delivery (`failed`),
  `cousin-flip`, `cousin-reincarnate`, the supervisor and `cousin-migrate
  plan|apply|rollback` without `--to` (exit 2). A worker says it has no
  session to deliver to.
- The per-cousin chat server: `cousin-chat-server`, `cousin-chat-watchdog`,
  their units, port allocation and `cousin-spawn --port`. The console, the
  inbox and the hive carry chat. A peer install still on 1.x is still reached
  at its chat server's `/api/send`.
- `systemd/cousin-start@.service`: the supervisor starts cousins at boot.
- The hive node's `HOME_CHAT_URL` (ignored, with a line at start): tell-home
  goes through the queen (`TELL_HOME=1`). `cousin-spawn-node --home-chat` is
  now `--tell-home`.
- `cousin-migrate plan|apply|rollback` need `--to` (the kind switch); the
  1.x tmux-lane migration is refused. The console's migrate routes answer
  `409` (no runner) or `400` (a runner cousin) without `to`.
- The auth mode switch (`cousin-auth`, the console's auth route) refuses a
  cousin with no runner (`409`) before anything is stopped; a dismiss of one
  archives it without the refused stop.
- A new cousin with no `--runner` and no `COUSIN_DEFAULT_RUNNER` is `sdk`
  (it was the legacy lane); `tmux-legacy` is not a lane any more.
- The console's rows lose `port` and `host`; the spawn dialog offers runner
  kinds only.

### Added

- Removed keys are named, never silently ignored: `cousin-runner` at start
  (a stderr line and a `system` `config` event), `cousin-supervisor status`
  (`config` and `refused` blocks), the console's card (`removedKeys`) and
  `cousin-migrate plan --to` / `check`. `cousin-migrate tidy <slug>|--all
  [--yes]` removes them. The list is in docs/configuration.md, "Removed in 2.0.0".

### Changed

- Docs describe runner kinds only (cousins.md, configuration.md, chat.md,
  chat-api.md, migrating.md, operations.md, remote-cousins.md, telegram.md,
  console.md, the glossary, the loops pages), plus eight doc and comment
  fixes.

## 1.27.0 - 2026-09-30

### Added
- Reasoning pane: the "N bg tasks" chip opens the list of background tasks
  (subagents, background shells): the running ones with their description,
  kind, elapsed time and last tool, then the last few ended ones with their
  status. The SDK runner now keeps each task event's id, description,
  kind, status, last tool and a short summary on the stream (no prompt, no
  output).

### Fixed
- Reasoning pane: a background task that ends with only a `task_updated`
  status no longer keeps the bg-task count above zero; a runner restart
  marks tasks left running by the old process as lost.

## 1.26.0 - 2026-09-30

### Added
- An opencode account may name `opencode` in its `providers`: the runner
  then leaves opencode's own hosted service (OpenCode Zen, whose free models
  are `opencode/<model>`) enabled, and `cousin-account login <name>
  --provider opencode` stores its key. Every other account keeps it disabled,
  as before. Zen needs its own API key, and most free models let the vendor
  train on the prompts (docs/configuration.md).

## 1.25.3 - 2026-09-30

### Fixed
- A runner restarted after a login was fixed no longer shows "login
  required" forever: a data/login-required.json already on disk at start
  now clears on the first good result (SDK and opencode runners). It used
  to wait for a new login failure that never came.

## 1.25.2 - 2026-09-29

### Changed
- Reasoning pane: a reply card reads "reply", without the arrow.

## 1.25.1 - 2026-09-29

### Fixed
- Reasoning pane: a message folded into a running turn shows its own
  recall count; it used to overwrite the first message's, because the
  runner sends a recall before its message.
- Reasoning pane: a login that needs renewing, a credential mismatch and a
  401 retry now show as red lines, and a "login required" chip sits on the
  strip until the login is restored. They used to be grey JSON.
- Reasoning pane: a resumed session joins the runner-start group like a
  fresh one; a session rollover shows as a divider line and a memory review
  as one line (kept, dropped, pending); a failed tool call with no card (one
  outside a turn) shows as an error line instead of being dropped.

## 1.25.0 - 2026-09-25

### Added
- The reasoning pane is folded by default. A strip under the header
  shows what the runner is doing now (a spinner while it thinks or runs a
  tool, with the elapsed time), the Claude usage limit as a bar with its
  reset day, the session's model and whether it runs on the host login or
  an API key, and the turns, tokens and cost in view. The log shows one row
  per real thing: turns, tool calls paired with their results, replies,
  thinking, text, and one summary line per turn. "raw" shows every event,
  as before.
- The divider between the chat and the reasoning pane drags to resize,
  remembered per browser; a double-click resets it to half.

### Changed
- Scrolled up, the reasoning pane stays where you are when events arrive,
  with a "new events" button back to the bottom.
- A run of thinking ticks is kept as one event, so they no longer push real
  events out of the pane's 500-event window.

## 1.24.6 - 2026-09-25

### Changed
- The console sidebar shows no scrollbar at rest and a thin one while the
  pointer is over it. It still scrolls.

## 1.24.5 - 2026-09-25

### Removed
- The sidebar's NEXT FLIP card. The next flip stays in the overview's fleet
  sentence and in the fleet table's column.

## 1.24.4 - 2026-09-25

### Changed
- The overview's host and activity panels sit under the fleet table at every
  width, side by side, instead of in a right-hand rail on wide screens.

### Fixed
- The overview's fleet sentence counts remote cousins too, so it agrees with
  the running tile and the fleet table ("3 of 11", not "2 of 10").

## 1.24.3 - 2026-09-25

### Fixed
- The console's reasoning pane footer lines up with the chat composer beside
  it: same padding and a 36px input and button row.

## 1.24.2 - 2026-09-25

Three runner fixes.

### Fixed
- A new session's id is on file as soon as the SDK's init names it,
  so a runner killed during a new session's first turn resumes that session
  instead of starting fresh. A lost resume keeps the old id on file until
  its fresh start has run. A failing write is retried once per turn, not per
  message.
- A turn's `result` event reaches the stream before its inbox rows close, on
  every kind: a closed row's result is always visible. The row close
  sits in a try/finally, so a failed append never leaves a row claimed. The
  contract suite checks the order. Known exception: the tmux kind's
  `_pane_lost` and `_settle_on_stop`.
- The SDK runner's carried read (a row written while the CLI finished a
  turn, its echo not yet come) honours stop and interrupt. A stop
  gives the echo up to 2 s, then requeues the rows the CLI never took up.
  An interrupt is taken, and sent again to the turn if the CLI was idle
  when it first went; after `drain_timeout_s` with no echo the client is
  replaced (a reconnect resuming the session) before the rows are
  requeued, so a late echo can never run a row twice. Neither counts as a
  failure: no `errored` state, no backoff.

## 1.24.1 - 2026-09-25

A documentation sweep, checked against 1.24.0, and a glossary.

### Added
- `docs/glossary.md`: the words the docs use in a sense of their own, one
  entry each. Every page links the first use of each term to its entry;
  `tests/test_glossary_links.py` holds the pages to it.
- `docs/migrating.md`: "Switching between runner kinds" (`cousin-migrate
  --to sdk|tmux`), which was undocumented.
- `docs/mcp.md`: a runner cousin's own `.mcp.json` servers, per kind.
- `docs/reference/lifecycle.md`: the runner lane's clean stop.
- `docs/operations.md`: `cousin-loops fire` for testing a loop by hand.

### Fixed
- Every page read against the code and a scratch install: the tmux kind and
  the legacy tmux lane told apart everywhere; `docs/memory.md` numbers the
  boot packet's nine layers as `boot.assemble` does; `docs/mcp.md` lists the
  `obsolete` and `meeting` tools; `docs/cousins.md`: a runner cousin needs no
  chat server; `docs/chat.md`: `cousin-reply` exits 1 only on a local write
  failure; `docs/reference/console-api.md`: the `ok` and `restart_note`
  fields and the tmux kind in the spawn options; the cousin CLAUDE.md
  template's `cousin-runner`, `cousin-migrate` and `cousin-watch` rows.
- `cousin-migrate --help` names the kind switch and the legacy lane.

## 1.24.0 - 2026-09-25

### Added
- The console finishes its map of the framework:
  - **Agent settings** per cousin, lane-aware (sdk, opencode, tmux,
    tmux-legacy): model, effort, account, auto_start, rollover threshold,
    side sessions, the opencode keys, env_allow, commit_attribution, plus
    name, peer visibility and the memory keys; every `[agent]` write through
    one validated path (`spawn.persist_agent_values`), a new SDK model
    validated by one turn in a child process on the account being written.
    The spawn dialog picks the kind from the server's list.
  - **Kind switch and migration**: plan, apply, check and rollback, and
    `--to sdk|tmux`, as background operations with their stages; the pane of
    a tmux-kind cousin opens from the dialog for the one-time trust answer
    (keys reach it only while it shows a dialog that waits on a person, and
    only the keys such a dialog takes). Reincarnate and transplant, with a
    typed confirmation for the destructive modes and an audit line naming
    the console user.
- The `tmux` runner kind: `[agent] runner = "tmux"` runs the host's
  interactive Claude Code CLI in a tmux pane on the framework's own socket
  (`run/tmux.sock`), driven by `TmuxRunner` inside `cousin-runner` and
  supervised as `runner:<slug>` like every kind. It is fed by the same inbox,
  seen through the same event stream, interrupted from the same console
  button and rolled over by the same row. The CLI's transcript is the source
  of truth: a row is taken when a turn starts with its nonce and closes at
  that turn's end. The session id (`data/runner-session.json`, `claude
  --resume`) is the continuity, so a deploy, a supervisor restart and a kind
  switch keep the conversation. It is the fallback if Agent SDK usage moves
  off subscription limits.
- What the tmux kind cannot do: fold a message into a running turn.
  `TmuxRunner.UNSUPPORTED = ("midturn_fold",)`: the CLI queues typed input
  to the turn's end or interrupts, never folds, so every row (an operator's
  and a peer's included) is claimed at idle and waits for the running turn;
  the operator's urgent path is the interrupt. Every other contract item is
  implemented; the contract table in `docs/reference/runners.md` has the
  `tmux` column.
- It runs on `host` or a `claude-login` account only (`claude-token` and
  `anthropic-key` are refused, exit 2). The pane starts from a fixed
  environment allowlist plus `[agent] env_allow`; `CLAUDE*` and
  `ANTHROPIC*` never reach it. `[agent] model` and `effort` are passed to
  the CLI, and the console edits them on this lane.
- The kind's project settings (`apply_project_settings(kind="tmux")`, at
  spawn, `--repair-settings` and a kind switch): auto-compaction, auto-
  continue at a usage limit and remote control off, `editorMode` normal,
  `policy.toml`'s `deny_tools` as `permissions.deny`, and the bridge hooks;
  `remove_kind_settings` undoes exactly what the kind added. Attribution
  on the pane follows `[agent] commit_attribution`, as on every
  other kind.
- The kind switch: `cousin-migrate plan|apply <slug> --to sdk|tmux` moves a
  runner cousin between the two Claude kinds as a step machine, keeping its
  session; `cousin-migrate rollback <slug> --to <kind> --yes` puts it back
  byte for byte. `--to tmux` needs no step first: the pane may ask for the
  trust (or bypass) dialog once, the runner types nothing into it and says
  so, and verify waits up to 10 minutes for the operator to accept it in the
  pane. A switch waits out a tmux rollover whose new session the CLI has not
  written yet.
- The pane hook, `cousin_lib.runner.tmux_hook`: on `SessionStart` it
  records `run/tmux-session.json` (session id, transcript path, source, the
  CLI's pid), and on every event it sends the runner one datagram on its
  wake socket, which drops a datagram from another uid. It only wakes the
  runner, exits 0 and is bounded (3 s itself, `timeout` 5 in the settings);
  it acts only for the pane's own CLI (`COUSIN_PANE_PID`). A runner that
  hears no hook by its first turn end says `hooks_silent` once.
- Adopt: a restarted runner adopts a live pane only when the hook's record
  names the recorded session and the pane's CLI pid; otherwise a `system`
  `adopt_refused` event says why (`no_record`, `session_mismatch`,
  `pid_mismatch`), the old CLI is killed and the recorded session resumes
  in a new pane. A session the pane changed (a `/clear`) is a
  `session_changed` event, not followed (runners.md, Known gaps). Claims a
  previous runner left are settled from the transcript at start.
- The kind's rollover asks for the handoff, mines the old session and ends
  the CLI with `/exit`; a stop with no runner up reaps the pane
  (`cousin-runner --reap-pane`, run by the supervisor). The console's token
  view reads a tmux-kind cousin's usage from its pane's transcripts.
- The pane's stdio `cousin` server serves `reply` and `handoff` for a
  tmux-kind home, through the runner's own tool code.

### Fixed
- A runner asked to stop claims nothing new (during
  a held close for a kind switch the SDK runner answered a queued row before
  it stopped). `cousin-runner`'s signal handler calls the runner's
  `begin_stop()` at once (`SdkRunner`, `TmuxRunner`, the side sessions'
  `Sessions`, and a side session rebuilt during the stop), and `stop()` calls
  it first; from then on no turn, fold or digest is claimed, and a claim the
  stop raced goes back to the queue. What is live is still finished or
  settled. A signal during the stop's own teardown does nothing more, and
  the wake poke it sends never raises.
- The kind switch's notice is the first turn after the switch (rows
  queued before the switch were answered by a model that still believed
  the old kind). It is queued before the target starts, ranked
  ahead of every row (a flip or an interrupt included). A rollback closes
  it if it is still queued or claimed, and clears the tmux runner's
  `data/login-required.json`, so the restored kind never reads LOGIN
  REQUIRED from a trust dialog nobody accepted. A switch whose verify gave
  up but whose target took the notice later (the trust dialog accepted
  late) reads `switched`, with a `late` note, at the next read of its
  record; `cousin-migrate check` prints it.
- A pane lost while the runner stops is the stop's cut (under a
  systemd stop the unit's cgroup kill takes the tmux server first). The cut
  row reads "cut by restart", or "cut by a requested stop" when held (the
  held stop's own settle uses the same words), the restart mark tells the
  next start, and the loss counts toward no give-up.
- A tmux rollover's `data/runner-session.json` names the rollover's
  generation as soon as it moves (it kept the old one until the
  new session's first turn).

### Deferred to 1.24.x
- Context-pressure detection for the tmux kind's rollover (1.24.0 keeps the
  minimal rollover), `cousin-migrate --all`, `cousin-migrate adopt` (a legacy
  cousin onto the tmux kind with its session) and the docker `tmux` profile.

## 1.23.0 - 2026-09-25

### Added
- The console maps the rest of the framework, so every function has a UI
  path:
  - **Accounts**: every account with its kind, where it lives, its lanes
    and its cousins, never a secret. Check (no model call), validate (one
    turn, asked first), add, edit and remove entries through a validated
    writer, and log in per kind: a Claude login or token (the sign-in URL
    as a link, the code into a write-only box bound to the console session
    that started the login), an Anthropic key, opencode keys and OAuth per
    provider (Anthropic and Claude refused on opencode). Credential actions
    need a logged-in console user and are recorded in
    `data/accounts/audit.jsonl` (who and which account, never a value).
  - **MCP and policy**, per cousin and install-wide: the tool registry
    (toggles and limits), the home's `.mcp.json` servers (stdio, http, sse;
    a secret-looking value must be a `${VAR}` reference), selftest,
    last connection and approve (only on the lanes whose harness reads
    `.mcp.json`, with a typed confirm), and `policy.toml` (a removed deny
    asks first; `mcp__cousin__handoff` can never be denied; patterns are
    checked the way both runners compile them).
  - **Memory actions**: tensions and "retire this claim", search, remember,
    decide and history (the cite is the console user and the time; only the
    operator writes or retires an operator-level claim), the review queue,
    distill, compact and reindex as background operations, and the
    self-portrait (a person commits it, typing the slug back).
  - **System**: the supervisor's children (start, stop, reload), every
    cousin's one-shot schedules, console users (add, reset, remove; never
    the last one or yourself), backup now into a checked destination
    (owner-only files; a destination other users can write is refused
    unless it is sticky; a misplaced copy is reported in
    `data/system/audit.jsonl`, never deleted), `harness.toml [agent]` defaults with where each
    value comes from, and editors for media, embedding, hive,
    external-peers, outbound-filter, law and allowlist, each checked by its
    own loader before it is written.
- `toml_edit.write_file_keys` edits any TOML file byte for byte: root keys,
  table removal, a validate hook on the text and the parsed document.
- `backup.snapshot` takes an explicit target directory.

### Changed
- `mcp_server.approve_registration` keeps the settings file's mode, leaves
  no temp file behind, and writes through a symlinked settings path.
- `review_gate.settle` reads the held entries once under one lock.
- The self-portrait candidate is written through a fresh temp file and a
  rename, never through a link.

## 1.22.0 - 2026-09-24

### Added
- The console has a new look: restrained dark tokens with the current
  accent and icon, the overview as one fleet table with what needs the
  operator first and an activity rail (`GET /api/jobs?since_hours=`), the
  chat and its pane side by side, and memory grouped by truth level (a raw
  record now carries its entry's cite). Every existing control is kept. The
  pane's remembered state moved from `fw_pane_open` to `fw_pane_side` in
  the browser's storage, so a browser forgets it once.
- Console foundations for editing everything from the UI:
  `cousin_lib/agent_settings.py` (the `[agent]` schema per runner kind,
  validated with the runner's own checks: the opencode bridge guard, the
  account preflight, the lane check); `console/toml_edit.py` (floats, lists,
  dotted subtables, `write_keys` with a validate hook, byte-preserving);
  `console/secrets.py` (write-only secret fields, confined, checked by the
  runner's own reader); `console/longop.py` (one long operation per cousin
  with stages, a `cousin-op` event and `GET /api/cousins/<slug>/op`); and
  registration seams (route modules, jsx views, named slots, `SecretField`,
  `useLongOp`). The fleet row carries `lane`, `account`, `held`,
  `autoStart` and `loginRequired`. The spawn dialog picks the lane and the
  account; `tmux-legacy` is an explicit choice that no
  `COUSIN_DEFAULT_RUNNER` overrides. Dismiss, start, stop, restart and the
  auth switch hold the cousin exclusively (409 while another of them, a flip
  or a long operation runs on it).
- The SDK runner names a turn's long wait on its stream: a `system` `stall`
  event while a write, a fold or a control call runs past 30 s, and again
  with its duration when it ends.
- `[agent] commit_attribution`: install-wide in
  `config/harness.toml`, overridable per cousin in `cousin.toml`. `false`
  turns off the harness's own injected commit/PR attribution (a
  Co-Authored-By trailer, a "Generated with Claude Code" line); unset
  anywhere, `true`, the harness's stock behaviour. The SDK runner composes
  it into `options.settings` (and `validate_account`'s), side sessions get
  the same, and the tmux lane's `apply_project_settings` writes
  `includeCoAuthoredBy: false` and an empty `attribution` object into
  `<home>/.claude/settings.json`, idempotently and without touching an
  operator's own keys there. The resolved value rides the runner's head
  `runner` stream event.

### Fixed
- A resumed runner session is told why its last turn was cut: a runner
  restart or crash says it was not the operator and to continue; a requested
  stop says so; a console restart says to continue. The note is put once and
  never aborts start-up.
- A runner cousin's model and effort change in the console writes `[agent]`
  (not `[runtime]`), validated per lane: the SDK lane runs one smallest
  turn on the cousin's own account in a child process (the console's own
  environment is never touched), opencode checks the model and refuses an
  effort. An unchanged value runs nothing and asks for no restart.
- A runner's PreToolUse/PostToolUse job recorder waits at most 2 s on the
  shared jobs store; past that the tool runs, a late registration is
  withdrawn, and no row is left running.
- `{home_encoded}` is Claude Code's own project-dir encoding: every
  non-alphanumeric character is a dash.
- A migration rollback removes the runner lane's session records.
- The console's Telegram toggle runs its own bridge stop only when no
  supervisor is there at all; a slow supervisor stops nothing.
- `cousin-job` and the `job` tool refuse an empty program, or one with
  leading or trailing whitespace, before any row exists.
- The template sync now corrects a cousin's `mcp-registry.toml` when a
  `description` field still holds text an earlier framework release
  shipped, not just what it lacks entirely. The `job` tool's `run`
  command shipped with new wording for its own tool description and its
  `kind`, `title` and `desc` property descriptions, but the sync only ever
  ADDED missing tables and keys: a cousin spawned before `run` kept the
  old text pointing at `cousin-job start shell` through Bash forever. A
  small table of previously shipped values per field (`_KNOWN_TEXT` in
  `cousin_lib/template_sync.py`) tells a framework value the sync may
  still replace from the cousin's own edit of the same field, which never
  matches and is left alone; the correction is idempotent. The tmux-lane
  CLAUDE.md template now teaches the `job` tool's `run` as the doctrine
  for a tracked shell command, with `cousin-job start shell` through Bash
  named only as the fallback when the tool is missing; `examples/wren`
  regenerated to match.
- A peer's message (another cousin, thread `peer:<slug>`) that arrives while
  a turn runs is folded into that turn, as an operator's or a person's is,
  on the `sdk`, `opencode` and `fake` runners. It used to wait for the
  turn to end, and a turn has no length bound, so a peer's messages (a
  "stop" among them) could sit queued behind one long turn. Meeting, loop and schedule rows still wait for a
  turn of their own, and a peer already queued when one of those turns
  starts folds into it. The claim order at a turn boundary is unchanged.
  `reply` still never answers a peer thread, and with a peer folded into an
  operator's turn a `reply` that names no thread is refused, never guessed:
  the refusal names the operator's `thread=` and the peer's `send`. The
  contract item `peer_waits` is now `loop_waits`, and `midturn_fold` covers a
  peer message too.
- On the `sdk` runner a mid-turn write (a folded message, an interrupt row)
  no longer stops the turn's reader. It used to be awaited on the path that
  reads the CLI's output: once that output was full and unread, the CLI
  stopped reading its input, the write blocked, the reader waiting on it
  never drained the output, and hook replies queued behind the transport's
  write lock timed out, stalling the turn. Each turn now has one
  writer task that takes those writes in order (a fold taken before an
  interrupt is written before it) while the reader keeps reading. A folded
  row still counts as delivered only when the CLI echoes it; a write that
  wrote nothing still requeues its row and fails the turn; a write never
  begun when the turn ends goes back to the queue; an interrupt whose control
  write the turn's end cut off is closed delivered ("written as the turn
  ended"), never left claimed; a result counts as interrupted only when the
  interrupt reached the client; no writer outlives its turn.
- A chat row the runner cannot render into a message (a broken attachment,
  say) is closed `failed` with the detail "could not be rendered: <type>:
  <message>", whether it starts a turn or is folded into one; it used to be
  left `claimed` as a turn's first row. A folded one fails alone: the live
  turn and the rest of its claim go on.

## 1.21.0 - 2026-09-24

### Added
- A runner cousin loads the MCP servers in its home's `.mcp.json` (Claude
  Code's format: stdio, `http` and `sse`) beside its own `cousin` server; it
  used to get `cousin` only. `cousin` is reserved, so the tmux lane's entry
  that spawn writes is skipped, never started twice. `${VAR}` and
  `${VAR:-default}` are passed through for the agent CLI to expand from the
  runner's environment, so a secret is never on the CLI's command line; an
  unset variable with no default skips that server, and so does any
  reference to an account variable. A malformed file or entry is
  skipped with its reason in one `mcp_config` stream event (names and types
  only, never a value); the cousin still starts. The set is ordered by name,
  the user servers' tools stay deferred (only `cousin` is always loaded),
  side sessions get the same set, and `policy.toml` applies to their tools.
  Read once per runner: restart it to pick up a change. `cousin-migrate plan`
  lists the servers the runner will load, by name, in an `mcp` line.
- The contract says, in one fixed sentence, that other MCP servers from the
  home's `.mcp.json` may be present and how their tools are named. It
  applies at each cousin's next rollover; a restart resumes the recorded
  prompt.
- The `job` tool has a `run` command: `title`, `argv` (the command as an
  array, never a shell string), optional `desc` and `log` (relative to the
  home and confined to it). It is `cousin-job start shell --json [--desc D]
  [--home-log L] -- TITLE CMD`, the same launcher, on both lanes, with the
  title after `--` so no title is read as an option: the command runs detached in its own process group from the
  cousin's home, its output goes to the row's log, and the row closes with
  its exit code. It returns the job id and log path at once, and an answer
  from the launcher without a job id is an error naming what came back. An
  empty argv, a non-string element, a program starting with `-`, or a log
  outside the home or in `.secrets` is refused before a row exists. A cousin no longer needs `cousin-job`
  through Bash for a tracked long command, and the runner contract says so.
  An existing cousin's registry gains `run` at its next start or flip; the
  job tool's description and the `kind` text there keep their old wording,
  because the registry sync never changes a value a cousin already has.
- MCP registry: an `array` placeholder is checked (a JSON array of its
  `items` type, not empty unless optional), and a command's options go
  before a literal `--` in its argv.
- `cousin-job start KIND [options] -- TITLE [CMD...]`: with the title after
  `--`, nothing after it is re-read as cousin-job's own options (the job
  tool's `start` and `run` both use this shape, so a model's title or
  command can never set `--log`). The title-first shape keeps its options
  as before. A command whose program starts with `-` is refused, exit 2,
  no row.
- `cousin-job start --home-log REL`: a log path confined to the cousin's
  home with the console's own rule (home_files.resolve_in): absolute, `~`,
  `..` and `.secrets` are refused, exit 2, no row.

### Changed
- `cousin-job start ... --log PATH -- CMD` records the log path as absolute,
  so the console finds a relative one. `--log` itself stays unconfined: it
  is the operator's own flag.

### Fixed
- A long chat message on the tmux lane no longer reaches the cousin as a bare
  paste. Claude Code reads one keyboard read of more than 800
  characters as a paste and wraps it in a pasted-content block its system
  prompt tells the model to trust only where the user's own message asks,
  with nothing typed outside the block. A chat line over 600 bytes, or with a
  newline, is now preceded by `(Chat <Name>): <Name>'s message follows in
  full below; answer the message, not this line.`, typed as its own
  keystrokes with a short pause before the body. If the body then fails, or
  a login or trust menu appears during the pause, the header is backspaced
  out and nothing is submitted. A tmux call that hangs before the body starts
  erases the header the same way; one that hangs after it erases nothing and
  logs `stranded input possible` (docs/reference/chat-api.md, known limit). The header comes from the sender's name only; the line itself, its
  `(Chat <Name>): ` prefix and the single Enter are unchanged, and short
  messages are typed exactly as before (docs/reference/chat-api.md).
- A runner cousin's Telegram bridge is now a `cousin-supervisor` child,
  `telegram:<slug>`, beside `runner:<slug>`. It used to start only
  from the console's switch, as a process nothing watched: nothing brought it
  back after a reboot, a supervisor restart or a crash, and nothing stopped it
  with the runner. Now it starts after its runner when `[telegram]` passes the
  bridge's own check (a config that does not is one line with the reason, and
  no child), is restarted with the usual backoff, and is stopped and held with
  its runner. A rescan (`reload`, SIGHUP) adds or removes it as `[telegram]
  enabled` changes and restarts it when its token or operators change.
  `cousin-supervisor status` lists it. For a runner cousin the console's
  Telegram switch, token and operator changes write `cousin.toml` and ask the
  supervisor to rescan; they never start a bridge themselves. A bridge already
  running outside the supervisor is left alone while its config runs (the
  child starts once it is gone) and is stopped by the rescan once the config
  no longer runs. Switching the bridge off and on again before the old one is
  down keeps it. The token and operator routes report `bridge` like the
  switch does. A tmux cousin's bridge is unchanged.
- A cousin moved to the runner by `cousin-migrate apply` is handed its
  conversation from before the move. The working conversation does not
  carry: the runner starts a new session from the state digest, the handoff
  and memory. A new `handover` step, after `close`, records the tmux lane's
  last transcript (and the newest other one in the same directory) in
  `data/previous-transcript.json`, resolved through `config/harness.toml
  transcripts_dir`; a transcript it cannot find is recorded as missing and
  never fails the migration. The runner's first fresh start appends a fixed
  paragraph to its digest naming the path(s), read-only, to be read from the
  end by a subagent, and renames the record to `.consumed`; a rollback removes
  it. `plan` says the conversation does not carry, `apply` prints the
  recorded paths, and `apply` warns, with the file's age, when the handoff it
  leaves was not written during the close or is the emergency one.
- `cousin-migrate plan` no longer prints `warn 2.0.0` lines telling the
  operator to delete the tmux lane's keys (`[chat] port`, `tmux_session`, the
  harness's pane patterns, `config/agent-cmd`, a missing `[agent] runner`).
  The tmux lane stays a supported lane, so those keys are not deprecated and
  following the advice would break a tmux cousin. The removal table
  (`removed_keys`) is withdrawn with them.

## 1.20.0 - 2026-09-24

### Added
- The opencode lane: `[agent] runner = "opencode"` runs a cousin's turns
  through `opencode serve` (`OpencodeRunner`) instead of the Claude Agent
  SDK, on the same inbox, event stream, tools, policy and memory. One
  server per cousin on `127.0.0.1` with a fresh password per start, its
  `HOME` and XDG directories in the account's data dir, an allowlisted
  environment (no `OPENCODE_*` of the shell, no `*_API_KEY`), and a config
  rendered at every start: opencode's own hosted
  provider disabled, the model named (`[agent] model = "<provider>/<model>"`
  is required, no default; `small_model`), permission allow-all, the plugin
  pack, and one MCP server. opencode merges other sources over that config
  (its global config dir and `.opencode` under the account's `HOME`, with
  their plugin and tool dirs): the runner refuses to start while any is
  there, and runs no turn unless the config opencode actually runs with
  (`GET /config`) holds exactly the plugin pack, the one MCP server, the
  account's providers and the named models. An `auth.json` holds only `api`
  entries and other vendors' `oauth` logins. The framework's tools reach opencode as a
  remote MCP server the runner itself serves on loopback behind a per-start
  token, so every call runs in the runner against the live turn; the model
  sees them as `cousin_<tool>` and the contract in the system prompt names
  them so (`contract.render(..., tool_name=)`; the SDK lane's bytes do not
  move). Turns use opencode's v1 routes and its event stream: a message
  mid-turn is folded into the run, an interrupt aborts and requeues what the
  abort dropped, an auth failure (401/403) puts the rows back and waits for
  a login, a restart resumes the session opencode still holds, a rollover
  asks for the handoff and starts a new session with the state digest, and
  context pressure reads the model's limit. `[agent] opencode_bin`,
  `COUSIN_OPENCODE_BIN` and `[agent] opencode_models_fetch = false` (no
  models.dev fetch at start).
- `kind = "opencode"` accounts in `config/accounts.toml`: a `data_dir`
  (default `.secrets/accounts/<name>.opencode`, 0700) and either
  `providers` (keys in opencode's own `auth.json` there) or `endpoint` plus
  `endpoint_model` for a local OpenAI-compatible model (`endpoint_context`
  and `endpoint_output` give it a context limit). The lanes do not mix: an
  opencode cousin on a Claude account, or an SDK cousin on an opencode
  account, is refused (exit 2).
- The plugin pack, `plugins/opencode/cousin-policy.js` (plain JavaScript,
  no dependency): it enforces `policy.toml` in opencode's
  `tool.execute.before`, with opencode's tool names mapped to the SDK
  lane's, and the runner runs no turn until the plugin has acknowledged
  this start's policy file (opencode lists a configured plugin even when it
  failed to load). The runner records from the event stream what the SDK
  lane's hooks record: each tool call with its arguments, a `task` call as a
  subagent job, a checkpoint per turn, and on `session.compacted` the
  pre-compact checkpoint and a rollover. opencode installs nothing at boot:
  the runner marks its plugin library present.
- `cousin-account login <name> --provider <id>` for an opencode account: an
  API key from stdin (hidden on a terminal) or `--key-file`, written
  straight into the account's `auth.json` (0600, merged, tmp + rename),
  never through chat; `--method <label> [--via <slug>]` runs an OAuth
  method through the pty and relays its URL and instruction line one way
  (opencode 1.18.31 takes no code back; another vendor's subscription in a
  client it did not write is the user's terms risk). Refused: the provider `anthropic`
  by key or by OAuth, the provider `opencode`, anything naming the
  Claude-subscription bridge.
- The image's opencode variant: `--target opencode` adds the pinned
  opencode 1.18.31 binary (sha256-checked, x86-64 only; no node, no bun, no
  npm) at `/opt/opencode/bin/opencode`, 223 MB compressed within a 240 MB
  budget; `docker compose -f compose.yml -f compose.opencode.yml up -d`
  runs the framework on it (an override file, not a profile). The default
  image is unchanged.
- Claude runs on the Agent SDK only: on the opencode lane an
  account naming the `anthropic` provider, and a model, `small_model` or
  `endpoint_model` whose id contains `claude` or `anthropic`, are refused
  (exit 2). A test by name, a floor rather than a proof (docs/reference/runners.md).
- The bridge guard: the opencode lane never carries Claude subscription
  traffic. A config or environment naming the Claude-subscription bridge
  (its plugin, package, proxy or header names, a base URL on port 3456), an
  Anthropic provider or `ANTHROPIC_BASE_URL` on a loopback address, and an
  Anthropic OAuth login in `auth.json` refuse the start (exit 2). A test
  keeps every shipped file free of the bridge's names except the guard and
  the operator's runbook, "Remove the subscription bridge from a live
  install" in `docs/migrating.md`, which the framework never runs itself.
- The per-runner contract table, `docs/reference/runners.md` (what a runner
  is, the `sdk`, `fake` and `opencode` kinds, how to pick one, and the
  opencode lane's known gaps): one row per contract item, one column per
  kind, each IMPLEMENTED, PLUGIN or DECLARED, rendered by
  `python3 -m cousin_lib.runner.contract_table --write` from each runner
  class's `UNSUPPORTED` and `PLUGIN_ITEMS`; a test fails when the page is
  stale. The contract suite passes 21/21 against `OpencodeRunner` with
  nothing DECLARED. `plugin_items()` is an optional runner method.

### Changed
- `delivery.RUNNER_KINDS` gains `opencode`: `cousin-spawn --runner`,
  `COUSIN_DEFAULT_RUNNER`, the console's spawn and the supervisor take it.
- `cousin-runner` checks the account's lane for an `sdk` cousin too, and
  refuses an `opencode` cousin with `[agent.sessions]` mapping a kind to
  `"own"` (exit 2), as it refuses the fake runner: side sessions are the
  SDK lane's.
- `cousin-account status` on an opencode account reads presence only (no
  process); `cousin-runner --check-auth --validate` is refused for one.
- The Dockerfile's default target is an explicit last stage (`default`),
  the same image as before; the build context now carries `plugins/`.

## 1.19.0 - 2026-09-24

### Added
- The console's runner pane highlights what it shows: the event kind in the
  accent colour, text in white, tool calls and results in grey, diffs in diff
  colours, and JSON and markdown rendered. Untrusted text stays linear: every
  inline markdown pattern is bounded, markdown parsing stops after 20,000
  characters (the rest is shown as is), and JSON above 64 KB is not parsed.
- `[agent] effort` sets a runner cousin's effort (`--effort` on the CLI); an
  unknown level is exit 2 at start.
- `cousin-migrate` carries `[runtime] model`, `effort` and `auth` into
  `[agent]`. `plan` prints the runner's bundled CLI version, and a carried
  model or effort is written only after `--validate` ran one turn with it on
  the cousin's own account: a model the runner's CLI can't run is never
  written. `auth = "api_key"` becomes an `anthropic-key` account made from the
  cousin's key file; rollback removes only what apply made. `check` reports a
  `[runtime]` / `[agent]` mismatch.

### Fixed
- A runner cousin is told, in the fixed part of its contract, to reply, send,
  remember and schedule through its tools, not through the terminal CLIs an
  identity file may still name. It applies at each cousin's next
  rollover; a restart resumes the recorded prompt.
- `validate` (`cousin-runner --check-auth --validate`, `cousin-migrate
  --validate`) fails on an error inside the turn, a non-success result or an
  HTTP error status, not only on a result flagged as an error: the "model not
  supported" 400 used to pass. It never runs on credentials inherited from the
  invoking shell.

### Changed
- Requires `claude-agent-sdk` 0.2.159 (bundled CLI 2.1.281), the first that
  runs `claude-opus-5-5`.

## 1.18.2 - 2026-09-24

### Fixed
- A runner cousin on an `anthropic-key` or `claude-token` account can use
  its tools again. The account no longer sets
  `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1`: with it the bundled CLI forced the
  permission mode to `default` (every tool call asked, and a runner has
  nobody to answer) and required the sandbox for every Bash call. Measured
  on CLI 2.1.277 and 2.1.281. The account's key or token now reaches the
  commands the CLI starts, the cousin's own Bash included
  (docs/configuration.md, "No subprocess scrub").

## 1.18.1 - 2026-09-24

### Fixed
- The inbound gate refuses a sender named like one the framework writes
  itself (`fw-hook`, `runner`, `framework`, `unknown`, `system`,
  `schedule`; `delivery.FRAMEWORK_SENDERS`): a peer or node named
  `fw-hook` was threaded on `system` as a framework hook. `403`.
- `POST /peer/send` answers every refusal before the signature verifies
  with the same `401 {"error": "unauthorized"}`: a known peer's slug no
  longer answers a malformed body with `400` or an unusable entry with
  `503`, so a caller cannot list the configured peers. The no-reach and
  local-slug refusals come after the signature and keep their generic
  `503`; the console's log says why in every case.
- The shipped hive node logs `tell-home dropped` when the queen does not
  take a tell-home or no home is configured; it never retries one, and
  `docs/reference/hive-api.md` now says so.
- `docs/reference/hive-api.md`: a tell-home is shown under the name the
  operator minted the node's token with, and the node's `[tell-home: ...]`
  goes to `POST /hive/tell-home` when `TELL_HOME=1`.
- A runner cousin gets a chat image over 3.7 MB (4.9 MB once encoded,
  under the API's 5 MB cap) as a text block with its full path for the
  model's Read tool, which downsizes it, instead of an inline image the
  API refused (a phone photo failed its turn).
- A runner cousin's own tools (memory, send, reply, job, schedule,
  meeting, handoff) are always loaded: the CLI had deferred them behind
  its tool search, so a cousin had to search before its first call.

## 1.18.0 - 2026-09-24

### Added
- `POST /peer/send` on the console: another install's cousin writes to one
  of these with a message signed by the secret the two installs share
  (`Authorization: HMAC <sender>:<hex>`; `config/external-peers.toml`
  `inbound_token_file`, a 0600 file): the secret never travels. Behind the
  network guard, no console session. `reach` (required) limits where a
  peer may write, and anything outside it answers like a cousin that does
  not exist; `name` is how it is shown. The sending side signs with
  `token_file` and `sender`.
- `POST /hive/tell-home` on the queen: a node's `[tell-home: ...]` with its
  own token, to `config/hive.toml`'s `home_cousin` only, under the name its
  token was minted with (never the name it checks in with). A node built
  with home chat gets `TELL_HOME=1`; `home_chat_url` stays as the legacy,
  unauthenticated path.
- Both go through one gate (`cousin_lib/peer_inbound.py`): a plain sender
  name that is never the cousin's operator or a local cousin; a `msg_id`
  and a finite `sent_at` within five minutes, an id delivered once (a
  repeat is a `409`); control characters stripped; 30 messages a minute
  per sender; 16000 characters at most.
- `cousin-migrate plan` warns (`warn 2.0.0 ...`) about every key a cousin
  or the install still carries that 2.0.0 will reject, from one table
  (`cousin_lib/removed_keys.py`).

### Changed
- A message to a local runner cousin (`cousin-chat send`, the runner's
  `send` tool, the console's peer route) is written into its chat and inbox
  in the sender's own process: a runner cousin needs no chat server to be
  reached. A tmux cousin is still reached through its chat server.
- `cousin-reply` and the media `chat` commands store the reply themselves
  (`chat_api.reply`, what the chat server's reply route runs), with or
  without a chat server.
- The Telegram bridge reads replies from the cousin's chat store, not over
  HTTP, and a runner cousin's bridge needs no `[chat] port`.

### Fixed
- Control characters in a chat message or a sender's name are no longer
  typed into a tmux cousin's pane (the chat server's `/api/send` included).

## 1.17.0 - 2026-09-24

### Added
- `cousin-migrate plan|apply|rollback|check <slug>`: one running cousin from
  the tmux lane to the SDK runner as recorded operator steps (a clean stop,
  the auto-memory import, `[agent] runner = "sdk"`, the supervisor's start
  plus the cousin's chat server, a check that both stay up), the prior
  `cousin.toml` kept in `data/migration.json` byte for byte. `rollback`
  undoes exactly the steps that ran and starts tmux on a fresh boot packet.
  `apply` and `rollback` need `--yes`; nothing else migrates a cousin.
  `check` measures the week on the runner: inbox rows not done after an
  hour, tool calls with no recorded result, failed recorder hooks, the chat
  server. The runbook and the fleet's order are in `docs/migrating.md`.
- Valid time for memory claims, derived from raw: `cousin-memory history
  <topic>` lists each claim's id and when it was valid; `cousin-memory
  obsolete <topic> --entry <id>` (and the console's obsolete route with
  `entry`) retires one claim and keeps the topic.
- `cousin-memory tensions` (and `GET /api/memory/{slug}/tensions`): authored
  topics with two or more live claims of different content, to settle.
- A review gate: when more than `[memory] review_batch` (default 3) entries
  on authored topics were written since it last looked, they are held out
  of the distilled views, the boot packet and the runner's digest until
  kept. On the SDK lane it looks after every turn and at start, and a
  second model (`[memory] review_model`, default the cousin's own) reviews
  in the background (a `review_gate` event). `cousin-memory review` lists
  what is held; its `--keep`/`--drop` are the operator's, refused inside a
  cousin's own process tree.

### Changed
- `cousin-chat-watchdog` judges a runner cousin as running by its runner's
  lock, not a tmux session, so it brings a runner cousin's chat server back
  after a reboot or a crash (the supervisor runs none).
- The monthly raw fold no longer puts an entry-level obsolete mark, a
  retired or held entry, or a review gate record into a month's digest, and
  distill reads a topic with such entries from the whole history.

### Downgrade
- Raw memory written by 1.17.0 reads differently under 1.16.x and earlier: an
  entry-level obsolete mark that is its topic's newest line retires the
  whole topic, and held entries and the gate's records are distilled.
  Nothing in raw changes, and upgrading again restores the views.

## 1.16.0 - 2026-09-24

### Added
- `cousin-supervisor run` keeps an install's daemons up in one process:
  the console, the loops daemon and one `cousin-runner` per runner cousin
  (`[agent] runner = "sdk"` or `"fake"`, unless `[agent] auto_start =
  false` or a stop holds it; tmux cousins are never its). Every child's
  output goes to its stdout prefixed with the child's name (`console | `,
  `runner:wren | `). A child that exits is restarted after 1, 2, 4 ... up
  to 60 seconds, and five exits inside a minute mark it `failing` and leave
  it down with one loud line; a configuration exit (2) is `failing` at
  once, and the console's own restart (exit 75) comes back at once. Exit 5
  is busy, for a runner and for the loops daemon (another runner holds the
  cousin's lock, another loops daemon the install's): the child waits in
  `backoff`, retried after 1, 2, 4 ... 60 seconds with one line per
  attempt, and a busy exit is never counted toward `failing`, so it starts
  as soon as the holder is gone, however long that takes. It
  reaps every child and orphan, so it is a correct PID 1. On SIGTERM it
  stops the runners together (35 seconds each to finish the turn:
  `runner.main.STOP_TIMEOUT_S` plus 5), then the loops daemon, then the
  console, and exits 0; SIGHUP rescans `cousins/` without touching a
  healthy child. One supervisor per install (`run/supervisor.lock`).
- `cousin-supervisor status [--json] | start <slug> | start --name
  console|loops | stop <slug> [--no-wait] | stop --name console|loops |
  reload` talk to the running supervisor over `run/supervisor.sock`; a slug
  only ever names a runner cousin, `--name` the console or the loops
  daemon. `stop` answers once the child is down, `--no-wait` at once.
  `run/supervisor.json` holds the same status for readers that want a
  file, read only while a supervisor holds the lock. The console's fleet
  row gains `supervisor: {state}`, null when no supervisor runs (unknown,
  never stopped).
- A stop of a runner cousin holds it: the supervisor writes
  `<home>/run/held` (the time and who asked) and `start` removes it, and a
  held cousin is not started by a new supervisor, so the stop survives a
  supervisor restart, a `docker compose down` and `up`, an upgrade and a
  reboot until the next `start`, as a stopped tmux cousin stays stopped.
- A runner cousin's start and stop go through the supervisor: the console's
  start, stop and restart routes and `cousin-spawn --start` ask it instead
  of tmux and need no `config/agent-cmd`. The console's stop does not wait:
  it answers 202 `stopping` (200 `stopped` when nothing ran), and its
  restart answers 202 and starts the runner again in the background once it
  is down. With no supervisor running, a start answers 503 (the console,
  a restart's start half included) or exits 1 (`cousin-spawn --start`); a
  stop answers 200 with `"runner": "not running", "supervisor": "not
  running"` and still holds: it writes `<home>/run/held` itself and says
  `"held": true`, so a supervisor started later leaves the cousin down
  until `start` (a restart whose start is refused removes that hold
  again). A stop the supervisor refused is a 502 with its reason in the
  console, never `stopped`.
- `cousin-loops run` holds `run/loops.lock` for its life: a second loops
  daemon on the same root (a second clock) exits 5 (busy) with "another
  loops daemon holds <path>", and the first keeps running. A supervisor's
  loops child that meets such a holder waits for it and becomes the clock
  once it is gone.
- `cousin-spawn --runner sdk|fake [--account <name>]`, and `runner` and
  `account` in the console's `POST /api/cousins`, create a runner cousin;
  `COUSIN_DEFAULT_RUNNER` and `COUSIN_DEFAULT_ACCOUNT` supply them when left
  out (unset: a tmux cousin, as before). The console's spawn dialog sends
  neither, so those two variables decide for it.
- The framework as a Docker image: `Dockerfile` (the source tree installed
  in place at `/opt/framework` with the `sdk` extra, pip removed from the
  image (the venv's and the base image's), uid 10001, all state on the
  `/data` volume, `HOME=/data/home`, a health check on `/api/version`,
  `cousin-supervisor` as the command), `docker/entrypoint.sh` (makes the
  volume a framework root on every start, links `templates/` into the
  image, refreshes `config/*.example`, creates only `config/harness.toml`,
  installs the API key secret privately and declares `[accounts.api-key]`,
  warns while the console has no user) and an allowlist `.dockerignore`,
  so a checkout that is also a live root never leaks its state into the
  build.
- `compose.yml`: the `framework` service with the console on
  `127.0.0.1:8600`, the `framework-data` volume, `COUSIN_DEFAULT_RUNNER=sdk`
  and a 45 second stop grace period; the `embeddings` profile (Ollama).
  `compose.api-key.yml` is the API key lane, turned on with `cp
  compose.api-key.yml compose.override.yml`; `secrets/` and
  `compose.override.yml` are git-ignored.
- `systemd/cousin-supervisor.service` (`TimeoutStopSec=75`): the supervisor
  as one user unit in place of the console and loops units, never beside
  them. `systemd/README.md` gives the migration, which carries the old
  console's `--host` and `--port` into a drop-in, and the way back.
- CI builds the image, runs the runner contract suite inside it and fails
  over 180 MB compressed (`docker/image-size.sh`, `docker save | gzip -6`;
  the image is 162.2 MB).
- `docs/install.md` leads with the Docker install; `docs/operations.md`
  covers the container (what runs, holds, logs, the volume, backup,
  upgrade, extending the image, both auth lanes).

### Changed
- `cousin-runner` exits 5, not 2, when another runner holds the home's
  lock; 2 is configuration only.
- `cousin-backup` snapshots `data/inbox.db` first, then the other
  databases, then the runner's event stream (`data/stream/*.jsonl`, each
  copy cut to its last complete line), then the runner's state files as
  plain copies (`data/runner-session*.json`, `generation.txt`,
  `extract-cursor.json`, `propose-cursor.json`, `proposals.json`). A
  snapshot taken mid-turn restores to a runner that answers the row at
  least once: never lost, possibly answered twice.
- The console's restart route reports `supervised` under `cousin-supervisor`
  too (`COUSIN_SUPERVISED`, set for every child it starts).
- `docs/reference/loops.md` says how the loops daemon treats a runner
  cousin: alive while its runner holds the lock, and every delivery one
  inbox row.

### Fixed
- `python -m cousin_lib.loops run` ran nothing and exited 0: the module had
  no `__main__` block (the `cousin-loops` script calls it directly).
- A runner cousin's chat server no longer refuses to start without a tmux
  binary: its deliveries are inbox rows, so a node's `[tell-home]` and a peer's
  message reach the runner on a host without tmux.
- The console API reference said the restart route exits 0; it exits 75.
- `cousin-runner` retries its lock for about a second before it exits 5:
  `is_running` probes by taking the same lock for microseconds (the
  loops tick, the fleet poll, the console's stream), and a runner starting
  inside a probe was refused. This closes the race for every prober.
- `hold_loops_lock` closes its own fd in every process forked from the
  daemon (an at-fork handler, tolerant of a reused fd number): a worker
  loop's job runs through `jobs._spawn_tracked`, which forks twice with
  no exec, and flock locks are shared across fork, so the job-runner
  child used to inherit the daemon's copy of `run/loops.lock` and hold it
  open past the daemon's own exit - no clock until the job ended.
- A `start` (the console's route, `cousin-spawn <slug> --start`) on a
  runner cousin no longer trusts a stale `delivery.is_alive` read while
  the supervisor is stopping it: a runner can keep its lock for up to
  ~35s after a no-wait stop, and `supervisor.is_held` is true for that
  whole window (the stop writes it at once). A start in that window used
  to read the lock as live and answer "already running" without asking
  the supervisor at all, then the runner went down and stayed held with
  nothing said. It now asks the supervisor whenever the cousin is held,
  and reports its true answer - "still stopping", or a fresh start once
  it is down.
- `spawn.stop_cousin` with no supervisor running answered a runner
  "not running" without checking; a runner started by hand (bypassing
  `cousin-supervisor`) still holds its lock, and the stop now checks
  `delivery.is_alive` and reports "running" truthfully instead. It still
  cannot signal a runner with no supervisor to ask, so it only holds it
  down for the next one, as before.
- `docs/jobs-and-loops.md` did not say that `cousin-loops run --ticks 1`
  beside an already-running daemon exits 5, busy (the same lock a second
  daemon takes); `systemd/README.md` said a second loops daemon left the
  supervisor's loops child `failing` - it is `backoff` (busy, retried
  against the holder forever, never counted toward `failing`).

## 1.15.0 - 2026-09-24

### Added
- Side sessions on the SDK lane: `[agent.sessions]` in cousin.toml maps a
  thread kind to `"primary"` (the default) or `"own"`. A kind mapped `"own"`
  gets one session of its own for all its threads, in the same
  `cousin-runner` process and over the same inbox, with the primary's
  system prompt, tools and working directory (the cached prefix is shared)
  and the same memory. It answers while the primary is busy: a peer is no
  longer kept waiting behind a long task. Its first turn carries a side
  digest (the primary's state, the kinds of threads it is on and since
  when, the cousin's last activity note, then the state digest); it never
  carries a row's words, a sender or a thread key from the primary's live
  turn. The `handoff` tool is refused in a side session; it never proposes
  memories, never runs the `[session]` hooks, and starts over at context
  pressure or when the primary moves to a new generation. A side session
  that fails is restarted inside the process after a backoff; the primary
  and its running turn are never stopped for it. `operator` and `system`
  are always the primary's; an unknown kind or value is exit 2. Its session
  id is kept in `data/runner-session-<kind>.json`, its event stream in
  `data/stream/sdk-<kind>-<id>.jsonl`, headed by a `side_session` event.
  `runner = "fake"` refuses side sessions. A side session is not
  interruptible from the console in this release.
- One memory writer at a time per home: an flock on
  `data/.memory-write.lock`, held by the file-backed memory writes (raw,
  the decisions log and its rotation, the decisions backfill, the recall
  counts, the distilled views with their read of raw, the extraction
  cursors, the activity note, the raw fold's read-archive-remove of a
  month, the trash's check-and-replace), across threads and processes, on
  a lock file opened read-only (another user's lock file never shuts a
  cousin out). Before it, two writers at once could lose a decision from
  the log during its rotation, a recall count, or an extraction cursor, and
  a decision the backfill wrote into an old day file while `compact
  --target raw` folded that day was lost for good.

### Changed
- `data/last-activity.txt` is written through a temporary file, so a reader
  never sees it empty mid-write; a side session's note reads
  `[<kind> session] ...`.
- `data/generation.txt` is bumped through a temporary file and a rename.
- The SDK lane's pre-compact checkpoint shows the tail of the calling
  session's own event stream, not the newest stream file: with side
  sessions that file could be another session's, and a side session's
  checkpoint would have carried the primary's operator rows (and the
  reverse).
- `cousin-runner --once` exits 4 when any session waits for a login, not
  only when the primary does, and 3 when a side session cannot start.

## 1.14.0 - 2026-09-24

### Added
- A runner cousin's reasoning pane in the console: `GET /api/cousins/<slug>/stream`
  (its primary event stream as SSE, live, starting at the newest 200 events;
  frame ids are `<session>:<seq>`, so a reconnect resumes after its last event,
  and one after a runner restart gets a `session` frame and the new stream),
  `POST .../interrupt` (ends the running turn from outside the runner's
  process, past its first answer too) and `POST .../say` (a message to the
  running turn on the operator's thread; a login code is diverted, never
  delivered). The chat page shows it in place of the tmux pane.
- `cousin-watch <slug> [--follow] [--tail N | --after N] [--json]`: the same
  stream in a terminal, from the newest 200 events by default.
- An interrupt is an inbox row (source `interrupt`, priority 0), taken on every
  poll of a live turn: it closes `delivered` when it interrupted, `failed` when
  the CLI refused (the turn goes on) or when no turn was running (then it never
  runs as a turn); a tmux cousin never gets one typed into its pane. Contract
  items `interrupt_row` and `interrupt_row_idle`.
- `cousin-runner` writes a `runner` event first in its stream (kind, pid, the
  items it declares unsupported); the primary stream is the newest file headed
  by one, so a side session's stream never stands in for it. `runner/status.py`
  reads a runner cousin's state from its own stores, and the fleet row carries
  it as `runner`.
- The tokens view's prompt-cache hit rate per cousin and per day
  (`cache_read / (cache_read + cache_creation + input)`, a result with no
  usage left out): `/api/tokens` rows gain `cache`.

### Changed
- The console serves a runner cousin's chat (history, search, send, archive,
  reactions) from its `chat.db`, through `server/chat_api.py`, the library the
  chat server now answers with too: the same bodies on both lanes.
- A runner cousin's fleet row: `status` from the runner's lock, `chat:
  "console"`, `active` a live turn, `pid` the runner's, `lastMsgTs` read from
  `chat.db` read-only; no chat server call and no tmux call for it.
- `policy.toml`'s `ask` is enforced as deny with no approval surface yet; the
  deny reason, the docs and the example no longer promise one.

### Fixed
- The reasoning stream carries a thinking block's text (bounded at 8000
  characters, `truncated` when cut); it used to hold only its length.

## 1.13.1 - 2026-09-24

### Fixed
- A hit strong in both the keyword and semantic legs could vanish at a
  small `top`. `search()` asked each leg for exactly `top` candidates
  before fusion, so a document ranked just past the cut in BOTH legs
  never reached `_fuse`, although its fused score would have beaten a
  single-leg hit inside the cut. `search()` now asks each
  leg for `max(20, 4 * top)` candidates and still cuts the fused
  result to `top`.
- `captures_for` (and its sibling `read_capture`) called `.get()` on
  whatever `json.loads` returned; a capture file that held valid JSON
  that was not an object (a list, a number) raised `AttributeError`.
  `captures_for` runs on every operator message (`server/inbound.py`
  `divert_login_code`), so a single malformed capture file broke login
  diversion for every account. Both readers now treat non-object JSON
  like unparsable data: skipped, never raised.

## 1.13.0 - 2026-09-24

### Added
- `cousin-memory import-auto`: folds the agent CLI's own auto-memory,
  its `MEMORY.md` index included, into `memory/imported/auto/` with its
  provenance (`imported_from`, `imported_sha256`, `imported_at` in each
  file's frontmatter). A dry run unless `--apply`; idempotent through a
  manifest; a copy edited since the import is never overwritten, a copy
  removed is never brought back. A manifest that exists but cannot be
  read or parsed refuses instead of guessing: one `ERROR:` line on
  stderr naming the path, nothing written, exit 2; `search` stays
  tolerant of the same manifest (reads it as empty). A copy on disk with
  no row in the manifest is a conflict to merge by hand, unless it is
  exactly what this import would have written, which converges instead
  of blocking on a run that died between copying and saving the
  manifest. `--apply` first replays the cousin's own logged queries that
  reached that memory as a baseline; `--verify` replays them again and
  exits 1 on a lost memory, 2 when nothing was compared, including a
  manifest it cannot read (no comparison is attempted). Both bring the
  search indexes fully current first. An imported copy inherits its
  original's recall weighting, and search indexes it as its original's
  exact text (the provenance lines stripped), so both legs rank it the same.
- On the SDK lane, after a turn in which the cousin reached a decision
  and recorded none, the runner queues one `propose` row asking whether
  to keep it: the lowest priority, never about its own turn, at most
  `PROPOSAL_CAP` a rolling day. A `propose` event records each outcome;
  a step that fails while building the proposal (a broken store, a
  corrupt cursor or cap file) surfaces on that same event's `error`
  field instead of silently producing no proposal, and the turn still
  delivers.

### Changed
- `cousin-memory recall` (and the runner's `memory recall` tool) reads raw
  memory through the search index: a fact written by `remember` is
  recallable, not only a decision. With an embedding service, a hit must
  match the keyword or clear `[recall] min_score`. Without a keyword it
  lists the newest entries the cousin wrote, the framework's own log left
  out. A decision prints as before, a digested one too; times are now
  the raw entry's own (UTC for new decisions, where `decisions.jsonl`
  had local time); the empty result reads `No memories found`. Recall
  no longer counts as a search in the recall weighting.
- The first `recall` or search in a home copies every decision that only
  `data/decisions.jsonl` or its rotated archives hold into raw, once,
  with its original timestamp (marked in `data/.decisions-backfilled`);
  the log is still written but no longer recalled from, and
  `consolidate` counts raw only, so a decision is counted once. A raw
  line removed through the console's trash is never brought back by the
  backfill: a trashed twin counts as already handled.
- The distilled views rank the framework's own log (topics starting
  `episode:`, `job:`, `framework:`) after every authored topic.
- The SDK lane starts the agent CLI with `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`.
- A search finds a harness auto-memory file whose imported copy is current
  as the copy only.
- The `memory` tool's description in `config/mcp-registry.toml.example`
  says what recall now does. It reaches new homes; an existing home reads
  its own `mcp-registry.toml` (copied at spawn, never rewritten by a
  template sync) and keeps the old wording until that file is updated,
  which is also when its cached prompt re-creates once.

### Fixed
- The runner's proactive recall and memory tool read the runner's own
  framework root instead of whatever `FRAMEWORK_ROOT` names, and so
  does `refresh_if_stale` for its keyword index.
- A raw memory in the `[fw-recall]` line is named by its topic, not by the
  date of the file it sits in.
- A failing decisions backfill (a read-only or full `data/`, a bad byte
  in the log, a truncated or corrupt gzip archive under `memory/raw/archive/`)
  no longer silences `search` or `recall`: it prints one stderr line and
  writes no mark, so the next read retries; `consolidate` keeps the
  unguarded, loud failure, since it is a command a person runs. The same
  truncated or corrupt archive no longer crashes a search or recall
  outright either: the raw index and a raw hit's own lookup skip it like
  any other unreadable file.

## 1.12.0 - 2026-09-24

### Added
- The composed system prompt on the SDK lane: the law, a contract generated
  from the tool registry and the version, the authored identity (a missing
  one is a named degraded state, never an improvised persona) and the shared
  operator rules, byte-stable across generations so a rollover and a restart
  keep the prompt cache; passed as the `claude_code` preset with
  `exclude_dynamic_sections` and `snapshot`. The volatile layers (active
  state, task packet, retrieved memories, tool trace, calibration, the shared
  index) ride a state digest under the boot packet's own budgets and
  truncation order (`boot.fit`, shared with the tmux lane) as the first
  message of a generation.
- The framework owns the transcript: `SqliteSessionStore` over
  `data/sessions.db` implements the SDK's session store protocol (its
  conformance suite runs in the tests); a key-lane cousin resumes through
  the store, a login-lane cousin through the CLI's own resume; the first
  init after a resume must name the saved session or the runner starts fresh
  from the digest, loudly. A restart (`data/runner-session.json`) resumes
  the session and costs no generation.
- Usage per result into `data/usage.db` (cost as the per-client difference),
  the console token view reads both lanes; every turn is mined into raw
  memory, deduplicated against the flip miner and capped per rolling day
  (`extract.py`); mirror errors are recorded.
- Rollover as one awaited structured `handoff` call (STATUS open loops,
  threads, memories, the handoff file, in the ritual's order), the session
  bookends, a new session on the same prompt bytes, the digest first; on
  context pressure with hysteresis, at the daily cadence (`max_age`, the
  stagger kept), on `cousin-flip`, reincarnate and transplant (a bequest
  rides the handoff request); coalesced, never interrupting a live turn,
  never losing a row, an unanswered handoff ends in an emergency handoff
  from the real transcript, a failure before the new session ends
  `errored -> idle` with the generation unmoved.
- `rate_limited` is a state: nothing is claimed while a limit holds, a limit
  during the handoff postpones the rollover.
- Accounts: `config/accounts.toml` names `claude-login`, `claude-token` and
  `anthropic-key` accounts; `[agent] account` picks one; the environment per
  kind (`CLAUDE_CONFIG_DIR` under the account, the secret from a 0600 file
  under `.secrets/accounts/`, `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` for the
  secret kinds, twelve auth and provider variables scrubbed from the shell);
  `cousin-account list|status|login|token`: the operator logs in through the
  framework from a host shell (the CLI's own flow in a pty, the URL relayed
  through chat, the code captured once under `<root>/run/`, never stored in
  chat.db, a late or second code diverted); a cousin never obtains a
  credential. A dying login is detected in the turn (the typed
  authentication error, a 401 retry, the 401 result, a refused connect),
  written to `data/login-required.json`, shown by `cousin-chat list` and the
  Telegram bridge, waited out without a turn and without failing a row, and
  the runner reconnects when the credential changes;
  `cousin-runner --check-auth [--validate]` (exit 4).

### Changed
- `boot.py`'s budget engine is `boot.fit`, its shared tier `boot.shared_parts`;
  `trace` readers take an explicit root. `Inbox` gains `claim_id`, `open_rows`,
  `replace_body`, `done_if_queued`. `flip.flip` takes `reason` and
  `queue_if_stopped`; the loops daemon names its reasons. `api_key_file` is
  deprecated for `[agent] account`. The `handoff` tool's schema is the
  structured one (position, next_action, status, active_threads, learned).
- The event stream gains `usage`, `extract`, `rollover`, `rate_limit`,
  `auth` and the `system` subtypes `resumed`, `fresh`, `resume_failed`,
  `connect_failed`.

## 1.11.0 - 2026-09-23

### Added
- In-process tools on the SDK lane: the runner serves every registry tool
  (`memory`, `send`, `job`, `schedule`, `meeting`, and any other the cousin's
  `mcp-registry.toml` enables) as an in-process MCP server built from the one
  registry, so a tool exists on both transports or on neither, plus two tools
  that exist only there: `reply`, the only writer of the chat surface, which
  routes by the live turn (one thread implicit, two must be named, a named
  operator or person thread always reachable), and `handoff`. A registry
  command with no in-process handler stops the runner at start with the list.
  No process is spawned per tool call.
- In-process hooks: recording (job rows, activity lines) through the new
  `cousin_lib/recording.py`, memory recall off the loop with a 4 s budget and
  the chat server's own gates (one implementation, `memory_search.recall_context`),
  Stop and PreCompact checkpoints, `waiting_permission` on permission requests,
  and `policy.toml` (deny_tools, deny_bash_patterns on any tool's command, ask,
  outbound_filter) enforced as a PreToolUse hook that fails closed; a subagent
  must name the thread it replies to. Matched PreToolUse callbacks run
  concurrently in the CLI; the recorder consults the policy itself.
- Prompt-cache guards: every `result` event carries the SDK's `usage`;
  `session_init` carries the tools and MCP servers the CLI offered; tool
  definitions are byte-stable across connects (tested across interpreters);
  an opt-in live check requires turn 2 to read back what turn 1 cached.
- Producers on the runner: `delivery.accepted()` (a durable put is
  acceptance) and `delivery.is_alive()` (liveness from `run/runner.lock`);
  schedules, loops and meetings hand a runner cousin its items without
  waiting; a Telegram message for a runner cousin is stored and delivered by
  the bridge; chat hooks are one library call every send path makes.
  `cousin-runner` exports `COUSIN_HOME` and `FRAMEWORK_ROOT`, refuses an
  unservable registry with rc 2, and holds one lock per cousin.

### Changed
- `memory` (decide, remember, recall, activity) and `schedule` (add, list,
  cancel) are library functions the CLI calls, byte-identical output.
- `cousin-schedule tick` keeps a job pending when its deliverer says the
  delivery was not accepted.
- `[agent] runner = "sdk"` is no longer experimental for chat, schedules,
  loops and meetings.

## 1.10.0 - 2026-09-23

### Added
- The runner: a cousin can run with no terminal. `cousin-runner --home <home>`
  claims items from a durable thread-keyed inbox (`data/inbox.db`) in source
  priority order, drives one long-lived Claude Agent SDK client, appends
  every SDK message and state change to `data/stream/<session>.jsonl`, and
  marks each item done by the turn that consumed it. A message that arrives
  mid-turn from the operator is folded into the running turn and closed by
  its one result, and only once the CLI has echoed it (`replay-user-messages`):
  a row the CLI did not echo before the result belongs to the next turn and
  is closed by that turn's result. `FakeRunner` is the reference
  implementation; one contract suite (18 items: receipts, priority, folding,
  interrupt, outcomes, failure recovery, stop, the event stream) tests both.
  `cousin.toml [agent] runner = "sdk"` switches a cousin over and routes
  `deliver()` to the inbox; every tmux cousin is untouched and the key is
  experimental. The auth lane is the
  presence of the key in the session environment and nothing else (the
  login lane scrubs `ANTHROPIC_*` from the runner's environment), and
  `apiKeySource` from every session init is recorded so a cousin on the
  wrong lane is visible. One runner per cousin, held by `run/runner.lock`.
  A failed turn is drained to its result so the next turn starts in sync,
  reconnecting with `resume` as the fallback; a runner that cannot connect
  exits 3 for a supervisor to restart. Optional extra `sdk`.

### Changed
- `Inbox` grew `requeue`, `unfinished` and `get`.

## 1.9.1 - 2026-09-23

### Changed
- `claude-opus-5-5` heads the built-in model catalogue (`DEFAULT_MODELS`).
  The spawn dialog's default follows the catalogue head when `default_model`
  is unset.

## 1.9.0 - 2026-09-22

### Fixed
- A bounded foreground embedding pass is no longer silent. `ensure_index`
  reported `incomplete`, but `search()` branched on `busy` and `failed` only,
  so the flag was produced and never displayed: a semantic leg that had ranked
  against a small part of the chunks returned `notice=None` and its hits came
  back looking like a complete result over the whole corpus. Hits from a
  fraction of a corpus presented as complete are how a confident wrong file
  gets cited

### Added
- `ensure_index`'s report carries `ranked` (current chunks whose stored vector
  still matches their text) and `total` (current chunks in the corpus), so the
  notice can say how much of the corpus the semantic leg actually saw instead
  of only that it saw some. A carried-over or failed chunk keeps its old
  vector and is NOT counted: it is ranked against text that no longer exists,
  which is a worse failure than being unranked, not a better one. Both are
  None on the busy path, where the pass did no work and the coverage is
  unknown

## 1.8.0 - 2026-09-21

### Fixed
- A search no longer pays for a whole backfill. `search()` asks for a bounded
  embedding pass (24 chunks) and the loops daemon finishes the rest;
  `ensure_index(wait=False)` meant "do not queue behind another pass", not "do
  not do the work", so with the lock free a single query ran every embedding
  itself. Harmless while a cousin had a few hundred chunks; once the raw store
  was indexed a cousin's first query could sit for minutes with the embedding
  service pinned

### Changed
- The vector index is SQLite (`memory/vectors.db`, one row per chunk, the
  vector a float32 blob) instead of one JSON object read and parsed in full on
  every search, which made loading the index cost more than the embedding
  call it exists to serve. An existing `embeddings.json` is imported
  once on first read and removed
- A vector store too damaged to open is replaced rather than fatal: the index
  is a cache of what the sources say

## 1.7.0 - 2026-09-21

### Added
- Memory search indexes the raw store (`memory/raw/*.jsonl` and its monthly
  archives), one unit per entry, as the `raw` collection. It holds what
  `cousin-memory decide` and `remember`, the flip's transcript miner, the jobs
  ledger and framework events write, and nothing indexed it: `*.md` only. An
  entry reached recall solely through `distill`, which keeps one truncated
  line per topic and caps each file at 40 lines, so most topics could not be
  found

### Changed
- One result slot is reserved for a curated topic file (`memory/**/*.md`, or
  the harness auto-memory) when the ranking would drop every one of them.
  Indexing the raw store pushed curated files out of the top results,
  because BM25's length normalisation puts a short entry
  above a long file that names the term once. The reserved slot is the last,
  so the best match is never displaced; an explicit `--collection` is never
  overridden

### Fixed
- The same entry is indexed once however many files hold it. `raw_fold` keeps
  a month in both `<YYYY-MM>-digest.jsonl` and `archive/<YYYY-MM>.jsonl.gz`,
  and the twins carry the same topic and content under different metadata, so
  one memory returned as two hits

## 1.6.3 - 2026-09-21

### Changed
- Every producer that reaches a cousin (chat, reactions, chat hooks, loops,
  schedules, meetings, the flip, a pending boot) goes through
  `cousin_lib.delivery.deliver()` with a typed, thread-keyed item. The text
  reaching the pane is byte-identical; this is the seam the agent loop runner
  plugs into ([runners](docs/reference/runners.md))
- The memory recall line travels to the cousin as the item's context instead
  of being glued onto the message text. What the cousin reads is unchanged

## 1.6.2 - 2026-09-21

### Fixed
- The boot packet's MCP line claimed a scope it did not always have. A cousin
  with no persisted `runtime.session_id` (hand-made, or on its first flip) fell
  back to the newest log file, which is the pre-1.6.0 reading and may belong to
  an older generation. The line now says it could not be scoped instead of
  claiming the generation that just died

### Documentation
- The 1.5.1 WAL entry stated a property the build only permits; it now names the
  conditions under which WAL does not apply

## 1.6.1 - 2026-09-21

Maintenance release; no user-facing changes.

## 1.6.0 - 2026-09-21

MINOR rather than PATCH for one reason: `cousin-mcp --last-connection` gains
a third state on its public interface. Everything else here is a fix.

### Changed
- `cousin-mcp --last-connection` reports three states instead of two:
  `connected`, `FAILED`, and `no outcome recorded`. Exit 2 now also covers an
  attempt whose outcome was never written down, which previously exited 1 as
  a failure
- `mcp_logs.last_connection()` returns `state` (`connected` | `failed` |
  `unrecorded`) in place of `ok`, plus `reason` and `earlier`

### Fixed
- The boot packet's MCP line no longer predicts the session that is booting.
  It names the session it is about, reports that session's attempt time, and
  is scoped to the generation that just died whenever a `runtime.session_id`
  is on file; see 1.6.2 for what it says when none is
- An attempt whose outcome nobody recorded reads as unrecorded, not as a
  failure, and a failure in wording the parser has no literal for keeps its
  reason instead of printing "no reason recorded"
- The warning no longer claims "Nothing retries it": a harness session
  reconnects inside itself

## 1.5.1 - 2026-09-20

### Fixed
- WAL mode on `jobs.db`, `scheduled.db`, `hive.db` and the memory indexes,
  best-effort: `sqlite_util.wal` swallows a `sqlite3.Error` and SQLite converts
  the journal on the first WRITE, so a database on a network filesystem, or one
  nobody has written since, stays in the rollback journal
  <!-- wording corrected in 1.6.2: the original entry stated the property
       without the condition the build merely permits -->

## 1.5.0 - 2026-09-20

### Added
- `cousin-mcp --last-connection`: why a cousin's MCP server failed, with the
  server's own stderr
- The boot packet reports a failed MCP connection
- `mcp_logs_dir` in `config/harness.toml`

## 1.4.0 - 2026-09-20

### Added
- Every cousin flips daily, whether or not its `cousin.toml` says so
- `default_flip_at` in `config/harness.toml`; `flip_at = "never"` opts a
  cousin out
- `cousin-loops flips`: each cousin's flip time and where it comes from

## 1.3.1 - 2026-09-20

### Fixed
- Additive column migrations raced between two openers of the same database
- The console reports a serving thread that outlives `stop()`

## 1.3.0 - 2026-09-20

### Changed
- A tool that does not validate is skipped with a warning instead of killing
  the MCP server. Unparseable TOML and the tool ceiling stay fatal
- `cousin-mcp --selftest` exits 1 when a tool was skipped

## 1.2.2 - 2026-09-20

### Fixed
- An added registry table goes in with its own tool, not at the end of the file

## 1.2.1 - 2026-09-20

### Fixed
- `cousin-spawn <slug> --sync-template` crashed instead of running

## 1.2.0 - 2026-09-20

### Fixed
- The MCP registry sync is additive at every level. A command or property
  added inside a tool block a cousin already had never reached it

## 1.1.0 - 2026-09-19

### Fixed
- Closing a shell job ends its processes, not just the runner
- A finished job whose process group still has processes is shown as a leak

## 1.0.3 - 2026-09-19

### Fixed
- Install docs and README quick start, from a clean Ubuntu 24.04 install

## 1.0.2 - 2026-09-19

### Fixed
- The console fits on a phone: no view, inspector or modal is cut off

## 1.0.1 - 2026-09-19

### Fixed
- The tokens page reads every transcript in the window, not only today's
- Each message counts once; totals were roughly doubled

## 1.0.0 - 2026-09-19

### Changed
- **Breaking:** `cousin-meeting teach` is removed; the template sync replaces it
- Every start and flip syncs the framework part of `CLAUDE.md` from the
  template. `## Identity` and `## Voice` stay the cousin's own

### Added
- `cousin-spawn <slug> --sync-template`, with `--apply`

## 0.12.1 - 2026-09-19

### Fixed
- The console pane no longer flickers while a cousin works
- Telegram first-time setup with no operator configured

## 0.12.0 - 2026-09-19

### Added
- A Telegram panel per cousin in the console, and the bridge starts and stops
  with its cousin

## 0.11.0 - 2026-09-19

### Added
- `cousin-reply --image` and `--video` attach to the reply

### Fixed
- Telegram attachments over the upload limit, and rejected sends log the reason

## 0.10.0 - 2026-09-19

### Changed
- Every cousin's memory index is kept fresh by the loops daemon

## 0.9.0 - 2026-09-19

### Added
- Telegram carries images, video and voice both ways

## 0.8.2 - 2026-09-19

### Fixed
- A failed Telegram relay no longer loses the message; the bridge saves its
  position

## 0.8.1 - 2026-09-19

### Fixed
- The boot packet gives the same pre-exit order as the rest of the docs

## 0.8.0 - 2026-09-19

### Added
- Delete a meeting, turn numbers in every turn line, and an opening notice

## 0.7.0 - 2026-09-19

### Changed
- `[memory] scope` is `private` or `shared`; `both` is read as `shared`

## 0.6.0 - 2026-09-19

### Added
- Meetings: a chat shared by the user and several cousins, in rounds.
  `cousin-meeting`, a console page, and docs

## 0.5.0 - 2026-09-19

### Added
- Boot packet layer 2, shared rules and fleet memory

## 0.4.0 - 2026-09-19

### Changed
- Sidebar groups are saved per console user on the server

### Fixed
- The daily flip skips a stopped cousin instead of starting it

## 0.3.0 - 2026-09-18

### Added
- Memory fills in its own truth levels: framework changes at L1, finished jobs
  at L2, hedged sentences at L4
- `cousin-memory obsolete TOPIC --why ...` retires a topic (L5)
- The documentation is rewritten from scratch

## 0.2.0 - 2026-09-18

### Added
- Remote cousins on other machines, with the console as the hive queen
- Truth levels on memory writes, and a layered memory explorer
- A read-only file browser per cousin
- Markdown and Mermaid in chat; images, video and audio
- `config/external-peers.toml` for cousins on another install

### Fixed
- Chat is not typed into a pane showing a menu or a prompt
- The console pane cursor and mouse behave

## 0.1.0 - 2026-09-18

The first numbered release: cousins with their own memory, chat and
lifecycle; the loops daemon; per-cousin auth; the web console; optional
media, Telegram and remote cousins; systemd units and backups.
