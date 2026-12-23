# Hive API

The routes the queen serves to remote [cousins](../glossary.md#cousin), the tokens that guard them, and the small HTTP server each remote node runs. Read this when you're debugging a node or writing your own. For setting up remote cousins, read [remote cousins](../remote-cousins.md).

The hive is off until you turn it on. Then there's one queen, and nodes on other machines talk to it outbound only: a node needs no open port for the bus to work, so one behind NAT is fine. The queen keeps everything durable in `shared/hive/hive.db`: tokens, one [inbox](../glossary.md#inbox) per slug, a memory corpus, and the nodes that have checked in.

There are two ways to run a queen. Both run the same route code over the same database.

```toml
# config/hive.toml: the console becomes the queen, on its own port
enabled = true
public_url = "http://192.0.2.10:8600"   # the console as nodes reach it
checkin_seconds = 60                     # at least 5
home_cousin = ""                         # optional: [tell-home: ...] through POST /hive/tell-home
```

```sh
# or a queen on its own, no console
cousin-hive serve --host 0.0.0.0 --port 8101
```

A `hive.toml` that exists but is broken (bad TOML, `enabled` not a boolean, `public_url` not an http(s) URL, `checkin_seconds` under 5) turns the hive off in the console, with the reason on stderr and in `GET /api/hive`. `cousin-hive serve` refuses to start on it.

With the hive off the console answers every `/hive/` path `404` and never creates the database.

## Tokens

A token looks like `hive_` plus 32 random URL-safe characters. It maps to one slug and a scope, and it's the only identity there is: every route but health reads the sender from the token, never from the request body, so one node can't pretend to be another.

```sh
cousin-hive mint kestrel                  # prints the token; scope own,shared
cousin-hive mint kestrel --scope own
```

Building a node from the console (or with `cousin-spawn-node`) mints one for you with `own,shared` and bakes it into the node's `node.env`. Minting is idempotent per slug: if Kestrel already has a live token you get the same one back, so rebuilding a node doesn't cut off the running one.

The scope decides what the token can read and write in the memory corpus:

| scope on the token | reads | writes |
|---|---|---|
| `own` | memories this slug wrote with scope `own` | scope `own` |
| `shared` | every memory with scope `shared`, whoever wrote it | scope `shared` |

A third scope, `embed`, stands alone and is no node's: it is the key of the program that runs an [embedded cousin](#embedded-cousins). It opens `/hive/embed/` and answers `403` on every other route below, as a node's token does on that one. A slug has one kind of token at a time.

A memory written as `own` is only ever recalled by the slug that wrote it, whatever other tokens carry. A token can only write into a scope it carries, so an own-only node can't put text into the shared corpus. Inboxes don't depend on scope: every token reads its own inbox and nobody else's.

Tokens don't expire. To cut a node off, revoke it:

```sh
cousin-hive revoke kestrel     # every live token of the slug, 401 from the next request
cousin-hive forget kestrel     # after revoking: drop its token and node rows
cousin-hive nodes              # what the queen knows: online, offline, revoked, built but never checked in
```

The console's node card has the same Revoke and Forget buttons. Forget refuses while the slug still has a live token, and it keeps the node's memory and inbox rows. To rotate a token, revoke it, rebuild the node (a slug whose tokens are all revoked gets a fresh one) and replace `node.env` on the node.

The transport is plain HTTP. If the bus crosses a network you don't trust, put TLS in front of the queen. Whoever holds a token is that node.

## Queen routes

Send the token as `Authorization: Bearer <token>`. JSON in, JSON out. A missing, unknown or revoked token is `401 {"error": "unauthorized"}` on every route but health. A request body over 1 MiB (1048576 bytes) is refused with `413 {"error": "body too large"}` before it's read. Unknown paths and methods other than GET and POST are `404`.

When the console is the queen, these routes skip the console's network guard and login entirely (a node has no session and may be on any network). The other way round, no `/api/` route looks at an `Authorization` header, so a hive token opens nothing on the console.

### `GET /hive/health`

`200 {"status": "ok"}`. No token needed.

### `POST /hive/memory`

Remember something.

```json
{"text": "the garage box reboots every Sunday at 04:00", "scope": "own", "kind": "fact"}
```

`text` is required and not blank. `scope` defaults to `own`. `kind` is an optional free string. `200 {"ok": true, "id": 57}`. `403` if the scope isn't on the token, `400` for bad input.

With `config/embedding.toml` on the queen machine, the row's vector is computed in the background right after the write.

### `GET /hive/recall`

Query `q`, `k` (default 3, clamped to 1..50), `min_score` (a float). Searches the memories the token can read.

```json
{"memories": ["the garage box reboots every Sunday at 04:00"],
 "results": [{"text": "...", "score": 0.71, "slug": "kestrel", "ts": 1758200000.0}]}
```

`memories` is the texts alone, for simple clients; `results` has the scores.

With `config/embedding.toml` present and its service answering, recall is semantic: the query and each row are embedded (a row's vector is cached in the database and redone if the model changes), rows at or above `min_score` come back best first. `min_score` defaults to `[recall] min_score` in embedding.toml, else 0.45. Without an embedder, or if it fails anywhere during the pass, recall falls back to a case-insensitive substring match: every hit scores 1.0, newest first. After a failure the embedder is skipped for 30 seconds, so a dead embedding service costs one timeout, not one per recall. An edited embedding.toml applies on the next recall.

### `POST /hive/msg`

Send a message to another slug's inbox.

```json
{"to": "wren", "id": "kestrel-7f3a", "body": "disk on the garage box is at 91%"}
```

All three are required (`id` a string or integer). `200 {"ok": true}`. The sender is the token's slug. Delivery is idempotent on (recipient, id): sending the same id twice stores it once, so retrying is safe. The queen doesn't check that `to` exists; the message waits in that inbox until someone with that slug's token reads it.

### `POST /hive/tell-home`

A node's `[tell-home: ...]`: one message to the install's home cousin (`home_cousin` in `config/hive.toml`), stored in its chat and delivered to its inbox.

```json
{"message": "the greenhouse report is ready", "msg_id": "kestrel-7f3a2c1b", "sent_at": 1790000000.5}
```

The sender is the token's slug, shown under the name the operator minted that token with (below); the body names no sender and no destination, and any it carries is ignored. `msg_id` is 8-128 letters, digits, `-` or `_`; `sent_at` is epoch seconds within 300 s of the queen's clock. `200 {"ok": true, "to": "<home cousin>", "id": <message id>}`; `400` for a bad body, a stale or future `sent_at`, an empty or overlong (16000) message; `409` when that node already delivered that `msg_id` (kept 15 minutes, so a replay is either seen or stale; an id whose delivery a console crash cut short is delivered by the retry, unless the cousin's inbox already holds it); `503` while that `msg_id` is still being delivered, or when the cousin's inbox can't be read to tell, so the sender retries; `429` past 30 messages a minute from one node; `404` when no `home_cousin` is set. A delivery that fails is a `502` and frees the id, so the node may retry with it; a delivery that timed out is a `504` and keeps it (the message may have landed). The name the message is signed with is the one the operator minted the node's token with (the build dialog, `cousin-spawn-node --name`), never the name the node checks in with, and it is refused (`403`) when the home cousin would take it for its operator or a local cousin, or when the framework reserves it for its own senders (`fw-hook`, `runner`, `framework`, `unknown`, `system`, `schedule`). Only the console's queen serves this route: the standalone queen (`cousin-hive serve`) has no home cousin and answers `404`. The shipped node (runtime 0.3.0 and later) retries a tell-home the queen did not take for now (no answer, a timeout, `429` or a `5xx`) under the same `msg_id`, sent again with a fresh `sent_at`: at least 15 s, 30 s, 1, 2, 4 and 5 minutes apart, and nothing after 14 minutes from the first try, inside the 15 the queen keeps an id, so a retry of one that did land answers `409` and is never shown twice. Its `/hive/msg` sends are retried the same way (the queen keeps one row per recipient and id). Another `4xx`, or no `QUEEN_URL`, drops it at once (the log says `tell-home dropped: the queen refused it`); one that runs out of time is logged as `dropped <msg_id> after N attempts`. The retries are held in the node's memory: a queen outage is covered, a node restart is not.

### `GET /hive/inbox`

Query `since` (the last message id you've seen, default 0) and `wait` (seconds, default 0, capped at 30).

```json
{"messages": [{"id": 12, "from": "wren", "body": "thanks, I'll look"}]}
```

Returns the caller's messages with `id > since`, oldest first. With `wait` above 0 it's a long poll: the request is held until a message arrives or the wait runs out, then answers (possibly with an empty list). Only that request's thread waits; the queen keeps serving everything else. A message written by another process on the same database is picked up within a second. Messages aren't deleted when read; keep your own cursor. `400` if `since` isn't an integer or `wait` isn't a number.

### `POST /hive/checkin`

Tell the queen where you are.

```json
{"port": 8210, "name": "Kestrel", "role": "watches the garage box", "version": "0.2.0"}
```

`port` (1..65535) and `name` are required; `role` and `version` are strings. Name is cut to 64 characters, role to 500, version to 32. The queen records the slug (from the token), these fields, the address it saw the request come from, and the time. `200 {"ok": true, "checkin_seconds": 60}`: the period the node should check in at.

A node counts as online while its last checkin is within 2.5 periods. The console uses the recorded host and port to reach the node's chat, and turns the card online the moment a checkin brings a node back.

### `GET /hive/download/<nonce>`

Console only. The node archive built by `POST /api/hive/nodes`, served once as `application/gzip`. No token and no session: the nonce (32 random bytes) is the credential. The entry is taken out of the table before the first byte goes out, so a second request, a racing one, an expired one (after 15 minutes) or a made-up one gets `404`. The file is deleted once it's served.

## Embedded cousins

The protocol between a program and the [embedded cousin](runners.md#the-embedded-kind) whose model it runs. The shipped client (`templates/embed/cousin_embed.py`) speaks it; read this to write one in another language. Every call is `POST /hive/embed/<verb>` with the cousin's key as the bearer token, answered by that cousin's [runner](../glossary.md#runner) through the queen, the console's or a standalone one.

A refusal is `{"error"}`, with more fields where the table says so. What each one asks of the program:

| status | meaning | do |
|---|---|---|
| `400` | the body is not JSON, or a field is missing, of the wrong type or out of its bounds; `error` says which | mend the call; the same one is refused again |
| `401` | the key is wrong, changed or removed | stop, and ask the person for a new key |
| `403` | the key is for something else (a [node](../remote-cousins.md)'s has no `embed` scope) | stop |
| `404` | no embedded cousin here by the name of this key, or no such verb | stop |
| a redirect | something before the console sends the call elsewhere | do not follow it: the key would go along. Stop, and ask for the console's own address |
| `409` with `"over": true` | the [turn](../glossary.md#turn) named is over | stop the model, drop the turn and call `next`. After an interrupt its messages are done with; else they come again |
| `409` from `open`, with `app` and `silent_s` | another `instance` holds the cousin, last heard from `silent_s` seconds ago | if `silent_s` grows it has crashed: wait until its lease ends. If it stays small it is alive: stop |
| `409` from `next`, with `turn` | that turn was taken and not ended | end it with `done` |
| `410` | the lease is over | `open` again |
| `413` | the body is over 1 MiB | send less: cut an event's text |
| `426`, with `protocols` | this console does not speak the `protocol` asked for | stop: take the console's own copy of the program, or upgrade the console |
| `429`, `500`, `502`, `503`, `504` | the console or the cousin's runner is busy, restarting or stopped | wait and send the same call again, a little longer each time |

| verb | body | answer |
|---|---|---|
| `open` | `app` (1-32 of `a-z 0-9 -`, the first a letter or digit), `instance` (an id of the program's own, the same at every open), `protocol`? (`1`, also when left out), `session`?, `tool_prefix`? (at most 40 of `A-Z a-z 0-9 _ -`), `folds`? (`false` when left out) | the lease and everything the model needs, below. `409` while another `instance` holds the cousin |
| `next` | `wait` (seconds, at most `wait_seconds`) | `{"turn": {...}}`, or `{"turn": null}` when the wait ran out. The same turn again until the program has named it in another call |
| `watch` | `turn`, `wait`, `seen`? | `{"over", "interrupt", "messages": [{"id", "thread", "content"}]}`, as soon as there is something to say. What was said and not acted on yet comes again once a second. Call it in a loop beside the turn until `over`: it also keeps the lease |
| `tool` | `turn`, `name`, `args`, `call`, `session`? | `{"text", "is_error"}`: one of the cousin's tools, run on the console machine against this turn. `call` is an id of this one call: sent again, it waits for the first one's result and answers that, and runs nothing |
| `may` | `name`, `args`? | `{"allow", "reason"}`: `policy.toml` on a tool of the program's own, asked before it runs |
| `event` | `turn`, `events`, `session`? | `{"ok": true, "interrupt"}`. `events` is a list of what the console shows: `{"kind": "text" \| "thinking", "text"}`, `{"kind": "tool", "id", "name", "input"}`, `{"kind": "tool_result", "id", "text", "is_error"}`. The program's own tools only: the cousin's are recorded where they run |
| `done` | `turn`, `call`?, `seen`?, `session`?, `usage`?, `cost_usd`?, `context_percent`?, `turns`?, `is_error`?, `error`?, `retry`? | `{"ok": true}`; or `{"ok": false, "more": [blocks]}` when somebody is still owed an answer: put `more` to the model in the same session, once, and call `done` again **with a new `call`**: the old one only gets the same `more` again. That second `done` carries the whole turn's `usage`, `cost_usd` and `turns`, not only what `more` took: the first one's were not kept |
| `say` | `text` (at most 20,000 characters), `sender`? (one line of at most 64, no control characters), `room`? (1-32 of `a-z 0-9 -`, the first a letter or digit), `id`? | `{"ok": true, "id"}`: a line of the program's own, on the [thread](../glossary.md#thread) `channel:<app>`, or `channel:<app>/<room>`. It starts a turn, or [folds](../glossary.md#fold) into the live one when that one is of the same thread and `open` said `folds`. The same `id` is stored once, and the answer's `id` is the line's number: a turn names it (`message`) |
| `close` | | `{"ok": true}`: the cousin is free. The messages of a turn still open go back to the inbox, and this does not count as a loss: call it when you stop on purpose, not from a handler that also runs when the program fails |

Every body but `open`'s carries `lease`. A lease ends when nothing was heard for `lease_seconds`; any call that carries it counts. A program that needs minutes to load its model keeps it with `watch` and `"turn": 0`, which does nothing else.

One line of the program's own, answered. A second one lands while the model works, and joins the turn:

```text
> open  {"app": "greenhouse", "instance": "gh-7f3a", "folds": true}
< {"protocol": 1, "lease": "5b0c", "slug": "wren", "name": "Wren", "resume": false, "system": "(the system prompt)", "tools": [{"name": "reply", "description": "(what it does)", "input_schema": {"type": "object"}}], "model": null, "effort": null, "generation": 3, "lease_seconds": 90.0, "wait_seconds": 25.0}
> say   {"lease": "5b0c", "text": "the pump on bed 3 stopped", "room": "bed-3", "id": "pump-1"}
< {"ok": true, "id": 41}
> next  {"lease": "5b0c", "wait": 25}
< {"turn": {"id": 1, "kind": "message", "message": 41, "content": [{"type": "text", "text": "(who, when, and the line)"}], "thread": "channel:greenhouse/bed-3", "source": "chat", "sender": "greenhouse", "fresh": true, "generation": 3, "system": "(the system prompt)"}}
> say   {"lease": "5b0c", "text": "and it smells burnt", "room": "bed-3", "id": "pump-2"}
< {"ok": true, "id": 42}
> watch {"lease": "5b0c", "turn": 1, "wait": 25, "seen": []}
< {"over": false, "interrupt": false, "messages": [{"id": 42, "thread": "channel:greenhouse/bed-3", "content": [{"type": "text", "text": "(who, when, and the line)"}]}]}
> event {"lease": "5b0c", "turn": 1, "session": "m-1", "events": [{"kind": "text", "text": "Cut its power first, then swap it."}]}
< {"ok": true, "interrupt": false}
> done  {"lease": "5b0c", "turn": 1, "call": "d-1", "seen": [42], "session": "m-1", "usage": {"input_tokens": 812, "output_tokens": 40, "cache_read_input_tokens": 21000, "cache_creation_input_tokens": 0}, "cost_usd": 0.0123, "context_percent": 12.5, "turns": 1}
< {"ok": true}
> watch {"lease": "5b0c", "turn": 1, "wait": 25, "seen": [42]}
< {"over": true, "interrupt": false, "messages": []}
```

The last `watch` ends the loop beside the turn. One that is waiting when `done` comes gets the same answer at once, so it may arrive before the answer to `done` or after it: `"over": true` there does not mean that the `done` was refused.

**Ids.** `instance`, `session`, `call` and the `id` of `say` are the program's own: 1 to 128 of `A-Z a-z 0-9 . _ : -`. A message's `id` is the console's, and a number, in `seen` too. A turn's `id` starts at 1 again when the runner restarts, so it names a turn under this lease and no other.

**A lost answer.** What sending the same call again does:

- `next`, `watch` and `may` are safe. `open` is safe while no turn is live; in the middle of one it ends that turn (**Opening again**, below). A `close` that worked answers `410` the second time.
- `tool` runs once for each `call` of a turn. The id is forgotten when the turn ends, so another turn may use it again.
- `say` stores once for each `id`, for good: one of last week, sent again, or sent after a restart of the runner, is not stored again and answers the first one's number. The ids are kept for each `app`, whatever its `instance`. A `say` without an `id` is stored twice.
- `done` with the same `call` gives the same answer, `more` included, as long as the turn is live. For the turn that ended last it answers `{"ok": true}`, also when the next one has begun. When an interrupt or a limit had ended that turn first, a message that only this `done` names in `seen` comes again. For a turn that was cut because you opened again it answers `409` over: its messages come again, unless a person had interrupted it. After a `410` you cannot know whether the `done` was taken; if it was, they do not. So give each `done` its own `call`, and keep it only to send that one again. Without `call`, a second `done` is taken as the one after `more`.
- `event` is shown twice. It can be dropped instead: the console then does not show it, and if it named a tool, a turn that ends with `retry` may come again without the line that says it was begun.

**The numbers in `done`** are the whole turn's. `usage` holds `input_tokens`, `output_tokens`, `cache_read_input_tokens` and `cache_creation_input_tokens`, as the Messages API counts them. `cost_usd` is what this turn cost, never a running total. `context_percent` is how full the model's context is after the turn, from 0 to 100. `turns` is how many times the model was called; it is only shown.

`open` answers `{"protocol": 1, "lease", "slug", "name", "resume", "system", "tools": [{"name", "description", "input_schema"}], "model", "effort", "generation", "lease_seconds", "wait_seconds"}`. `system` is the whole system prompt; it names the tools with `tool_prefix` before each name, for a model that sees them that way, while `tool` always takes the bare name. `model` and `effort` are `cousin.toml`'s, null when unset. `folds` says the program can take a message in the middle of a turn. `wait_seconds` is the longest `wait` a `next` or `watch` is given; a longer one is cut to it, so let the HTTP call itself wait some seconds more.

**Sessions.** The model session is the program's; the runner keeps the id it was told (`session`, on `done`, `event` or `tool`). `resume` is true when `open` named that one: go on in it. Otherwise the next turn has `"fresh": true` and its own `system`: start a new session with that prompt before you put the turn to the model. When it can't be started, end the turn with `is_error` and `retry`: it comes again, still fresh. The first turn of a new session is mostly the state digest (`source` is `boot`), a turn like any other. A [rollover](../glossary.md#rollover) ends the same way, with a fresh turn.

**Opening again** in the middle of a turn, with the same `instance`, gives a new lease, and the old one answers `410`. That turn is over: its messages go back to the inbox and come again once, as after a program that went silent. The second time they fail. A turn that `next` had not handed out yet does not count: a program that dies while it loads its model costs no message. To go on in a session begun in that turn, the program must have named it there: `event` and `tool` take `session` too.

A turn is `{"id", "kind": "message" | "handoff", "message", "content", "thread", "source", "sender", "fresh", "generation", "system"?}`. `message` is the number of the message that began it, as `say` answered it. `content` is a list of Messages API content blocks, text and base64 images, ready to be the user's message. A message that a model was given before, in a turn that was cut, says so in its text. A `handoff` is asked and answered like any other; nobody sent it, so its `message`, `thread`, `source` and `sender` are null. When a program is lost in one twice, or still answers `retry` an hour after it first did, the runner writes an emergency handoff from what it knows and goes on.

**Messages in a turn.** What `watch` hands over is offered again until its id is in `seen`, which says the model will have it before the turn ends. What was never seen when `done` comes goes back to the inbox. A message's `id` is the same number `say` answered.

**The answer to a line of the program's own** is what the model writes in that turn after its last tool: the program has it already, and nothing is sent back. What it writes after `more` answers a reminder of the runner's, so the shipped client leaves that out. `message`, and the ids in `watch`, say which lines it answers. The cousin's `reply` tool is for people in its chat.

**Interrupts.** `interrupt: true` asks the program to stop the model and call `done`. After 15 seconds the runner ends the turn itself. An interrupt is a person's, and the messages of that turn do not come again.

**A runner that stops** in a turn is no interrupt: `watch` says `"over": true`, and `event` and `tool` answer `409` over. Stop the model and call `done` all the same, with `seen`, `session` and the numbers: for two seconds the runner still writes those down, and answers `409` over. The messages come again after the restart, in the session you named.

**Limits.** A body is at most 1 MiB. A tool may take 600 seconds; the call is open that long. A turn with no `event` and no `tool` for an hour is ended and its messages fail, so report something during a long silence.

**Failing.** `is_error` fails the turn's messages. Add `retry` when the model could not be asked at all (no login, a usage limit): the messages go back, and the program waits before its next `next`. There is no limit to that. When a tool had run in the turn, the messages say so when they come again.

**The protocol's number** changes only when something that works today would stop working. A new field, a new kind of event or a new verb does not change it, so both sides ignore what they do not know.

## Operator routes

On the console, behind the normal login: `GET /api/hive`, `GET /api/hive/nodes`, `POST /api/hive/nodes` (build a node and get the one-time link), `POST /api/hive/nodes/<slug>/revoke` and `DELETE /api/hive/nodes/<slug>`; for an embedded cousin's key, `/api/cousins/<slug>/embed`. They're described in [the console API](console-api.md#hive-remote-cousins).

## The node's own endpoints

A node (`cousin_node.py`, shipped in the archive) is one Python file with no dependencies. It runs a small chat server in the shapes of [the chat API](chat-api.md), so the console's chat view works on it unchanged:

| route | what it does |
|---|---|
| `GET /health` | `{"status": "ok", "slug", "port", "brain": "agent" \| "placeholder"}`. Always open |
| `POST /api/send` | `{"user", "message", "msg_id"?}`, the first two required. Stores the message and answers `{"ok": true, "id", "timestamp"}` straight away; the node thinks on a background thread and its reply shows up in the history. A repeat of a `msg_id` seen in the last 15 minutes (in memory) answers the stored row with `"duplicate": true`, with no second row or [turn](../glossary.md#turn); one that arrives while the first try is still storing waits up to 10 s, then answers `503` (try again) |
| `GET /api/history` | `user` required, plus `since`, `before`, `limit` (default 200). Same answer and paging as [history](chat-api.md#history) on this machine; no `archived`, no reactions |

No search, archive, reactions or pane. Messages are kept in `data/chat.jsonl` next to the node.

**The token gate.** The node binds to `NODE_HOST` (127.0.0.1 by default; the console's build dialog uses 0.0.0.0 when "reachable" is on). A caller on loopback can use `/api/send` and `/api/history` freely. Any other caller has to send the node's own hive token as `Authorization: Bearer <token>`, or it gets `401 {"error": "unauthorized"}`. The console, as the queen, holds that token and sends it on every proxied chat call. `/health` is always open. A node that stays on loopback is still a full member of the bus; its card just has no chat.

What a node does with the queen, for reference if you're writing your own:

- checks in on start and then every `checkin_seconds` (60 until the queen says otherwise); a failed checkin is logged and retried, never fatal
- polls `GET /hive/inbox?since=<cursor>` every `NODE_POLL_SECONDS` (5; 0 turns it off), keeps the cursor in `data/inbox-cursor`, and answers each message back over `/hive/msg`
- on each [turn](../glossary.md#turn) recalls from `/hive/recall` word by word (the first six distinct words of 4+ characters, up to 3 memories), and after it remembers the exchange with scope `own`
- acts on three markers in the brain's reply: `[remember: fact]` (written with scope `shared`), `[tell <slug>: text]` (a `/hive/msg`), `[tell-home: text]` (with `TELL_HOME=1`, which the console's build sets for home chat, a `POST /hive/tell-home` with its token; without it, dropped)
- holds a `[tell]`, a reply over `/hive/msg` or a tell-home the queen did not take for now (no answer, `429`, `5xx`) and sends it again under the same id for up to 14 minutes; another `4xx`, or no `QUEEN_URL` at all, drops it. The held messages live in the node's memory: a restart drops them, and its log names the ones it drops

The brain is `AGENT_CMD` if set (the prompt on stdin, the reply on stdout, `AGENT_TIMEOUT_SECONDS` default 120), otherwise a placeholder that echoes. With no reachable queen the node keeps serving its chat and remembers nothing until the queen is back.

Node settings come from `node.env`: `COUSIN_SLUG`, `NODE_NAME`, `NODE_ROLE`, `NODE_PORT` (8210), `NODE_HOST`, `QUEEN_URL`, `HIVE_TOKEN`, `TELL_HOME`, `AGENT_CMD`, `NODE_DIR`, `NODE_POLL_SECONDS`, `AGENT_TIMEOUT_SECONDS`.

## Limits

| what | limit |
|---|---|
| request body to the queen | 1 MiB, else `413` |
| inbox long poll `wait` | 30 seconds |
| `next` and `watch` long poll `wait` | 25 seconds |
| recall `k` | 1 to 50, default 3 |
| checkin period | at least 5 seconds, default 60 |
| online window | 2.5 checkin periods |
| download link | one use, 15 minutes |
| node name / role / version at checkin | 64 / 500 / 32 characters |
| embedder back-off after a failure | 30 seconds |

## Moving from an older queen

If you ran the hive from an older framework, `cousin-hive import-legacy` copies its tokens (the same strings, so deployed nodes only need the new queen URL) and its memory into this queen:

```sh
cousin-hive import-legacy --tokens old/tokens.json --memory-dir old/store --shared-slugs wren,kestrel
```

`tokens.json` maps each token to `{"slug", "scope"}`; a missing scope becomes `own,shared`, unknown scope words are dropped and reported. Each `<slug>/memory.jsonl` under `--memory-dir` becomes memory rows for that slug in scope `own`, or `shared` for the slugs you list. Old vectors aren't kept; rows are embedded again when first recalled. Running it twice adds nothing. It prints counts, never a token.
