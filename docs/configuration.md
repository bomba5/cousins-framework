# Configuration

Every file the framework reads from `config/`, every key in it, and the keys
of a [cousin](glossary.md#cousin)'s own `cousin.toml`. Read the first part when you set up an
install, and come back to the rest when you want to turn something on.

No file is required: a cousin on a [runner](glossary.md#runner) kind runs on
the host's own login with none. Everything here is optional.
When a file is missing, the thing it configures is off, and the code says so
where it matters instead of guessing a value. When a file is there but
broken, you get an error that names it. A typo never reads as "off".

A fresh checkout's `config/` holds only `*.example` files, plus
`harness.lock.toml`, which is not yours to edit: it names the agent harness
versions the framework is tested with (see
[`[agent] strict_harness`](#agent-strict_harness)). Git ignores everything
else in there, so your real files (which can hold keys and tokens) never get
committed. Copy an example to its real name and edit it.

## Which ones you need

For a normal install with Claude Code:

```
cp config/harness.toml.claude-code.example config/harness.toml
cousin-console adduser ana                     # writes config/console-users.json
```

Then add these when you want what they do:

| file | turns on |
|---|---|
| `embedding.toml` | semantic memory search and proactive recall |
| `net-allowlist.json` | console and chat access from outside the private ranges |
| `console.toml` | the console's own https listener, with your certificate |
| `external-peers.toml` | messaging cousins on another install |
| `hive.toml` | the console as queen for cousins on other machines |
| `media.toml` | image, voice and video generation, and speech to text for Telegram voice notes and chat voice messages |
| `shared-reviewers.json` | promoting memory into the [shared tier](glossary.md#shared-tier) |
| `outbound-filter.json` | blocking words from leaving in chat and media captions |
| `law.md` | a block of rules every cousin boots with |
| `worker-cmd` | loops for [worker](glossary.md#worker) cousins |
| `mcp-registry.toml` | your own default MCP tool list for new cousins |
| `accounts.toml` | [runner](glossary.md#runner) cousins on their own login, token or API key |
| `plugins.toml` | [plugins](plugins.md): tools, a service and a console tab the framework does not ship |
| `plain-language.toml` | your own limits, banned words and glossary for the [plain-language check](plain-language.md) |

## The framework root

Everything below lives in `<root>/config/`, where the root is the directory
holding `cousins/`, `config/` and `templates/`. Normally that's the checkout.
Every command finds it the same way, first match wins:

1. `--root <dir>` on the command line
2. the `FRAMEWORK_ROOT` environment variable
3. `COUSIN_HOME`, if it points at `<root>/cousins/<slug>` and `<root>/config/`
   exists
4. the working directory, if it looks like a checkout (it has
   `templates/cousin-CLAUDE.template.md` and `config/`). This one only
   applies to commands you type, never to the runners or the daemons.

Otherwise the command stops and tells you how to name the root.

## Removed in 2.0.0

2.0.0 retired the legacy tmux [lane](glossary.md#lane) and the per-cousin chat server, and with
them these keys, one file and one environment variable. Nothing reads them
any more. A key still in a file is inert and never a refusal: a key in
`cousin.toml`, `config/harness.toml` or `config/hive.toml`, or a leftover
`config/agent-cmd`, is named by `cousin-runner` at start (one stderr line,
and a `system` `config` event on the [stream](glossary.md#stream)), listed
by `cousin-supervisor status` under `config`, and given a `warn 2.0.0` line
by `cousin-migrate plan --to` and `check`; the console's card shows a
cousin's own `cousin.toml` keys. `COUSIN_TMUX_SOCKET` is simply unused:
nothing looks at it or names it. `cousin-migrate
tidy <slug>|--all --yes` removes the keys and the file, keeping each file's prior bytes beside
it ([commands](commands.md)). A cousin with no `[agent] runner` at all is a
different case: it is refused ([migrating](migrating.md)).

| key | where | what to do |
|---|---|---|
| `[chat] port`, `[chat] host` | `cousin.toml` | delete: the console serves chat and peers reach the [inbox](glossary.md#inbox) directly |
| `[chat] tmux_session` | `cousin.toml` | delete: the tmux kind names its own session, `tmux-<slug>` |
| `[runtime] model`, `[runtime] effort` | `cousin.toml` | delete: a runner reads `[agent] model` and `effort` only |
| `[runtime] session_id` | `cousin.toml` | delete: a runner keeps its session in `data/runner-session.json` |
| `[runtime] auth` | `cousin.toml` | delete: a runner authenticates through its `[agent] account` ([accounts.toml](#accountstoml)) |
| `attention_patterns` | `config/harness.toml` | delete: the tmux kind reads its own screen |
| `busy_patterns` | `config/harness.toml` | delete: the auth-mode switch that read it is gone |
| `[input_mode]` | `config/harness.toml` | delete: nothing types chat into a pane |
| `flip_when_transcript_mb` | `config/harness.toml` | delete: the transcript-size guard read the legacy lane's session |
| `COUSIN_TMUX_SOCKET` | the environment | unset it: it named the legacy sessions' tmux socket and is simply unused now; the tmux kind uses `<root>/run/tmux.sock` |
| `[agent.resume]` | `config/harness.toml` | delete: a runner resumes its own session |
| `[auth.api_key]` | `config/harness.toml` | delete: an `anthropic-key` account in `accounts.toml` replaces the `api_key` mode |
| `home_chat_url` | `config/hive.toml` | delete: set `home_cousin`, reached through the queen |
| `config/agent-cmd` (the file) | `config/` | delete: every runner kind starts its own agent; `tidy` moves it to `config/agent-cmd.pre-2.0.0` |

A `[chat]` or `[runtime]` table left empty goes with its last key.

## accounts.toml

`config/accounts.toml` names the accounts a runner cousin (`[agent] runner =
"sdk"` or `"tmux"` on a `claude-login` account, or `"opencode"` for an
`opencode` account) can run on. A cousin picks one with `[agent] account` in its
`cousin.toml`. A cousin that names none runs on `host`, the host's default
login in `~/.claude`, shared by every such cousin, exactly as before this file
existed. A cousin never obtains credentials itself: it runs on what it is
given, and `cousin-account` is operator-run.

The login lane is every `claude-login` account (the host's `~/.claude` and
each named one) and every `claude-token` account (a long-lived subscription
token from `claude setup-token`): putting a subscription's credentials into
the framework with `cousin-account login|token` carries the same terms risk
as any other use of the login lane, and it is the user's: read
[Claude logins and Anthropic's terms](terms-risk.md) first.

```toml
[accounts.fleet]
kind = "claude-login"            # its own login, in data/accounts/fleet/
# config_dir = "data/accounts/fleet"   (the default)

[accounts.nightly]
kind = "claude-token"            # a long-lived token from `claude setup-token`
# secret_file = ".secrets/accounts/nightly"   (the default: git-ignored)

[accounts.metered]
kind = "anthropic-key"           # an API key: metered billing, no login
# secret_file = ".secrets/accounts/metered"   (the default: git-ignored)

[accounts.keyed]
kind = "opencode"                # opencode on the providers whose keys you hold
providers = ["openai"]           # keys in <data_dir>/data/opencode/auth.json
# data_dir = ".secrets/accounts/keyed.opencode"   (the default: git-ignored)

[accounts.local]
kind = "opencode"                # opencode on a local OpenAI-compatible model
endpoint = "http://127.0.0.1:11434/v1"
endpoint_model = "qwen3-coder"
# endpoint_context = 65536       # the model's context window, in tokens (optional)
# endpoint_output = 8192         # its output bound (default: a quarter of the context)
# endpoint_images = true         # the model reads images (default: false)
# secret_file = ".secrets/accounts/local.key"   # only if the endpoint wants a key (optional)

[accounts.work]
kind = "openrouter"              # one OpenRouter API key, for both lanes: metered
# secret_file = ".secrets/accounts/work"   (the default: git-ignored)
```

| kind | credentials live in | keys |
|---|---|---|
| `claude-login` | its own `.credentials.json` in `config_dir` (default `data/accounts/<name>`), refreshed by the CLI | `config_dir` |
| `claude-token` | one line in `secret_file` (default `.secrets/accounts/<name>`) | `secret_file` |
| `anthropic-key` | one line in `secret_file` (default `.secrets/accounts/<name>`) | `secret_file` |
| `opencode` | opencode's own `auth.json` in `data_dir` (default `.secrets/accounts/<name>.opencode`); for an endpoint, none, or the key in `secret_file` | `data_dir`, and `providers` or `endpoint` plus `endpoint_model` (and optionally `endpoint_context`, `endpoint_output`, `secret_file`) |
| `openrouter` | one line in `secret_file` (default `.secrets/accounts/<name>`); on the opencode lane also copied into `.secrets/accounts/<name>.opencode`'s `auth.json` | `secret_file` |

The rules, all checked when the file is read, and a broken entry is an error
that names the key, never a secret:

- A name matches `^[a-z0-9][a-z0-9_-]{0,31}$` and is not `host`.
- `kind` is one of the five above.
- `claude-login` takes `config_dir` and nothing else; the three secret kinds
  (`claude-token`, `anthropic-key`, `openrouter`) take `secret_file` and
  nothing else; `opencode` takes `data_dir`,
  `providers`, `endpoint`, `endpoint_model`, `endpoint_context`,
  `endpoint_output`, `endpoint_images` and `secret_file` and nothing else. An
  unknown key is refused.
- Every path is relative to the framework root. An absolute path, or one
  that leaves the root, is refused.
- An `opencode` account takes exactly one of `providers` or `endpoint`.
  `providers` is a non-empty list of distinct opencode provider ids (`openai`,
  `mistral`, ...). `opencode` names opencode's own hosted service (OpenCode
  Zen, its free models among them, as `opencode/<model>`); the runner keeps it
  disabled for every account that does not name it. Its free models need no
  key: an account whose `providers` is `["opencode"]` counts as logged in
  with no `auth.json` at all (a key stored for it with `cousin-account login
  <name> --provider opencode` is still used, for the paid models). Most free
  models let the vendor use the prompts and completions to improve or train
  models; Zen's documentation (opencode.ai/docs/zen, its privacy section)
  names the ones whose provider keeps nothing (on 2026-10-01: Space Bunny
  Free and LongCat 2.5 Preview Free). Check the model's terms before a
  cousin runs on one. `endpoint` is an http(s) base URL with a
  host and no `user:password@`, and needs `endpoint_model`, the model id the
  endpoint serves; `endpoint_model` without `endpoint` is refused.
- `endpoint_images = true` (optional, with `endpoint` only) says the endpoint's
  model reads images. Without it opencode sends the model a line that it
  cannot read the picture, in the picture's place. Said of a model that reads
  none, every message with a picture costs one refused request before it goes
  again without the picture.
- `endpoint_context` (optional, with `endpoint` only) is the endpoint model's
  context window in tokens, a positive whole number; `endpoint_output` (only
  with `endpoint_context`) is its output bound, less than the context, default
  a quarter of the context capped at 32000 (opencode's own largest). The
  runner renders them as the model's `limit`: without it opencode reports no
  context limit for a local model, so neither the runner's context-pressure
  [rollover](glossary.md#rollover) nor opencode's own compaction happens (only the daily cadence
  applies). opencode compacts at the context minus the output, so an output
  near the context would compact every [turn](glossary.md#turn).
- `secret_file` (optional, with `endpoint` only; no default) is the
  endpoint's key, for a shared OpenAI-compatible service that gives each
  caller its own key. opencode sends it as the provider's bearer key, and
  reads it from the file itself: the rendered config holds only a
  `{file:...}` reference, never the key. Without its key file the account
  is not logged in (the console's Accounts page saves the key there).
  Without `secret_file` the endpoint gets no key.
- An `endpoint` that names the Claude-subscription bridge (its package or
  proxy names, or port 3456, the bridge proxy's port) is refused: move a
  legitimate local proxy on 3456 to another port.

In the framework's image, an API key given as the compose secret
`anthropic_api_key` is installed and declared for you as the
`anthropic-key` account `api-key` (see `COUSIN_API_KEY_SECRET` under
[Environment variables](#environment-variables)); name it with `[agent]
account = "api-key"`.

The secret files default to `.secrets/accounts/<name>` because the checkout's
`.gitignore` covers `.secrets/`: a secret is never visible to git and never
reaches a published tree. A secret file is read (by the runner when it
starts and connects, and by `cousin-account status`) strictly: the
directory must be a 0700 directory of
yours, the file a regular 0600 file of yours, and a symlink is refused. A file
open to group or others refuses the start (exit 2, the message names the file
and the `chmod`). A missing secret file is not a configuration error but a
login to do: the runner starts, writes `data/login-required.json` (below) and
waits for the file to appear. Mint it with `cousin-account token <name>`, or
write the key.

The environment each kind gives the session. `cousin-runner` first removes
every variable that can pick the credentials or the provider from its own
environment, so nothing is inherited from the shell that started it:
`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`,
`CLAUDE_CODE_OAUTH_TOKEN`, `CLAUDE_CONFIG_DIR`, `AWS_BEARER_TOKEN_BEDROCK`,
`ANTHROPIC_FOUNDRY_API_KEY`, `ANTHROPIC_FOUNDRY_AUTH_TOKEN`,
`ANTHROPIC_AWS_API_KEY`, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`
and `CLAUDE_CODE_USE_FOUNDRY`.

| kind | sets | why |
|---|---|---|
| `claude-login` (named) | `CLAUDE_CONFIG_DIR=<root>/<config_dir>` | its own `.credentials.json`, its own refresh |
| `claude-login` (`host`) | nothing | the host's `~/.claude` |
| `claude-token` | `CLAUDE_CODE_OAUTH_TOKEN`, `CLAUDE_CONFIG_DIR=<root>/data/accounts/<name>` | the token and a config dir that holds no login (so a login cannot win over the token) |
| `anthropic-key` | `ANTHROPIC_API_KEY`, `CLAUDE_CONFIG_DIR=<root>/data/accounts/<name>` | the key and the same no-login dir (a CLI that finds a login and a key may bill the login) |
| `opencode` | `HOME=<data_dir>`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME`, `XDG_STATE_HOME` = `<data_dir>/config`, `/data`, `/cache`, `/state` | everything opencode writes (its config, its session database, its `auth.json`) stays in the account's data dir; no key is ever put in the environment |
| `openrouter` (sdk) | `ANTHROPIC_BASE_URL=https://openrouter.ai/api`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_API_KEY=` (empty), `CLAUDE_CONFIG_DIR=<root>/data/accounts/<name>` | the CLI goes to OpenRouter's Anthropic-compatible endpoint with the key as its bearer token, never to an Anthropic key, and the no-login dir keeps a login out |
| `openrouter` (opencode) | as `opencode`, the data dir `.secrets/accounts/<name>.opencode` | the account runs as an `opencode` account with the one provider `openrouter` |

A no-login directory that holds a login (a `.credentials.json` carrying one)
refuses the start: remove the file.

No subprocess scrub: a token or key account's variable reaches every command
the CLI starts, the cousin's own Bash included (`env` shows it). The CLI's
`CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` would keep it out, but it also forces the
permission mode to `default` and requires the sandbox for every Bash call, so
a runner cousin could run no tool at all (1.18.2). Treat a key or token account
the way you treat the host login a cousin can already read: give it only to a
cousin you trust with it.

The `opencode` kind. The data dir and its four subdirectories are created
0700 when the account is first used (a looser mode is tightened; a symlink,
or a directory that is not yours, refuses the start). opencode keeps the
providers' keys in `<data_dir>/data/opencode/auth.json` (mode 0600, its
directory 0700). `cousin-account login <name> --provider <id>` puts one
there: an API key from stdin or `--key-file`, written directly (never
through chat), or an OAuth login with `--method <label>` through opencode's
own `auth login` (see [commands](commands.md)). That `auth.json` is held to the secret file rules: open to group or
others, a symlink or not yours refuses the start (exit 2, the message names
the file and the `chmod`); a missing one is a login to do. An Anthropic
OAuth login in it (a Claude subscription) refuses the start, and so does any
entry but an `api` key and another vendor's `oauth` login, and any entry
whose provider id says claude or anthropic, of any type (an Anthropic API
key included). Claude cousins
run on the Agent SDK and nowhere else: an opencode account that
names the `anthropic` provider, or an `endpoint_model`, `[agent] model` or
`small_model` whose id says claude or anthropic (in any case), is refused at
start (exit 2). `cousin-account status <name>`
reads presence only, with no process run: a `providers` account is logged
in when `auth.json` holds every provider it names, an `endpoint` account
by its configuration. The [lanes](glossary.md#lane) do not mix: an opencode cousin (`[agent]
runner = "opencode"`) runs on an `opencode` account (or an `openrouter` one,
below) only, never on `host`,
a `claude-login`, `claude-token` or `anthropic-key` account or an `[agent]
api_key_file`, and an `sdk` or `fake` cousin never runs on an `opencode`
account. Either mismatch refuses the start (exit 2).

The `openrouter` kind: one OpenRouter API key that both lanes run on,
billed by OpenRouter per token (no subscription). Write the key to its
`secret_file` (the console's key box, or by hand: one line, mode 0600, its
directory 0700); `cousin-account status <name>` asks OpenRouter about the key
(`GET /api/v1/key`, the key's own record; no model call). On the `sdk`
lane the agent CLI goes to OpenRouter's Anthropic-compatible endpoint, so the
cousin keeps everything the SDK lane gives (memory, skills, side sessions,
the review gate). Name an OpenRouter model there: `anthropic/<model>`, as
[the account's model list](#datamodelsaccountjson) shows them; the CLI
reports the bearer token as source `none` (as a login reads), and the
cousin's usage is recorded on lane `openrouter`, as estimates. A non-Claude
model through that endpoint is untested: the CLI is built around Claude's
tool use, thinking and caching. On the `opencode` lane the account is an
`opencode` account with the one provider `openrouter`: its data dir is
`.secrets/accounts/<name>.opencode`, the runner copies the key into that
dir's `auth.json` before each turn (when it is not there or differs), and its
models are `openrouter/<vendor>/<model>`, never one that names Claude or
Anthropic. The `tmux` lane never runs it.

One opencode account serves one cousin. Its data dir holds that cousin's
rendered config (with its MCP token), its policy files and opencode's own
session store, so the runner holds the account (a lock on the data dir) for
as long as it runs, and a second cousin on the same account is refused at
its start (exit 2, naming the cousin that holds it). Give each opencode
cousin its own account; two accounts may name the same provider keys.

Resume per kind: a `claude-login` account refreshes its own token, so a
restarted runner resumes its session through the CLI's own `--resume`; a
`claude-token`, `anthropic-key` or `openrouter` account never refreshes, so it
resumes from the runner's session store.

`cousin-account list` shows every account (name, kind, where its credentials
live, never a secret); `cousin-account status <name>` says whether it is
logged in, with no model call; `cousin-account login|token <name> --via
<slug>` puts credentials into an account, and `cousin-account login <name>
--provider <id>` into an `opencode` one. See [commands](commands.md).

The login code capture: while `cousin-account login|token <name> --via <slug>`
waits for a code, it keeps `<root>/run/login-capture-<name>.json` (mode 0600
in a 0700 directory, outside every cousin home, so no home's backup, git or
chat history can hold a code; `.gitignore` covers `/run/`). The via cousin's
operator's next chat message is written there and taken by the flow within
half a second: one code, once. After that, and when the window closes without
a code, or the flow is killed, the file stays for an hour as a tombstone with
no code in it: every code-shaped message from that operator in that hour (a
second paste, a late code) is kept out of the chat and discarded, and any
other message passes as usual. A capture whose flow is gone is a tombstone
whatever its clock says, and a stored code never outlives its window.

Every cousin runs as one Unix user (yours on a bare host, the image's own user in the container), so the model's own commands can read the account secrets, the account login directories and a pending login capture. The refusal inside a cousin and the policy's deny pattern are guardrails against a cousin RUNNING `cousin-account`, not a boundary around those files.

The refusal looks at the environment `cousin-account` runs in and at the
environment every ancestor process started with (best effort, where `/proc`
can be read). The terminal it wants is a usability check, not a safeguard: a
program can fake a terminal. The relay notice therefore ends with "If you did
not start this login from a host shell yourself, do not answer this."

### data/login-required.json

A runner whose account cannot answer (never logged in, a login that expired
or was revoked, a bad key or token, a missing secret file) or whose billing
stopped it does not exit and does not retry one turn at a time. It goes
`errored` with the detail `login_required` (or `billing`), puts the turn's
rows back in the queue, emits an `auth` event and writes
`<home>/data/login-required.json`:

| field | meaning |
|---|---|
| `host` | the host to log in on: `host_label` in harness.toml, else the hostname |
| `account` | the account's name (`host` for the host's own login) |
| `kind` | the account's kind |
| `reason` | `login_required` or `billing` |
| `detail` | what the CLI said, cut to 300 characters, never a secret |
| `since` | when this stop began (UTC); a new stop gets a new one |
| `action` | what to run: `cousin-account login <name> --via <slug>`, `cousin-account token <name> --via <slug>`, `cousin-account login <name> --provider <id>` for an `opencode` account (the key on stdin or with `--key-file`; `--method <label> --via <slug>` for an OAuth method), "write the key to <file>", `claude auth login` as the host user on the host (inside the framework's image, where `COUSIN_IN_CONTAINER=1`: `docker compose exec framework cousin-account login host --via <slug>` on the Docker host, with no host named), or for billing a check of the plan or credits |

`cousin-chat list` marks the cousin `LOGIN REQUIRED (account <name> on
<host>)` or `BILLING (account <name> on <host>)` while the file exists, and a
Telegram bridge on the home relays the action line once per `since`.

While it waits the runner spends no turn: every 1, 2, 4 ... 300 seconds it
looks at the account's credential file (its mtime and a hash, held in memory)
and at `claude auth status` (no model call), and reconnects only when the
credentials changed, the status went from logged out to logged in, or you
deleted the file. A revoked login still reads logged in, so for it only new
credentials (or deleting the file) move the runner. Between two looks it
reads the cheap signals about once a second (the credential file's mark, and
whether the login file is still there), so a changed credential or a deleted
file is noticed within about a second however long the backoff has grown;
`claude auth status` stays on the backoff. Deleting the file is the
manual retry, and the way out of a billing stop, where no credential changes.
A good `cousin-account login <name> --via <slug>` (or `token ... --via
<slug>`) deletes that cousin's file when it names the account, so the cousin
retries at once; another cousin's file, or one naming another account, stays.
A retry that fails for another reason (a secret file half written, a session
that is gone) puts that error into the file's `detail` and is tried again at
the next look; after three such failures in a row the runner gives up the
session on file and starts a fresh one, with the state digest.

A key or a token cannot refresh, so the first 401 of a turn ends it at once.
A `claude-login` account refreshes its own token at the CLI's next attempt, so
the runner lets the CLI finish; a refresh that fails still ends in a 401.

The file clears on the next good result after the retry, never at the
reconnect: a session's start cannot tell a live login from a revoked one.
When the stop came from the connect (a missing secret, a connect the login
refused) no row was put back, so the file stays until the next row the
cousin runs; `cousin-chat list` keeps saying LOGIN REQUIRED meanwhile, which
is accurate: nothing has proven the login yet.

### data/models/<account>.json

The models an account can run, per lane, asked of the account's own source
and cached here (`cousin_lib/model_catalog.py`), so the spawn dialog, the
cousin settings and the agent defaults offer real names instead of a list
kept by hand:

| account kind | lane | source |
|---|---|---|
| `host`, `claude-login`, `claude-token`, `anthropic-key` | `sdk` (the `tmux` pane reads it too) | the agent CLI's own model list, from the answer it gives when a session connects (no prompt is sent) |
| `openrouter` | `sdk` | OpenRouter's public model list (`GET https://openrouter.ai/api/v1/models`), its `anthropic/<model>` ids without variants such as `:batch` |
| `openrouter` | `opencode` | `opencode models openrouter` in a throwaway HOME, under a stand-in key in the listing's environment only (opencode lists a provider only once it holds a key, and listing never uses it) |
| `opencode` with `providers` | `opencode` | `opencode models <provider>` for each provider, in a throwaway HOME that holds a copy of the account's `auth.json` (never the data dir a running cousin holds) |
| `opencode` with an `endpoint` | `opencode` | the endpoint's `/models`, its `endpoint_model` first, as `local/<model>` |

The opencode lane never lists a model whose id names Claude or Anthropic (it
refuses them). The file is one JSON object, mode 0600: `{"account", "kind",
"lanes": {"<lane>": [model ids]}, "fetched_at", "checked_at", "error"}`
(epoch seconds), and for a Claude account `"cli"`, the version of the agent
CLI whose list it is. A read never fetches. A fetch runs in a child process
with no Claude variable in its environment, as `cousin-runner --check-auth`
does: on the operator's word (the console's accounts tab, `refresh models`,
or `cousin-account models <name> --refresh`), or when the console finds a
list whose last fetch is older than a day, or an hour when that fetch got
nothing, or a Claude account's list another agent CLI gave (an upgrade can
bring models the old CLI never listed) (in the background; one fetch per
account at a time, whoever started it), and when a key is saved for the
account. A background fetch that ends is announced (`accounts-change`
`models`), so a view that showed the old list reads the new one. A failed
fetch keeps the last lists and records why in `error`. Only
`host` and the accounts in this file keep one; an `[agent] api_key_file`
account belongs to one cousin and falls back to the catalogue. A model that
is not in the list is said, never refused: a list can lag a new model by a
day.

## harness.toml

Where the agent harness keeps its own files, and a few things about how it
behaves. For Claude Code copy `harness.toml.claude-code.example`, which fills
in Claude Code's paths and the spawn dialog's model and effort.
`harness.toml.example` lists the keys, commented, for another harness.
Both show every key below; one left commented out is at its default. In the
framework's image the entrypoint creates `config/harness.toml` from the
commented `harness.toml.example` on a start that finds none, so every key is
at its default until you edit it.

Without the file, all of this is off: the harness memory collection in
search, the console's token counts for a cousin whose kind keeps none of its
own (below), `cousin-cache-audit`, `cousin-mcp approve`, and the spawn
dialog's model and effort preselection. A file that
doesn't parse is an error, not "off". The keys 2.0.0 removed from it are
listed under [Removed in 2.0.0](#removed-in-200).

Top-level keys:

| key | default | meaning |
|---|---|---|
| `transcripts_dir` | none | where the harness writes session transcripts for a cousin. A path template, see below. Read by `cousin-cache-audit`, and by the console's token counts for a cousin whose kind keeps no usage of its own (an `sdk`, `opencode` or `embedded` cousin's come from its `data/usage.db`, a `tmux` cousin's from its pane's own transcripts). A runner mines its own session store after every turn and does not read this. |
| `auto_memory_dir` | none | the harness's own memory directory for a cousin. When set, it becomes the `harness` collection in `cousin-memory search`. |
| `mcp_logs_dir` | Claude Code's `~/.cache/claude-cli-nodejs/{home_encoded}/mcp-logs-{server}` | where the harness writes a log per session per MCP server. `cousin-mcp --last-connection` and the console's `GET /api/cousins/<slug>/mcp/last-connection` read it for the reason a cousin's MCP server failed, which the harness itself does not report. |
| `default_flip_at` | `04:00` | `"HH:MM"`, the daily [flip](glossary.md#flip) time for every cousin that does not set its own. `"never"` (or `"off"`, `"none"`, `"no"` or `""`, in any case) makes no flip the default. One time for the whole fleet is fine: the daemon fires at most one flip per tick. |
| `settings_file` | none | the harness's settings JSON, the file that records project trust and approved MCP servers. `cousin-mcp approve` edits exactly this file. Without it, `approve` refuses and prints the edit to make by hand. |
| `host_label` | the hostname | a non-empty string: the host a login message names ("log in on <host>"), in `data/login-required.json`, `cousin-chat list` and the Telegram notice. Anything else is an error. |

Path templates take `{home}` (the cousin home as is) and `{home_encoded}`
(Claude Code's project directory name for it: every character that is not an
ASCII letter or digit becomes `-`, so `/a/b` is `-a-b` and `/tmp/x_/w.v2` is
`-tmp-x--w-v2`). A leading `~` is your home directory.

`[agent]`:

| key | default | meaning |
|---|---|---|
| `default_model` | none | the model the console's spawn dialog preselects for a new cousin |
| `default_effort` | none | the effort it preselects; one of `low`, `medium`, `high`, `xhigh`, `max` (`EFFORT_LEVELS` in `cousin_lib/config.py`, the one list every command, route and doc follows) |
| `models` | a built-in list | the models the console's spawn dialog offers. Leave it unset to get the built-in list (`DEFAULT_MODELS` in `cousin_lib/config.py`, its first entry the fallback default), which follows code updates. |
| `commit_attribution` | `true` | whether a commit or pull request a cousin makes carries the harness's own injected attribution (a Co-Authored-By trailer, a "Generated with Claude Code" line). A cousin's own `cousin.toml` `[agent] commit_attribution` overrides this. `true` keeps the harness's stock behaviour, since the framework is public and does not impose one operator's policy on every install; `false` turns it off for the SDK runner (`options.settings`, composed with anything else `options()` passes) and for the tmux kind (`includeCoAuthoredBy: false` and an empty `attribution` object written into `<home>/.claude/settings.json` by `apply_project_settings`, idempotently and without touching an operator's own keys in that file). The resolved value also rides the SDK runner's head `runner` [stream](glossary.md#stream) event, so it is observable without reading either toml file. |
| `thinking_display` | `summarized` | what an `sdk` cousin's thinking blocks show in the reasoning pane: `summarized`, a summary of its reasoning, or `omitted`, only the short notes between tool calls. Anthropic bills the same for both, and no value returns the raw reasoning. A cousin's own `[agent] thinking_display` overrides it. The value is fixed when a session starts, because a thinking configuration change starts the prompt cache over |
| `connectors` | `true` | whether an `sdk` cousin's session gets the claude.ai connectors of its login (mail, calendar, drive). `false` passes the CLI's own `disableClaudeAiConnectors` setting. A login with no connectors has none either way |
| `bundled_skills` | `true` | whether the skills the agent CLI ships with load in an `sdk` cousin's session. The cousin's own [skills](reference/skills.md) load either way. `false` passes the CLI's `disableBundledSkills` setting. Turn it off together with the `Workflow` tool (`tools_off`): without its skill, that tool carries its whole manual itself |
| `tools_off` | `[]` | tools of the agent CLI an `sdk` cousin's session starts without, by name: `["ReportFindings", "ScheduleWakeup", "Workflow"]`. This saves the tool's description; to refuse calls, use `policy.toml`. The framework's own tools (`mcp__cousin`) cannot be listed |
| `background_commands_after_s` | `30` | seconds a shell command of an `sdk` cousin runs in front of the model. One that runs longer moves to the background: it runs on, and its result follows as a notification. 5 to 600, or `0` for the CLI's own rule: a command moves when its timeout runs out, two minutes unless the command asks for another |
| `background_tools_after_s` | `30` | the same for a call to an MCP tool; `0` never moves one |

Those last three are what the CLI brings into a session of its own accord,
and every call of the session reads it again. A cousin's own `[agent]` key of
the same name overrides each one alone. Measured on CLI 2.1.354 with a login
that has four connectors, before anything of the framework's: 20,985 tokens
as it comes, 17,528 without connectors, 16,371 without those three tools,
24,992 without the bundled skills alone (the `Workflow` manual), and 10,362
without all of it.

## console-users.json

The console's logins. Never write it by hand:

```
cousin-console adduser ana     # asks for the password twice, at least 8 characters
```

The same command with an existing name resets that password. The file is
written atomically with mode 0600: `{"<user>": {"salt", "hash",
"iterations"}}`, PBKDF2-HMAC-SHA256 with a random salt per user and 200000
iterations.

- Missing: the console has no login. Anyone the network guard admits can use
  it, and the startup line says `(auth not configured: ...)`.
- Present with at least one user: every API route except login needs a
  session. There's no bypass for loopback or the LAN.
- Present but broken (bad JSON, empty, unreadable): the console closes.
  Every API route answers 503 naming the file and the startup line says
  `CLOSED`. `adduser` refuses to overwrite a broken file; restore it from a
  backup or delete it and add the users again.

Every user can do everything. There are no roles.

## net-allowlist.json

Who may connect to the console. By default: loopback
and the private ranges `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`. This
file only adds to that list:

```
{"allow": ["203.0.113.0/24"]}
```

Missing or unreadable: the defaults. A client outside the list gets 403.

## console.toml

The console's own https listener ([console](console.md#https)). Read by
`cousin-console` when it starts. Missing, or no `[tls]` table: plain http
only, as before. Present but wrong (a key it does not know, a path outside
the root, a pair that does not load): the console does not start, and says
why naming the file.

```toml
[tls]
cert = ".secrets/console-tls/tls.crt"
key  = ".secrets/console-tls/tls.key"
port = 8443
redirect_http = true
```

| key | default | meaning |
|---|---|---|
| `cert` | required | the PEM certificate chain (the certificate first, then its intermediates), a path relative to the root that stays under it. A symlink there is followed, as a renewal tool's are. |
| `key` | required | its PEM private key, unencrypted, the same path rule. Keep it mode 600; `.secrets/` is git-ignored. |
| `port` | 8443 | the https listener's port, on the same `--host` as http; never the http `--port` |
| `redirect_http` | `false` | `true`: a plain http request from anything but loopback gets a `308` to the https URL. Loopback, `/hive/` and `/peer/` are always served plain. |

`cousin-console --tls-cert`, `--tls-key` and `--tls-port` override these
(the same path rule) and turn https on without the file. A change to the
file applies on the console's restart; new cert and key files at the same
paths are loaded within about 60 seconds (or at once on a `SIGHUP`)
without one. A browser trusts only a certificate a public authority
issued for the name it opens the console by.

## embedding.toml

The semantic leg of memory search. Read by `cousin-memory search`, the
runner's proactive recall and the hive's recall. Missing: keyword search only,
quietly. Present but unreachable or without a `url`: keyword results plus a
notice saying so. In Docker the image's entrypoint writes it on a start that
finds none, from `COUSIN_EMBEDDING_URL` and `COUSIN_EMBEDDING_MODEL`, which
`compose.yml` points at its `embeddings` service (`timeout_s = 120`); edit it
freely, it is not written again while it exists. On a bare host you write it.

```
url = "http://localhost:11434/api/embeddings"
model = "nomic-embed-text"
timeout_s = 120
```

| key | default | meaning |
|---|---|---|
| `url` | required | the endpoint. It takes `{"model", "prompt"}` as JSON and returns `{"embedding": [...]}`; Ollama's `/api/embeddings` does. |
| `model` | `""` | sent as `model` |
| `timeout_s` | 10 | seconds per request. Set it above the time one chunk takes, or every search waits it out and falls back to keyword. 120 on a CPU-only box, 30 with a GPU. |
| `chunk_chars` | 2000 | long files are embedded in chunks this long |
| `chunk_overlap` | 200 | each chunk overlaps the previous one by this much |
| `[options]` | none | a table sent as is, as `options`, with every request. For Ollama, `num_thread = 4` caps the cores one embedding takes (it uses them all by default, which on a CPU-only host stalls everything else). |

`[recall]`, for proactive recall (the runner searching memory for each
message a cousin receives and adding a "possibly relevant" line):

| key | default | meaning |
|---|---|---|
| `min_chars` | 24 | shorter messages aren't searched |
| `min_score` | 0.45 | the similarity a hit needs to be mentioned |
| `top` | 3 | at most this many hits per message |

Keyword-only hits are never mentioned, unless the cousin sets
`[memory] recall_keyword_only = true`. A cousin opts out with
`[memory] proactive_recall = false`. More in [memory](memory.md).

## external-peers.toml

Cousins that live on another framework install, on this host or the LAN.
Read by `cousin-chat send` and `list`, and so by the MCP `send` tool.
Missing: only the cousins under `cousins/` are reachable.

```
[peers.kestrel]
url = "http://127.0.0.1:8085"
send_path = "/api/send"
```

| key | default | meaning |
|---|---|---|
| `url` | required | the peer's console (or, for a peer install still on 1.x, its chat server), `http` or `https`, no credentials, query or fragment |
| `send_path` | `/api/send`, or `/peer/send` with a `token_file` | the route that takes the message; must start with `/` |
| `token_file` | none | outbound: the secret this install shares with that peer, in a file under the root (mode 0600). Each message to its console's `POST /peer/send` is signed with it; the secret itself is never sent |
| `sender` | none, required with `token_file` | outbound: the name that peer knows this install by (its own entry for us) |
| `inbound_token_file` | none | inbound: the secret shared with that peer, in a file under the root (mode 0600). This console's `POST /peer/send` checks that peer's signatures with it |
| `name` | the slug | how that peer's messages are shown here; never the operator's name or a local cousin's |
| `reach` | none, required for inbound | the local cousins that peer may write to; anything else answers as if it did not exist |

A peer reaches a cousin here through the console's `POST /peer/send`
(`docs/reference/console-api.md`): behind the network guard, with no
console login. Each message is signed (`Authorization: HMAC
<sender>:<hex>`, over the sender, the target, the send time, the id and
the message) with the secret the two installs share, so the secret never
crosses the network: a captured request can be neither altered nor sent
again after five minutes, and inside those five minutes its id is
refused. A peer may send 30 messages a minute. The entry is the identity,
one per install: every cousin there that sends to us is shown under the
same `name`, and `to` in their messages is our cousin's slug. An inbound
entry with no `reach`, an entry whose slug is a local cousin's, or a
secret file others can read is refused: the caller gets a plain `503`,
and the console's log says why (`chmod 600` it, add a `reach`). Keep a
private cousin out of every `reach`, and set `peer_visible = false` for it
too. Exchange a secret out of band, one per pair of installs, and rotate
it by replacing its file on both.

Every address the host resolves to must pass the network guard. A slug that
is also a local cousin is ignored (the local one wins, with a warning). A
malformed file is an error for every `cousin-chat` call. See
[chat](chat.md).

## hive.toml

Turns the console into the queen for cousins on other machines. Read by
`cousin-console` and `cousin-hive`. Missing, or `enabled = false`: no hive at
all, no `/hive/` routes, no remote cards, no build dialog. Present but wrong:
the same off state, plus a `hive off:` line in the console's journal naming
the problem.

| key | default | meaning |
|---|---|---|
| `enabled` | `false` | `true` or `false`, nothing else |
| `public_url` | required when enabled | the console as the nodes reach it, e.g. `http://192.0.2.10:8600`. Baked into every node archive the console builds. |
| `checkin_seconds` | 60 | how often a node checks in, at least 5. A node counts as online within 2.5 periods of its last checkin. |
| `home_cousin` | none | the local cousin a console-built node's `[tell-home: ...]` reaches, through the queen's authenticated `POST /hive/tell-home`. The build dialog's "home chat" switch needs it. |

The hive's database lives in `<root>/shared/hive/`. See
[remote cousins](remote-cousins.md).

## mcp-registry.toml

The default list of tools a cousin gets over MCP. `cousin-spawn` copies it
into every new home as `<home>/mcp-registry.toml`, with the `--operator` name filled
in. `cousin-mcp` reads the cousin's own copy, else `config/mcp-registry.toml`,
else the shipped `config/mcp-registry.toml.example`.

Don't edit the example. To change the default for your install, copy it to
`config/mcp-registry.toml`; to change one cousin, edit its home's copy.
Top-level keys: `ceiling` (default 12 enabled tools), `timeout` (120 seconds
per call), `max_output` (16000 characters). The `[tools.*]` shape is in
[MCP tools](mcp.md).

## media.toml

Media generation. Read by `cousin-image`, `cousin-voice` and `cousin-video`.
Missing, or a kind without a `url`: that kind is off, the command refuses
naming this file, and nothing leaves the box.

```
[image]
url = "http://192.0.2.20:8000/generate"
model = "some-model"
key_file = "config/media-key"
timeout_s = 120
```

One table per kind, `[image]`, `[voice]`, `[video]`, `[transcribe]`:

| key | default | meaning |
|---|---|---|
| `url` | required | the provider endpoint |
| `model` | `""` | sent with the prompt (for `[transcribe]`, sent with the audio and only when set) |
| `key_file` | none | a file under the root holding a bearer token |
| `timeout_s` | 120 (300 for `[transcribe]`) | seconds per request |
| `language` | none | `[transcribe]` only: the spoken language (e.g. `da`); unset lets the provider detect it. A speaker who set [their own languages](media.md#each-speakers-languages) in the console is heard in those instead |
| `prompt` | none | `[transcribe]` only: words the speaker is likely to use, such as names |

`[transcribe]` turns a Telegram voice note into text for the cousin
([telegram](telegram.md#voice-notes)).

A request goes to the configured provider or fails; it's never rerouted. See
[media](media.md).

## plugins.toml

The install's [plugins](plugins.md), read by the runner (at start), the
[supervisor](glossary.md#supervisor) (at start and on `reload`) and the console. Missing: no plugins,
and no plugin UI anywhere.

```toml
[plugins.clock]
path = "plugins-local/clock"    # the plugin's directory, holding plugin.toml
enabled = true                  # optional
```

| key | default | meaning |
|---|---|---|
| `[plugins.<name>]` | | one table per plugin; `<name>` matches `^[a-z][a-z0-9-]{0,31}$` and equals `name` in its `plugin.toml` (`cousin` is reserved) |
| `path` | required | the plugin's directory: absolute, or relative to the framework root |
| `enabled` | `true` | `false` hides the plugin everywhere: no tools, no service, no tab, not listed |

A bad entry (an unknown key, a missing directory, a manifest that does not
check) is skipped and named, never fatal: `cousin-supervisor status` lists it
under `plugin`, `GET /api/plugins` under `problems`. The manifest's own keys
are in [plugins](plugins.md#the-manifest). A cousin turns a plugin on in its
`cousin.toml` ([below](#plugins-a-cousins-plugins)).

## plain-language.toml

The [plain-language check](plain-language.md)'s settings: the sentence
limits (`[limits] step, description`), each rule on or off (`[rules]`), the
banned words (`[[banned]] word, use`), a default `glossary` path and the
`reply_default` for a cousin that sets no reply mode. Missing: the defaults
(20 and 25 words, every rule on, nothing banned, no glossary, replies off).
Read at each check; `config/plain-language.toml.example` shows every key.
The console's Language page writes it.

## shared-reviewers.json

Who may promote a proposed memory into the shared tier:

```
{"reviewers": ["ana"]}
```

Missing: promotion refuses and tells you to write this file. A reviewer can
never promote their own proposal, whatever the list says. See
[memory](memory.md).

## outbound-filter.json

Words that must not leave in a cousin's chat messages or media captions.
The framework ships no list of its own; without this file nothing is
filtered.

```
{
  "terms": ["project-x"],
  "protected": ["kestrel"],
  "trusted_peers": ["wren"],
  "surfaces": {"media": {"add": ["draft"]}}
}
```

| key | meaning |
|---|---|
| `terms` | blocked everywhere, matched as whole words, any case |
| `protected` | cousin slugs whose names are also blocked. Messages to a protected cousin aren't filtered, and a protected cousin's own messages pass when they go to you or to a trusted peer. |
| `trusted_peers` | slugs a protected cousin may talk to freely |
| `surfaces` | extra terms per surface, `chat` or `media`, under `add` |

A blocked `cousin-reply` or `cousin-chat send` sends nothing and exits 3,
naming the word. `COUSIN_FILTER_OVERRIDE=1` in the environment switches the
filter off for that command.

Shared-memory proposals have a check of their own that needs no file: a
proposal that names a private cousin (one whose `cousin.toml` says
`[memory] scope = "private"`, by slug or name, plus the `protected` slugs
here) is refused ([memory](memory.md#the-shared-tier)).
`COUSIN_FILTER_OVERRIDE` doesn't switch that one off.

## law.md

Markdown that every cousin gets at the top of its system prompt, as the
"Framework Law" section. It's never cut for length. The framework ships a
law (`templates/law.md`) and the supervisor writes it here on its first
start, once: an existing file is never overwritten, and a law you delete
stays deleted (the seed is recorded in `shared/audit.jsonl`, as the
[house rules](house-rules.md) are). Edit it to fit your install. Missing:
no law section; that's an install choice, so it doesn't mark a boot as
degraded. See [lifecycle](reference/lifecycle.md).

## worker-cmd

One line, for worker cousins (`[cousin] type = "worker"`): cousins with no
session that only run loops. When a worker's loop is due, the loops
daemon runs this command as a tracked job. `{prompt}` becomes the loop's
prompt and `{home}` the cousin's home.

```
/opt/worker/run-worker --home {home} {prompt}
```

Missing: the loop stays due and the daemon logs that this file is needed.
Nothing fires.

## Telegram

The Telegram bridge has no file in `config/` of its own. It's configured per
cousin in `cousin.toml` (below), and its bot token lives in a file under the
root that `[telegram] token_file` names, by convention
`config/telegram/<slug>.token` (mode 600). Keep it under `config/` so git
ignores it. Setup steps are in [telegram](telegram.md).

## Environment variables

| variable | meaning |
|---|---|
| `FRAMEWORK_ROOT` | the root, see above. The units set it. |
| `COUSIN_HOME` | the cousin a command acts for. Set in every runner's environment; set it yourself to use `cousin-memory`, `cousin-job` and friends from a plain shell. |
| `COUSIN_SLUG` | set by the framework for session hooks, chat hooks and the MCP server |
| `COUSIN_FILTER_OVERRIDE` | `1` switches the outbound filter off for one command |
| `COUSIN_SUPERVISED` | `1` in every process `cousin-supervisor` starts (with `PYTHONUNBUFFERED=1` and `FRAMEWORK_ROOT`); set by the [supervisor](glossary.md#supervisor), not by you. It is inherited by whatever those children launch in turn: on a bare host that includes the runners and the tmux kind's panes. Read by the console's restart route (beside systemd's `INVOCATION_ID`) and its supervisor-status route (`GET /api/system/supervisor`), both to report `supervised`; any non-empty value counts |
| `COUSIN_DEFAULT_RUNNER` | `sdk`, `tmux`, `opencode`, `embedded` or `fake`: the runner kind a new cousin gets when `cousin-spawn --runner` (or the console's `runner`) is not given, written to its `[agent] runner`. Unset or empty: `sdk`. Any other value is refused before anything is created |
| `COUSIN_DEFAULT_ACCOUNT` | the `[agent] account` a new runner cousin gets when `--account` is not given: `host` or one of `config/accounts.toml`'s (an unknown name is refused before anything is created). Used for every runner kind, and refused, also before anything is created, when the kind cannot run on it: a `claude-token` or `anthropic-key` account for a tmux cousin, anything but an `opencode` account for an opencode cousin, an `opencode` account for any other kind |
| `COUSIN_OPENCODE_BIN` | the `opencode` binary an opencode cousin's runner starts when its `[agent] opencode_bin` is not set. The default image sets it to its pinned binary, `/opt/opencode/bin/opencode` (also on its `PATH`); unset (the slim image, a bare host): `opencode` on `PATH`. `cousin-account login <name> --provider <id> --method <label>` reads it too and needs an absolute path there: a relative one is refused |
| `COUSIN_IMAGE_SRC` | read by the image's entrypoint only: where the framework sits in the image (default `/opt/framework`), the source of `templates/` and the `config/*.example` files. You do not set it in the image; it is there so the entrypoint can run on a host |
| `COUSIN_API_KEY_SECRET` | read by the image's entrypoint only: the file holding an Anthropic API key (default `/run/secrets/anthropic_api_key`, the compose secret `compose.api-key.yml` mounts). When it exists and is non-empty, each start copies it to `.secrets/accounts/api-key` (0600 in a 0700 directory) and appends `[accounts.api-key]` with `kind = "anthropic-key"` to `config/accounts.toml` when that file has no such table yet. An empty or unreadable file installs nothing and says so |
| `COUSIN_IN_CONTAINER` | `1` in the framework's image (its Dockerfile sets it), not set by you. Only exactly `1` counts. Read by the login lines for `host`: inside the image there is no host user to log in as and the hostname is the container's id, so the line names `docker compose exec framework cousin-account login host` on the Docker host instead of `claude auth login` on the host |
| `COUSIN_EMBEDDING_URL` | read by the image's entrypoint only, on each start: set and non-empty, with no `config/embedding.toml`, it writes that file with this `url`, `COUSIN_EMBEDDING_MODEL` as its `model` and `timeout_s = 120`. An existing file is never touched. `compose.yml` sets `http://embeddings:11434/api/embeddings`; `compose.own-ollama.yml` points it at your own Ollama, or sets it empty for keyword search only. Unset (a bare host, a plain `docker run`): nothing is written |
| `COUSIN_EMBEDDING_MODEL` | the `model` the entrypoint writes with `COUSIN_EMBEDDING_URL`. `compose.yml` sets `nomic-embed-text:v1.5`, the tag its `embeddings` service pulls |
| `COUSIN_POLICY_FILE` | set by an opencode cousin's runner for its `opencode serve`, not by you: the rendered policy file the plugin pack reads (`<data_dir>/cousin-policy.json`) |

## cousin.toml

Each cousin's own settings, at `cousins/<slug>/cousin.toml`. `cousin-spawn`
writes the first version; the console edits some keys in place. A cousin
exists when this file exists: there's no other registry.

What spawn writes:

```
[cousin]
slug = "wren"
name = "Wren"
role = "helps me around the house"

[operator]
name = "ana"

[agent]
runner = "sdk"
```

`[agent] runner` is always written: `--runner`, else
`COUSIN_DEFAULT_RUNNER`, else `sdk`. `account` is written when one is given
(`--account` or `COUSIN_DEFAULT_ACCOUNT`), and `model` and `effort` when
given, under `[agent]` too:

```
[agent]
runner = "sdk"
account = "metered"
```

`[cousin]`:

| key | default | meaning |
|---|---|---|
| `slug` | required | lowercase, 2 to 32 characters, starts with a letter |
| `name` | the slug, capitalised | display name |
| `role` | `""` | one line; the console shows and edits it |
| `type` | `"cousin"` | `"worker"` for a cousin with no session that only runs loops through `worker-cmd` |
| `peer_visible` | `true` | `false` takes it out of other cousins' peer list, and it sees no peers either |
| `hidden` | `false` | hides the card in the console unless "show hidden" is on |

`[operator]`:

| key | default | meaning |
|---|---|---|
| `name` | none | the person this cousin works for. None is a valid answer: no operator. |

`[heartbeat]`:

| key | default | meaning |
|---|---|---|
| `context_beat_seconds` | 3600 | how often the loops daemon sends the cousin a heartbeat. The console accepts 60 seconds to 30 days. |

`[memory]`:

| key | default | meaning |
|---|---|---|
| `scope` | `"private"` | `private` or `shared`: whether the cousin may propose memories to the shared tier. Every cousin reads the shared tier and keeps its private memory either way. The retired `both` is read as `shared` |
| `proactive_recall` | `true` | `false` stops the runner adding recall lines to the messages the cousin receives |
| `recall_keyword_only` | `false` | `true` lets keyword-only hits into recall lines when there's no embedding service |
| `review_batch` | `3` | when more than this many entries on authored topics were written since the review gate last looked (on the runner lane, after every turn), they are held for review, out of the memory views until kept (`cousin-memory review`) |
| `review_model` | the cousin's own model | the model the runner's review gate asks to keep or drop held entries (`sdk` and `opencode`, there as `<provider>/<model>`) |

`[chat_search]`:

| key | default | meaning |
|---|---|---|
| `operator_sees_persons` | `false` | `true` lets the cousin's chat search find `person:` and `channel:` [threads](glossary.md#thread) in operator, loop, schedule and system turns (and in a CLI search while no runner runs for the cousin). By default people's threads are private from the operator's turns, as the operator's are from theirs; a person's turn sees only that person's thread either way. Not a boolean: the search refuses to run ([memory](memory.md#who-sees-which-thread)) |

`[lifecycle]`:

| key | default | meaning |
|---|---|---|
| `flip_at` | the install's `default_flip_at` (`04:00`) | `"HH:MM"`. The loops daemon flips this cousin once a day at or after that time, unless its session started after that time that day (then the next day's time is its first) or its generation was idle with an unchanged prompt and tool list ([ceremony](ceremony.md#rollover-and-the-daily-flip)). `"never"` (or `"off"`, `"none"`, `"no"` or `""`, in any case) opts this cousin out. Leave it out and the install default applies, so a new cousin flips without being configured. `cousin-loops flips` prints the effective time and where it came from. |

`[[loops]]`, one table per loop:

| key | default | meaning |
|---|---|---|
| `name` | required | lowercase, starts with a letter, up to 32 characters, unique per cousin |
| `interval_seconds` | | every N seconds |
| `daily_at` | | `"HH:MM"` once a day |
| `cron` | | five-field cron |
| `days` | every day | with `daily_at`: three-letter weekdays, e.g. `["mon", "thu"]` |
| `prompt` | required | the text typed into the cousin when it fires |
| `enabled` | `true` | |
| `hidden` | `false` | hides it in the console's loops tab |
| `monitor` | none | a script file, relative to the cousin home. When the loop is due, the loops daemon runs it first. The prompt goes only when the script's output changed ([monitor loops](jobs-and-loops.md#monitor-loops)). It MUST stay inside the home. The cousin's `policy.toml` MUST let it run Bash on it: Bash not in `deny_tools` or `ask`, no `deny_bash_patterns` match on the path. It MUST be executable. Each run checks both. It runs with no arguments and no shell, so it is a path, never a command line |
| `monitor_timeout` | `60` | seconds the `monitor` script may run, 1 to 600; only with `monitor` |

Exactly one of `interval_seconds`, `daily_at` and `cron`. See
[jobs and loops](jobs-and-loops.md).

`[session]`:

| key | default | meaning |
|---|---|---|
| `start_hooks` | `[]` | commands `cousin-session start` runs, in order: each a string or `{name, cmd}` |
| `end_hooks` | `[]` | the same for `cousin-session end` |

`[telegram]`:

| key | default | meaning |
|---|---|---|
| `enabled` | off | must be `true` for the bridge to run |
| `token_file` | required | the bot token file, relative to the root |
| `operators` | required | `[{user_id = 123456, name = "ana"}]`. Only these Telegram users are served. |

The bridge refuses to start when any of these is missing. See [telegram](telegram.md).

`[export]`, read by `cousin-export` ([Move a cousin](operations.md#move-a-cousin)):

| key | default | meaning |
|---|---|---|
| `include` | `[]` | paths of the home to carry though they are left out by default, such as `["legacy"]`. A secret in them is still treated as one. |
| `exclude` | `[]` | paths of the home to leave out, such as `["chat/video"]`. It wins over `include`. |

A path may hold `*`. The command's `--include` and `--exclude` add to these.
A standby takes the same files.

`[standby]`, written by `cousin-standby setup` ([A standby](operations.md#a-standby)):

| key | default | meaning |
|---|---|---|
| `target` | required | an ssh destination, such as `"ana@shelf"`, that this host logs in to without a password |
| `folder` | `"~/cousins-standby"` | where the mirrors are kept there; not inside `root` |
| `root` | `"~/cousins-framework"` | the framework root there that a promote puts the cousin into |
| `every_minutes` | `15` | minutes between syncs, 5 to 10080 |
| `secrets` | `false` | `true` keeps the cousin's secrets there too, unencrypted, `0600` |
| `best_effort` | `false` | `true` for a machine that is not always on: while it is off, asleep or off the network, a failed sync is no [health](operations.md#health) fault until the copy there is a week old |

### [agent] runner

`runner` names the cousin's runner kind: `sdk` (the default a new cousin
gets), `tmux`, `opencode`, `embedded` (its model runs in [a program of
yours](reference/runners.md#the-embedded-kind)) or `fake`. `cousin-runner` builds that kind and
serves the cousin's [inbox](glossary.md#inbox); [runners](reference/runners.md)
compares the kinds. Chat, schedules, loops and meetings all reach a cousin the
same way: each producer hands its item to the delivery facade without waiting
and reads back `delivery.accepted(outcome, home)` (a durable inbox put is
acceptance: `delivered` or a runner's `queued` row, never a bare `failed`)
and, where it needs to know whether the cousin is up, `delivery.is_alive(home)`
(whether a runner holds the cousin's lock). The console serves a
runner cousin's chat from its `chat.db` and shows its reasoning stream, with an
interrupt and a say box ([console](console.md)); `cousin-watch` shows the same
stream in a terminal. The runner starts its
session with no settings files and `bypassPermissions`; `policy.toml`
(`deny_tools`, `deny_bash_patterns`, `ask`, `outbound_filter`) is what stands
in for a settings file's deny rules, read once at start and enforced by a
`PreToolUse` hook, and a malformed one is a config error, exit 2, naming the
key. `runner = "fake"` is for tests. `runner = "tmux"` runs the
host's interactive Claude Code in a tmux pane on the framework's own socket,
fed by the same inbox; it runs on `host` or a named `claude-login` account only
(`claude-token` and `anthropic-key` accounts are refused, exit 2), and the pane
starts from a fixed allowlist of the runner's environment (`HOME`, `PATH`,
`USER`, `LOGNAME`, `SHELL`, `SSH_AUTH_SOCK`, `XDG_RUNTIME_DIR`,
`DBUS_SESSION_BUS_ADDRESS`, `LANG`, `LOCALE_ARCHIVE`, `TZ`, `COLORTERM`,
`TMPDIR`, every `LC_*`) plus the names `[agent] env_allow` lists (a list of
variable names; a `CLAUDE*` or `ANTHROPIC*` name is refused, since those never
reach the pane, and so is a credential-shaped name, one `accounts.credential_name`
recognises). The in-pane launcher also sets `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`,
`DISABLE_AUTOUPDATER=1` and `COUSIN_PANE_PID` (its own pid, which the exec
chain makes the CLI's too, so the pane hook and a crash recovery know which
process is this cousin's), and refuses the CLI's print-mode flags (`-p`,
`--print`, `--output-format`, `--input-format`, `--strict-mcp-config`): the
tmux kind's contract is an interactive pane, never a one-shot call.

A cousin with no `runner`, a value that is not one of the five kinds, or a
`cousin.toml` that does not parse is refused, with one line that says why
(`delivery.lane_refusal`): every delivery to it is `failed`, it is never
alive, it is never flipped, and `cousin-runner` refuses it, exit 2 (unless
`--runner` names a kind and the file parses). See
[migrating](migrating.md) for moving such a cousin onto a runner.

With a runner, delivery puts a row in the cousin's inbox (`data/inbox.db`) and
pokes it. Without waiting it reports `queued`. Waiting, it reports `delivered`
when the runner closes the row inside the wait, `failed` when the row's turn
failed or the row could not be stored, and `queued` when the wait ran out (the
row is kept; do not send it again). `delivered` means the model RECEIVED the
item, not that it answered it: the rows of an interrupted turn are delivered.

`model` names the model the runner asks for, and `effort` its effort (`low`,
`medium`, `high`, `xhigh` or `max`; anything else is exit 2 at start). A runner
reads only `[agent]`: `[runtime]` (model, effort, auth) was the legacy tmux lane's
and is gone in 2.0.0 ([Removed in 2.0.0](#removed-in-200)).
`account` names the account the
cousin runs on, one of `config/accounts.toml`'s (see
[accounts.toml](#accountstoml)); with none, the cousin runs on `host`, the
host's default login. The account is the only source of credentials:
`cousin-runner` removes every auth and provider variable (the list is under
[accounts.toml](#accountstoml)) from its own environment before the session
starts, so nothing is inherited from the shell, and checks the account before it takes the cousin's lock (an
unknown account, or a secret file that is open to others or malformed, is
exit 2; a missing secret file is let through as a login to do, see
[accounts.toml](#accountstoml)). The terms risk of running a cousin on a login is the
user's: see [Claude logins and Anthropic's terms](terms-risk.md).

`cousin-spawn --runner sdk|fake|opencode|tmux|embedded [--account <name>]` (or the console's spawn
with `runner` and `account`) writes both keys when the cousin is created, and
`COUSIN_DEFAULT_RUNNER` / `COUSIN_DEFAULT_ACCOUNT` supply them when the flags
are left out (see [Environment variables](#environment-variables)); with
neither, the runner is `sdk` and no account is written.

`auto_start` (default `true`) says whether `cousin-supervisor` starts this
runner cousin by itself when it starts or rescans (see
[commands](commands.md)). `auto_start = false` leaves it down until
`cousin-supervisor start <slug>`; only a literal `false` opts out. This holds
for every runner kind, `tmux` included. A runtime stop (the
console's, `cousin-supervisor stop <slug>`) also keeps a runner cousin down
across a supervisor or container restart: it writes `<home>/run/held` (the
time and who asked), which the supervisor honours at every start and rescan,
and the next start removes it. `auto_start` is the lasting opt-out, the
marker the operator's last word.

`api_key_file` is deprecated: an implicit `anthropic-key` account named after
the cousin, whose secret file is this path (relative to the framework root),
read as strictly as any account secret (0600, in a 0700 directory). Move the
key to an account. `account` and `api_key_file` together is refused.

The runner waits at most 10 minutes for the next message of a turn (a stream
gone silent fails the turn) and puts no limit on a whole turn. These are
constructor defaults of the SDK runner (`idle_timeout_s`, `turn_timeout_s`),
not cousin.toml keys. While a call waits for your [approval](decisions.md#approvals)
the idle bound stands still; a `turn_timeout_s`, where one is set, keeps
running. After a result, a row written whose echo has not come
waits at most a minute (`carry_idle_s`, a class default): then it goes back
to the queue on a fresh client resuming the session, instead of failing.

`commit_attribution` overrides `config/harness.toml [agent]
commit_attribution` for this cousin alone (see the table
above): `false` turns off the CLI's own injected attribution on this
cousin's commits and PRs, whatever the install default says; `true` or
absent falls back to the install default (itself `true` when unset).

The resolved value composes into the SDK runner's `options()` (and
`validate_account`'s), and into the tmux kind's
`<home>/.claude/settings.json` (`apply_project_settings`), and rides
the runner's head `runner` stream event.

`thinking_display` overrides `config/harness.toml [agent]
thinking_display` for this cousin alone (see the table above). It reaches a
foreground subagent's thinking too, and a cousin on an `openrouter` account
keeps the CLI's own display whatever it says.

`connectors`, `bundled_skills` (`true` or `false`) and `tools_off` (a list of
tool names) override the same keys of `config/harness.toml [agent]` for this
cousin alone, `sdk` lane only (see the table above). An empty `tools_off`
gives a cousin back every tool the install leaves out. They are read when the
runner starts and stay as they are until it restarts, since each is part of
the cached prompt; the runner's head `runner` stream event says what they are
(`cli_extras`). A bad value is refused at runner start, exit 2.

`background_commands_after_s` and `background_tools_after_s` (`0`, or 5 to 600
seconds) override the same keys of `config/harness.toml [agent]` for this cousin
alone, `sdk` lane only. The agent CLI hands a message that comes mid-turn to the
model when every call of the running step is over, so these bound how long a
person waits behind one slow call; calls that run one after the other each have
their own limit. A command also moves when its own timeout runs out, two minutes
unless it asks for another, whatever the limit here: `background_commands_after_s`
only makes that sooner, and `0` leaves it at that. Give a cousin
`background_tools_after_s = 0` when one of its tools waits on purpose, such as one
that listens for a player. They set
`CLAUDE_CODE_AUTO_BACKGROUND_TIMEOUT_MS`, and `CLAUDE_AUTO_BACKGROUND_TASKS` with
`CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS`; the second of those also moves a foreground
subagent after the CLI's own two minutes. A background command ends with the
session, and the CLI stops one after 30 minutes: longer work belongs in a
[job](commands.md). The runner removes all three from the environment it was
started with, so only these keys decide. They are read when the runner starts
(`background_after` in its head `runner` event), and a bad value is refused there,
exit 2.

`rollover_at_tokens` (a whole number, unset by default; the console takes 50000
to 2000000) is the same limit in tokens, on the `sdk` and `opencode` lanes: the
runner rolls over once the context holds that many. Prefer it when the size matters: a
percentage is of the window the agent CLI counts against, which can be smaller
than the model's and can change with a CLI update. With both set, the first
one reached counts. The rollover's reason in the stream names both, as in
`context pressure 63%, 252,143 of 400,000 tokens`.

`rollover_at_percent` (number, default 80) applies to the `sdk`, `opencode` and
`embedded` lanes only; the `tmux` kind has no automatic context-pressure rollover (only
an explicit flip or the daily cadence moves it).
It is the context percentage at which
the runner rolls the cousin over at its next idle: it asks the model for its
handoff through the `handoff` tool, runs the `[session]` end hooks, starts a
new session on the same system prompt, then the start hooks, and sends the
state digest as the new session's first message. When the CLI reports its own
autocompact threshold, the runner also rolls over once the context is within
10,000 tokens of it, and an imminent compaction (the `PreCompact` hook) asks
for a rollover too. After a rollover, pressure waits until the percentage
drops 10 points below the threshold (with a limit in tokens, the tokens 10 %
below it too) or 5 turns pass, whichever comes first.
One pending rollover per cousin: a second request joins the first, except a
long or multi-line reason (a bequest), which is never merged away. A handoff
the model does not write within 5 minutes becomes an emergency handoff built
from the session transcript (the operator's last messages verbatim, then the
session's tail) and marked `degraded_state: true`; the generation still ends.

`reply_gate` (`true` or `false`, default `true`) applies to the `sdk`,
`opencode` and `embedded` lanes; the `tmux` lane has no reply gate. When a turn that answers
an operator or person [thread](glossary.md#thread) is about to end without a
successful `reply` on that thread, the runner sends the model back once, in
the same session and the same turn, with the reason: answer now with `reply`,
or end the turn again if no answer is due. The end after that always passes,
so the gate costs at most one more model step and never loops. On `sdk` the
send-back is the `Stop` hook's block; on `opencode` it is one more prompt sent
at the run's `session.idle`, and the turn's inbox rows close at the idle that
answers it, so a text-only answer still gets its chance to reach the chat
surface. Both lanes decide the same way (`hooks.unanswered_threads` in
`runner/hooks.py`). A `reply` that names no thread covers the turn only when
one operator or person thread is live; with two, each needs a reply naming it.
A failed `reply` and a subagent's reply do not count, and a reply sent before
a new prompt was taken in (a message folded into the running turn) does not
cover that prompt. This gate covers operator and person threads (`HUMAN_KINDS`
in `runner/hooks.py`); peers have their own, `peer_gate`, below. Each send-back is a `gate` event in the runner's
stream, with the payload `{"gate": "reply", "threads": [...]}`; on `opencode`
the send-back names the tool as that lane serves it (`cousin_reply`) and says
a call written out as text does nothing, and when the run's text held one
the payload adds `"written_call": true` (see
[runners](reference/runners.md#lane-differences-on-opencode)). `false` turns
the gate off. A value that is not `true` or `false` (a quoted `"false"`) is
refused at runner start, exit 2: `cousin-runner:
cousin.toml [agent] reply_gate must be true or false, got 'false'`.

`peer_gate` (`true` or `false`, default `true`, the same lanes) is the same
send-back for a turn on a peer cousin's message: a peer
[thread](glossary.md#thread) the turn answers gets no successful `send` to
that peer (`to` naming it), and the model is sent back once to answer with
`send` or end the turn again. The reason tells it not to send a thanks or an
acknowledgement back, so two cousins never trade them. A subagent's send does
not count, and a send made before a new message from that peer was folded in
does not cover it. The two gates share the one send-back: a turn that owes both
an operator and a peer gets one reason naming both, and one `gate` event per
gate, `{"gate": "reply", ...}` and `{"gate": "send", "threads": [...]}`. Each
key switches only its own gate. A value that is not `true` or `false` is
refused at runner start, exit 2, like `reply_gate`.

The runner records `usage` on every `result` event in its stream (the SDK's
own `ResultMessage.usage` dict: at least `input_tokens`, `output_tokens`,
`cache_creation_input_tokens` and `cache_read_input_tokens`; `None` when the
result carried none, as a failed turn's synthetic result does), so cache
behaviour (a second turn of the same session reading the prompt cache rather
than rebuilding it) is visible per turn, not only in aggregate.

A runner cousin's home also holds its own state, none of it hand-edited:
`data/sessions.db` is the transcript (the SDK's `SessionStore` protocol over
SQLite). Who owns it goes by the account's kind: an `anthropic-key` or
`claude-token` account resumes through the store, which the framework owns; a
`claude-login` account resumes through the CLI's own `--resume`, and the store
only mirrors its transcript. There is no retention on it yet. `data/usage.db` is the per-turn usage and cost table
`usage.record` writes (an `opencode` cousin's too, from the tokens its provider
reported and the cost opencode reported for them). `data/runner-session.json` is the session id (and
lane) to resume at the next start, with a hash of the system prompt and the
tools that session started with (`snapshot`): a resume whose prompt or tools
changed rolls over. `data/extract-cursor.json` is continuous
extraction's per-session cursor into the transcript. `data/generations/` is
one directory per past generation (`gen-0001`, ...), each a copy of
`STATUS.md` and `data/handoff.md` as they stood at that rollover.

A few other files in a cousin's home are configuration too:
`mcp-registry.toml` (its MCP tools), `.mcp.json` (its other MCP servers,
below), `chat-hooks.json` (patterns incoming chat
is matched against, see [chat](chat.md)) and `policy.toml` (below). A
`.secrets/api-key.env` left from 1.x is not configuration any more: the
last 1.x release's `cousin-migrate` read it once, to move the cousin's key
into an `anthropic-key` account, and nothing in 2.0.0 reads it.

### [agent] env_secrets

`env_secrets` (the `sdk` kind) lists secret variables of this cousin's own,
by name:

```toml
[agent]
env_secrets = ["LEDGER_KEY"]
```

Each name's value is the file `<home>/.secrets/env/<NAME>`: one line of
printable characters with no spaces, mode 0600, in a directory of mode
0700, both the runner's user's (the reader every secret file goes
through). The console writes it: the agent settings show one write-only
box per listed name (`POST /api/cousins/<slug>/env-secrets/<NAME>`,
[console API](reference/console-api.md)). Write the value first, then
list the name: a listed name with no value file is refused where it is
set, and the runner refuses to start without it (exit 2, naming the file).
A name the framework sets itself is refused: an account variable
(`ANTHROPIC_API_KEY` and the rest of `accounts.AUTH_VARS`), `CLAUDE*`,
`ANTHROPIC*`, `COUSIN_*`, `FRAMEWORK_ROOT`, `PLUGIN_DIR`, the process
basics (`PATH`, `HOME`, `TMPDIR` and the others the tmux pane always
gets, `LC_*`) and the ones that load code into a process (`LD_*`, `DYLD_*`,
`PYTHON*`, `NODE_OPTIONS`, `NODE_PATH`, `BASH_ENV`, `ENV`).

The runner reads every value at its start and adds it to the agent CLI's
environment, beside the account's variables, so a `${NAME}` in the
home's [`.mcp.json`](#mcpjson-the-runners-mcp-servers) reaches the server it names. The values
never enter the supervisor's environment, another cousin's runner or a
command line. The model's own commands inherit the CLI's environment, and
the model can read the files in its home: `env_secrets` keeps a secret out
of `.mcp.json` and away from every other cousin, not away from its own.
A changed value or list takes a restart.

### [agent] strict_harness

`config/harness.lock.toml` names the harness the framework is tested with:
the Agent SDK (`claude-agent-sdk`), the Claude Code CLI its wheel bundles,
the opencode release and the model ids. It ships with the code (the
checkout, or `/opt/framework` in the image) and is read from there, never
from an install's own `config/`; a version changes there in a release, not
on your host. At every start `cousin-runner` compares what its kind runs
with it, once:

| kind | what is read |
|---|---|
| `sdk` | the installed `claude-agent-sdk` (its package metadata) and the CLI its wheel bundles (the version the wheel records; nothing runs). An SDK that bundles no CLI: `claude --version` on PATH |
| `tmux` | `claude --version` on PATH, against the lock's CLI |
| `opencode` | `<binary> --version`, the binary being `[agent] opencode_bin`, else `COUSIN_OPENCODE_BIN`, else `opencode` on PATH |
| `fake` | nothing |

A binary gets 5 seconds to print its version. One that fails, prints none
or does not answer is an "unpinned CLI", a mismatch like any other, never a
silent pass.

The result is a `harness` [stream](glossary.md#stream) event right after the
head `runner` event, `{"kind", "ok", "level", "locked", "installed",
"problems", "message"}`, and the cousin's `harness:<slug>` row in the
[health record](operations.md#health). On a match `level` is `info` and the
message lists the versions. On a mismatch `level` is `warning`, the message
names both versions (`claude-agent-sdk: installed 0.2.170, locked 0.2.163`),
the same line goes to stderr, and the runner starts anyway.

`strict_harness` (`true` or `false`, default `false`; the `sdk`, `tmux` and
`opencode` lanes) turns that warning into a refusal: a mismatch is exit 2,
`cousin-runner: the harness is not the locked one (harness.lock.toml):
claude-agent-sdk: installed 0.2.170, locked 0.2.163; [agent] strict_harness
= true refuses it`, and the supervisor leaves the cousin down until the
versions match or the key is off. A missing lock refuses too. A value that
is not `true` or `false` is exit 2 at start, like `reply_gate`.

### [agent] dreaming

A background pass that consolidates the cousin's memory, off unless you turn
it on. What a pass does, its log and how to undo one are in
[memory](memory.md#dreaming).

| key | default | meaning |
|---|---|---|
| `dreaming` | `"off"` | `off`, `nightly` (once a day at `dreaming_at`) or `rollover` (after each new generation). Any other value, or a `cousin.toml` that will not parse, reads as `off`: a pass never starts on a guess. |
| `dreaming_at` | `"03:00"` | the host time of the nightly pass, `"HH:MM"` (24 h). A value that is not a time reads as `03:00`; the console refuses it. |

Both keys apply on every lane, are set on the console's agent panel, and
apply without a restart: the loops daemon reads them at every tick (30
seconds) and runs due passes one at a time, each in a child process of its
own, on the cousin's account. A worker (`type = "worker"`) never dreams.
`nightly` is due at or after `dreaming_at` when no pass has started that
day; any pass counts, one run from the console and one that failed
included. `rollover` is due once after each generation bump: the bump
writes `data/dream.request`, and the next tick runs a pass when that
request is newer than the last pass. The console's **dreaming** view runs a
pass on demand whatever the setting.

### [agent] upkeep_alarm_percent

| key | default | meaning |
|---|---|---|
| `upkeep_alarm_percent` | `0` | `0` is off. A percent, 0-100: once an hour the loops daemon measures the cousin's last 7 days (`cousin-upkeep`), and when upkeep plus its own schedules and job notices is more than this share of a spend of at least $1, the `upkeep:<slug>` health row fails with the numbers. The `sdk`, `opencode`, `embedded` and `fake` lanes (the ones that write `usage.db`). Read from `cousin.toml` at each check, so a change needs no restart. Between two checks a failing row shows "not seen since" in `cousin-health`: that is the hourly cadence, not a check that stopped. The console's Tokens page marks a cousin over its alarm on its 7-day view (the alarm's own window). |

### [agent] daily_cost_cap_usd

A cap on what a cousin spends in a UTC day, in US dollars, off unless you
set it.

| key | default | meaning |
|---|---|---|
| `daily_cost_cap_usd` | `0` | US dollars a UTC day; `0` is off. A number, `0` or more (the console refuses anything else); a value in `cousin.toml` that is not one reads as off, and the cousin's `cap:<slug>` health row says why. The `sdk`, `opencode`, `embedded` and `fake` lanes. |

The measure is the sum of `cost_usd` over the day's rows of the cousin's
`data/usage.db`, the same figure the console's tokens view shows per day. On
a login (a subscription account) it is the API-equivalent price the Agent
SDK reports, not a bill, and it is the measure all the same; on an API key
it is the API's figure, and on `opencode` the cost opencode reports for the
tokens its provider counted. Not counted: a dreaming pass and any other side
session that writes no `usage.db` row. The `tmux` kind writes no `usage.db`
(its pane's transcripts carry tokens, no dollars), so it has nothing to
measure against and does not read the key.

The runner reads the key at every turn start, from `cousin.toml` as it is
then, so a change applies to the next turn without a restart. Before a turn
starts, with the cap set:

- under the cap the turn runs, and the cousin's `cap:<slug>` row in the
  [health record](operations.md#health) is ok;
- at or over it, a turn whose first message is on an operator or person
  thread (`operator:<name>`, `person:<name>`) runs all the same. Its message
  carries one runner note, on a line of its own under the text (`[runner]
  daily cost cap reached: $4.10 of $4.00 today (UTC); this turn runs because
  a person sent it.`), and the stream gets a `cap` event, `{"limit", "spent",
  "over": true, "allowed": "person", "inbox_id", "thread_id"}`;
- at or over it, any other turn (a loop, a peer, a schedule, a meeting, a
  system row) does not start. Its message is closed `failed` with the detail
  `daily cost cap reached: spent $4.10 of $4.00 today (UTC)` (a peer that
  waited reads that), the stream gets a `cap` event with `"refused": true`,
  and `cap:<slug>` is failing with the same line. The first refusal of a
  UTC day writes `data/cost-cap.json` (`{"day", "slug", "limit", "spent",
  "since"}`), which the [Telegram bridge](#telegram) sends to the operators
  once, that day.

The cap is decided on a turn's first message: a message folded into a turn
already running is never refused. A flip, the boot digest a new session
starts with, and an interrupt are never refused. The day turns at 00:00
UTC, and with it the measure.

### [agent.sessions]

Side sessions: a [thread](glossary.md#thread) kind that gets a session of its own, beside the
primary. Every kind not named stays in the primary session, which is also
the default with no table at all.

```toml
[agent.sessions]
peer = "own"        # peer chat is answered in a session of its own
person = "own"
meeting = "primary"
```

Keys are thread kinds (`person`, `peer`, `meeting`, `loop`, `schedule`);
values are `"primary"` or `"own"`. `operator` and `system` cannot be `"own"`:
the generation's work arrives on operator threads, and the system thread
carries the rollover, the state digest and the memory proposals. An unknown
kind, another value, or either of those two as `"own"` is a configuration
error: `cousin-runner` exits 2 naming it. `runner = "sdk"` and
`runner = "opencode"` have side sessions; any other kind with a thread kind
mapped to `"own"` is refused the same way (exit 2, `side sessions need runner =
"sdk" or "opencode"`), before the runner starts.

A kind mapped to `"own"` gets one side session for all its threads, in the
same `cousin-runner` process: the same system prompt, tools and working
directory as the primary (so the cached prompt prefix is shared), the same
memory, and its own context. It answers while the primary is busy: a peer
is not kept waiting behind a long operator task. The `handoff` tool is
refused in a side session; it never proposes memories and never runs the
`[session]` hooks; the rest (leaving STATUS.md and the generation to the
primary) is the side digest's instruction, not a guard. Its first turn
carries that digest as context: which session it is, the primary's state
and the kinds of threads it is on, the cousin's last activity note, then the
state digest, whose layers every session shares. It never carries a row's
words, a sender or a thread key from the primary's live turn. A side
session's `activity` note is written as `[<kind> session] ...`. It starts
over, with a fresh digest, at the context pressure `rollover_at_percent` or
`rollover_at_tokens` sets and whenever the primary moves to a new generation. Its session id is
kept in `data/runner-session-<kind>.json` and its event stream in
`data/stream/sdk-<kind>-<id>.jsonl` (`opencode-<kind>-<id>.jsonl`), headed by a `side_session` event, never
by the `runner` event that heads the primary's stream. A side session that
fails (its CLI does not start, a reconnect fails) is restarted inside the
same `cousin-runner` after a backoff; the primary and its running turn are
never stopped for it. A side session is not interruptible from the console:
an interrupt reaches the primary's live turn only. Each side
session is one more agent CLI process: measured at 300 to 480 MB of
resident memory per interactive CLI on the reference host.

On `opencode` each side session is one more `opencode serve`, measured at
about 500 MB resident. It runs on the cousin's one account: the same
`auth.json`, session store and shell home, with files of its own beside the
primary's (`opencode-<kind>.runner.json`, `cousin-policy-<kind>.json`,
`opencode-<kind>.pid`). It starts after the primary's server and loads the
skills that one exported, so a changed set comes with the runner's next start.

### [agent] on the opencode lane

`runner = "opencode"` puts the cousin on `cousin-runner` with opencode as its
agent loop (`OpencodeRunner`) instead of the Claude Agent SDK: the
same inbox, event stream, tools, policy and memory. It runs on a
`kind = "opencode"` account (see [accounts.toml](#accountstoml)) and these
`[agent]` keys. How the kinds compare, the per-runner contract table and
what this lane does not do yet are in [runners](reference/runners.md).

| key | default | meaning |
|---|---|---|
| `model` | required | `"<provider>/<model>"`, on a provider the account reaches: one of its `providers`, or `local/<endpoint_model>` for an `endpoint` account. No default: without it the runner refuses to start (exit 2), because opencode would otherwise pick a model from whatever provider it can reach |
| `small_model` | `model` | the model opencode uses for its own small calls (session titles); the same rules |
| `opencode_bin` | `COUSIN_OPENCODE_BIN`, else `opencode` on `PATH` | the `opencode` binary |
| `opencode_models_fetch` | `true` | `false` sets `OPENCODE_DISABLE_MODELS_FETCH=1`: opencode then does not fetch the models.dev catalog at start (an outbound request that carries no credential) |
| `shell_env` | `[]` | variable names the model's shell gets from the runner's own environment (for example `["SSH_AUTH_SOCK"]`), beside `USER` and `LOGNAME`. Not `HOME`, `XDG_*`, `OPENCODE_*`, a known credential, or a name shaped like one (`*SECRET*`, `*_PASSWORD`, `*_KEY`, `*_TOKEN`): exit 2 |

The runner starts one `opencode serve` on `127.0.0.1` with a fresh password,
in the cousin's home, with `HOME` and the four XDG directories in the
account's data dir. Its environment is an allowlist: `PATH`, `LANG`,
`LANGUAGE`, `LC_*`, `TZ`, `SSL_CERT_FILE`, `SSL_CERT_DIR`, the cousin's
`COUSIN_HOME` and `FRAMEWORK_ROOT`, `COUSIN_POLICY_FILE` (the plugin's policy
file), and the runner's own switches; nothing
else (no `OPENCODE_*` of the shell, no `*_API_KEY`) reaches it. The config
it reads is rendered at every start into `<data_dir>/opencode.runner.json`
(mode 0600): opencode's own hosted provider
disabled (unless the account names `opencode`), the model and small model above, `permission` allow-all (the
cousin's `policy.toml` is the policy), the plugin pack, and one MCP server,
the runner's own on loopback behind a per-start token, through which the
model reaches the framework's tools as `cousin_<tool>`.

opencode merges other config sources over that file. Measured on 1.18.31,
with the project config switched off: it merges `opencode.json` from its
global config dir, `<data_dir>/config/opencode/`, and from
`<data_dir>/.opencode/` (the account's `HOME`), and it loads plugins and
custom tools from the `plugin(s)/` and `tool(s)/` dirs there; it does not
read `.opencode/` or `opencode.json` in the cousin's home. So a runner
refuses to start (exit 2 when found at start-up, exit 3 at a restart) while
any of these exist: anything in `<data_dir>/config/opencode/` other than
opencode's own `.gitignore` and the plugin library below (`node_modules` and
a `package-lock.json` whose root names that library only), `<data_dir>/.opencode`,
or `<home>/.opencode`. The message names each path: remove it. After the
server starts, the runner reads the config opencode actually runs with
(`GET /config`) and runs no turn unless it holds exactly the plugin pack,
exactly the one MCP server, no provider beyond the account's, the models
`cousin.toml` names, and nothing the bridge guard refuses. It makes all
of these checks again (and reads `auth.json` again) before every turn,
because opencode can take a new plugin or provider while it runs
(`PATCH /global/config`, measured on 1.18.31): at the first mismatch the
row goes back to the queue and the runner gives up (exit 3), so its restart
reports the cause. A system-wide
managed config opencode may also read is outside the cousin's reach and is
checked the same way, through that effective config.

The model's shell does not get the server's environment as it is. opencode
merges the plugin pack's `shell.env` answer over it, so the runner has the
plugin set `HOME` to the cousin's home (not the account's data dir, where
`auth.json` and the rendered config live), set the four XDG variables,
`OPENCODE_SERVER_PASSWORD` and `OPENCODE_CONFIG` empty, and pass `USER`,
`LOGNAME` and the names `[agent] shell_env` lists (from the runner's own
environment, where set; `SSH_AUTH_SOCK` for work over ssh). Measured on
1.18.31 with a real `bash` call.

The server dies with its runner: it is started with a death signal
(`PR_SET_PDEATHSIG`, SIGKILL), so a runner killed without its teardown (the
supervisor's escalation, the OOM killer, a crash) takes it along. What the model runs
does not die with it by itself: opencode 1.18.31 starts the model's shell in
a session of its own, outside the server's process group, and ends it on a
normal stop but not when it is killed (measured). So every server start
carries a random marker in its environment (`COUSIN_OPENCODE_START`), which
everything it starts inherits; a stop kills the server's group and then
every process of the user carrying that marker. The runner also writes
`<data_dir>/opencode.pid` (the pid, its process group, its start time, the
boot and the marker) and, at its next start, kills what a runner killed
without its teardown left behind: the server's group when that pid is still
`opencode serve` with the same start time in the same boot, then everything
carrying its marker, the model's detached commands included. A recycled pid
or a file from another boot kills nothing; the system stream says
`opencode_leftover` with the pids when it killed any. So everything the
model starts from its shell dies at every stop or restart of its runner, a
service it detached and another cousin's runner it launched included (a
flip is not a stop: the rollover opens a new session on the same server, so
they keep running through it): start anything meant to outlive a turn outside the cousin (the
exceptions, a process that drops the marker, are in
[runners](reference/runners.md#known-gaps)). With any plugin
configured, opencode would first install its plugin library from npm into
its config dir and load no plugin until that ends (a network fetch, and a
start that hangs offline); the pack imports nothing, so the runner marks
the library present (`<data_dir>/config/opencode/node_modules` and
`package-lock.json`, an existing lock merged) and opencode installs
nothing. A config or an
environment that names the Claude-subscription bridge is refused before
anything starts. The runner checks that opencode reports that MCP server
connected before its first turn; when it does not, no turn runs (the runner
gives up, exit 3). The composed system prompt goes with every prompt;
opencode appends it to its own agent prompt.

The cousin's `policy.toml` is enforced by the plugin pack,
`plugins/opencode/cousin-policy.js` (see
[policy.toml on the opencode lane](#policytoml-on-the-opencode-lane)): the
runner renders the policy into `<data_dir>/cousin-policy.json` (mode 0600)
at every start and refuses to run turns (exit 3) until opencode's config
lists the plugin and the plugin has acknowledged this start's file
(`<data_dir>/cousin-policy.ack.json`). The listing alone proves nothing:
opencode lists a configured plugin even when it failed to load. The runner
records from opencode's event stream what the SDK lane's hooks record: each
tool call, with its arguments, as an activity line, a `task` call (opencode's
subagent tool) as a `subagent` job, a session checkpoint at the end of every
turn, and on `session.compacted` the pre-compact checkpoint and a rollover
at the next turn boundary. opencode sends `session.compacted` once the
compaction is done, so that checkpoint is taken after it, where the SDK's
`PreCompact` hook fires before: it records the state the compaction left, not
the transcript it summarised. opencode then goes on under a message it writes
itself, and what the model does there still counts for the same turn. A
subagent's own tool calls (in its child session) are vetoed by the plugin and
recorded like the cousin's, with its session as `agent_id`; its `reply` must
name the thread, as on the SDK lane.

An operator's or a person's chat message is sent with [recall](memory.md) and
the [skills hint](reference/skills.md#the-per-turn-hint) in the envelope's
context block, as the SDK lane's prompt hook adds them: at most 4 seconds, and
without them when they are late.

An image in a message goes to the model as a picture. When opencode cannot decode
it, or the prompt fails before the model did anything, the runner takes the
picture out of the session (opencode sends a session's pictures again with every
prompt, so a refused one would fail them all) and sends the message once more
without it, with the reason in the text; the stream says `pictures_left_out`. A
message that waited in the same run goes again too. One that does not go again
(an earlier, interrupted one) loses its picture and keeps its words (`again`
false).

`[agent] effort` goes with each prompt as opencode's `variant`, when the model
has a level of that name (`GET /config/providers` lists them; a model with no
reasoning, and a local endpoint's, has none). opencode drops a level it does not
know without a word, so the runner sends none then and the stream says so once per
start (`effort_off`, with the levels there are).

A restart resumes the session
recorded in `data/runner-session.json` (lane `opencode`) while opencode
still holds it; otherwise a new session starts, with the state digest as its
first message when there is state to carry.

A rollover is the SDK lane's: the handoff is asked for in the old session
(the model calls `cousin_handoff`), then a new opencode session starts,
with the state digest as its first message; the old session stays in
opencode's store. Context pressure is the last answer's tokens against the
model's context limit as opencode reports it (`GET /config/providers`),
against `rollover_at_percent`, and those tokens against `rollover_at_tokens`
when it is set. For a model opencode reports no limit for, only
`rollover_at_tokens` applies; without it there is no pressure rollover (the
stream says so once), only the daily cadence. A local endpoint model has a limit only when its account names
`endpoint_context`. `cousin-spawn --runner opencode` writes no model: add `model` (and
the account) before the first start, or the runner refuses it.

### .mcp.json (the runner's MCP servers)

A runner cousin gets its own tools from the in-process `cousin` server, and
the claude.ai connectors from its login unless `[agent] connectors` is off. Any other MCP server (a local
stdio server, an HTTP one such as Home Assistant's) goes in `<home>/.mcp.json`,
in the format Claude Code uses:

```json
{
  "mcpServers": {
    "notes": {"command": "/opt/notes-mcp", "args": ["--root", "/srv/notes"],
              "env": {"NOTES_TOKEN": "${NOTES_TOKEN}"}},
    "ha": {"type": "http", "url": "${HA_URL:-http://ha.lan:8123}/api/mcp",
           "headers": {"Authorization": "Bearer ${HA_TOKEN}"}}
  }
}
```

A stdio server takes `command`, `args` and `env` (`"type": "stdio"` may be
left out); an `http` or `sse` server takes `url` and `headers`. A key the
SDK's server config does not have (such as `headersHelper`) is dropped, and
the event below names it. The runner starts its session with no settings
files, so the CLI never reads this file itself: the runner reads it and
passes each server beside `cousin`, ordered by name, so the same file gives
the same tool list at every start.

- **`cousin` is reserved.** An entry named `cousin` is skipped, never
  started beside the runner's own server. That is the entry `cousin-spawn`
  writes for the tmux kind's `cousin-mcp`, so a migrated cousin's file is
  left as it is.
- **`${VAR}` and `${VAR:-default}`** work as in Claude Code, in `command`,
  `args`, `env` values, `url` and `headers` values. The runner passes them
  through unexpanded and the agent CLI expands them from its own
  environment, which is the runner's (the supervisor's or `cousin-runner`'s,
  not your shell's). The runner hands the servers to the CLI in a private
  file (`data/run/mcp-config.json`, mode 0600 in a 0700 directory, a side
  session's `mcp-config-<kind>.json`), named by `--mcp-config`, never inline
  on the CLI's command line, which the host's users can read; it is
  rewritten at every start and removed when the runner stops. Still keep
  the secret in the runner's environment (one cousin's own: its
  [`[agent] env_secrets`](#agent-env_secrets)) and only its `${NAME}` in
  `.mcp.json`: the file is plain text the model can read and edit, and a
  stdio server's `args` (expanded) are on that server's own command line.
  A variable that is unset and has no default skips that server, and the
  event names the variable. A reference to an account variable (`ANTHROPIC_API_KEY`,
  `CLAUDE_CODE_OAUTH_TOKEN` and the rest of the list under
  [accounts.toml](#accountstoml)) skips its server even with a default: the
  CLI's environment holds the cousin's own credential under those names,
  and a server is never handed it.
- **Never fatal.** A file that does not parse, or an entry that is not one of
  the three shapes (an unknown `type`, a missing `command` or `url`, a
  non-string value), is skipped; the cousin still starts with `cousin`.
- **One event.** At the first connect the stream gets an `mcp_config` event
  with each loaded server's name and type and each skipped entry's name and
  reason; no event when there is no file.
- **Deferred, not always loaded.** The `cousin` tools are always in the
  prompt; a user server's tools are deferred behind the CLI's tool search,
  so a large or changing tool list costs no prompt bytes (and moves no
  cached prefix) until the model looks one up. The contract says only that
  such servers may be present and that their tools are named
  `mcp__<server>__<tool>`.
- **policy.toml applies.** Their tools pass the same `PreToolUse` hook as
  any other: `deny_tools = ["mcp__ha__*"]` denies a whole server,
  `"mcp__ha__call_service"` one tool, and `ask` works the same way.
  `deny_bash_patterns` looks at a user server's tool too, when its input
  carries a `command` string.
- **When a change lands.** The file is read once per runner; a reconnect or
  a rollover offers the same set. Restart the runner (or wait for its next
  start) to pick up a change.

### [plugins] (a cousin's plugins)

```toml
[plugins]
enabled = ["clock"]
```

The [plugins](plugins.md) this cousin uses, by name, from the install's
[`config/plugins.toml`](#pluginstoml). The only key; a name the install does
not have (or disables) is skipped and named in the cousin's `mcp_config`
event. Read by the runner at start: a change needs a restart. The console's
inspector writes it (`POST /api/cousins/<slug>/plugins`). A plugin's own
per-cousin settings live in its own file; the framework never reads them.

### [skills] (a cousin's skill repositories)

```toml
[skills]
repos = ["personal", "work"]
```

The skill repositories this cousin loads from, of `personal`, `work` and
`private`; the default is `["personal"]`. It loads `shared/` from `personal`
and its own folder from each, never another cousin's, and a draft can only
be approved into one of them. A name outside the three loads nothing and the
runner says so. Read at start. See [skills](reference/skills.md).

### [plain_language] (a cousin's reply check)

```toml
[plain_language]
reply = "note"      # "off", "note" or "fix"
```

What the cousin's `reply` and `send` tools do with the
[plain-language check](plain-language.md#the-reply-modes): nothing, add the
findings to the tool's result, or fix the em dashes first and add the rest.
Unset: the install's `reply_default`. Read at each reply, so it applies
without a restart. The inspector's cousin settings and the Language page
write it.

### policy.toml

`<home>/policy.toml`, read once when the runner starts and enforced by a
`PreToolUse` hook with no matcher (the CLI never consults `can_use_tool` under
`bypassPermissions`, so this is where a runner cousin's deny rules live
instead of a settings file's). The hook fires for every tool call of the
session, including the calls a subagent makes inside its own turn (the hook
input then carries `agent_id`), so a deny reaches a subagent too. Six keys,
all optional:

| key | default | meaning |
|---|---|---|
| `deny_tools` | `[]` | tool names the model may never call; exact name or a `prefix*`. To deny subagents, list both `Task` and `Agent` (the tool's older and newer names) |
| `deny_bash_patterns` | `[]` | regexes checked against the `command` string of any tool whose input carries one (`Bash`, `PowerShell`, `Monitor`, any other); never against a command a tool builds on the far side (an MCP server that shells out). The cousin's own `mcp__cousin__*` tools are skipped: their `command` is a verb such as `add` or `pass`, not a command line |
| `ask` | `[]` | tools that need your approval, exact name or a `prefix*`. On the `sdk` lane each call waits for your answer in the cousin's chat in the console (approve once, deny, approve and remember) and runs only if you approve; see [approvals](decisions.md#approvals). On `opencode` the policy plugin denies an `ask` tool with a reason that says approvals need the `sdk` runner; on `tmux` the tool is in the pane's `permissions.deny`, so the agent CLI refuses it with its own message. Only a logged-in console user can answer an approval |
| `ask_timeout_s` | `900` | seconds an `ask` call waits for your answer before it is denied; a whole number from 10 to 3600 |
| `standing_approval_days` | `30` | days a standing approval ("approve and remember") holds; a whole number from 1 to 365 |
| `outbound_filter` | `true` | whether `reply` and `send` cross `config/outbound-filter.json` |

Two failure modes: the file absent means every tool is allowed, said once in
the event stream at start (`no policy.toml: every tool allowed`); the file
present but malformed (bad TOML, an unknown key, a non-list value, an
uncompilable regex) stops the runner at start, exit 2, naming the key. See
`templates/policy.toml.example` for a documented starting point.

Before any of the file's patterns, the framework applies its own command
rules, with or without a policy.toml, on the `sdk` kind (both sessions) and
the `opencode` kind; the `tmux` pane does not get them (its gaps are in
[runners](reference/runners.md)). A repository's git hooks are its gate, so
these are denied, the reason starting `framework:`: `git commit` or `git
push` with `--no-verify` or a prefix of it, `git commit -n` alone or bundled
(`-an`), setting `core.hooksPath` in any case or quoting (`git config
--get` reads it fine), `GIT_CONFIG_*` in the environment, `SKIP=` and
`HUSKY=`, and changing a file under `.git/hooks`. A policy.toml cannot turn
them off. A commit message that only mentions a flag is refused too; write
it to a file and use `git commit -F`.

They are a speed bump against an honest mistake, not a wall: an alias, a
variable holding the flag or a script spells the same thing. The gate that
holds is the remote's: required CI checks and branch protection.

What it is and is not:

- The patterns are a guardrail, not a sandbox. They stop a command line you
  can name; the same effect can be spelled another way (a script, another
  interpreter, an editor tool). When the risk is the tool, deny the tool.
- The file lives in the home it governs, so the model can rewrite it. On
  the `sdk` lane a rewrite only ever tightens the live session: what it adds
  is enforced from the next prompt, and what it removes waits for the next
  runner start, so a model cannot loosen its own rules by editing the file
  (see [Config changed under a live session](#config-changed-under-a-live-session)).
  An operator who needs it immutable makes it read-only to the cousin's user,
  or owns it.
- The CLI runs every `PreToolUse` callback that matches a call concurrently,
  and a deny from any of them wins; the order of the callbacks sequences
  nothing. The recorder (a subagent's or a background shell's job row) checks
  the policy itself and records nothing for a call the policy denies; for a
  call it asks about, it waits for the same answer and records the call only
  if you approve it.
- The Agent SDK gives a hook matcher 60 seconds unless told otherwise (its
  documented default). The runner sets both of its `PreToolUse` matchers to
  `ask_timeout_s` plus 60 seconds, so a call that waits for you is ended by
  the runner's own deadline (a deny with a reason), never cut by the CLI's.
  Checked live against SDK 0.2.180 and CLI 2.1.321: a
  callback that took 120 seconds under a 300-second matcher timeout was
  waited for, and its command ran. An interrupt while a callback waits
  cancels the callback and ends the turn with the call refused; the runner
  also ends its own wait on an interrupt, so it does not rely on that. A
  deny's reason reaches the model as the tool's error.
- Beside policy.toml, two rules are built in, both for a subagent only (a
  call whose hook input carries `agent_id`), and both checked before the
  file:
  - the [memory perimeter](memory.md#the-perimeter): a write to the
    install's `config/law.md`, a cousin's committed `self-portrait.md` or a
    canonical `shared/<name>.md` is denied (`memory perimeter: <tool> may not write <path>: <why>`); reads
    pass, and Bash is checked on its write targets, best-effort;
  - a `reply` that names no `thread` is denied ("a subagent must name the
    thread it answers"), because the turn's implicit thread belongs to the
    turn the subagent runs in, not to the subagent.

#### policy.toml on the opencode lane

On `runner = "opencode"` the same file is enforced by the plugin pack
(`plugins/opencode/cousin-policy.js`, loaded by the config the runner
renders), in opencode's `tool.execute.before`: a denied call becomes a tool
error the model reads (`denied by policy: <reason>`) and the turn goes on,
as on the SDK lane. The decisions are `Policy.decide`'s, with these lane
differences:

- Tool names are written the SDK lane's way on both lanes. The plugin maps
  opencode's names before matching: `bash` `Bash`, `read` `Read`, `write`
  `Write`, `edit` `Edit`, `glob` `Glob`, `grep` `Grep`, `task` `Agent` (the
  subagent tool), `webfetch` `WebFetch`, `websearch` `WebSearch`,
  `todowrite` `TodoWrite`, `skill` `Skill`, and the framework's
  `cousin_<tool>` `mcp__cousin__<tool>`. A tool only opencode has keeps its
  own name (`apply_patch` edits files: deny it by that name if `Edit` and
  `Write` are denied; a [known gap](reference/runners.md#known-gaps)).
- `deny_bash_patterns` run as JavaScript regular expressions (with the `u`
  flag). A pattern Python accepts and JavaScript does not (`(?P<name>...)`,
  `(?i)`, `\A`, `\Z`) makes the plugin deny every call that carries a
  command; the runner says which pattern at start. Write patterns in the
  common subset.
- The policy file is read once, when opencode loads the plugin: a rewrite of
  `policy.toml` applies at the next start. The SDK lane's live tightening
  and its change note do not reach this lane.
- opencode's own permission config is allow-all and any interactive ask it
  still raises is rejected at once (an `error` event), so a turn never waits.
- `ask` is a deny on this lane, with a reason that says approvals need the
  `sdk` runner. `ask_timeout_s` and `standing_approval_days` are read but
  have no effect here.
- The subagent `reply` rule and the memory perimeter above are not
  enforced on this lane.

### Config changed under a live session

The runner reads `config/law.md`, `policy.toml`, `cousin.toml` and
`.mcp.json` when it starts, and the system prompt stays as it was for the
whole generation. On the `sdk` lane the runner also keeps the text of those
four files as the session started, and at each submitted prompt compares
them. When one changed, that prompt's context gets one runner note, ahead of
recall, and the stream gets a `config_change` event naming the files:

```
[runner] configuration changed since this session started:
- policy.toml changed. In force now: deny_bash_patterns: git\s+push. Removed, but still enforced until the next runner start (a session never loosens its own policy): deny_tools: WebFetch.
- cousin.toml changed. It is read when the runner starts: a restart applies it, and until then this session runs on the old file.
```

- **`config/law.md`.** The note carries the change as a unified diff (at most
  60 lines and 3000 characters, then a pointer to the file). The system
  prompt keeps the old text until the next generation; where the two
  differ, the new text wins. A removed law is said too: the next generation
  boots without one.
- **`policy.toml`.** The live session moves to the union of the policy it
  has and the new file, never less. What the edit adds to `deny_tools`,
  `deny_bash_patterns` or `ask` is enforced from that prompt. What it removes
  stays enforced until the next runner start. A new `ask_timeout_s` or
  `standing_approval_days` waits for the next start too (the hooks' own
  timeout is set when the session connects). An addition that would deny
  `mcp__cousin__handoff` is left out, and the note says so (the console
  refuses that edit too). `outbound_filter` is never switched off live. A
  file that no longer parses leaves the session on the policy it has, and the
  note says the next runner start will refuse it until it is fixed. The
  tightened policy is the runner's, not the session's: it holds across a
  rollover or a reconnect of the same runner, and `reply` and `send` read
  the same `outbound_filter`.
- **`cousin.toml` and `.mcp.json`.** Read at start only: the note says a
  restart applies them. The exception is a `cousin.toml` change that only
  touches keys that apply without a restart (`[agent] dreaming`,
  `dreaming_at`, `daily_cost_cap_usd` and `upkeep_alarm_percent`): the note names them and says
  they already apply.

Each change is said once per runner: the next prompt, and the next session
after a rollover, compare against what the last check saw. A rollover's new
session is composed from the files as they are now, so it boots with the new
law. A check that fails is a `hook` error event, and recall still runs. The
`opencode` and `tmux` lanes have no change note and no live tightening.
