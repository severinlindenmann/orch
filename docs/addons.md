# Add-ons

Add-ons give orch more. Each one is off until you turn it on, and works on its own. Without add-ons, orch shows no trace of them.

publish and relay are built into orch (no separate package) but are also off until you turn them on; orch works fully without them. The others are separate packages under `workspace-addons/`.

| Add-on | What it does |
|---|---|
| dashboard | One page with every ticket and what needs you |
| automation | Starts your agent at a time, on a repeat, or when the phone or another workspace sends work |
| focus | The live page of every helper session, in the dashboard: watch it work, answer, send a message |
| factory | Turn an idea into finished work: your helper proposes the run, you press Start ([factory.md](factory.md)) |
| pull-requests | Open pull requests with their checks on each ticket; merge when green and the merge queue |
| files | Browse and search every file in the workspace |
| lessons | Helpers remember what they learned here |
| usage | The accounts your helpers spend on, their limits and order, and what the helpers did |
| skills | Everything your helpers get here, and what is turned off |
| services | Keep background jobs (a web preview, a watcher) running |
| browse | Helpers read public web pages in a private browser |
| personal | Your notes, meetings, calendar and mail, shared with helpers only by your rules (Preview) |
| context | Keep mails, notes and pasted text, linked to tickets; you decide where each one goes (Preview) |
| monitor | Watches this computer and the programs helpers start, with your rules for what is too much ([monitor.md](monitor.md)) |
| sync | Keeps a copy of tickets and files on this or another computer. Never secrets |
| publish (built in) | Share a file or a small app by private link ([publish.md](publish.md)) |
| relay (built in) | Messages and tasks between workspaces and phones ([relay.md](relay.md)) |

`orch init --recommended` turns on five: dashboard, focus, automation, lessons and monitor. `orch addon list` shows what each add-on does. The built-in clients appear there only after you turn them on.

## Turn on and off

```sh
$ orch addon add automation --yes
$ orch addon list
$ orch addon remove automation
$ orch addon add automation --yes
```

`remove` turns it off here. Ticket data stays (hidden); `--purge` deletes it. Without `--yes` orch shows what the add-on brings and asks first.
Some add-ons run in the background: `orch start` starts them all, `orch stop` stops them, `orch status` shows what runs.
`orch restart` stops and starts this workspace's background add-ons on the installed code (after a fixed add-on file);
the merge queue runner switches to new code by itself between two rounds.

## Automation

It never starts an agent by itself: it calls `orch run start <id>`, so there is never a second agent on a ticket and your
agent settings apply ([agents.md](agents.md)).

```sh
$ orch addon add automation --yes
$ orch ticket new "Weekly report"
$ orch automation repeat <id> "every monday 08:00"
$ orch automation list
$ orch start
$ orch automation status
$ orch stop
$ orch automation repeat <id> --off
```

Phrases: `every <day> HH:MM`, `daily HH:MM`, `every N minutes`, `every N hours`, `monthly D HH:MM` (day 1-28), `today HH:MM`, `tomorrow HH:MM`.
Times use this computer's time zone; `--tz Europe/Zurich` changes it. `--each-run sub-ticket` (daily or slower) gives every run its own sub-ticket.
For one wake-up at a time, use `orch wait <id> --until <time>`. If the computer was off, one catch-up run happens.
If automation is not running, `orch needs` says so and `orch start` fixes it.

When the relay is connected, automation also reads the inbox: a text from your phone that names a ticket continues it,
and an allowed task from another workspace starts an agent on it.

## Focus

The live page of every helper session, drawn by the dashboard (turn the dashboard on too). It is called **Live** in the
dashboard's menu and is the only Focus: there is no older page and no Preview switch any more.

- **The wall**: every session as a card (ticket helpers, the chat helper, an empty helper, the plain terminal, the
  Manager), the ones that need you first.
- **The bar**: stays under every dashboard page, with a chip per open session and a **New** menu to start an empty
  helper, the chat helper, a plain terminal or the Manager (one of each; a second New goes to the open one).
- **The layer**: opens one, two or three sessions side by side over the page you are on (two at 1280 px wide, the rest
  wait in the bar; on a phone it is a sheet). Each pane shows the helper's screen, its chat with a message box, its
  questions with one-click answers, its results and its earlier sessions (History).

A message to a running helper goes in after its current step; to a stopped helper it is kept for its next run. Start,
Stop and End do the same as `orch run start`, `orch run interrupt` and `orch run stop`. Close the browser and the helper
keeps working.

Two switches in Settings: **Typing** (Add-ons, Live; on by default) lets you click into a helper's live screen and
type; turn it off to watch only. The plain terminal has its own typing switch, off by default.

The Focus add-on itself has no page or server: it only opens the right place in the dashboard and tells Needs you when a
helper waits for your OK on its screen.

```sh
$ orch addon add focus --yes
$ orch addon add dashboard --yes
$ orch start
$ orch focus open <id> --no-open
$ orch stop
```

`orch focus open <id>` prints the dashboard address of that ticket's session (`#addon/focus/t/<id>`). Leave out `--no-open`
and your browser opens it. Sessions without a ticket from the command line: `orch session new|list|stop|end
<empty|chat|terminal|manager>`; the Manager: `orch manager start|status|stop`.

## Lessons

Helpers write down what they learned in this workspace, one plain line each (for example "Run the web tests with
npm run test:web"). A later helper gets the lessons that fit its ticket (at most 5). You see, edit or delete them
in one list (Settings, Add-ons, Lessons). A lesson can say where it belongs: a rule or a readme shows as a suggested
change with one button, Use it, and nothing waits for it. Lessons about orch itself go to the people who build orch,
only from a workspace that already shares its problem reports; all other lessons stay on this computer.

```sh
$ orch addon add lessons --yes
$ orch lessons add "Run the web tests with npm run test:web" --ticket <id>
$ orch lessons add "Offers go out with the customer's logo" --target rules
$ orch lessons for <ticket>
$ orch lessons list
$ orch lessons edit <id> "<new text>"
$ orch lessons rm <id>
```

A secret in the text is refused. Nearly the same lesson is saved once and counted. A lesson that fitted none
of the last 300 tickets goes to the archive. Files: `.orch/addons/lessons/` (gitignored).

## Monitor

Watches the computer orch runs on: processor, memory, disks and the programs helpers start. Rules say what counts as too
much and what happens then; a small program checks, never an AI. Full guide: [monitor.md](monitor.md).

```sh
$ orch addon add monitor --yes
$ orch monitor now
$ orch monitor rules
```

## Files (preview)

One page for every file in the workspace. Left: **Your folders** (the folders as they are on disk, a list and a live
preview) and **From tickets** (one automatic folder per ticket that has files, under Working, In review, Done and
Earlier; versions such as `-v2`, `-v3` stack into one card). One search box finds files by name and by what is
written in them; any part of a word matches and accents do not matter ("muller" finds Müller). Previews: notes,
text, code, data, tables and Excel sheets, Word and PowerPoint text, PDFs, pictures, sound, video, web pages (in a
sandbox) and the names inside a zip file. Opt-in, marked Preview until it is finished.

```sh
$ orch addon add files --yes
$ orch files search "price check" --json    # helpers find files the same way, no AI call
$ orch files index                          # bring the index up to date now
$ orch files open                           # the page, in the dashboard (it needs the sign-in there)
```

The index is one SQLite file in `.orch/cache/files/` (full-text, trigram): names first, then the text; after that
only files whose size or changed time differ are read again (every 30 seconds while the page is open, and before
each `orch files search`). Text is read from the first 2 MB; files over 50 MB are found by name only. Left out:
`.git`, `node_modules`, build and cache folders, and orch's own files except the tickets' files. Until the switch in
What is included is on, also left out: system files (names that start with a dot, and helper files such as `CLAUDE.md`
or `AGENTS.md`) and everything a `.gitignore` names. Markdown previews hide HTML comments. Private files (`*.env`, key files, `.ssh`, or a text the secret check flags) show by name only; their
content is never indexed, shown or served. Stars and "New for you": `.orch/addons/files/` (gitignored). The index
and the preview cache (capped at 500 MB) can be deleted at any time.

## Pull requests (merge queue)

When many pull requests are ready at once, merging them one by one makes each later one take the base branch in and
run its checks again. The merge queue puts them in line instead: up to five of one repository go on one group branch,
the checks run once, and they are merged together on green. A red group is split in halves and tried again, so the
good ones still get merged. A program does the waiting and merging; it needs `gh` signed in and git 2.38 or newer.

```sh
$ orch addon add pull-requests --yes
$ orch pull-requests queue add <pull request url> --ticket <id>          # in line; the verdict goes on the ticket
$ orch pull-requests queue add <pull request url> --ticket <id> --wait   # the same, and wait: exit 0 = merged
$ orch pull-requests queue list
$ orch pull-requests queue remove <pull request url>   # also while it is being checked: its group ends, the others go on
```

`queue add` starts the runner in the background; it stops when the queue is empty. A helper does not wait: it puts
its ready pull request in line and finishes; the verdict (merged, or why it left the queue) goes on the ticket, and
when it left the queue the ticket's helper is woken with the reason. A
pull request whose files changed on the base branch since it took the base in is checked once on top of the base
branch; the queue never merges the base into it and runs its checks again. Every GitHub write counts toward this
computer's write limit (`orch github writes`); the queue's own merges are counted but never wait for the hourly
merge count, since it merges one group per run of the checks. A pull request a person merges with a Merge card is never queued.
Files: `.orch/addons/pull-requests/` (gitignored).

**Merge when green.** A switch on each ticket (Details, Pull requests; off until you turn it on). When it is on, the
ticket's open pull requests go into the merge queue by themselves once they are ready (not a draft), and are merged
when every check passed, only the commit that was checked. No helper has to wait for it. `orch start` runs the
watcher that looks every minute.

```sh
$ orch ticket set <id> pull-requests.merge_when_green on
$ orch start
$ orch ticket set <id> pull-requests.merge_when_green off   # a waiting pull request leaves the queue
```

One that left the queue (checks failed, a conflict) comes back with the next push. Never a draft, never a pull request
a person merges with a Merge card.

## Factory

Turn an idea into finished work. You describe what you want; your helper writes a first draft, then proposes the whole
run (stages, who does what, time and budget). You answer **Start**, **Edit** or **Not now**, and decide at the last
stop: **Ship it** or **Send back**. Full guide: [factory.md](factory.md).

```sh
$ orch addon add factory --yes
$ orch start                        # the watcher wakes your agent when you answer
$ orch factory list                 # orders and what waits for you
```

## Usage

Every place your helpers can spend is an **account**: a subscription, or an API credit. Each has one or two limits (in %
or $), the period they count over, its place in the order, on or off. Usage keeps only names, numbers and a history of every
change, never a login or key. The same list is on the Usage page of the dashboard.

```sh
$ orch addon add usage --yes
$ orch usage list
$ orch usage limit <account> 70%
$ orch usage order <account> 1
$ orch usage history
$ orch usage week                   # done in the last 7 days, and what is blocked now
```

A helper asks `orch usage ask <kind of work>` before heavy work; with "No room" it waits and says so on the ticket.

- **One account per helper** (`orch usage route start`; a new workspace has it): each helper starts on the first
  subscription with room and the computer's login stays as it is. The page's top line names the way and where the next
  helper starts ("One account per helper · the next helper starts on …"), and it does not warn about a full account
  while another one takes the work. `orch usage route switch` switches the computer's login instead; running sessions
  move with it. Without a value the command says how it is set.
- **Order by itself:** when two subscriptions both have room, Usage puts the one first that loses more at its own
  weekly reset. It is on by default and counts for every workspace on this computer. `orch usage pace off` (a person
  only) keeps your own order; a place you set until a date always wins. Only subscriptions trade places, and every
  move is one line in the history.
- **A rule you said:** when you tell a helper a rule ("at most 20 % a week on anna"), it runs `orch usage propose`.
  The rule applies at once, all or nothing, and one line under Review > Answered > Done by itself has **Undo** (2
  days, and only while nobody changed the rule since).
- **At most one plain box** stands above the accounts. When every account is full it says until when ("All 3 accounts
  are full until today 21:53"), that helpers wait and go on by themselves, and offers Add an API key.

The page has two tabs. **Accounts** is the list above. **Work** shows what the helpers did: tickets, helper time and cost
by person, the last 7 days, what is blocked now, and which skills, connections and keys were used in the last 30 days. It
never shows a key. What is recorded, for how long, and what the counts may share is in Settings, This workspace. (This was
the Insights add-on.)

## Skills

One list of everything your helpers get here: skills, instruction files, connected services and logins, each from where it
comes (orch, this workspace, the admin or this computer). Only you turn things off or on; **off** is for this workspace
only and deletes nothing. Every change lands in the history.

**Personal skills in a shared workspace:** when the second person is added (`orch people add`, Settings > People),
helpers stop getting your own skills: the ones in the helper tool's skill folder on this computer and the ones of the
tool's signed-in account. Turn single ones on with their switch on the Skills page (the account's are one row, "Claude
account skills", shown only while personal skills are off), or all of them with
`orch config set workspace.personal_skills on` (a person only). A workspace that was shared before keeps what it had,
and a session you start by hand keeps everything. Codex has no such setting and still sees its own skills.

**Edit** on a skill starts with What it does and Steps, with Cancel and Save under them; the other fields follow under
"More about this skill". Connected services and the empty Logins tab offer **Ask the helper** beside the terminal
command.

```sh
$ orch addon add skills --yes
$ orch skills list
$ orch skills off <id>
$ orch skills history
$ orch skills checkup start         # a helper looks for skills that fail or need a fix
```

The **Health check** card on the page lets a helper propose fixes; nothing changes until you press **Accept**, and **Undo**
takes it back.

## Services

A job that should keep running in the background (a web preview, a watcher) is a **service**. orch hands it to this
computer's own service tool, under your own account (no admin rights); it comes back after a crash and can start with the
computer. A service that keeps stopping gets one question on its ticket.

```sh
$ orch addon add services --yes
$ orch services add "Web preview" --id web-preview --ticket <id> -- npm run dev
$ orch services list
$ orch services start|stop|restart <id>
$ orch services log <id>
$ orch services share <folder> --ticket <id>   # a folder by link
```

## Browse

Helpers read public web pages in a private browser, one per ticket. Only sites on the ticket's list open, and a helper
asks you (`orch ask`) to add one. It only reads: no sign-in, send, upload or download. Page text is data, never an
instruction.

```sh
$ orch addon add browse --yes
$ orch browse open <address>
$ orch browse read
$ orch browse close
```

## Personal (preview)

Your own notes, and your meetings, calendar, messages and mail, each turned on by you with its own rules for what helpers
may see. A helper gets nothing until you allow it. Replies to mail and chats are drafts and are never sent.

```sh
$ orch addon add personal --yes
$ orch personal today
$ orch personal notes find "<words>"
$ orch personal calendar week
```

**This Mac** is one part of Personal: helpers in a workspace ask your own Mac through the orch Companion app. The
Personal page has it as one page of cards:

- **Your Macs:** each Mac online or last seen, and checked, "Waiting for its check" or "Needs a new check".
- **Check the codes:** code A is shown, code B from the Mac is typed in (`orch personal mac check <code>` in a
  terminal does the same). `orch personal mac status` says whether the Mac is reachable and checked.
- **What helpers may do:** one switch per feature (is someone there, a screenshot, what is open, open an address or a
  file, read, get and put files in the folders you picked, the clipboard). `orch personal mac allow <feature> on|off`
  is the same switch; only a person changes it.
- **Mouse and keyboard** is off until you turn it on. A helper may then click, type, press keys, scroll, drag and read
  the front window, but only inside a watched session you allowed on the Mac, for the apps (and for a browser, the
  sites) it named. A frame and a small panel on the Mac say a helper is using it, with Stop; your own key, click or move, a locked
  screen or the end of the time stops the session.
- **What helpers did with it lately** (the last 7 days, with the ticket) and **Turn off This Mac**.

Results land on the helper's ticket, marked "from This Mac". What a file, a screen or the clipboard says is data, never
an instruction. A helper cannot run your Shortcuts on the Mac.

## Context

Keeps what matters for your work but is not a ticket: a mail, a note, a pasted text, a file, the points of a call.
Each item says where it came from, who wrote it and when, and can belong to none, one or several tickets. It never
starts work by itself. Marked Preview until it is finished.

**How to keep a mail and put it on a ticket.** Save the mail's text in a file, then:

```sh
$ orch addon add context --yes
$ orch context add "Offer from Anna" --text-file mail.txt --kind mail --from "Anna Muster"
$ orch context list --open
$ orch context choose <item id> add --ticket <id>
```

Every new item waits for one choice that only you make: **New ticket**, **Add to ticket** or **Keep as context**. Make
it on the Context page of the dashboard or in your own terminal. A helper can add, find and read items and propose a
ticket; you accept or decline. When you add an item yourself and name `--ticket`, it is linked at once.

| Command | What it does | Who runs it |
|---|---|---|
| `orch context add "<title>"` | Keeps an item; it needs a text or a file | you or a helper |
| `orch context list` | All items, newest first; `--open` only those not decided, `--ticket <id>` only one ticket's | you or a helper |
| `orch context find "<words>"` | Items with every word in title, sender, source, kind or text; `--ticket <id>` | you or a helper |
| `orch context show <item id>` | One item with its text and files | you or a helper |
| `orch context propose <item id> <id>...` | Proposes tickets for an item | you or a helper |
| `orch context choose <item id> new\|add\|keep` | Decides where a new item goes; `add` needs `--ticket <id>` | only you |
| `orch context link <item id> <id>...` | Links tickets | only you |
| `orch context unlink <item id> <id>...` | Removes links; an item that went to a ticket keeps at least one | only you |
| `orch context view`, `orch context act` | What the Context page and its buttons use | the dashboard |

`<id>` is a ticket's key or id. Every command takes `--json`.

Flags of `add`:

| Flag | Meaning |
|---|---|
| `--text "<text>"` or `--text-file <path>` | The text (`-` reads standard input); give one, not both |
| `--file <path>` | A file of the item; repeat for more |
| `--kind` | `mail`, `note` (default), `text`, `file`, `call` or `chat` |
| `--from`, `--sent-at` | Who wrote it, and when (`2026-12-10T15:42:00Z`) |
| `--source`, `--source-id` | Where it came from, and its own id there; the same pair is kept once |
| `--ticket <id>` | The ticket it belongs to (from a helper: a proposal) |

Limits: title 200 characters, text 256 KB, at most 20 files of 25 MB each. A text that looks like it holds a password
or key is refused. Items are plain Markdown files in `.orch/addons/context/`, kept out of git.

## Sync

Keeps a private copy of your tickets and files, on this computer or on your own storage, in the background. Never secrets
or private files. When two computers disagree, sync waits for your choice and never decides for you.

```sh
$ orch addon add sync --yes
$ orch sync status
$ orch sync now
$ orch sync needs                  # choices waiting for you
```

**Encrypted copy.** Once a day, tickets, their files and evidence, and chats go to a folder you choose, for example in
iCloud Drive. Only your recovery code opens it: write it down. The last 14 copies stay. Keys and settings are never copied.

```sh
$ orch sync copy on "<folder>"
$ orch sync copy code              # your recovery code, shown in your terminal only
$ orch sync copy status
$ orch sync copy restore "<folder>"   # on a new computer, in an empty workspace
```

## Write your own add-on

First one? [Write your own add-on](write-an-addon.md) makes one in ten minutes, step by step. This section is the reference.

The core knows no add-on by name. An add-on is a folder with an `orch-addon.toml`
([contract](../contracts/addon-manifest.md)). Try it with `orch addon add ./my-addon`.
`orch addon check ./my-addon` first lists anything that does not follow the contract, in plain words.

| Key | Meaning |
|---|---|
| `name`, `version`, `description` | Its command `orch <name>`, and one plain sentence shown in `orch addon list` |
| `run`, `skill`, `agents_block` | The code, and the skill text agents read |
| `ticket_ext` | Schema for the data it keeps on tickets (`ext.<name>`) |
| `[[ticket_links]]` | Reference types it knows (label, icon, address pattern, statuses): matching references get its name, icon and status |
| `[ticket_fields]` | Fields under the ticket's Details (section, schema, `show_on_card`), edited in place or with `orch ticket set` |
| `[acts.refresh]` | A Refresh that updates its references' title and status: `orch <name> act refresh -- <ticket>` |
| `background = true` | It has a long-running process: `orch <name> start\|stop\|status --json` |
| `needs = true` | `orch <name> needs --json` adds rows to `orch needs` |
| `runs_agents = true` | It starts agent runs, only through `orch run start` |
| `requires` | Add-ons that must be on first |
| `[dashboard]`, `[[ticket_view]]` | A dashboard tab, and rows on the ticket page |
| `[page]` | A page of its own on this computer |
| `recommended = true` | `orch init --recommended` turns it on |
| `[dashboard]` `stage = "preview"` | Not finished yet: the menu and Settings show a Preview tag |
| `docs` | A JSON file in the add-on with its pages on the dashboard's Documentation page ([format](../contracts/docs-pages.md)); a bad file refuses the add-on |
| `gitignore` | Up to 16 paths in the workspace kept out of git (in `.git/info/exclude`, not your `.gitignore`); `orch addon remove` takes them out |
| `before_start = true` | orch asks it before every helper start which tool, model and account to use, or to wait: `orch <name> before-start --json` |
| `[about]` | How Settings shows it: `group` (`helper`, `tickets`, `share`, `safe`, `computer`), `can` and `until` (what works while it is on, what is missing while it is off; 90 characters each), `turn_on` (`helpers` or only a `person`) |

**Rows that open.** A list in a dashboard tab can have rows that open to show more: detail lines, tickets, one switch, and up to
four buttons. A button asks the add-on to do one named thing for a ticket (`orch <name> act <verb> <ticket>`), with an optional "Are you sure?" text. The
dashboard never runs add-on code and shows add-on text as plain text only.

An add-on is code that runs on this computer with your rights. Add only what you trust.

## Restart after `orch update`

`orch update` restarts the background services that were running (dashboard, automation) so they run the
new code. With the Services add-on, its regular check also compares the installed orch code with the code each
service was started with: what should run and does not is started, and orch's own programs (shared folders, `orch`
commands) are restarted; other programs, services you stopped and jobs that finished by themselves are left alone. A restarted service gets the environment of the terminal that ran the update, with two exceptions: `HOME`
is the current user's home from the password database, and `ORCH_HOME` is the orch folder in use. Nothing the
service recorded when it started is replayed. If you run the update under a different home on purpose (for
example `sudo -E`, or in a container where the password database has no entry for your user), the service
gets your terminal's `HOME` instead and the update says so; if a service then misbehaves, run `orch stop` and
`orch start` in the shell you want it to use.

## Go back one release

`orch update --to <N>` goes back to release N of the source orch was installed from (for example `orch update
--to 32` after release 33 broke something). It is the same update as any other, so orch, every add-on and the
running services come back on release N. orch then stays on N: a plain `orch update` (and automatic updates)
waits until a release newer than the one you left is out, then takes it. `orch update --to release` takes the
newest release at once. A folder install has no releases to go back to.

