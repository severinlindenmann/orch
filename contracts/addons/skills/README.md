# Skills add-on (`orch skills`, Preview, ORCH-834, ORCH-842)

Everything helpers get in a workspace, in four kinds, and Turn off / Turn on **for this workspace only**.
Delete moves a skill of this workspace or of this computer into a Bin, Restore puts it back, New skill makes a draft
(ORCH-841). Edit changes this workspace's skills and instruction files (ORCH-840). Remove from here deletes only the
workspace's copy of a shared skill (the admin keeps it). Nothing else is moved, edited or deleted.

## Commands
| Command | What |
|---|---|
| `orch skills list [--json]` | Every item (schema `orch.skills-page/1`, below), with its id |
| `orch skills off <id>` / `on <id>` `[--by X] [--json]` | Turn one item off or on here; only a person (refused under a helper tool or with `--by agent:`); exit 2 with the reason when it cannot be |
| `orch skills delete <id>` `[--by X] [--json]` | Move one skill (`skill:workspace:…` or `skill:mine:…`) into its Bin; only a person |
| `orch skills bin [--json]` | What is in both Bins (`bin`, below), newest first |
| `orch skills restore <bin id or skill id>` `[--by X] [--json]` | Put one Bin entry back where it was (refused when a skill of that name is there), or bring back a shared skill removed from here (starts a relay update); only a person |
| `orch skills new <name>` `[--by X] [--json]` | Make `.agents/skills/<name>/SKILL.md` with the standard header, status draft, owner = the person; only a person |
| `orch skills remove <id>` `[--by X] [--json]` | A skill your admin shares: out of this workspace (relay updates skip it); only a person |
| `orch skills check <id> [--json]` | Ask the helper tool once (its `connection_check` list command, as the core's health check does) which connected services are signed in; kept in `.orch/addons/skills/signin.json` |
| `orch skills history [--json]` | Who turned on, off, edited, removed, deleted, restored or made what, and which shared skills arrived or were updated by the admin (newest first, last 200) |
| `orch skills needs --json` | The Needs row (contracts/needs.schema.json) when shared skills are new or changed since the last OK: one quiet note (`warn`, id `skills:changed:<hash of the changes>`, button OK = act `seen`). The first look writes `.orch/addons/skills/seen.json` (orch.skills-seen/1) quietly; only skills taken here count (not removed here, not refused on this computer); removals are not shown (ORCH-4114) |
| `orch skills seen [--by human:X] [--json]` | A person marks the new and changed shared skills as seen (act `seen`, target `skills:changed`); a helper is refused |
| `orch skills act on|off|remove|restore|check|delete|new|apps-on|apps-off --by X --json -- <target>` | The page's clicks, run by the dashboard as the person (`[acts.*]`, who = people). Targets: an item id; `bin:<workspace|mine>:<entry>` or a removed shared skill's id for restore; `skill:workspace:<name>` for new; `apps:<server>:<code>` for Apps in Chat (ORCH-4673: `apps-on` shows a service's app in Chat without asking, `apps-off` takes that yes back; the code names the addresses the person looked at) |
| `orch skills start|stop|status|run` | The background process that serves the page (`[page]`, port 8436 or any free one) |

## Items
`id` = `<kind>:<where>:<name>`: kind `skill` · `instructions` · `service` · `login`; where `orch` (orch and its add-ons) ·
`workspace` · `admin` (shared over the relay) · `mine` (this computer, outside the folder) · `account` (a service of the
helper tool's account, only from the last `check`). Each item has `name`,
`description`, `on`, `can_off`, `locked` (why not, plain words), `tools` ({"Claude": "on"|"off", "Codex": ...} for the
helper tools found here), `note` ("Codex still sees it" when off but a tool still sees it), `problems` (Needs a look),
`actions` (other clicks: `remove`, `restore`, `check`), `tool_limit` (why a tool cannot be switched for it), and for
skills `fields` (the header metadata read by `orch.skillmeta`, ORCH-532; without it only the description).
Shared skills also carry `newer` (the admin has a newer version, or newer settings wait for the next relay update);
a removed one shows as a row with `removed: true` and the action `restore`. Services carry `signin` (plain words) and
`signin_state` (`connected` · `needs-sign-in` · `failed`), `check_hint` (the words next to Check sign-in) and, when
only the helper tool turns them on or off, `manage_in` (its label; no switch here). `account` rows also carry `from`
("In your Claude account"). The page has `services_checked_at` (the last `check`, or null). Logins carry `on_means`,
`off_means` and `scope`.

## Where the tool details come from
The add-on names no helper tool. Each tool's per-folder switches (settings file, format, where a skill, service or
rules file is turned off, the trust rule, the limits) are core data in `workspace/src/orch/agents/switches.json`
(`folder_switches`, schema `contracts/agent-adapter.schema.json`), read through `adapters.folder_switches()`;
the sign-in check is the existing `connection_check`. A new tool with such switches needs only data there.

## What off does
| Item | Off |
|---|---|
| orch's and the admin's skills | the name goes on `.orch/skills-off.json` (local-files.md); the core's linking skips it |
| this workspace's and this computer's skills | `.claude/settings.local.json` `skillOverrides: {"<name>": "off"}` |
| this computer's skills while `workspace.personal_skills` is off | the name leaves the workspace's list in the orch home; helper runs get the off setting at their start (`personal_skills` in the adapter), sessions started by hand keep the skill |
| a plugin's skills on this computer (row `skill:plugin:<plugin>@<marketplace>`, one per plugin that brings skills or commands) | while `workspace.personal_skills` is off: the same list, and the run's settings turn the whole plugin off (`enabledPlugins`), with its hooks and agents. While it is on: no switch here (`locked`) |
| the skills of the tool's account (row `skill:account:account-skills`, only while `workspace.personal_skills` is off) | the same list |
| connected services | `.claude/settings.local.json` `permissions.deny: ["mcp__<server>__*"]`; for a service Codex has, also a marked block `[mcp_servers."<name>"] enabled = false` in the folder's `.codex/config.toml` (only when Codex trusts the folder; otherwise `tool_limit` says so) |
| logins (key profiles) | `orch secret profile agents-disable <profile>`: helpers may use it only through its own command, or not at all when it has none. Kept in this workspace's key folder: **per workspace** |
| your rules for every project (`~/.claude/CLAUDE.md`) | `.claude/settings.local.json` `claudeMdExcludes: ["<full path>"]` |
| the main `orch` skill, the workspace's instruction files, orch's blocks | cannot be turned off here (`locked`) |

A key no profile uses (the admin's from the relay, or this workspace's) is a login row with `switch: "key"`, off
(MGMT-137). **On** (a person's click only) makes its profile in one step: named after the key (lower case, other
characters as dashes), the key in the variable of its name in capitals (`orch secret env <profile>`; a key file
as a file path, `orch secret file <profile>`), helper use on, `skills` = the skills whose `requires-logins` name it
(`needed_by` on the row). The row then becomes that profile's row. A key whose name gives no profile name, or
whose profile name is taken, stays `locked`.

`workspace.personal_skills` (ORCH-4715) is a person's setting, kept per machine in the orch home (`copies.json`). No entry:
every personal skill is there, in a shared workspace too; only a person turns the setting off. A skill whose name the
workspace also has stays on: the tools switch by name only. A tool without the `personal_skills` data still sees them.

Off covers the skill folder of this computer, the account's skills and the installed plugins that bring skills or
commands (ORCH-7070). The tool turns only a whole plugin off. A plugin without skills or commands stays, and so does one
the workspace's `.claude/settings.json` turns on. A run never had a plugin's connected services while
`workspace.tool_mcp` is off; with it on, orch hands those of a plugin that is off to the run by themselves, as
`plugin_<plugin>_<server>`, so their tools keep the names they have inside the plugin. A service that needs the plugin's own stored
settings (`${user_config.…}`) does not work that way: turn that plugin on.

## What Codex supports (Codex 0.170, checked 19 Nov 2026)
Services: a per-folder switch in `.codex/config.toml`, honoured only in folders Codex trusts. Skills: none per folder
(`[[skills.config]]` counts only in `~/.codex/config.toml`, for every folder), so a skill of this workspace stays
visible to Codex (`tool_limit`); orch's own and shared skills are links orch removes, so they are off for Codex
too. Rules files: Codex always reads the folder's `AGENTS.md`.

## Sign-in
A service with an orch key profile: whether its login is stored here. Any other service: what Claude reported at the
last `check` (Claude keeps a web sign-in in its own store; orch cannot read them). `check` starts the services'
programs, so it runs only on a click. The sign-in itself happens in Claude (`/mcp`).

The services come from files only (inventory.md, ORCH-1819): besides the workspace's and Claude's own settings, the
servers of enabled Claude plugins (`~/.claude/settings.json` `enabledPlugins` → `~/.claude/plugins/installed_plugins.json`
`installPath` → the plugin's `.mcp.json` or `.claude-plugin/plugin.json` `mcpServers`) and Copilot CLI's
`~/.copilot/mcp-config.json`; these say "Manage in Claude" / "Manage in Copilot CLI" and have no switch. `check` also
keeps the names Claude lists that no file has (its claude.ai connectors) in `signin.json` (`account`, `by`): read-only
`account` rows, shown from the cache only. A failed `check` keeps the last answer.

orch records the settings lines it wrote in `.orch/addons/skills/owned.json` and removes only those; a line written by
hand shows as off and `locked`. One change at a time (`.orch/addons/skills/.lock`). A settings file that is not readable
JSON, or reached through a link anywhere on its way, is refused, never overwritten. The settings file is replaced
only when nobody changed it since orch read it; a recorded line that is gone from the file is forgotten, so a line
written by hand later is never taken for orch's.

## Needs a look
Retired but on; description shorter than 20 characters; a program in `requires` not found; a login in
`requires-logins` not in the key store, or stored but no profile lets helpers use it yet (one click on its login
row); `review-by` passed; a service whose login is not stored; a service Claude
reported as needing a sign-in.

## Delete, Bin and Restore (ORCH-841)
Only skills of this workspace (real folders in `.agents/skills` or `.claude/skills`) and of this computer (the helper
tools' own skill folders, e.g. `~/.claude/skills`) are deleted; orch's and the admin's skills are turned off instead,
and a skill folder that is a link is never deleted (`can_delete` false). Two Bins:
- workspace skills: `.orch/addons/skills/bin/<entry>/` (local-files.md);
- this computer's skills: `<orch home>/skills-bin/<entry>/`, outside every workspace.

An entry (`<YYYYMMDDTHHMMSSZ>-<name>-<6 hex>`) holds `item/` (the folder, links kept as links) and `record.json`
(`orch.skills-bin/1`: kind, where, name, from, at, by, state, note). Delete is copy then remove: state `copying` →
the copy is compared file by file (sha256) → `removing` → the folder is renamed aside (`.orch-delete-<entry>`), only
files the copy holds unchanged are removed (each compared right before), anything else goes back to the old place
(`note` says so) → `in-bin`. Restore: refused when `.orch-restore-<entry>` is in the way → `restoring` → copied
there → the name is claimed with an empty folder (POSIX; mkdir fails when taken) → renamed onto the claim (never over
anything) → `restored` → entry removed. Before every list and change, under the workspace lock and the computer
bin's own lock, orch finishes or undoes a cut-off move: `copying` → the half copy goes; `removing` → the removal is
finished as above; `restoring` → the temporary folder goes when it holds only bin files (else it stays, `note`), or
the restore is finished when the folder in place holds exactly the bin copy. A record whose `from` is not a skill
folder of that place is refused.
Nothing is removed from a Bin by itself in this version. `orch addon remove skills --purge` deletes the add-on's folder
and with it the workspace Bin; this computer's Bin stays.

`bin` rows: `id` (`bin:<where>:<entry>`), `name`, `where`, `from` (`~/` for this computer), `at`, `by`, `state`,
`can_restore`, `why` (plain words when not), `note`.

## New skill
`skill:workspace:<name>`: small letters, digits and single dashes, at most 64, not `orch…`, not a name already listed.
The file: `name`, a description to fill in, `metadata` with `version: "0.1.0"`, `owner`, `status: "draft"` (ORCH-531).
