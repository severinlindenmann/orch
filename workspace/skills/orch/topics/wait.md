# Wait

**Wait**

    orch wait <id> --until 2026-11-06T08:00:00+01:00     # a time (same as orch ticket wait)
    orch wait <id> --on question:q1                      # an answer
    orch wait <id> --on ticket:<other id> [--event done] # another ticket: starts when it is in Review (or Done)
    orch ticket new "<title>" --start-when <key> [--event done]   # a new ticket that waits from the start (no Prepare)
                                                         # add --workspace <name> for a ticket of a connected workspace
    orch wait <id> --on pr:<pull request url>            # a pull request the ticket links, until merged or closed
    orch wait <id> --clear                               # stop waiting

orch only records the wait. An add-on may wake the ticket when it is due; if none does, tell the user when to come back.
Waiting on another ticket or a pull request costs nothing: the helper watcher looks without a helper and starts you
only once it is in Review (or Done, with `--event done`), merged or closed (a merge-queue throw-out wakes you too,
and a red check when the add-on is set to act on failed checks). Woken by another ticket, your first message holds
its summary and result links. A dropped ticket starts nothing: the person gets one question, Start anyway or Drop
it too. Never wait for a
time just to look whether a pull request merged or a ticket finished: every such wake-up is a whole helper run.

Told to stand down or to stay out of a ticket: stop working on it and say so in one line. While another live
session works on that ticket, orch sends you no reminders and starts no second helper on it. When nobody else
does, mark it: `orch wait <id> --on "external:<who does it>"` (quiet, no reminders until it is cleared).
