# Evidence, files and the step list

**Finish a step**

    orch check done <id> c1 --command "uv run pytest -q"

After you ran a check command (tests, a build, a linter), record it: `orch check record <id> c1 --cmd "<what ran>" --exit $?`
(`--output <file in the project>` adds the last lines of its output). orch only writes it down and never runs it; the
person then sees whether files changed since the check.

Limits of `orch check record`:
- --output is a plain file in this workspace or this ticket's working copy; not under .orch (so not the ticket's files folder), not in a folder or with a name starting with a dot, not named like a key, secret or token, and not a link.

Visual work (a page, a draft, slides, a poster) moves to Review only when a task carries a picture of the finished result; the person's own picture or a before picture never counts.
A before picture goes on with `--role support` (a second `orch check done` on the same step); no picture possible: `orch ticket status <id> done --no-picture ci-only|not-visible-yet`.
The move to Review runs an evidence check by the kind of work: a pull request needs a check that ran (`--command` or `orch check record`), every part of Done when needs a task; what is missing comes back at once as a list (at most two send-backs in all, shared with the reviewers). Its points show on the Review card. What each kind of work must show here: `orch config proof-list` (only the person changes it).

A step that is not finished can hold a note (a hand-over, what is left): `orch check note <id> c1 "<note>"`. The step
stays open.

Evidence flags: `--command`, `--note`, `--pr`, `--commit`, `--file <path>`, `--url` (one or more). A file is copied
into the ticket (files of the workspace or of your own working copy of this ticket, at most 25 MB; never another ticket's copy). Record what really happened. Never invent evidence.
Every finished step also gets `--summary "<what came out, one plain line>"` (at most 200 characters; no file names or
sizes) and, when the step produced a file, a picture or a PR, that as `--file` / `--pr` with `--title "<short name>"`.
The person reads the summary on the task and opens the evidence from it. "Completed" says nothing.
Record checks with orch check record, so the next run and the person can see whether they still pass. If a step's evidence is changed or failed when you send the ticket to Review, the move still works and orch prints as the next step: run the checks again and record them with orch check record.
A step that shows a part of Done when in other words than its title: add `--proves "<that part, quoted>"` to `orch check done`; the Reviewer then counts the part as covered.

    orch check done <id> c1 --summary "Connected as Dev Team; all 3 workspaces answered." --file out/check.md --title "Connection check"

Limits of `orch check done`:
- --summary is one line of 1 to 200 printable characters; details go in --note.

**A step that should not be done**

Only the person marks a step "Won't do"; you cannot. Ask instead, with the step on the question:

    orch ask <id> "Mark step c2 as won't do?" --option yes --option "No, run it in CI" --check c2
    orch ask <id> "Mark steps c2, c3 and c5 as won't do?" --option yes --option "No, run them in CI" --check c2 --check c3 --check c5   # several: ONE card

Ask in exactly these words (other words are refused: their yes would not mark the step); give the reason in a step
note first. Say in the no option where the step would run; a bare yes and no is refused. Never offer a protected
machine (a production machine the owner listed, `orch config get workspace.protected_machines`) for a test: offer CI or a
throwaway server. Wait for the answer. A yes marks the step won't do by itself; never tick or reopen it yourself.

**Files you make**

    orch ticket artifacts-dir <id>        # prints the folder (.orch/tickets/<id>/artifacts/) and creates it
    orch ticket artifacts <id> [--json]   # what is there: name, size, time, path (without --json also the evidence files and files people sent)

Write reports, exports, drafts, pictures and other output files for a ticket into that folder, unless the person
explicitly asks for a file in the project. Give each a plain name (`connection-check.md`, not `out2.tmp`): the
Artifacts tab shows the name, a preview and an Open button. Evidence can point at them:
`orch check done <id> c1 --file <path>`.

**The file the person asked for is the result.** Asked for a presentation, a document, a spreadsheet or a PDF: put
that file itself on the ticket (`deck.pptx`, not only pictures of its slides). Pictures of it may go with it as a
preview; they never stand in for it. Either write it into the folder above, or:

    orch ticket attach <id> --name deck.pptx < deck.pptx     # pptx, docx, xlsx and pdf are kept as they are

**Change the step list**

    orch check edit <id> <c> "<new text>"
    orch check move <id> <c> --after <other c>
    orch check remove <id> <c>            # stays in the history
    orch check reopen <id> <c>            # a done step that turned out wrong
    orch check stop <id> <c>              # stop working on it without finishing
