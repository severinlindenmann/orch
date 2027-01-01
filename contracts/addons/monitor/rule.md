# Monitor rule (`orch.monitor.rule/1`)

A rule says what Monitor watches, when it counts, what happens then and who is told. Helpers set rules up for what
they start; people set them up, switch them on or off and allow one wider. A small program checks them every 10
seconds; no AI is involved in the checks (R4.6). Concept: ORCH-3562 sections 3, 4 and 11 (owner picks 9 Dec);
built: ORCH-3576 (step 1), ORCH-3577 (step 2, this text), ORCH-3578 (other computers).

Schema: `rule.schema.json`. Examples: `examples/*.json` (each one is read by Monitor as written);
`examples/refused/*.json` are rules Monitor refuses, each with the start of its plain-words refusal in `_refused`.
The tests read both folders (`workspace-addons/monitor/tests/test_rule_contract.py`).

## Where rules live
- Rules a helper or a person adds: one plain JSON file each, `.orch/addons/monitor/rules/<id>.json` (R1.3, readable
  and fixable by hand; gitignored, this computer only). A file that cannot be used is skipped with plain words in
  `orch monitor rules` ("Not used: ..."), never a crash and never an action.
- Built-in rules ship in code (ids `b-...`); a person's changes to them (on/off, numbers) are in
  `.orch/addons/monitor/builtin.json`.

## One model for every target
`watch` names one kind of target; the metric in `when` must be one of that kind's numbers, and `then.do` one of its
actions (refused in plain words otherwise):

| watch | numbers (`when.metric`) | then.do |
|---|---|---|
| `{"computer": "this"}` | `cpu_pct`, `memory_pct`, `load_per_core`, `helpers`, `swap_gb`, `file_events_gb` (this computer, a Mac: memory of the macOS service that notes file changes), `down` | tell, suggest (also `"offer": "lower"`), hold_starts (built-in only) |
| `{"disk": "orch" \| "main" \| "external" \| "*" \| <disk id>}` (every disk of the computer, inside and external) | `free_gb`, `free_pct`, `days_to_full` | tell, suggest, hold_starts (built-in only) |
| `{"folders": <catalogue entry>}` | `size_gb`, `count`, `can_go_gb` | tell, suggest, clean |
| `{"programs": <pattern>, "started_by": "orch" \| "anyone", "ticket": <t_...>}` | `count`, `memory_gb`, `cpu_pct`, `oldest_min`, `leftover` | tell, suggest (`"offer": "stop"` or `"lower"`), lower, stop |
| `{"service": <name>}` | `down` | tell, suggest |

`when.and` (optional) names a second number of the same target with its own threshold and clear level, e.g.
`{"metric": "load_per_core", "over": 1.0, "for": "5m", "clear": 0.8, "and": {"metric": "cpu_pct", "over": 70, "clear": 50}}`:
the rule counts only while both are past their thresholds, and clears as soon as either is back on its safe side.

`computer` is `this` (default), `others` or the name of a computer added with `orch monitor computer add`; on other
computers a rule watches the computer or its disks and only tells or suggests.

A program pattern is a regular expression on the program name and command line (the command line is read, never
stored); a slow pattern (a repeat in a repeat, a back reference, more than 2 repeats) is refused. Program groups are
counted per ticket: "more than 2" means more than 2 of one run.

## Who may do what (owner pick C: helpers act inside guard rails and report)

| A rule that ... | made by a helper | state when added | turned on by |
|---|---|---|---|
| tells or suggests | any | `on` | at once |
| stops programs its own ticket's helper started (`watch.ticket` = its own ticket, `started_by` orch) | the helper of that ticket (the default for a helper's stop rule) | `on` | at once: `allowed_by` = `own run: <helper> <time>` |
| slows down programs its own ticket's helper started (`lower`) | the helper of that ticket | `on` | at once, as above |
| cleans `test-homes`, `pytest-temp` or `vm-run-logs` (finished runs' throwaway folders), or `orch-data` (orch's own old data, which the core also cleans once a day) | any helper with a ticket | `on` | at once, as above |
| stops or slows down programs of other runs (`orch monitor rule add ... --any-ticket`) or cleans another entry | a helper | `trying` | only the person: the card on the helper's ticket, the Monitor page, or `orch monitor rule on` in their own terminal |
| may stop or slow down programs helpers did not start (`wide: true`, `started_by: anyone`) | never a helper (`orch monitor rule wide <id>` is a person's act) | `trying` | only the person |
| holds new helper starts | never a helper; built-in rules only | | |

A **try run** (`state: trying`) only records what the rule would do: the audit log line `try: true` with the names,
count and memory (or folders and size). After 3 try runs, or one and a day, Monitor puts ONE card on the rule's
ticket (question kind `monitor:rule`, contracts/addons/question-kinds.md): what it would have stopped or removed,
`Turn on` · `Keep trying` · `Later`. Only a person's own proven answer acts; a helper's answer is refused with a line
on the ticket. `Keep trying` asks again after 3 more try runs; `Later` does not ask again until the rule changes.
`orch monitor dry-run <id>` shows what a rule would do right now and counts as a try run.

`allowed_by` is written only by the act that turned the rule on; `allowed_hash` is a hash of `watch`, `when`,
`then`, `computer` and `wide` at that moment. A rule changed after it (by hand or by a tool) goes back to `trying`
and counts its try runs again. `off_by` (a person turned it off) and `braked` (it hit its limit in two episodes in a
row) keep a rule for the person: its helper can not turn it on again or remove it, and while such a rule waits, the
ticket's new stop and clean rules start as try runs too.

## Slow down instead of stop (`lower`, macOS, ORCH-6863)
`{"do": "lower"}` gives the matching programs, and all they started, the background priority of macOS: they go on
running and get the processor when others leave some. New matching programs follow on every look while the rule
counts, so the limit an hour below does not apply; one line per episode goes on the ticket.
- Undo: a person (or the helper, for what its own rule or click slowed down on its own ticket) with `orch monitor raise <ticket>` or the button; when the rule is
  off, removed or ended; when Monitor stops. Never because the rule's number went down: a slowed program uses less, and
  the rule would switch on and off. A program given full speed by hand is not slowed down again.
- A helper can not end a rule that holds programs low on a person's yes. A click on a suggestion holds until it is
  taken back, whatever becomes of its rule. What a slowed program starts later is slow too and is put on the list.
- What is low is written in `state.json` (`lowered`) before the change, so a crash leaves nothing low for good.
- Programs that are low already are left alone. File writes of a slowed program wait while the disk is busy.
- Linux and Windows: refused in plain words; use tell, suggest or stop.

## Guard rails (every rule, also an allowed wider one)
- Never touched: system programs and services (PID 1, the never list: launchd, WindowServer, Finder, sshd,
  explorer.exe, ...), other users' programs, orch itself (CLI, dashboard, Monitor, relay client), a helper session
  itself (stopped with `orch run stop`, never killed), and the person's open apps (a macOS app bundle's program, a
  Windows program from Program Files or the Store) unless a helper run's launch record says the helper started it.
- "Started by a helper" = a launch record kept by the runner (run, ticket, pid and the program's start time); a pid
  is acted on only while its start time still matches.
- A stop is polite first (SIGTERM, Windows close), children first; force after 20 s, after the same start check.
- A clean only removes entries of Monitor's catalogue (`orch monitor clean --list`), never a path.
- At most 3 actions an hour per rule (`limits.per_hour` 1 to 3) and 10 stops an hour on the computer; a rule that hits
  its limit in two episodes in a row goes back to `trying`. One action, then a post-check; the next only after a gap.
- One action at a time on the computer, across workspaces (a lock file in the user's orch folder).
- `orch pause` stops every stop and clean; it never lifts a hold (a full disk still holds new starts).
- Every action is written: an intent line before and the result after in `.orch/addons/monitor/actions.jsonl`
  (`orch monitor log`), and a line on the ticket ("Monitor stopped 1 program(s) this ticket's helper started
  (Simulator, 1.2 GB): rule '...'") on the ticket whose helper started the programs, or else on the rule's ticket.
- A helper rule ends with its ticket (`ends: ticket_done`, the default when it has a ticket).

## CLI
    orch monitor rule add --watch "programs:Simulator" --when "count>2 for 10m" --then stop --pick oldest --keep 2
    orch monitor rule add ... --any-ticket          # a helper's rule for every run's programs: try run + yes
    orch monitor rules | rule show <id>             # state, what it does, the last try run
    orch monitor dry-run [<id>]                     # what it would do now; changes nothing
    orch monitor rule on|off|remove <id>            # a helper: only its own ticket's own-run rules
    orch monitor rule wide <id>                     # a person: let one program rule reach programs helpers did not start
    orch monitor rule add --watch "programs:node" --when "cpu_pct>600 for 1m" --then lower
    orch monitor raise <ticket>|other|all           # full speed again
    orch monitor log [--rule <id>] [--ticket <id>]  # what the rules did (the audit)
