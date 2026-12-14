---
name: orch-sheets
description: Use when a ticket needs an Excel sheet (a budget, a list, a plan with numbers) that the person and the helpers both work on, or when the person asks for the Sheets page. Also for sharing a sheet by private link when the person asks. Not for files that are not .xlsx.
metadata:
  owner: "orch"
  status: "active"
---
# orch sheets (Preview)

Sheets are the `.xlsx` files in the workspace's `sheets/` folder. The Sheets page in the dashboard lists them with
the recent changes, opens one sheet and lets the person type into its cells; every change is kept with who made it.

## When to use
- A ticket needs a sheet the person also looks at or changes (a budget, a list, a plan with numbers).
- The person asks where a sheet is or wants the Sheets page.

## Recipes
Every command takes `--json` (exit 0 ok, 2 refused with `{"error", "code"}`). Cells are `B3`, ranges `A1:I9`, a tab
`Plan!B3` or `--tab Plan`.
- See the sheets: `orch sheets list --json`.
- Make one: `orch sheets new travel-budget --ticket <ticket> --json` (an existing workspace file: `--from <file>`).
- Read: `orch sheets range travel-budget A1:I9 --json` (`--formulas`, `--shown` for what the cells show),
  one cell: `orch sheets get travel-budget I7 --json`.
- Write: `orch sheets set travel-budget B2 4`, several: `--values '[4, "COP", 4700]'`, a formula:
  `--formula "=SUM(E2:H2)"`. Pass `--if-revision <n>` with the revision you read, so you never write over a newer
  change. One command = one new revision.
- Who changed what: `orch sheets history travel-budget --json`.
- Open the page: `orch sheets open` (or the Sheets tab in the dashboard).
- Put a sheet on its ticket, so the ticket shows an Open sheet button: `orch sheets link <ticket> <sheet>`.
- See whether the page runs: `orch sheets status --json`.

## Charts
orch draws the charts itself (kept next to the sheet, never inside the .xlsx): bars by category or a line over time.
- Add one (bars by category; a line over time with a budget line: `--kind line --cumulative --line-at I8`):

      orch sheets chart travel-budget --kind bar --title "Cost by city" --labels A2:A6 --values I2:I6 --unit CHF --json
- See the charts of a sheet: `orch sheets chart travel-budget --json`.
- The picture for the ticket: `orch sheets chart travel-budget cost-by-city --png cost.png` (shows the revision and
  the time, so it is evidence of that state), then attach it with `orch check done ... --file cost.png`.
- Remove one: `orch sheets chart travel-budget cost-by-city --remove`.

## Shared by link
Only when the person asks to share (it makes the sheet visible outside this workspace; needs a connected publish
server):
- Share: `orch sheets share travel-budget --json` prints the link for the person to send (they can change cells and
  type their name once); `--view-only` for a link that can only look, `--days <n>` for how long it works
  (1-90, default 7), `--private-network` for a link that opens only on the private network.
- From then on the shared copy counts: read and write it with `--remote`
  (`orch sheets range travel-budget A1:I9 --remote --json`, `orch sheets set ... --remote`). A local `set` is
  refused with code `shared`.
- Bring the partner's changes here: `orch sheets pull travel-budget` (first `--preview` says what it brings in: "3 changes from Anna, 1 formula").
- New links (every old one stops): `orch sheets share travel-budget --reset`. Stop sharing (brings the shared copy
  back first): `orch sheets unshare travel-budget`.
- Never put the link itself on a ticket or in a note: it holds the key. The ticket gets the address without it.

## Rules
- Keep sheets in the `sheets/` folder with a plain name (`travel-budget.xlsx`).
- orch refuses to write a file with charts, pictures, comments, dropdown lists, tables, pivot tables or macros (it
  would lose them); say so to the person, do not work around it. Reading still works.
- An edit made in Excel is kept as its own revision; orch backs the file up before its first write and after an
  outside edit (`.orch/addons/sheets/backups/`).
- A refusal with code `conflict`: read the sheet again, then write.
