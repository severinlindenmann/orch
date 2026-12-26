# Jobs (`orch job`)

A **job** is how long work, such as a big export or a deploy, says how far it is while a helper runs it. A job is
part of a ticket, not a ticket of its own.

Everything in a job is **reported by the job**. It is not Evidence: it ticks no Task, answers no question and changes
no ticket status.

The helper (or its script) writes the job. You normally only read it.

## Report a long export

Inside a helper's session:

```sh
$ orch job start --title "Export customer list" --json  # skip
```

orch answers with the job id (`job`) and a write key (`token`). The key is shown once. The helper keeps both in the
variables `ORCH_JOB` and `ORCH_JOB_TOKEN`, and does not print the key again. Then:

```sh
$ orch job step fetch --label "Fetch customers" --state done  # skip
$ orch job progress --done 400 --total 1200 --unit rows  # skip
$ orch job done --summary "1200 rows exported"  # skip
```

To look at it, from any terminal in the workspace:

```sh
$ orch job list --json
$ orch job show <job id> --json  # skip
```

## Commands

The helper's commands work only inside a running helper session, from a program that session started. Every command
that adds to a job takes `--job <id>` (or `ORCH_JOB`) and needs the write key (`ORCH_JOB_TOKEN`, or `--token -` to
read it from input). `start` needs neither.

| Command | What it does | Who |
|---|---|---|
| `orch job start --title <title> [--ticket <id>] [--quiet-minutes N]` | start a job. `--ticket` must be the session's own ticket | helper |
| `orch job step <name> [--label <text>] [--state <state>]` | a step. State: `waiting`, `running` (default), `done`, `failed`, `skipped` | helper |
| `orch job progress --done N [--total M] [--unit <word>] [--text <text>]` | how far it is | helper |
| `orch job metric <name> <number> [--unit <word>]` | one number, such as a duration | helper |
| `orch job table --table <JSON>` (or `result`) | a small table; `-` reads it from input | helper |
| `orch job artifact <path> [--label <text>]` | point to a file that exists in the workspace | helper |
| `orch job link <https address> [--label <text>]` | a link | helper |
| `orch job log <text> [--err]` | a log line, cut at 500 characters | helper |
| `orch job end --status ok\|failed\|cancelled [--summary <text>] [--exit N]` | finish | helper |
| `orch job done` / `orch job fail` (`[--summary <text>] [--exit N]`) | finish as `ok` / `failed` | helper |
| `orch job list [--run <id>] [--ticket <id>] --json` | all jobs | anyone |
| `orch job show <job id> --json` | one job with all its entries | anyone |

`list` and `show` need `--json`. `orch job run` is not built yet.

## States and limits

A job is `running`, then ends as `ok`, `failed` or `cancelled`. A step that is `done`, `failed` or `skipped` cannot
change again.

**Lost:** if a running job was quiet for 10 minutes (`--quiet-minutes`, 1 to 240), orch marks it `lost` when its next
entry arrives, and refuses that entry. A job that never writes again stays `running` in the list.

| What | Limit |
|---|---|
| Entries per job | 2000; `end` is still accepted |
| Stored per job | 5 MB |
| Jobs per helper session | 200 |
| One entry | 8 KB |

Stored keys are hidden in everything a job writes.
