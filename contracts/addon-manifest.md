# Add-ons: manifest, activation, CLI, views (`orch_api = 1`)

The core knows no add-on by name. An add-on is a Python package with an `orch-addon.toml`. Once it is turned on in a
workspace it looks and works like part of orch: same commands style, same `--json` and errors, same config file,
same skill tone, a dashboard tab that cannot be told apart from a built-in one.
Schemas: `addon-manifest.schema.json`, `addon-view.schema.json`, add-on schemas in `addons/` (`addons/scheduler.ext.schema.json`,
`addons/automation/ext.schema.json`, `addons/focus/ext.schema.json`); add-on question kinds: `addons/question-kinds.md`.
Examples: `review/scheduler.orch-addon.toml`, `review/scheduler.view.example.json`, `examples/addon-*/`.

## Manifest `orch-addon.toml`

Lives inside the add-on's top-level Python package, next to `__init__.py`
(`workspace-addons/scheduler/src/orch_scheduler/orch-addon.toml`). The package registers itself in the entry-point group
`orch.addons` as `<name> = "<module>"` (module only). The core finds the file with `importlib.util.find_spec(<module>)`
(top-level, so nothing is imported) and **never runs add-on code to discover it**.

| Key | Meaning |
|---|---|
| `schema = "orch.addon/1"`, `orch_api = 1` | Manifest format and add-on contract version. Other values: refused |
| `name` | `[a-z][a-z0-9-]{1,31}`, not a core command (`ticket`, `addon`, `relay`, `publish`, `init`, `update`, `config`, `start`, `stop`, `status`, `run`, `record`, `job`, `secret`, `conn`, … see schema). Unique in the tool env. `publish` and `relay` are built-in add-ons shipped inside the orch package (`orch/builtin/<name>/orch-addon.toml`): off until `orch addon add publish|relay`, no other add-on may take these names |
| `version`, `description` | `x.y.z`; one plain sentence (shown in `orch addon list` and `orch --help`) |
| `run` | Top-level module. `orch <name> <args>` = subprocess `<orch's python> -m <run> <args>` |
| `event_formats` | Optional list of adapter `oneshot.events` or `live.events` format IDs (e.g. `claude-stream-json/1`, `claude-transcript/1`). Only a workspace with this add-on active uses its `<run>.collector` module: `collect(lines, writer, ctx)` and `hook_line(payload)` for one-shot events, `describe_tool(name, input)` for live events. If multiple active add-ons handle the same format, the first by add-on name is used. Without a provider, the command still runs and existing records remain readable. |
| `skill` | Folder with `SKILL.md` → copied to `.agents/skills/orch-<name>/` |
| `agents_block` | block body for .orch/harness/AGENTS.orch.md (default `<skill>/AGENTS-block.md`) |
| `ticket_ext` | Local JSON Schema for `ext.<name>` (no remote `$ref`, ≤ 32 KB) |
| `background` | `true` = has a long-running process; must implement `orch <name> start\|stop\|status --json` (Background, below) |
| `[dashboard]` | `label` (≤ 24 chars), `icon` (fixed set in the schema), `order`, optional `title` (page heading when it differs from the label, ≤ 40) and `subtitle` (one sentence, ≤ 120), optional `panel` (`repeats`, `links`, `phone` or `browser`: an extra native card the dashboard draws on the tab; `browser` is the whole tab, every helper's browser live, ORCH-1494), optional `place` (`nav`, default, or `settings`: the page opens from the add-on's row in Settings › Add-ons and its menu entry waits under the menu's More until the person puts it in the list, owner D2 A, ORCH-2283), optional `stage = "preview"` (not finished yet: the nav entry and the Settings row show a Preview tag): the add-on has a tab filled by `orch <name> view --json` |
| `[about]` | optional (ORCH-4149): `group` (`helper`, `tickets`, `share`, `safe` or `computer`: its group on the Settings home; missing = `tickets`), `can` (≤ 90: what the workspace can do while it is on), `until` (≤ 90: what is missing while it is off or not added), `turn_on` (`helpers`, default, or `person`: only a person turns it on). Plain words for Settings; the page never names add-ons |
| `[rule_area]` | optional (ORCH-4334): the add-on's area on the page of who changed what helpers may do: `id` (`[a-z][a-z0-9-]{1,31}`), `label` (≤ 40), `who` (≤ 90, who can change it), `page` (a dashboard link `#…`), `page_label` (≤ 40, the link's button), `now` (command after `orch <name>` printing `{"line": "<the rule now>"}`, read-only, under 4 s) and `past` (command printing its older changes as JSON rows `{at, what, by, before?, after?, kind?}`, imported once). The add-on calls `orch.rulelog.record(root, id, what, by, before=, after=, kind=)` after every change it saves; `kind="did"` with `by="orch:<id>"` for what its rule did by itself. Read with `orch config changes --json` |
| `[replaces.<old name>]` | optional (ORCH-4795), read only from the add-ons orch ships: this add-on took over a part of an add-on that left orch. `commands`: old commands it answers for one release (`orch <old> <command>` runs `orch <name> <command>` and names it on stderr). `title` (≤ 60) and `text` (≤ 200): the one row (`core:moved:<old>`, needs.schema.json) that `orch update` leaves on Home where the old add-on was on and this one is off, until the person turns this one on or says Not now. Nothing is turned on by itself |
| `[[ticket_view]]` | Ticket detail rows from `ext.<name>`: `field`, `label`, `format` = `text` · `time` · `cron-human` · `chips` · `yes-no` · `open-page` (an "Open" button to `[page]` `path` + `/` + the value; needs `[page]`) |
| `[[selfcheck]]` | At most 3. What orch runs after every update to see the add-on still works: `label`, `fails` (the plain words when it does not, shown on Home), `args` (the command after `orch <name>`, e.g. `["list", "--json"]`; with `--json` the answer must be JSON). A failure after moving to a newer release offers going back one release |
| `[[watch]]` | At most 3 (ORCH-4655). What the watchdog runs every few minutes while the person turned it on (`workflow.watchdog`): the same fields as `[[selfcheck]]`, and optional `status = true` (ORCH-4920): `orch status` runs it too and shows its line, also when it is fine; only for a check that reads this computer's files (5 s). The command reads only and ends with 0 = fine, 1 and one printed line = the problem (`fails` and the line go on the ticket), 3 = not known now (a server did not answer; nothing changes). Anything else, no line, or no answer in 45 s is the check itself crashing. Both count when they are seen on two passes in a row |
| `[[manager_task]]` | At most 4 (ORCH-4698). A job of the add-on that is a task of the Manager while the add-on is on: `id`, `title` (≤ 60), `does` (≤ 200, plain words), `every` (minutes, 10 to 1440), `levels` (`off`, `tell`, `ask`, `alone` in this order, `off` and `tell` always), optional `may` (the level until the owner sets one, never `alone`) and `look` (the command after `orch <name>` that prints `{"found": [{"key", "line"}]}`, reads only, within 60 s; the same thing keeps its `key`). `ask` needs `do`: the command that does it, run with the key as its last word after the person's yes; it checks again and ends with 0 and one line of what it did, else says why not. `alone` needs the job's own switch: `setting` (`where` = `workspace` with `key` = `table.key` of `.orch/config.toml`, or `computer` with a key of `<orch home>/<name>/settings.json`; `default`) and the commands `on` and `off` (called with `--by`). That switch on is Alone and the add-on does the job itself, as without the Manager; it tells the Manager's record with `orch.managerparts.did(root, "<name>-<id>", text)` |
| `[[setup_check]]` | At most 2 (ORCH-4729). The add-on's own row in the setup check (`orch doctor workspace`): `label` and `args` (the command after `orch <name>`). It prints `{"ok": true or false, "fact": "<one sentence>", "next": "<one step>" or null}`, or `{}` for no row. Read only, within 8 seconds; no answer = no row. It only informs and never holds work |
| `setup` | The command after `orch <name>` (e.g. `["setup"]`) that orch runs once the add-on is turned on in a workspace and after every update, so what it needs (a download) is there before its first use. stdin is empty; its last output line is shown (`<name>: …`); a failure never fails the add or the update. A command only a person may run refuses in a helper's shell and says how a person does it |
| `[[run_card]]` | At most 8. The add-on's own commands a run card (`orch ask <ticket> "..." --run "orch <name> ..."`) may run for the signed-in person with one click (ORCH-1749): `args` (the command after `orch <name>`, word for word; a word is literal or a slot: `{folder}` = one value, at most 200 characters, not starting with `-` (a slot named `folder` is shown on the card as its full path, and a card refuses a hidden folder in the home folder or the workspace's `.orch/`: ORCH-1911); `{part:notes\|meetings}` = one of these), `changes` (the add-on's words for what it changes, ≤ 120, may name its slots: `Turns on {part}`), optional `undo` (words after `orch <name>`, may use the slots). The card runs `orch <name> <args> --by human:<who>` (so the add-on takes `--by`); the add-on still checks the person itself. Any other `orch <name> ...` stays refused on a card |
| `starts_waiting` | `true` = while it is on, the add-on starts a ticket once the ticket or pull request it waits on is finished (it calls `orch run tend --wakes`). With no such add-on on, the CLI and the pages say that the ticket waits and how to start it, never that it starts by itself (ORCH-5105) |
| `[[offer]]` | At most 6 (ORCH-6421). What the add-on can do for a new ticket, so orch can choose it while the ticket is being written (Offers for a new ticket, below) |
| `reads_record` | `true` = the add-on reads the activity record of tickets that carry its data (`ext.<name>`), also of closed ones. orch then keeps the run files of these tickets when it cleans up old ones (activity.md, Retention), also while the add-on is off (#6658) |
| `recommended` | `true` = `orch init --recommended` turns it on (the core names no add-on; it reads this key) |
| `docs` | JSON file inside the add-on folder with the add-on's pages on the dashboard's Documentation page (`docs-pages.md`): flows, states and the commands behind them. Checked when the manifest is read; a bad file refuses the add-on |
| `gitignore` | Lines kept out of git (own block of `.git/info/exclude`, never the team `.gitignore`), added by `orch addon add`, removed by `orch addon remove`: relative paths inside the workspace, no leading `/`, no `..`, no `\`, no drive letter |
| `runs_agents` | `true` = the add-on starts agent runs; it does so only through `orch run start` (one claim per ticket, the workspace's agent) |
| `checks_own_stop` | `true` = `orch <name> stop` is not always a service stop (Factory: `stop <order> --file` is a stop review) or is not always refused to a helper (Services: its own ticket's service); core then skips its helper-shell guard for that stop and the add-on calls `service_guard.require_change` itself before it stops a service |
| `read_commands` | Optional (ORCH-5414), at most 32: the commands after `orch <name>` that only show, each one or more words as typed (`"list"`, `"script list"`; matched as the start of the line, after a leading `--dir <folder>`). With the key, a helper run of another workspace on this computer may run only these here; every other command of the add-on is refused to it ("This helper session belongs to another workspace …"), since it would start work or change settings there. Without the key only `start`, `stop` and `restart` are refused to it. Every shipped add-on names it (ORCH-5506); a command that may write, or where it is not clear, is left out. A `--dir` in front of the command reaches the add-on as the one full path orch checked; a second one is refused. People, and helpers of this workspace, are not touched by it |
| `requires` | Add-on names that must be active first; `orch addon add` refuses and names the missing ones (nothing is turned on by itself) |
| `needs` | `true` = implements `orch <name> needs --json` → rows of `needs.schema.json` for `orch needs` (only rows that are not ticket questions: those come from the tickets) |
| `leave` | `true` = implements `orch <name> leave --json`: `orch uninstall` runs it first, before anything else changes, and the add-on stops and removes everything it put on the computer outside the workspace folder for this workspace (a service entry, a scheduled task, the processes it started). Exit 0 = done (`next` is shown in the uninstall list); exit 2 = `orch uninstall` refuses with its `error` line, the one next step (ORCH-3664). `orch <name> leave --look --json` changes nothing and answers `{"left": [names]}`, what the leave step would take away: `orch addon remove` asks it while the add-on is still on, names what stays, and keeps the names in the local `.orch/run/addons-left.json`, because an add-on that is off is never run. `orch uninstall` then refuses with those names and `orch addon add <name>` as the next step, and `--purge` is refused while something is left. An add-on without `--look` answers with nothing (ORCH-5502) |
| `ticket_text` | `true` = implements `orch <name> ticket-text --json <ticket> [--again]`: up to 1 KB the core adds to the text a run of that ticket starts with (Text for a ticket's run). |
| `[mcp_server]` | Optional (ORCH-4535): one MCP server of the add-on's own that every helper run gets, like the servers of the workspace's list (through orch's MCP door). `name` (starts with `orch-`), `args` (run as `<orch's python> -m <run> <args>`; it speaks MCP over stdio), optional `platforms` (`sys.platform` values) and `needs` (programs that must be on the PATH), and `blocked_tools` (tools of it that helpers never get). No person's OK: it is the add-on's own code. A workspace or admin server of the same name is used instead |
| `before_start` | `true` = implements `orch <name> before-start --json`: the core asks it before every helper start which tool, model and account to use, or to wait (Before a helper starts, below) |
| `before_start_required` | Optional, needs `before_start = true` (ORCH-5454): the key of one of the add-on's own true/false settings, `[<name>] <key>` in `.orch/config.toml`. While it is `true`, no answer means wait (Before a helper starts, below) |
| `before_answer` | Optional, needs `before_start = true` (ORCH-6478): the key of one of the add-on's own settings. While it is set, the add-on is asked before a short answer without tools too (Before a helper starts, below) |
| `[merge_queue]` | Optional workspace merge queue. `read` and `add` are command argument lists after `orch <name>`, e.g. `read = ["queue", "snapshot"]`, `add = ["queue", "add"]`. Only an active, installed provider counts. |
| `chat_notes` | Optional, at most 8 (ORCH-3365). The add-on's own commands the Chat of a live session shows as a note when a helper ran them, so the core never names an add-on command: `args` (the command after `orch <name>`, matched as the start of what ran), `kind` (the note's kind the Chat draws, a short lowercase word; never a core kind: `refused`, `handover`, `ticket`, `review`, `push`, `sent`, `secret`), `take`: `url` = the pull request link among its words, note `{kind, url}` (exit 0; the link also counts as a pull request it named); `text` = its first word that is no flag, note `{kind, text}` (exit 0); `line` = the output line that holds `line` (plain words, case does not matter), note `{kind, why}` (any exit). Read from every installed add-on (entry point `orch.addons`) and from the shipped add-ons' catalog (`shipped_addons.json`), so a shipped add-on's line reads the same before it is installed; a bad entry refuses the add-on |
| `[page]` | `path` (starts with `/`), optional `label`, optional `live_session = true` (its page shows one ticket's live session: the dashboard's Watch live opens it): the add-on serves its own local page; needs `background = true`, unless `live_session = true` (then the dashboard draws the page and there is no server). Its base url is the checked `url` from `orch <name> status --json` (`http://127.0.0.1:<port>`) |
| `[[ticket_links]]` | Link types the add-on knows: `kind` (letters, digits, dashes and an optional add-on prefix, e.g. `github:pr`; not `url`, `ticket`, `artifact` or `file`), `label` (≤ 24), `icon` (a key), `match` (one or a list of `https://` patterns; `*` = one part of the address, a `*` at the end takes the rest), optional `statuses`, `preview = "thumb"`. Ticket references, below |
| `[ticket_fields]` | `section` (heading under the ticket's Details), `schema` (JSON Schema of `ext.<name>`; the same file as `ticket_ext` when both are set), `show_on_card` (≤ 3 field keys shown as a chip on board cards). Ticket references, below |
| `[acts.<verb>]` | What `orch <name> act <verb> [--by X] --json -- <ticket>` offers: `summary`, `who` (`anyone` · `people`), `writes` (`refs`, `ext.<name>`). Core knows `refresh` (Act: refresh, below) |
| `[permissions]` | Optional (ORCH-4320): what the add-on says it may touch, each a list of at most 20 short plain entries: `network` (internet addresses it talks to), `reads` (folders or files outside its own folder), `programs` (programs on the computer it runs), `secrets` (keys or logins it uses). Shown on the card of an add-on from a link; an entry that is new in an update is marked "New" on its update card. Its author's words: orch reads them, it cannot fence an add-on in |
| `[[home_card]]` | Optional (ORCH-4320), at most 3: a card on Home. `title` (≤ 40), `args` (the command after `orch <name>` that prints an `orch.addon-view/1` answer, same pull limits as Views; it runs each time the card is read, so it only reads and changes nothing), `size` (`small` · `wide`, default small), `refresh` (seconds, 30-86400, default 300), `optional` (true: the card shows only while its answer has a block or a notice; default false). Cards of several add-ons with the same `title` are drawn as one card, their chips in one row (ORCH-4922). Only the blocks `stat`, `list`, `chart`, `chips`, `table`, `headline`, `meter` and `board` are drawn there, the last three and a table with at most 5 rows and no buttons; others are left out. The person can hide a card or move it (kept in that browser) |
| `[[ticket_panel]]` | Optional (ORCH-4320), at most 2: a panel on the ticket page, under the add-on rows. `title` (≤ 40), `args` with the slot `"{ticket}"` exactly once (replaced by the ticket id), `when` (`"ext"`, the default: only tickets that hold `ext.<name>`; or a list of ticket kinds such as `bug`, `feature`, `draft`, `other`: only tickets of those kinds). Same blocks as a Home card (a list row's switch and buttons are left out in both places); the panel names its add-on in small text. A card or panel that has a reason for showing nothing exits `2` with `{"error": "<plain words>"}`: it shows that sentence (at most 200 characters, ORCH-6918) |
| `min_orch` | Optional (ORCH-4320): the oldest orch the add-on works with (`"0.30"`, `"0.30.1"`); an older orch refuses to add it and says to update orch first |
| `commands` | Optional (ORCH-4479), at most 2: more top-level words the add-on brings. `orch <word> <args>` = `<orch's python> -m <run> <word> <args>` (fleet: `orch server setup`). Never a core command or the add-on's own name; only an add-on shipped with orch gets its word, and a word two installed add-ons claim is refused with both names |
| `outside_workspace` | Optional (ORCH-4479), at most 8: the add-on's first command words that also run where the folder is no workspace (no `.orch/`; an `.agents/` folder alone does not count) while the add-on is installed, without turning it on. They run from `/` without `ORCH_ROOT`; as root with `-I` and only when the add-on's folder and Python are root-owned and no one else can change them. Never `start`, `restart`, `stop` or `act`. Inside a workspace the normal rule holds: off there = refused |
| `api-credits` | A file inside the add-on folder that lists the API credits it spends on: one `[[credit]]` table each with `name`, `label`, `provider`, `key` (where the key lives: `pass:<vault>/<item>` or `orch:<name>`, never the key), `unit` (`$`, `tokens`, `calls`), `spend` (`report` or `log:<file>`), optional `balance`. The same file a skill names with `metadata: api-credits`. A broken file hides only its credits (shown by `orch skill credits`), never the add-on |

All paths are relative to the manifest's folder and must stay inside it (no `..`, no absolute paths, no symlink leaving it).

## Offers for a new ticket (`[[offer]]`, ORCH-6421)

A person writes one sentence on New ticket. While the ticket gets its title and tasks, orch chooses what fits from the
offers of the add-ons that are **on**, the workspace's own skills and five ways of working (talk it through first is the chat's). An offer is data: no
add-on code runs to list or choose it, and an add-on that is off is never named.

| Key | Meaning |
|---|---|
| `id` | One short word. On a ticket it is `<add-on>.<id>` |
| `name` (≤ 40), `say` (≤ 120) | What the person reads: the name, and in one sentence what they get |
| `when` (≤ 200), `not_when` (≤ 200, optional) | When it fits and when it does not. This decides how often it is chosen wrongly |
| `examples` | Two requests as a person writes them, best in two languages |
| `words` | Optional, ≤ 24. Words that ask for it plainly. Without an AI login only these choose |
| `tell` (≤ 300) | The one instruction the helper reads |
| `yes` (≤ 120) | Needed when it leaves the workspace, goes to other people, costs extra or happens by itself: the line the person reads about what waits for their yes |
| `holds` | Needs `yes`. At most 12 commands after `orch <name>` (each also behind `act`, wherever options stand) that a helper on this ticket cannot run before that yes. It asks with `orch ticket choices <ticket> --ask <offer> "<what is ready>"` |

The words are copied onto the ticket (`choices` in ticket.schema.json), so removing the add-on changes no ticket.
Examples: Automation (`repeat`), Relay (`workspace`), Publish (`link`, `answers`), Browser (`read`), Files (`find`), Personal (`mail`).

## Install and activation

Two steps, one command for the user:

1. **Install** (per machine): the package goes into the orch uv tool env. Sources in the prototype:
   - built-in name: `orch addon add scheduler` → `workspace-addons/<name>` of the orch repo (same `ORCH_REPO`/`ORCH_REF` as orch itself);
   - local folder: `orch addon add ./my-addon` (a folder with `pyproject.toml`) → labelled "local (not checked by orch)" everywhere.
   - a git link (ORCH-4320): `orch addon add <link>[#name][@ref]` (https, ssh or `file:///` links; `#name` picks one
     add-on of a repo with `orch-marketplace.toml`, `@ref` a branch or tag to follow). See "Add-ons from a git link" below. Before installing, the CLI shows what the add-on brings (commands, skill and
   AGENTS text, ext key, dashboard tab, background process) and asks; `--yes` skips the question.
   Installed list: `~/.orch-tool/addons.json` `[{"name", "source", "version"}]`.
2. **Activate** (per workspace) — **the single switch**: `.orch/addons.json`
   `{"active": {"<name>": {"version": "0.2.0", "activated_at": "…Z"}}}`, written only by `orch addon add|remove`, **and** the
   consent record of this machine (below). A listing in `addons.json` alone (it arrives with a git clone) is only a wish.
   Only an active add-on gets: its `orch <name>` command in this workspace, its skill + AGENTS block, its dashboard tab and
   ticket-detail rows, its background process. Leftover files, `.orch/addons/<name>/` or `ext.<name>` data **never** activate anything. A command of an add-on that is
only listed answers `Add-on <name> is listed for this workspace but not turned on here. Turn it on: orch addon add <name>`.

**Consent record.** `orch addon add` writes `consent.json` in the user's orch folder (`~/.orch-tool/`, from the account
database, not `$HOME`): `[{"workspace_id", "workspace", "name", "source": "built-in"|"local", "path"?, "hash"?}]`. A local folder
is bound by a content hash: change one byte of it and the add-on is inactive ("changed on disk": `orch update` says so) until the
user runs `orch addon add <folder>` again. `workspace_id` is a random id in the gitignored `.orch/.local-id` (created by the first
`add`); a clone or a copy has none, so it has no consent. `ORCH_HOME` moves the orch folder only when it is a plain folder under
the real home, outside the current folder and the workspace, with no `.orch`, `.agents` or `.git` in it or above it up to home;
otherwise it is ignored with a note on stderr (a repo's `.envrc` cannot aim consent at a place it controls). `remove` drops the
record. The installed list (`addons.json` in the same folder) is the registry of what the machine installed through orch.

`orch addon add <name|path>` = install (if needed) + activate. `orch addon remove <name>` (this workspace):
1. `orch <name> stop` if `background = true` (the process also exits by itself when it sees it is no longer active);
2. removes `.orch/harness/skills/orch-<name>/` and its links (exactly that folder, never `orch-<name>-x`, which may belong to another add-on or the
   user) and its block in `.orch/harness/AGENTS.orch.md`;
3. drops it from `.orch/addons.json` → tab and ticket rows disappear;
4. keeps `ext.<name>` in tickets (hidden, never validated, never blocks ticket access) and `.orch/addons/<name>/`;
   `--purge` also deletes `.orch/addons/<name>/` and the `[<name>]` table of `.orch/config.toml`.
The package stays in the tool env (other workspaces may use it); `orch addon uninstall <name>` removes it from the machine.

`orch addon list --json` omits the built-in relay and publish clients unless active in this workspace.
The installation manager requests `orch addon list --catalog --json` to include both even while off.
Both return a JSON list with one entry per visible installed add-on, sorted by name
(`"installed": true`), followed by one entry per shipped add-on that is **not installed yet** (`"installed": false`,
always `active: false` and `running: false`, `source: "built-in"`; sorted by name). The available entries are read
from the local source folder only (never the network); one whose manifest cannot be read there is left out. Adding one
is still `orch addon add <name>`. Consumers that mean "installed" must check `installed`; `orch addon list` (text)
shows them in a separate "Available" group:
`[{"name", "version", "description", "source": "built-in"|"local", "installed": bool, "active": bool,
"dashboard": {label, icon, order, panel, title?, subtitle?} | null, "ticket_view": [{field, label, format}], "background": bool}]` — the one source the
dashboard uses (it shows the entries with `active: true`).

`orch addon check <name|./folder> [--json]` checks an add-on against this contract without importing or running it:
the entry point (exactly one `<name> = "<module>"` in `orch.addons` of `pyproject.toml`, or of the installed package),
`orch-addon.toml` beside `<module>/__init__.py` (the same check as `orch addon add`), the entry point and the manifest
agree on `name` and `run`, the skill's `SKILL.md` front matter says `name: orch-<name>` and a `description`, the AGENTS
block is not empty, and the `ext.<name>` schema is a valid JSON Schema of an object that has every `[[ticket_view]]`
field and `show_on_card` key. A name is a built-in add-on, a shipped add-on in the local source folder, or an installed
one. `--json`: `{"name", "folder", "ok": bool, "problems": ["<plain sentence>", …]}`; exit 0 when `ok`, 1 when not.
CI runs it over every package in `workspace-addons/` (`workspace/tests/test_addon_check.py`).

### Add-ons from a git link (ORCH-4320)

Labelled "From <host/path>, not checked by orch" everywhere (CLI, Settings › Add-ons "From your sources").

- **Fetch:** the person's own git (their sign-in; orch holds no password), only through `safegit`: https, ssh and file
  links, one commit (`--depth 1`), no submodules, no LFS, no prompts. An https link with a user name or token is
  refused (it would land in `.orch/addons.json`). The file list is checked before anything is written: no links, no
  submodules, no unsafe or case-clashing names, at most 5000 files, 5 MB a file, 50 MB in all.
- **Read without running:** the repo's `orch-marketplace.toml` (`schema = "orch.marketplace/1"`, `[[addon]]` with
  `name` and `path`) or its top-level `pyproject.toml` names the add-on folder; its manifest is checked as above, plus:
  not a shipped or core name, no `event_formats`, `run` is the manifest's folder name, `min_orch` met, helper text
  (skill and AGENTS block) at most 32 KB. Its `uv.lock` must list every runtime package from `https://pypi.org/simple`
  with sha256 wheel hashes; the add-on itself is `editable` or `virtual` `"."`.
- **The card** (`--preview`, or `orch addon add <link>` without `--yes`, exit 2): where from, version and commit, what
  it adds, `[permissions]`, packages. Nothing is added without `--yes`. `--expect <hash>` (the card's content hash)
  and `--commit <id>` (the card's commit) make sure exactly what was shown is added; the dashboard always sends both.
- **Its own environment:** `<orch home>/addon-envs/<name>/<commit12>-<hash8>/`, built by `uv venv` and
  `uv pip install --require-hashes --only-binary :all: --no-deps` from a requirements file orch writes from `uv.lock`.
  The add-on is never built: a `.pth` points at its snapshot in the guarded home. orch's own tool env is never
  touched, so nothing restarts. It runs with a cleaned environment (no keys, tokens or dashboard login).
- **Installed list entry:** `{"name", "source": "<snapshot>", "version", "hash", "folder": "<label>", "git": {"link",
  "ref", "commit", "label"}, "env", "previous"}`; `.orch/addons.json` lists `"source": {"git", "commit", "from", "ref"?}`
  so a teammate's `orch addon add <name>` shows the same card and needs `--yes --expect <hash>` (never `--yes` alone,
  never in a `--job`).
- **Update:** `orch addon outdated` (ls-remote, no code), `orch addon update <name> [--preview] [--yes] [--expect]`:
  the update card names what changed, a new permission marked `NEW`. `orch addon back <name> --yes` goes back to the
  version before (kept on the computer). `orch addon uninstall <name>` removes its environments and snapshot entry.
- **Dashboard:** the op `addon.link` (`do`: `read`, `add`, `look`, `update`, `back`) runs the same commands; only the
  owner's own sign-in at this computer may use it (never another person's sign-in, never a framed page). Its page, if
  any, runs sandboxed like every add-on orch does not ship.

### Add-ons made in a workspace: the light kind (ORCH-4321)

Labelled "Made here, not checked by orch" (CLI `orch addon list`, Settings › Add-ons "Made here").

- **Where:** `.orch/own-addons/<name>/` inside the workspace (in its git, so the team has it): `orch-addon.toml`,
  `main.py` (ONE file, standard library only), `skill/SKILL.md`, `skill/AGENTS-block.md` and, optional, its own
  design as `.html` files (Views, Own design). No `pyproject.toml`, no
  packages, nothing is installed. The folder name is the `name`; `run = "main"`.
- **What it may have:** every key above except `event_formats`, `before_start`, `ticket_text`, `merge_queue`, `[page]`, `setup`,
  `api-credits`, and `background`, `runs_agents`, `needs`, `leave`, `starts_waiting` set to true (`orch addon check` refuses them).
- **Make and try:** `orch addon new <name> [--from-skill <skill>] [--title <words>] [--template <look>]` writes one
  of the templates (`status-board`, `device-list`, `meter-page`, `table`, `pick-and-look`, `own-page`, `plain`);
  `orch addon try <name> <args...>` runs the folder's `main.py` once (cleaned environment, 30 s, turns nothing on) and
  checks what a Home card, ticket panel or page command prints against the blocks. The skill `orch-addon-maker`
  (installed with `orch init`) says how a helper makes one.
- **The yes:** `orch addon add <name>` (or its folder) shows the card: made in this workspace, who last changed it
  (git: author, commit, date, subject; or "not saved in git yet"), what it adds, `[permissions]`, the helper text.
  Only a person gives it: refused under a helper's tool, inside an orch run, and from the process of an add-on orch
  does not ship. Off a terminal it needs `--yes --expect <hash>` (the card's content hash); the dashboard's
  `addon.link` op does `own_read` (the card) and `own_on` (exactly that hash), for the owner on any sign-in of theirs
  (link, password, relay; ORCH-5304), and names the add-on by its folder, so it never reaches one from a link.
- **What runs:** the folder is copied into the guarded home (`addonsnap`, the same snapshot rule as folder add-ons)
  and that copy runs: `<orch's python> -I <snapshot>/main.py <args>`, with the cleaned environment of an outside
  add-on. Installed list entry: `{"name", "source": "<snapshot>", "version", "hash", "folder":
  ".orch/own-addons/<name>", "own": {"workspace", "by", "commit"}}`; `.orch/addons.json` lists
  `"source": {"own": ".orch/own-addons/<name>"}`. One name per computer: the same name from another workspace, a link
  or orch is refused.
- **A change needs a new yes:** while the folder's content hash differs from the yes, the add-on is off on this
  computer (`orch <name>` says so). The new card lists the changed, new and removed files, a unified diff (first
  120 lines), new permissions marked `NEW`, whether the helper text changed, and who changed it.
- **Off and gone:** `orch addon remove <name>` turns it off here; `orch addon uninstall <name>` drops the entry (the
  folder stays in the workspace).

`orch update` updates orch **and every installed add-on together** (one `uv tool install --reinstall` with all of them),
then refreshes skills and AGENTS blocks of the active add-ons in this workspace. Add-ons never update on their own.

## CLI contract (core and add-ons, same rules)

- `orch <name> …` runs the add-on as a subprocess in the workspace root, env `ORCH_ADDON=<name>`, `ORCH_ROOT=<root>`,
  `ORCH_BIN=<path of orch>`. Not active here → refused: `The scheduler add-on is not turned on in this workspace. Turn it on: orch addon add scheduler`.
- `orch --help` lists active add-ons in a group **Add-ons** (name + description), right under the core commands.
- Every command takes `--json`. Exit `0` = ok, stdout = one JSON value. Exit `2` = refused: stderr `Refused: <plain words>` (a `--yes` confirmation without a terminal: just its question),
  with `--json` stdout `{"error": "<plain words>"}`. Exit `1` = bug (traceback allowed on stderr). Same as the core.
- Add-ons change tickets only through the public CLI (`$ORCH_BIN … --json`), never by writing ticket files:
  `orch ext set <id> <name> '<json>' [--if-revision N] [--replace]` (checked with the add-on's `ticket_ext` schema;
  merged with what is there, or with `--replace` the whole block, so a key left out is removed),
  `orch ticket patch <id> --if-revision N '<json>'` (atomic; refused when `revision` changed), `orch log`, `orch wait`, `orch ticket list --json`.
  An add-on writes only `ext.<name>`, `.orch/addons/<name>/`, and the history entries it logs (`by: agent:<name>`).
- Config: one file `.orch/config.toml`; the add-on reads only its own table `[<name>]` (and `[<name>.*]`). Defaults live in the add-on.
- Required subcommands: `view --json` if `[dashboard]`; `start`, `stop`, `status` (all with `--json`) if `background`.

## Background (`orch start`, `orch stop`, `orch restart`, `orch status`)

An active add-on with `background = true` runs one process per workspace, started and stopped by its own commands:
- `orch <name> start --json` → starts it detached (or finds it running), exit 0, stdout `{"running": true, "pid": N, "url"?: "http://127.0.0.1:P"}`;
  refused → exit 2 with `{"error"}`. Must return within 60 s.
- `orch <name> stop --json` → `{"stopped": bool}` (false = was not running). `status --json` → `{"running": bool, "pid"?, "url"?}`, exit 1 when not running.
- `orch start` (core, in a workspace) calls `start` on every active background add-on, prints one line per add-on (its `url`, or
  `running (pid N)`), opens the first `url` in the browser when run in a terminal (`--no-open`), and records each in
  `running.json` in the user's orch folder: `[{"workspace", "name", "addon", "pid", "url"?, "started_at"}]`.
  After `orch <name> start` or `restart` that went well the core asks `status --json` and records the process the same way (#6761).
  Entries whose pid is gone are dropped whenever the file is read. With `--json` it prints one document,
  `{"workspace", "addons": [{"addon", "running", "error"?, ...}], "error"?}`: `error` (and exit 2) when an add-on did not start.
- `orch start --install-service` (Linux): the same start, installed as the systemd user unit
  `~/.config/systemd/user/orch-workspace-<workspace id>.service` (oneshot, `ExecStart=orch start --no-open`,
  `ExecStop=orch stop`, the installing terminal's cleaned PATH plus the agent tools' folders) and lingering turned on;
  `--json` adds `"service": {"unit", "path", "admin_line"}` (`admin_line`: what an admin still runs, else null). Refused
  on macOS and Windows. `orch stop --remove-service` and `orch uninstall` remove the unit.
- `orch stop`: in a workspace → that workspace; outside one (or `--pick`) → the running workspaces as a numbered list, the user
  picks a number or `all`; `orch stop <path|name>` / `--all` without asking. It calls `stop` on each active background add-on there.
  An add-on that is no longer on there is never run; its process ends by itself.
- `orch restart [--json]`: this workspace only: `orch stop` here, then the same start as `orch start` (no page is opened).
- `orch status [--json]`: `running.json` grouped by workspace `[{"workspace", "name", "addons": [{"addon", "pid", "url"?}]}]`.
- Runtime files of the background process (pid, port, nonce, log) live in `.orch/run/<name>/` (gitignored, 0700). A repo can
  still force-add files there, so an add-on never trusts them alone: no symlinks are followed (`.orch/run` or the folder being a
  symlink is refused; reads with `O_NOFOLLOW`, writes as a new file + rename), a pid counts only when it is > 1, and before any
  signal the add-on checks the process is its own: the start time of that pid equals the recorded one and, on POSIX, its
  command line is `-m orch_<name> … --dir <root>`; the dashboard also asks `GET /ready?c=<challenge>` and needs the pid and
  HMAC-SHA256(nonce, challenge) back (the nonce itself is never served). Not verified → nothing is
  signalled; `stop` says so (`{"stopped": false, "note"}`), and the stale file is replaced on the next `start`.
- The core prints or opens only `url`s of the form `http://127.0.0.1:<port>` / `http://localhost:<port>`, ignores pids ≤ 1, and
  strips control characters from add-on errors.
Add-ons without `background` are ignored by all three. The core never starts anything at login.

## Core commands an add-on may rely on (`--json`)

- `orch run start <ticket> [--mode live|oneshot] [--fresh] [--by <name>]`, `orch run send|stop|status <ticket>`: the only way
  to start or talk to an agent run (run.schema.json, run-pending.schema.json). A busy ticket queues the input; it is never refused.
- `orch needs --json`: rows of `needs.schema.json` (core rows + the pulled rows of active add-ons with `needs = true`).
- Questions: `orch ask <ticket> "<text>" --kind <name>:<what> [--option …] --json` adds a question whose `kind` the add-on
  owns, with an opaque `action` object (`--action '<json>'`); the add-on acts on answered questions of its own prefix. `via` is a free short word.

- `orch ticket list --json`: a plain JSON list of ticket objects (`ticket.schema.json`, with `revision` and `ext`); done and dropped tickets only with `--all` (or `--status <s>`).
  `orch ticket show <id> --json`: one ticket; `ext.<name>` is left out for add-ons that are not active.
- `orch addon list --json`: above. `orch relay status --json`: `{"configured": false}` or
  `{"configured": true, "url", "workspace"}`; it never touches the network (the dashboard shows Inbox when `configured`).
- Errors with `--json` on stdout: `{"error": "<plain words>"}`, exit 2.

## Reserved core commands for records, jobs, keys, sessions and connections (draft 02)

`record`, `job`, `secret`, `conn` (and the `run screen` / `run type` subcommands, under the reserved `run`) are core commands;
no add-on may take these names (schema; `screen` and `type` are reserved too so they never look like core verbs). Add-ons
(Focus, Usage, the dashboard) read records, jobs, sessions and counts **only** through them, never from `.orch/record/`,
`.orch/run/` or the key folder:

| Command | Answer | Contract |
|---|---|---|
| `orch record tail [--ticket T \| --run R] [--since C] [--follow] --json` | NDJSON stream (`cli-answer.schema.json` `stream_line`) | activity.md |
| `orch record query … [--limit N] [--after C] --json` | page of `orch.activity/1` events | activity.md |
| `orch record counts [--days N] … --json` | `orch.counts/1` with inventory | counts.md |
| `orch record settings --json` | `{keep_days, max_mb, share_counts, share_names, record_mb, detail_mb, runs}` (effective values, read only) | activity.md |
| `orch record delete-detail <ticket> --proof-stdin --json` | `{"deleted": n, "ticket": "t_…", "kept": k, "unreadable": u, "skipped": s}` (a person only; `u` > 0: show "N runs could not be read; their detail was not deleted"; `s` > 0: show "N detail files were changed outside orch; they were not deleted") | activity.md |
| `orch config get\|set insights.share_counts\|share_names\|keep_days\|max_mb [--proof-stdin] --json` | `{"<key>": <effective value>}` (widening: a person only) | human-proof.md |
| `orch record propose --json` (the draft on stdin, proposal.schema.json `$defs/draft`) | the stored `orch.proposal/1` (check-up runs only) | proposal.md |
| `orch job start\|step\|progress\|artifact\|metric\|table\|link\|log\|end\|run …` | the stored `orch.job/1` event | job-events.md |
| `orch secret env\|file\|exec\|list\|get …` | child's exit code / page of names | secrets.md |
| `orch run screen <ticket> --follow --json` | NDJSON `orch.screen/1` stream | screen.md |
| `orch run type <ticket> --takeover\|--release --proof-stdin --json` (proof, then keys, on stdin) | take-over state | screen.md |
| `orch conn list\|show\|allow …` | page of connections / one connection | inventory.md |

- **Human-only commands** (take-over, typing, widening settings, delete-detail, key and profile changes, connection
  grants, check-up decisions) need a proof from the human channel on stdin (`--proof-stdin`, invariant H1,
  human-proof.md); `--by` is never proof. Add-ons cannot mint one: only the page servers a person started hold the key.
- **Paged answers.** A list that can grow answers `{"items": [...], "next": "<cursor>" | null}` (`cli-answer.schema.json`
  `page`), newest first, `--limit` 1–500 (default 100), `--after <next>`. The cursor is opaque (letters, digits, `._~-`).
- **Errors.** Exit 2, stdout `{"error": "<plain words>", "code": "<code>"}` (`cli-answer.schema.json` `error`; `code` is
  optional and new: `refused`, `invalid`, `not_found`, `not_allowed`, `switched_off`, `locked_by_admin`, `conflict`, `gone`,
  `too_large`, `busy`, `not_available`, `tampered`, `needs_person`, `changed`). Error text never holds a key value (secrets.md, Hiding).
- **Streams** (`--follow`): one JSON object per line, flushed per line; `{"type": "ping"}` at least every 15 s; a line
  `{"type": "error", "error", "code"}` is the last one, then exit 2. Readers skip unknown types. The add-on restarts a
  stream with its last cursor after a drop; the core never relies on the reader keeping up (it drops a slow reader with
  `error` code `busy` after 1 MB of unread output).
- **Proof-holding servers never use `ORCH_BIN` or PATH.** A page server that holds `human.key` (human-proof.md) runs the
  core as its own `sys.executable -I -m orch` (absolute path, isolated mode: `PYTHONPATH`, `PYTHONHOME` and the user site are
  ignored) for every call, so an inherited or planted `ORCH_BIN` or PATH
  never receives a proof, typed text or a key value. `ORCH_BIN` is honoured only by the test harness, never by these servers.
- **A fake orch for tests: `ORCH_BIN`.** Other add-on code calls `$ORCH_BIN` (set by the core for every add-on run, falling back to
  `orch` on PATH) through `orch.procs.orch_cmd()`: on Windows the orch launcher (`orch.exe`) is never started, and with no orch on
  the PATH it is orch's own Python (`<python> -I -P -m orch`) instead (ORCH-2138: a company computer may block .exe files). Tests point it at the fake (`workspace/tests/fakes/orch_fake.py`, slice 0.8), which replays the contract
  vectors (`vectors/activity-v1.json`, `examples/screen/`, `vectors/jobs-v1.json`, `examples/counts/`) for `record tail`,
  `record counts`, `job`, `run screen`, so add-on code does not change when the real commands arrive.
- **Small state files: `orch.statefile`** (ORCH-3851). An add-on keeps its own JSON state under `.orch/addons/<name>/`
  through the core's one helper instead of a copy of its own: `read_json(path, default, kind=, notes=)` (utf-8, a byte
  order mark skipped; missing, a link, too big or broken gives the default and, for broken, one line in `notes`),
  `write_json` / `write_text` (new file + rename; on Windows a reader holding the file is waited out) and
  `locked(path, wait=, busy=, error=)` (a lock file naming its holder: a holder that died frees it at once, a holder
  removes only its own lock). Additive: add-ons that still carry their own code keep working.
- **Files of a running service: `orch.runfiles`** (ORCH-4756). An add-on with a background process keeps its record and
  log in `.orch/run/<name>/` through the core's one helper, never a copy of its own: `run_dir` (private folder, links
  refused), `read_json` / `write_json`, `open_append`, `remove`, and the process checks `valid_pid`, `alive`,
  `proc_start`, `command`, `runs_args` (a pid from a file counts only when the process is proven to be the add-on's).

## Merge queue (`[merge_queue]`)

`merge_queue.read` is local and read-only. It prints, for example,
`{"bases":["develop"],"entries":[{"url":"https://github.com/o/r/pull/1","state":"waiting","ticket":"t_abc123"}]}`.
Entries have a URL and state (`waiting`, `running`, `merged`, `out`), optionally a ticket and ISO `ended` time.
`entries: null` means the queue file is absent or unreadable: do not open a revert. An empty array means a
readable, empty queue. The base-branch guard applies even before the first entry. `merge_queue.add` accepts
`<url> --ticket <ticket>` and optionally `--first` for a priority fix. A workspace uses one queue provider.
A person's Merge click on a card asks it first (ORCH-6770): `<url> --ticket <ticket> --on-click <commit> --json` prints
`{"taken":true,"line":"..."}` when merging now would throw away a group being checked: the queue then has it in line and
merges that commit after the group, once the click is written on the ticket; the core shows `line` and merges nothing.
`{"taken":false,"line":""}`, any other exit code or no answer (a provider that does not know it): the click merges now.

## Before a helper starts (`before_start = true`)

Any add-on can say which helper tool, model and account a start uses, or that the work waits. Schema:
`before-start.schema.json` (`request`, `answer`). Core: `workspace/src/orch/startask.py`, tests `test_startask.py`.

- `orch run start` (live or one turn at a time, every caller) runs, before anything is claimed, for each active add-on
  with the key, in name order: `<orch's python> -m <run> before-start --json`, stdin = one `request` (the ticket's
  plain facts without history or note, `ext` of active add-ons only, who starts it, the tool it would use, the tools
  found here, `providers` (whose sign-in each of those tools runs on, from the tool's `provider` in agents.json),
  the ticket's model, `model_up` (orch or the helper moved it up to the big model), and `chosen`: what a person or
  the caller set). 15 seconds at most. `empty` names the accounts whose helper just stopped on their usage limit, with
  the time they have room again: do not pick one of them before that, whatever its numbers say.
- Answer `{"go": true, "agent"?, "model"?, "account"?, "say"?}`: the core uses `agent` only when no tool was given for
  this start and it is one of the tools found here, `model` only when a person did not set the ticket's model, shows
  `say` as a note. The first add-on that names a tool or model wins. `account` is a label, never a key or login.
  With `account`, an optional `keyname` (the NAME of a key in the workspace's key store, never its value) makes the
  start run on that credit like a start on an API key (keystart.py: one step at a time, spend counted); a json key
  shaped like a model gateway (workspace/src/orch/gateway.py) runs the tool through that gateway. A key the core
  cannot use here leaves the start as usual, with a note (ORCH-2795).
- **When the start has begun** (ORCH-5433): the question is no start. One that finds every helper place taken waits in
  line and is asked about again. An answer that wants to know carries `tell`, the add-on's own id for this start (only
  when the request has `tells: true`); once the helper has begun the core runs `<orch's python> -m <run> start-began
  --json` once, stdin = `began` (ticket, run, tool, `tell`, the `account` the run really uses, null = the tool's own
  login). 5 seconds at most; its output and a failure change nothing.
- Answer `{"go": false, "why", "until"?}`: an automatic start waits in line with its priority, like one that finds
  no free helper place ("<ticket> waits in line: <why>.", `pending: true`, `held`, `hold` = the add-on; ORCH-4807), and
  starts from there once the add-on says go; the ticket shows Waiting with `why` (`waiting_on` kind `time` with `until`, so the usual time wake starts it again;
  without `until` kind `external`), one history line per reason. A person's own start goes ahead with
  "Started anyway: <why>" as a note.
- No answer in time, exit not 0, or not an answer: the start goes on as before, with one note. No add-on with the key:
  nothing is called and nothing changes.
- `before_start_required = "<key>"` in the manifest (ORCH-5454): while the add-on's own setting `[<name>] <key>` is
  `true`, no answer counts as `{"go": false}` without `until`: an automatic start waits in line with a plain reason
  and is asked about again, a person's own start goes ahead with the note. For a switch that promises something an
  unanswered start would break. The same wait counts when the key an answer named (`keyname`) cannot be used for this
  start (ORCH-5550: it is gone, or the helper tool cannot start on it); with the setting off that start goes on as
  usual with a note. A config file that is not valid TOML but names the key counts as on. A start on an
  API key (`credit`) is not held by a missing answer.
- `before_answer = "<key>"` in the manifest (ORCH-6478): while the add-on's own setting `[<name>] <key>` is set, orch asks
  the same question before a **short answer without tools** (a ticket guess, a meeting summary, a webhook check), with
  `answer: true` and an empty `ticket`. The answer names a model gateway (`account`, `keyname`), says `{"go": true}` (the
  tool's own sign-in) or refuses. Nothing waits in line: a refusal, no answer and a key that cannot be used mean that the
  short answer does not run, with the reason. Core: `startask.for_answer`; its spend is counted like a helper's step.
- Only a real new start asks: when a helper already holds the ticket (the message goes to it), nothing is called.
- A start on an API key adds `credit` (its label) to the request. Its answer may only refuse it: `go: false` refuses
  the start ("Not started on <credit>: <why>", for a person too, the ticket is not held); `agent`, `model` and
  `account` are not used.
- The add-on does any switching itself before it answers. It cannot change a running session: an answer counts for
  this start only.

## Text for a ticket's run (`ticket_text = true`)

An add-on may add lines to the text a run of one ticket starts with (Lessons: what earlier helpers learned that fits
this ticket). Core: `workspace/src/orch/tickettext.py`, tests `test_tickettext.py`.

- For each active add-on with the key, in name order: `<the add-on's python> -m <run> ticket-text --json <ticket>`; with
  `--again` when the same conversation goes on, so the add-on says only what is new. Stdout: `{"text": "<lines>"}`,
  empty = nothing to say.
- At most **1024 bytes** UTF-8 per add-on, cut at the last whole line; characters that do not print are removed.
- 10 seconds at most. Not in time, exit not 0 or another answer: nothing is added and the start goes on, without a note.
- The text is data for the helper; the add-on's first line says so.

## Act (the buttons and switches of a dashboard tab)

A view action `{"op": "addon.act", "args": {"verb", "target"}}` becomes one generic call. An add-on that has such actions
**must** have this subcommand, with exactly these arguments (the dashboard sends nothing else):

`orch <name> act <verb> --by <actor> --json -- <ticket id>`

- `--by <actor>` is required to be accepted: the person who pressed the button (`human:<user>`). The add-on records it on every
  `orch` call it makes for this action (`orch ext set … --by <actor>`, `orch run start … --by <actor>`, `orch log … --by <actor>`).
  Without `--by` it uses its own actor (`agent:<name>`).
- `--json` is accepted too. Exit codes and error text are the CLI contract above (`2` = refused, `{"error": "<plain words>"}`).
- **Undo after an act** (ORCH-6585, optional): an act that can be taken back answers `undo` = `{"verb", "target"}`, an act of
  the same add-on that takes it back, beside `next`. The dashboard then shows the first sentence of `next` with an Undo
  button that runs it. An older dashboard ignores the field. Lessons: `rm` names `restore`.
- The dashboard has tests that run `addon.act` against the real `automation` add-on, so a mismatch fails the build.

## Views (dashboard tab)

Display text should fit the limits in `addon-view.schema.json`. The dashboard clips an overlong
display field to its limit with a trailing ellipsis, keeping the rest of the view. It checks the
whole string for markup before clipping. Links, IDs and action arguments retain strict validation.
The producer data is unchanged; only the dashboard copy is shortened.

The dashboard (itself an optional add-on, the host) never imports add-on code. For each active add-on with `[dashboard]` it
**pulls** `orch <name> view --json` (timeout 2 s, max 256 KB stdout, validated with `addon-view.schema.json`):
- ok → render blocks, header "as of HH:MM" from `generated_at`, optional `notice`;
- timeout / error / invalid → keep the last good result (in memory) with a "not up to date" state, or the error state if none.
`view` must be read-only, fast, and must not start a background process. Blocks: `stat`, `list`, `calendar` (days strip; a repeat
more often than hourly is one item per day with `every` ("Every 5 min", shown instead of the time) and a muted `note`;
`compact` = one row per day, empty days folded),
`timeline`, `chips`, `table` (typed columns text/number/duration/date/tone; `compact` = 40 px rows, `show: N` = the
first N rows, the rest behind one "Show N more" button). Items may have a `link`: a ticket id (opens the
ticket), an `https://` URL (new tab), or `addon:<path>` — a page of **this** add-on: the dashboard resolves it only against
the same add-on's checked `[page]` url (`http://127.0.0.1:<port>/<path>`); no `..`, no leading `/`, never another add-on or
host. The only ways back are list rows' `toggle`/`actions` (fixed ops) and one optional `button` next to `notice` (op
`addon.start`); never a command line. Tone: `neutral` · `good` · `warn` · `needs-you` · `bad`.

**Page layout (all optional, older dashboards ignore them):** `header` (a status pill, one quiet link, one primary button at
the right of the page heading), block `meta` (quiet text at the right of a block heading), `calendar.title`, list `count`,
`span: "half"` (two consecutive half lists sit side by side), list `page` (ORCH-3614: one page of a list the add-on keeps; the
dashboard asks for page k at `/api/addon/<name>?page=k`, which pulls `orch <name> view --json --page k`; only an add-on whose
`view` takes `--page` sets it), `compact` (one line per row, `meta` cells, `actions` on hover) and
`empty` (mark, title, sentence, one button or link when a list has no rows), blocks `footnote` (one quiet line plus a link),
`settings` (label / value / note rows) and `radio` (one choice, drawn in the card of the `settings` block before it). Visuals (ORCH-746): block `chart` (bars per label, e.g. per day: up to 31 labels, up to 3 series each with a name, a tone as
its colour and one number per label; `stacked`; two `half` charts sit side by side; each column says its numbers on hover or
focus), block `flow` (work moving left to right through up to 4 stages, each with a label, a headline, a quiet line, linked chips
with an optional place number, a progress bar and a row of small bars; `active` marks the stage where work happens now), and
for a `table`: `compact` (one line per row, long text ends in an ellipsis), `filter` (a text column whose values become tabs
with counts), `fold` (under All only the first N rows, then "Show N more"), a row's `links` (a link of its own per cell, e.g. a
pull request number to GitHub; the row's `link` then sits on its first cell without one) and `tones` (a cell drawn as a chip
in that tone). Links may
also be `app:<page>[/<sub>]`, a page of the dashboard (`app:settings/phone`). The extra ops the dashboard draws are fixed:
`addon.edit` (the schedule dialog of a ticket), `addon.prompt` (args `verb`, `target`, `value`, `label`: a small dialog with one text line prefilled with `value`, titled `label`; Save sends `addon.act` with that verb and target and the new text as `value` (plain text, 1–200 characters, no control characters); used by Lessons' Edit), `addon.refresh` (read the view again), `addon.allow` (a row's "Allow on this computer": the person signs sync's Allow for that ticket and this add-on's block), `link.share|copy|extend|stop` (the shared
links of the publish add-on) and, for `radio`, `addon.act` with a plain verb and a plain-word target.

**Building kit (ORCH-4744, all optional, older dashboards skip it):** on the view `layout` (`one`, `two`, `side`) with `column`
1 or 2 on a block, and `accent` (`mint`, `blue`, `violet`; warning and error colours never change); blocks `headline` (one
sentence), `meter` (levels as `bars` or `dials`), `board` (things as `rows`, `tiles`, `bars` or `dials`, each with a state,
a text that wraps, up to 6 levels and up to 4 buttons whose target is the item's own `id`) and `own`; `stat.text`; and
`meters` in a `split` panel. An unknown layout or accent is the default.

**Own design (ORCH-4744, only an add-on made in a workspace):** `own_page: "<file>.html"` draws the whole page, a block
`own` {title, file} one piece (at most 4). The file lies beside `main.py`, at most 256 KB with everything inline, and is part
of the folder the person says yes to. The dashboard serves it at `/api/own-page/<name>/<file>` only from that agreed
content, only while the add-on is on, only to its own frame, with the lock of Chat's small apps (`mcpapps.py`: sandboxed
opaque origin, `default-src 'none'`, an empty `Connection-Allowlist`, no frames, no peer connections). In the page
`orch.show(fn)` gets the view's `data` (an object, at most 64 KB) now and at each change; `orch.act(verb, target)` asks for a
button. It counts only when the current view offers exactly that button (`board` or `split`), and orch asks the person first
unless the button says `safe: true`. `blocks` stay needed: orch writes what they call wrong above an own page, and draws them
when the page fails, does not draw within 5 seconds or did not finish opening the last time (a page that loops forever
freezes its tab), on a Home card and in older dashboards.

**One product:** the dashboard renders blocks with the orch design system only (tokens, the fixed icon set, motion, skeleton
while loading, the same empty and error states and wording); add-on tabs sit in the same nav list as Tickets/Inbox, ordered by
`order` — there is no "plugins" area. Add-on text never carries HTML; the dashboard sets it with `textContent`.
Published dashboard snapshots leave add-on tabs and ticket rows out unless the user asks (`--with-addons`).

## Skill and AGENTS block

Skill folder is exactly `orch-<name>` (`SKILL.md` front matter `name: orch-<name>`; a manifest `skill` path may have any folder name,
the copy in `.agents/skills/` is always `orch-<name>`), written like the core skills: plain words, commands first,
"ask the user before anything that can't be undone". The AGENTS block sits between `<!-- orch:addon:<name> -->` and
`<!-- /orch:addon:<name> -->` and is replaced as a whole; text outside the markers is never touched. The block: a heading
`## orch-<name>`, one line what it is, `Read .agents/skills/orch-<name>/SKILL.md`, at most 4 lines more.

### Live text under an add-on block

An active add-on may keep text that changes between starts (Lessons: the few that fit most tickets) in
`.orch/addons/<name>/AGENTS-extra.md`. `harness.rebuild()` appends it right under that add-on's block in
`AGENTS.orch.md` (so the start text and every copy's `.orch-harness/AGENTS.orch.md` carry it), only while the add-on's
block exists (turned on here). The core names no add-on: it reads the file for every add-on block. Hard cap **3072 bytes**
UTF-8: longer text is cut at the last whole line that fits; HTML comments are stripped; a link or a non-file is ignored.
The add-on writes the file (new file + rename) and then calls `orch.harness.rebuild(root)`; deleting the file removes the text.
The text is data written by helpers or the person, never orders: the add-on's first line says so.

### Skills that say what is on (template)

A skill may change with what is turned on or connected. Its `SKILL.md` (and `AGENTS-block.md`) may hold
`{{#fact}}...{{/fact}}` (kept when the fact is true) and `{{^fact}}...{{/fact}}` (kept when false); a tag alone on its line
leaves no blank line. Facts are booleans from local state only (never a name or text another workspace wrote). The
front matter is `description: "{{description}}"`, built from `description.toml` next to it: `[online] lead`, `not_for`
and `[[online.part]] when = [facts], text`; the parts whose facts are all true are joined into
"<lead> Use when you need to: a, b, or c. <not_for>" (150-500 characters, must contain "Use when" and "Not for"). An
optional `[offline] text` is used while the fact `connected` is false. `description.toml` is not copied to the project.
A skill can declare its own boolean tags in the same file: for example, `[service_facts]` with
`webhooks = "relay"` makes `webhooks` true when the workspace has a relay connection. The only service
values are `"relay"` and `"publish"`; each checks the saved connection locally, without contacting the service.
Keep `SKILL.md` short: rare parts go in `topics/<page>.md` next to it, and `SKILL.md` says when to read which page. Pages
may hold the same tags; a page that renders empty (its feature is off) is not installed.
Core renders it (`skillrender`) when an add-on is added or removed and when the relay or publish connection changes;
it writes only on change and prints "Skills updated; helpers use them from their next session." A skill with no
`{{` is copied as is. Every skill has the parts "When to use", "Recipes", "Rules"; the AGENTS block is a heading plus at
most 3 lines. `workspace/tests/test_skills_lint.py` checks all of this for every shipped skill and every fact combination.

## Ticket data

`ext.<name>` is a free object for the core. When the add-on is active, every CLI write of `ext.<name>` is checked with its
`ticket_ext` schema; a failing check refuses that write only. Inactive or unknown `ext` keys are kept unchanged and not shown.
A boolean property may carry `"x-orch-off": true|false`: the value that switches the add-on's work off. On a done or
dropped ticket a helper may still write those fields to that value (nothing else), so it can switch a repeat off there.
It may also remove the planned next start (`next_run`, `each_run`), and the whole block unless a field whose off value is
`true` is set (an absent `true`-off field reads as on, an absent `false`-off field as off).
A property may carry `"x-orch-bookkeeping": true`: a field the add-on writes by itself at every run (its last and next
run). A write by the add-on itself (`agent:<name>`) that changes only such fields adds no line to the ticket's history;
any other change, and any write by a person or another agent, still adds one.
A property may carry `"x-orch-recorded": true`: a field the add-on starts work on. While the helper sandbox is on, orch
notes outside every helper's reach what it was set to and by whom (`orch ticket set`, `orch ext set|unset`, a new ticket,
the add-on's refresh, a person's own Allow of what sync holds back). The add-on asks `startnote.field_here` before it acts:
a value a helper wrote into the ticket's file, or one from another computer that no person allowed here, does not count.
With the sandbox off the file counts.
Waiting is core (`waiting_on {kind: time|ticket|question|external, until?, ref?}`): the core records it and never promises
that something wakes the ticket; an add-on (the scheduler) may wake `kind: time` tickets.

## Ticket references and add-on fields

A ticket's `refs` holds web addresses, tickets, artifacts and project files (ticket.schema.json).
Use `orch ref add <ticket> <target> [--kind K] [--title T]`, `orch ref list <ticket>` and
`orch ref rm <ticket> <n|target>`. `orch ref set <ticket> <n|target> --status <word>` records the state of a web reference
(`status` and `seen_at`; `at` and `by` stay who added it). Targets are http(s) addresses, ticket keys or ids,
`artifact:report.pdf`, `artifact:DM-9/report.pdf`, or `docs/spec.md:40`. Repeating a target keeps one entry.
Ticket and artifact references store ticket ids; titles and status are read when shown.
Absolute or outside-project file paths stay in `.orch/local/refs/<ticket id>.json`, on this computer only.

Existing add-on fields stay. The manifest table remains `[[ticket_links]]`.
Web references keep `{kind, url, title?, status?, seen_at?, thumb?, at, by}`. The kind comes from an active add-on's
address pattern, or is `url`. `workspace/src/orch/refs.py` chooses the display:
1. An active add-on kind supplies its label and icon.
2. Otherwise the known-sites table supplies the site's name and icon.
3. Otherwise it shows "Link" and the short address.

A stored `status` is shown for every web reference (first letter upper case), after the site's name (`GitHub · Open`),
not only for an add-on kind.

An add-on that is off changes nothing in the file; its references regain their label and status when it is on.

`[ticket_fields]` turns `ext.<name>` into fields under the ticket's Details. Types come from the schema: `enum` =
choice (`x-labels` gives the shown words), `number`/`integer` = number, `format: date` = date, `format: uri` = url,
other `string` = text; `readOnly` = filled in by the add-on (people cannot set it), `x-hidden` = kept, not shown.
People set one field with `orch ticket set <ticket> <name>.<field> <value>` (empty value clears it); the value is
checked against the schema and refused in plain words (`Can't set Channel to "radio". Pick one of: YouTube, …`).
`orch addon list --json` carries `ticket_links`, `ticket_fields` (`section`, `show_on_card`, `fields: [{key, title,
type, options?, read_only, hidden}]`) and `acts` (verbs) for the dashboard.

## Act: refresh

An add-on with `[acts.refresh]` looks up its own references (e.g. a pull request's state) when someone clicks Refresh or an
agent runs `orch <name> act refresh [--by X] [--json] -- <ticket>`. Core runs the add-on's `act refresh` as usual; the
add-on prints ONE JSON object and never writes the ticket:

```json
{"ticket": "DM1-12",
 "refs": [{"url": "https://github.com/acme/billing/pull/418", "title": "Add CSV export for invoices", "status": "merged"}],
 "ext": {"github": {"pr_status": "merged"}},
 "say": "Pull request #418 was merged."}
```

Core merges it in one locked write: references are matched by `url`; only `title`, `status` (`[a-z0-9 -]`, ≤ 24) and
`thumb` (`artifacts/<file>`) change; `ext` only under the add-on's own name, checked with its schema; anything else
is ignored or refused. One history line per change (`<name> refresh: <link> status open -> merged`). Nothing changed →
nothing is written and `say` (or "Nothing to update.") is printed. `--json` prints `{ticket, key, changes: [{what, url?,
name, field, old, new}], say}`. Exit codes as for every add-on command. There is no timer in core: an add-on that wants
regular refreshes adds a schedule. Example: `workspace/tests/test_refs.py` (`REFRESH`) refreshes GitHub pull requests
with `gh pr view <url> --json state,title`, and answers "gh is not installed here" without it.


`ticket_ext_inert = true` declares that `ext.<name>` is data only and never starts work.
It defaults to false. Sync holds changed non-inert blocks until a person approves
that exact canonical block hash in this machine's local approval store. A declaration
inside a synced ticket has no authority; only the installed add-on manifest counts.
