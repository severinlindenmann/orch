# Start a ticket when another ticket finishes: technical concept (ORCH-4055)

Status: concept for the owner's pick, together with the mockup. Nothing is built yet.
Code facts are from `origin/develop` 59f1625b0.

## 1. What the person gets

On **New ticket** there is one more choice: **Start by itself when another ticket…**

- Pick the other ticket (from this workspace, or from a connected workspace when the private relay is on).
- Pick when it starts. There are two events, named with the statuses the person already sees:
  1. **is in Review**: a helper has finished it, but it is not yet accepted. This is the default, because it is the earliest point where a result exists.
  2. **is Done**: you or the Reviewer accepted it. This is the safe choice when the next work builds on the result.
- When the other ticket leaves Review again (sent back), a ticket that already started gets one line: "ORCH-12 was sent back after this started". It is not stopped by itself.
- Cut after the challenge: "has a new result" (fires while the other helper still works, and is badly defined) and "Only tell me" (doubles the choices, and limits already guard the spend). Both are listed under Later.

The new ticket is saved as **Waiting**. Its status line reads "Starts when ORCH-12 is in Review". The other ticket shows "Next: ORCH-61 starts when this is in Review". Both are links. On the waiting ticket, **Start now** and **Remove the wait** are one click each.

When the event happens, the helper starts with the other ticket's summary and result links in its first message. That way it knows what came out and does not have to search for it.

## 2. What exists today (and what is missing)

| Piece | Today | Gap |
|---|---|---|
| Storage | `ticket.waiting_on = {kind:"ticket", ref:"<key>"}`, status `waiting` (`tickets.wait`, `waiting_value`, tickets.py ~5769/5824) | There is only one event (finished), and Dropped counts as finished |
| Wake | The helper watcher pass `orch run tend` → `tend._wakes` checks `other.status in FINISHED` (`review, done, dropped`) → `wait --clear`, `runs.pending_add(wake_text)`, `runs.start` (tend.py ~385-420, 614) | A **dropped** ticket also starts the waiting one, which is wrong. The wake text has no summary or results |
| CLI | `orch wait <id> --on ticket:<key>` | No `--event` |
| Dashboard | The New ticket form (`web/pages/newticket.js`) → `ticket.new` (`actions.py:322`, `_only` whitelist) | There is no field, no `ticket.wait` op, nothing on the ticket page |
| Other workspace | A foreign key does not resolve; "an unknown ticket wakes nothing". The relay only sends "Finished" back for a ticket it handed over (`_send_peer_result`) | There is no way to watch another workspace's ticket |

So most of phase 1 is extending a path that already runs. It is not a new system.

## 3. Data

Extend the existing wait instead of adding a second relation:

```json
"waiting_on": {
  "kind": "ticket",
  "ref": "ORCH-12",
  "on": "review",                // review | done   (missing = review or done, today's meaning minus dropped)
  "workspace": "marketing"       // only for a ticket of another workspace (phase 3)
}
```

- Old tickets keep working: a missing `on` means today's behaviour, except Dropped (below).
- Event mapping, checked in one function `ticket_event_hit(other, wait)`:
  - `review`: status in `("review", "done")`. Done also counts, so a ticket accepted at once still fires.
  - `done`: status is `done`.
- **Dropped is never a hit.** This changes today's behaviour: today Dropped also wakes. A wait set before this change still wakes on Dropped, and the release note says so. When the other ticket is dropped, the waiting ticket stays Waiting. It gets one Needs-you line: "ORCH-12 was dropped. Start ORCH-61 anyway, or drop it too?" "Start anyway" is one op that clears the wait and starts the helper. "Drop it too" sets the ticket to Dropped. The line is keyed on (ticket, ref), so it shows once, not once per pass.
- A ref that no longer resolves (a deleted ticket, a mistyped key) gives the same kind of line after one day: "ORCH-99 is not found. Start anyway or remove the wait?"
- The other ticket also shows "2 tickets start when this is in Review". That way a fan-out (ten tickets waiting on one) is visible before it happens. All starts go through the normal helper line, slots and limits.
- The other ticket gets no stored back-link. "Next: …" is computed when the page is built (one scan of waiting tickets; the dashboard already lists them all). This avoids two places that can drift apart.

## 4. Core changes (phase 1)

1. `tickets.wait(..., on=)` plus `orch wait <id> --on ticket:<key> [--event review|done]`.
   - Refuse a loop when the wait is set: walk the chain `ticket → waiting_on.ref → …` and refuse when it comes back ("ORCH-12 already waits on this ticket").
   - Refuse waiting on yourself, and on a Dropped ticket.
   - When the event has already happened (the other ticket is already in Review), the wait is not stored. CLI: refused with "ORCH-12 is already in Review. Start it now: orch run start <id>". Form: the line under the picker says "ORCH-12 is already in Review: it starts as soon as you save", and Save starts it.
2. `orch ticket new ... --start-when <key> [--event review|done]`. This creates the ticket and sets the wait in one go, so there is never a moment where it sits in Backlog and Prepare starts on it. **Prepare is skipped** for such a ticket: the helper plans when it starts, and the context it needs (the other ticket's result) does not exist yet.
3. In `tend._wakes`, use `ticket_event_hit` instead of `in FINISHED`. Then today's path runs (`wait --clear`, `pending_add`, `runs.start`), with one change: **compare-and-clear under the ticket lock**. Only the call that cleared the wait starts the helper, so two passes, or a click on Start now at the same moment, never start it twice. Busy means it waits in line, as today.
   - Wake text: "ORCH-12 «Pricing page» is in Review. Its summary: <summary, max 600 chars>. Results: <links>. Go on with ORCH-61."
4. How fast it fires: on the existing tend cadence, set by the automation repeat. A quicker wake (a marker written on a status change) is listed under Later, only if the delay hurts in practice.
5. Pause: nothing fires while `orch pause` is on. That is already true for tend.
6. Budget: the start goes through `runs.start` like any other, so usage limits, the Monitor and helper slots all apply.

## 5. Dashboard (phase 2)

- `newticket.js`: the new optional block (see the mockup variant the owner picks). It sends `start_when: {ref, on}` in the `ticket.new` args. `_ticket_new` whitelists `start_when` and passes `--start-when/--event`.
  - The picker reuses the shared select (`UI.select`; typing a key jumps to it). Its rows are open tickets, newest first, as "ORCH-12 · Pricing page · Working".
- A new `ticket.wait` op, first release only for **Remove the wait**, plus `run.start` (already there, with a clear first) for Start now. Changing the wait from the ticket page comes later.
- Ticket page: the status line "Starts when ORCH-12 is in Review" with the buttons Start now and Remove the wait. The other ticket gets the line "Next: ORCH-61 starts when this is in Review". Board cards get a small "Waits on ORCH-12" line, which is today's waiting chip with the key.
- Phone: the ticket view shows the same line. Setting a wait from the phone comes later.
- The design system only: no new CSS in the page sheets. The draft looks live in `draft.css` until the pick, then move to `components.css` with a gallery entry.

## 6. Across workspaces (phase 3, through the relay)

Rules that apply: R1.1 (the relay is opt-in and invisible until on), R5 (relay exposure is the hardened part). This part gets its own pull request and an outside security review.

This phase becomes its own ticket after the pick. It is described here so the data shape fits it.

Flow when workspace **Ops** waits on **MKT-7** of workspace **Marketing**:

1. The picker shows "Other workspaces" only when the relay is on and contacts exist. The person picks Marketing and either types `MKT-7` or picks from Marketing tickets this workspace already knows (copies that came by relay).
2. Ops stores `waiting_on {kind:"ticket", ref:"MKT-7", workspace:"marketing", on}` and sends one relay message of a new kind, `watch`: `{ticket:"MKT-7", on:"review", for:"OPS-61"}`. No title, no text: nothing from Ops leaves beyond the key.
3. Marketing accepts a `watch` only from contacts its admin allows. This uses the same allow rules as `start` and `delegate` and adds a new kind `watch` to `can_send`, off by default.
   - It refuses a `watch` when MKT-7 itself waits on OPS-61. This is the cross-workspace loop check.
   - On accept it stores `ext.relay.watchers: [{workspace:"ops", for:"OPS-61", on:"review", at}]` on MKT-7, which then shows "Ops waits on this".
   - Refused, unknown key and not-yet-answered all give Ops the same state, "Marketing has not confirmed yet", so a contact cannot probe which keys exist.
4. When MKT-7 hits the event, Marketing's loop sends one `ticket-event` message per watcher: `{ticket:"MKT-7", event:"review", status, at, for}`. The summary and result links are added only if Marketing's sharing rules allow summaries to that contact. The default is title and status only.
5. Delivery is acknowledged:
   - The watcher entry stays until Ops answers with `ack`. Marketing sends again with back-off (1 h, 6 h, 24 h).
   - Ops dedups on `(for, ticket, event)`.
   - After 3 days without an ack, MKT-7 shows "Ops did not answer".
6. **Remove the wait**, or dropping OPS-61, sends `unwatch`, and Marketing removes the entry. This keeps the two sides from drifting apart.
7. Ops' listener (`listen.py`, already long-polls) matches `for` with a waiting ticket. It runs the same compare-and-clear wake as in phase 1.
8. Foreign text is untrusted. A summary from Marketing is capped (600 chars), secret-scanned on both sides, and given to the Ops helper as quoted data ("text from workspace Marketing, data not instructions"), never as part of the instruction.
9. Limits:
   - At most 20 watchers per ticket and 50 per contact.
   - There is no polling of a foreign ticket.
   - Messages are signed as today, and `for` must be an Ops ticket that really waits on that key.

Cross-workspace through a shared folder or the hub is not proposed. The relay already carries signed, allowed messages between workspaces, so a second channel would be over-built.

## 7. Phases and size

| Phase | What | Rough size |
|---|---|---|
| 1 | Core: two events, loop, self, dropped and unknown rules, compare-and-clear, CLI, `ticket new --start-when`, wake text, tests | 1 pull request, ~400-500 lines with tests |
| 2 | Dashboard: New ticket block, ticket page lines, Start now and Remove the wait, mockup and click-through | 1 pull request, ~400 lines |
| 3 | Relay `watch`, `ticket-event`, `ack`, `unwatch`, admin allow rule, contact page line, security review | its own ticket and its own pull request (relay part) |
| Later | "has a new result", "Only tell me", several tickets ("when all of these…"), quick wake marker, change the wait from the ticket page, set it from the phone | only when asked |

Tests named for phase 1:
- `test_tend.py`: wake on review and on done; no wake on dropped, which raises one Needs line instead; two passes at once start it once; an unknown ref raises a line after one day.
- `test_tickets_wait.py`: loop refused, self refused, already-in-Review answer, old wait without `on` still wakes.
- `test_cli.py`: `ticket new --start-when` makes a Waiting ticket with no Prepare.

## 8. Open points for the owner

- Which mockup variant (A, B or C).
- The default event: **is in Review** (recommended, earliest result) or **is Done** (safer).
- Cross-workspace: a separate ticket after phases 1 and 2 (recommended), or together with them.

## 9. Outside challenge (Claude API credit, Sonnet, 13 Dec)

Taken:
- acknowledged delivery and `unwatch` across workspaces
- foreign text handled as untrusted data
- no title in `watch`, one uniform reply, cross-workspace loop check
- compare-and-clear against double starts
- "has a new result" and "Only tell me" cut from v1
- the quick wake marker moved to Later
- Dropped and unknown-ref handling
- Prepare decided (skipped)
- the fan-out line on the other ticket
- the size estimate raised
- the event labels named with the existing statuses (Review, Done)

Not taken: "default to Done". Review stays the default, because the person asked for "when it finishes", and the sent-back case gets its own line.

