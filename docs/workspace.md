# Tickets, tasks and evidence

orch keeps your work in **tickets**. A ticket has **tasks**. A task counts as done only with **proof**, called Evidence in orch.
Everything is a plain file in `.orch/` in your project. No server, no account. Words: [wording.md](wording.md).

Lines that start with `$` are run by `e2e/docs_check.py`, so they stay true.

## Make a ticket

```sh
$ orch init
$ orch ticket new "Fix the invoice export"
$ orch check add <id> "Export the file"
$ orch check add <id> "Check it opens"
$ orch ticket edit <id> --owner Anna --due 2026-12-01 --note "Ask finance first"
$ orch ticket summary <id> "Export works, the check is left"
$ orch ticket show <id>
```

Every ticket gets a short key such as `INV-12`: the workspace code and a running number. Use the key anywhere a
command wants a ticket (`orch check add inv-12 "Export the file"`); the id `t_…` keeps working too. `orch init` picks
the code from the folder name (`--code INV` to choose it); `orch config set workspace.code INV` changes it for new
tickets, old keys stay as they are. Numbers are never reused.

`orch ticket new` works only in a folder that `orch init` set up (it has an `.orch/` folder), or below one. Anywhere
else it is refused with "No orch workspace here (no .orch/ folder). Go to your workspace folder, or run: orch init"
and writes nothing.

Owner, due day and note are free text for people. orch never acts on them. The summary is one or two sentences on
where things stand; it is what you see first on the dashboard and the phone.

## Tasks

```sh
$ orch check start <id> c1
$ orch check edit <id> c2 "Check it opens in Excel"
$ orch check move <id> c2 --after c1
$ orch check stop <id> c1
$ orch check remove <id> c2
```

`start` marks the task someone is working on. `remove` keeps the task in the history. `reopen` opens a done task again. `orch check wont-do <id> c2 [--reason "…"]` is a person's decision that a task will not be done: it counts as resolved, needs no evidence, and `reopen` undoes it. Agents cannot set it; they ask. `orch check note <id> c1 "…"` puts a note on a task that is still open (a hand-over, what is left); the task stays open.

## Evidence

A task is done when it has evidence: a command, a note, a file, a link, a commit or a pull request.

```sh
$ orch check done <id> c1  # refused
$ orch check done <id> c1 --command "uv run pytest -q"
$ orch check reopen <id> c1
$ orch check done <id> c1 --file report.csv --title "The export" --role result
$ orch ticket status <id> done
```

When an agent sends a ticket to Review while a step's evidence is changed or failed, the move goes through, with the honest evidence line, and the command prints as its next step: run the checks again and record them with `orch check record`.

`--file` copies the file into `.orch/tickets/<id>/evidence/`. Evidence files are not committed to git (they stay on this
computer). On another computer the ticket shows "file on another computer". Roles: `result`, `check`, `support`.

## Sub-tickets

```sh
$ orch ticket new "Check the totals" --parent <id>
$ orch ticket tree <id>
```

A big ticket can be split into sub-tickets. The parent shows "Sub-tickets: 0 of 1 closed".

A ticket with open sub-tickets waits for them: when its helper finishes, it stays in Waiting and moves to Review by
itself when the last sub-ticket is finished. No new helper is started on it meanwhile. A Review card over open
sub-tickets says how many are open and which ("2 of 3 sub-tickets still open"), does not suggest closing, and its
closing button reads "Close, leave 2 open": the open ones stay open.

## Questions and what needs you

```sh
$ orch ask <id> "Send it to finance now?" --option Yes --option "Not yet" --recommend Yes
$ orch needs
$ orch answer <id> q1 "Yes"
$ orch needs
```

A question that no longer matters (it was answered another way, or the work was done elsewhere) is discarded by
the person: `orch answer <id> q1 --discard`, or Discard on the question card (also on Review, where it waits a few
seconds for Undo). It closes without an answer and no helper is started for it: a working helper is told at once,
otherwise one line waits for the helper's next run. The ticket can move on. A helper takes back its own question instead: `orch ask <id> --take-back q1 "why"`.

A step only a person can do (a sign-in, a command with your rights) is asked as a run card:
`orch ask <id> "<text>" --run "<command>" --then "<what happens next>"`. The card shows the command; when it ran, the
card answers itself and keeps the output on the ticket. An `orch` command on a run card (one that orch refuses to a
helper) never runs by a click alone: **Run in terminal** opens a terminal with it on the card and you press Enter.
Every card has a terminal of its own, shared with no other card; it closes when the command ends. The card says how it
went and stays until you press **Next card**. When orch cannot see the result you say it: **I ran it** or
**It did not work**.
One-time sign-in links are left out of the kept output.

`orch needs` is one list of everything that waits for a person: open questions first, then failed runs and add-on
rows (for example "automation is not running"). The same list is on the dashboard and the phone.

To park a ticket: `orch ticket wait <id> --until 2026-12-01T08:00:00+01:00` (until a time), `--on ticket:<key>`
(until another ticket is finished) or `--on external:"<what>"` (until you bring it back). A parked ticket, and every
ticket in Backlog, asks nothing: no row in `orch needs`, on Home or Review, and it is not in the Needs you number.
A wait until a time does not park a ticket with an open question: the question stays on Review (in Can wait), Home and
the phone, unless the wait is the one **Later** on its card made. Parked questions are kept and show again when the time has come, the other ticket is finished, you bring it back
(`orch ticket wait <id> --clear`) or it moves to To do. `orch needs --parked` lists what is parked, with the reason,
and Home lists it with "Bring back". One ticket gives at most one row: its own question, else its first row of work
that stopped, else a wait that is past its time.

When the agent asks: only when a step cannot be undone, costs money, touches production, deletes real data or is
visible to people outside this workspace and its connected workspaces; everything else it just does. To change that
list, write your own in `.orch/ask-when.md` (plain lines, one case each); the agent reads it before it asks and it
replaces the default. While a question waits, the agent keeps working on the steps that do not need the answer.

What finished work must show, by kind of work, is a list too: `orch config proof-list` shows it, and you change it in
Settings (What helpers may do) or in `.orch/proof.md` (one heading per kind, one bullet per word). orch says which
lines it understood. What is missing goes back to the helper, at most twice. Every part of Done when needs evidence and
visual work needs a picture of the result, whatever the list says.

An AI can check the evidence as well: `orch config set workflow.evidence_challenger watch` writes what it saw on the
ticket, `on` also sends the work back when it does not see a part. It is off by default and costs money per ticket.

## Rules of this workspace

What every helper here must know about the services, people and style of this workspace is one plain file,
`.orch/workspace-rules.md`, with one line per rule and the day it was last checked. Helpers read it first; its lines
win over orch's general rules, and your own `AGENTS.md` wins over them. Write what `AGENTS.md` does not say.

```sh
$ orch rules add services "Calendar: use the Microsoft connection"
$ orch rules add style "Mails: short, in German"
$ orch rules show
$ orch rules keep "Microsoft connection"
$ orch rules change "short, in German" "Mails: short, in English"
$ orch rules old
$ orch rules remove "in English"
```

You can also edit the file by hand; the next helper that starts reads the new text (at most 2 KB of it, the rest stays
in the file). Once a week `orch work-check`, which helpers run before they finish, lists the lines nobody checked for 4
weeks. The helper looks each one up and keeps, changes or removes it; nobody asks you. A line without a day counts from
the file's last change. The file is personal like your tickets: git ignores it, so another computer has its own.

## Review stack

Things that wait for your yes (a draft, a Test results card, a plan, a link before it goes public, a question with
choices) are shown as cards you answer with one gesture: right is yes, left is no, down is "change this". A
card is a question on the ticket with a `card` (what you were shown) and `shown` (an exact copy of the files it
showed, kept under `.orch/tickets/<id>/reviewed/`, so a later change to a file never moves your answer onto
something else).

Your answer is kept on the ticket, in the same list as questions: one entry per card, never overwritten. A
decision has a plain one-line summary (for example "Use C with 2 changes: questions on top; month in the
heading.") which is also the answer text in the history. If you change your mind, a new entry is added that
replaces the old one; the old one stays and says what replaced it. Helpers read a short "what applies now"
block built from these entries. A Test results card answered "looks good" marks the ticket Done exactly as
Accept does; "send back" works like Ask for changes.

## References and history

```sh
$ orch ref add DM1-12 https://github.com/acme/billing/pull/418  # skip
Added link to DM1-12: https://github.com/acme/billing/pull/418
$ orch ref add DM1-12 https://www.figma.com/design/k2Lq9/Billing --title "Export button states"  # skip
$ orch ref list DM1-12  # skip
  1  Pull request  github.com/acme/billing/pull/418  open
  2  Figma         Export button states
$ orch ref rm DM1-12 2  # skip
$ orch ticket set MK2-7 marketing.budget 2400        # an add-on field (shown under Details)  # skip
$ orch log <id> "Waiting for the new price list"
```

Every change is written to the ticket's history with who did it and where (`via`: terminal, dashboard, phone).

## Separate copies

When two agents work in the same project at once, orch gives each ticket its own copy of the project (a git worktree under `~/.orch-work/<workspace>/<ticket>`, next to orch's own folder `~/.orch-tool`, so an agent in a copy can read its instructions and skills but never orch's keys), so they do not edit the same files. Settings > Working copies: off, When helpers work at the same time (the default), or Every time, even for one helper.

A copy is removed when its ticket is Done, closed or cancelled and no agent is working in it any more, and a start also checks for copies nobody needs. Before a copy goes, everything in it that git tracks or sees as new is saved on the branch `orch/<ticket>` of your project; the branch is deleted once it is merged, or after 14 days when it is not (counted from its last change). What is not kept: files git ignores (such as `.env` or build folders), and the inside of nested repositories and submodules (only the link is saved). Large new files are saved to the branch like any other. A removed copy waits a day in a trash folder first, and stays there for you to look at if something wrote into it after it was saved. If a copy cannot be saved (git is missing, the copy is on another branch, git was interrupted) it is kept and the dashboard says why; "Try again" or `orch copy retry <ticket>` clears an old lock left by an interrupted git. There is a limit on copies at once (`workflow.copies_max`; unless you set it, as many as helpers may work at once, and at least 3); the kept copy of a finished ticket does not count toward it, so it never blocks new work. `orch config set workflow.copies_max auto` goes back from your number to the automatic one. Unless you set the number, the copy of a ticket that only waits or is in Review, with no helper on it, does not count either; the copy stays and the ticket uses it again.

A workspace folder that is not a git project itself but holds several git projects side by side (one folder down) works differently: the agent starts in the workspace folder itself, so the files it writes there (notes, documents, ticket files) land in their own place without a permission question. orch makes the ticket's copy folder empty, and the agent tool may write in it. orch marks that one folder trusted for the tool, like the workspace, so it does not ask whether to add it. Every start makes that empty folder unless copies are off. Before the agent changes a project, it runs `orch copy make <ticket> <project>`, which decides then: with "a copy when another agent already works in the folder" and no other helper there, or with the most copies already in use, it says so and the agent changes the project in its own folder; otherwise that project's copy goes into the copy folder, under the project's own folder name, on the branch `orch/<ticket>`, and the agent changes the project only there. A new copy starts from the newest version on origin (of the branch the project folder is on, else of origin's default branch), never from a commit that is only in your folder; with origin out of reach it starts from the version last fetched and says how old that is. A branch `orch/<ticket>` with its own commits stays as it is and the command says how far behind it is. Projects it does not change get no copy. (Tickets whose copy folder was made before this, with a copy of every project and links to the workspace, keep it; their agent now starts in the workspace folder too.) orch does not bring this work back by itself: hand it over with a pull request. When the ticket is Done, closed or cancelled, a project's copy goes only when everything in it is committed and its commit is on a branch; the branch `orch/<ticket>` goes only when its commits are on another branch or a remote branch too (pushed or merged), else it stays in your project. An unused copy folder goes with its ticket; anything else left in the copy folder keeps the folder.

Copies of a project that was moved or deleted are never removed by themselves: the dashboard counts them, and you decide ("Remove the moved ones", or `orch copy remove-orphaned <folder>`; changes are saved first when git can still reach the project). `orch copy clean` runs the check by hand.

## What orch does not protect

- An agent runs as you. orch is a shared to-do list with evidence, not a lock.
- "You" or "human" in the history is a label. Any agent can write it.
- Work outside orch (an agent running in another terminal) is not stopped or tracked.
- Only messages sent through orch are tracked.

Relay and publish are separate add-ons. A workspace may use either one alone, or neither.

# Reference

## What it does
Tickets as JSON files that any agent tool can use: tasks that count as done only with evidence, links to any tool,
questions and answers, history. Relay and publish ship in the same package as built-in add-ons: off until
`orch addon add publish|relay`. Runs on Windows, macOS and Linux, with or without git.

## Commands
| Command | Does |
|---|---|
| `orch init [--code XY]` | Sets up the project folder, asks which agent to use, sets the ticket key code. Safe to run again |
| `orch ticket new\|list\|show\|tree\|edit\|summary\|status\|wait\|patch` | Tickets. `done` is refused while a ticked task lacks evidence |
| `orch ticket attach <id> --name <hint>` | Keeps a file of any type with the ticket in `artifacts/`, byte for byte (read from stdin, at most 25 MB). Refused: a type that runs when someone opens it (programs, installers, shortcuts, scripts that run on a double-click) and Office files that can carry macros (also the old doc, xls and ppt). Text is checked as UTF-8; pictures, PDF and Office documents by their first bytes. orch picks the file name; the dashboard uses it for a long pasted text (`note.md`) and dropped files |
| `orch check add\|edit\|move\|remove\|reopen\|start\|stop\|note\|done\|wont-do` | Tasks and evidence |
| `orch ask` / `answer` / `needs` | Questions and the list of what needs a person |
| `orch ref add\|list\|rm`, `orch ticket set`, `orch log`, `orch ext set\|unset` | References (URLs, tickets, artifacts and files; kind from the active add-ons, else the known-sites table, else Reference), add-on fields, history, add-on data (`ext.<addon>`; `ext unset <id> <addon>[.<key>] [--if-revision N]` removes it) |
| `orch agents`, `orch config`, `orch run ...` | Agents and runs: [agents.md](agents.md) |
| `orch doctor` | Shows what is wrong with orch here (read-only): PATH, git, uv, this folder's skill link, instruction file and reminder, plus the run checks of `orch diag inspect`. Each problem names the next step; ends with "Nothing wrong." or "N things to fix." |
| `orch doctor workspace` | The setup check: is this workspace ready for its helpers? One row per part that is on (helper tool, first run, sign-in, folder, relay, publish, phones, and each add-on's own row). Read only, no AI call. It only informs: work nobody started by hand waits for one thing alone, a helper tool that is missing or signed out, and goes on by itself after that |
| `orch doctor setup <file>\|--off`, `orch doctor pass [--dry-run]`, `orch doctor soon` | The scheduled health checks and clean-up of this computer (no AI call): every 15 minutes, started by the automation loop and the pages, never by a ticket or a repeat. The setup (JSON, kept in the orch home, never in the project; changing it is a person's step; addresses without name, password or query, and a ticket shows only the host) names the disk limits, load limit, addresses, processes (a command line to count, or `addon`: an add-on's background part runs for this workspace) and launch agents to watch and the folders to clean. Every pass also opens a ticket for a repeat that stopped (its next planned run more than `repeats.late_min`, default 30, or one interval, at most a day, in the past) and, with `accounts.command` (a command that prints JSON, e.g. `["cswap", "list", "--json"]`), when every account is at `accounts.cap_pct` (default 95) % or more of its week. One pass cleans up by exact path, opens one ticket per problem (none while that one is open, none when all is fine), notes on the ticket when a problem went away, and pauses automatic starts on a full disk (resumed only when the pass paused them). `orch doctor` says when the passes stopped |
| `orch doctor data [--clean] [--dry-run]` | How big orch's own data is here, its limits, what can go now, and files over 50 MB on tickets closed for 90 days (only listed). Once a day orch cleans by itself in the background, no AI call: run logs older than `data.run_days` (30; 7, 30, 90 or 365), run logs over `data.run_log_mb` (50; 10, 50 or 200) keep their start and end, left-over temp files, and the details of old runs (`insights.keep_days`, `insights.max_mb`; never those of a running helper, nor of the newest run of a ticket that is Working or Waiting). `--clean --dry-run` says how many would go and how much that is, and removes nothing. The search index stays under `data.search_index_mb` (1024; 256, 512, 1024 or 4096): over it, the files changed longest ago are found by name only. Tickets and their files are never removed |
| `orch doctor clean [--apply]`, `orch doctor remove-temp <path>...`, `orch doctor stop-pids <pid>...` | Clean-up by hand: finished copies (clean, merged, idle, no process in them; `git worktree remove` without force), old build output and test folders; temp folders your own mktemp made; exactly these processes (TERM, then KILL after 5 s; exit 1 when one is refused or survives) |
| `orch uninstall` | Takes orch out of this folder: add-ons, background processes, skills and links, orch's lines in `CLAUDE.local.md` / `.claude/settings.local.json` / `.git/info/exclude`, this folder's entries in the orch home (its rows in `ports.json` and `running.json`, its dashboard login sessions in `keys/<id>/`), `.orch/harness`, `.orch/run`. Keeps `.orch/tickets`, `.orch/config.toml`, `.orch/secrets`. Safe to run twice; removing orch itself: `uv tool uninstall orch-workspace`. Its last line names the orch home that stays (every workspace on the computer shares it) and the one command that removes it once no workspace uses orch; orch never deletes it on its own |
| `orch workspace move-here` | After you moved a workspace folder (`mv`): its saved keys and its entries in the orch home (permissions, copies, ports, add-on consent, running services) still name the old folder, and every secret check refuses with "your saved keys still belong to <old folder>". Run in the moved folder, it shows both folders and asks you (terminal only, never a helper); then the keys and entries belong to the new folder. A copy (the old folder still exists with the same workspace id) is refused: its keys stay with the original. `orch diag inspect` shows a moved folder as `workspace_folder_moved` |
| `orch addon add\|list\|remove\|uninstall`, `orch start\|stop\|status`, `orch update` | Add-ons: [addons.md](addons.md) |
| `orch pause [--reason "<why>"]` / `orch resume` | The runaway brake: pause stops all automation in this workspace (nothing starts on its own), resume turns it back on |

Almost every command accepts `--json` for agents (a few, such as `orch dashboard serve` and `orch pull-requests queue remove`, do not). A refused command that has one prints the command that works as one more
line, `Next: <command>`, with the ticket and task you typed filled in (`hint` with `--json`). Every refusal adds one
line to `refusals.jsonl` in the orch home, with every value (title, name, path, number) replaced by `…`;
`orch diag refusals [--days 30] [--limit 10]` counts them over every workspace on this computer, and
`orch config set diag.enabled off` stops the record. Exit code 0 = ok, 2 = refused (stderr `Refused: <reason>`; a confirmation that needs `--yes` without a terminal prints just its question; with `--json` stdout `{"error": "<reason>"}`), 1 = bug.

## Pause and run cap
`orch pause` writes `.orch/run/paused.json`. While it is there, every start that is not a person's is refused with
one sentence ("Automation is paused in this workspace. Turn it back on with: orch resume."), extra turns of a
running one-step agent are not continued, and `orch status` says so. `--reason` keeps one short line of why in the
same file (a script that pauses on a full disk: "Disk almost full: 8 GB free"); the refusal and `orch status` then
name it ("Automation is paused in this workspace: Disk almost full: 8 GB free. Turn it back on with: orch resume.").
An add-on's own work holds too: the merge queue merges nothing and opens no new group until `orch resume`.
Pausing again keeps the first record. A person's own start always works. A pause a person set is lifted only by a
person: a helper's `orch resume` is refused ("… only a person turns it back on"); a pause a helper set itself it may
lift. Only `orch resume` lifts a pause: an
update (`orch update`) and a restart of the add-ons leave it as it was. `orch resume` keeps who turned automation
back on, and when, in `.orch/run/resumed.json`; for a day `orch status` says so ("Automation was turned back on by
human:anna on 29 Nov 17:17 (human:t had stopped it). Pause it again with: orch pause"). The automation add-on runs
one loop per workspace (it holds `.orch/run/automation/run.lock`); a second one refuses to start. On top of that,
automatic starts are capped at 20 per ticket in a rolling 24 hours (counted in `.orch/run/starts.json`); the first refusal
of the day adds one history line to the ticket. Person starts are never counted.

## What a helper is refused
- **Another workspace:** a helper that orch started in one workspace can read another workspace on the same computer
  and write tickets there, but it cannot claim or start work, use keys, start sessions, change settings, add-ons or
  services, or turn automation back on there. It cannot send, share or change anything there through relay or
  publish either: only their status and lists work (`orch relay status`, `orch relay always`,
  `orch publish view` and the like), a look there sends none of its waiting messages, and its lists carry no
  private links. `orch pause` works from anywhere: it is the brake. An add-on names the commands of its own that
  only show (`read_commands` in its manifest); its other commands are refused there too, wherever the word stands
  (`orch automation --dir . stop`, `orch automation repeat …`).
- **While helpers work** in any workspace orch knows on this computer, `orch update`, `orch addon add` and
  `orch addon remove` from a helper are refused. A helper's `orch uninstall` is refused while helpers work here.
- **A full disk:** every command that writes answers in one sentence with exit code 2 ("The disk is full, so orch
  could not save this. Free some disk space …, then try again."); the ticket and settings files stay as they were.

## Data storage
`.orch/` in the workspace (contracts/local-files.md). Tickets may be committed; secrets and inbox are gitignored.
The core never names an add-on: no scheduler/dashboard words in core code or core skills; `ext.<name>` stays opaque.

## Tests
- T0: `uv run pytest tests/test_<area>.py -x -q` (e.g. `test_tickets.py -k evidence`).
- Contract tests: every `contracts/examples/ticket/*` loads/validates as expected; `vectors/publish-blob-v1.json` decrypts.
- Fake publish/relay servers in-process for client tests. CI: `workspace/**`, `contracts/**`; matrix ubuntu, macos, windows
  (PRs into develop: Linux, plus the Windows standard-user install when the install path changed).

## Install
One line from GitHub (public repo): `install.sh` / `install.ps1` in the repo root install `uv` if missing, then
`uv tool install https://github.com/severinlindenmann/orch/archive/<ref>.zip#subdirectory=workspace` (a zip download:
no git needed). Then `orch init` per project. Add-ons and `orch update` install from the same place. The packages orch
needs come at the versions CI tested, from `workspace/tested-versions.txt` at that ref (`--constraints`; made from the
lock files by `scripts/tested_versions.py`), so a newer or security release on PyPI reaches people only after the lock
file is updated here. Without that list (an older ref, an old uv, an add-on that is not part of orch) uv picks.
Leave: `orch uninstall` in a project, then `uv tool uninstall orch-workspace` to remove orch itself.

Windows: works for a standard user (no admin rights), without git and with the default execution policy (the uv
installer runs with a bypass for that one process only). On Windows on ARM the installer picks an x64 Python
(`cryptography` has no ARM64 Windows build). Windows can not replace a running program's files, so `orch addon add`,
`orch addon uninstall` and `orch update` finish in the background right after the command ends (a few minutes; log:
`finish.log` in orch's home, one line per step with its time; meanwhile every orch command says the step it is on;
`orch addon list` shows the result). CI runs
`e2e/windows/run-as-standard-user.ps1` on develop pushes and on PRs that change the install path: the standard-user
flow (install, init, ticket, dashboard add-on in the background, update) and the scheduler flow (automation add-on: a
repeat and a one-time wake-up in a named time zone start a fake agent), then a second pass as another new user with
every orch.exe blocked like a company rule does (blocked-exe flow: the installer finds the block, plain orch works
through an `orch.cmd` of that user, no admin; `-NoBlockedRun` skips it). On a winvm clone run the same script; add
`-Flows dashboard` for the dashboard smoke (Playwright inside the machine opens Home, Tickets, a ticket, General and
Settings, and at 720 and 390 px; screenshots end up in `C:\Users\Public\orchsmoke\shots`).
`-Flows relay -EnvFile <file>` adds a relay round trip with a Mac workspace: `e2e/windows/relay-pair.py` makes the two
workspaces on a relay and writes the file, `e2e/windows/relay-peer.py` answers on the Mac (text and file back).
`-Flows tls` checks how orch checks web certificates on Windows: a trusted certificate for the right name is accepted,
one for another name and a self-signed one are refused (the self-signed server never gets the token).

## Not included
Signing, approvals, planning gates, fixed requirements, durations, a server.
