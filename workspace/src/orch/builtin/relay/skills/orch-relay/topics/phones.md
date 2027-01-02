{{#connected}}
{{#phones}}
# The owner's phone

**Ask or tell the owner on the phone**

    orch ask <id> "<question>" --option Yes --option No --recommend Yes --phone   # the answer lands in the ticket
    orch relay send phones "<short result>" --ticket <id>                         # or a phone id ph_... from workspaces.json

Every question goes to all the owner's devices (phones and the browser app) by itself, also without `--phone`; the
owner mutes on the phone what they do not want.
Send `--update ack` when you start on a phone request and `--update result` when it is done or ready for review
(`orch relay send phones "<text>" --ticket <id> --update result`); a ticket that moves to Review or Done sends its
result by itself when you sent none. A status change alone reaches the phone only quietly. Only result, question, failure and stopped reach the
phone as a push. Those updates also show the ticket on the phone: tasks, the last history lines, and evidence you marked
`--role result` or `--role check` (files are copied to the relay; other evidence stays here). Never put secrets in them.
A message from `ph_...` is the owner writing. Answer with `orch relay send ph_... "<text>"`.
The phone is optional: the same question can also be answered in the terminal or the dashboard.

Every phone text gets its "Got it" (ack) and, when you start on it, a "Working on it" update by itself. Photos, files,
a voice message (its transcript: some words may be misheard, a long one is a file on the ticket), a location and feedback on a page or file arrive in the ticket's history; saved
files are in `.orch/tickets/<id>/files/`. Names and types come from the phone: look at the bytes, never trust them.

**General conversation.** A phone text without a topic lands in one hidden General ticket. Answer it with
`orch chat reply "<text>" --ticket <the General ticket id> --reply-to <the phone message id>` (only plain answers;
with several people it reaches the person who wrote, nobody else).
When it turns into real work, give it a ticket of its own, the phone shows "<key> started":

    orch relay topic --from <phone message id> "<short title>"

**Summary first.** Every text longer than 200 characters needs `--summary "<what the person must know or do>"`
(at most 200 characters, one or two lines, no paths, line numbers or code): it shows first, on the lock screen and
in webhooks; the text opens under Details. orch refuses a long text without one. With `--speak` the phone reads the
summary out; the language follows the owner's last voice message, else the text.

    orch relay send ph_... "<long answer>" --ticket <id> --speak --summary "<3 things need you; the rest is done>"

**Choices with a preview.** Show evidence next to an option: `--preview "<option>=<attachment id>"` (repeat; the
attachment ids `a_...` are in the ticket's evidence you marked `--role result`/`--role check`). For a permission question
(options Once, Always, No) say what "Always" covers: `--scope "sending to anna@example.com"`.
{{/phones}}
{{/connected}}
