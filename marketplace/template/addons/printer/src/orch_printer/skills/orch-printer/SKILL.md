---
name: orch-printer
description: Use when a ticket needs to know whether the office printer is ready, what was printed last or why a document did not come out. Reads the printer through the computer's printing system. Not for changing printer settings or cancelling other people's jobs.
metadata:
  owner: "acme"
  status: "active"
---
# orch printer

## When to use
- The person asks whether the printer works or why a document did not print.
- A ticket needs proof that a document was printed.

## Recipes

    orch printer status --json     # each printer: ready, printing or stopped
    orch printer jobs --json       # the last five documents printed

## Rules
- Read only. Never cancel or restart a print job; ask the person with orch ask.
