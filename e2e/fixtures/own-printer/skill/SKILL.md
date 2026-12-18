---
name: orch-printer
description: Use when a ticket needs to know whether the office printer is ready, how much ink is left or what was printed last. Read only.
metadata:
  owner: "this workspace"
  status: "active"
---
# orch printer

Made in this workspace (`.orch/own-addons/printer/`) from the printing skill.

## Recipes

    orch printer status --json     # model, state, documents waiting
    orch printer levels --json     # ink per colour in percent
    orch printer jobs --json       # the last five documents printed

## Rules
- Read only. Ask the person with orch ask before a big print job when a colour is under 20%.
