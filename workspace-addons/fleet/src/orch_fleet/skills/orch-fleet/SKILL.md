---
name: orch-fleet
description: Use when a person wants to set up or rebuild a whole orch installation on a Linux server (relay, publish, customer workspaces) from one fleet file, asks what a fleet file would change, or writes a fleet.yaml. Not for one workspace on a laptop (use orch init) and never for a test on a production server.
metadata:
  owner: "orch"
  status: "active"
---
# orch fleet

A fleet file (`fleet.yaml`) describes one orch installation on one Linux server: the server's roles (relay,
publish, workspaces), the pinned versions with their checksums, where secrets are kept, the relay groups and the
customer workspaces. `orch fleet apply` makes the server match the file; running it again changes only what differs.

## When to use
- A person wants a whole orch installation on a Linux server, or wants to rebuild one.
- Someone asks what a fleet file would add or change on a server.
- You write or check a `fleet.yaml`.

## Recipes

**What would this file change?**

    orch fleet apply fleet.yaml --plan     # what would be added, changed or kept; changes nothing
    orch fleet apply fleet.yaml --plan --json

This version shows the plan only. Setting up the server and the workspaces comes in the next versions.

## Rules

- The file never holds a secret value. A model key is named by its store item (`item: model-key-kunde-a`); the
  value lives in the store. orch's secret scan refuses a file with a value that looks like a key.
- Unknown names are refused with their line, so a typo never passes; own notes start with `x-`.
- A workspace's Linux user, folder and code cannot change once it exists: add a new workspace instead.
- One server per file; one installation per server.
- Never try it out on a production server: use a throwaway server.
