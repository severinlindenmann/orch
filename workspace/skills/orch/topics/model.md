# The model of a ticket

**The work needs a bigger model**

orch starts a ticket on Opus unless it is clearly a small, mechanical fix (a typo, a word, a label, one
line), which starts on Sonnet; design, look, layout, concept, security and feature work always start on
Opus, and the ticket shows in one line why. When your plan shows design, security or several parts, or you
failed twice at the same problem, move the ticket up; one history line says why:

    orch ticket model <id> up --why "<what makes it hard, a few plain words>"

In a live session finish your reply: orch switches the same conversation to Opus and you go on. orch also moves
a ticket up by itself after two failed check runs on one step. It never moves down by itself, and a person's
choice of model always stays (ask them instead). Your own subagents follow the same rule: the small model for
searching, reading and first checks, Opus only for design, security, hard debugging and a final review.
Tokens per model and per ticket, and how many tickets moved up: `orch tokens`.

Haiku (fastest) and Fable (drafts) are only ever a person's choice: orch and helpers never pick them. A
ticket a person put on Fable works the drafts way (its start text says how): at least three clearly different,
clickable drafts with realistic data from the person's own words, each challenged by a subagent on Opus, then
ONE `--choose` card with the drafts side by side to pick from. `up` never changes Fable. A ticket of kind draft on
any other model gets the short way in its start text: the drafts or options on ONE `--choose` or `--draft` card,
with before and after pictures, and build only after the pick. `orch ticket status <id> done` or `waiting` on a
draft ticket with no draft, choice or plan card warns (it still goes through, for small look fixes). A person picks the
model on the ticket page or with `orch ticket model <id> haiku|sonnet|opus|fable|auto`; a running helper
switches when its turn ends.
