# Monitor (add-on `monitor`, ORCH-3562)

Monitor watches the computer orch runs on: processor, memory, every disk (inside and external) and the programs
helpers start. **Rules** say what counts as too much and what happens then. A small program checks every 10 seconds;
no AI does checks (R4.6). It is a default add-on (`recommended = true`): `orch init --recommended` turns it on.

Owner picks (ORCH-3562 cards): q2 watch orch's folders + this computer by default; q3 stop only programs orch
started, a person may allow one rule wider; q4 self-cleaning on only for finished-run test folders and temp; q8/q13
one model for every target, every computer lists all its disks; q10 helpers act inside guard rails and report;
q11 lean: four numbers, the rest behind Details; q12 page C.

Step 1 (M1) is the core: collectors, rules engine, guard rails, built-in rules, CLI, JSON API. The page
(page C, M2) builds on the API below. Step 3 (ORCH-3578) reads other computers over SSH and winvm: same documents,
more `computers` (section "Other computers").

## What it watches: one model for every target

| Target kind | Found how | Numbers (`when.metric`) | Actions allowed |
|---|---|---|---|
| `computer` | this one, and every computer added with `orch monitor computer add` | `cpu_pct` processor busy, `memory_pct` memory pressure, `load_per_core`, `helpers`, `swap_gb`, `down` (other computers: 1 when it does not answer) | tell, suggest, hold_starts (this one only) |
| `disk` | every mounted volume (`df -kP`, Windows drives); `orch` = the one the workspace is on | `free_gb`, `free_pct`, `days_to_full` (only when it shrinks steadily over 6 h; a "full in N days" warning ends once the disk is roomy again or stops filling) | tell, suggest, hold_starts |
| `folders` | a catalogue entry (below) | `size_gb`, `count` (that can go), `can_go_gb` | tell, suggest, clean |
| `programs` | a pattern; `started_by: orch` = only programs with a launch record of a helper run | `count`, `memory_gb`, `cpu_pct`, `oldest_min`, `leftover` (a finished run left them, or they run from a deleted helper copy or test folder as a child of launchd; 10 min) | tell, suggest, lower (macOS), stop |
| `service` | `[monitor] services` in `.orch/config.toml`: a port or a process pattern | `down` | tell, suggest |

Memory is **pressure** (memory that is not available; cache counts as free: macOS memorystatus level, Linux
MemAvailable/PSI, Windows available MB), never plain "used". No extra package is needed: the collectors use the
system's own read-only tools (`ps`, `df`, `sysctl`, /proc, the Windows API).

## Rules

One plain JSON file per rule in `.orch/addons/monitor/rules/<id>.json` (schema
`contracts/addons/monitor/rule.schema.json`, R1.3: readable and fixable by hand):

```json
{"schema": "orch.monitor.rule/1", "id": "r_ab12cd34", "title": "No more than 2 Simulators",
 "watch": {"programs": "Simulator|simctl", "started_by": "orch"},
 "when": {"metric": "count", "over": 2, "for": "10m", "clear": 2},
 "then": {"do": "stop", "pick": "oldest", "keep": 2},
 "tell": "starter", "limits": {"per_hour": 3}, "state": "trying",
 "ticket": "t_abc123", "ends": "ticket_done", "made_by": "agent:claude"}
```

- `when`: a threshold (`over` or `under`) that must hold `for` a while, a `clear` level on the safe side
  (hysteresis: it never flaps) and an optional `trend` (`rising` / `falling`, last 30 minutes). `and` names a second number that must be past its threshold too.
- `then.do`: `tell` (Home, the ticket), `suggest` (a card with one button), `hold_starts` (new helpers wait; built-in
  rules only), `lower` (programs, macOS: less processor, they go on running; `suggest` with `"offer": "lower"` puts
  it on a button), `stop` (programs), `clean` (a catalogue entry, never a path).
- `tell`: `starter` (the ticket whose helper started the programs), `home`, or a ticket id.
- A helper's rule ends with its ticket (`ends: ticket_done`), so rules never pile up.

### Built-in rules

| id | Watches | Does | State |
|---|---|---|---|
| b-memory-busy | memory pressure > 90 % for 5 min (clear 80) | new helpers wait | on |
| b-load-busy | load per core > 1.0 (clear 0.8) and processor busy > 70 % (clear 50), both for 5 min; ends when either is back under its clear level (Windows has no load) | new helpers wait | on |
| b-disk-reserve | orch disk < 10 GB free for 1 min (clear 12) | new helpers wait (also while `orch pause`) | on |
| b-disk-low | orch disk < 20 GB free for 5 min | suggest | on |
| b-disk-full-soon | orch disk full within 2 days for 30 min (never while more than 25% of it is free) | suggest | on |
| b-load-lower | load per core over 1.5 for 5 min (clear 1.0), macOS | suggest: Slow down the programs of the ticket that uses the most processor (ORCH-6863) | on |
| b-file-events | memory of fseventsd, the macOS service that notes file changes, over 1 GB for 10 min (clear 0.5), macOS | tell: restart the computer when it suits you, nothing else frees it (ORCH-6815) | on |
| b-leftover-programs | programs a finished helper run left behind, or programs of a deleted helper copy or test folder (`~/.orch-test`, `~/orch-wt`, orch's copies), 10 min | stop, politely, children first (owner 12 Dec, ORCH-4025) | **on** |
| b-heavy-programs | more than 12 Simulator/xcodebuild/pytest/node/browser programs from helpers, 10 min | suggest | on |
| b-test-homes | finished test folders in `~/.orch-test` | clean | **on** (q4) |
| b-pytest-temp | old pytest temp folders | clean | **on** (q4) |
| b-vm-run-logs | Windows test run folders older than 3 days | clean | **on** (q4) |
| b-uv-cache, b-npm-cache | the caches over 5 / 3 GB | clean (prune / verify) | try run |
| b-simulators | Simulator devices whose system is gone | clean (`simctl delete unavailable`) | try run |
| b-simulator-systems | Simulator systems not used for 14 days | clean (`simctl runtime delete`) | try run |
| b-xcode-build-data | Xcode build data of projects not built for 14 days | clean | try run |
| b-helper-worktrees | helper copies over 20 GB | suggest | on |
| b-orch-folders | the workspace's `.orch` over 10 GB | tell | on |
| b-others-down | another computer does not answer for 3 min | tell | on |
| b-others-memory, b-others-load | memory pressure > 90 % / load per core > 1.0 for 5 min on another computer | tell | on |
| b-others-disk, b-others-disk-soon | a disk of another computer < 10 % free for 5 min / full within 2 days | tell | on |

A person switches a built-in rule on or off (`orch monitor rule on|off <id>`); the change is kept in
`.orch/addons/monitor/builtin.json`.

### Clean catalogue (the only things Monitor ever removes)

| Entry | What | Can go when |
|---|---|---|
| test-homes | `~/.orch-test/{orch-check-*,e2e-*}` / `{clickthrough-*,pr[0-9]*,pytest-*}` | untouched 4 h / 1 day |
| pytest-temp | `$TMPDIR/pytest-of-$USER/pytest-*` | untouched 30 min |
| vm-run-logs | `~/.orch-test/winvm-runs/20*` | untouched 3 days |
| uv-cache, npm-cache | `uv cache prune` (both uv caches), `npm cache verify` | a fixed command, no path |
| simulators-unavailable | `xcrun simctl delete unavailable` | a fixed command |
| simulator-systems | `xcrun simctl runtime delete --notUsedSinceDays 14` | a fixed command; needs an Xcode that has it |
| xcode-build-data | `~/Library/Developer/Xcode/DerivedData/<project>-<28 letters>` | untouched 14 days, and neither Xcode nor a build runs |
| orch-data | this workspace's old run logs, left-over temp files, details of old runs | past their limit (`orch doctor data`); the core also does it once a day by itself |
| orch-folders, helper-worktrees | sizes only | never cleaned |

A size is exact when the 3-second walk sees the whole folder. A bigger folder is estimated from folders picked at
random; each look (every 15 minutes) adds more of them, so the number is rough at first and gets better.

A folder candidate is a direct child of its root, owned by this user, not a link or junction, not anyone's current
folder, and its identity (device, inode, mtime) is checked again right before it is removed. Read-only test leftovers
are made writable first. This takes over the hand-made bridge `~/orch-dev/scripts/disk-clean.sh` (ORCH-3562 c7).

## Guard rails (always)

- **Own run at once, wider after a try run** (owner q10, option C; ORCH-3577): a helper's stop rule for the programs
  its own ticket's helper started, and its clean of finished runs' throwaway folders (test-homes, pytest-temp,
  vm-run-logs), is on at once and writes each action on the ticket. Every other stop or clean rule starts as
  `trying`: it records "would stop 3 Simulators (9.1 GB)" in the log and on the rule, and does nothing.
  `orch monitor dry-run [<id>]` shows the same on demand.
- **Who turns a wider rule on**: a person only (`orch monitor rule on <id>` in their own terminal, the dashboard
  click, or the `monitor:rule` card Monitor puts on the helper's ticket after 3 try runs or one and a day). A helper's
  answer on that card is refused. `allowed_by` and a hash of what the rule does are stored; editing the rule later
  puts it back to `trying`. The format: contracts/addons/monitor/rule.md.
- **Only orch's programs**: launch records (the helper run's process tree, recorded every look, with each program's
  start time) decide "started by orch". The start time is checked again right before every signal, so a reused pid is
  never hit. Never: pid 0/1, other users, Monitor and its parents, the helper session itself (`orch run stop`), the
  never list (system programs, the person's desktop, orch itself, the shared Simulator service). A person may allow
  one rule wider (`orch monitor rule wide <id>`; back to a try run).
- **Polite, then force**: SIGTERM (Windows `taskkill`) to the program and what it started, children first; force after
  20 seconds (Windows `taskkill /T /F`; also when a console program refused the polite `taskkill`). On Windows the
  start times come from the system (`GetProcessTimes`), so launch records and the check before a signal work there.
- **Limits**: at most 3 actions an hour per rule, 10 stops an hour on the computer; a rule that hits its limit in two
  episodes in a row goes back to `trying` and says so on Home (self-brake).
- **Suggestions** (the one-button cards) are dropped when their rule stops firing and after 24 hours; pressing one runs the same pause and limit checks as a rule's own action.
- **Time budget**: all system tools (`ps`, `df`, `sysctl` ...) of one look share 20 seconds; a tool that does not answer is left out of that look and named by `orch monitor doctor`.
- **Slow down** (`lower`, ORCH-6863): the background priority of macOS, the one way a normal user can undo from outside.
  Undone by hand (`orch monitor raise`), when the rule goes and when Monitor stops, never by the rule's own number. No
  limit an hour: new matching programs follow on every look. What is low is saved first (`lowered` in state.json).
  Contract: contracts/addons/monitor/rule.md.
- **`orch pause`** stops every stop, slow down and clean. It never lifts a hold (a full disk must still hold new starts).
- **One action at a time** on the computer (a lock in the orch folder, across workspaces).
- **Audit**: `.orch/addons/monitor/actions.jsonl`: the intent before, the result after, then a post-check. Program
  names only (never command lines); every text goes through the secret hider (R5.2). Capped at 1 MB (one old file).
- **Notice on the ticket** that started the programs: "Monitor stopped 2 program(s) this ticket's helper started
  (Simulator, 4.2 GB): rule 'No more than 2 Simulators'."
- A missing or stopped Monitor never blocks work (R1.1): `before-start` answers go unless its loop runs and a hold
  rule fires. A hold never outlives its cause (ORCH-3888): a loop that has not looked in 3 rounds holds nothing
  and `before-start` starts it again (at most once in 10 minutes); a hold the loop did not confirm in 3 rounds does not
  hold; a load hold lifts at `before-start` as soon as the load per core is under the rule's clear value.
- **Load spikes** (ORCH-4025): when the load per core is over 2.5, the loop writes one record a minute at most to
  `spikes.jsonl` (last 200): the load, programs by name and by processor (names only), programs per helper ticket,
  other users' programs (the Mac CI runner) and the host slot holders (`orch.hostslots`).
  `orch monitor spikes [-n 10] [--json]` shows them.

## CLI

Every command takes `--json` and ends with the next step (R2.7).

```
orch monitor [now]                    the sentence, four numbers, disks, helpers by ticket, what needs a look
orch monitor rules                    every rule: state and what it does
orch monitor rule show|on|off|wide|remove <id>
orch monitor rule add --watch "programs:Simulator" --when "count>2 for 10m" --then stop --pick oldest --keep 2
orch monitor dry-run [<id>]           what the rules would do now; changes nothing
orch monitor tick                     one look now, with the actions the rules allow
orch monitor log [--rule R] [--ticket T] [--limit N]
orch monitor history [--span 1h|1d|30d]
orch monitor clean --list | clean <entry|suggestion>
orch monitor stop <suggestion>
orch monitor lower <suggestion>              slow its programs down
orch monitor raise <ticket>|other|all        full speed again
orch monitor start | stop | status | run      the background loop (orch start runs it)
orch monitor doctor                   why it looks wrong: last failed look, size of its log and files
orch monitor computers                other computers and their numbers
orch monitor computer add <name> --ssh <host> | --winvm <clone> [--vm] [--production]
orch monitor computer check|remove <name>
```

`--watch`: `programs:<pattern>`, `disk:orch|main|external|*|<id>`, `folders:<entry>`, `service:<name>`, `computer`.
`--when`: `<metric>><n>` or `<metric><<n>`, then optional `for 10m`, `clear <n>`, `rising|falling`.
`--computer`: `this` (default), `others` (every added computer) or one computer's name.

## Other computers (ORCH-3578, owner q9 + q13)

Every computer shows its own numbers and all its disks, inside and external; the same numbers and rules apply there,
and the page shows one card per computer. Monitor reaches them over the access the person already has; nothing is
installed there, nothing listens there, nothing new is opened to the internet (R5.1).

| Reach | How | What runs there |
|---|---|---|
| `ssh:<host>` | the person's `~/.ssh/config` and ssh-agent; `BatchMode=yes` (never a password prompt), host-key check on, 10 s to connect, 25 s at most, 256 KB answer cap, `--` before the host | one fixed read-only `sh` line (`remote.LINUX_PROBE`): `/proc/loadavg`, `/proc/stat` twice a second apart, `/proc/meminfo`, PSI, `df -kP`, `ps -eo ...,comm=` (program names, never command lines) |
| `winvm:<clone>` | `winvm run`, only while `winvm ls` says the VM runs: Monitor never starts a VM | the fixed read-only `probes/windows.ps1` (CIM processor and memory, `Get-Volume`, `Get-Process` names and memory): one JSON line |

- **One look a minute** per computer, in a few worker threads: the 10-second loop never waits for a slow computer.
  `orch monitor tick` and `computer check` wait for the answer; `orch monitor` without the loop shows the last looks
  and never reaches out; a look older than 5 minutes shows no numbers (`state: "unknown"`, start the loop).
- **Down**: a computer that does not answer has `up: false`, `state: "down"`, `problem` (one plain line through the
  secret hider) and `last_seen`. Its other alerts go quiet at once (its targets go away); `b-others-down` speaks
  after 3 minutes. A stopped VM is `state: "stopped"`: no alarm.
- **Read only in step 3**: rules on other computers watch the computer or its disks and do `tell` or `suggest`;
  they never hold this computer's helpers. Stopping or cleaning there comes after step 2 (ORCH-3577) proved itself
  and a person allows it per computer; production servers (`--production`) then still only warn and suggest unless a
  person allows more. Each entry says `may: "tell"`.
- **Credentials**: none in Monitor's files. `computers.json` (`contracts/addons/monitor/computers.schema.json`)
  keeps a name, `ssh:<host>` or `winvm:<clone>`, `server` or `vm`, production yes/no. `remote.json` keeps the last
  looks: numbers and disks, never the process table.
- **Keys of other computers' targets**: `computer:<name>`, `disk:<name>/<disk id>`; alerts carry `computer`.

## JSON API (stable contract for the page, the phone and helpers)

The background process (`orch monitor start`, started by `orch start`) serves a loopback API at the `url` of
`orch monitor status --json` (`http://127.0.0.1:<port>`, default port 8441), fenced by the shared UI origin checks
(`orch_ui.origin.check_request`); the dashboard reaches it through its add-on proxy. `/api/` answers only when the
dashboard vouches for a signed-in person (`orch.pagesession.vouched_for`), else 403 "Sign in to …", this computer's
own address too; without the dashboard, use the CLI. It only reads: every change is a
click the dashboard runs as the person, `orch monitor act <verb> --by <person> --json -- <target>`. The same documents
come from the CLI with `--json` (one implementation, R4.3). Additive only: keys may be added, never removed or
renamed. A number the OS does not give is `null`, never 0.

| GET | Document | CLI |
|---|---|---|
| `/api/status` | `orch.monitor.status/1` (schema: `contracts/addons/monitor/status.schema.json`) | `orch monitor now --json` |
| `/api/rules` | `orch.monitor.rules/1` | `orch monitor rules --json` |
| `/api/actions?limit=N&rule=<id>&ticket=<t_id>` | `orch.monitor.actions/1` | `orch monitor log --json` |
| `/api/history?span=1h\|1d\|30d` | `orch.monitor.history/1` | `orch monitor history --json` |
| `/ready?c=<hex>` | `{pid, mac}`: HMAC-SHA256(start nonce, challenge), the dashboard's identity check | |
| `/api/page` | `orch.monitor.page/1` (the page's model, `docs/monitor-page.md`) | |
| `/` | the Monitor page (`web/index.html`, from M2) | |

Bad query values answer 400 `{"error": "<plain words>"}`; any other method 405.

### `orch.monitor.status/1`

```json
{
 "schema": "orch.monitor.status/1",
 "generated_at": "2026-12-09T15:02:10Z",
 "live": true,
 "paused": false,
 "sentence": "New helpers wait: Memory short: new helpers wait: This computer memory_pct 93.8.",
 "tone": "bad",
 "computers": [{
   "id": "this", "name": "dev-mac", "os": "macOS", "up": true, "last_seen": "2026-12-09T15:02:10Z",
   "four": {"cpu_pct": 41.0, "memory_pct": 93.8, "disk_free_gb": 172.7, "days_to_full": null, "helpers": 3},
   "details": {"cores": 12, "load": [8.7, 12.4, 13.3], "load_per_core": 0.73, "memory_total_gb": 20.0,
               "memory_available_gb": 1.2, "pressure_level": "warn", "swap_gb": 0.0, "processes": 960},
   "disks": [
     {"id": "main", "mount": "/", "label": "Main disk", "external": false, "total_gb": 394.5, "free_gb": 172.7,
      "free_pct": 43.8, "orch": true, "days_to_full": null},
     {"id": "volumes-backup", "mount": "/Volumes/Backup", "label": "Backup", "external": true, "total_gb": 931.5,
      "free_gb": 454.7, "free_pct": 48.8, "orch": false, "days_to_full": null}]
 }],
 "holding": [{"rule": "b-memory-busy", "target": "computer:this", "why": "Memory short: new helpers wait: This computer 93.8% memory used",
              "since": "2026-12-09T14:57:10Z"}],
 "alerts": [{"id": "b-leftover-programs|programs:b-leftover-programs:t_abc123", "rule": "b-leftover-programs",
             "title": "Programs a finished helper left behind", "target": "programs:b-leftover-programs:t_abc123",
             "label": ".", "do": "suggest", "value": 3, "since": "2026-12-09T14:40:00Z", "ticket": "t_abc123",
             "ticket_key": "ORCH-1234", "ticket_title": "iOS screenshots", "proposal": "s_1a2b3c4d", "verb": "stop",
             "phone": false}],
 "helpers": [{"ticket": "t_abc123", "key": "ORCH-1234", "title": "iOS screenshots", "status": "done",
              "count": 3, "memory_gb": 9.1, "cpu_pct": 12.0, "ended": true,
              "programs": [{"name": "Simulator", "count": 3, "memory_gb": 9.1}]}],
 "folders": [{"entry": "test-homes", "label": "Test folders of finished runs (~/.orch-test).", "cleanable": true,
              "size_gb": 5.4, "count": 12, "can_go_gb": 3.1, "measured_at": "2026-12-09T14:45:00Z"}],
 "services": [{"name": "shop-preview", "up": true}],
 "problems": []
}
```

- `sentence` + `tone` (`good` / `warn` / `bad`): page C's one plain line first.
- `computers[].four`: the lean four numbers (q11); `details` behind "Details"; `disks`: every disk (q13).
- `holding`: new helper starts wait while it is not empty.
- `alerts`: what needs a look, oldest first. With `proposal`, the card's one button runs
  `orch monitor act <verb> -- <proposal>` (`Stop them` / `Clean up`).
- `helpers`: programs helpers started, by ticket; `ended: true` = left behind by a finished run.
- `live: false`: Monitor's loop does not run; this is one read-only look (rules do not act).

### `orch.monitor.rules/1`

`{"schema", "generated_at", "rules": [<rule> + {"describe", "episodes": [{target, firing, since, value}], "tries",
"last_try": {at, count, ...} | null, "actions_last_hour"}], "problems": ["<file>: <why>"]}`.

### `orch.monitor.actions/1`

`{"schema", "generated_at", "actions": [...]}`, newest first. Each entry has `at`, `rule`, `target`, `do`
(`tell`, `suggest`, `hold_starts`, `lower`, `raise`, `stop`, `clean`, `clear`, `post-check`, `force`, `added`, `on`, `off`, `wide`,
`removed`, `ended`) and what it was about: `try: true` + what it would do (`names`, `count`, `memory_gb` or `entry`,
`gb`, `paths`), `intent: true` before an action, the result after (`stopped`, `names`, `memory_gb`, `pids` /
`cleaned`, `freed_gb`, `refused`), `skipped` (`limit`, `machine limit`, `orch pause is on`, `another action runs`),
`ticket`, `allowed_by`, `by`, `value`.

### `orch.monitor.history/1`

`{"schema", "generated_at", "span", "span_s", "points": [{"t", "cpu", "mem", "load", "helpers", "disk_free_gb"}]}`,
oldest first, at most 500 points: the minute tier for `1h` and `1d`, the 15-minute tier for `30d`.

### Clicks (`[acts.*]`, run by the dashboard as the person)

| verb | target | does |
|---|---|---|
| `on` / `off` | a rule id | turn a rule on / off (a person's act) |
| `stop` | a suggestion id `s_...` | stop the programs it names (checked again first) |
| `lower` | a suggestion id `s_...` | slow the programs it names down (checked again first) |
| `raise` | a ticket, `other` or `all` | full speed again; those programs are not slowed down again |
| `clean` | a suggestion id or a catalogue entry | clean it |
| `seen` | an alert id | hide it until it comes back |

### Other surfaces

- `orch monitor needs --json` (`needs = true`): rows for Home and the phone: `monitor:hold` (tone bad, Home only:
  never sent to the phone, ORCH-4565),
  `monitor:suggest` (one action button), `monitor:alert`.
- `orch monitor before-start --json` (`before_start = true`): `{"go": false, "why": "Monitor: ..."}` while a hold
  rule fires and the loop runs; else `{"go": true}`.
- `orch monitor view --json`: the dashboard tab until the page ships: four stat blocks, "Needs a look", the rules.

## Files

`.orch/addons/monitor/` (gitignored): `rules/`, `builtin.json`, `state.json`, `now.json`, `minutes.jsonl` (1 day),
`quarters.jsonl` (30 days), `actions.jsonl` (+ `actions.1.jsonl`), `computers.json` and `remote.json` (other
computers). Runtime files of the loop: `.orch/run/monitor/`.

## Settings (`[monitor]` in `.orch/config.toml`, `contracts/addons/monitor/config.schema.json`)

```toml
[monitor]
every_s = 10
services = [{ name = "shop-preview", port = 8080 }, { name = "guard", process = "guard\\.sh" }]
```

## Not in step 1

Actions on other computers (after ORCH-3577), the page (M2), phone push beyond the needs rows, restarting services. The core's
`orch doctor pass` still has its own disk/load checks and clean-up (ORCH-104); moving them into Monitor is a later
ticket (one implementation per job, R4.3).
