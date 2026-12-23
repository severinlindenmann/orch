# Finish, hand over and tell the person

**Keep context**

    orch log <id> "<what changed in the plan>"
    orch ref add <id> <https url> [--title "<name>"]   # PR, wiki page, design, video …
    orch ref list <id>   /   orch ref rm <id> <n>
    orch ref set <id> <n> --status <word>   # the state you last saw of a web reference: open, closed, merged
    orch ref wait <id> [--merge]            # wait for its pull requests' checks (no AI call), note GREEN / NOT green
    orch ticket set <id> <addon>.<field> <value>   # an add-on field under Details
    orch ticket edit <id> --owner <name> --due YYYY-MM-DD --note "<text>"
    orch ext set <id> <addon> '<json object>'       # data an add-on keeps on the ticket
    orch ext unset <id> <addon>[.<key>]               # remove that data again

**The rules of this workspace** (its services, people and style)

    orch rules show                              # every line, with the day it was last checked
    orch rules old                               # the ones nobody checked for 4 weeks
    orch rules keep "<its words>"                # still true
    orch rules change "<words>" "<new line>"     # it changed; gone: orch rules remove "<words>"

**Asked to update your copy** (you work in a separate copy and the project changed in the same places)

    orch copy update <id>        # run it inside your copy, resolve any conflicts there, then commit

**End of every run**

    orch ticket summary <id> "<what was done and what is left>"      # at most 200 characters; details in a step note or a file
    orch ticket outcome <id> --changed "<what changed>" --why "<why>" [--not-included "<what was left out>"]   # each at most 300 characters; shown on the Notes page
    orch ticket status <id> done                         # only when every step has evidence and the summary is written (refused without one)
    orch ticket status <id> done --summary "<what was done and what is left>"   # or write the summary and finish in one command

Limits of `orch ticket summary`:
- At most 200 characters, one or two plain sentences; details go in a step note or a file.

When the ticket reaches Review, orch sends its summary and files to the person by itself: add no task for that and don't write that it was sent. Answering a person's message is still your job.

To tell the person something on the ticket (it shows in the ticket's history): `orch chat reply --ticket <id> "<one or two sentences>"`. Longer than 200 characters needs `--summary "<what the person must know or do, at most 200 characters>"` (orch refuses it without one): the chat shows your line first and opens the whole text under Details.

A password or key you made for the person (a remote screen, a sign-in, a service key) never goes in a chat text or a note: keep it in the key store with the value on stdin, `printf '%s' "$PW" | orch chat keep "<what it is>" --kind screen|login|key --row "Address=<address>" --row "User=<user>" [--until 18:00] [--used-by "<who uses it>"]`, then answer in Chat with `--ref connection:<id>`: the person sees a card with Copy on each row and Show (30 seconds) and Copy for the hidden value. When the connection stops working: `orch chat kept <id> end`. Show, Copy and Delete are the person's own clicks on the card.

Limits of `orch chat reply`:
- A helper's text longer than 200 characters needs --summary: one or two lines of at most 200 characters, no table or code.

If work remains, leave it visible (open steps, a log line).
