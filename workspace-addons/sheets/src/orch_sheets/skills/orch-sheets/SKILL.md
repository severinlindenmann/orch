---
name: orch-sheets
description: Use when a ticket needs an Excel sheet (a budget, a list, a plan with numbers) that the person and the helpers both work on, or when the person asks for the Sheets page. Not for sharing a sheet by link outside this workspace (that comes later) and not for files that are not .xlsx.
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
- Open the page: `orch sheets open` (or the Sheets tab in the dashboard).
- Put a sheet on its ticket, so the ticket shows an Open sheet button: `orch sheets link <ticket> <sheet>`.
- See whether the page runs: `orch sheets status --json`.

## Rules
- Keep sheets in the `sheets/` folder with a plain name (`travel-budget.xlsx`).
- The commands that read and write cells for helpers are being built; until then, ask the person before you change
  a sheet the page shows.
