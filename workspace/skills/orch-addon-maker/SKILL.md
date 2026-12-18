---
name: orch-addon-maker
description: Make an add-on for this workspace from a wish and a skill or tool it already has, for example "make me an add-on that shows the printer's state, its ink and the last documents printed". Use when a ticket asks for a new command, a Home card or a page that only this workspace needs. Not for changing orch's own add-ons or for add-ons that need packages or a background process (those go in a git repo).
metadata:
  owner: "orch"
  status: "active"
---
# orch addon maker: an add-on made in this workspace

An add-on made here is one folder in the workspace, `.orch/own-addons/<name>/`: its manifest `orch-addon.toml`, ONE Python file `main.py` (standard library only, no packages) and its own skill in `skill/`. The team gets it with the workspace. A person turns it on with one click; you never can. When any file in the folder changes, it is off on every computer until a person says yes again.

## When to use
- The ticket asks for an add-on, a Home card, a page or a command for something this workspace has (a skill, a program, a device, a file).
- Work only on the ticket made for that add-on. Never change another add-on's folder.

## Recipes

**1. Read what it is made from**

Read the skill (`.agents/skills/<skill>/SKILL.md`) or the tool's help. Note the commands that only read; never call one that changes something to try it.

**2. Make it from the template**

    orch addon new <name> --from-skill <skill> --title "<Name on screen>"
    orch check add <id> "..."             # your steps, as always

The name: 2 to 32 lowercase letters, digits or dashes, not an orch command or an add-on of orch.

**3. Write the commands and the manifest**

In `main.py`: `COMMANDS = {"status": status, ...}` is the one table of commands: a new command is a function plus one line there. Each takes `--json` and prints ONE JSON value; raise `Refused("<plain words>")` when it cannot (the template prints `{"error": ...}` and exits 2). It runs in the workspace folder, also given as `$ORCH_ROOT` (the template's `ROOT`): read workspace files from there. `card` (the Home card) and `view` (its page) print an `orch.addon-view/1` view, never HTML, with these blocks only:

    {"type": "stat", "label": "Ink low", "value": "Cyan" or 3, "tone": "good|warn|bad|neutral"}
    {"type": "list", "title": "Last printed", "items": [{"title": "flyer.pdf", "subtitle": "Anna · 2 pages", "meta": ["14:02"]}],
     "empty": {"title": "Nothing yet", "text": "Printed documents show here."}}
    {"type": "chart", "title": "Ink left (%)", "labels": ["Black", "Cyan"], "series": [{"name": "Ink", "values": [62, 18]}]}
    {"type": "chips", "title": "Printers", "items": [{"label": "Office: ready", "tone": "good"}]}

A chart has one number per label in each of its 1 to 3 series. Read the computer with the standard library (`subprocess` with a timeout, `json`, `urllib`); when the tool or device is not there, say so in the view (a plain note), never crash.

In `orch-addon.toml`: one-sentence `description`; `[about]` `can` (what helpers can do with it) and `until` (what they cannot while it is off), shown in Settings; its page `label` (as the template has it), one `[[home_card]]` (`args = ["card", "--json"]`), and `[permissions]`: every program it runs (`programs`), address it talks to (`network`), folder outside the workspace it reads (`reads`), key it asks for (`secrets`, the name only). The person reads this list before the yes.

Not for this kind: `background`, `[page]`, `setup`, `before_start`, `merge_queue`, `needs`, `runs_agents`. `orch addon check` refuses them.

**4. Write its own skill**

`skill/SKILL.md` (front matter `name: orch-<name>`, a description that says when a helper uses it) with the recipes of its commands, and `skill/AGENTS-block.md`: two lines that point to the skill. These reach every helper once it is on: plain words, no orders that go beyond the add-on.

**5. Check it and try every command**

    orch addon check ./.orch/own-addons/<name>
    orch addon try <name> status --json      # one line per command in COMMANDS
    orch addon try <name> card --json        # also checks the blocks the Home card gets
    orch addon try <name> view --json

`try` runs the folder as it is now, once, without turning it on. Fix every problem it names (`check` also refuses the template's own words left in the manifest). Record each run: `orch check record <id> <task> --cmd "orch addon try <name> card" --exit 0`.

**6. Hand it to the person**

Commit the folder with the ticket's other work when the workspace uses git. Then ask, with the card:

    orch ask <id> "<Name> is ready. Turn it on in Settings, Add-ons, Made here (one click; it shows what it adds and what it may touch)." --option "Turned it on" --option "Change it first" --recommend "Turned it on"

Settings shows it with **Turn on** and a banner. Once the person turned it on, check `orch <name> status` works and finish the ticket.

## Rules
- Never run `orch addon add <name>` for an add-on made here: only a person turns it on (you are refused).
- Every change after the yes turns it off until a person says yes again: finish and test it BEFORE you ask.
- No secrets in the folder: read keys with `orch secret` at run time, and name them under `[permissions] secrets`.
- Reading only, unless the ticket asks for more; anything that changes a device or sends something is a question for the person first.
