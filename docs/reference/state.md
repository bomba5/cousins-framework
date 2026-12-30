# What is authoritative

Every durable store the framework writes, what kind of state it is, who
writes it, what it is rebuilt from, and which store wins when two
disagree. A new store gets a row here: `tests/test_state_doc.py` fails
for a `.db` or `.jsonl` name in `cousin_lib` that this page does not
name.

## The levels

| Level | What it is | Rule |
|---|---|---|
| raw event | an append-only log: nothing rewrites a line | the record; everything else is built from it or beside it |
| transactional | rows or a small file updated in place, under a lock or a transaction | the record of its own domain |
| projection | rebuilt from a lower level by a named function | never authoritative: on conflict the source wins, and a rebuild fixes it |
| context | text built for the model (the system prompt, the [boot packet](../glossary.md#boot-packet) digest, checkpoints) | never authoritative, never read back as state |
| authored | written by the [cousin](../glossary.md#cousin) or the operator (identity, STATUS, notes) | authoritative for what it says; the framework rewrites only the parts named below |
| config | settings | read at start; see [configuration](../configuration.md) for what applies when |

Projections and context may be stale. Stale beats invisible: a view that
lags its source is shown with what it has, and the source decides.

## A cousin's memory

| Store (under the home) | Level | Written by | Rebuilt from / wins |
|---|---|---|---|
| `memory/raw/YYYY-MM-DD.jsonl` | raw event | `memory._append_raw` (remember, decide, record_event, obsolete), extraction, the review gate, dreaming, job results | **the memory record.** Lines leave only through trash or the monthly [fold](../glossary.md#fold) |
| `memory/raw/YYYY-MM-digest.jsonl` | projection | `raw_fold.fold_raw` | from the folded day files; the archive is the record |
| `memory/raw/archive/YYYY-MM.jsonl.gz` | raw event | `raw_fold` | byte copies of folded day files |
| `memory/raw/archive/YYYY-MM.days.json` | transactional | `raw_fold` | where each day file landed in the archive beside it; a day it no longer agrees with is not believed, and dreaming resumes a day early there |
| `memory/distilled/*.md` | projection | `distill.distill` | from raw; text above the auto marker is authored and kept |
| `memory/capsules.jsonl` | raw event | `capsule.write_capsule` (deprecated 3.50.0) | reasoning capsules (`cousin-reason list`, the console); removed in 4.0.0 |
| `memory/fts_index.db`, `memory/vectors.db` | projection | `memory_search` | from memory, notes and raw; a cache, rebuilt when stale |
| `memory/.recall-log.jsonl`, `.recall-log-archive.jsonl` | raw event | `reinforce.record` | the log of searches |
| `memory/.recall-counts.json` | transactional | `reinforce.record` | an aggregate of the recall log, never rebuilt from it; re-earned, not memory |
| `data/recall-receipts.jsonl` | raw event | `memory_search` | what proactive recall returned |
| `memory/.dream-ledger.json` | transactional | `dream_memory` | dreaming's cursor and open attempt |
| `data/dreams/*.jsonl`, `data/dreams/journal/*.jsonl` | raw event | `dreaming`, `dream_memory` | every pass and every change, for undo |
| `memory/.trash/` and its `audit.jsonl` | transactional + raw event | `memory_trash` | removed memory, restorable |
| `memory/imported/auto/` | transactional | `memory_import` | a copy of the agent CLI's own memory files; the copy is searched when current |
| `data/decisions.jsonl` | raw event | `memory.decide` | a compatibility log: every decision is also a raw entry, and raw wins (recall and consolidate count raw only) |
| `data/review-gate.json`, `data/review-gate-attempts.json`, `data/extract-cursor.json`, `data/propose-cursor.json`, `data/proposals.json` | transactional | `review_gate`, `runner/extract` | cursors and attempts; the held and released entries live in raw |
| `MEMORY.md`, `memory/**/*.md`, `notes/**/*.md` | authored | the cousin | its own knowledge files |

Memory written from outside the session is newer than the digest the
session booted with, and newer wins (the [runner](../glossary.md#runner) adds it to the next
prompt). Validity (`valid_until`, obsolete marks) is derived from raw and
never written back.

## A cousin's active state and identity

| Store (under the home) | Level | Written by | Rebuilt from / wins |
|---|---|---|---|
| `STATUS.md` | authored | the cousin; the handoff rewrites only the live `## Open loops` section | **authoritative for open loops**; the first copy of a section is current, later copies are history |
| `data/handoff.md` | transactional | the `handoff` tool (written last), or an emergency handoff marked degraded | where the last generation stood |
| `data/state.json` | projection | `sync_state.write_state` | deprecated (3.47.0): from STATUS.md by `cousin-sync-state` only, nothing reads it; removed in 4.0.0 |
| `data/pre-compact-checkpoint.md` | context | `runner/checkpoints` | built from last-activity, STATUS and decisions |
| `data/last-activity.txt` | transactional | `memory.note_activity` | the latest activity line |
| `data/generations/gen-NNNN/` | raw event | `rollover.archive_generation` | copies of STATUS and the handoff at each [rollover](../glossary.md#rollover) |
| `data/generation.txt`, `data/generation-started.json` | transactional | `boot` | the counter and when the generation started |
| `data/cycle.json`, `data/cycle-archive.json` | transactional | `cycle` | the cousin's breadcrumbs |
| `data/heartbeat-mtimes.json` | transactional | the loops daemon's heartbeat | the mtimes it last saw, so a beat says only what changed |
| `data/.chat-imported.json` | transactional | `chat_import` | what an import already brought in |
| `CLAUDE.md`, `self-portrait.md` | authored | the operator, template sync for the framework part | boot reads only the committed portrait, never `.self-portrait-candidate.md` |
| `data/run/system-prompt.md` | context | `runner/prompt.system_prompt_option`, at every connect | from the law, the contract, identity, shared rules and the operator's rules |
| `cousin.toml`, `.mcp.json`, `mcp-registry.toml`, `policy.toml`, `chat-hooks.json` | config | the operator, the console, `spawn`, template sync | read at start; a runner reports an edit made since |

When decisions were logged after STATUS.md last changed, the boot digest
says so (STALE WARNING): verify STATUS against them. The STATUS a session
reads at boot is the anchor; the digest and the checkpoints are context
built from it.

## A cousin's runner and transport

| Store (under the home) | Level | Written by | Rebuilt from / wins |
|---|---|---|---|
| `data/inbox.db` | transactional | the runner's [inbox](../glossary.md#inbox), fed by chat, loops, meetings, peers, [flips](../glossary.md#flip) | the delivery queue: queued, claimed, done, and when the model read a row (`seen_at`) |
| `data/chat.db` | transactional | the chat API, the `reply` tool, Telegram | **authoritative for chat**; a reply is committed here before its inbox row closes |
| `data/chat-search.db` | projection | `chat_search` | the full-text index the chat collection of `search` reads: follows `chat.db` and done inbox rows incrementally; a cache, rebuilt when its stores are replaced or `cousin-memory reindex` runs ([chat history](../memory.md#chat-history)) |
| `data/sessions.db` | transactional | `runner/session_store` | the SDK transcript; a login account resumes through the CLI's own transcript instead |
| `data/stream/*.jsonl` | raw event | `runner/stream` | every runner event; the reasoning pane and runner status are projections of it |
| `data/runner-session.json` | transactional | each runner's `_save_session` | the session to resume, and the snapshot it started with; for an [embedded](runners.md#the-embedded-kind) cousin also `given`, the open messages a model already had and how often a program died with each |
| `data/usage.db` | raw event | `usage` | one cost row per [turn](../glossary.md#turn) |
| `data/turn-tools.jsonl` | transactional | `runner/tool_ledger` | the live turn's tool calls, reset each turn |
| `data/tool-faults.jsonl`, `data/tool-faults.jsonl.1` | raw event | `runner/tool_faults` | one row per failed or odd tool call, with its agent and model; rolls at 16 MiB |
| `data/approvals.jsonl` | raw event | `approvals` | a copy of each approval audit event (request, answer, timeout, cancelled, standing_used, standing_revoked); the record is `decisions.db`'s `approval_audit`, since the cousin can write this file ([approvals](../decisions.md#the-audit-log)) |
| `data/activity/*.log` | raw event | `activity.record` | one line per tool call |
| `data/artifacts-private.json` | transactional | `artifacts` | the private rows' paths, for their owner only |
| `data/telegram-bridge.json`, `data/telegram-pending.json` | transactional | `telegram`, `telegram_admin` | offsets and cursors, and senders waiting for approval; chat.db owns the messages |
| `data/tmux-claims.json`, `data/tmux-cursor.json` | transactional | `tmux_runner` | the rows the tmux kind claimed and how far it read the CLI's transcript; on that [lane](../glossary.md#lane) the transcript is the record of the turns |
| `data/run/tmux-context-origin.json`, `run/tmux-session.json`, `run/turn.json` | runtime | the tmux kind, the runner | the pane's session and the live turn; a restart rebuilds them |
| `data/run/tmux-giving-up.json` | transactional | `tmux_runner` | a start that keeps failing gives up; a start honours it for an hour |
| `run/held` | transactional | a stop | holds the cousin down across a [supervisor](../glossary.md#supervisor) restart until its next start |
| `run/importing` | transactional | `import_home` | an import has moved the home into place and is not finished; removed as its last step. A [standby](../operations.md#a-standby)'s promote goes by it |
| `data/rollover.json` | transactional | `runner/rollover` (the sdk kind) | a rollover whose handoff is written and whose row is still open, and how far it got (handed off, generation moved, digest queued): a restart finishes that rollover from there instead of handing off again; removed when the row closes |
| `data/runner-restart.json` | transactional | `restart_note` | a stop cut a live turn: the next resume says so first, then it is cleared |
| `run/embed.json` | runtime | `runner/embed_door` | where an [embedded](runners.md#the-embedded-kind) cousin's runner listens on this machine, and the token of this start; gone when it stops |
| `run/standby.json` | transactional | `standby` | the last sync to this cousin's [standby](../operations.md#a-standby) and what that machine answered |
| `run/standby-sent.json` | projection | `standby` | each file's size, time and hash at the last sync, so an untouched one is not read again; without it the next sync reads everything |
| `data/login-required.json` | transactional | `runner/auth` | the account needs a login; cleared when it has one |
| `data/cost-cap.json` | transactional | `runner/cost_cap` | the daily cost cap's notice, said once a day |
| `data/previous-transcript.json` | transactional | `handover` | the transcript a migration left behind, read once by the next session |
| `data/kind-switch.json`, `data/migration.json` | transactional | `migrate` | a kind switch or a migration in progress, so a rollback knows what to undo |
| `data/template-sync.json` | transactional | `template_sync`, `cousin-upgrade` | the release whose registry and template this home was last brought to |
| `data/mcp-client.json` | transactional | `mcp_server` | the MCP client versions seen |
| `data/run/mcp-config.json` | context | `runner/sdk`, at every connect | the MCP servers handed to the CLI |
| `data/opencode.runner.json` | config | `runner/opencode` | the opencode kind's own settings |
| `data/harness-attribution-owned.json`, `.claude/cousin-tmux-owned.json` | transactional | `harness_settings` | what the framework wrote into the agent CLI's settings, so it removes only its own |
| `data/.flip-in-progress.json` | runtime | none today (an older flip wrote it) | read by the console only |
| `skill-drafts/<name>/` | transactional | the `skill` tool, `cousin-skill` | a cousin's drafts, never loaded |
| `run/skills/<plugin>/` (with `.claude-plugin/plugin.json`) | projection | `skills.export_plugins`, at every runner start | rebuilt from the approved commits; read-only, refused to tools |

## The install

| Store (under the root) | Level | Written by | Rebuilt from / wins |
|---|---|---|---|
| `data/jobs.db`, `data/job-logs/` | transactional + raw event | `jobs` | the job record; a failed job also lands as an L2 entry in its owner's raw memory (since 3.46.0, a done one does not) |
| `data/artifacts.db` | transactional | `artifacts` | path, sha256, size, job, commit |
| `data/tracker.db` | transactional + raw event (`history`) | `tracker` | the backlog; a delete keeps a `deleted` row, with who and when, in its history |
| `data/staff.db`, `data/staff/` | transactional | `staff` (the console; `cousin-staff nominate`) | [teams, grades and medals](../staff.md), and the pictures; a medal taken back and a closed nomination keep their row |
| `data/decisions.db` | transactional + raw event (`history`) | `decisions`, `approvals` | the operator's open and answered decisions; an answer is kept before its memory and turn, which are each claimed under a lease and retried until done. An approval (kind `approval`) owes neither. Table `standing_approvals`: what "approve and remember" left, per cousin (its home directory's name), until it expires or is revoked. Table `approval_audit`: the approvals audit, one row per event |
| `data/meetings.db` | transactional | `meetings` | meetings and their transcripts |
| `skills/<repo>/` (git), `data/skills/approvals.jsonl`, `data/skills/private/approvals.jsonl` | transactional + raw event | `skills` (the console's approve and remove only) | the approved skills; a repository loads only while its `main` is at the commit its last approval record names, so the records win over git ([skills](skills.md)) |
| `data/skills/trigger-tests/<slug>/<name>.json`, `data/skills/private/trigger-tests/<slug>/<name>.json` | transactional | `skills`, the console's trigger test | a draft's last trigger test; it counts only for the diff it was run on, and approval needs one |
| `data/skills/baselines/<repo>/<folder>/<name>.json`, `data/skills/private/baselines/...` | transactional | `skills_check` (at approval, at a first check) | what a skill's pins and the items it rests on were when it was approved: the staleness check compares with them |
| `data/skills/checks/<repo>/<folder>/<name>.json`, `data/skills/private/checks/...`, `data/skills/checks/last-run.json`, `data/skills/checks/run.lock`, `data/skills/checks.log` (and one `.1`) | transactional | `skills_check` (the loops daemon, the console's check now) | each skill's last staleness check, the last run's counts, the lock that keeps runs from overlapping, and the console-started runs' output (moved to `.1` past 1 MiB) |
| `<home>/data/skills-usage.json` | transactional | `recording` (the tool hook) | when the cousin last used each skill, and how often; it never leaves the cousin's home |
| `data/scheduled.db` | transactional | `schedule` | one-shot prompts |
| `data/loop-requests.db`, `data/loops-state.json`, `data/loops-fires.jsonl` | transactional + raw event | `loops` | timed flips and fires; the daemon's state |
| `data/outbox.db`, `data/inbound-seen.db` | transactional | `outbox`, `peer_inbound` | messages to and from other installs, deduplicated by id |
| `data/trace-ledger.db` | raw event | `trace` | the tool trace the boot packet summarizes |
| `data/health.json` | transactional | `health` | the last health pass |
| `data/limits.json` | transactional | `limits` | per account, what its usage windows last said, and whether the operator was told of a stop |
| `data/lifecycle/audit.jsonl`, `data/system/audit.jsonl`, `data/accounts/audit.jsonl` | raw event | `lifecycle`, the console | what was done to cousins, the system and accounts |
| `data/tool-surface.md` | projection | `tool_surface` | from the installed entry points |
| `data/upgrade.json` | transactional | `upgrade_switch` | a release switch in progress and its restarts |
| `run/supervisor.json` | runtime | the supervisor | its `status` body, rewritten while it runs |
| `data/console-sessions.json`, `config/console-users.json`, `data/console-prefs/` | transactional | the console | the only state the console owns; everything else it shows is a view |
| `shared/*.md` | authored | promotion through `shared_tier` | the canonical [shared tier](../glossary.md#shared-tier) |
| `shared/proposed/`, `shared/audit.jsonl` | transactional + raw event | `shared_tier` | proposals and their history |
| `shared/hive/hive.db` | transactional | the hive | tokens, the hive inbox, the shared corpus and nodes |
| `config/*` | config | the operator | [configuration](../configuration.md) |

Runtime files (sockets, locks, pid files, the live turn's marker) hold
no state worth keeping: a restart rebuilds them. Two files under `run/`
do outlive a restart and have rows above: `run/held` and
`data/run/tmux-giving-up.json`.
