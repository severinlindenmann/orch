# Sub-tickets, big work and triage

**Sub-tickets**

    orch ticket new "<title>" --parent <id>      # a new ticket under a parent; the parent must exist
    orch ticket edit <id> --parent <epic>        # put a ticket that already exists under an epic (--parent "" takes it out)
    orch ticket tree <id>
    orch ticket order <lane> <id> <id> ...       # the order of tickets inside one board lane (todo, backlog ...), first to last

Read the parent first, work only in yours, keep it at most 3 levels deep. Close the sub-tickets before the parent.

**Tidy the tickets** (triage)

    orch triage                     # tidies by fixed rules, no helper: only the merge left -> waits for the pull request; every step done and merged -> Review; the day it waited for passed -> To do. The rest is one card for the person
    orch triage --undo [<id>]       # takes the last triage back, or its last change of one ticket
    orch triage --list [--lanes backlog,todo,working,needs-you,waiting,check,done,wont-do,superseded]   # read-only list of what needs a look
    orch triage --start [--lanes ...]   # only when a person asks for it: one dated Triage ticket with that list, and one helper on it (never two at once)

Never answer the card for the person.

On a Triage ticket, follow its note: change tickets yourself, one 'Triage:' line on each, every change in the summary.

**Plan big work**

Big = several steps or several areas, clearly. A small request stays one ticket. For big work:
1. Ask only if the goal is genuinely unclear: `orch ask <id> "<question>" --option A --option B --recommend A` (one tap answers); plan the parts the answer does not change meanwhile.
2. Make the parent ticket: the goal in `--note`, and a line "Not included: ..." for what you will not do.
   Show it on the plan: `orch ticket plan <parent> --goal "<goal>" --not-included "<what you will not do>"`.
3. Make each sub-ticket with its own `--done-when "<one plain line>"`, and add its checks (`orch check add`) so every part of the done line has a step. When `orch check add` has a `--covers` flag, say which done line each step covers.

        orch ticket new "<goal>" --note "<what and why>. Not included: <what is left out>"
        orch ticket new "<part>" --parent <id> --done-when "<how a person sees it is done>"

4. Each sub-ticket gets its own helper session: never do its work in yours. Set them going in order: for each one after the first `orch wait <id> --on ticket:<the one before>`, then `orch run start <first>`, then `orch ticket status <parent> done --summary "<line>"` (it waits, and moves to Review when the last one is finished). Show the plan with `orch ticket tree <id>`.

Plans may change: update the tickets and `orch log <id> "<what changed>"`. Nobody has to agree to a plan first.
