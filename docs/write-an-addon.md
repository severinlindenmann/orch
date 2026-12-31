# Write your own add-on

An add-on gives your helpers a new command, and you a page on the dashboard if you like. The simplest kind is one Python file in your workspace:
nothing to package, nothing to install. This guide makes one that shows a shop's opening hours, in about ten minutes.

You can also ask your helper: "Make an add-on that shows our opening hours". It has a skill for this and follows the same steps.

## 1. Make it from the template

In a folder where you ran `orch init`:

```sh
orch addon new opening-hours --title "Opening hours" --template plain
```

`plain` is the shortest start. The others show more: `status-board` (the default without `--template`), `device-list`,
`meter-page`, `table`, `pick-and-look` and `own-page`. They show sample data until you put in your own.

You get `.orch/own-addons/opening-hours/`:

| File | What it is |
|---|---|
| `orch-addon.toml` | Its name, what it does in one sentence, its page, and what it uses outside its own folder |
| `main.py` | The commands. Python's standard library only |
| `skill/` | Tells helpers when to use it |

## 2. Say what it does

In `orch-addon.toml`, replace the template's words. A person reads them before turning the add-on on:

```toml
description = "Shows the opening hours from hours.txt."

[about]
can = "Look up the current opening hours"
until = "Helpers have to ask you for the opening hours"
```

Say the same in the `description` of `skill/SKILL.md`: when should a helper use it?

## 3. Write the command

In `main.py`, `status()` is what helpers read and `view()` is the page you see. Replace both:

```python
def status() -> dict:
    """Reads hours.txt in the workspace folder: one line per day or group of days."""
    f = ROOT / "hours.txt"
    if not f.exists():
        raise Refused("There is no hours.txt here. Write one line per day, e.g. 'Saturday: 9:00 to 16:00'.")
    return {"hours": [x.strip() for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]}


def view() -> dict:
    return _view([{"type": "list", "title": "Open", "items": [{"title": x} for x in status()["hours"]]}])
```

The template also has a card for Home. Delete `card()` and show the same list there:

```python
COMMANDS = {"status": status, "card": view, "view": view}
```

A page is made of ready blocks: a sentence on top, numbers, a board of things (rows, coloured tiles, bars or dials), levels, a
list, a table, a chart, or a list with the chosen one large beside it. Put them in one or two columns and pick a colour
(mint, blue or violet). You write no HTML, so it looks like the rest of orch. Every block with an example is in the
skill `orch-addon-maker`.

**Your own design.** Want it to look like nothing else, a floor plan or a poster? Start with `--template own-page`: you
get a `page.html` you design yourself, for the whole page or as one piece between the ready blocks. It is shown in a
closed frame: it cannot reach the internet or the rest of orch, and orch asks you before one of its buttons does
something, except buttons marked as harmless (check again). When it does not open, the ready blocks are shown instead.

## 4. Check it and try it

Make an `hours.txt` in your workspace folder, then:

```sh
orch addon check ./.orch/own-addons/opening-hours
orch addon try opening-hours status --json
orch addon try opening-hours view --json
```

`check` lists what is missing, in plain words. `try` runs a command once and turns nothing on.

## 5. Turn it on

```sh
orch addon add opening-hours
```

orch shows what the add-on brings and asks you. Only a person can say yes, never a helper. Then `orch opening-hours status`
works for you and your helpers, and its page is in the dashboard's menu:

<p>
<img src="images/setup/addon-page-1280.png" width="620" alt="The dashboard with the new page Opening hours: Monday to Friday, Saturday and Sunday in a list">
<img src="images/setup/addon-page-390.png" width="190" alt="The same page at phone width">
</p>

Changed a file? The add-on is off until you say yes to the new version. `orch addon remove opening-hours` turns it off.

## Rules that keep it working

- Every command takes `--json`. Refuse with one plain sentence that says what to do next (`raise Refused("...")`).
- Read and change tickets only through `orch` commands with `--json`, never by opening the ticket files.
- Never print a password or key.
- An add-on runs on this computer with your rights. Turn on only what you trust.

## Bigger, or for other people

- **Its own Python packages, a background process or ticket data:** make a package folder. The smallest one is
  [`e2e/fixtures/hello-world`](../e2e/fixtures/hello-world); every key is explained in [addons.md](addons.md#write-your-own-add-on)
  and the [contract](../contracts/addon-manifest.md).
- **Share it:** put the package, with its `uv.lock`, in a git repository. Others add it with `orch addon add <link>`.
- **Into orch itself:** open an issue first with what it does for a person's day. Shipped add-ons live in
  [`workspace-addons/`](../workspace-addons) and follow [`AGENTS.md`](../AGENTS.md).
