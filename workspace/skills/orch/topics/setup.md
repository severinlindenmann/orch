# The workspace itself: profile, logins, MCP servers, skills, screenshots, reports to orch

**orch itself got in your way, or lacks something** (report it, then go on with your work)

    orch report problem "<what happened>" --expected "<what you expected>" [--file <picture or log>] [--ticket <id>]
    orch report feature "<what you want>" --why "<why it would help>" [--file <picture>]

Report a problem when an orch command fails, refuses something it should allow, loses or mixes up work, or a page
shows something wrong; report a feature wish when you or the person keep missing something in orch. One report per
thing, in plain words, never a secret, and never a picture that shows one. It is saved here and, when this workspace
is set up to share reports, sent on by itself (a picture stays here until a person has looked at it). It is not your ticket's work: do not stop to wait for it, and do not report the person's own project bugs.

**The logins and tools this workspace depends on** (checked in the background; a warning names its own fix)

    orch checks list                                   # each check: works or not, last and next run, approved or not
    orch checks templates                              # built-in checks a workspace can add
    orch checks add databricks --profile <name>        # one check per profile, from a template
    orch checks init                                   # the folder .orch/checks with a documented template
    orch checks run [<name>]                           # check now
    orch checks remove <name>
    orch checks show <name>                            # the check file, its script and hash, and the approve line
    orch checks approve <name> --hash <h>              # the PERSON only, in their own terminal

Only what the workspace added is checked, plus the login of the helper it uses: a tool that is merely set up on
this computer is not checked. Add a tool only when the person said the helpers use it here.

Your own check (any command or a small script, for example an API call with a key) goes in
`.orch/checks/<name>.json`, written from `_template.json`. A new or changed check file runs only after the person
approved it; you cannot approve it. Tell them to look at the file (`orch checks show <name>`) and run the approve
command that `orch checks list` prints (it carries the file's short hash; a file changed after they looked is refused).

Updates of these tools: `orch tools list` (installed and newest version) and `orch tools notes <name>`. Only the
person updates a tool (Settings > About & updates); a check file may add an `update` block for its tool.

**Fill in the workspace profile** (the starter task of a new workspace does this; else once, when nobody has)

    orch config get workspace.name                # also workspace.description, workspace.tags
    orch config set workspace.name "<2 to 4 words>"
    orch config set workspace.description "<one line: what this workspace is for>"
    orch config set workspace.tags "<tag>,<tag>"  # 2 to 4 lowercase words
    orch look show                        # who chose the icon, if anyone
    orch look list                        # 100 icons, 12 colours
    orch look set --icon <id> --color <token>     # fit the folder name and what the work is about

Base it on what is in the folder (never `.orch/secrets/`). Choose icons and colours from the list, never invent an id. If a person already chose a field, orch refuses it: leave it. All of it is optional: if one is refused or fails, skip it; it is never a blocker for the work.

**Screenshot a page or file** (never start a browser yourself: it can pop a keychain password window on the person's screen)

    orch shot <address or html file> --width 1280,1920,390 --out <folder>    # one picture per width, prints the paths
    orch shot <address or html file> --page home,tickets --out <folder>     # several pages (after #) in one run
    orch shot <address> --page "review?card=<card id>" --out <folder>       # one Review card alone (the id from orch review list --json)
    orch shot <html file> --width 552 --height <page height> --scale 3.125   # print page: larger picture, same layout

When the project's checks already take pictures of the pages a pull request changes, take none yourself: `orch ask <id> "<question>" --draft "<title>" --ci-shots <pull request address> --then "<what next>"`
puts them on the card, every page at each width.

**MCP servers of this workspace** (added once, every helper tool gets them)

    orch mcp list                                   # every server helpers get here, and the ones waiting for a person's OK
    orch mcp add <name> -- <program> [args]         # a server that runs on this computer; --url https://... for one elsewhere
    orch mcp add <name> --url https://... --block <tool>,<tool>   # helpers do not get these tools (exact names); --block-none clears
    orch mcp add <name> --url https://... --scope <scope>,<scope>   # its sign-in asks only for these permissions (read-only); --scope-default clears
    orch mcp import                                 # the servers set up inside Claude, Codex or Copilot; the person moves one in: orch mcp import <name>
    orch mcp remove <name>
    orch mcp log --ticket <id>                      # which helper used which tool, and what was refused (never the contents)

Names use a-z, 0-9, dash and underscore; a name the admin already shares cannot be added here. A server a helper adds
waits for a person's OK before helpers get it: ask the person with `orch ask`. Keys never go in the command. A server
that needs a sign-in: the person presses Sign in on the Skills page, or runs `orch mcp signin <name>` (helpers are refused;
ask with `orch ask`). orch keeps it outside the folder, uses it for every helper and renews it while you work. When a sign-in
runs out, your call waits up to 5 minutes while the person sees a Sign in again button. When it answers that nobody
signed in yet, do not ask for it: go on without that server, or call the tool again later. You get each server at a local address of orch's own:
never look for its sign-in or call the service around it.

**Skills of this workspace** (writing or changing a skill)

    orch skill list --json                # every skill here with its parsed header, where it came from, or why it cannot be read
    orch skill show <name> --json         # one skill: header and what the check says
    orch skill check [<name>...]          # exit 2 when a header is broken; --path <folder> checks a skill folder anywhere
    orch skill credits --json             # the API credits skills and add-ons declare, and wrong declarations
    orch skill review-due                 # a ticket for each skill whose review-by date has passed (no AI; runs by itself every hour)

A skill header keeps the six standard fields (name, description, license, compatibility, allowed-tools, metadata).
Everything else goes under `metadata`, one level deep, each value text in quotes; a list is one line with commas:
`requires: "gh, git"`. orch knows `status` (draft, active, deprecated, retired), `platforms` (macos, windows, linux),
`owner`, `requires`, `replaced-by`, `review-by` (a date like "2027-03-01": when it passes, the owner gets a ticket to
look at the skill again) and `requires-skills` (skills it needs; the check warns when one is not here); a workspace
may add its own keys. Run `orch skill check` after you change a skill.
A skill that spends on an API adds `api-credits: "api-credits.toml"` under metadata: that file next to SKILL.md has one
`[[credit]]` table per credit with `name`, `label`, `provider`, `key` (where the key lives, `pass:<vault>/<item>` or
`orch:<name>`, never the key itself), `unit` (`$`, `tokens` or `calls`), `spend` (`report` or `log:<file>`) and an
optional `balance` command. The skill check refuses a wrong one. Usage counts `$` only for now: a credit in
`tokens` or `calls` passes the check but is not listed yet.
