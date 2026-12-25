# Telegram bridge

*Optional: nothing on this page is needed to run a cousin.*

The bridge relays one [cousin](glossary.md#cousin)'s chat to Telegram and back, so you can talk
to the cousin from your phone. It is the only feature in the framework
that sends your content to a third party. It stays off until it is fully
configured, and refuses to start otherwise.

Code: `cousin_lib/telegram.py` (entry point `telegram_main`, CLI
`cousin-telegram`). Tests: `tests/test_telegram.py`. Provisioning and lifecycle:
`cousin_lib/telegram_admin.py`.

## What it does

- **What leaves the machine:** HTTPS to `api.telegram.org`, and nothing
  else, unless you configure a transcribe provider: then a voice note's
  audio also goes to that provider's `url` ([below](#voice-notes)). The
  bridge long-polls Telegram (`getUpdates`) for your messages
  and posts the cousin's replies back. It opens no port and needs no
  public URL or webhook. Everything in the Telegram chat passes through
  Telegram's servers.
- **What it touches locally:** the cousin's chat store and its
  [runner](glossary.md#runner)'s [inbox](glossary.md#inbox). The bridge stores an inbound message in the cousin's
  `data/chat.db` and delivers it to the inbox itself, then captures a
  correction and fires the chat hooks, the same steps every chat send
  takes ([chat](chat.md#where-a-message-goes)). Replies are read back from
  the same `data/chat.db`, in the bridge's own process. It never types
  into a terminal and keeps no chat history of its own.
- **Which cousins:** only a runner cousin (`[agent] runner` in
  cousin.toml). A cousin with no runner is refused by name: the bridge
  exits 2 at start with the line
  `<slug> has no [agent] runner: 2.0.0 has no legacy tmux lane ...`
  on stderr. If the runner is taken out of `cousin.toml` while the bridge
  runs, each message is refused with the same line in the log and retried
  on the next pass.
- **Its state:** where it is, in `data/telegram-bridge.json`
  ([below](#the-state-file)), and the senders it refused, in
  `data/telegram-pending.json` ([security notes](#security-notes)).
- **What it depends on:** the bridge belongs to its cousin. It is a child
  of `cousin-supervisor` and starts and stops with the cousin's runner
  ([when it runs](#6-when-it-runs)).

One bridge serves one cousin. For two cousins on Telegram, create two
bots and run two bridges.

## Interface

A Telegram message from an allowed operator lands in the cousin's chat
exactly as if it had been typed in the console, in the [thread](glossary.md#thread) named for
that operator. The cousin's replies in that thread go back to Telegram,
whether the message came from Telegram or from the console.

| direction | Telegram side | chat side | status |
|---|---|---|---|
| in | text message | a normal line from `<operator name>` (`relay_inbound`) | works |
| in | photo, with or without a caption | an image attachment. The caption is the text, or `[photo]` if there is none. Telegram's largest size is taken, up to 10 MB (`_MAX_INBOUND_BYTES`); a bigger photo is logged and skipped | works (0.9.0) |
| in | voice note, audio file, round video note | a line with what was said: `[voice note 0:42] <transcript>`, the caption above it if there is one ([voice notes](#voice-notes)) | works (3.54.0) |
| in | a sound message that could not be transcribed (no provider, provider down, over 10 MB, nothing heard) | a line that says so: `[voice note 0:42, not transcribed: <reason>]`, so the cousin can ask for text. The log has the same reason | works (3.54.0) |
| in | video, sticker, document, anything else | not relayed. The log says `skipped a message from <id> that is neither text, a photo nor sound` | not supported |
| in | a message from an id not in `operators` | dropped, and the stranger gets no answer. The log says `rejected message from unauthorized Telegram id <id>` | by design |
| out | a text reply | `sendMessage` to every Telegram id of that thread's operator | works |
| out | an image reply (`cousin-reply --image`, `cousin-image`) | `sendPhoto`, uploaded as a file (`_tg_upload`), with the reply text as the caption | works (0.11.0) |
| out | a video reply (`cousin-reply --video`, `cousin-video`) | `sendVideo`, with the caption | works (0.11.0) |
| out | a voice reply (`cousin-voice`, an mp3) | `sendAudio`, with the caption (`_upload_spec`). It arrives as an audio file, not as a Telegram voice note | code path present, not live-tested |
| out | the daily cost cap refused a [turn](glossary.md#turn) (`data/cost-cap.json`, [configuration](configuration.md#agent-daily_cost_cap_usd)) | one `sendMessage` to every operator, once per UTC day and only on that day (`relay_cap_notice`) | works |

Outbound attachments ride the reply row: `cousin-reply --image` or
`--video`, and the media commands, record `attachment_kind` and
`attachment_path` on the row ([chat](chat.md)), and the bridge uploads
that file. It relays nothing else from the cousin's disk.

The bridge checks each attachment before uploading it (`_unsendable`).
A file that is missing, a photo over 10 MB, or any other file over
50 MB (Telegram's bot upload limits, `_UPLOAD_LIMITS`) is skipped
with a log line such as `reply 14650: attachment <path> is 12.3 MB, over
Telegram's 10 MB limit, skipped`. The **whole reply** is skipped,
caption included, so the operator gets nothing on Telegram for it. It
is still in the console. Without this check, a missing file would look
like a transient error and hold the thread's cursor on that reply for
good.

The Telegram chat and the console thread are the same conversation only
if the operator's `name` in `[telegram]` matches the thread you use in
the console. Thread names ignore case and treat spaces as underscores
(`normalize_chat_user` in `cousin_lib/server/storage.py`). Use the same
name as the cousin's `[operator] name`. Then Telegram messages count as
the operator's too: they are delivered on the operator's thread, and
correction capture keys off that name (`is_operator` in
`cousin_lib/server/storage.py`). An
entry with no `name` lands in a thread called `operator`
(`_thread_name`).

## Voice notes

A voice note, an audio file or a round video note becomes text before
it reaches the cousin. The bridge downloads it (up to 10 MB) and sends
it to the `[transcribe]` provider in `config/media.toml`
([media](media.md#transcription)), in the languages the sender set in the
console, if any ([each speaker's
languages](media.md#each-speakers-languages)), then relays the transcript with its
length: `[voice note 0:42] what was said`. The cousin answers in text,
as for any message.

A sound message always reaches the cousin as a line, never as silence.
When there is no transcript, the line says why
(`[voice note 0:42, not transcribed: no transcribe provider configured; ...]`),
so the cousin can ask for the message in writing. A failed download
from Telegram is retried like a photo; a failed transcription is not,
so one bad note never holds up the messages behind it.

The bridge handles one update at a time, so while a note is being
transcribed the messages after it wait. On a slow CPU a local model can
take a few times the note's length.

The audio file is not kept: only the text is stored in the chat.

## Set it up

Steps 1-4 are done once per cousin. By hand they need a shell on the
host. Section 5 does steps 3 and 4 from the console instead. Either way,
the token never appears on a command line or in a chat.

### 1. Create a bot

In Telegram, open **@BotFather**, send `/newbot`, and pick a display name
and a username ending in `bot`. BotFather answers with the token, which
looks like `123456789:AA...`. Anyone who has the token controls the bot,
so treat it like a password. Don't paste it into a cousin's chat, a
tracker item or a shell command. If it leaks, send `/revoke` to
BotFather, then save the new token: in the console panel, which
restarts the bridge, or by hand (step 3), followed by a restart of the
cousin.

### 2. Find your numeric Telegram user id

The allowlist uses the numeric id, not your `@username`. The id is a
number such as `88487857`. The bridge can show it to you, without any
third-party bot:

1. Do steps 3 and 4 with a placeholder id:
   `operators = [{ user_id = 1, name = "ana" }]`. The bridge runs only
   when at least one operator is set (`ready` in `telegram_admin.py`).
2. Start the cousin, which starts the bridge ([section 6](#6-when-it-runs)),
   and send the bot any message.
3. `data/telegram.log` shows `rejected message from unauthorized
   Telegram id 88487857 (not in operators)`, and the console lists the
   sender under "waiting to be added". That number is your id. Replace
   the placeholder with it, in the console or in `cousin.toml` followed by
   a restart of the cousin.

A lookup bot such as @userinfobot also shows your id, but that
means messaging a third party.

### 3. Write the token file

The token lives in a file under the framework root, and `[telegram]
token_file` names it relative to the root. The convention is
`config/telegram/<slug>.token`. `config/` is gitignored. Create the file
private first, then put the token in with an editor, so the token never
passes through your shell history or a process list:

```
mkdir -p config/telegram
install -m 600 /dev/null config/telegram/wren.token
$EDITOR config/telegram/wren.token      # paste the token, save
```

The bridge reads the file and strips surrounding whitespace
(`load_bridge_config`). It does not check the file mode, so the `600`
is up to you.

### 4. Add the `[telegram]` table to `cousin.toml`

```toml
[telegram]
enabled = true
token_file = "config/telegram/wren.token"    # relative to the framework root
operators = [{ user_id = 88487857, name = "ana" }]
```

| key | meaning |
|---|---|
| `enabled` | must be `true` |
| `token_file` | the token file, relative to the framework root |
| `operators` | the allowlist: `{ user_id, name }` per person. Several entries are allowed. Entries that share a `name` share one thread, and each reply goes to every id with that name |

The bridge refuses to start (exit 2, the reason on stderr) if any of the
following is true (`load_bridge_config`):

| stderr says | fix |
|---|---|
| `no [telegram] section; the bridge is off for this cousin` | add the table |
| `[telegram] enabled is not true` | set `enabled = true` |
| `no framework root: ...` | run it on a home at `<root>/cousins/<slug>`, or set `FRAMEWORK_ROOT` |
| `no bot token at <path>; ...` | write the token file (step 3) |
| `no operators configured; ...` | add at least one `{ user_id, name }` |

### 5. Provisioning from the console

The cousin's inspector has a **Telegram** panel ([console](console.md)) that
does steps 3 and 4 without a shell:

1. Paste the token from @BotFather and save it. It is written to
   `config/telegram/<slug>.token` (0600) and checked with `getMe`; the
   panel shows the bot's @name and never the token again.
2. Open the bot in Telegram and press **Start**. You are not an operator
   yet, so nobody is served; the panel shows you under "waiting to be
   added" with your numeric id. On a fresh bot no bridge runs yet (it
   needs an operator), so the console itself reads the bot's pending
   messages (`getUpdates` without an offset, which confirms nothing and
   never runs beside a live bridge). Check the id and @name, then click
   **add**.
3. Switch the bridge **on**.

The same routes are in the console API reference (`/api/cousins/<slug>/telegram`).

### 6. When it runs

The bridge belongs to its cousin: it starts when the cousin starts if
`[telegram]` is enabled and complete, and stops when the cousin stops. Its
pid is in `data/telegram.pid` and its output in `data/telegram.log`. A token
or operator change from the console restarts it. There is no separate
service unit: two bridges polling the same bot make Telegram answer 409
Conflict.

`cousin-supervisor` runs it as a child, `telegram:<slug>`, beside
`runner:<slug>`, started after the runner. It is restarted when it crashes,
with the same backoff as every other child, and it comes back after a
reboot or a [supervisor](glossary.md#supervisor) restart. A stop of the cousin (`cousin-supervisor
stop <slug>`, the console's stop button) stops the bridge and holds it with
the runner; `start` brings both back. A config that does not pass the
bridge's own check (not enabled, no token, no operator) gets no child, and
the supervisor prints one line with the reason (`supervisor: telegram:wren
not started: no operators configured ...`). `cousin-supervisor status` lists
the child with the others. The console's switch, token and operator changes
write `cousin.toml` and ask the supervisor to rescan (`reload`), which adds,
removes or restarts the bridge; the console never starts a bridge itself.
Switched on again after it was off, the bridge starts at the newest message of
each thread: replies written meanwhile are in the chat and are not sent. A
restart of a bridge that was on resumes where it stopped.
After editing `[telegram]` by hand, run `cousin-supervisor reload`. Its
output goes to the supervisor's output (`telegram:wren | ...`) and to
`data/telegram.log`.

A bridge already running outside the supervisor (one started by hand, or by
an older release) is left alone while the config runs: the child waits in
`backoff`, says why in `status`, and starts once that bridge is gone. When
the config no longer runs (switched off, no operator left), the
supervisor's rescan stops that outside bridge too. To hand an old bridge to
the supervisor, switch it off and on in the console. With no supervisor
running, the console's switch still stops such a bridge; it never starts
one.

To run it by hand, `--home` alone is enough on a standard install. The
root comes from `FRAMEWORK_ROOT` or from the home's location:

```
cousin-telegram --home cousins/wren
# or: COUSIN_HOME=$PWD/cousins/wren cousin-telegram
```

### 7. Press Start in Telegram

Open the bot in Telegram and press **Start**. A bot cannot send the
first message to a user. Until you press Start, every reply fails with
HTTP 400. The bridge treats a 4xx as permanent: `data/telegram.log` shows
`reply <id> to <user id> rejected, skipped: HTTP 400: Bad Request: chat
not found`, and the reply is **not** retried (`relay_outbound`,
`_permanent`). Replies the cousin wrote before you pressed Start are not
delivered later.

Pressing Start sends `/start` to the bot, and the bridge relays it like
any other text, so the cousin sees a `/start` line in its chat.

Then send a message and check that the cousin answers on Telegram.

## The state file

`<home>/data/telegram-bridge.json` (`load_cursors`, `save_cursors`):

```json
{"tg_offset": 512345678, "threads": {"ana": 14650}}
```

- `tg_offset` is the next Telegram update to fetch. It moves past an
  update only once the update is relayed or permanently rejected
  (`pump_inbound`).
- `threads` has one cursor per operator thread: the last chat row id
  handled. It moves past a reply only once the reply is delivered or
  permanently rejected (`pump_outbound`).
- The file is written atomically after every step (a temp file, then a
  rename), so a restart resumes where the bridge stopped.
- On the first start, and for a thread with no cursor, the bridge begins
  at the thread's newest row. It does not send your chat history
  to Telegram. A missing or unreadable file counts as a first start.
- To re-send from a given point, stop the bridge, edit the thread's
  number, and start it again. Deleting the file only resets the bridge to
  "from now on".
- `login_notified_since` is the `since` of the last `data/login-required.json`
  the bridge relayed (below); absent until the first one.

## Login and billing notices

For a runner cousin, when its account needs a login or its billing stopped
it (`data/login-required.json`, see
[configuration](configuration.md#datalogin-requiredjson)), the bridge sends
one line to every id in `[telegram] operators` (not just the thread that
happened to be open): `<slug>: account <account> needs a login (on <host>).
<action>.`, or `... has a billing problem ...` for a billing stop. It sends
this once per `since`: a login that is fixed and fails again later (a new
`since`) is notified again, but the same stop is not repeated every poll.
This rides the bridge's own send path (`tg_send_text`), separately from chat
relay; a notice a cousin's own `relay_notice` (`cousin-account login|token
--via <slug>`, the sign-in URL) posts as a chat row from `cousin-account`
reaches Telegram through the ordinary outbound pump instead, like any other
row in the cousin's chat.

A login code pasted back through Telegram is diverted by the bridge like one
pasted in the chat page: never delivered to the cousin and never kept in its
chat history. It does stay in Telegram's own message history, which the
framework cannot reach; the code is single-use and tied to that login flow,
but you may delete the message.

## Errors and delivery

- **Transient** (network errors, Telegram 5xx, rate limits (429)): logged (`inbound error, retrying` / `outbound
  error, retrying`) and retried on the next pass. The bridge does not
  exit and nothing is lost. Delivery is at least once: when one of
  several operators fails, the retry can send the reply again to the
  ones who already had it.
- **Permanent** (any other 4xx, such as a bot the operator blocked, or no
  Start pressed yet): logged with the message id and skipped, so one bad
  message cannot hold up the ones behind it.
- An HTTP error in the log carries Telegram's reason, taken from its
  `description` (`_describe`, 0.11.0): `HTTP 403: Forbidden: bot was blocked by the
  user`, not just `HTTP Error 403`.
- **Not delivered**: when the cousin's inbox does not take a message (the
  inbox write failed), nothing is kept: the bridge removes the row it
  stored, answers the sender in Telegram with "Not delivered: ..." and
  the reason, logs it, and moves on to the next update. Send it again
  yourself.
- A pass runs about every 5 seconds (`run_bridge`, `poll_interval`).

## Security notes

- The allowlist is the perimeter. With no operators the bridge will not
  run, because an open bot would serve whoever finds its username.
- Strangers get no answer, so the bot never confirms it exists. Their
  ids are in `data/telegram.log`. The five newest are also kept in
  `data/telegram-pending.json` (`note_refused`), and the console offers
  them as "waiting to be added". Anyone who messages the bot can land
  on that list, so check the id and @name before you click **add**.
- The token is read only from the file. It is never a flag, an
  environment variable or a config value, so it doesn't end up in `ps`,
  shell history or `cousin.toml`.
