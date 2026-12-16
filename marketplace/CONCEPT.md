# Marketplace: concept (draft for the owner, ORCH-3575, 16 Dec 2026)

Three goals from the owner:

- **A**: every add-on we have is in the marketplace.
- **B**: anyone can keep add-ons in their own git repo (GitHub or a company git server) and bring them into a
  workspace with one click on the dashboard or one command.
- **C**: a workspace can make its own add-on on the spot, from a small template plus a skill. Example: "we have a
  printer skill, make me an add-on that shows the last documents printed, the printer's state and its ink levels".

This builds on the add-on contract we already have (`contracts/addon-manifest.md`, `orch.addon/1`). That contract
already covers a lot: commands (`orch <name> ...`), a skill and AGENTS block, a dashboard page drawn from blocks, ticket
fields and rows, link types, buttons (acts), a background process, its own local page, and a hash-bound consent for a
local folder. The contract still has none of these:

1. a list of add-ons that a repo offers (a marketplace index),
2. installing from a git link,
3. a place on Home (widgets), a panel on the ticket page, and changes to the ticket flow,
4. permissions that the person sees before an outside add-on is turned on,
5. a light add-on kind for a workspace's own add-ons (C).

## 1. Sorting our add-ons (goal A)

Everything appears in the Marketplace. There are two tiers:

- **Built in**: ships inside orch and updates with it. It can be turned off but not removed. These are the
  add-ons the helper loop or the safety of the computer and budget depends on.
- **From orch**: official, kept in this repo, installed on the first click, checked by orch (the hash matches the
  official index).

| Add-on | Tab | Tier | Why |
|---|---|---|---|
| dashboard | (host) | Built in | Draws every page and every add-on view. Nothing visual works without it |
| focus | Live | Built in | Watching and answering helpers is the main loop of orch |
| automation | Automation | Built in | Waking and repeating tickets is part of the ticket flow (`orch wait`, schedules) |
| lessons | Lessons | Built in | Small; part of how helpers work in a workspace (harness memory) |
| monitor | Monitor | Built in | Keeps the computer safe; refuses helper starts when the computer is full |
| usage | Usage | Built in | Every helper start asks it which account to use (before_start); keeps the budget safe |
| skills | Skills | Built in | Shows what helpers get and turns it off; the place for trust |
| relay, publish | (settings) | Built in, off | Already inside the orch package; invisible until turned on (R1.1) |
| factory | Factory | From orch | Big runs from an idea. Not every workspace needs it |
| pull-requests | Pull requests | From orch | Only for teams that use GitHub pull requests |
| personal | Personal | From orch | Private sources (notes, mail, calendar). Sensitive, so only on request |
| browse | Browser | From orch | Downloads a browser program; only needed for web reading |
| sync | Backup | From orch, suggested at setup | Needs a place to copy to; many teams already have git |
| services | Services | From orch | Background jobs, for people who run their own programs |
| insights | Insights | From orch | Read-only counts; nice to have |
| files | Files | From orch, Preview | Not finished yet |
| context | Context | From orch, Preview | Not finished yet |

The code does not move for this. `marketplace/orch-marketplace.toml` lists every add-on with its tier and its folder
(`workspace-addons/<name>` or `workspace/src/orch/builtin/<name>`). A later ticket can move the folders under
`marketplace/addons/` once the index exists.

## 2. One format for a repo of add-ons (goal B)

A repo is a **source**. It is one of these two:

- **one add-on**: `pyproject.toml` plus `orch-addon.toml` at the top of the repo, or
- **several add-ons**: `orch-marketplace.toml` at the top, listing folders. This is the same file orch's own
  `marketplace/` folder uses.

```toml
schema = "orch.marketplace/1"
id = "acme"                       # short name of the source, shown as "From acme"
title = "Acme office add-ons"
[[addon]]
name = "printer"
path = "addons/printer"
category = "computer"             # the groups Settings already uses: helper, tickets, share, safe, computer
```

The template lives in `marketplace/template/`: a source repo with one example add-on that works today.

## 3. Install and update (goal B)

One command: `orch addon add <git link>[#<name>][@<tag or commit>]`. In the dashboard: Marketplace, then
**Add from a link**, paste the link, then **Add**.

1. orch runs `git clone --depth 1` with the person's own git. Private and internal repos therefore work with the
   person's ssh key or git login, and orch never holds a password. The commit is pinned.
2. orch reads `orch-marketplace.toml` and `orch-addon.toml` **without running any add-on code** (the rule we already
   have). It then runs `orch addon check` (also already there).
3. **The card**: name, where it comes from ("From github.com/acme/orch-addons, not checked by orch"), the commit, and
   what it will do in plain words: new commands, a page, a Home card, a ticket panel, ticket flow changes, the
   internet addresses it talks to, keys it wants, and programs it runs. The person presses **Add** or
   **Let a helper read it first** (a short review run on the API credit compares the code with what it says it does).
4. orch installs the add-on in **its own Python environment** (`~/.orch-tool/addons/<name>/<commit>/`). An outside
   add-on can therefore never break orch's packages or another add-on. Our own add-ons stay in orch's environment.
5. orch turns it on in this workspace. That writes the consent record (machine, workspace, source, commit and hash,
   as for local folders today). `.orch/addons.json` gets `source = {git, ref, commit}`. A teammate who clones the
   workspace sees "Printer is listed for this workspace, from acme" with one **Add** button. Every computer gives its
   own yes.

**Sources list**: `orch addon source add <git link>` (or in the dashboard, Marketplace, then **Add a source**). The
add-ons of that repo then show in the Marketplace next to orch's own. They are kept in `.orch/config.toml`
`[marketplace] sources`. An admin can limit sources through the relay admin rules ("only orch", or a list of
allowed sources). A limit from the admin shows as locked.

**Updates**: orch looks for new commits with `git ls-remote` when `orch update` runs and once a day, and runs no
code while it looks. "Update available" shows what changed in plain words, and **new permissions are marked**.
Nothing ever updates by itself: the person clicks **Update**. The previous commit's environment stays, so
**Go back** is one click. A changed byte on disk makes the add-on inactive until it is added again (as today).

**Remove**: as today (`orch addon remove`, `leave` for what it put outside the workspace).

## 4. What an add-on can add (contract additions, `orch_api` stays 1, new keys are additive)

What exists stays: commands, skill, page, ticket fields, ticket rows, link types, buttons, background, own page,
before-start, needs. Six additions:

- `[[home_card]]`: a card on Home. `title`, `args` (the command after `orch <name>`, returns blocks from
  `addon-view.schema.json`, limited to stat, list, chart and chips), `size = "small" | "wide"`, `refresh` (≥ 30 s).
  The person can hide a card or move it.
- `[[ticket_panel]]`: a panel on the ticket page. `title`, `args` with a `{ticket}` slot (returns the same blocks),
  `when` (`ext` = only on tickets with `ext.<name>`; or a list of kinds or labels). The panel shows its add-on's name
  in small text.
- `[[ticket_action]]`: a button on the ticket page that runs one of the add-on's acts (`[acts.<verb>]`, existing).
- `[flow]`: **changes to the ticket flow**, declarative only. The core statuses (Backlog, Ready, Working, Waiting,
  Review, Done) stay, because helpers, the Reviewer, the phone and sync depend on them. An add-on adds things
  around them:
  - `[[flow.step]]`: named steps inside a status, for example "Printing" and "Posted" inside Working. They show as
    columns or chips on the board and are stored in `ext.<name>.step`.
  - `[[flow.check]]`: a check `before = "review" | "done"` that returns `{"ok": false, "why": "..."}`, and the
    move is refused with those words. A person sees **Move anyway**. If the check does not answer within 5 s, the
    move goes ahead with a note, so a broken add-on never locks tickets.
  - `[[flow.on]]`: run a command after an event (`created`, `status:<s>`, `question:answered`). It runs in the
    background and cannot stop the change.
  - `[[flow.new_ticket]]`: starting tasks for new tickets of a kind (`kind = "bug"`,
    `tasks = ["Reproduce", "Fix", "Test"]`).
- `[[command]]`: `name`, `summary`. Each subcommand for `orch --help` and the Marketplace card.
- `[permissions]`: what it does outside its own folder. Shown on the card, and new ones are marked on update:
  `network = ["printer.local"]`, `reads = ["~/Library/Printers"]`, `programs = ["lpstat"]`,
  `secrets` (the names of keys it reads from the key store, never their values). orch can derive the rest from keys that exist already (background, page,
  runs_agents, flow, home_card).

Plus `min_orch = "0.30"`. An older orch refuses with "needs a newer orch".

**Visual rule**: the dashboard draws everything an add-on adds with the design system, from blocks. An add-on
**never** brings HTML or JavaScript into the dashboard page, because that page holds the person's login. An add-on
that needs a free page uses `[page]` (its own local server, a separate address). That page opens on its own and
never sees the dashboard login.

## 5. Trust and safety (honest version)

An add-on is a program that runs as you. orch is not a sandbox, and the card says so for outside add-ons. What orch
does:

- It reads before it runs: discovery and the card never run add-on code.
- It pins and hashes: one commit, one content hash, one yes per computer. A change makes the add-on inactive until
  someone gives a new yes.
- It labels the source: "From orch" (hash in the official index), "Made in this workspace", "From <source>
  (not checked by orch)".
- Its environment is separate: an outside add-on has its own Python environment, and it gets only the keys named in
  `permissions.secrets` through `orch secret env` (orch refuses others for that add-on).
- The page stays safe: blocks only. The own page is a separate address.
- Tickets: an add-on writes only `ext.<name>` and its own history lines through the CLI (existing rule).
- Admin: allowed sources and "outside add-ons off" through the relay admin rules.
- **Let a helper read it first**: an optional review of the code against its stated permissions before the yes.

## 6. A workspace's own add-ons (goal C)

- **Where**: `.orch/own-addons/<name>/`, in the workspace's git, so the team has it. It turns on per computer with
  one yes (hash-bound, as local folders today).
- **Light kind**: `run = "main.py"`, one Python file and the manifest. Standard library only, no packaging, run by
  orch's own Python. This is enough for "call `lpstat` and show the result". It can still use every key above (Home
  card, ticket panel, page, flow).
- **`orch addon new <name> [--from-skill <skill>]`**: writes the light template.
- **Skill `orch-addon-maker`** (core): tells a helper how to turn a wish plus an existing skill or tool into an add-on:
  1. read the skill or tool,
  2. write the commands (`status`, `card`, `view`) and the manifest,
  3. write the add-on's own skill so helpers can use it ("talk to the JetKVM"),
  4. run `orch addon check`,
  5. try every command,
  6. put a card on the ticket that turns it on with one click.
- **Dashboard**: Marketplace, then **Make your own**. A text box asks "What should it do?" and makes a ticket with
  the maker skill. When the helper is done, a card shows the result with a **Turn on** button.
- **Examples**:
  - Printer: `orch printer status | jobs | levels` (`lpstat`, `ipptool`), a Home card with state, ink and the last
    five jobs, and a skill.
  - JetKVM: `orch jetkvm status | screenshot | power`, the key from the secret store, `network = ["jetkvm.local"]`,
    and a skill that lets helpers manage the device.
- **Later**: "Move to a repo" turns an own add-on into a source repo.

## 7. Build order (sub-tickets; section 9 trims v1)

1. **A: our add-ons in the Marketplace**. The index file with tiers, the picked Marketplace page (it replaces the
   add-on list in Settings), and the "Built in" and "From orch" labels in `orch addon list`. Small.
2. **B: install from any repo**. `orch addon add <git link>`, `orch addon source`, an own environment per add-on,
   pin and hash, the permissions card, update and go back, the admin source limit, and the new contract keys (Home
   card, ticket panel, ticket action, flow, command, permissions). It is big, so it ships as two pull requests:
   install first, the new places second.
3. **C: a workspace's own add-ons**. The light kind, `orch addon new`, the `orch-addon-maker` skill, Make your own in
   the dashboard, and the printer example as the test.

## 8. End-to-end tests (owner 16 Dec, part of every sub-ticket's Done-when)

Every sub-ticket ends with e2e journeys, dashboard and CLI, with screenshots at 1280 and 390. The scripts live in
the repo under `e2e/` (start from the round-12 scripts) and run in CI where they can. Each sub-ticket also gets a
Windows run on the test VM and a run on a fresh install.

- **A**: browse the Marketplace, then add and remove each of our add-ons. Each one works after it is added
  (its self-check passes, its page opens, and its command answers).
- **B**: make a fresh outside test repo with one add-on (built from `marketplace/template`). Add it to a fresh
  workspace by one click and by one CLI command, update it (the new permission is marked), go back, and remove
  it. A broken manifest is refused, and so is an unsafe one (a path that leaves its folder, a reserved name,
  HTML in a view).
- **C**: ask a helper to make a workspace add-on from the template (a fake printer: last documents, state,
  ink), then see its page, Home card and CLI work and turn on with one click.

## 9. Outside challenge and what changed (Claude API credit, Opus 5.5; the OpenAI credit was empty)

Taken in:

1. **Dependencies**: an outside add-on must ship a lock file with hashes (`uv.lock`). orch installs with
   `--require-hashes` and binary packages only, and the card lists every package it pulls. An update shows the
   change in packages too. Without a lock file it is refused. This blocks dependency confusion and silent changes.
2. **Skill text is part of the card**: an add-on's skill and AGENTS text reach every helper. The card shows it as
   "Adds instructions for every helper", and an update shows the changed text. Links (symlinks) in an add-on folder
   are refused, and the skill has a size limit.
3. **Source label by address**: "From github.com/acme/orch-addons", never the repo's own `id` (any repo could call
   itself "orch"). `orch` is reserved.
4. **Workspace add-ons changed by someone else**: the new-yes card shows what changed in the code, who changed it
   and in which commit. A changed source link or commit in `addons.json` is a fresh add with the full card. Helpers
   write `.orch/own-addons/` only on a ticket made for that add-on.
5. **Permissions are declared, not enforced**: the card says "the author says it uses". orch starts every outside
   add-on with a cleaned environment (no API keys, tokens or dashboard login), and adds only the keys it names.
6. **Own pages**: a different port on 127.0.0.1 still gets the same cookies. An add-on page gets its own host name
   (`<name>.addons.localhost`), and every dashboard write checks `Origin`. There is an e2e test that the add-on
   server never sees the login.
7. **Ticket flow v1 is advisory**: a flow check warns but never refuses, and reactions run only on the computer
   that made the change (with an event id, so nothing runs twice). Refusing checks come later and only for a
   person's own moves.
8. **Smaller first version**: v1 = index and tiers, add from a link (one add-on, locked), Home card and ticket
   panel, declared permissions, light kind with `orch addon new` and the maker skill. Later = flow, sources list
   and admin limits, helper read-through, the Make-your-own box in the dashboard, repos with several add-ons, and
   automatic update checks (`orch addon outdated` by hand first).
9. **Sorting**: one rule, built in = needed by the helper loop or by safety. The dashboard is the host, not a
   switchable add-on. Monitor and usage can be locked on by an admin. "From orch" means "shipped with this orch
   version", with no claim about a remote index. Our marketplace add-ons that pull packages get their own
   environment too.

Dismissed: dropping "Let a helper read it first" entirely. It moves to Later, with no tools, shown as unverified
notes, and never as a pass mark.
