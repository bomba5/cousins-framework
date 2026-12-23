# Operations

Running an install day to day: what each service does, where the logs are,
backups, the weekly sweep, upgrades, and what to check when something looks
wrong. It assumes you've done [install](install.md). The first section is the
Docker install; the rest is a bare host, where the same pieces run as systemd
units.

## The container

**What runs.** One container, `framework`, whose main process is
`cousin-supervisor` (the entrypoint prepares the volume, then hands over to
it). The [supervisor](glossary.md#supervisor) starts the console, the loops daemon, one
`cousin-runner` per [runner](glossary.md#runner) [cousin](glossary.md#cousin) and, for a cousin with `[telegram]` enabled,
its Telegram bridge (`telegram:<slug>`) and each enabled [plugin](plugins.md)'s
service (`plugin:<name>`), restarts a child that exits (backing
off up to 60 seconds), and stops them in order when the container stops: the
bridges, then the runners, each given 35 seconds to finish its [turn](glossary.md#turn), then the
plugin services, then the loops daemon, then the console. compose waits 45 seconds before it kills anything
(`stop_grace_period`). A `tmux`-kind cousin needs a bare host: the image has
no tmux. See each child:

```
docker compose exec framework cousin-supervisor status
docker compose exec framework cousin-supervisor stop wren     # held down until start
docker compose exec framework cousin-supervisor start wren    # lifts the hold
docker compose exec framework cousin-supervisor start --name loops
docker compose exec framework cousin-supervisor reload        # rescan cousins/
```

A runner cousin starts with the container unless its `cousin.toml` says
`[agent] auto_start = false` or a stop holds it. Its Telegram bridge, when
`[telegram]` is enabled and complete, starts after it and is stopped and held
with it; a config the bridge would refuse is one `supervisor:` line with the
reason and no child, and `reload` picks up a change. A stop of a runner cousin
(`cousin-supervisor stop` or the console's stop button) writes
`cousins/<slug>/run/held`, with the time and who asked, and the hold lasts
until `start`: across `docker compose restart`, `down` and `up`, an upgrade or
a reboot. `stop` answers once the
runner is down (it finishes its turn first, up to 35 seconds); `stop
--no-wait` answers at once. The console's stop button does not wait either:
it answers 202 `stopping` and the fleet row shows when the runner is down;
its restart button answers 202 too and starts the runner again once it is
down. A child that exits five times inside a minute is `failing` and left
down; `status` shows the reason, and `start <slug>` (or `start --name
console`, `start --name loops`) tries again once you've fixed it. A runner
that exits 5 found another runner holding its cousin's lock, or its
[standby](#a-standby) being promoted, and is restarted
with backoff; a runner's configuration error (exit 2) is `failing` at once.
A runner whose account is not logged in does not exit: it says so in the
console and waits, and resumes once the credentials change. The console's
own restart button brings the console back at once.

**Logs.** Everything goes to the container's output:

```
docker compose logs -f framework
```

Each line starts with who wrote it: `console | `, `loops | `,
`runner:wren | `, `telegram:wren | `, `supervisor: ` for the supervisor itself and `entrypoint: `
for the start-up steps. `supervisor: runner:wren failing: ...` is the line
to look for when a cousin stays down. The files the bare host keeps (the loops fire
log, job logs) are in the same places under `/data`.

**Volumes.** The `framework-data` volume, mounted at `/data`, is the framework
root and holds everything: `config/`, `cousins/`, `data/`, `shared/`, the
installed secrets in `.secrets/`, the supervisor's socket in `run/`, and
`home/`. The container runs as uid 10001 with `HOME=/data/home`; the agent
CLI writes its own session transcripts there, a cache the framework never
reads (a cousin's transcript is its `data/sessions.db`). `templates/` is a
link into the image, so an upgrade brings new templates, and the
`config/*.example` files are refreshed from the image on every start. compose
pins the project name, so the volume is `cousins-framework_framework-data`
whatever you called the checkout. `docker compose down` keeps it;
`down -v` deletes it. The `embeddings` service keeps the Ollama model on a
second volume, `cousins-framework_embeddings-models`; nothing on it needs a
backup (the service pulls the model again if it is gone).

**Backup.** `cousin-backup` works inside the container, then copy the
snapshot out:

```
docker compose exec framework cousin-backup --home cousins/wren --dest /data/backups
docker compose cp framework:/data/backups ./backups
```

What it copies, in what order, and why a restored runner answers a row at
least once (never zero times, possibly twice) is in [Backups](#backups).

For everything at once, snapshot the volume with the stack stopped, using
the image's own `tar`:

```
docker compose down
docker run --rm -u 0 --entrypoint tar -v cousins-framework_framework-data:/data:ro \
    cousins-framework:local czf - -C /data . > framework-data.tgz
docker compose up -d
```

To restore into an empty volume, the same with `xzf - -C /data` and the
archive on stdin (`-i`, and the volume mounted read-write), with the stack
stopped. `tar` run as root keeps the owners (uid 10001) and modes, the
private `.secrets/` included, so keep the archive as private as the keys in
it.

**Upgrade.**

```
git pull
docker compose build
docker compose up -d
```

`up` recreates the container on the new image; the volume is untouched.
Each runner resumes its session from the volume (`data/runner-session.json`
and `data/sessions.db`), so a cousin picks up its conversation where it left
off; a message that arrived while it was down is waiting in its [inbox](glossary.md#inbox). A
cousin you stopped stays stopped until you start it. The
console's top bar shows the version it runs, as does
`docker compose exec framework cousin-version`.

**Extending the image.** pip is removed from the image (the venv's and the
base image's own), and it has no compilers and few tools. For more, build on it and keep its user:

```
FROM cousins-framework:local
USER root
RUN apt-get update && apt-get install -y --no-install-recommends jq \
 && rm -rf /var/lib/apt/lists/*
USER 10001:10001
```

```
docker build -t cousins-framework:local .
docker build -t cousins-framework:mine -f Dockerfile.mine .
```

and run yours from `compose.override.yml`:

```
services:
  framework:
    image: cousins-framework:mine
    build: !reset null
```

Keep `USER 10001:10001` last: the volume's files belong to that uid, and a
cousin running as root can write anything in it. After a `git pull`, rebuild
both images.

**Auth.** Two lanes, the same as on a bare host.

- The API key: a compose secret, `secrets/anthropic_api_key`, turned on by
  `cp compose.api-key.yml compose.override.yml`
  ([install](install.md#install-with-docker)). The entrypoint installs it as
  the `api-key` account's key on every start, so a rotated key needs
  `docker compose restart`, not a rebuild.
- A Claude login: a `claude-login` account in `config/accounts.toml`, logged
  in with `docker compose exec framework cousin-account login <name>`; its
  credentials stay on the volume. Mounting a host's own credential directory
  instead is possible (the commented `volumes:` line in `compose.yml`), but
  not a good idea: two processes refreshing one login race on its token file.

The terms risk of running cousins on a subscription login, in a container or
anywhere else, is yours: see [Claude logins and Anthropic's terms](terms-risk.md).

**Cousins on opencode.** A cousin with `[agent] runner = "opencode"` runs its
turns through `opencode serve` on another provider's API key or a local
OpenAI-compatible model ([runners](reference/runners.md)).
The default image carries the opencode binary, so the plain
`docker compose up -d --build` runs it; only the slim image
(`compose.slim.yml`, for a Claude-only install) has none, and an opencode
cousin on it is refused. An image choice is an override of the framework
service, not a profile (a second service on the same volume would be a
second supervisor, which the root's lock refuses). `compose.opencode.yml`
is no longer needed; a setup that passes it gets the same default image.

```
docker compose up -d --build
docker compose exec -T framework cousin-account login keyed --provider openai < openai.key
```

The account is a `kind = "opencode"` one in `config/accounts.toml`, and the
cousin names its model (`[agent] model = "<provider>/<model>"`, required).
An API key goes in from stdin or a key file, never through chat; log in
while the cousin is stopped (the login takes no lock against a running
`opencode serve`). Everything opencode writes, its `auth.json` included,
stays in the account's data dir on the volume. On a bare host the same
cousin needs only the `opencode` binary on `PATH` (or `[agent] opencode_bin`).

This [lane](glossary.md#lane) never carries a Claude subscription: a Claude account on it, an
Anthropic OAuth login in its `auth.json`, or any config or environment that
names the Claude-subscription bridge refuses the start (exit 2), and a live
install that still carries the bridge removes it with the runbook in
[migrating](migrating.md). What the lane does not do yet (transcript
mining and memory proposals, image attachments as parts,
`--check-auth --validate`, `apply_patch` under an `Edit`/`Write` deny, side
sessions) is listed under [known gaps](reference/runners.md#known-gaps).

**The same supervisor on a bare host.** `systemd/cousin-supervisor.service`
runs `cousin-supervisor run` as one user unit: the console, the loops daemon
and one runner per cousin, `tmux`-kind cousins included. The units directory
also has `cousin-console.service` and `cousin-loops.service`, the same two
daemons as separate units; leave them disabled, never enabled beside the
supervisor. `cousin-loops run` holds `run/loops.lock`, so a second loops
daemon (a second clock) exits 5 (busy): whichever started second never
ticks. When that is the supervisor's loops child, it waits in `backoff`
(never `failing`) and becomes the clock once the other daemon stops, so no
clock ticks until then. The supervisor's console listens on
`127.0.0.1:8600` unless its unit carries `--console-host` and
`--console-port` (the LAN drop-in in
[install](install.md#reaching-the-console-from-the-lan)).
The supervisor runs under umask 077 and so does everything it starts
([commands](commands.md#running-cousins)): files the install writes are
its user's alone. `systemctl --user reload cousin-supervisor.service` is the rescan. Its stop
takes the unit's whole control group with it: the runners and their bridges
stop with it. Moving an older install from the two separate units to the
supervisor is in
[the units](../systemd/README.md#an-install-that-runs-the-two-units-move-to-the-supervisor).

One thing to know, in the container as on a bare host: the loops daemon
delivers at least once, so a stop that lands in the middle of its tick can
deliver that tick's heartbeat or loop again after the start.

## What runs

Three units run under your systemd user manager. The templates and how to
install them are in [the units](../systemd/README.md).

- **`cousin-supervisor.service`** runs the [supervisor](#the-container),
  and the supervisor runs the rest as its children:
  - **the loops daemon** (`loops`) is the scheduler. Every 30 seconds it
    ticks: heartbeats, each cousin's `[[loops]]`, one-shot schedules, timed
    [flip](glossary.md#flip) requests and the daily `flip_at` flips. It's
    the only thing that fires recurring work, so don't add a cron job that
    also fires a loop or a flip.
  - **the console** (`console`) is the web console on port 8600. It owns
    nothing but browser sessions and `config/console-users.json`; everything
    it shows it reads from the other stores on each request. Restarting it
    costs every open browser a login and nothing else.
  - **one `cousin-runner` per cousin** (`runner:<slug>`), and a cousin's
    Telegram bridge and each enabled plugin's service when there are any.
- **`cousin-tool-surface.timer`** runs daily at 06:00 and rewrites
  `data/tool-surface.md`.
- **`cousin-sweep.timer`** runs Sundays at 05:30 and compacts every cousin's
  memory.

No cousin runs a chat server of its own: the console answers chat itself
([chat](chat.md#where-a-message-goes)). The runners are not children of the
console or the loops daemon, so restarting either of those
(`cousin-supervisor stop --name console` then `start --name console`, or
`--name loops`) leaves the cousins running.

Check everything at once:

```
systemctl --user list-units 'cousin-*'
systemctl --user list-timers 'cousin-*'
cousin-loops status
cousin-supervisor status
cousin-health
```

## Logs

| what | where |
|---|---|
| loops daemon | `journalctl --user -u cousin-supervisor.service`, the lines starting with `loops` |
| console | `journalctl --user -u cousin-supervisor.service`, the lines starting with `console` |
| sweep | `journalctl --user -u cousin-sweep.service` |
| tool surface | `journalctl --user -u cousin-tool-surface.service` |
| the supervisor and its children (runners, bridges) | `journalctl --user -u cousin-supervisor.service`, each line starting with the child's name (`runner:wren`) |
| what a cousin's runner did | its [stream](glossary.md#stream) in `cousins/<slug>/data/stream/`, or `cousin-watch <slug>` |
| a cousin's Telegram bridge | `cousins/<slug>/data/telegram.log` |
| background jobs | `data/job-logs/` under the root, or `cousin-job tail <id>` |
| what a loop fired, and when | `data/loops-fires.jsonl` under the root |

## Health

The loops daemon's log says what failed on each tick; it doesn't say that
the same thing has failed on every tick for an hour. After each tick the
daemon writes that to `data/health.json` under the root: one entry per
component, with its state (`ok` or `failing`), how many times in a row it
failed (`fails`), when the streak started (`since`), the last ok and the
last failure, the last error (one line, at most 300 characters) and when it
was last seen. One ok result resets the streak.

| key | what |
|---|---|
| `tick` | the tick itself (when it raises, the daemon exits and the supervisor restarts it) |
| `cousin:<slug>` | the walk over one cousin: it raised, or its `[[loops]]` don't load |
| `loop:<slug>\|<name>` | a loop's due check; for a [worker](glossary.md#worker) cousin, its firing (a missing `config/worker-cmd` fails) |
| `delivery:<slug>` | a delivery to the cousin (the coalesced beat and loops, a ready file) |
| `monitor:<slug>\|<name>` | a [monitor loop](jobs-and-loops.md#monitor-loops)'s script run: a failed run (a non-zero exit, a timeout, a missing file) fails. Seen only when the script runs |
| `distill:<slug>` | keeping the [distilled](glossary.md#distilled) views level with raw |
| `requests` | fire requests; fails when one ended `failed` this tick |
| `schedules` | one-shot schedules; fails when a due job was kept pending by an error |
| `index-refresh`, `index:<slug>` | queueing the memory index refresh, and one home's finished refresh |
| `dream-due:<slug>`, `dreaming:<slug>` | whether a dreaming pass is due, and each finished pass: `error` or `lost` fails, `done`, `no_change` and `budget` are ok |
| `dreaming` | queueing the dreaming passes |
| `skills-check` | the staleness run of the approved skills, once every 20 hours ([skills](reference/skills.md#staleness-and-use)): starting one, and a finished run that raised |
| `outbox` | the outbox step: sending again what external peers did not confirm ([chat](chat.md#cousins-on-another-install)) |
| `meetings` | the meetings step |
| `chat-redelivery` | putting again the inbound chat rows whose sender died before their inbox put returned ([chat API](reference/chat-api.md)); fails when a cousin's chat store could not be read, or a row its inbox won't take stays pending |
| `harness:<slug>` | written by the cousin's runner at its start, not by the daemon: whether what it runs (the Agent SDK and its CLI, `claude` on PATH, opencode) is the version `config/harness.lock.toml` names; failing names the installed and the locked version ([configuration](configuration.md#agent-strict_harness)) |
| `cap:<slug>` | written by the cousin's runner at each turn start while `[agent] daily_cost_cap_usd` is set: ok under the cap, failing at or over it (`daily cost cap reached: spent $X.XX of $Y.YY today (UTC)`) or when the value is not a number of dollars ([configuration](configuration.md#agent-daily_cost_cap_usd)) |

A finished index refresh or dreaming pass is recorded when it finishes, not
on every tick, so a pass that failed last night stays failing until the next
one. A component not seen for 7 days (a loop or a cousin that was removed)
is dropped from the file.

`cousin-health` reads it, failing components first, then a count of the
ok ones (`--all` lists them, `--json` prints everything). It also asks the
supervisor, as `cousin-supervisor status` does, and lists every child that
is not `running`, except one stopped because its cousin is held down (a
`stop` you asked for is not a fault; a runner stopped for a login still
counts); with no supervisor it says "supervisor not reachable".
It exits 1 when anything is failing, so a timer or a monitoring check can
call it.

```
$ cousin-health
FAIL  dreaming:wren  119x since 2026-10-03 01:00:47  ImportError: cannot import name 'slice_for'
FAIL  runner:kestrel  backoff since 2026-10-03T06:12:09+00:00  exited (code 1)
31 ok, 2 failing
```

The console shows the same as a red count in its top bar
([`GET /api/health`](reference/console-api.md#get-apihealth)). A failing
component whose last result is older than ten minutes is marked "not seen
since": nothing checks it any more (a stopped cousin), and its last word
stands.

## The daily flip

A flip ends a cousin's session and starts a fresh one with a boot packet
built from its memory. There's no unit for it; the loops daemon does it.

**Every cousin flips, configured or not.** The time is its own
`flip_at = "HH:MM"` under `[lifecycle]` in `cousin.toml`, else the install's
`default_flip_at` in `config/harness.toml`, else 04:00. `flip_at = "never"`
opts a cousin out, and `cousin-loops flips` prints each cousin's time and
where it came from. The daemon flips at most one cousin per tick, so a shared
time queues rather than collides. If the daemon was
down at flip time, the flip happens once on the next tick after it comes
back, not once per missed day. A cousin whose session started after the
day's flip time (one spawned or started since) is not flipped that day:
its session is younger than the flip point. [Worker](glossary.md#worker) cousins are skipped.

```
cousin-loops requests          # pending timed flips
cousin-flip wren --dry-run     # what a flip would do
cousin-flip wren               # flip now
```

Never run a flip from inside the cousin itself. More in
[cousins](cousins.md).

## Backups

```
cousin-backup --home cousins/wren --dest /srv/backups/cousins
```

That writes `<dest>/wren/<YYYY-MM-DD>/`. Every SQLite database under the
cousin's `data/` is copied with `VACUUM INTO` (a plain file copy of a
database another process has open can come out torn), the runner's
`inbox.db`, `sessions.db` and `usage.db` included, plus `memory/`,
`MEMORY.md`, `STATUS.md` and `CLAUDE.md`. The runner's event [stream](glossary.md#stream),
`data/stream/*.jsonl`, is copied too, each file cut in the copy to its last
complete line (the runner may be mid-line when the snapshot runs), and so
are the runner's small state files, as plain copies: the sessions it resumes
(`data/runner-session*.json`), its generation count (`data/generation.txt`)
and the cursors and window of its per-turn mining and proposals
(`data/extract-cursor.json`, `data/propose-cursor.json`,
`data/proposals.json`). Without them a restored cousin starts a fresh
session, resets its generation and mines turns again. Search indexes are
skipped; they're rebuilt on the next search. A second run on the same day
overwrites that day's snapshot.

The order is fixed: `inbox.db` first, then the streams, then the other
databases, then the state files. A turn commits its reply to `chat.db`,
then writes its result to the stream, then marks its row `done` in
`inbox.db`, and each copy is taken before the store written ahead of it. So
a row that is `done` in the snapshot has its result and its reply in the
snapshot too. In another order, a reply written while `chat.db` was being
copied could be missing while its row reads `done`, and nothing would
answer it again.

A snapshot taken while the runner is mid-turn restores cleanly: the row it
was answering is `claimed` in the copy, and the runner's start puts every
claim back in the queue (it holds the home's lock, so no other runner owns
one), then answers it. That is at-least-once, not once: if the turn had
already replied when the snapshot ran, the restored runner answers that row
a second time. A row whose result is in the copied stream is closed instead,
and its reply is in the copy: the streams are copied before `chat.db`, and a
turn writes its reply before its result. No message is lost.

What it doesn't copy: `cousin.toml`, `notes/`, the other files in `data/`
(`decisions.jsonl`, `handoff.md` and friends), and
anything else in the home. It also only does one home, not the root's own
`data/` (jobs, schedules, the tracker, loop requests) or `shared/` (the
shared memory tier and the hive database). For a full copy, stop the cousin
and tar its home. What I do is the snapshot for the databases, then a plain
copy of the rest:

```
for home in "$FRAMEWORK_ROOT"/cousins/*/; do
  cousin-backup --home "$home" --dest /srv/backups/cousins
done
rsync -a --exclude '*.db' --exclude '*.db-wal' --exclude '*.db-shm' \
    "$FRAMEWORK_ROOT"/cousins/ /srv/backups/cousins-files/
```

There's no backup unit on purpose: where snapshots go (rsync, restic, a git
remote) is your call. The root's `data/*.db` and `shared/hive/` are worth
copying the same way with `sqlite3 <db> "VACUUM INTO '<dest>'"`.

To restore, stop the cousin and copy the files back into its home, then
start it again. The console and the loops daemon open a cousin's databases
when they need them and pick up the restored files.

## Move a cousin

One file carries a cousin to another machine: the framework at the commit
you run, the cousin's home, its agent CLI memory and its pending schedules.
The other machine needs `python3` 3.11.4 or newer, `git`, and the network for
the Python packages. It needs no install. On Debian and Ubuntu it also needs
the `python3-venv` package, unless `uv` is there, which is used when found.

1. On this machine, stop the cousin. What it says and learns after the
   export is not in the file. For a copy to keep on a shelf it may run on:
   its databases are copied safely while it works.

   ```
   cousin-supervisor stop wren
   ```

2. See what would go into the file, then write it. The report names what is
   large, what is left out, and every secret and skill that is not in it.
   Read the secrets line before the file leaves this machine
   ([what counts as a secret](#what-counts-as-a-secret)).

   ```
   cousin-export wren --dry-run
   cousin-export wren --out /mnt/usb
   ```

3. On the other machine, run the file. `--root` is the install to put the
   cousin into, or a new folder for one (default `~/cousins-framework`).

   ```
   python3 wren-4.29.0-20260101T120000Z.pyz --root ~/cousins-framework
   ```

   A run that fails leaves no cousin behind. After a wrong passphrase, or
   when the network went away in the package install, run the same command
   again: it goes on from where it stopped.

4. On a new install, finish it as [install](install.md) says: install Claude
   Code, log in with it, make a console user (`cousin-console adduser`) and
   start the supervisor. The commands are in the install's own environment:

   ```
   source ~/cousins-framework/.venv/bin/activate
   ```

5. Start the cousin:

   ```
   cousin-spawn wren --start
   ```

The import leaves the cousin **held**: it starts only when you say so. Two
live copies of one cousin both answer and both fire their loops, and each
writes memories the other never sees. `--start` on the file starts it at
once, for when the original is gone. A [worker](glossary.md#worker) is held too: its
loops fire nothing until you start it.

**Import only a file you trust.** It holds code, not only data: the framework
itself, and the cousin's hooks, MCP servers and loops. All of it runs as you.

The console's System page does both under its backup tab, in **move a
cousin**: write a file, or look into one and import it.

What the file does not hold, and what to do about it:

| not in the file | on the other machine |
|---|---|
| the login | log in there: a login belongs to its machine |
| [secrets](#what-counts-as-a-secret), the Telegram token and the account's key among them | put them back by hand, or export with `--with-secrets` |
| skills | approve them there: an approval is for one install |
| the open conversation | nothing: the cousin starts a new session from its state, as after a [rollover](glossary.md#rollover) |
| `run`, `tmp`, `scratch`, `worktrees`, `legacy`, `.git`, `.venv`, `node_modules` | `--include` carries one when you need it |
| [plugins](plugins.md) and services outside the home | set them up there; the cousin's own loops are in its `cousin.toml` and come along |
| the install's other settings: `embedding.toml`, `media.toml`, `accounts.toml`, the console's users | set them there. A new install gets only the law, `harness.toml` and the shared rules from the file; an existing one keeps its own |

What changes on the way in: paths of the old install in `cousin.toml`,
`.mcp.json`, the hook settings and the chat's attachments become the new
ones. A path in `cousin.toml` that the new machine does not have is named in
the import's notes. An account this install does not have is dropped, and the
cousin runs on the machine's own login. Messages that were waiting are
closed: the original answers them. The cousin's first
[turn](glossary.md#turn) tells it that it was moved, from where and when.

Telegram is switched off, because one bot has one reader. After a real move,
with the original stopped, put the token back if the file did not carry it and
switch the bridge on in the inspector's Telegram panel ([telegram](telegram.md)).
Without the console, set `enabled = true` under `[telegram]` in the cousin's
`cousin.toml` and run `cousin-supervisor reload`.

The file holds the cousin's memory and chat as they are, in the clear. It
is written `0700`. Keep it as private as the home. Only the secrets are
encrypted (scrypt and AES-256-GCM), and nobody can recover the passphrase.

To take a cousin back to a machine that still has its old home, stop the old
one and add `--replace`: that home is set aside under `data/replaced/`.

### What counts as a secret

No list of secrets is complete, so the rule is wide, and the report names
each one it found. A secret is:

- a file or folder that `cousin.toml` or `.mcp.json` names under a credential's
  name, such as `token_file` or `key_path`;
- everything in `.secrets`, `.ssh`, `.gnupg`, `.aws`, `.azure`, `.gcloud`,
  `.config/gcloud`, `.mcp-auth` or `.password-store`, and in `secrets` or
  `credentials` at the top of the home;
- a file with a secret's name: `.env`, `.npmrc`, `*.key`, `*.pem`, `*_token`,
  `*-password`, `credentials.json`, `auth.json`, `secrets.yaml`, `rclone.conf`
  and the like;
- what a link inside one of those folders points to;
- in `.mcp.json` and `.claude/settings*.json`, each value that is a credential
  by its name or its form. The file is carried with those values emptied. When
  a permission rule holds one, the whole settings file stays behind. When the
  file is a link, the one it points to stays behind;
- a copy of such a file, or a git config (`.git/config`, `.gitconfig`, a
  submodule's), when it holds a credential.

A link counts as a name too. With `.config` linked to `dotfiles/config`, the
file `dotfiles/config/gh/hosts.yml` is also `.config/gh/hosts.yml`, and so a
secret. It stays one when the link, or the folder the link is in, is left out.

A credential anywhere else is **carried in the clear**: a password typed in
the chat, written in a note or put inside a script. So read the report. For a
file it should have named and did not, use `--exclude`, or move the
credential to `.secrets/`. A home with a credential inside `cousin.toml` (a
password in a URL, or a key such as `api_key = "..."`), or with a `.mcp.json`
that is not valid JSON, is refused until you repair it.

`--with-secrets` carries all of them, encrypted, but for what `--exclude`
leaves out. If you skipped the passphrase at the import, `cousin-import
<file> --secrets-only` puts them in later. It fills only the emptied values
of `.mcp.json` and the settings, and keeps what changed there since. A
settings file that stayed behind whole comes back whole; the one the import
made in its place is kept beside it as `settings.json.before-secrets`.

An export is no backup schedule: for daily copies use
[`cousin-backup`](#backups). For a second machine that is always ready, set
up a standby.

## A standby

A standby is a mirror of one cousin on another machine, synced every few
minutes over ssh. When the first machine is gone, one command there makes the
mirror the live cousin.

```
cousin-standby setup wren ana@shelf
```

This host must log in to that machine with a key and no password, and the
machine needs `python3` 3.11.4 or newer and `git`. The setup writes
`[standby]` into the cousin's `cousin.toml`, sends the first copy, and lays
the framework down there so that a promote needs no network. Log that
machine in once (`claude auth login`), or the promoted cousin waits for a
login. From then on the loops daemon sends what changed. An unchanged file is
not even read.

The mirror is a folder of files, `~/cousins-standby/wren`. It is no cousin of
that machine, so nothing there can start by accident. A sync that is cut
leaves the mirror as it was before it. Once a day every file in it is read
and a damaged one is sent again.

**The machine is gone.** On the standby machine:

```
python3 ~/cousins-standby/standby.py promote wren
```

The cousin comes up as of the last sync, with the messages that were waiting,
and its first [turn](glossary.md#turn) tells it so. What happened after the
last sync is lost. A message it had answered in that time may be answered
again. When the last sync is young the command asks for `--force`, because
the original is then probably alive.

The promote goes on when your terminal closes or the ssh breaks;
`standby.py list` says whether it is done, and `promote.log` in the mirror has
its words. If the machine goes down in the middle of it, run the same command
again. When the cousin is in and could not be started, the last line begins
with `NOT started` and says what to do.

**Planned work.** On the machine where it runs:

```
cousin-standby handover wren
```

It syncs, stops the cousin, syncs the rest and promotes the standby. Nothing
of what it knew is lost. A message that reaches the stopped cousin here while
that runs stays here, so send it none until the handover is done. If anything
fails, the cousin starts here again, and the command says so. When nobody can
tell whether it was promoted there, it stays stopped here and the command says
how to find out.

**Two live copies.** A promoted mirror says that it was promoted. The first
machine asks for that at every sync and each time the cousin starts; when it
is so, the copy there stays stopped and says why in its chat. While a promote
is not finished, a start there waits and tries again by itself, because the
promote may still fail. One gap stays:
while the first machine runs but cannot reach the standby, it cannot know. So
stop it first when you can. A mirror that no cousin syncs to any more, after
`off` or a setup to another machine, is asked by nobody: promoting it makes a
second live copy. Delete such a mirror.

**What it does not have.** [Secrets](#what-counts-as-a-secret) stay on the first machine unless you set
`secrets = true`; `cousin-standby status` names what is missing. With it they
lie on the standby machine unencrypted, `0600`, for that account to read. The
login and the approved skills are never copied, as in
[Move a cousin](#move-a-cousin). An install there that has its own cousins is
yours to upgrade: `status` warns when it is older than the cousin.

**Going back.** Give the promoted cousin a standby on the first machine and
hand it over. The old stopped home there is set aside under `data/replaced/`,
with its agent CLI memory beside it. One-shot schedules that still waited there
are cancelled, because the cousin brings its own.

Once it is home, the old mirror on the second machine still says that it was
promoted, so a new `setup` there is refused. Add `--replace` to set that mirror
aside, under `.replaced/` beside the others:

```
cousin-standby setup wren ana@shelf --replace
```

It is refused while the cousin on that machine is not stopped. A
[worker](glossary.md#worker) has no standby; move it with `cousin-export`.

A failed sync shows in [health](#health) as `standby:<slug>`. For a machine that
is not always on, such as a laptop, set `best_effort = true` (`setup
--best-effort`): not reaching it is then no fault until the copy there is a week
old. That is only for a machine that is off, asleep or off the network. One that
answers and refuses, such as a key it no longer takes, is a fault at once.
A wrong host name and a firewall that lets nothing through look the same as a
machine that is off, so they are quiet for that week too.
`status` still says that the last try failed, and the first sync after it is
back sends everything that changed. `setup` needs the machine to be on; while it
is off, write the line into the `cousin.toml` yourself. The console's System page
has all of it under the backup tab.

## The sweep

```
cousin-sweep compact --target both
```

Runs `cousin-memory compact` for every cousin, one after the other. `index`
retires old pointers from `MEMORY.md` until it fits its size budget (it
never deletes the memory itself), `raw` folds daily raw files older than the
hot window into monthly gzip archives plus a digest (lossless). One cousin's
failure doesn't stop the rest; the exit code is 1 if any failed, so the unit
shows as failed in the journal.

On a new install, run it by hand with `--target index` first and read the
per-cousin lines before you enable the timer. See [memory](memory.md).

## The tool-surface manifest

```
cousin-tool-surface
#   wrote <root>/data/tool-surface.md (43 tools)
```

Writes `<root>/data/tool-surface.md`: one line per `cousin-*` command with
the first line of its `--help`, a list a cousin can read to know what it can
run. The timer refreshes it daily; run it by hand after an upgrade that adds
commands.

## Upgrades

```
cd ~/cousins-framework && git pull
. .venv/bin/activate && pip install -e ".[mcp,sdk]"
cousin-tool-surface
systemctl --user daemon-reload
systemctl --user restart cousin-supervisor.service
```

If `systemd/` changed, re-render the units before the `daemon-reload` (see
[the units](../systemd/README.md)). Restarting the supervisor restarts the
console, the loops daemon and every running cousin, each resuming its
session. To restart one cousin's runner on the new code instead, use the
console's restart button, or `cousin-supervisor stop <slug>` then
`start <slug>`; the steps are in [install](install.md#update).

An upgrade leaves `config/law.md` and the seeded house rules in `shared/` as
they are, since they may hold your edits. `cousin-shared templates --full`
shows where they differ from what the new version ships
([house rules](house-rules.md#how-they-arrive)); nothing is merged for you.

An install upgraded from 1.x disables the units 1.x had for its per-cousin
chat servers and session starts once, since 2.0.0 runs neither:

```
systemctl --user disable --now cousin-chat-watchdog.timer \
    cousin-chat-server@<slug>.service cousin-start@<slug>.service
```

with one `cousin-chat-server@<slug>.service` and one
`cousin-start@<slug>.service` for each slug that had one, and removes their
files ([the units](../systemd/README.md#units-200-removed)).

`cousin-version` prints the version and commit of the checkout; the
console's top bar shows the one the console process is running.

`cousin-upgrade --dry-run` shows what an upgrade would do before you do it:
the changelog between the running version and the newest release tag (or
`--to <tag>`), whether the dependencies changed, the seeded files, each
cousin's registry, `.mcp.json` and CLAUDE.md against the new release, and the
restarts in order. It writes nothing.

`cousin-upgrade --apply-homes --to <tag>` brings each cousin's registry and
`.mcp.json` to that release: it asks first (or takes `--yes`), keeps a copy
of each registry in the home's `data/mcp-registry.toml.pre-<version>`, never
changes a value the cousin or you set, and puts a registry back as it was
when the result does not check. Each home's `data/template-sync.json` records
what it got, so a second run says "in step". It reads the release from git,
so it works before the code moves. A cousin picks the new registry up at its
next start.

`cousin-upgrade --switch --to <tag>` is the rest of the upgrade, in place of
the code steps above: it fetches, checks the release out in the checkout
(refused with tracked changes), reinstalls it into the venv, checks that a
fresh interpreter imports it, then restarts the loops daemon, the console
and each runner in that order through the supervisor, one at a time. Each
restart must come back on the new release (each process writes the release
it runs to `run/versions/` at its start) before the next one starts; the
first that does not stops the run and the report says how to roll back. A
cousin mid-turn is waited for, then left pending; a cousin you stopped stays
stopped. Run from inside a cousin, that cousin's own runner restarts last,
detached, after its turn. `data/upgrade.json` records where it started and
each restart; `cousin-upgrade --restart` finishes what was left. So an
upgrade is:

```
cousin-upgrade --dry-run
cousin-upgrade --apply-homes --yes
cousin-upgrade --switch
```

The supervisor itself keeps running the code it started with (it starts its
children with the new one); restart its unit when the release notes say
`cousin-supervisor` changed. If `systemd/` changed, re-render the units as
above ([commands](commands.md#maintenance)).

## After a reboot

The units come back by themselves (with linger on). `cousin-supervisor`
starts every cousin with it, each resuming its session, except a cousin with
`[agent] auto_start = false` or one held down by a stop (`<home>/run/held`):
those stay stopped until you start them from the console or with
`cousin-supervisor start <slug>`. See
[systemd/README.md](../systemd/README.md).

## Troubleshooting

Work from the outside in and stop at the first thing that's wrong. Nothing
here loses memory: a dead component is a process to restart, not data to
recover.

**Nothing recurring happens (no heartbeats, loops or flips)**
- Check: `cousin-loops status`. "loops daemon has never run" or "loops daemon
  down (last tick Ns ago)" means nothing fires for anyone.
- Fix: `cousin-supervisor status` (the `loops` child) and the supervisor's
  journal (the `loops | ` lines) say why. After a fix, a loop that was due fires once on the next tick.

**A loop "never fires"**
- Check: `cousin-health`. A delivery or a loop that keeps failing shows as
  `delivery:<slug>` or `loop:<slug>|<name>`, with the count and the error.
- Check: the loops daemon's journal. A loop only counts as fired once its
  text was delivered, so a loop that never fires is usually a delivery that
  keeps failing, and every failure is logged there. A cousin.toml that
  doesn't parse, or a loop with two schedule forms or an empty prompt, is
  also logged by name.
- Fix: fix the delivery (a cousin with no `[agent] runner` gets none, see
  [chat](chat.md#where-a-message-goes)) or the loop entry. For a worker
  cousin, check that `config/worker-cmd` exists.
- To test a fix without waiting for the schedule: `cousin-loops fire
  <slug> <loop>` queues a request the daemon picks up on its next tick
  and fires that one loop right away, named as it is in `[[loops]]`, or
  `context-heartbeat` for the heartbeat itself. `cousin-loops requests`
  shows it pending, then `done` or `failed` (with why: an unknown loop
  name, or the delivery that failed).

**A message gets no answer**
- Check: `cousin-supervisor status`. The cousin's `runner:<slug>` should be
  running; a `failing` one shows its reason, and a stopped cousin waits for
  `start <slug>`. A runner whose account needs a login says so in the
  console and waits.
- Check: `cousin-watch <slug>` shows the runner's stream: whether a turn
  took the message, and what it did with it.
- Check: a cousin with no `[agent] runner` is refused by name, and nothing
  is delivered to it ([chat](chat.md#where-a-message-goes)).

**A runner is up but takes nothing (rows queued, its stream quiet)**
- Check: `cousin-watch <slug>`. A `system` `stall` event names the wait a
  turn has been in for over 30 s (a send, a [fold](glossary.md#fold), a
  step after the result, closing the response stream, a reconnect for
  carried rows); its end is named with how long it took. A `store_busy`
  event is an inbox another writer holds (a saturated disk): the runner
  waits it out, idle.
- Check: `kill -USR1 <runner pid>` (the `runner:<slug>` pid in
  `cousin-supervisor status`) writes `data/runner-stacks.txt` in the
  cousin's home: every Python stack in the process, then every asyncio
  task's stack from the runner's event loop. Take it before a restart,
  which loses it. Its `stacks` event says `tasks: false` when the loop
  wrote no task stacks within 5 s: a blocked loop, and the Python stacks
  above show where it blocks. A second signal waits for the first dump,
  then writes its own. A loop that wakes after a dump gave up on it still
  adds that dump's task stacks, so the next file can hold two task
  blocks: the first one is from the earlier signal.
- Fix: `cousin-supervisor stop <slug>`, then `start <slug>` (or the
  console's stop and start); claimed rows go back to the queue.

**The console shows 0 cousins**
- Check: the console's startup line in `journalctl --user -u
  cousin-supervisor.service` (`console | cousin-console: serving <root>`)
  names the root it serves. It has to be the directory whose `cousins/` holds
  your homes. A wrong `{{ROOT}}` in the unit or a wrong `--root` gives an
  empty fleet.
- Check: a card marked hidden disappears unless "show hidden" is on in
  Settings.
- Check: one `cousin.toml` that doesn't parse breaks the whole list (the API
  answers 500 with the parse error). Find it:
  `for f in cousins/*/cousin.toml; do python3 -c 'import sys,tomllib; tomllib.load(open(sys.argv[1],"rb"))' "$f" || echo "$f"; done`
- Fix: correct the root and restart the supervisor, or fix the file.

**The console: 403, 401 or 503 on every request**
- 403: your address isn't loopback or a private range, and isn't in
  `config/net-allowlist.json`.
- 401: login required and this browser has no session. A console restart
  drops every session; log in again.
- 503 and `CLOSED` in the startup line: `config/console-users.json` exists
  but can't be used. Restore it, or delete it and `cousin-console adduser`
  again.

**The console page loads but stays blank**
- Check: the browser's console, and the console's stderr. React and the
  app's compiled code come from the install (`vendor/`, `compiled/`); a
  404 under `vendor/` means the install is missing files (reinstall it).
  If stderr says `serving the JSX uncompiled`, the compiled copy is stale
  or missing (a `.jsx` changed since the last build, or a `compiled/`
  file is gone) and the page needs Babel from unpkg, so a browser
  without internet gets a blank page.
- Fix: for the stale build, run `python -m cousin_lib.console.build`
  (needs Node) or switch to a release, which ships its compiled copy.

**The console's restart button stops the console**
- Check: the button exits with code 75 and relies on whatever runs the
  console to start it again. The supervisor restarts it at once. If you run
  the console by hand, or as its own unit without a restart policy, nothing
  brings it back.
- Fix: `cousin-supervisor start --name console`, and run the console under
  the supervisor.

**A cousin keeps getting restarted**
- Check: `cousin-loops requests` and the loops journal. A flip ends the
  session and starts a new one. The usual causes: `flip_at` in its
  `cousin.toml` (or the install's `default_flip_at`), or timed flip requests.
- Check: `cousin-supervisor status`. A runner that keeps exiting is
  restarted with backoff, and the reason is on its `runner:<slug> | ` lines
  in the supervisor's journal.
- Fix: move `flip_at`, or fix what the runner names.

**Port already in use**
- The console: the supervisor's `console` child fails at start with
  "Address already in use". Change `--console-port` in the supervisor's
  drop-in, or stop whatever holds 8600.

**A start fails right away**
- `cousin-spawn <slug> --start` and the console name the cause: no
  supervisor running (start it, then start the cousin again; the home is
  kept), a cousin with no `[agent] runner` or one that is not a runner kind
  (refused by name, exit 2), or a runner started by hand that holds the
  cousin's lock (stop it first).
- A runner that starts and exits shows as `failing` in `cousin-supervisor
  status`, with its reason. A configuration error (exit 2) is `failing` at
  once: an unknown account or one on the wrong lane, a secret file open to
  group or others, a `policy.toml` that doesn't parse, an `opencode` cousin
  with no `[agent] model`. An `sdk` cousin on a checkout installed without
  the `sdk` extra says "claude-agent-sdk is not installed"; reinstall with
  `pip install -e ".[mcp,sdk]"`.
- An `opencode` cousin whose binary isn't found fails its start with
  `opencode start: ...`. Under systemd, PATH is the unit's, not your login
  shell's; put the binary's absolute path in `[agent] opencode_bin`.
- An account that isn't logged in is not a start failure: the runner says
  "login required" in the console and waits. See [cousins](cousins.md) and
  [install](install.md#4-claude-code).

**The cousin booted degraded**
- Check: the boot packet header lists `DEGRADED layers`. The layers
  (self-portrait, calibration, active state) each say how to fix them in
  their own section. See [lifecycle](reference/lifecycle.md).

**Search is keyword only**
- Check: `config/embedding.toml` exists and the service answers. When it's
  configured but unreachable, search says so under the results. A timeout
  shorter than one chunk's embedding time looks the same: raise `timeout_s`.
- In Docker: `docker compose ps embeddings` is `healthy` once the model is on
  its volume; `docker compose logs embeddings` shows the pull and, with no
  network, its retries every minute.

**A reply was blocked**
- `cousin-reply` or `cousin-chat send` exits 3 and names the word:
  `config/outbound-filter.json` matched. Nothing was sent.
