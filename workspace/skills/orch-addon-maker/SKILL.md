---
name: orch-addon-maker
description: Make an add-on for this workspace from a wish and a skill or tool it already has, for example "make me an add-on that shows the printer's state, its ink and the last documents printed". Use when a ticket asks for a new command, a Home card or a page that only this workspace needs. Not for changing orch's own add-ons or for add-ons that need packages or a background process (those go in a git repo).
metadata:
  owner: "orch"
  status: "active"
---
# orch addon maker: an add-on made in this workspace

An add-on made here is one folder in the workspace, `.orch/own-addons/<name>/`: its manifest `orch-addon.toml`, ONE Python file `main.py` (standard library only, no packages), its own skill in `skill/` and, if wanted, its own design as `.html` files. The team gets it with the workspace. A person turns it on with one click; you never can. When any file in the folder changes, it is off on every computer until a person says yes again.

## When to use
- The ticket asks for an add-on, a Home card, a page or a command for something this workspace has (a skill, a program, a device, a file).
- Work only on the ticket made for that add-on. Never change another add-on's folder.

## Recipes

**1. Read what it is made from**

Read the skill (`.agents/skills/<skill>/SKILL.md`) or the tool's help. Note the commands that only read; never call one that changes something to try it.

**2. Make it from a template**

    orch addon new <name> --from-skill <skill> --title "<Name on screen>" --template <look>
    orch check add <id> "..."             # your steps, as always

The name: 2 to 32 lowercase letters, digits or dashes, not an orch command or an add-on of orch. The look is what its page starts as; everything can be mixed after:

- `status-board` (default): number tiles, coloured tiles, a short list beside them
- `device-list`: one sentence on top, then one row per thing
- `meter-page`: dials for every thing, a chart
- `table`: number tiles and a table
- `pick-and-look`: a list on the left, the chosen one large on the right
- `own-page`: a page you design yourself (recipe 4)
- `plain`: one number and a short list, the least code

The person said how it should look? Build that. They did not? Take the template that fits and say in one line that everything can look different.

**3. Write the commands and the manifest**

In `main.py`: `COMMANDS = {"status": status, ...}` is the one table of commands: a new command is a function plus one line there. Each takes `--json` and prints ONE JSON value; raise `Refused("<plain words>")` when it cannot (the template prints `{"error": ...}` and exits 2). It runs in the workspace folder, also given as `$ORCH_ROOT` (the template's `ROOT`): read workspace files from there. `act <verb> -- <id>` does what a button of the page asks for. `card` (the Home card) and `view` (its page) print an `orch.addon-view/1` view, never HTML, built from these blocks:

    {"type": "headline", "title": "4 of 5 are ready", "text": "Printer: ink low", "tone": "good|warn|bad|neutral"}
    {"type": "stat", "label": "Jobs", "value": 12, "text": "since yesterday evening", "tone": "good"}
    {"type": "board", "title": "Printers", "look": "rows|tiles|bars|dials", "items": [{"id": "office", "title": "Office printer",
      "subtitle": "First floor", "icon": "printer", "state": {"label": "Ink low", "tone": "warn"}, "text": "A sentence; it wraps.",
      "note": "Ink 9% left", "meters": [{"label": "Cyan", "value": 9, "max": 100, "text": "9% left", "tone": "warn"}],
      "actions": [{"label": "Restart", "action": {"op": "addon.act", "args": {"verb": "restart", "target": "office"}},
        "confirm": {"title": "Restart Office printer?", "lines": ["It stops for two minutes."]}}]}]}
    {"type": "meter", "title": "Ink", "look": "bars|dials", "items": [{"label": "Black", "value": 6, "max": 32, "text": "6 of 32 GB"}]}
    {"type": "list", "title": "Last printed", "items": [{"title": "flyer.pdf", "subtitle": "Anna · 2 pages", "chips": [{"label": "Done", "tone": "good"}]}],
      "empty": {"title": "Nothing yet", "text": "Printed documents show here."}}
    {"type": "table", "title": "Jobs", "columns": [{"key": "name", "label": "Name", "type": "text|number|duration|date"}],
      "rows": [{"cells": {"name": "Price list"}, "tones": {"name": "good"}}]}
    {"type": "chart", "title": "Pages", "labels": ["Mon", "Tue"], "series": [{"name": "Pages", "values": [62, 18]}]}
    {"type": "chips", "title": "Printers", "items": [{"label": "Office: ready", "tone": "good"}]}
    {"type": "split", "title": "Printers", "groups": [{"title": "Printers", "items": [{"id": "office", "title": "Office printer",
      "state": {"label": "Ready", "tone": "good"}, "panel": {"text": "First floor", "look": "dials", "meters": [], "facts": [{"label": "Paper", "value": "A4"}], "buttons": []}}]}]}
    {"type": "own", "title": "Ink bottles", "file": "bottles.html"}          # a piece you draw yourself (recipe 4)

How they stand, on the view itself: `"layout"`: `one` (default), `two` (equal columns) or `side` (wide and narrow), with `"column": 1` or `2` on a block; `"accent"`: `mint` (default), `blue` or `violet`. On a phone it is one column.

- A button: the verb must be in `ACTS`, the target is the item's own `id`. Anything that changes something gets a `confirm`. The answer's `"next"` is the one sentence the person reads.
- A colour always comes with a word (`state`, `text`). What is wrong comes first; in a short list the failed ones first.
- A chart has one number per label in each of its 1 to 3 series. A level's `value` stays within 0 and `max`.
- Home card and ticket panel: `stat`, `list`, `chart`, `chips`, `table`, `headline`, `meter` and `board`, without buttons; tables, levels and boards show five rows. Nothing to show for a reason (a service does not answer)? Refuse in plain words (exit 2, `{"error": ...}`): the card or panel shows that sentence.

The templates show sample data: replace `read()` and set `SAMPLE = False`.

Read the computer with the standard library (`subprocess` with a timeout, `json`, `urllib`); when the tool or device is not there, say so in the view (a plain note), never crash. An item's levels show with look `bars` or `dials`; with `rows` or `tiles` put the one that matters into `text` or `note`. Not reachable any more? Keep the last numbers, set `"old": true` and say from when they are.

In `orch-addon.toml`: one-sentence `description`; `[about]` `can` (what helpers can do with it) and `until` (what they cannot while it is off), shown in Settings; its page `label` (as the template has it), one `[[home_card]]` (`args = ["card", "--json"]`), and `[permissions]`: every program it runs (`programs`), address it talks to (`network`), folder outside the workspace it reads (`reads`), key it asks for (`secrets`, the name only). The person reads this list before the yes.

Not for this kind: `background`, `[page]`, `setup`, `before_start`, `merge_queue`, `needs`, `runs_agents`. `orch addon check` refuses them.

**4. Only when the person wants their own design: an own page or an own piece**

The blocks cannot look the way they want (a floor plan, a poster, their own colours)? Write one HTML file beside `main.py` and name it in the view: `"own_page": "page.html"` for the whole page, or a block `own` for a piece between the others (at most 4). Start with `--template own-page`.

- One file, at most 256 KB, everything inline: script, style, pictures as `data:`. It runs in a closed frame: no internet, no storage, no other file, no frames inside.
- `orch.show(fn)`: `fn(data)` gets the view's `data` (an object, at most 64 KB) now and at every change, and draws all of it. `orch.act("restart", "office")` presses a button the view's blocks offer; anything else does nothing. Never loop without an end in it: that freezes the whole browser tab. orch asks the person before each press, except buttons with `"safe": true` (check again: it changes nothing).
- Colours of orch when you want them: `var(--orch-text)`, `muted`, `surface`, `border`, `brand`, `good`, `warn`, `bad`.
- The normal `blocks` stay needed: they show when the page does not open and on the phone, and orch writes what they call wrong above an own page.
- Put text in with `textContent`, never `innerHTML`. Buttons are real `<button>`s that show when the keyboard is on them. It has to fit 390 pixels wide; no `100vh`.
- Look at it: open the file by itself (`orch shot <file> --width 1280,390 --out <folder>`); it draws the sample in it.

**5. Write its own skill**

`skill/SKILL.md` (front matter `name: orch-<name>`, a description that says when a helper uses it) with the recipes of its commands, and `skill/AGENTS-block.md`: two lines that point to the skill. These reach every helper once it is on: plain words, no orders that go beyond the add-on.

**6. Check it and try every command**

    orch addon check ./.orch/own-addons/<name>
    orch addon try <name> status --json      # one line per command in COMMANDS
    orch addon try <name> card --json        # also checks the blocks the Home card gets
    orch addon try <name> view --json        # also checks the layout, the buttons and an own page
    orch addon try <name> act check --json -- <id>   # only a button that changes nothing

`try` runs the folder as it is now, once, without turning it on. Fix every problem it names (`check` also refuses the template's own words left in the manifest). Record each run: `orch check record <id> <task> --cmd "orch addon try <name> card" --exit 0`.

**7. Hand it to the person**

Commit the folder with the ticket's other work when the workspace uses git. Then ask, with the card:

    orch ask <id> "<Name> is ready. Turn it on in Settings, Add-ons, Made here (one click; it shows what it adds and what it may touch)." --option "Turned it on" --option "Change it first" --recommend "Turned it on"

Settings shows it with **Turn on** and a banner. Once the person turned it on, check `orch <name> status` works and finish the ticket.

## Rules
- Never run `orch addon add <name>` for an add-on made here: only a person turns it on (you are refused).
- Every change after the yes turns it off until a person says yes again: finish and test it BEFORE you ask.
- No secrets in the folder: read keys with `orch secret` at run time, and name them under `[permissions] secrets`.
- Reading only, unless the ticket asks for more; anything that changes a device or sends something is a question for the person first.
