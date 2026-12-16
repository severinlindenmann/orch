---
name: orch-focus
description: Use when a person wants to watch helpers work live, answer their questions as they come, or send one a message while it works. Focus is the live page of every helper session in the dashboard; your part is to keep the ticket current. Not for a list of all tickets (that is the dashboard's ticket list).
metadata:
  owner: "orch"
  status: "active"
---
# orch focus

Focus is the live page of every helper session, in the dashboard: a wall of the sessions, a bar under every page and
a layer that opens one, two or three sessions side by side with their screen, chat and earlier sessions. It starts,
messages and stops helpers only through `orch run start|send|stop`.

## When to use
- The user asks to watch, follow or steer a ticket live.
- You are the helper on a ticket someone may be watching: keep it current so the page is right.

## Recipes

**Open Focus on a ticket** (the user, or you when asked)

    orch focus open <ticket>            # opens that ticket's session in the dashboard; <ticket> = id or key (DM1-12)
    orch focus open <ticket> --no-open  # only print the address

The dashboard starts when it is on but not running. Without the dashboard there is no Focus.

**A start is refused because tmux is missing** (Mac and Linux: a helper's live terminal runs in tmux)

    orch focus setup                    # installs tmux when it can (Homebrew, apt, dnf; never asks a password)

It also runs when Focus is turned on and after every update. When it still says the line that installs tmux, tell
the person that line (on a Mac: `brew install tmux`). Then start again.

**Keep the ticket current** (every helper; the page is built from this, so every helper looks the same)

    orch check start <ticket> <task>
    orch check done <ticket> <task> --note "what shows it"
    orch ask <ticket> "<question>" --option A --option B --recommend A

**What the person can do in Focus**
- A message to a running helper goes in after the current step; to a stopped helper it is saved for the next run.
- Continue an earlier conversation, or start fresh; answer a waiting question in the session's pane.

**The Manager** (one per workspace): an always-on helper session with the full rights of a normal helper. Nothing
ends it by itself.

    orch manager start [--fresh]    # made the first time, then started live; already on: nothing happens
    orch manager status             # on or off, and the terminal command to join it (orch run attach <id>)
    orch manager stop               # its conversation is kept for the next start

**Sessions without a ticket**: New (in the bar and in the Live page's heading) starts "Chat with a helper" (an empty
helper), a plain terminal or the Manager. A chat or a terminal opens another one next to the open ones (empty helper 2,
plain terminal 2 ...); the Manager is one, New goes to it. A pane of an empty helper or a plain terminal has "Link to a
ticket" (the same as `orch session bind`). Only when the person asks:

    orch session new <empty|chat|terminal|manager>   # already open: nothing new starts
    orch session list                                # which ones exist and are open
    orch session stop <kind>                         # stops the current step; the session stays open
    orch session end <kind>                          # ends it; a helper's conversation stays in History, the terminal closes
    orch session bind <ticket> --session empty 2     # that open session works on the ticket from now
    orch session unbind empty 2                      # ends that binding; the session stays open

Inside an empty helper, `orch session bind <ticket>` (no `--session`) binds the helper it runs in, and
`orch ticket new "<title>" --bind` makes the ticket and binds this helper to it ("make a ticket for this").

`orch session close <kind>` is the older name of `orch session end <kind>` and does the same.
On a ticket's helper the same two are `orch run interrupt <ticket>` (stop the current step) and `orch run stop <ticket>` (end the session).

The Manager, empty helper and chat helper start in the permission mode picked in the New menu (remembered per kind,
at most what workspace.permissions allows). Never raise it yourself: only the signed-in person can, on the dashboard.

Focus adds one row to `orch needs`: a live helper waiting for the person's OK on its screen.

## Rules
- Do not open Focus yourself unless the user asks.
- Never answer a question or give an OK for the person who is watching.
