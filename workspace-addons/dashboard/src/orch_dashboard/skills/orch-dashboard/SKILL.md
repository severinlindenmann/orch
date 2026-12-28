---
name: orch-dashboard
description: "{{description}}"
metadata:
  owner: "orch"
  status: "active"
---
# orch dashboard

The dashboard shows your work on one page: tickets (active, waiting, open, done) with steps, evidence and questions, and
one tab for every add-on that is turned on and has a page. It follows changes by itself.

- "Needs you" is the inbox. A person answers there or with `orch answer <ticket> <q> <answer>`; the answer shows as
  "Answered - <name> - dashboard".
- Every button is one `orch` command with `--by human:<user>`, never through a shell: answer, create a ticket, edit
  owner/due/note, log, start or stop a run (fresh, take over), start background work, choose the default agent, add
  an agent, turn add-ons on or off. These are the person's own clicks; you never click for them.
- An add-on's page shows what its view says. Its switches and buttons send one fixed verb
  (`orch <add-on> act <verb> -- <ticket>`).
- The ticket page has one agent line (Start, Continue, Start fresh, Stop, Start anyway, Try again). A ticket keeps its
  agent session.
- Evidence is marked "You" (the person checked it) or "Helper says"; a missing file reads "on another computer".

## When to use
- The user wants to see the tickets, progress or evidence in a browser, or asks for "the dashboard" or "the link".
- The user wants a read-only copy to send to someone.
- Not for changing tickets: use the `orch` commands (see the orch skill).

## Recipes

**Open it**

    orch start               # starts it in the background with the other add-ons and prints the link
    orch restart             # after an orch update: the background add-ons start again on the new code
    orch dashboard start     # only the dashboard
    orch dashboard start --port 8501   # always this port for this workspace (auto: forget it)
    orch dashboard status    # is it running, and where?
    orch dashboard health    # the page is slow: which part was it in the last 15 minutes?
    orch dashboard stop

`orch dashboard` runs it in the foreground and prints its address (usually 127.0.0.1:8420).

**Log me in** (the person says "log me in", "I can't get into the dashboard", "sign in", or a page says "Sign in")

You never do the sign-in for a person yourself, and you never make, print or pass on a sign-in link, token or code.
The sign-in is the person's own step: orch refuses it from a helper on purpose.

1. Run `orch login --status` (read only). It prints how people sign in to this workspace, one line per way in, each
   with the one thing the person does. Pass that line on, word for word. Do nothing else.
2. The answers it gives today:
   - **This computer**: "Run `orch login` in your own terminal, or click Open dashboard in the orch menu."
   - **Network address**: "Open <address> on the other device and sign in with a one-time link: on a signed-in
     page, Settings > Sign-in > Create sign-in link."
3. A sign-in lasts 30 days and renews on every use (at most 180 days). Settings > Sign-in lists the signed-in
   devices; the person clicks Sign out on one there, or Sign out everywhere.
4. Anything else (turning access from other devices on, a sign out of someone else): that is a Settings > Sign-in
   change by the person. Tell them where it is; do not change it with commands.

Retired, never suggest them: `orch dashboard open --print`, `orch start --print-launch-url`,
`orch dashboard remote link`, `/go/` bookmarks, `orch dashboard token`, proxies in front of the dashboard,
copying cookies or local storage, opening the page in your own browser for them.

**A read-only copy**

    orch dashboard snapshot                  # writes dashboard-snapshot.html
    orch dashboard snapshot --with-addons    # include add-on tabs, only when the user asks
{{#publish}}
    orch dashboard snapshot --publish        # shares it as a private link, only when the user asks
{{/publish}}

A snapshot contains ticket titles, steps and history, never settings or the folder path. Make or share one only when
the user asked. Settings changes are logged to `.orch/run/dashboard/actions.log`.

## Rules
- Keep tickets clear: short title, steps with evidence, questions with options. The dashboard shows exactly that.
- Never click for a person: answers and approvals in the page are theirs.
