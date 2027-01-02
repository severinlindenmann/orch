# Services add-on contract (`orch services`)

Background jobs a workspace needs (a web preview, a local server, a watcher) kept running by the computer's own
service tool, under the person's own account: launchd on macOS, systemd user units on Linux, a
Task Scheduler task of the person's own account on Windows (no admin rights).
The add-on has no background process of its own. Parent plan ORCH-23; the page follows the mockup
`workspace-addons/dashboard/mockup/services/` (layout C).

Schema: `service.schema.json` (one record). Example: `files/web-preview.json`.

## Manifest (`workspace-addons/services/src/orch_services/orch-addon.toml`)
`name = "services"`, not recommended (off until `orch addon add services`), no `background`, no `needs`, `leave = true`,
`gitignore = [".orch/addons/services/"]`, `[dashboard] label = "Services"`, `icon = "box"`.

## Files (all under `.orch/addons/services/`, gitignored, local to this computer)
- `services/<id>.json`: one record per service (`orch.services.service/1`), written as a new file + rename (R8.2).
  Fields this version does not know are kept on rewrite. A file that cannot be read is skipped and counted.
- `logs/<id>.log`: stdout and stderr of the service, appended. Kept when the service is removed; `add` of the same id
  moves it to `removed/<id>-<UTC time>.log` next to it, so the new service starts with an empty log (ORCH-1131).
  macOS: `~/Library/Logs/orch/<workspace id>/<id>.log` instead (launchd cannot open a log on an external disk);
  `log` and the page read the newer of the two, and a job loaded before the move gets the new place at its next
  start.
- `keeper/<id>.json`, `keeper/<id>.run.json`: Windows only, see below.
- `state/<id>.json`: `{"running", "since"}` of the last start or stop through orch (the `since` of a stopped
  service when the platform does not say it; `running` = what the person last asked for), and `watch` written by
  `check`: `events` (times of failures in the last 10 minutes), `runs` (the platform's start count at the last pass),
  `healthy_since`, `failing`, `question` (`{ticket, id, open, asked_at, suggested?, answer?}`), `checked_at` (the
  last pass) and `recovered` (`{at, since}`: the pass that cleared failing and the start of the healthy run; cleared
  when it fails again or is stopped), `owner` (`{pid, port, own}`: whether that process listens on its port, true,
  false or null when the computer cannot tell; list and the page reuse it while the last pass is recent and the pid
  and port still match). `code` = the installed orch code at the last start or look, `again` = tries left to start it
  after an update and `renew` = it still runs the old code (ORCH-4727). `boot` = which start of
  the computer it was last started or looked at in, `restarted` = the tries left are for a restart of the computer;
  in `watch`: `boot` (`{id, at, ran?}`: the quiet time runs from `at`; `ran` = it ran until the restart) and `alive_at` (last check that saw it alive)
  (ORCH-6868). Fields are merged on every write
  (new file + rename). Never log text: names and counts only.

## Platform entries (never sudo, never `User=`, never a system-wide folder; home = `Path.home()`)
- macOS: `~/Library/LaunchAgents/ch.orch.svc.<workspace id>.<id>.plist` (workspace id = the core's `.orch/.local-id`).
  `ProgramArguments` (the program's full path, found at add time), `WorkingDirectory`, `StandardOutPath` and
  `StandardErrorPath` = the log, `KeepAlive = {SuccessfulExit = false}` (back after a crash; a job that ends with exit code 0 stays stopped, as on Linux and Windows), `RunAtLoad` = starts by itself, `EnvironmentVariables.PATH`. A workspace on an external disk (`/Volumes/<disk>`, not the start disk) is never refused: `WorkingDirectory` = `~/Library/Application Support/orch/<workspace id>/` and the environment gets `ORCH_WORKSPACE` (the workspace) and `ORCH_SERVICE_DIR` (the folder it would have run in); `add` says so in `note`, and `orch doctor` shows it as a plain note. The plist is written again at each start of a job that is not loaded.
  Starts by itself off also runs `launchctl disable gui/<uid>/<label>` so the plist is not loaded at the next login;
  start = `enable` + `bootstrap` (+ `disable` again when off), stop = `bootout`, restart = `kickstart -k`, state from
  `launchctl print`.
- Linux: `~/.config/systemd/user/orch-svc-<workspace id>-<id>.service`, `Restart=on-failure`, output
  `append:` to the log, `WantedBy=default.target`; with `closes_itself` in the record also `KillMode=mixed` and
  `TimeoutStopSec=45` (a stop tells the main program only, which ends its own programs politely, ORCH-4534); starts by itself = `systemctl --user enable|disable`; state from
  `systemctl --user show` (`ActiveState`, `MainPID`, `ActiveEnterTimestamp` / `InactiveEnterTimestamp`).
  `ExecStart` words are double-quoted (`\` and `"` escaped, `$` → `$$`, `%` → `%%`). `WorkingDirectory=` and
  `append:` take the rest of the line as the path, so those are written unquoted with `%` escaped.
- Windows: task `\orch\orch-svc-<workspace id>-<id>` for the person only (their SID, `InteractiveToken`,
  `LeastPrivilege`, no time limit, one sign-in trigger that is on = starts by itself), registered with
  `schtasks /Create /XML ... /F` (also while it runs). Its action is `pythonw -P -m orch_services.keeper
  keeper/<id>.json` (no window): the keeper starts the program with a hidden console, appends its output to the log,
  starts it again after a crash (exit code not 0; 2 s, doubling up to 60 s while it keeps crashing) and holds it in a
  job so ending the keeper ends the program. It writes `keeper/<id>.run.json` (keeper and program pid, each with its
  start time; `since`). start = `schtasks /Run`, stop = end the keeper and the program (checked by pid and start
  time) + `schtasks /End`, state from `<id>.run.json`. Task Scheduler's own restart-on-failure does not restart a
  crashed program, and `/End` leaves child processes running (tried on Windows 11 as a standard user, ORCH-346).
  `found` on Windows is `[]` with a `note` sentence (no found list there yet).
- Missing tool or no session: refused with "This computer cannot keep services running for you: <reason>."

## Commands (every one takes `--json`; exit 2 = refused, `{"error": "<one sentence with the next step>"}`)
| Command | Answer (`--json`) |
|---|---|
| `list` | `{"services": [row], "unreadable": n, "note"?}`; row = `id, name, state ("running" \| "stopped" \| "failing"), since (RFC 3339 UTC), auto, important, made_by, port, url? (configured shared preview address), command, cwd, pid?, health, failing, question, depends, checked_at, stale, recovered`; `health` = `{"ok", "how": "process alive" \| "answers on its address", "text"}`, `question` = `{ticket, id, title, text, suggested}` while one is open, else `null` (`text` = what it affects, the count, `Suggested: <answer>.`); `depends` = the record's lines (cleaned, `[]` when none); `stale` = the last pass is older than 5 minutes; `recovered` = `{since}` for an hour after a fresh pass cleared failing, else `null` (never while stale). Reads only |
| `check` | `{"checked": [{id, name, health, failing, unhealthy, did?, error?}], "unreadable": n}`: one pass, no loop (see Health check); a service whose health is not ok is named in the text even before it is failing |
| `add <name> --id <slug> [--port N] [--ticket ID \| --addon NAME] [--cwd DIR] [--auto] [--start] [--closes-itself] -- <command...>` | `{"service": row, "next"}`; installed stopped unless `--start`. macOS: refused when the working folder or the program lies in Documents, Desktop, Downloads, iCloud Drive or `~/Library/CloudStorage` (launchd jobs may not use them); `start`/`restart` refuse the same. A start that does not stay running within 10 s names the last log line (with a local network hint for "No route to host", and a blocked-log hint for launchd exit 78 with no log) |
| `share <folder> --ticket ID [--port N] [--id SLUG]` | `{"url", "port", "folder", "checked", "checked_outside", "again", "service": row, "next"}`: shares a folder by link (see Share a folder) |
| `start \| stop \| restart <id>` | `{"service": row, "next"}`. `stop`, `restart` and `remove` from a helper shell while helpers or remote sign-in are active: only for services whose `made_by.ticket` is the helper's ticket (`ORCH_TICKET`), never for an adopted job; else exit 2. The same holds for `act`; `leave` and `stop` without an id are refused then (ORCH-6228) |
| `start \| stop \| status` (no id) | the regular check (see Health check): `{"running": true, "pid"}` \| `{"stopped": bool}` \| `{"running": bool, "pid"?}` (status exits 1 when it does not run); `orch start` / `orch stop` call these |
| `auto <id> on \| off` | `{"service": row, "next"}` |
| `important <id> on \| off` | `{"service": row, "next"}`; only the record changes (the job keeps running). On the page, Stop on a job marked important asks once first (ORCH-641) |
| `remove <id>` | `{"removed": id, "next"}`: stops it, removes the platform entry and the record, takes its open question back, keeps the log |
| `leave` | `{"removed": [names], "next"}`, run by `orch uninstall` first (manifest `leave = true`): stops and removes every service orch made here (platform entry, Windows keeper, program and record; logs stay); adopted jobs are left as they are. One it cannot remove, or a record it cannot read: exit 2 with the `remove` line, and the uninstall stops before anything else changed (ORCH-3664). `leave --look` changes nothing: `{"left": [names], "next"}`, every service `leave` would remove (ORCH-5502) |
| `log <id> [--lines N]` (default 20, max 1000) | `{"id", "lines": [...]}`; every line goes through the core secret scan, a hit shows `••••••` in place of the value (the whole line when the value cannot be told apart); one-time sign-in codes (after a code word: `Dein Code: …`, `PIN …`) and sign-in link tokens (`?signin=`, `token=`, `#k=`, random path pieces, also in a link without its scheme; any 32+ random word), which the core scan lets pass, show `••••••` too (ORCH-4160). The same masking feeds `view` and the start-failure notice |
| `found` | `{"found": [item]}`; item = `id` (`launchd:<label>` \| `systemd:<unit>`; plain programs are no items), `name`, `running`, `since`, `what` (one plain line), `how` (`kind`, `label`/`unit`, `path`, `pid`?), `command` (secret scan hits as `••••••`), `auto`. Nothing found = `[]` and one plain sentence; `others`? = number of plain programs running in the workspace folder (shown as one line "N other programs run here", only when > 0); Windows: `[]` and `"note"`. Reads only |
| `adopt <found-id> [--name X] [--id SLUG] [--ticket ID]` | `{"service": row, "next"}`: Manage with orch (see below) |
| `act <verb> [--by X] -- <id>` | verbs `start, stop, restart, auto-on, auto-off, important-on, important-off, remove, adopt` (adopt takes a found id); same answers as the commands |
| `view` | `orch.addon-view/1`: one `split` block (list and panel: every service with its state, starts by itself, made by, last 100 log lines masked (the page shows 6 until Open log), Remove with what happens; "Found on this computer" when there are found items) and a footnote to Automation |

## Share a folder (`share`, ORCH-684)
Settings in the `[services]` table of `.orch/config.toml`: `share_ports = "A-B"` (required, 1024-65535, low to
high, at most 1000 ports), `share_name` (required: the name other computers use for this one, put in the link),
`share_skip = [ports]` (kept for something else, never used even when free right now; the workspace's own
`[dashboard] listen_port` is skipped by itself), `share_check` (the address the link check goes through, default
127.0.0.1). Not set up: refused with the line to set it.
The folder must exist; refused: the home folder or above it, a filesystem root, a folder holding a `.orch` folder, and
any folder that lies in a dot folder (any case; the server refuses such a folder at start too). The port is the first of the range that is not kept, not the port of
another service of this workspace, and free for 127.0.0.1: a test bind without address sharing (no SO_REUSEADDR;
SO_EXCLUSIVEADDRUSE on Windows) works. So a listener on 127.0.0.1 or on every address (0.0.0.0, dual-stack `[::]`)
holds the port, and one on another single address (a forwarder) does not. `--port N` must be in the range, not
kept and free. The service runs `<this python> -I -m orch_services.share_server --dir <folder> --port N --mark M`
on the ticket (record `port` and `share: {dir, mark}`, schema): it binds 127.0.0.1 only with the same exclusive
bind. When that fails and a connect to the port is
refused, only closing connections of an ended server hold it: it then binds with SO_REUSEADDR (never on Windows).
It answers GET and HEAD with the folder's files (405 for anything else; 404 for a path, or the index page of a
folder, whose real location is outside the folder or private at any depth: every dot name (`.orch`, `.ssh`, `.git`,
`.env*`, `.npmrc`, ...) and key-like files (`*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.kdbx`, `id_rsa*`, `id_ed25519*`, ...),
any case; those are also left out of the folder list; files are opened by the real path that was checked) and adds `X-Orch-Share: M` to every answer. The link check asks `http://<share_check>:N/`
without proxies or redirects for up to 10 s and passes only on 200 with that mark; another server's answer or a
server that stopped fails it. A failed check removes only the service this call made and tries the next port (3
ports at most; one with `--port`), then refuses with what answered ("Nothing was left running"). When the service tool refuses to stop or remove it, the
record stays and the refusal gives the `remove` line. Printed:
`http://<share_name>:N/`. The same folder again: the existing share's link when it still answers; when another
program answers on its port (the share is stopped or cannot start, ORCH-5305) the same service moves to a free
port of the range and the new link is printed with `Another program holds the old port N (<program>, process
<pid>), so the share moved to port M.` (`--json`: `moved_from` = the old port, else `null`); else refused
with the start / remove lines. `remove <id>` ends a share.
`add` without `--port` whose command names a port of `share_ports` says so in its `note` (the port would not be
known to orch, and a share could lose it to that service).

## Found on this computer and Manage with orch
`found` lists background jobs of the person's own account that orch did not make; it only reads, nothing about a
found job changes until the person chooses Manage with orch (`adopt`).
- macOS: plists in `~/Library/LaunchAgents` (Label, `ProgramArguments`/`Program`, `RunAtLoad`) plus
  `launchctl print gui/<uid>/<label>`; starts by itself = `RunAtLoad` and the label not switched off in
  `launchctl print-disabled gui/<uid>` (also asked for an adopted job in list and on the page); labels `ch.orch.svc.*` (orch's own) and `com.apple.`, `com.google.`,
  `com.microsoft.` are left out (one list in `found.py`).
- Linux: `systemctl --user list-units --type=service --all` and `~/.config/systemd/user/*.service`, then one
  `systemctl --user show`; only units whose file is in `~/.config/systemd/user` or `~/.local/share/systemd/user`, never
  `orch-svc-*`.
- Processes: programs of this user without a terminal, not started by orch, whose working folder is inside this
  workspace (`ps`, folder from `/proc/<pid>/cwd` on Linux, `lsof` on macOS; no lsof = no processes listed).
- Never reads environment variables, log or other files of other programs; never prints a secret.

`adopt` writes a record with `made_by: {"found": true[, "ticket"]}` and `adopted: {kind, entry, path}` (schema). It
does not move, rename, rewrite or restart the plist, unit or process: start, stop, restart and auto act on the
existing label or unit (auto = `launchctl enable|disable` / `systemctl --user enable|disable`), `log` reads the plist's
`StandardOutPath` or `journalctl --user -u <unit>`. `remove` on an adopted service only forgets the record (the answer
has `"forgotten": true` and says so). A bare process cannot be adopted: refused with the `orch services add` line to
use instead; it is never stopped by orch.

## Health check and failing (`check`)
One pass over every service, no loop and no sleep. The add-on's background process (`background = true`, started by
`orch start` and when Services is turned on: `orch services start|stop|status` without a service id) runs this pass
every minute until Services is turned off, so nobody sets up a repeat. Every pass holds `.orch/addons/services/
check.lock`: the regular check and a person's `orch services check` never run at the same time (a person's waits up
to 30 s, then is refused with "Another check runs right now"); the regular check skips a round a person holds. Its
log: `.orch/addons/services/checker.log` (service names and counts only).
- Health: the process is alive (driver state); with a `port`, a TCP connect to `127.0.0.1:<port>` within 0.5 s, and
  the listener on that port (`lsof -iTCP:<port> -sTCP:LISTEN`) is the driver's pid or one of its child processes;
  only the listener a `127.0.0.1` connect reaches counts (exact `127.0.0.1` first, then an IPv4 wildcard, then an
  IPv6 one);
  otherwise `"Another program holds its port N (<program>, process <pid>)"`, or `"The service <name> (<id>) holds
  its port N"` when the listener belongs to another service of this workspace; the same text when the service is
  not alive and another program answers on its port (it can never start then, ORCH-5305). The row's `health` then
  carries `taken` = `{port, pid, name, service}` (kept in the state file as `watch.holder` until the next pass).
  Where the listener cannot be read (Windows, no `lsof`) the connect alone counts and no program is named.
  A service the person stopped is not checked (`"Stopped, so not checked"`) and never failing.
- A failure = a failed health check, or a start the platform did by itself since the last pass (driver `runs()`:
  launchd `runs` from `launchctl print`, systemd `NRestarts`; starts through orch move the baseline and do not
  count). 3 failures within 10 minutes = `failing` (row `state: "failing"`).
- Failing raises ONE question with `orch ask --by agent:services` on `made_by.ticket`, else on the add-on's own
  ticket titled `Services: <name> keeps stopping` (found by title, else `orch ticket new`): text `<name> keeps
  stopping: it failed N times in the last 10 minutes. Affected: <depends>. Restart, Stop or Look into it?` (no `Affected`
  sentence without `depends`; never guessed from names), options Restart / Stop / Look into it,
  recommended Restart, or Look into it from 5 failures on (kept as `suggested`, the page's filled button).
  While another program holds its port, the text adds `<who> holds its port N, so Restart cannot help.` (for a
  share also `Sharing the folder again moves it to a free port (orch services share).`) and Look into it is
  recommended, never Restart; the row's question says the same. No second question while it is open (its id is in the state file).
  When another service has the same name, `<name>` in the question is `<name> (<id>)`, so each service gets its own
  question (ORCH-1683). Before asking, the pass looks on the ticket for an open, unanswered `services:health`
  question that starts with `<name> keeps stopping: ` and takes it over (a pass that ended between asking and saving, #1401).
- Answers (no new act verbs): the next pass reads the ticket in its own process (no program start) and acts once (the state is
  written before acting): Restart = `restart`, Stop = `stop`, Look into it (or any other text) = nothing, one
  `orch log` line on the ticket. A question taken back by someone ends it too.
- Windows, the person not signed in at the computer (a sign-in over SSH is none): a service that should run is not
  failing and nothing is asked; its health reads `Waiting for sign-in: Windows runs a service only while you are
  signed in at this computer`, `start`, `restart` and `add --start` say the same. One without `auto` is then stopped
  until it is started through orch (ORCH-6669).
- After a restart of the computer (macOS and Linux, ORCH-6868) the first round starts each service that ran before it
  and does not run yet, also one without `auto`; a failed start is tried again in the next rounds, 5 tries in all.
  Never one the person stopped, one that was down before the restart, one that finished, an adopted one, or one whose
  folder is missing. For 10 minutes from the first check after the restart no failure is counted and nothing is asked;
  counts from before it are dropped. The health in the row is shown as always.
- Healthy 10 minutes in a row (alive, answering, not started again) clears failing and takes an open question back
  (`orch ask <ticket> --take-back qN "<name> runs fine again for 10 minutes."`).

## Turning it off
`orch addon remove services` removes the skill and AGENTS block and the command; tickets and the core keep working.
Records and logs stay (unless `--purge`), and services already handed to the computer keep running: remove them
first (`orch services remove <id>`) if they should stop. The command names every service that stays, with
`orch addon add services` as the way back, and `--purge` is refused while one is left (its record is what lets orch
remove it). `orch uninstall` never runs an add-on that is off: it refuses with those names and the same next step
(ORCH-5502).
`orch uninstall` does that for every service by itself (`leave`), so nothing of orch keeps running or starts again
at the next sign-in, and `uv tool uninstall` can remove orch's folder (a running Windows keeper holds it).

`act list -- services --json` returns the same read-only object as `list --json`, for the dashboard ticket preview section. The dashboard matches `made_by.ticket`, shows only running rows with a port, and uses `url` when supplied. No start or stop is implied by this read.
