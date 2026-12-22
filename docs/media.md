# Media generation

*Optional: nothing on this page is needed to run a cousin.*

[Cousins](glossary.md#cousin) can generate images, voice clips and short videos through a
service you point them at. It's off until you configure it, and the
framework doesn't ship or pick a provider. This page covers the config,
the three commands, speech to text for Telegram voice notes and chat
voice messages, and exactly what goes over the network.

## Off by default

With no `config/media.toml`, `cousin-image`, `cousin-voice` and
`cousin-video` refuse and say which file to write:

```
cousin-image gen "a violet sunrise over a ridge"
#   -> cousin-image: no image provider configured; declare [image] in config/media.toml before generating image
```

Nothing is sent anywhere in that state. There's no free fallback
either: a request goes to the provider you configured, or it fails with
that provider's URL in the error. It never goes somewhere you didn't
choose.

## Configure a provider

Create `config/media.toml` under the framework root (`config/` is
gitignored). One section per kind; configure only the kinds you want:

```toml
[image]
url = "https://media.example.invalid/v1/images/generations"
model = "some-image-model"
key_file = "config/media-image.key"
timeout_s = 120

[voice]
url = "http://192.0.2.10:8000/v1/audio/speech"
model = "some-voice-model"

[video]
url = "https://media.example.invalid/v1/videos/generations"
model = "some-video-model"
key_file = "config/media-video.key"
timeout_s = 600
```

- `url`: required. Without it the kind counts as not configured.
- `model`: passed through to the provider as is.
- `key_file`: optional, relative to the framework root. Its contents
  are sent as `Authorization: Bearer <key>`. Keep it `chmod 600`.
- `timeout_s`: seconds to wait for one generation, default 120. Video
  usually needs more.

There's no example file for this one yet; copy the block above.

### Named providers

A kind's own section is its default provider. Image, voice and video can
also declare named alternatives, which a cousin picks per call with
`--provider <name>`:

```toml
[image]
url = "http://192.0.2.20:8480/v1/images/generations"
model = "some-local-image-model"
key_file = ".secrets/media-keys/local/{cousin}.key"
timeout_s = 900

[image.providers.hosted]
url = "https://media.example.invalid/v1/images/generations"
model = "some-hosted-model"
key_file = "config/media-keys/hosted.key"
```

```
cousin-image gen "a violet sunrise"                      # the [image] provider
cousin-image gen --provider hosted "a violet sunrise"    # [image.providers.hosted]
```

A named provider takes the same keys as the section. A name is
lowercase letters, digits, `-` and `_`. A name that isn't declared is
refused (exit 2) and nothing is sent: it never falls back to the
default. A kind can have named providers and no default; then every
call has to name one. `transcribe` takes no named providers.

### A key per cousin

When the provider keeps one key per caller (so its own records show
which cousin asked), `key_file` may hold `{cousin}`: each call reads
the file with the calling cousin's slug in that place. A cousin whose
file is missing sends no key at all, never another cousin's. The
console shows how many cousins have their key and which don't; it
doesn't write these files, since each key comes from whoever runs the
provider.

### What the provider has to do

The framework POSTs JSON to `url`:

```json
{"model": "some-image-model", "prompt": "a violet sunrise over a ridge"}
```

and saves the answer as the file. The provider answers in one of two
ways:

- **The bytes themselves** (any content type but JSON): saved as they
  come.
- **OpenAI-style JSON** (`Content-Type: application/json`), as the
  OpenAI images API answers: `{"data": [{"b64_json": "..."}]}` is
  decoded, and `{"data": [{"url": "..."}]}` is fetched (a relative url
  against the provider's own address). The key goes along on that fetch
  only when the url is on the provider's own origin. JSON without
  `data[0].b64_json` or `data[0].url` is an error, never a file full of
  JSON.

Files are saved as `.png` for images, `.mp3` for voice and `.mp4` for
video, whatever the provider actually sent. When the provider refuses
(an HTTP error), the error names the status and the provider's own
reason from its answer.

Anything that needs more than a model and a prompt, like a voice id or a
video length, still needs a small shim in front: the commands only send
those two fields.

A local media gateway, or anything else, can sit behind `url` the
same way. The framework doesn't care what's there as long as
it answers with the file.

## Transcription

The `[transcribe]` kind is the other direction: speech to text. Two
things use it: the Telegram bridge, which relays a voice note to the
cousin as a line of text ([telegram](telegram.md#voice-notes)), and the
console's chat, whose voice messages reach the cousin as
`[voice message] <text>` with the recording attached
([chat](chat.md#in-the-console)). A per-cousin `key_file` (`{cousin}`)
sends the key of the cousin the voice message is for.

```toml
[transcribe]
url = "http://127.0.0.1:8178/inference"
model = "some-speech-model"     # optional, passed through
language = "da"                 # optional; unset lets the provider detect it
prompt = "names to expect"      # optional: words the speaker is likely to use
timeout_s = 600                 # default 300
key_file = "config/media-keys/transcribe.key"   # optional, sent as Bearer
```

The framework sends the OpenAI transcription request: a multipart POST
with `file` (the audio as Telegram serves it, usually Ogg/Opus),
`response_format=json`, and `model`, `language` and `prompt` when set.
It takes `{"text": "..."}` from the answer, or a plain-text body as the
text. OpenAI's `/v1/audio/transcriptions` and whisper.cpp's
`whisper-server` (`/inference`, started with `--convert` so it takes
Ogg) both speak it, and so can a small shim in front of any engine.

### Each speaker's languages

A provider that has to guess the language of a short message guesses
wrong at times. Each console user can set the languages they speak in
Settings, under "voice messages"
([console](console.md#settings)); it holds for their voice messages in
the console's chat, and for Telegram voice notes on the
[thread](glossary.md#thread) that carries their login name (`name` in
the bridge's `operators`). With no users file the one set is everyone's.

- None set: `language` from `config/media.toml`, or the provider guesses.
- One: sent as `language`, in place of the config's.
- Several: sent as `languages`, separated by commas (`it,en,da`), and
  `language` is left out. The provider picks one of them. This field is
  not part of the OpenAI request: a provider that does not know it
  either ignores it, and guesses among all languages, or refuses the
  request, and the chat line then says so.

Point it at something local if the speaker's voice should not leave
the house: the audio goes to `url` and nowhere else. A failure is a
line in the chat that names the provider, never a reroute.

## Using it

Each command has two subcommands: `gen` makes a file, `chat` makes a
file and posts it to someone's chat thread.

```
cousin-image gen "a violet sunrise over a ridge"
#   -> .../cousins/wren/chat/images/wren_1789740000_3fa81c2e.png

cousin-image chat "a violet sunrise" --user ana --caption "morning"
#   -> posted wren_1789740012_9b04d7aa.png to ana

cousin-voice chat "Standup in five minutes." --user ana
cousin-video gen "a slow pan across a misty ridge at dawn"
```

They need `COUSIN_HOME` (the file goes into that cousin's home) and a
framework root. Files land in the cousin home, named
`<slug>_<unix time>_<hash>.<ext>`:

- `chat/images/` for images
- `chat/audio/` for voice
- `chat/video/` for video

Nothing cleans these up; they're the cousin's to manage.

`chat` stores the file as a reply from the cousin to `--user` in the
cousin's own chat history, the same way `cousin-reply` does. The caption
is optional and goes through the outbound filter first
([configuration](configuration.md)), before anything is generated: a
blocked caption leaves no file and no job row. Posting only happens when you ask
for it with `chat`; `gen` never posts anything. The posted file is never
delivered back to the cousin: it made the file, it already knows.

Exit codes: 0 ok, 2 not configured (or bad arguments), 3 caption blocked
by the outbound filter, 4 the provider failed.

Every generation is also a `media` row in the jobs store while the
provider works: done with the file path, or failed with the error. You
can watch them in the console's Jobs view or with `cousin-job list`
([jobs and loops](jobs-and-loops.md)). A refusal because nothing is
configured doesn't make a row.

## In the console

A posted image shows inline in the chat, a voice clip as an audio
player, a video as a looping preview. Click an image or a video to open
the viewer, where the arrow keys walk through every image and video in
the thread. The media button in the chat header hides or shows every
attachment; that choice is stored in your browser only
([chat](chat.md#in-the-console)).

## What reaches the network

With media configured:

- The prompt, and the model name, go to the `url` of that kind (or of
  the named provider the call picked), with your key if you set one.
  When the answer is a url on the same provider, the file is fetched
  from there. Whatever that service does with your prompt
  is up to that service. The framework doesn't inspect or redact it, so
  only point it at something you trust with the content.
- Nothing else. There are no calls to any other service, no telemetry,
  and no automatic posting anywhere.
- The generated file stays on your machine. It only leaves if you run
  the Telegram bridge, which uploads a reply's image, video or voice
  file to Telegram ([telegram](telegram.md#interface)).

With `[transcribe]` configured, a Telegram voice note's audio, and a
voice message recorded in the console's chat, go to that kind's `url`
too, with your key if you set one.

To turn a kind off again, remove its section (or its `url`) from
`config/media.toml`. The next command refuses.
