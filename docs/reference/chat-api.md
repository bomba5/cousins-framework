# Chat API

The calls that read and write a [cousin](../glossary.md#cousin)'s chat history, for when you're writing a client, a bridge or a script. For how chat works day to day, read [the chat guide](../chat.md).

## Where it runs

No cousin on this machine runs a chat server or has a port. The console, `cousin-chat`, `cousin-reply` and the Telegram bridge make these calls in-process, through `cousin_lib/server/chat_api.py` (`history`, `search`, `send`, `reply`, `archive`, `react`), over the cousin's own `data/chat.db`. Each takes the body or query described below and gives back the JSON described below, or the `400` text (and a send the [inbox](../glossary.md#inbox) did not take raises `NotDelivered`, below). A script on this machine goes through `cousin-chat` or the console's chat routes ([the console API](console-api.md)), which answer with these calls.

A local cousin with no `[agent] runner` has nothing to deliver to: 2.0.0 has no legacy tmux [lane](../glossary.md#lane). It is refused by name, and `cousin-chat send` to it exits 1.

Over HTTP, this is the API a hive node's own chat server answers (`cousin_node.py`, in the node's archive), and the one the console proxies to for a remote node. A node answers only `GET /health`, `POST /api/send` and `GET /api/history`. Search, reactions, archive and replies have no route on a node; they are in-process calls here. The rest of the node is in [the hive API](hive-api.md#the-nodes-own-endpoints).

## Who can call it

A node's chat server binds to `NODE_HOST` (`127.0.0.1` by default). A caller on loopback can use `/api/send` and `/api/history` freely. Any other caller has to send the node's own hive token as `Authorization: Bearer <token>`, or it gets `401 {"error": "unauthorized"}`. The console, as the queen, holds that token and sends it on every proxied call. `/health` is open.

On this machine there is no port to call. The in-process calls trust their caller: `user` on a send is whatever the caller says it is. The console's chat routes sit behind its login and its network guard.

## Conventions

- A node answers JSON with `Cache-Control: no-store` and `Access-Control-Allow-Origin: *`.
- A body that isn't a JSON object is `400 {"error": "malformed JSON body"}` or `400 {"error": "JSON body must be an object"}`. Other client errors are `400 {"error": "..."}` too, on a node and in-process alike.
- On a node, any other path is `404 {"error": "not found"}`.

## The message row

On this machine messages live in `<home>/data/chat.db` (SQLite, WAL). Every call that returns messages returns rows like this:

```json
{"id": 412, "chat_user": "ana", "user": "ana", "message": "morning",
 "timestamp": "2026-09-18T07:02:11.402113+00:00", "type": "user",
 "archived": 0, "reply_to": null, "reply_to_user": null,
 "attachment_kind": null, "attachment_path": null,
 "reactions": [{"user": "ana", "emoji": "+1", "tap_count": 2}]}
```

| field | meaning |
|---|---|
| `id` | increasing integer, the paging cursor |
| `chat_user` | the [thread](../glossary.md#thread) key: the other party's name, lowercased, spaces turned into `_`. `Ana Lima` and `ana lima` are one thread |
| `user` | who wrote it (display name) |
| `type` | `user` for inbound messages, the cousin's slug for its own replies |
| `timestamp` | UTC ISO 8601 |
| `archived` | 0 or 1 |
| `reply_to` | whatever JSON the client sent as `reply_to`, stored as a string, untouched |
| `reply_to_user` | on a reply, who it was addressed to |
| `attachment_kind`, `attachment_path` | on a reply with media: `image`, `voice` or `video`, and the absolute path of the file |
| `reactions` | added by history; search rows don't carry it |

A thread is everything between the cousin and one other party, in both directions: your messages are stored under your name, the cousin's replies to you under `reply_to_user`, which is also you.

A node keeps its messages in `data/chat.jsonl` beside it, in the same shape. There, `reply_to` and the attachment fields are always null, `reactions` is always empty and nothing is ever archived.

## `GET /health`

A node only. `200 {"status": "ok", "slug": "kestrel", "port": 8210, "brain": "placeholder"}`; `brain` is `agent` when the node has an `AGENT_CMD`. The node's `install.sh` waits on it.

## Send

An inbound message for the cousin: the in-process `send`, or `POST /api/send` on a node.

```sh
# on the node itself
curl -s 127.0.0.1:8210/api/send -H 'Content-Type: application/json' \
  -d '{"user": "ana", "message": "can you check the backups?"}'
```

Body: `user` (required), and at least one of a non-empty `message`, pictures and a voice message, plus optional `reply_to` (any JSON). When it is an object whose `id` is a message of the same chat, the cousin reads that message with this one: a line under the header quotes it, its first 600 characters. The words are the stored ones, never the client's. The operator may also reply to a peer cousin's message; nobody gets another person's message quoted.

- Pictures: `image`, one `data:image/<type>;base64,...` URI, or `images`, a list of 1 to 10 of them. Both at once is `400`, and so is an `images` that is not a list of 1 to 10 strings, or a non-string `image`. A message of pictures with no caption is stored with an empty `message`; without a caption (and without a voice message), a picture that does not decode is `400` before anything is stored (with one, it is stored and delivered with a decode-failed marker, as before).
- A voice message: `audio`, one `data:audio/<type>;base64,...` URI, where the type is `webm`, `ogg`, `mp4` (or `m4a`), `mpeg` (or `mp3`) or `wav`, parameters such as `;codecs=opus` allowed. Another type, or one that does not decode, is `400`; over 15 MB decoded it is too large (`TooLarge`, a `413` from the console) before anything is stored.

A message with pictures or a voice message is never checked as a login code. A node reads `user`, a non-empty `message` (required there) and an optional `msg_id` (below); it takes no pictures and no voice message. The answer is `200 {"ok": true, "id": 413, "timestamp": "..."}` once the row is stored and the cousin's inbox took it. It doesn't wait for the cousin to read it.

On this machine, before any of that, every send checks whether the message is a login
code a running `cousin-account login|token --via <this cousin>` is waiting
on. When it is, the send answers `200 {"ok": true, "id", "timestamp",
"diverted": true}` and delivers nothing: no chat hook ever sees it. The row
stored in `chat.db` is a redaction line
(`[login code received for account <name>]`, or, for a second or late code,
`[a late login code for account <name> was discarded: ...]`), never the code
itself.

What happens on an ordinary (non-diverted) send on this machine, in order:

1. If there's a voice message, it is transcribed through the `[transcribe]` provider ([media](../media.md#transcription)), inside the send and before anything is stored, in the languages the logged-in user set for themselves, if any ([each speaker's languages](../media.md#each-speakers-languages)). The message becomes the typed text, if any, on its own line, then `[voice message] <transcript>`. With no provider configured, a provider that fails or a transcript that is empty, that line is `[voice message, not transcribed: <reason>]`, and the message goes through all the same.
2. The row is stored (`type: "user"`, thread = `user`), with that message: the history shows the transcript under the player.
3. Each picture is decoded to `<home>/chat/inbound/<id>.<ext>` for the first and `<id>.<n>.<ext>` for picture `n` from 2 (png, jpg, jpeg, gif or webp; any other type is saved as `.bin`). A bad picture doesn't fail the send; the cousin is handed `[image attached, decode failed]` in place of its path. The voice message is saved as `<id>.voice.<ext>` (`webm`, `ogg`, `m4a`, `mp3` or `wav`).
4. The message is delivered: a `chat` item on the sender's thread goes into the cousin's [inbox](../glossary.md#inbox), with every saved file's path as an attachment, the pictures in their order and then the voice file. The [runner](../glossary.md#runner) shows each picture to the model as an image; the voice file is named. The send doesn't wait for it. Nothing is appended to the message; recall is the runner's own prompt hook.
5. Chat hooks from `<home>/chat-hooks.json` run (see below), over the message as stored.

The row is stored marked pending, and the put in step 4 runs under a key (a random `chat:<hex>` kept on the row, a Telegram message's `tg:<chat_id>:<message_id>`, or an external peer's or a hive node's `peer:<identity>:<msg_id>`) that the inbox keeps one row for; the mark goes once the put returned. A process killed between storing the row and that mark leaves it pending, and the [loops daemon](loops.md#the-tick) puts every row still pending after two minutes again (past the inbox's 30-second wait on a busy store), under the same key: the cousin gets the message once, whether or not the first put landed, with all its files in the same order. Step 5 doesn't run for a message recovered that way. A row the inbox still doesn't take stays pending and is tried again every tick, and the `chat-redelivery` health line fails, naming it, until it lands. A peer's retry of a message whose row is already stored, or Telegram handing the bridge an update again because it died before saving its offset, delivers that row instead of storing a second one (a voice message in it is not transcribed again).

If the inbox didn't take the message in step 4 (its write failed; or, in a race, the cousin lost its runner kind after the caller checked), the cousin would never see it, so nothing is kept: the row and every file saved for it are removed again, step 5 doesn't run, and the in-process call raises `NotDelivered`. The console's `POST /api/chat/send` and `POST /api/cousins/<slug>/peer` answer `503 {"ok": false, "error": "<slug>: not delivered: ...; nothing was kept, send it again", "stored": false}`. `cousin-chat send` prints `cousin-chat: <that line>` on stderr and exits 1, the runner's `send` tool fails with it, the Telegram bridge answers the sender "Not delivered: ...", and an external peer's `POST /peer/send` answers `502` with the id freed for its retry. Since nothing was kept, a send again leaves one row, not two.

A send may carry a `msg_id` (8-128 letters, digits, `-` or `_`). A node (runtime 0.3.0 and later, `NODE_VERSION` in its checkin) keeps the row a `msg_id` stored for 15 minutes, in its memory (a node restart forgets it), and a second send with the same one answers that row, `200 {"ok": true, "id", "timestamp", "duplicate": true}`, with no second row and no second [turn](../glossary.md#turn); two tries arriving at once store once (one arriving while the first is still storing waits up to 10 s, then answers `503`, so the console tries again). The console puts one in every send it proxies to a remote node, and tries a send again after 1 s and 2 s when the node did not answer or answered a `5xx`. A `503` on the third try may still have landed: the first try can have stored the message while the later ones waited, so look in the history before sending it again. On a node with an older runtime, which ignores `msg_id`, a slow send that did land and is tried again is stored and answered twice: update the runtime on each node ([remote cousins](../remote-cousins.md)). A bad `msg_id` is `400`.

On a node the row is stored and the answer goes back at once. The node's brain runs the [turn](../glossary.md#turn) on a background thread, and its reply shows up in the history. A node has no login codes and no chat hooks.

## Reply

The cousin's own outbound message. `cousin-reply`, the media `chat` commands and the runner's `reply` tool store it in-process (`chat_api.reply`). No route takes it: a node stores its brain's replies itself.

```sh
echo "backups are fine" | cousin-reply --user ana
```

Body:

```json
{"message": "here's the chart", "reply_to_user": "ana", "reply_to": {...},
 "attachment": {"kind": "image", "path": "/srv/cousins/wren/chat/images/chart.png"}}
```

`reply_to_user` is required; there is no default recipient. You need a non-empty `message` or an `attachment` with both `kind` and `path` (a caption-less picture is fine). The row is stored under the recipient's thread with `user` = the cousin's display name and `type` = the slug. It is never delivered back to the cousin. The answer is `{"ok": true, "id", "timestamp"}`.

The attachment path is stored as given; nothing checks the file. The console only serves attachments that sit directly in `chat/images/`, `chat/audio/` or `chat/video/` of the home. Generated media uses this field. `cousin-reply --image` works differently: it stores the reply, then copies the picture to `chat/inbound/<reply id>.<ext>`, which the console also shows on that message. `cousin-reply` defaults `reply_to_user` to `[operator] name` and sends `--reply-to N` as `{"id": N}`.

## History

One thread, oldest first: the in-process `history`, or `GET /api/history` on a node.

| param | meaning |
|---|---|
| `user` | required, the other party's name |
| `limit` | default 200 |
| `before` | page backward: the newest `limit` rows with `id < before` |
| `since` | poll forward: the oldest `limit` rows with `id > since` |
| `archived` | `0` (default, live rows), `1` (archived only), `all`. Not on a node |
| `changed` | poll for changes: the thread's rows changed after this `rev` (below). Not on a node |

With neither `before` nor `since` you get the newest `limit` rows. If you pass both, `since` wins. Non-integer numbers are `400`.

Answer: `{"messages": [...], "total": n, "has_more": bool, "rev": n}`. `total` counts the whole thread (with the archive filter). `has_more` is counted, not guessed: whether there are more rows in the direction you're paging. To scroll back, pass the smallest `id` you have as `before`; to poll for new ones, pass the largest as `since`.

### Changes

`since` only sees new rows; a reaction, an archive mark or a deletion on an older row passes it by. `chat.db` keeps a change log for that: one counter (`rev` in every history answer, read before the rows), set on a row by triggers on each change a reader sees (a new row, an edit, an archive mark, a reaction added, bumped or removed; a delivery mark is not one), and a tombstone per deleted row. Triggers keep it, so a writer that is not the chat store counts too. A row older than the log has no `rev` until its next change.

`changed=<rev>` wins over `before` and `since` and answers `{"messages", "gone", "rev", "total", "has_more": false}`: the thread's rows changed after that `rev`, oldest first, whatever their archive mark (a reader drops the ones that left its view), and `gone`, the ids deleted since. `limit` (default 500 here) caps it: more changed rows than that answers `"reset": true` with no rows, and the reader reads the thread again. Keep the answer's `rev` for the next poll; a change racing the read comes again rather than being missed. A node answers no `rev`, so a reader keeps polling it with `since` or the window.

## Search

In-process only. `q` (required) is matched as a substring against the message text and the `reply_to` JSON. `user` narrows to one thread; without it all threads are searched. `archived` works as in history. Answer: `{"messages": [...]}`, newest first, at most 50.

## Reactions

In-process only (`react`).

```json
{"message_id": 412, "user": "ana", "emoji": "+1", "action": "tap"}
```

All four are required. `message_id` must be an integer, `action` `tap` or `remove`. A tap on a reaction you've already made bumps its `tap_count` rather than taking it away (tapping three times means "really"); only `remove` deletes. Answer:

```json
{"message_id": 412, "op": "added" | "bumped" | "removed",
 "reactions": [{"user": "ana", "emoji": "+1", "tap_count": 1}]}
```

An add or a bump also tells the cousin: a `reaction` item with this line goes into its inbox, on its `system` thread:

```
[fw-reaction] msg-id=412 emoji=+1 user=ana tap_count=2 op=bumped
```

## Archive

In-process only. `{"user": "ana", "keep": 20}`. Archives every live row of that thread except the newest `keep` (default 0, must be a non-negative integer). Answer `{"ok": true, "archived": n}` with the number of rows that actually changed. Archived rows are still there; ask for them with `archived=1` or `all`.

## What the cousin sees

A delivered message is a row in the cousin's inbox (`data/inbox.db`). The runner claims it and writes it into a turn under a one-line header with the thread, the kind of item and the sender, `[operator:ana] chat from ana at 2026-09-18 07:02 UTC`. Messages from another cousin arrive the same way, on a `peer:<slug>` thread. That's how a cousin tells you from a peer: your name is `[operator] name`. An inbound image is handed on as its path; what each runner kind does with it is in [the runners reference](runners.md).

## Chat hooks

`<home>/chat-hooks.json` lets a cousin react to a kind of message without having to notice it every time:

```json
[
  {"pattern": "(?i)\\bprice\\s+check\\b", "user": "ana",
   "handler": "shell:scripts/quote-prices.sh", "desc": "quote the tariff"},
  {"pattern": "(?i)\\bdebug\\s+health\\b", "user": "*",
   "handler": "inject:[fw-hook] consider running the health check"}
]
```

`pattern` is a Python regex searched in the message. `user` is compared case-insensitively; `*` or leaving it out matches anyone. `desc` is ignored. Every matching entry fires, in file order, after the message is stored and delivered.

- `shell:<path>` runs the script detached, working directory the home, with `COUSIN_HOOK_USER`, `COUSIN_HOOK_MESSAGE`, `COUSIN_HOOK_PATTERN`, `COUSIN_SLUG` and `COUSIN_HOME` set; the server's auth variables and every credential-shaped variable (`*SECRET*`, `*_KEY`, `*_TOKEN`, `*_PASSWORD`) are removed. Output goes to `<home>/data/chat-hooks.log`. A relative path is taken from the home. The script has to be inside the home or the framework root, otherwise it's refused with a line on stderr.
- `inject:<text>` delivers the text to the cousin as its own item, from `fw-hook` on its `system` thread, right after the message.

A missing or broken file, a bad regex or a failing script never affects the send. Hook lines aren't stored in the history.

## Files a send writes

| path | what |
|---|---|
| `data/chat.db` | the history and reactions |
| `data/inbox.db` | the delivered item, for the runner |
| `data/chat-hooks.log` | output of shell hooks |
| `chat/inbound/<id>.<ext>` | inbound images. Nothing cleans this up |
