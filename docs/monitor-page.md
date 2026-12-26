# Monitor: page, Home row, ticket notices, phone (ORCH-3562, part M2)

Owner picks of 9 Dec: page **C** (one plain sentence first), **Lean** numbers (four per computer, the rest behind
Details), one model for every target with every disk of every computer, other computers over SSH and winvm.
The core of the add-on (collectors, rules, guard rails, the check loop, `orch monitor`) is part M1 (`docs/monitor.md`).
This part only turns M1's plain status into words and screens. It never reads files, processes or the clock.

## Files

| File | What |
|---|---|
| `workspace-addons/monitor/src/orch_monitor/words.py` | Every sentence a person reads about a computer: the page's first sentence, the Home rows (`needs_rows`), the phone text (`phone_text`), the ticket lines (`stopped_notice`, `hold_notice`, `cleaned_notice`) and the plan card of a rule that waits for a yes (`plan_card`) |
| `workspace-addons/monitor/src/orch_monitor/page.py` | `build(status)` → the page model (`orch.monitor.page/1`) that `web/monitor.js` draws |
| `workspace-addons/monitor/src/orch_monitor/web/index.html`, `monitor.js` | The page, on the master kit only (`widgets.css` Monitor, gallery entry "Monitor") |
| `workspace-addons/dashboard/mockup/monitor/` | Mockup screens: `monitor.html` (page C), `monitor-computers.html` (every computer), `monitor-cards.html` (Home, ticket, Review card, phone) |

## Reading M1's API

`page.from_api(status, rules, actions, history)` turns M1's documents (`docs/monitor.md`: `orch.monitor.status/1`,
`rules/1`, `actions/1`, `history/1`) into the input below; the page server answers `GET /api/page` with
`page.build(page.from_api(...))`. A stop button shows only where M1 has a stop suggestion for that ticket (its `stop`
takes the suggestion id); What can go's Remove sends the catalogue entry.

## Input of `build()` (page-side shape)

Example: `workspace-addons/monitor/tests/fixtures/status-busy.json`. Unknown fields are ignored; a missing number shows
as nothing, never as a false alarm.

- `generated_at` (UTC, `Z`), `paused` (orch pause is on).
- `computers[]`: `id` (`this` for the computer orch runs on), `name`, `kind` (`this` · `vm` · `server`), `reach`
  (`ssh:<alias>` · `winvm:<clone>` · null), `production`, `up`, `last_seen`, `may` (`own` · `wider` · `tell`),
  `cpu` {`busy` %, `cores`, `load`, `trend[]`}, `memory` {`used_gb`, `total_gb`, `pressure` `low|medium|high`,
  `swap_gb`, `trend[]`}, `disks[]` {`id`, `label` or `name`, `mount`, `external`, `orch` (the disk orch is on),
  `free_gb`, `total_gb`, `full_in_days` (null unless the 6 h trend is steady), `held` (a rule holds new helpers for this disk: its tone is full), `trend[]`}, `helpers` {`running`,
  `waiting`, `trend[]`}, `processes`.
- `hold` {`on`, `why` `memory|disk`, `since`, `waiting`}: built-in rule "new helpers wait" (this computer only).
- `groups[]`: programs by ticket, from launch records: `id`, `computer`, `ticket` (key), `title`, `programs[]`
  {`name`, `count`}, `cpu`, `memory_gb`, `disk_gb`, `since`, `run_done`, `can_stop` (verified run-owned), `stop`
  {`name`, `count`} (what a stop would end).
- `others[]` {`computer`, `count`, `memory_gb`, `names[]`}: programs not from orch.
- `can_go[]` {`computer`, `entry` (clean catalogue name), `count`, `gb`, `auto` (self-cleaning on, q4)}.
- `rules[]` {`id`, `title`, `builtin`, `state` `on|trying|off`, `computer`, `when`, `then` (plain words) or
  `describe` (the finished sentence, `words.rule_sentence`; never M1's technical `rules.describe` line), `made_by` (ticket key), `last` {`at`, `text`}}.
- `actions[]` {`at`, `computer`, `rule`, `do`, `ticket`, `text`}: the audit, newest wins; `text` is already plain words.

## The Rules card (ORCH-5054)

Full width under the helpers and What happened. Each rule is its title and one sentence made from its own numbers
(`words.rule_sentence`), so a changed number changes the sentence. A rule for another computer shows only when that
computer is connected; else one line says how many wait. The technical line stays in `orch monitor rules`.

## Clicks (`orch monitor act <verb> --by <person> --json -- <target>`)

| verb | target | from |
|---|---|---|
| `stop` | a group `id` (from M1: its suggestion id `s_...`) | the sentence's first button, a ticket's row, the Home row |
| `clean` | `<computer>:<entry>` (from M1: the entry) | What can go (entries that are not removed by themselves) |
| `on` / `off` | a rule `id` | Rules (a person's act: `who = "people"`) |

## The dashboard tab (`orch monitor view --json`, ORCH-3681)

`cli.view_doc` sends the four numbers, Needs a look, then the blocks of `charts.py`, then the rules table:

- **How busy, last 24 hours** (chart, half): one bar per hour, the busiest processor and memory reading of the hour.
- **Disk free, last 30 days** (chart, half): one bar per day, the lowest free space of the orch disk that day.
- **What Monitor did lately** (list): the newest 8 tells, waits, cleans, suggestions and stops (checks, clears and
  rule edits are left out), the rule's title plus only what it adds.

Hours and days without a reading are left out, never drawn as zero; a history shorter than the span says
"Since <time>" as the chart's quiet text. No history at all shows the chart's empty state.

## The live card and the dashboard entry (ORCH-3681, owner 10 Dec)

The dashboard's Monitor entry shows this page (`[page] path = "/"` in `orch-addon.toml`); before it fell back to the
plain view (`orch monitor view`), so page C was never seen. The "Last hour" card is a live card: per number a big
value with its unit, one state word (`page.STATE`), a line under it and an area chart (`UI.areaChart`, master kit) on a
fixed scale with the built-in rule's limit dashed (processor and memory 90%, disk 20 GB free). A switch Hour · Day ·
Month redraws the charts; the big numbers stay "now". Disk in the Hour view is a capacity bar (it hardly moves in an
hour). The page model's `views.this.ranges` (`charts.ranges`) holds the three spans: hour = every reading, day = the
busiest reading per hour (lowest free disk), month = the same per local day, each `{start, end, step, first, points}`.
A short history is drawn from where it starts ("History starts ..." under the row), never stretched or shown as zero.
Only this computer has a history: another computer shows no trend. "What happened" uses `charts.action_line`, the same
words as the dashboard view; the same line twice in a row is one row with "2×".

## Where the news shows (one cause, one row)

- **Home** (`needs = true`): `monitor:hold:<computer>` (helpers wait; tone bad; the stop button; `phone: true`),
  else `monitor:disk:<computer>` (nearly full: bad, full soon: warn), `monitor:down:<computer>` (a computer that does
  not answer; its other rows stay quiet).
- **Phone**: the row's `phone_text`: "This Mac: memory full" / "3 Simulators for ORCH-1234 use 9.2 GB. New helpers
  wait. Tap to stop them."
- **Ticket**: one history line per action on the ticket whose helper started the programs (`stopped_notice`), the
  hold line (`hold_notice`), the clean line (`cleaned_notice`).
- **Review**: a rule that stops or removes beyond the helper's own run waits in a try run; its card is `plan_card`
  (`orch ask --plan`, options Turn on / Keep trying / Later, Turn on recommended).
