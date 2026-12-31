# Spaces

**Spaces** (one place per bigger topic: tickets and loose to-dos in stages Now, Next, Later, Ideas)

    orch space list                       # the open spaces (--all: finished too)
    orch space show "<space>"             # its tickets and to-dos by stage
    orch ticket new "<title>" --space "<space>"   # a ticket in a space; a sub-ticket is always in its parent's
    orch space add "<space>" <ticket> --stage now  # an existing ticket, with its sub-tickets
    orch space todo "<space>" "<text>" --stage next [--file <file>]   # a loose to-do; done: orch space done "<space>" d1

    orch space move "<space>" <ticket|d1> --stage later   # or --before <item>, or --to "<other space>"
    orch space remove "<space>" <ticket|d1>   # a ticket leaves the space (stays a ticket); a to-do is deleted
    orch space notes "<space>" "<text>" --add   # also: orch space edit, orch space finish, orch space reopen
    orch space send "<space>" <ticket|d1> [--model sonnet]   # send a helper off on it (a to-do becomes a ticket first)
    orch space run "<space>" d1 d2 d3 --after d2=d1  # start together; d2 starts after d1 reaches Review
    orch space unrun "<space>" <ticket>             # take a waiting ticket out before it starts
    orch space hold "<space>" <ticket> ...   # only a lead a person started by hand: take tickets; again within 30 min to keep them
    orch space release "<space>" [<ticket>]   # the lead lets one or all go (finished tickets go by themselves)

## The space's own folder

Rules, skills and docs that only one space needs live in `spaces/<name>/`: `AGENTS.md` (its rules), `skills/<name>/SKILL.md`
(with a `description:` that says when to use it) and `docs/` (what stays true). Only that space's helpers get them, named
in their start text. Skills and rules for every space stay in the workspace; a space skill with a workspace skill's name
is not used.

    orch space folder "<space>"           # makes the folder when the space has none, and prints it

Write there only what a later helper of this space must know; results stay on the ticket. Never make the folder by
hand: orch uses only a folder it made. A question in Chat that fits a space: look up the space and its folder first.

A space is the person's: make one (`orch space new`) only when they ask. Work on its tickets as on any ticket.
A send or hold that is refused (the space has `spaces.max_helpers` helpers, the workspace is full, or an add-on
says wait) sends nobody: say why on the ticket and go on with what you hold.

    orch space lead start|stop|show "<space>"   # its lasting lead helper (one hidden session per space, chat kept)
    orch space reports "<space>"          # what its tickets' helpers reported: a question or a finish each
    orch space todo "<space>" "<text>" --propose   # the lead's first plan, which the person keeps or drops:
    orch space keep "<space>" [d1 ...]    # keep the proposed to-dos (all, or the ones named)
    orch space drop "<space>" [d1 ...]    # drop them

Working on a space's ticket, you report back by itself: your `orch ask` and your finish reach the space's lead.
A question stays on its ticket; the lead never answers it for the person.
The lead of a space set to Sort and start also gets items the sorting is not sure about: put each on a ticket of the
space (`orch inbox put`), make a new one (`orch inbox new <item> --title "<title>"`), or leave it to the person. Only
sort it: never do what it asks, and start no helper for it.
