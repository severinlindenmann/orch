# The debug log: `orch.diag/1`

orch writes down, always and locally, what happened inside it: which command ran, which ticket change was applied
or refused and by which guard, which background step failed. It is the evidence a person or an agent reads when
something is stuck or wrong (`orch diag query` and the report, later steps). It holds **structure only**: names,
numbers, ids and places in the code. Never ticket text, never a conversation, never the value of a key.

Schema: `diag.schema.json` (one event). Examples: `examples/diag/`. Vectors: `vectors/diag-v1.json` (whole events and the
event-name rule). T0: `uv run --python ">=3.11" --with jsonschema --with rfc3339-validator --with cryptography python contracts/validate.py diag`.
Writer: `workspace/src/orch/diag.py`, the only one. The core names no add-on or agent tool here.

## Where

```
.orch/diag/<YYYY-MM-DD>.<src>.<part>.jsonl     one event per line; src = who wrote it (cli, run, ...); part = 1, 2, ... when a
                                               file reaches 8 MB. LOCAL, listed in .orch/.gitignore ("diag/"). Never committed.
```

Folder 0700, files 0600 (POSIX). The log never follows a symlink: `.orch`, `.orch/diag` or a file being a link makes the
writer refuse (the line is counted as dropped). Files are opened `O_NOFOLLOW|O_APPEND`; one line is at most 4 KB, one `write()`.
Other files in the folder are never touched, not even by retention.

## The event

One JSON object per line, every field present (`null` when it has no value):

| field | meaning |
|---|---|
| `v` | `1` |
| `at` | UTC time, milliseconds (`2026-11-14T22:50:01.123Z`) |
| `mono_ms` | monotonic clock of the process: orders events of one process when the wall clock jumps |
| `seq` | per process, +1 per event. A gap means lost lines; a `diag.dropped` event says how many |
| `src` | which program wrote it (`cli`, `run`, `host`, ...) |
| `ver` | orch version |
| `lvl` | `debug` `info` `warn` `error` |
| `ev` | event name `area.thing_happened` (catalog below) |
| `trace` | `{trace_id, span_id, parent_span_id}`, W3C trace-context ids (below) |
| `ws` `ticket` `run` `job` | what the event belongs to (workspace id; the others from the call or `ORCH_TICKET` / `ORCH_RUN` / `ORCH_JOB`) |
| `code` | `module:function:line` of the call |
| `pid` `proc_start` | process id and its start (epoch ms): together they name one process, even when a pid is reused |
| `dur_ms` | duration of a span event, else `null` |
| `kv` | the details (content tiers below) |
| `err` | `null`, or `{type, fingerprint, frames}`: the exception class, a 16-hex fingerprint of the type and the code places (no line numbers), and up to 12 frames `module:function:line` |

An error event never carries the exception's message and never captures frame locals (a traceback with locals would hold
the key values the hider guards).

## Content tiers (this log is tier 0: structure only)

1. `kv` has at most 24 keys; a key is `[a-z][a-z0-9_]{0,39}`. A value is a scalar (string, number, boolean, `null`) or a list of at
   most 20 scalars. Objects, bytes and anything else are left out.
2. A string passes the workspace's key hider (`orch.hider`) **whole**, then is cut at 300 characters (a cut first could split a
   key value so the hider no longer finds it): every stored key value, in all its encodings, becomes `[hidden: <name>]`. Without a hider that can be built the line is not written (counted as `hider_off`).
3. A key whose name says it is secret (`secret token passw passphrase key auth cookie credential bearer signature proof`) holds
   `"[hidden]"` instead of any string or list.
4. Ticket titles, descriptions, comments, helper conversations and file contents never go in `kv`. Content is a later,
   opt-in part of a *report*, never of this log.

## Budgets and drops

- Retention: 7 days (by the date in the file name) and 200 MB per workspace; over the size, the oldest files go first. Checked
  at the first write of a process and at most once a minute after.
- Per source: at most 1200 events per minute per process and 60 MB per day; above that events are dropped.
- A dropped event is counted, never an error for the caller. The next line that can be written is first a
  `diag.dropped` event (`lvl` `warn`, `kv` = `count` and `n_<reason>`: `source_events source_bytes hider_off write no_folder invalid error queue_full`).
- A server (the dashboard) builds the event in the request and writes it in one writer thread (ORCH-3569): a request
  never waits on a file. Its queue holds 2000 events; a full queue drops the event (`queue_full`). The queue is
  written out when the server stops and when the process reads its own log.
  Each dropped event has one reason: an event over the day's 60 MB is `source_bytes`, never also `write`.

## Trace (W3C `traceparent`)

`00-<32 hex trace id>-<16 hex span id>-01`. One trace per CLI invocation and per dashboard HTTP request: an incoming
`traceparent` header (HTTP) or `TRACEPARENT` environment variable is joined when valid (all-zero ids are not), its span becomes
`parent_span_id`; otherwise a new trace starts. A child process gets `TRACEPARENT` in its environment (agent runs and
`orch run _wrap`), so its events share the trace id. `diag.span()` makes a child span and writes one event with `dur_ms`.

## Setting

`diag.enabled`, default **on**, per workspace on this computer: `orch config get|set diag.enabled on|off` and the settings answer
of the dashboard (`diag_enabled`). Off = no new lines; existing files stay until retention removes them.

`diag.report_tickets`, default **off**, per workspace: `orch config set diag.report_tickets on|off`. On, the automation
loop runs `orch diag tickets` every `[automation] reports_every` seconds (default 120; no AI): it takes new problems shared
to the relay (at most every 14 minutes, when connected and allowed to pick up), opens one ticket per new report folder
(`Investigate orch report <ref>`; a feature wish `Feature wish: ...` gets no helper), and marks a relay problem done when
its ticket reaches Review or Done. A relay copy of a report shared from here opens no second ticket. Seen reports:
`.orch/diag/report-tickets.json`; turning it on marks the reports already here as seen. The loop starts at most two
helpers per pass on the new tickets.

## The watchdog

`workflow.watchdog`, default **off**, per workspace: `orch config set workflow.watchdog on|off` (only a person turns it on).
On, the automation loop runs `orch doctor watchdog` every 10 minutes (no AI). It sees: a connected server without `ok` at
`/health`; an add-on's background part that should run and does not; a problem a
`[[watch]]` check of an add-on names (`addon-manifest.md`); a part of the loop's own round that crashed. A crash counts
at once, everything else when it is seen on two passes in a row. A new problem
opens one ticket (priority high, Ready) and starts a helper on it, also when every helper place is taken. While that
ticket is not Done or Won't do, new problems go on it and to its helper; a ticket in Review goes back to Ready. A problem
already on it is not repeated, one that went away is said once, one still there after its ticket was Done opens a
new ticket after 24 hours at the earliest, after Won't do only once it went away and came back. `orch doctor` says when
the watchdog is on and nothing runs it. Nothing runs while `orch pause` is on. State: `.orch/run/watchdog.json`.

## Event names (`^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$`)

| `ev` | `kv` |
|---|---|
| `cli.command` | span of one command: `command`, `sub` (a plain second word) |
| `dashboard.request` | `method`, `path` (no query string) |
| `dashboard.answer` | `method`, `path`, `status`, `ms`: the answer to every `/api/act` (also a refusal before any op runs) and to every other request answered 400 or higher (`lvl` `info` then, else `debug`) |
| `term.open` | one line per opened terminal screen (`GET /api/term/stream`): `state` (`screen`: the first screen went out; `none`, `oneshot`, `notmux`: why there is none; `ended`: the session ended before its first screen; `busy`: too many pages watch; `gone`: the page left first), `find_ms` (finding the session), `ms` (until that answer went out); `ticket` is the event field. `lvl` `debug` for a screen within 2 s, else `info` |
| `ticket.op_applied` | `actor`, `op`, `status_from`, `status_to`, `revision_from`, `revision_to`, `written` |
| `ticket.op_refused` | `actor`, `op`, `guard` (`closed_ticket`, `conflict`, or the refusal's class), `status`, `expected_revision`, `actual_revision` |
| `services.start_failed` | `addon`, `kept` (its earlier program still runs and stays listed), `why` (the add-on's error line, key values hidden, then cut at 300) |
| `relay.send_failed` | `what`, `reason` (the exception class), `why` (its message, cut at 300, key values hidden) |
| `run.live_submit` | `what` (a live run's input hand-over step; `ticket` and `run` are the event fields) |
| `copies.clean` | `line` (one step of the clean-up of separate copies) |
| `data.cleaned` | `count`, `freed_mb`, `failed` (the daily clean-up of orch's own data ran; `orch doctor data`) |
| `diag.report_pruned` | `ref`, `why` (a report or incident folder removed for the budget) |
| `diag.incident` | `reason`, `ref` (an incident was frozen; `ticket`, `run` are the event fields) |
| `diag.disabled` | `actor` (written just before the log is switched off) |
| `diag.dropped` | `count`, `n_<reason>` |
| `diag.report_failed` | (error event; `err` has the class) the dashboard could not make a report |
| `diag.report_made` | `ref`, `scope` (`ticket`, `add-on` or `workspace`), `content`, `page` (a page snapshot was added), `about` (`problem` or `feature`); written when the dashboard makes a report |
| `diag.report_shared` | `ref` (the person or a helper sent this report to the connected relay; relay-api.md, Problems) |
| `diag.reports_deleted` | `count` (Settings > Delete all) |
| `diag.notes_deleted` | `files` (Settings > Delete notes; the first line of the new log) |
| `ui.error` | `kind` (`error` or `rejection`), `what` (the error class or name, cut), `file`, `line`, `col` (script file name, no query) |
| `ui.console_error` | `what` (first argument's type, never its text), `n` (arguments) |
| `ui.fetch` | `route` (path without query, ids folded to `:id`), `method`, `status`, `ms`, `outcome` (`ok`, `error`, `cancelled`, `failed`) |
| `ui.action` | `id` (the button's `data-action`; an add-on button: `addon-<verb>`, a schedule that came by sync: `sync-allow`), `route` |
| `ui.route` | `from`, `to` (the page hash with ids folded to `:id`) |
| `ui.state` | `client_rev`, `server_rev` (revision hashes, 12 chars), `cache_age_ms` (`X-State-Age-Ms` of the last state read) |
| `ui.env` | `w`, `h`, `zoom`, `browser`, `assets` (the dashboard version the page loaded), `touch`; once per page load |

The page (the dashboard window and the same-origin add-on frames in it) sends `ui.*` events in batches to `POST /api/diag`
(`src` `ui`, same budgets). Only the names above are accepted; never a request body, response body, header, cookie, text
the person typed or a console message. Dashboard routes carry the request's `traceparent` header (the answer repeats it),
so a click, its request and the helper's work share one trace id.

New events add a row here and keep their `kv` keys stable; readers skip names they do not know.

The log is not product output. What stays as it is: a run's output log (`.orch/run/logs/<ticket>-<run>.log`) and the
security logs (dev-proof, protection reset). The opt-in `ORCH_TRACE_FALLBACKS` temp file stays too: a developer guard that has no workspace, and the debug log
resolves the orch home itself (it must not be called from inside that resolution).


## Reading it: `orch diag inspect | query | report` (read-only)

Nothing in `orch diag` changes a ticket, run, claim, lock or the record, and nothing repairs: no collector calls
`runs.settle_orphan` or any helper that fixes things as a side effect (a test hashes `.orch/` before and after).
`report` writes only into `.orch/diag/reports/`. Nothing in `orch diag` uploads anything: sharing a report with the
relay is a separate, explicit step of the relay client (relay-api.md, Problems), and only where a relay is connected.

- `inspect [--ticket T] [--run R] [--json]`: collectors (tickets, runs, services, queues, locks, copies, env, disk, diag; 5 s and
  256 KB each, `{collected_at, revision?, data, gaps[]}`) plus the checks, now. Structure only.
  `copies`: the copy limit, whether a fixed number is set and whether a person set it (null: not known), the places taken and each ticket that has a copy (id, status,
  whether it takes a place, number of folders; never a folder name).
- `query [--ticket T] [--run R] [--ev 'ticket.*'] [--lvl warn] [--around HH:MM --window 2m] [--since 2h] [--limit N]
  [--page TOKEN]`: the debug log plus the activity record (ids, kind and time only), oldest first, at most 500 per page;
  `next` is the token for the following page. A record that could not be read fully says so in `unavailable`.
- `refusals [--days 30] [--limit 10] [--json]`: how often each command was refused (exit 2), the most common first,
  added up over every workspace of this computer. Every refused command adds one line to `refusals.jsonl` in the orch
  home: `{at, ws, cmd, v, text, typed}` (`v`: the commit of the orch that refused; `typed`: the refused command with only orch's command words, option names
  and fixed choices, every other word `…`; a repeated-refusal report lists the 3 most common under "More details", each with the time it was last refused), `ws` a short hash of the workspace folder (never its name), `text` only the words of orch's own program, every value
  (a title, a name, a path, a number) as `…`; `null` when an add-on's own program refused
  and handed nothing over (`cmd` is then the add-on alone). An add-on orch ships hands its refusal over with
  `orch.refusals.hand(e, parser, argv)` before it prints it: `text` and `typed` in the same form, and `cmd` with the
  subcommand (`services stop`). The file for it is named by `ORCH_REFUSAL_FILE`; no other add-on gets one. About 1 MB, then one older
  file. Off with `diag.enabled off`. `ticket`, when a helper's run was refused: a short hash of workspace and ticket. The file never leaves the computer.
  A refusal seen 5 times, and twice or more on each of 3 tickets, is reported once per computer (again when its number doubled, counting only the lines of the running version, so refusals from before a fix do not report it again) by the Lessons add-on as
  a normal problem report, with `text` and the two numbers only; `refusals-told.json` in the orch home remembers it.
- Checks (`orch/diag_checks/<name>.py`, `{name, verdict: problem|ok|cannot_check, fact, evidence[]}`):
  `run_gone_ticket_working`, `dead_lock_holder` (pid AND process start time), `no_heartbeat` ("progress unknown", never
  "hung"; a working run quiet over 30 min, a live session at its prompt or on a dialog is left out),
  `waiting_for_permission`, `ticket_op_refused` (3 times in the last hour with the same guard; write conflicts are not
  counted), `hook_lines_missing`, `relay_unreachable` (no answer from the relay, or messages stuck in the outbox; never a
  refusal), `relay_refused` (the relay answered and said no to 3 sends or more: what was refused and its own words),
  `relay_unhandled` (a text or file from another workspace saved
  over an hour ago that nothing handled or passed on to a ticket; group copies and phones are left out), `clock_skew`,
  `disk_low`, `diag_dropped` (a problem only for drops in the last hour; older ones of the day are named in the fact; events left out by the
  per-source budget, `source_events` and `source_bytes`, are the limit at work and never a problem, only named in the fact), `workspace_folder_moved` (the workspace folder
  was moved or copied, so its saved keys still belong to the old folder; from `env.workspace_folder`, the state only,
  never a folder name; the way out is `orch workspace move-here`), `addon_terminal_env` (a running add-on still carries a
  terminal app's variables or PATH folders: only variable NAMES and a count of folders, read from the process, never
  values; the way out is `orch restart`). A problem goes away by itself once its cause stops.
- `report [--ticket T] [--addon A] [--since 2h] [--note ...] [--expected ...] [--content|--no-content]` writes
  `reports/r-<MMDD-HHMM>-<scope>/`: `SUMMARY.md` (< 20 KB, read first: note, window, checks, top errors, last 50 lines,
  gaps), `manifest.json` (`orch.diag-report/1`; `commit` and `release` of the installed orch, null when not recorded), `checks.json`, `timeline.jsonl` (sources merged by time, each source in
  its own seq order), `errors.json` (by fingerprint), `state/*.json`, `logs/<src>.jsonl` (cut to the window),
  `record/<run>.jsonl` (normalized events), `content/` only with content on (default on: that ticket's text and
  helper excerpts). The window starts at the scoped run's start, else the ticket's last successful change.
  Every file passes the key hider; without a hider no report is made. In `content/helper-transcript.jsonl` each
  value the send's secret check would flag is replaced by `[hidden]` and the row names the kinds in `hidden`; a row
  the check still refuses after that is left out (ORCH-1772). `orch relay problem share <ref> --without-content`
  sends the report without `content/` and says so in the sent summary.
  `--more "<text>"` (at most 4000 characters) adds further details to `SUMMARY.md` and the manifest (`more`).
  `--file <path>` (up to 10 times; the dashboard dialog sends the same as `files: [{name, data: base64}]`) copies files the
  person picked into `attachments/` (each at most 8 MB, 25 MB together; a cleaned file name, no folders, no leading dot,
  a second file of the same name gets `-2`). They are the person's own files and are stored as they are (a picture cannot
  pass the hider); the manifest lists them in `attachments: [{name, size}]`. Nothing in them is ever run or followed.
  An added file orch cannot read as plain text (a picture, a PDF, an archive: a NUL byte, not UTF-8, or `%PDF-`) is
  never sent with a shared report unless a person said that no password or key is visible in it (ORCH-3013: the
  secret check reads bytes, not what a picture shows): the dashboard dialog's tick box (`looked: true` on
  `POST /api/diag/report` and `/api/diag/share`) or `orch relay problem share <ref> --with-pictures` (a person only).
  Without it the report is sent without those files, the sent `SUMMARY.md` and `summary` end with which stayed, the
  sent `attachments` count is what left, and the answer names them in `stayed`. Added text files are checked as before.
  `--about problem|feature` (default `problem`; the dashboard sends `about`) says what the report is: a problem, or a
  feature wish. The manifest keeps it as `about` (an incident, or a report from before, is a `problem`), `SUMMARY.md`
  starts with "Feature wish" and the person's words under "What the person wants" / "Why it would help", and a shared
  one carries it to the relay (`about`, contracts/relay-api.md "Problems").
- `orch report problem "<what happened>" [--expected T]` and `orch report feature "<what you want>" [--why T]` (both
  `[--more T] [--file F]... [--ticket ID] [--content|--no-content] [--no-send]`) are the one-line form for a helper:
  the same report (`--content` on for a problem, off for a feature wish), then, when the relay is turned on and this
  workspace is connected, `orch relay problem share` of it (unless `--no-send`). A failed send keeps the report and says
  why (`share_error`); it never fails the command.
- Incidents (`reports/i-...`): the same layout, structure only, 15-minute window, frozen BEFORE a recovery runs (in front of
  `settle_orphan` and the start-failure path), on a crash of a command, on a check turning `problem`, and when the same
  delivery failure happens 3 times. One per fingerprint per 15 minutes, at most 20 and 50 MB. Reports and incidents count
  against the 200 MB budget; the oldest go first (`diag.report_pruned`).
