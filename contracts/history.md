# Who a ticket's person fields show as (`orch.history`)

ONE rule, in one module (`workspace/src/orch/history.py`), decides how every person field of a ticket is shown to
people and agents. Every reader goes through it at the source; `workspace/tests/test_history_lint.py` fails when a
module reads a ticket's `history`, an evidence entry's `by`, any other person field (`answered_by`, `wont_by`,
`person`, `description_by`, the `by` of a step, ref or plan), or tests an entry's `by` for `human:` itself
(writers and readers of no author are listed there with their reason; a reader of person fields that takes the
shown ticket itself is listed too, and the lint checks that it calls `history.shown_*`).

## Fields

`history[].by` (and its text), `checklist[].evidence[].by`, `checklist[].by`, `checklist[].wont_by`,
`verdicts[].person`, `questions[].answered_by`, `refs[].by`, `plan.by`, `description_by`.

A value that is a plain agent label (`agent:` + `[a-z0-9._-]{1,40}` in ASCII, not `relay`, `phone`, `ph_`) needs no
proof. Every other value is shown as written only when this core proves it **here**; otherwise it is shown as
`agent:sync`, and a history text gets `(synced, not verified here) ` in front. The stored bytes are never changed.

## Proof

1. **Own objects.** Core has ONE history-append point (`tickets.add_history`; ticket creation goes through it too),
   ONE evidence-append point (`tickets.add_evidence`), the ref-add point (`tickets.ref_add`) and the step-start point
   (`tickets.check_start`: a step's "doing" mark, so its `by` stays attributed). Each marks the exact
   object it creates (`history.created`). `tickets._write`, the one write path, records the canonical digest
   (sha256 of canonical JSON of `[kind, object]`; a ref without `title`, `status`, `thumb`; a step only as
   `{id, state, by, at}`) of every marked object that is in the ticket it writes, in
   `.orch/run/own-lines/<ticket id>.json`
   (`{"schema": "orch.own-lines/2", "ticket", "lines", "evidence", "refs", "steps", "answers", "waits", "asked",
   "status", "taken"}`, `steps`, `answers`, `waits`, `asked` and `status` only once they hold a digest). The file holds plain digests, no key of one computer, so
   lines restored from the encrypted copy (crypto.md §5) are still proven on a new computer. The old file is NEVER
   diffed against the new one: an object core did not create in this process is never recorded, whatever the file's
   encoding or form. A store that cannot be written, read or parsed proves nothing (fail closed).
   **Waits (ORCH-5175).** A wait set on this computer (`orch wait`, a new ticket's start-after, a patch of
   `waiting_on`, a start an add-on holds until a time, a wait put back after a start that failed) is marked and recorded the same way (`waits`: the wait object as it is). Unlike the other kinds
   the record follows the ticket: on every core write a recorded wait the ticket no longer holds is forgotten, so
   a wait that fired or was cleared here and comes back through sync is not this computer's. `history.wait_here`
   is the one question: once sync is enabled, only such a wait starts a helper by itself (core's wake pass for a
   wait on a ticket or a pull request, the automation add-on for a time wait); a wait that arrived or changed
   through sync starts nothing, the ticket says so once, and a person goes on (`orch run start`, or sets the wait
   here again). The same holds for an automation question's answer: it starts a run only when
   `history.answer_proven` says it was given here. Waits a workspace holds when sync is first enabled are
   adopted with the other objects.
   **Questions and the status (ORCH-5298).** Two more kinds follow the ticket the same way. `asked`: a question
   core's ask point made here, as asked (`{id, text, options, kind, action}`), while it is open
   (`history.asked_here`). `status`: where this computer put the ticket (`{status}`): the ticket was made here,
   its status was set here by hand (`orch ticket status`, a patch), or core moved it from a status that was this
   computer's (`history.status_here`); a move core makes from a status that came through sync is not recorded.
   Once sync is enabled, orch starts a helper by itself only on these: the dispatcher's one rule
   (`dispatcher.why_not`, also for an inbox item and for the crew work of a Factory order) asks `status_here`, and so does the refill from Backlog to Ready;
   the automation add-on acts on an open `automation:failure` question (the pause is over, a held start) only
   when `asked_here`; a wait for the helper's sign-in (`waiting_on` or `prepare` with `signin`, a start that
   failed for no login) goes on only when `wait_here`. Anything else waits for a person: `orch run start`, or
   the status set here again. The words of a ticket are not bound by any of these records.
   **A store from before these kinds (ORCH-5391).** Every store this core writes carries `"taken": true`. One without
   it and without `waits`, `asked` and `status` was written by an older orch. Its `lines` are in the order that orch
   made them, so they prove the status and the waits the ticket has now, when the newest own line that moved the
   ticket names exactly them ("Status open -> ready", "Waiting on ticket X: ..."; a move core made by itself counts
   only from a status that was this computer's). An own line that is gone from the ticket, a move by a line that is
   not in the store at that time or later, or a line that does not name the wait proves nothing: the ticket stays
   held. The next core write of the ticket records the result, once. Open questions are not taken over.
   The Reviewer's pass and Away mode keep to the same two (ORCH-5310): a ticket that came to Review through sync
   gets no verdict, no send-back and no line there, and a question is answered for the owner only when
   `history.shown_here`: `asked` holds a second digest per question, of everything the person is shown with the
   recommended option (`tickets.question_digest`). A question recorded before that digest existed waits for the person.
2. **Decisions.** A current verdict (`verdicts[].person`, its line) and a Won't do this core's ledger vouches for
   (`wont_by`, the step's `by` only when it is that same value, its line) prove their own person fields. The history line a decision was signed with
   (`person`, `line` = digest of `{text, via}`, `at`) is matched ONCE: the one line by that person with exactly that
   digest, the writer's shape and the `at` closest to the decision's (within 5 s). Other copies are not the
   decision's.
3. **Answers.** `answered_by` is proven when a proven history line of that actor reads exactly
   `Answered <question id>: <answer>`. An answer ACTS on this machine (a relay:allow question) only when that line
   is in this machine's own store (`history.answer_proven`, any label, an agent's too); human-proof.md "Answers as
   authority".

The verdict checker and the Won't do ledger are read once per call (`shown_json` over many tickets shares them).

## When it applies

Only once sync is enabled for the workspace (`history.sync_enabled`): `.orch/.git` exists, or `.orch/run/sync/` (one holding only what is there while
sync is left off, `history.SYNC_CHOICE_ONLY`: the person's choice, the background process's files and the encrypted copy's
files, does not count: `history.sync_run_used`), or
the enabled record in the guarded orch home (`sync-enabled/<sha256("path:" + real path)[:32]>.json` and
`sync-enabled/<sha256("ws:" + workspace id)[:32]>.json`, local1 MAC; either one counts), or a ticket shows sync's
traces (`ext.sync`, or a line by the reserved label `agent:sync`). The sync add-on calls `history.enable_sync` first
in every `repo.ensure`, before anything can refuse: it writes the record and, only for a workspace that never synced
(no state repository, no `run/sync` folder or file beyond that choice) and only when no ticket shows sync's traces, adopts the person
fields already in this machine's tickets as its own. Removing `.orch/.git` or `run/sync` never makes a workspace
trust every line again.

A workspace where sync was never enabled is not touched: `shown_ticket` returns the very same object and nothing is
read or written for it, so every output (ticket show and `--json`, list, chat, needs, prompts, phone view) is what
it was without this module (`test_history.py::test_sync_free_outputs_are_what_they_were`).

## Readers

`orch ticket show` and every `--json` output of the CLI (`_out` -> `shown_json` with the command's root; a command
that outputs a bare step, question or ref - `orch check ...`, `orch answer`, `orch ref add/remove/list` - shows it
through `history.shown_item` / `shown_ticket` first, since `shown_json` cannot tell it from other data), the
conflict message, `cli._who_added` (`history.evidence_author` on a shown ticket), core needs rows, run prompts
(fresh, resume; `root` required) and the news footer, `runs_live.resume_after_answer`, the phone view (full and
light), the relay's allow answers, the dashboard (`data.shown`: the core's rule; without the core every person
field is demoted, with the same agent-label rule) and its mobile/Chat views, automation and focus (they read orch's
CLI JSON, which is shown already). Each takes the shown ticket at its entry, not only for the history. `root` is
required: a CLI command without one looks it up (`history.here`).

## Chat lines

A history line with `chat_message: true` is a real Chat or group message. Since 21 Nov 2026 core writes two more
fields on every chat line (only in `tickets.add_history`, the one append point):

- `id`: the line's stable id, `m_` + 16 lowercase letters or digits (the form of a relay message id). When the
  message already has an id (a Chat text, a helper's Chat answer, a phone text, a group message: its origin id)
  the line takes that one, so the
  message has one id everywhere; otherwise core makes a new one. Set once, never changed; later steps (a chat list,
  other workspaces in one chat) refer to a message by it.
- `by_name` (optional): the name the person typed for this message, one line, 1-60 characters after cleaning
  (control and invisible characters go, spaces collapse). It is shown as typed and marked "not signed in". It is
  NOT a person field: it proves nothing, `by` stays the actor and every rule above reads only `by`. A line shown
  as `agent:sync` (not proven here) is shown without its `by_name`.

- `summary` (optional, added 28 Nov 2026): the writer's own short line of a long message, one line, 1-200
  characters after cleaning (`orch chat reply --summary "<line>"`). A chat shows a helper's long message as this
  line, or, when there is none, as a labelled excerpt of its start; the whole text opens on a click. orch never
  writes a summary itself (no program or model shortens a message). A person's message is always shown as written.

None of these fields is allowed on a line that is not a chat line (ticket.schema.json). Old lines have neither and stay
valid; readers never require them (example `examples/ticket/valid-chat-line-name-and-id.json` holds a new chat
line, an old chat line and an old line from before the flag).

## Helper messages

What a helper says to the person on a ticket is a chat line by the helper (`orch chat reply --ticket <id> "<text>"`,
the same command and line as a ticket chat answer): `chat_message: true`, `by` = the helper. The ticket page shows
it in its history and on the Activity tab as "Helper: <text>"; no other field or command exists for it.

## Add-on lines

`addon` (optional, since 24 Nov 2026) names the add-on whose command wrote a line: `tickets.add_history` sets it
from `ORCH_ADDON` (addon-manifest.md: every add-on subprocess has it) when the value is an add-on name, the line is
not a person's (`human:`), no page set `ORCH_VIA` (the page is the surface then) and the line is not written inside a
helper run (`ORCH_RUN`; a run's helper never inherits `ORCH_ADDON`). It is not a person field and proves nothing;
pages show it as a small tag with the add-on's name. Older lines have none and stay valid.

## Runs

`runs` (optional, ticket.schema.json `$defs/run`, since 24 Nov 2026) holds one record per helper run on the ticket:
`id`, `agent`, `started`; `ended` and `minutes` when the run ends (`runs.release`); `failed: true` when it ended with
an error (never for a stop by a person or by orch; since 24 Dec 2026, absent before); `tasks` = the checklist items
`orch check done` finished inside the run (`ORCH_RUN` names it). Only the core writes it (`tickets.run_started`,
`tickets.run_ended`, `tickets.check_done`), without a new revision (a background note nobody edits); the last 50
are kept. `minutes` is the helper's working time (pauses over 5 minutes left out, only this ticket's part of a shared
conversation); where the agent tool keeps no conversation, the time from `started` to `ended`. A run whose process
died keeps no `ended`. Tickets from before have no `runs`; readers never require it.

## The reserved label

`agent:sync` (any case) is written only by core and the sync merge. `tickets.current_actor` refuses it as an actor,
a demoted line is never a run's "own" news, and it is never an asker.
