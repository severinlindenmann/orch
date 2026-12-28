# More commands

Commands for looking after a workspace: what helpers can use, what they did, and what needs tidying. You do not need
them for daily work with tickets. Run them inside your workspace folder. Add `--help` to see every option.

| Command | What it is for |
|---|---|
| [`orch mcp`](#orch-mcp) | Connected services (MCP servers) that helpers get |
| [`orch record`](#orch-record) | The stored record of what helpers did |
| [`orch skill`](#orch-skill) | The skills of this workspace |
| [`orch conn`](#orch-conn) | Not built yet |
| [`orch tools`](#orch-tools) | Updates of the tools the workspace uses |
| [`orch shot`](#orch-shot) | Screenshots of a page or file |
| [`orch work-check`](#orch-work-check) | Files changed without a ticket |
| [`orch activity`](#orch-activity) | What happened, in plain lines |
| [`orch changes`](#orch-changes) | Release notes from Done tickets |
| [`orch private`](#orch-private) | Keep your orch files out of the team repo |
| [`orch tokens`](#orch-tokens) | How much the helpers used |
| [`orch triage`](#orch-triage) | Tickets that need a look |
| [`orch share`](#orch-share) | Tell your team's tools about orch |
| [`orch logins`](#orch-logins) | Do the logins and keys still work |
| [`orch github`](#orch-github) | Limits, checks and releases on GitHub |

## orch mcp

One list of connected services for every helper tool. A new or changed server waits for a person's OK before helpers
get it.

| Subcommand | What it does | Who |
|---|---|---|
| `list` | Every server, and why some are not used | Anyone |
| `add <name> -- <program>` or `add <name> --url <https address>` | Adds or changes a server. `--block <tool>` keeps one of its tools from helpers; `--block-none` lifts that. `--label` gives it a short name | Anyone. Added by a person at a terminal, it has its OK at once |
| `import` | Lists the servers set up inside a helper tool | Anyone |
| `import <name>` | Moves those servers into the workspace (`--from`, `--as`, `--signs-in-here`) | A person |
| `block <name> <tool> ...` | Keeps tools of a server the relay admin shares from helpers here. Without a tool it lists what the server offers; `--none` lifts it | Anyone. `--none`: a person |
| `remove <name>` | Removes a server you added to the workspace | Anyone |
| `ok <name> --seen <version>` | Gives the OK. `list` shows the version | A person |
| `signin <name>` | Signs in once for every helper tool. `--token` pastes a key instead; `--start` and `--finish` sign in from another device | A person |
| `signout <name>` | Forgets the sign-in | A person |
| `log` | Which helper used which tool of a server, newest last. `--ticket`, `--server` and `--last <number>` narrow it (default: the last 50) | Anyone |

```sh
$ orch mcp add docs --url https://example.com/mcp
```

## orch record

The stored record of what helpers did. The dashboard reads it through these commands, so you rarely type them. All
except `hook` need `--json`.

| Subcommand | What it does | Who |
|---|---|---|
| `tail` | The lines as they are (`--ticket`, `--run`, `--since`, `--after`, `--follow`) | Anyone |
| `query` | A page of lines, 100 by default, at most 500 (`--kind`, `--from`, `--to`, `--limit`) | Anyone |
| `counts` | How often skills, tools, keys and helpers were used, over the last 30 days by default (`--days`) | Anyone |
| `settings` | How long the record is kept and how big it is | Anyone |
| `delete-detail <ticket>` | Deletes the stored detail of one ticket. The lines and counts stay | A person |
| `hook` | Takes one line from a helper tool while it works | The helper tool |

```sh
$ orch record settings --json
```

## orch skill

The skills helpers have here, and whether their headers are in order.

| Subcommand | What it does | Who |
|---|---|---|
| `list` | Every skill with its header | Anyone |
| `show <name>` | One skill and what the check says | Anyone |
| `check [<name> ...]` | Checks the headers; ends with exit code 2 when one is broken. `--path <folder>` checks a folder anywhere | Anyone |
| `credits` | The API credits that skills and add-ons declare (never a key) | Anyone |
| `review-due` | Opens a ticket for each of your own skills whose review date has passed. `--dry-run` only says which | Automation, or anyone |

```sh
$ orch skill check
```

## orch conn

The words `list`, `show` and `allow` are reserved, but nothing is built. Each one only says so and changes nothing.

```sh
$ orch conn list  # refused
```

## orch tools

Which tools the workspace uses, and whether newer versions exist. Answers from the internet are kept for 6 hours.

| Subcommand | What it does | Who |
|---|---|---|
| `list` (also plain `orch tools`) | Installed and newest version. `--refresh` asks again now | Anyone |
| `notes <name>` | What is new. Helpers do not see the notes themselves | Anyone |
| `update <name>` | Updates one tool now, one at a time | A person only |

```sh
$ orch tools notes claude
```

## orch shot

Takes screenshots with Chrome, Chromium, Edge or Brave on your computer, without a keychain password window. There are
no subcommands. A helper usually runs it, then adds the pictures to a Task as Evidence.

| Option | What it does |
|---|---|
| `--width 1280,390` | One picture per width, from 200 to 4000. Default: 1280, 1920 and 390 |
| `--height` | Picture height. Default: 800 (1080 from width 1900, 844 under 500) |
| `--scale <1-4>` | Picture pixels per page pixel, for print pages: width 552 at scale 3.125 gives a picture 1725 wide. Default: 1 |
| `--out <folder>`, `--name <start>` | Where the pictures go (default: this folder) and how their names start (default: `shot`) |
| `--wait <seconds>` | Longest wait for the page to settle. Default: 8 |
| `--page <names>` | Several pages of one site or HTML file in one run, each after its `#` |

```sh
$ orch shot page.html --width 1280,390 --out pictures  # skip
```

## orch work-check

Says so when files changed and no open ticket has a helper working on it or holding it. It only reads, and says
nothing when all is well. There are no subcommands. Helpers run it before they finish.

```sh
$ orch work-check
```

## orch activity

What helpers, people and orch did, one line each. It only reads. There are no subcommands.

| Option | What it does |
|---|---|
| `--since <time>` | `10m`, `2h`, `3d`, `today` or a date and time. Default: the last hour. At most 7 days |
| `--ticket <id>` | Only one ticket |
| `--follow` | Keeps printing new lines until you press Ctrl+C |

```sh
$ orch activity --since 2h
```

## orch changes

Release notes: every ticket that became Done since a date or a git tag, grouped by kind, with the web links from its
Evidence. It only reads. There are no subcommands; `--since` is required.

```sh
$ orch changes --since 2026-11-01
```

## orch private

For a workspace folder that your team shares with git. Shows orch files that were committed there but should stay with
you, and commands the workspace asks to run that you have not allowed. Helpers that orch starts with Claude Code or
Copilot are not allowed to run it.

| Subcommand | What it does | Who |
|---|---|---|
| `status` (also plain `orch private`) | Shows what is committed and what waits for you | A person |
| `move` | Takes those files out of the team repo. Your files stay; you commit the change | A person |
| `allow <name> --key <key>` | Allows one command on this computer. `status` shows the name and key | A person |

```sh
$ orch private status
```

## orch tokens

Tokens per model, helper time, cost at list price and the tickets that used the most. It only reads tickets. There are
no subcommands. `--days` sets how far back (default 30).

A conversation that worked on several tickets is split between them, step by step, so the sum stays the real one; a
ticket no longer shows the whole conversation's cost. Helper time is working time: pauses over 5 minutes are left
out, so a live session left open over night does not count as work. Conversations a fresh start replaced on the same
ticket are counted too. The dashboard's Time · cost column and the ticket page read the same numbers.

```sh
$ orch tokens --days 7
```

## orch triage

Lists tickets that need a look: no change for 14 days, a wait that has passed, look-alike titles, no description and
the like. No AI is used for the list. There are no subcommands.

| Option | What it does |
|---|---|
| (none) | Prints the list and changes nothing |
| `--start` | Opens a Triage ticket with the list and starts a helper on it. Only one Triage ticket is open at a time |
| `--no-run` | With `--start`: opens the ticket only |
| `--lanes backlog,todo` | Picks the lanes. Default: all except Done, Won't do and Superseded |

```sh
$ orch triage --lanes backlog
```

## orch share

Writes one short orch block into your team's `AGENTS.md` (and one rule into `.gitattributes`), so that the tools your
colleagues use read about orch. Nothing is committed for you.

| Subcommand | What it does |
|---|---|
| `status` (also plain `orch share`) | Says whether the block is there |
| `on` | Adds the block |
| `off` | Removes it |

To send someone a file by link, use [publish](publish.md) instead.

```sh
$ orch share status
```

## orch logins

Checks that the logins and keys helpers need still work, and says it in one sentence each. It never prints a key.

| Subcommand | What it does | Who |
|---|---|---|
| (none) | Runs every check. `--due-only` runs only those that are due | Anyone |
| `add <name> --command "<check>"` | Adds your own check | A person |
| `remove <name>` | Removes your own check | A person |
| `renew <name>` | Starts the tool's own sign-in again (`--status`, `--code -`, `--cancel`) | A person, through the dashboard only |
| `replace <name>` | Puts in a new key | A person, through the dashboard only |

At a terminal, sign in with the tool itself instead of `renew`.

```sh
$ orch logins
```

## orch github

Helps helpers and scripts stay within GitHub's limits, and runs the release steps. No AI is used by these commands
themselves. The passes marked "off until set up" need their settings first (`orch config set`).

| Subcommand | What it does | Who |
|---|---|---|
| `wait <merge\|pr\|comment\|other>` | Waits for room for one write (default at most 60 minutes, `--max-wait`). Exit code 2: do not write | Helper |
| `writes` | Writes in the last hour and the limits (per hour: 12 merges, 12 pull requests, 20 comments, 30 other) | Anyone |
| `retries` | Checks that were run again after a timeout or network error (`--days`, default 30) | Anyone |
| `ci-waiting` | Jobs waiting for a machine on GitHub (`--repo`, `--wait`) | Anyone |
| `develop-green` | The last commit on `develop` whose checks all passed | Anyone |
| `expert` | Looks over checks, pull requests and tickets (`--dry-run`, `--known`). Off until set up | Helper |
| `unblock` | Merges or reports green pull requests that did not merge (`--dry-run`). Off until set up | Helper |
| `release` | One step of the release (`--dry-run`, `--known-red`). Off until set up | Helper |
| `release-hold "<why>"` or `off` | Stops or restarts new releases | Anyone |
| `release-deployed <server>=<commit>` | Writes down what runs in production | Whoever deployed |
| `release-exception` | Lists the checks allowed to be red. With `"<check>" --ticket --until`, adds one | A person to add or remove |
| `release-walk <N> <walk> pass\|fail "<line>" --commit <sha>` | Records the result of a test run through a release | Helper |

```sh
$ orch github writes
```
