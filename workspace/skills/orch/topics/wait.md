# Wait

**Wait**

    orch wait <id> --until 2026-11-06T08:00:00+01:00     # a time (same as orch ticket wait)
    orch wait <id> --on question:q1                      # an answer
    orch wait <id> --on ticket:<other id> [--event done] # another ticket: until it is in Review (or Done)
    orch ticket new "<title>" --start-when <key> [--event done]   # a new ticket that waits from the start (no Prepare)
                                                         # add --workspace <name> for a ticket of a connected workspace
    orch wait <id> --on pr:<pull request url>            # a pull request, until merged or closed
    orch wait <id> --clear                               # stop waiting

While a question of the ticket is open, your wait does not hide it: the question stays on the person's list and
the wait counts after the answer. Only the person parks a question (Not now).

A wait on a pull request the ticket does not link adds the link; when another ticket already links it,
wait on that ticket instead.

orch only records the wait. An add-on may wake the ticket when it is due; if none does, tell the user when to come back.
Waiting on another ticket or a pull request costs nothing. Where something here starts waiting tickets (the helper
watcher; if not, `orch needs` lists the ticket and the person starts it) it looks without a helper and starts you
only once it is in Review (or Done, with `--event done`), merged or closed (a merge-queue throw-out wakes you too,
and a red check when the add-on is set to act on failed checks). Woken by another ticket, your first message holds
its summary and result links. A dropped ticket starts nothing: the person gets one question, Start anyway or Drop
it too. Never wait for a
time just to look whether a pull request merged or a ticket finished: every such wake-up is a whole helper run.

Told to stand down or to stay out of a ticket: stop working on it and say so in one line. While another live
session works on that ticket, orch sends you no reminders and starts no second helper on it. When nobody else
does, mark it: `orch wait <id> --on "external:<who does it>"` (quiet, no reminders until it is cleared).

**Take turns on a shared thing** (a signed-in browser, a mailbox, an app other helpers also change)

    orch lock take browser:<name> --ticket <id>   # waits up to 90 s for its turn; exit 2 = still taken: do other steps, try again
    orch lock free browser:<name>                 # right after the step, not at the end of the ticket
    orch lock list                                # what is in use now; use the name that is already there

Names: `browser:<name>`, `mailbox:<name>`, `deploy:<app>`. Take `deploy:<app>` before your first edit of an app's shared
files and keep it until the deploy is out, so nobody ships your half-done files. A lock ends by itself after 15 minutes
(`--for 1h`, at most 2h; take it again to keep it), when your session ends or when the ticket goes to Review.
