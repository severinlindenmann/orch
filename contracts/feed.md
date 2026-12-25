# The activity stream: `orch.feed/1`

One stream of what happens in a workspace, in plain words, for the Pulse page (ORCH-4232) and anyone who asks
"what happened since I left". ORCH-4231. Code: `workspace/src/orch/feed.py`.

**Nothing new is recorded.** Every event is read from what orch already keeps. Readers never read these files
themselves: they ask `orch activity --json` or the dashboard's `/api/activity`.

| Kind | What | From |
|---|---|---|
| `step` | a helper's step: read, edited, ran a command, searched, used a skill or a connection | the activity record (`activity.md`), `step` events, through `cli_record.events_since` |
| `file` | a file a helper wrote (one event per file the step names) or a file added to a ticket | `step` events of a write tool with `files`; history `Added file <name>`, `Attached <name>` |
| `helper` | a helper started or finished | record `helper.start` / `helper.end`; history `<Tool> started` |
| `ticket` | a ticket was made (also as a sub-ticket) | history `Created`, `Created under …` |
| `state` | a ticket moved (`data.from`, `data.to`: the stored status names) | history `Status a -> b`, `Patched … (status a -> b)`, `<who> finished the work and sent it to Review` (a helper's Done; from and to are the line's `moved`, and `data.from` is null for an older line without it) |
| `question` | a question asked (`data.asked` true) or answered | history `Asked qN, waiting`, `Asked qN` (asked while a helper prepares the ticket, which stays in Backlog) / `Answered qN: …`, with the ticket's `questions[]` |
| `task` | a task added or finished | history `Added check cN`, `Check cN done` |
| `test` | a check ran: `data.passed` true, false or null (no exit code) | history `Recorded a check run for cN (exit N)` |
| `pull_request` | linked, checks passed / failed / running, merged, closed, conflict, merge queue | the pull-requests add-on's and the merge queue's history lines |
| `phone` | a notice or question sent to the phone | the relay's sent log (`.orch/run/relay/sent.jsonl`, `to` = `phones`) |
| `signin` | signed in, a wrong code, set up, invited, removed | the sign-in log (`signin.log`, the guarded orch home) |

Only these lines become events (an allow list). Any other history line is left out: a line nobody wrote words for
can never show an id or command text. Activity kinds `task.*`, `ask` and `run.state` are left out (the history has
them); `usage`, `key.use`, `secret.change`, `session.input`, `denial` and `job` are never feed lines (keys, typed
text, internals). A hook line and the log line of the same call are one step.

## One answer

```json
{"schema": "orch.feed/1", "since": "2026-12-16T09:00:00Z", "until": "2026-12-16T10:00:00Z", "more": false,
 "events": [
  {"id": "h:t_ab12cd:17", "at": "2026-12-16T09:41:00Z",
   "ticket": {"id": "t_ab12cd", "key": "WEB-12", "title": "Fix the login page", "state": "waiting"},
   "who": {"kind": "helper", "name": "Claude"},
   "kind": "question",
   "text": "Claude asked: Which sign-in page do we keep?",
   "data": {"q": "q2", "asked": true, "open": true, "options": ["The new one", "The old one"], "costly": null},
   "needs_you": true}
 ]}
```

- Events are oldest first, `since <= at <= until`. At most 5000 (the newest; `more` true when some were left out).
  At most 7 days back.
- `id` is stable for the same source line: `r:<run>:<seq>[:n]` (record; `:n` for the files of a step),
  `h:<ticket>:<n>` (the n-th history line), `p:<message>` (phone), `s:<time>:<what>:<person>` (sign-in). A reader
  dedupes by it.
- `ticket` is null for lines about no ticket (sign-in lines). `ticket.state` is the ticket's state NOW (the Pulse
  baseline's colour); a `state` event says when it changed.
- `who.kind`: `helper` (an AI helper tool: Claude, Codex, Copilot …; "Claude's helper" for a helper it started),
  `person` (a person, by name; "Someone" for an id with no name here) or `orch` (orch and its parts: Pull requests,
  Merge queue, The Reviewer, Automation, Relay, another workspace by its name, ORCH-3739).
- `text`: one sentence, at most 160 characters, plain words (ORCH-140): task names, never `c3`; "passed", never
  `exit 0`; pull requests by number, never a link; no internal ids, no command text. A step's own text is never shown
  (it can hold a command): the sentence comes from the tool's class and the file names. An answer shows the option
  picked; free-typed words show as "answered in their own words".
- `needs_you`: a question still open when the answer was read.

## Costly answers

`data.costly` on a question comes from the question's structure, never its words:

| The question | `costly` |
|---|---|
| `action.merge` | `{"answers": ["Merge"], "why": "It merges a pull request."}` (a release: "It merges a release into the main line.") |
| `action.add_workspace` | `{"answers": ["Add"], …}` |
| `action.start_when` only | null (Undo stops it) |
| any other action | `{"answers": "all", …}` (fail closed) |
| card kind `put_live`, `run_it` | `{"answers": "all", …}` |
| any other known card kind, or no card | null |
| a card kind this core does not know | `{"answers": "all", …}` (fail closed) |

A page answers a null-costly question in one click with Undo, and opens the details first for the costly answers.

## Who sees phone and sign-in lines

The command on this computer is the owner and sees everything. The dashboard gives phone and sign-in lines to the
owner only (the sign-in link's session, or a password or relay sign-in the sign-in record names as the owner); any
other person sees only their own sign-in lines. Open with the owner (ORCH-4231 q2); this section changes with the
answer.

## Reading it

- `orch activity [--since <time>] [--ticket <id>] [--follow] [--json]`. `--since`: an ISO time, `10m`, `2h`,
  `3d` or `today`; default the last hour. `--follow` prints the events since, then each new one: with `--json` one
  JSON object per line, `{"type": "event", "event": {…}}`, and `{"type": "ping", "at": …}` after 15 s of nothing.
  It reads every 2 s, 2 minutes back again, and sends only ids it has not sent: a line written late is sent late,
  never lost and never twice.
- `GET /api/activity?since=&ticket=` (the dashboard, signed in): the answer above. `&follow=1`: server-sent events,
  `event: activity` with one event as `data` and its time as `id` (a page that comes back sends `Last-Event-ID` and
  gets what it missed; it dedupes by `id`), `event: problem` when the core cannot answer, `: ping` every 15 s. At
  most 8 open follows per dashboard; pages asking the same share one read.
