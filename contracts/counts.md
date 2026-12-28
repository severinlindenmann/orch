# Counts: `orch record counts --json` (`orch.counts/1`)

The one API the Work part of Usage, the check-up and the daily upload read. Counts live in the core (a rebuildable index over the record),
never in an add-on.

Schema: `counts.schema.json` (`$defs/answer`, `day_file`, `item`). Examples: `examples/counts/`, `examples/counts-day/`.
Vectors: `vectors/counts-v1.json` `denominators`. T0: `… contracts/validate.py counts`.

## Command

`orch record counts [--days N | --from YYYY-MM-DD --to YYYY-MM-DD] [--ticket T] [--kind K]… --json` → `$defs/answer`
(default the last 30 days, UTC days). Read-only, may be called by anyone (add-ons, agents, the check-up). No text from any
run is in the answer: names, numbers, times and hashes only.

## Rebuildable index

Built from `.orch/record/counts/<day>.json` (days whose run files were pruned, activity.md Retention) plus the run files
still there. Each run's summary is kept in `.orch/cache/record-counts.json` (local, compressed, ORCH-3589) and used only
while the run file is the very file it was read from (device, inode, size, change and modification time), read clean,
with no pending writes; deleting it changes nothing but the time the next answer takes. A run is counted on the UTC day
it started.

A day file holds each folded run once, under its id, with what it used (`runs[].used`: equal uses as one line with their
number, first and last time) and what its tool could report (`sees`, as known on the day of the fold), so the answer is the
same before and after a fold (#6658). `items` are the day's totals. A run whose file is still there is read from that file,
never from its day. A day file orch cannot read is listed in `unavailable` (`run: null`).

## Denominators and "unknown / not seen"

Every run writes, in its `run.state starting` event, `data.sees`: the kinds its agent tool can report (skill, tool, mcp,
key, helper, job), from the adapter's capability flags. For each item:
- `runs.used` = runs that used it; `runs.of` = runs in the window that could have seen it (`kind` in `sees`, and never
  fewer than `used`); `runs.unseen` = the other runs, whose tool cannot report it. Screens say "5 of 23 runs", and when
  `unseen` > 0 add "4 runs can't tell".
- `seen` = `yes` (used at least once), `not_seen` (in the inventory, could have been seen, never used: "Not used in 30 days"),
  `unknown` (no run in the window could have seen it: "Can't tell yet"). Never show `unknown` as zero.
- `ok` / `failed` / `refused` / `unknown` split the uses; `refused` = denials and key refusals. A key handed to a command is
  one use of the key, never an API call count. Errors are not proof that a skill is bad: `tickets` joins ticket outcomes
  (done, sent back, open) for the check-up to weigh.
- `versions` = per content hash (inventory.md), so a changed skill starts a new line ("since the change: 4 of 4 ok").
- Items come from the record **and** the inventory, so unused things are listed (`seen: not_seen` or `unknown`).

A run without that event (no writer sends it yet) counts with what its agent tool reports (ORCH-3487): the `SEES` of the
collector that reads the tool's output (`adapters.collector`; the stream-json collector sees every skill, connection
(`mcp`), built-in tool and helper start); a `key` use is written by orch itself in every run.
A run of another tool counts the kinds it used, and `key`.

`days`: runs per UTC day of the window, every day listed (0 included), oldest first; for a chart.

`coverage`: runs whose steps were all `full` vs runs with any `partial` step. `since` = recording since. `sharing` = the state
of the daily upload (usage-counts.md): `on`, `off` (this workspace), `off_by_admin`, `not_connected`; `names`; `last_sent`;
`queued`.

Reference: `cnt_items` in validate.py; vectors `denominators` (three runs, one tool that cannot report skills, inventory
items never used, a connection no run could see).

Record counts include `unavailable: [{run, status, reason, message}]` and
`complete: boolean`. The list is always present, empty when all inputs were
read. If any run is unavailable or tampered, `complete` is false and that run
is listed with the plain-language record message (activity.md, Integrity).

`lost: {lines, reasons, errors}` (ORCH-189): hook lines of proven runs in the window that were not written
(alerts/hook-lost-<day>.jsonl, `trimmed` left out), by reason and, for `hider_off`, by the error type that turned
recording off (never its message). Usage says so when it is above 0: a record that counts nothing is then
not "nothing was used".
