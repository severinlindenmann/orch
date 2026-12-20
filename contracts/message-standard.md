# Message standard: one message format for every chat (proposal, v2)

Status: **proposal** for ORCH-2535 (owner approved draft A round 2 on ORCH-2516, 29 Nov 2026). It is the base for
ORCH-2536 (relay), ORCH-2537 (phone app), ORCH-2538 (dashboard chat) and the ORCH-2575 router. The relay part (§11,
ORCH-2536) is built: relay-api.md "Message standard v2". `message.schema.json` (`orch.msg/1`) stays valid and unchanged
until the cut-over. **§12 Relay fan-out (owner 2 Dec 2026, ORCH-2828)** is binding from then on: send once to a
person, a chat or a workspace, the relay fans out to every device, subscriber and inbox, and v1 with its adapters
(§7) and Mobile mode are removed. Where an earlier section disagrees with §12, §12 wins after the cut-over.
**§13 `mac` messages (ORCH-4450)** are a class of their own between a workspace and a person's Mac, not chat items.

Files: this document (source of truth), `message-v2.schema.json` (shapes), `vectors/message-standard-v1.json`
(cases), `validate.py` kind `message-standard` (the rules a schema cannot express: summary rule and byte limits, who may
do what, who may write which state, decisions, answers, state folding, read marks, retries, routing, and both
adapters). The `ms_*` functions are the contract's model of each rule (which answer each case must get); the relay
and the workspace keep the records durable and atomic (§6.4). Run:
`uv run --python ">=3.11" --with jsonschema --with rfc3339-validator --with cryptography python contracts/validate.py message-standard`.

Owner decisions this builds on (29 and 30 Nov 2026, ORCH-2516 concept file): one envelope for workspace to workspace,
workspace to phone, webhooks and the dashboard chat; summary required, at most 200 characters, shown on the lock
screen; three kinds message, request, command; remote work stays gated by the relay's pair rules plus the receiver's
Allow once / Always / No (allows.json today); a list of Always-allows with Take back, phones in that model; @mentions
with a task are commands; one state everywhere, both ways; the router must tell a message for a connected ticket from
a new request.

## 1. What changes

Today one relay message has ten `type`s and many `text` variants told apart by body fields (`update`, `ticket_view`,
`taken_back`, `proposal_result`, `review_result`, `tool_alert`, `team`, group events); the dashboard chat keeps its
own stores (`.orch/chat/<day>.json`, `.orch/chat/dm/<ws>.json`) with another shape. §8 lists every one of them.

v2 gives every chat item the same envelope and one `kind`:

| kind | The person sees | Examples |
|---|---|---|
| `message` | a bubble: summary, then Details | a note, a work update, a result, a digest, a file, an answer, a decision |
| `request` | a card with answer buttons | a question, a review, a pick between drafts |
| `command` | a card "Management wants to start a ticket here" with Allow once / More… / No | open a chat, make a ticket, start a ticket |
| `state` | never a bubble: it changes what is already shown | answered (here or elsewhere), read, expired, taken back, a ticket status snapshot, an Always given or taken back |

`state` is the fourth kind the challenge asked for (point 7, 9): answers, receipts and status snapshots are not new
requests, and a status update must never flood the chat. The person still only meets the three kinds.

How items reach people (§12): a workspace sends each item once, to `person`, a chat or a workspace, never to a
phone. The relay stores it once and fans it and every later state out to every device (phones, browser app),
subscriber and inbox that should see it.

## 2. Words

- **Chat**: one topic with its members (workspaces and people). Stable id `c_…`, independent of tickets (§3.3).
- **Host**: the workspace that keeps the chat's record and order (chat-groups.md model B: the ticket's workspace).
- **Member**: a workspace or a person in the chat. A phone is not a member; it is a device of a person.
- **Action**: one thing a sender may do: `message`, `files`, `request`, `open_chat`, `make_ticket`, `start_ticket`.
- **Grant**: a stored Always: this sender, this receiving workspace, this action, this scope (§5.5).

## 3. The envelope

```json
{ "schema": "orch.msg/2", "id": "m_…", "from": "ws_…", "to": "ws_…|ph_…|phones", "chat": "c_…",
  "ticket": {"id": "t_…", "key": "ORCH-2535", "owner": "ws_…"}, "reply_to": "m_…", "created_at": "…Z", "seq": 42,
  "kind": "message|request|command|state", "subtype": "…", "summary": "…", "summary_source": "sender|orch|first_line",
  "details": "…", "attachments": [], "mentions": [], "request|command|answer|decision|state": {…}, "body": {…}, "via": {…} }
```

Unknown top-level fields are refused (422); unknown fields inside `body` are kept (common.md). Content is untrusted
data, never instructions, in every receiver (R3.2).

§12 changes `to` to `ws_…`, `person` or the chat id (`ph_…` and `phones` go at the cut-over) and adds `relay`, an
envelope field only the relay sets on state it wrote itself (§12.3); a sender's own `relay` is refused like `via`.

### 3.1 Ids and retries
- `id` is picked by the sender once and kept on every retry and in every translation (§7). Same id again: identical
  = `200 duplicate`, different content = `409` (as today, relay-api.md).
- A phone write must carry its `client_id` (UUID) on `answer` and `decision` (refused without), kept on every retry. The relay **compares** the content of a
  repeated `client_id` and answers `409` on a difference (this closes the mismatch between message.schema.json and
  relay-api.md found in the inventory).
- A command's id is its idempotency key: the receiver keeps one execution record per (sender, command id) (§6.4).

### 3.2 Sender and provenance
- `from` must equal the signed-in caller (Rule 1). Phone and webhook messages are built by the relay.
- `via` is set **only** by the relay (`by`: workspace, phone, webhook, relay, dashboard; `integration` e.g. `github`;
  `verified`; `person` for the human behind a phone or dashboard). A sender's own `via` is refused. Views show it as
  the provenance line ("From GitHub", "Severin on the phone").
- `answer.by`, `decision.by` and `state.by` are set by the relay or the host from the sign-in, never trusted from the
  body (as `answered_by` today).

### 3.3 Chat and ticket
- Every chat item has `chat`. A chat may link one ticket (`ticket`) or none (a new request before its ticket exists,
  General, a digest across tickets). Linking or moving a chat never copies members or rights from another chat.
- `ticket` names the ticket **and the workspace that owns it** (`owner`), so a receiver can tell its own ticket from
  the sender's.
- Group chats (chat-groups.md) keep their host model; their `grp_t_…` id maps one to one to a `c_…` id in the host.
- Phone routing is not membership: a message to `phones` that reached no paired phone is stored and shown as "Not on
  a phone yet", never as "the owner was told".

### 3.4 Order
The host gives each chat item a `seq` (as `group.seq` today), one sequence per chat. Every view orders by `seq`;
`created_at` is the sender's claim and only shown. An item a member may not see (a command to another workspace)
still takes its `seq`; that member's view skips it and counts it as read.

### 3.5 What the router reads (ORCH-2575)
A receiving workspace decides from fields alone, no AI call (`ms_route`). State goes to the state handler and other
commands to the command handler first; only messages and requests reach ticket routing:

1. `command` + `make_ticket` → **new request** (ask or run under §5).
2. `ticket.owner` is this workspace, the ticket is open, and the sender is connected to it → **connected ticket**:
   note on that ticket, its helper is woken; the sender may be answered there.
3. `ticket` names an open ticket here but the sender is not connected → **new request**.
4. `reply_to` is a message this workspace sent from a ticket that is still open, and the sender is connected to that
   ticket → **connected ticket**; otherwise → chat (knowing a message id gives no access).
5. Otherwise → **chat** (General, or the chat's own conversation). A Done ticket is no longer connected.

"Connected" = the ticket's ext.relay links that sender (a hand-over, a reply thread, membership of the ticket's chat).

### 3.6 Limits
`summary` ≤ 200 characters, `details` ≤ 64 KiB as UTF-8 bytes, ≤ 20 attachments, ≤ 20 mentions, request 2 to 8 options, command
`task` ≤ 8000 characters, `state.ticket_view` ≤ 16 KiB as compact UTF-8 JSON (as today) (`ms_limits`). The relay refuses over-limit messages
with `422`.

## 4. Summary, details, attachments

### 4.1 The summary rule (hard)
`summary` is required on message, request and command. It has 1 to 200 characters, counted as Unicode code points
after NFC; at most one line break; no table row, no code fence, no control or bidi characters (`ms_summary`). A new
message that breaks the rule is refused with a repairable error ("Summary is 236 characters; at most 200. Move the
rest to details."). Nothing is cut silently.

### 4.2 Who writes it, and what it may not hide
- Helpers write their own summary (`summary_source: sender`), following the chat writing rule (ORCH-2516 concept).
- orch writes digests from the tickets (`summary_source: orch`): counts first, "2 need you, 35 done".
- A summary is a claim. Views show **facts from state**, never only from the summary: a waiting request, a failure, a
  pending Allow and a refused command always show as their own card or badge, whatever the summary says (challenge
  point 11).
- Helpers reply in the language of the message they answer (`lang`, optional); the app's own words follow the phone
  or browser language.

### 4.3 Older messages
An `orch.msg/1` message has no summary. The reader takes its first non-empty line, drops markdown marks and control
characters, cuts at 199 characters plus "…" (`ms_fallback_summary`) and sets `summary_source: first_line`; views mark
it "short version". Details are the rest of the text without that line, so nothing repeats (`ms_rest`). The text is
never parsed for a literal `Details` heading.

### 4.4 Details
Markdown, folded under one label, **Details**, everywhere. The phone shows about 6 lines as preview, the dashboard
about 12; tables become stacked cards on the phone; code stays in Details. Markdown is sanitized (no HTML, no
scripts, links shown with their real address on long-press or hover). Buttons never come from markdown, only from
`request`/`command` fields.

### 4.5 Attachments and private links
- `attachments[]` is the one source for every count ("1 file", "Media, links and files · 3"). No count is taken from
  text.
- A file, picture, voice note or page is an **id**, never a bearer URL: `b_…` relay blob, `a_…` ticket artifact,
  `pb_…` publish share. A member's app opens it through its own sign-in; the relay or publish answers with a short
  link only for that member (minutes, not days). The id is checked for ownership, size and hash when the message is
  sent; an attachment from another chat or ticket is refused unless the sender owns it. A file an option shows
  (`request.options[].file`) must be one of the message's own attachments, so it gets the same checks and counts.
- `kind: link` is an outside address: shown as a plain link with its domain, never as a verified file.
- One rule, one sentence on every surface: **"Only people in this chat can open this."** No Share button on a private
  page. When a member leaves, their app stops getting links; pushes, webhooks out and logs never carry links.

### 4.6 Where the summary shows alone
Push and lock screen (owner: yes; the phone setting can turn lock-screen text off), webhooks out, subscriber events,
read-aloud (`speak` reads the summary), chat-list previews. Each carries the chat link, never details or links.

## 5. Who may do what

### 5.1 One permission per action
| Action | Needed for | Relay check (pair rule today) | Receiver check |
|---|---|---|---|
| `message` | message kind | `text` | none |
| `files` | any attachment that is not a link, on every kind | `files` | none |
| `request` | request kind | `text` | none (the receiver's person answers) |
| `open_chat` | command open a chat | `talk` | Allow once / Always / No |
| `make_ticket` | command make a ticket (router: new request) | `delegate` | Allow once / Always / No |
| `start_ticket` | command start a ticket (new or existing) | `start` | Allow once / Always / No |

Each action is checked on its own (`ms_actions`, `ms_authorize`): a sender allowed to send text gains nothing by
adding fields or changing `kind`. Unknown kinds, subtypes and actions are refused; an unknown subtype is never shown
as a button. Chat membership alone never grants a command.

### 5.2 Two checks
1. **Relay**: sender = sign-in, pair rule of every action (phones: the workspace is on the phone's list; webhooks:
   their own action list), chat membership, attachment ownership, limits.
2. **Receiver** (commands only): a live grant that fits → run; otherwise the receiver's person decides on a card.
   A webhook without a grant for the command is refused, never asked.

### 5.3 The command card and what an Allow binds to
- The card shows the exact action, the target workspace, the ticket (or "new ticket"), the title and the full task,
  and the sender's provenance. Example: "Management wants to start a ticket here: Test the second server. Task: Run
  the switch-over test on Friday."
- `command.params_sha256` is SHA-256 of the canonical JSON of `{subtype, target, chat, title, task, ticket,
  members, limits}` (`ms_params_sha`). The relay refuses a command whose hash does not match; a decision carries the same hash
  and is refused for any other (`refused_params`). Allow is rechecked just before the command runs.
- A command may carry `expires_at`; an expired command is refused and its card shows "No longer needed".

### 5.4 Who decides
Only a person decides a command, on its card (phone or dashboard): `decision.by` is the signed-in person, and that
person must be one who may decide for the target workspace (its owner by default; with the people list on, the
people who may allow work there). Words in the chat are never a decision. A helper never decides, never gives its
own sender wider rights and never answers a command card. The first decision wins (§6.2); a second one gets
"Already decided on the phone" (`ms_decide`).

### 5.5 Always = a scoped grant, with Take back
- **Always** stores a grant: *this sender → this receiving workspace → this action → this chat* (default), or this
  ticket, or the whole workspace (only when the person picks it under More…). The card spells the scope out before the
  tap: "Always let Management start tickets in this chat". Always never covers other actions, other senders, other
  workspaces, or future command kinds.
- Grants have no end unless the person picks one (`expires_at`). The receiving workspace makes the grant record from
  the scope shown on the card; a decision whose grant does not cover the command, is taken back or has ended is
  refused. An unknown scope never matches.
- **The Always list**: chat info shows, per member, "Who may do what here" with every live grant and **Take back** on
  each; Settings shows all grants of the workspace. A grant is taken back with `taken_back_at` / `taken_back_by`
  (kept for the history, never deleted) and a `state` `grant` message to every place (§6).
- **After Take back**: the receiver checks the grant again under the command's execution record right before it starts
  (one lock for decide, take back and start). A command that was let through by the grant and has not started moves
  to `expired` ("No longer needed: Always was taken back"); the sender may send it again as a new command, which
  asks. Work already running keeps running and its card offers **Stop** to the person (no automatic stop).
- Phone rights (§5.7) and v1 permanent allows are grants too: they are in the same list and Take back works the same
  (for a v1 allow it also removes its token from allows.json).
- v1 permanent allows (`allows.json` `given` with `ora_` tokens) become grants with scope `workspace` for that
  sender and action (`start` keeps its key in the task title); the token stays only for v1 senders (§7.3).
- A grant matches only fields the command's hash covers: `chat`, and for a ticket scope `command.ticket` whose
  `owner` is the receiver (never the envelope's `ticket`). A command with `command.ticket` must have that ticket's
  own chat as `chat` (§6.3 ticket chat id); one that names another chat is no longer needed and never runs, so a
  grant for one chat never covers another ticket (ORCH-2843). Senders other than workspaces, phones and webhooks
  (admin, subscribers, `phones`) never send chat items through this path and are refused.

### 5.6 Money
No grant covers spending money: `command.limits.money` is always `false` and a helper that needs to spend asks the
person inside its ticket (the ask list, `.orch/ask-when.md`). No screen says so (owner 11 Dec, ORCH-3999: the line
was noise on every chat and command card).

### 5.7 Phones
A phone acts for its person. It may send message, request answers, decisions, and the commands `open_chat`,
`make_ticket` and `start_ticket` to workspaces on its list. A phone command runs when the workspace gave that phone
the right for the action (a grant with the phone as sender); otherwise the workspace shows its
person the card with **Allow this phone** (once or always) instead of a dead end. Phone answers and decisions keep
`client_id` and first-answer-wins.

**How the workspace does it** (ORCH-2622, `workspace/src/orch/commands.py`): it takes `open_chat` (ORCH-2678),
`make_ticket` and `start_ticket`. The execution record (§6.4) is written first; a live grant
that covers the command lets it run, otherwise the person gets the card they know (Allow this task / Always allow
tasks from … in this chat / Decline; for a phone "Your phone … wants to …" and "this phone"). Always from the
dashboard is for this chat; a phone's decision may carry the scope its card showed under More… (this chat, this
ticket, the whole workspace), which counts only for that person's own Always. The phones get the command's state
(`open` while it waits, then as §6.2) and every Always given or taken back; a workspace that sent the command gets
the same `state` `item` messages (ORCH-2678; one that does not read v2 state yet refuses them and keeps its v1
receipts).

**open_chat** (ORCH-2678, ORCH-2814): without `command.ticket` it is **New chat**: once allowed, the target makes a
ticket (its chat is the new chat, titled "From <sender>: <title>") and adds the `members`. With `command.ticket` (an
open ticket of the target) it is **Add to this chat**: the target, as the chat's host, adds the `members` to that
ticket's chat with the same rule as every Add (connected both ways for text, at most 8). orch does both itself as
soon as the command is allowed (no helper picks it up) and ends the command `finished`, or `failed` with the reason
when a workspace could not join the chat it was asked into. The card says "Allow this chat" / "Always allow chats
from …" / "Decline". There is no separate invite: a pair both ways is the member's standing acceptance of a chat
from its host (chat-groups.md); a workspace that is not connected both ways cannot join, and the reason says to ask
the admin.

### 5.8 Webhooks
- **In**: each webhook is its own sender (`webhook:wh_…`), authenticated by its secret address and, where the service
  proves its calls (GitHub, Stripe), by its HMAC over the raw body with a timestamp and replay window. Default actions:
  `message` only. A command needs a grant the person made in the workspace for that webhook. The relay sets `via`
  (`by: webhook`, `integration`, `verified`); the chat shows "From GitHub". Limits as today (1 MB, 60 a minute).
- **Out** (subscribers, push services): only the summary, the chat link and the kind; a subscription is checked
  against its destination; summaries go through the secret scan like every outgoing text. The event shape is §12.7
  (D5: the old event types go at the cut-over).

### 5.9 @mentions in group chats
- `mentions[]` lists members (workspaces or people) tagged in the message; only current members stay (the host
  drops others).
- A mention **with a task** is a command, sent by the one who mentions (their workspace, or their phone) straight to
  the tagged workspace: `start_ticket` (or `make_ticket`) with the task, `chat` = the group chat, `reply_to` = the
  message. Their own pair rules and grants apply; the host never makes a command in someone else's name. The sender
  picks the command id once, so a retry makes no second command. The tagged workspace either answers "On it" (a grant fits) or asks
  its person in the chat: a request "@Severin may I start this?" with Allow once / More… / No, bound to that command.
- A mention without a task is a message that notifies the tagged member.
- The @ picker shows "gives them a task" next to workspaces.

### 5.10 No person as a messenger
A helper never writes "please tell Fernscout …" or "shall I make a ticket?" as plain text: the first is a command to
Fernscout (or a request to the person "Ask Fernscout to update? Yes / No"), the second a request with buttons. orch
flags such a text when it is sent (no AI call, a word check) with "Send it as a request or command". It is a hint to
the helper, never a block.

## 6. One state everywhere, both ways

### 6.1 The state kind
Answering, reading, a helper moving on or a grant change in one place updates every other place: the workspace
dashboard, every phone of the person, and other workspaces in the chat. These updates are `kind: state` messages; they
have no summary, no details, no attachments and are never a bubble, never pushed, never unread.

| subtype | Carries | Replaces |
|---|---|---|
| `item` | `of` (a request, command or message id), `value`, `where`, `by`, `reason`, `answer` | `taken_back`, `proposal_result`, `review_result`, receipts (`ack`, Delivered, Declined), the "Answered" bar |
| `read` | `reader`, `read_up_to` (a chat `seq`) | phone read ticks, dm `read` |
| `ticket` | `ticket_view` (full or `light` patch) and `rev` | `text` + `body.ticket_view` |
| `grant` | the grant, new or taken back | the `allow` message and allows.json changes |

### 6.2 Item states and labels
The item's owner (§6.5) is the one place that decides its state: it settles the item with compare-and-set and gives
each state event a `rev` that only grows. Every other place applies events in `rev` order; a missing `rev` means
"ask the owner for the current state" (`ms_fold` `gap`). Values only move forward:

`open → read → answered | allowed | refused | expired | taken_back`; `allowed → started → finished | failed`;
`allowed → expired | taken_back` (before the start).

**Settled** = answered, allowed, refused, expired or taken back: the request or command is decided. The first settled
value wins at the owner; a later one is refused with `409 already_answered` (or `already_decided`) and where it was
settled. After `allowed` only the run goes on (`started`, `finished`, `failed`), or it ends before the start
(`expired`, `taken_back`). An answer counts only from a listed respondent signed in as themself, with an option of
that request (own words only where `free_text` is on), while it is open and not expired (`ms_answer`). Views show:

| value | Label |
|---|---|
| answered | "Answered in the workspace" / "Answered on the phone" / "Answered in another workspace" |
| allowed / refused | "Allowed …" / "Not allowed …" with the same place words |
| expired, taken_back | "No longer needed" (with the reason under it when there is one) |
| started / finished / failed | "Started" / "Finished" / "Failed" |

`where`: `workspace` (dashboard or CLI), `phone`, `other_workspace`, `orch` (orch itself, e.g. a helper moved on).

When a helper moves on (its question no longer matters, the ticket closed, a newer question replaced it), orch sends
`item` `expired` or `taken_back` for every open request of that ticket, to every place the request went. An answer in
the dashboard sends `answered` with `where: workspace` to the phones; a phone answer reaches the dashboard the same
way. Nothing stays open or unread on one side that is done on the other.

### 6.3 Read marks
One mark per person per chat: `read_up_to` = the highest `seq` they saw. Only the person themself sets it (from the
sign-in), never past the chat's last `seq`. Marks only grow; the highest wins in any order (`ms_read`). Reading on the phone clears unread in the dashboard and back. A workspace member's read mark is not
sent (workspaces do not "read").

A ticket chat a workspace hosts (ORCH-2596): `chat` = `c_` + the first 16 hex characters of SHA-256 of
`"<workspace id>/<ticket id>"` (the same on every side that knows both), `seq` n = the n-th chat line of the ticket in
the order written, so `read_up_to` = the number of chat lines read. The workspace sends its person's dashboard mark to
`phones` with `reader: "human:workspace"` (a phone takes it as its own person's) once it grew; a phone's mark moves the
dashboard's forward, never back and never past the last line. The workspace lists
`msg: {versions: [1, 2], actions: [open_chat, make_ticket, start_ticket]}` (ORCH-2622, ORCH-2678: it reads `state`,
these three commands and their decisions as v2; every other kind reaches it as v1). Phones and relays that answer `422` (they read only
v1) get no mark for an hour; the newest one goes after that.

**Acting is reading (ORCH-3018).** When the person answers a question or writes a line in a chat (phone, dashboard,
CLI), their mark moves up to that point: up to the question (its `asked_at`) or up to and with their own line, never
past it, so what came after stays unread. The workspace sends the grown mark as above; a phone marks its own copy at
once. A helper's or a webhook's action reads nothing. A ticket's group chat is the same chat: a phone takes the mark for
both and sends one when it read the group to the end. A phone removes the delivered notifications a mark covers (same
workspace and ticket, delivered at or before the mark), never a later one. In a ticket chat only what needs the person
counts as unread: a question, request or command, a result, an answer to their message, a person's or another
workspace's line; a helper's own progress line does not (the dashboard since ORCH-2440, the phone since ORCH-3018).
A newer helper message never marks older ones read.

**§12.6 after the cut-over:** one mark per (reader, chat), the reader from the sign-in (a device's person, or the
workspace's own `human:workspace`), sent once; the relay fans it out. A mark never moves another reader's mark.

### 6.4 Retries never act twice
The receiver keeps one execution record per (sender, command id), written before anything is done: received →
waiting for Allow → allowed → started → finished / failed / refused. The same key again (a retry, a second device)
returns the existing record; the same key with another `params_sha256` is a conflict (`ms_runs`). A record left at
`started` by a crash becomes `failed` ("Interrupted") and is never run again by itself; outside side effects are not
promised exactly once. Answers and decisions name the exact `reply_to` and are accepted once.
Delivery, decision, start and result are separate states, never all "answers" (challenge point 5).

### 6.5 Who sends state
Who may write which state (`ms_state_writer`); the relay checks it (as it checks `taken_back` and `review_result`
today) and the receivers check it again:

| subtype | Writer |
|---|---|
| `item` of a request | the workspace that sent the request (a phone or another workspace answers; the owner settles) |
| `item` of a command | the command's target workspace (the sender can never mark its own command allowed or finished); allowed or refused only with the person's decision or a fitting grant on record |
| `read` | the person themself, from their phone or dashboard sign-in |
| `grant` | the receiving workspace of the grant; a new grant only with the person's Always decision it came from (same person), a Take back only of a grant on record, by a person who may decide there, as that person's recorded Take back. **From a phone** (ORCH-2622): only a Take back request to that workspace (`taken_back_at` set, a grant the workspace told its phones about); the workspace takes it back itself when the phone is paired and its person may decide there, then sends its own `grant` state. A phone never gives an Always with a `grant` state |
| `ticket` | the ticket's owner, as the receiver's own record of that ticket says (never the owner named in the message) |

State read from an older message (§7.4) passes the same writer check before any view or fold uses it.

The owner sends each change to every place the item went: `phones` (and so every phone of the person), the chat's
host (who fans it out to members, as chat-groups.md), and its own dashboard (local).

**Replaced by §12.2 and §12.3** (owner 2 Dec 2026): the owner sends each state **once** to `person` or the chat and
the relay fans it out to every place the item went. The relay itself writes the state of a device's answer or
decision at once (`relay` envelope field), and the owner checks it again and confirms or overrides with a higher
`rev`. The writer table above stays: it says whose state the owner's is.

### 6.6 Ticket snapshots
`state` `ticket` keeps today's semantics: a full snapshot replaces, a `light` patch overlays only title, status,
started, running, summary, agent and updated_at; `rev` only grows and an older `rev` is dropped; a gap asks for a full
snapshot. 16 KiB cap as today.

## 7. Versions and adapters

> **Replaced by §12 at the cut-over (S10, D2).** There is no v1 after it: no version agreement, no `ms_down` or
> `ms_up`, no `needs_update`, no rollout by version. This section stays only until the cut-over release (§12.9).

### 7.1 Version field
`schema: "orch.msg/2"`. v1 (`orch.msg/1`) stays valid. A later breaking change is `orch.msg/3`; added optional fields
stay in v2.

### 7.2 Agreeing on a version
Each workspace and phone tells the relay what it reads: `msg: {versions: [1, 2], actions: ["message", …]}` on
`PATCH /v1/me` (workspace) and in the phone's sign-in (`POST /v1/phone/pair`, later `PATCH /v1/phone/settings`;
relay-api.md "Phones read v2"). The relay keeps it and hands it out with refresh (members, phones). Senders send v2 only to receivers that read v2; the relay translates for older receivers (§7.3); a command
the receiver does not list is not offered (the sender's card says "Fernscout needs an update for this").

### 7.3 v2 to v1 (`ms_down`)
| v2 | v1 sent to an older phone or workspace |
|---|---|
| message note, result, digest, receipt, update, file | `text`: `text` = summary + blank line + details + one line per attachment ("Attachment: order.pdf", "Link: name url"); result → `update.kind: result`, digest → `note`, receipt → `ack` |
| request question / review / pick | `question`: `text` = summary + details, `options` = labels, `recommended`; only when it has a ticket and a `question_id`, only the owner answers, no expiry, no option files and no two equal labels; otherwise not sent. The sender keeps the label-to-option map and reads the v1 answer back through it |
| message answer | `answer`: `answer` = text, else the option's `label` |
| command make_ticket | `delegate` (`title`, `text` = task) |
| command start_ticket (new ticket) | `start` (`key` = `ms-` + the command id without `m_`, unique per command, so no v1 permanent allow matches it and the old side asks its person) |
| command with `expires_at`, start_ticket on an existing ticket, open_chat | not sent |
| message decision | not translated: the receiver's own allow path sends the v1 `allow` with its token (local-files.md) |
| state item answered / expired / taken_back to `phones` | `text` + `taken_back` (`Taken back: Answered in the workspace`) |
| state read, grant, item to a workspace | not sent (older sides keep today's behaviour) |
| state ticket | `text` + `body.ticket_view` + `update` note (as today) |

A v1 receiver of a `delegate` or `start` applies its own Allow (allows.json, once per message or permanent per
kind and key); the v2 promises of §5.3 to §5.5 (hash-bound Allow, scoped grants, Take back) hold only between v2
sides. That is why expiring commands and commands on an existing ticket are not sent down.

The translation keeps `id`, `reply_to`, `ticket` (+`key`) and `created_at`, so a reply to the old copy reaches the
new message.

### 7.4 v1 to v2 (`ms_up`)
Every v1 message is read as v2 for views and the router: `text` → message note/update with the first-line summary
(§4.3); `text` + `taken_back` → state item taken_back and `text` + `ticket_view` → state ticket, both only from the ticket's
owner (else dropped; `rev` = arrival order of that sender on the relay);
`file` → message file; `question` → request (option ids from the labels, made unique by position); `answer` →
message answer (own words; the asker maps the label back); `delegate` → command make_ticket; `start` → command
start_ticket (the hash is computed on arrival); `allow` → state item allowed, only from the workspace the asked-for delegate or start went to (else dropped); group events → state or message by
their kind; `webhook` → message note with `via.by: webhook` and the call in `body.webhook`; `control` stays a relay
control, not a chat item.

### 7.5 Rollout order
1. Contract (this ticket). 2. Relay (ORCH-2536): store and check v2, translate down, grants, verified webhooks in,
`state` routing; v1 keeps working. 3. Workspace and dashboard chat (ORCH-2538) and the router (ORCH-2575) read v2 via
`ms_up`, write v2. 4. Phone app (ORCH-2537) reads and writes v2. 5. When every member and phone lists v2 for 30 days,
v1 sending can be turned off per relay. Mixed-version flows are tested at every step (v1 phone + v2 workspace, v2
phone + v1 workspace, group with both).

## 8. Every message type today and where it goes

| Today (orch.msg/1 or local) | v2 |
|---|---|
| `text` plain | message note |
| `text` + `update` result / failure / stopped / question | message result / update (`body.update` kept) |
| `text` + `update` ack / working / note | message update (the Started receipt for a phone text stays an update with `reply_to`) |
| `text` + `ticket_view` (full, light) | state ticket |
| `text` + `taken_back` | state item taken_back / expired |
| `text` + `proposal_result` | state item answered on the proposal (with `reason`), plus a message note "Ticket made: KEY" when made |
| `text` + `review_result` | state item answered with `reason` |
| `text` + `tool_alert` | message update (`body.tool_alert` kept), pushed as today |
| `text` + `speak` | `speak` kept in `body`; read-aloud uses the summary |
| `text` + `team` (phone Add / @) | `mentions` (+ command open_chat for Add) |
| `text` + `general` / `human_review` | chat = the workspace's General chat; `human_review` kept in `body` |
| `text` + `feedback` | message note from the phone with `body.feedback` kept |
| phone send | message note (or command when the phone starts a ticket) |
| `file` | message file |
| `question` (`q<n>`, review card, digest) | request question / pick (card kept in `body`) |
| `question` review (`review-<n>`) | request review |
| `question` proposal make_ticket | request question from the General helper ("Make a ticket? Yes / No") |
| `question` allow (group `allow_question`) | the command's card (no separate question) |
| `answer` (workspace, phone, subscriber) | message answer (+ state item answered) |
| `delegate` | command make_ticket |
| `start` | command start_ticket |
| `allow` | v2 sides send a message decision (+ state grant for Always); an arriving v1 `allow` reads as state item allowed |
| hand-over receipts and results (Delivered, Declined, Finished, Not started) | Delivered: no state change; Declined: state item refused; Finished / Not started: state item finished / failed (after allowed and started) |
| workspace dm receipt `Read` (ORCH-3017, relay-api.md "Receipts between workspaces") and a reply's `reply_to` | `Read` → state read of the dm chat (reader `human:workspace`); a reply → state item answered on the message it names |
| `control` (mobile mode off) | unchanged relay control, not a chat item |
| `refresh-hint` | unchanged, relay only |
| `webhook` | message note with `via.by: webhook` (payload in `body`) |
| subscriber events | unchanged read view, now fed by summaries and state |
| group `body.group`, `group_event`, `task`, `seen`, `leave`, `shared_*` | chat with host `seq`; group events → state item or message note; `seen` → state read; `task` → command + its item state |
| dashboard Chat day file (`.orch/chat/<day>.json`) | the workspace's General chat, items in v2 shape |
| dashboard dm threads (`.orch/chat/dm/<ws>.json`) | one chat per workspace pair, items in v2 shape, `read` → state read |
| `mac`, `mac_result`, `mac_check` (ORCH-4450: a workspace and a person's Mac) | no chat item: their own rows, never in a feed (§13) |

## 9. Shared view rules (phone and dashboard)
- Same chat ids, items, order (`seq`), members, read and item state in both; only density differs (phone: summary,
  6-line preview; dashboard: list, chat and info side by side, 12-line preview, details in the right pane on wide
  screens).
- One button component: filled primary, outlined secondary, **No** always present; **Always** sits behind **More…**
  and states its scope. After the decision the buttons go and the item's label shows (§6.2).
- One fold label: **Details**. One provenance line per item. Reply on long-press.
- Ticket keys and pull request numbers are chips in the dashboard; on the phone they sit in the item's footer only.
- Chat info: members, "Who may do what here" with Take back, then Media, Files and
  Links from `attachments`.

## 10. Challenge points and where they are taken in

| Challenge point | Where |
|---|---|
| 1 one envelope ≠ one permission | §5.1, `ms_authorize` |
| 2 `from`/`to`/ticket not trusted | §3.2, §3.3, §6.5 |
| 3 consent bound to the exact command | §5.3, §5.4, `ms_decide` |
| 4 scoped Always and Take back | §5.5 |
| 5 retries, two devices | §3.1, §6.2, §6.4, `ms_runs` |
| 6 webhooks in and out | §5.8 |
| 7 typed kinds and lifecycle | §1, §6.1 |
| 8 versions and adapters | §7 |
| 9 ticket snapshots stay state | §6.6 |
| 10 one hard summary rule | §4.1, §4.3 |
| 11 summaries are claims | §4.2 |
| 12 attachments are ids, not bearer links | §4.5 |
| 13 same interaction rules in both views | §9 |
| 14 chats independent of tickets | §3.3 |
| Round 2: "please tell X" without buttons | §5.10 |
| Round 2: one button vocabulary, Always scoped | §5.5, §9 |
| Round 2: one private-link sentence | §4.5 |
| Round 2: one source for counts | §4.5 |
| Round 2: dead end "not allowed" for the owner | §5.7 |
| Round 2: money as its own permission | §5.6 |
| Round 2: one request in one chat, cleared everywhere | §6.2 |
| Round 2: language | §4.2 |

### Outside review of this contract (OpenAI credit, 30 Nov 2026)
| Point | Done |
|---|---|
| decision by any `human:` name | §5.4: signed-in person who may decide for the target (`ms_decide` deciders) |
| state writes without their own rule | §6.5 writer table, `ms_state_writer`, relay refuses others |
| Always scope not checked against the command | §5.5, `ms_grant_covers`; unknown scope never matches |
| Take back has no barrier, `taken_back` is final | §5.5: one lock for decide, take back and start; queued work expires, the sender sends again |
| commands and option files skip the files rule | §4.5, §5.1, `ms_actions`, `ms_file_refs_ok` |
| a known reply id routes into a ticket | §3.5 rule 4 needs an open ticket and a connected sender |
| command downgrade loses the consent model | §7.3: no down-translation of expiring commands or commands on an existing ticket; v1 receivers ask with their own Allow; per-command start key |
| idempotency only by id | §6.4: (sender, id), record before acting, crash = Interrupted |
| answer acceptance incomplete | §6.2, `ms_answer` (respondents, options, free text, expiry, phone retry id) |
| arrival-order folding | §6.2: the owner sequences with `rev`; gaps ask for the state |
| task mentions as host-made commands | §5.9: the one who mentions sends the command with their own rights |
| read marks unbounded | §6.3: only by the person, never past the last `seq` |
| translations missing (snapshot, file, allow, webhook) | §7.3, §7.4 and their cases |
| request translation loses identities | §7.3 conditions, label map at the sender; §7.4 unique ids |
| schema too loose, character instead of byte caps | per-subtype required and forbidden payloads in the schema; `ms_limits` |
| over-built: decisions by chat words | cut (§5.4) |
| over-built: the "please tell" word check | kept as a hint, never a block: the owner's round 2 review asked for it (§5.10) |

The `ms_*` functions model the rules; durable, atomic records are the relay's and workspace's part (ORCH-2536).

## 11. What each ticket builds on this

The relay standardization (epic ORCH-2826) builds on §12: the relay (feed, live stream, settle, fan-out, browser
keys, subscriber events, cut-over), the workspace (one send path, re-check, no Mobile mode), the phone and the
browser app (`/v1/feed`, device keys) and the e2e scenarios MSG-I to MSG-L. The list below is the earlier v2 work;
its v1 parts (§7.2, §7.3, `phones`) end at the cut-over.
- **ORCH-2536 relay**: store and check v2 (§3, §3.6, §4.1), per-action pair rules (§5.1), `via` and sender checks,
  params hash, verified webhooks in (§5.8), `state` routing and checks (§6.5), first-answer-wins for decisions,
  `client_id` compare, version list and down-translation (§7.2, §7.3), phone commands (§5.7).
- **ORCH-2575 router**: §3.5 on top of `ms_up`; "may open new requests here" = a grant for `make_ticket`.
- **ORCH-2538 dashboard chat**: §8 stores moved onto v2 items, §6 both ways, §9, Always list and Take back (§5.5).
- **ORCH-2537 phone app**: §4, §6, §9, command cards and Allow this phone (§5.7), @ picker (§5.9).

## 12. Relay fan-out (owner 2 Dec 2026)

Owner decisions D1 to D8 of 2 Dec 2026 (epic ORCH-2826, this part ORCH-2828). A workspace sends each item **once**,
to a person, a chat or a workspace. The relay stores it once and hands the same item, and every later state of it,
to every device (phones and the browser app), subscriber, dashboard and workspace that should see it. It replaces
"the owner sends each change to every place" (§6.5), phone targets (`ph_…`, `phones`), Mobile mode, the v1 format
and its adapters (§7). Model: `ms_*` functions of §12.10, vectors `vectors/message-standard-fanout-v1.json`.

Until the cut-over (§12.9) the old paths keep working next to the new ones. After it, this section wins wherever
an earlier section says otherwise.

### 12.1 Addressing

| `to` | Who gets it |
|---|---|
| `ws_…` | That workspace's inbox (as today). A command's card also shows on that workspace's devices; a device's own write (answer, decision, read) also shows on the other devices of that workspace. |
| `person` | The person of the sending workspace: every device paired with that workspace (phones and browsers), every subscriber whose scope has that workspace, and the workspace's own dashboard (it has the item already). No inbox. |
| `c_…` (= `chat`) | A group chat. From its host: every other member's inbox, the devices and subscribers of every member. From a member that is not the host: only the host's inbox; the host gives the `seq` and sends it on as the host (D6, chat-groups.md model B). |

- Only a workspace sends to `person` or a chat. A device or a webhook sends only to one workspace (`ms_cutover`).
- `ph_…` and `phones` are no targets any more. Pair, push setup, sign-out and settings stay device API calls, not
  messages.
- One relay serves one owner, so `person` needs no id. A person id (`p_…`) may come later; it is not part of this
  contract.
- **Group chats are hosted by the ticket's workspace (D6).** The host tells the relay the members:
  `PUT /v1/chats/<chat>` (relay-api.md). Only the workspace the chat id is made from (§6.3: `c_` + SHA-256 of
  `"<host>/<ticket>"`) may do it; the host is a member; 2 to 8 members; each one connected with the host by `talk`
  both ways (`ms_chat_register`). A non-member's item to the chat is refused (`403`).
- The relay also knows each workspace's own chats (the `chat` of rows it stored for that workspace). A chat the
  relay does not know at all is refused where it matters (read marks, §12.6).

### 12.2 Store once, one feed

- One stored row per message. Fan-out is a **read view**, never copies (`ms_fanout_targets`).
- **State goes where the item went.** A `state` `item` reaches every inbox, device and subscriber that got the item,
  the item's sending workspace, and every member of its group chat. A `read` mark reaches the conversation: the
  workspace, its devices and subscribers (and the members of a group chat). The writer's own inbox is left out; a
  state the relay wrote (§12.3) also goes to the owner's inbox.
- An Always (`state` `grant`) goes to devices and inboxes, never to subscribers.
- **One device feed** for phones and the browser app: `GET /v1/feed?after=&limit=` and the live stream
  `GET /v1/feed/live` (relay-api.md). A device sees the rows it is a target of, oldest first in store order, filtered
  by its workspace list as it is at read time, only rows stored since it was paired (`ms_feed`). The cursor is the
  relay's store position, never a time.
- Workspaces keep `/v1/inbox` and ack, for items to them, their chats, and the state of items they own or are in.

### 12.3 Relay-written state (D1)

A device answers a request or decides a command (Allow once / Always / No). It signs the write with its own key
(§12.5). The relay then:

1. Checks the device's signature with the key it stored at pairing, the pair rule (the item's owner is on the
   device's list), `client_id`, and the §5 and §6.2 rules (`ms_answer`, `ms_decide`: a listed respondent, an option
   of that request, the command's `params_sha256`, open, not expired). `by` is the device's person
   (`human:<device id>`), set from the sign-in.
2. **Settles at once** with compare-and-set on its item state. The first settled value wins. A later one gets
   `409 already_answered` / `409 already_decided` with the settled `value`, `where` and `at`. The same `client_id`
   with the same content gets the first result again (`duplicate: true`); other content gets `409`
   (`ms_relay_settle`).
3. Writes one `state` `item` with the next `rev`, `where` = the device kind (`phone` or `browser`), `by` and `at`,
   and fans it out (§12.2). `from` is the item's owner, because it is the owner's item; the relay's part is told only
   by **`relay: {settled: true, at}`**, an envelope field the relay adds on delivery, outside any sender's signed
   bytes.
4. Hands the signed answer or decision to the owner's inbox.

**No sender may write `relay`.** The relay refuses a message that carries `relay` (or `via`) from any sender,
workspace, device or webhook, with `422`, before any other check (`ms_ingress`). Views trust `relay` only on what the
relay delivered.

**The owner checks again before it acts** (`ms_owner_recheck`). The owning workspace takes the signed answer or
decision from its inbox and checks the signature against the device key **it** accepted (§12.5), the person
(a decider for a command, a respondent for a request) and its own state. An Allow runs nothing without this check.

| Owner's check | It sends |
|---|---|
| Agrees | the same value as owner state, `rev` above every rev it saw, and acts (answer read, command run) |
| Settled here first (dashboard answer, Take back, the helper moved on) | its own value, higher `rev`; it does not act |
| Key not accepted here, or the signature fails | `refused` (command) / `expired` (request), `where: orch`, reason "Could not check who answered" |
| The person may not decide or answer here | the same, reason "The workspace did not accept it"; for an answer the people list refused, followed by why and who can change it (": this browser is not tied to a person yet; the owner ties it in Settings, People."), 200 characters at most |

The relay fans the owner's state out like any state. A workspace that is offline when the device answers finds the
answer in its inbox on reconnect, checks and acts or overrides then. The relay has settled and fanned out meanwhile.

The owning workspace still writes `started`, `finished`, `failed`, `expired`, `taken_back` (helper moved on), `ticket`
snapshots and `grant` states. It sends each **once**, to `person` or the chat; the relay fans it out.

### 12.4 Relay and owner state together

`ms_fold_relay` folds the events of one item:

- Order by `rev`; at the same `rev` the owner's event counts after the relay's. A missing rev = `gap`: ask the owner.
- The relay only moves a value forward (§6.2) and never over a settled value.
- The owner moves forward, confirms the relay's value, or **overrides** it with another settled or run value. It
  never moves back to `open` or `read`.
- Views add "· from the relay" to the label ("Allowed in the browser · from the relay") until the owner's event is
  applied. Only the `relay` envelope field makes an event the relay's.

### 12.5 Device keys (D4)

- Phones and the browser app are **devices** with a `ph_…` id. Both make an Ed25519 key at pairing: the phone with
  CryptoKit (relay-api.md "Signing key of a phone"), the browser with WebCrypto, `extractable: false`, kept in
  IndexedDB. The public half goes with `POST /v1/phone/pair` (`public_key`).
- The key is set **only by pairing**. A bad key refuses the pairing and the code stays unused. Pairing without a key
  gives a device that reads but never answers, decides or marks. No other route sets a key (`ms_device_key`).
- Every device write (answer, decision, read mark, Take back, command) carries the msgsig.md envelope, purpose `msg`,
  made with that device's own key. Without a key → `403`; wrong key or signature → `422` (`ms_device_write`).
- The browser follows the phone's rules in full: it **may decide everything** (Allow once, Always, No) and answer.
- The owning workspace accepts a device once, by its fingerprint, as for phones today. Its re-check (§12.3) uses
  only keys it accepted.

### 12.6 Read marks

- **One mark per (reader, chat).** The reader comes from the sign-in, never from the message (`ms_reader`):
  - a device → its person, `human:<device id>`; a `state.reader` the device wrote is ignored;
  - a workspace → its own dashboard, `<ws id>/human:workspace`; the message must say `reader: "human:workspace"`,
    anything else is refused.
- A write moves only its own reader's mark. It never moves another reader's mark, another device's or another
  member's dashboard (`ms_read_marks`).
- The chat must be one the relay knows: a group chat the device's workspace or the writing workspace is a member
  of, or that workspace's own chat. Unknown chat → refused; someone else's chat → refused.
- The relay keeps the highest mark, never past the chat's last `seq` (`422` beyond it), and fans out a `state`
  `read` only when the mark grew.
- Each view shows "read" for its person from the highest mark of that person's devices and dashboard (one relay =
  one owner). That is a view rule; the stored marks stay one per reader.

### 12.7 Subscriber events (D5)

The old event types (`type: text`, `question`, …, `subscriber-event.schema.json`) are removed at the cut-over; no
`v: 1` stream is kept. An event is the stored `orch.msg/2` item, reduced (`ms_sub_event`):

```json
{"id": "m_…", "workspace": {"id": "ws_…", "name": "orch-dev"},
 "message": {"schema": "orch.msg/2", "id": "m_…", "from": "ws_…", "to": "person", "chat": "c_…", "ticket": {…},
             "reply_to": "m_…", "created_at": "…Z", "seq": 7, "kind": "request", "subtype": "question",
             "summary": "Plan ready. Start work?", "via": {…}, "relay": {…}, "state": {…}}}
```

| Item | In the event |
|---|---|
| message, request, command | ids, links, kind, subtype, summary, `via`. Never details, attachments, options, task or `body` |
| `state` `item` | `of`, `value`, `where`, `rev`, `at`, and the item's `relay` field when the relay wrote it. Never `by`, the answer or the reason |
| `state` `read` | `reader`, `read_up_to`, `at` |
| `state` `ticket` | `ticket_view.title`, `ticket_view.status`, `rev`, `at` |
| `state` `grant` | no event |

- Scope: everything a workspace in the subscriber's scope sent to `person` or to a chat, not only what went to phones.
  Never workspace-to-workspace items.
- The subscriber's switches stay: Questions (requests and their state), Updates (updates, receipts, ticket state),
  Results (results, digests).
- Signed with HMAC and summaries secret-scanned, as today.

### 12.8 Workspace: one send path, no Mobile mode (D3)

- One send path: build the `orch.msg/2` envelope, sign it, `POST /v1/messages` with `to` = `person`, the chat or a
  workspace. The workspace never picks phone, browser or webhook.
- **Mobile mode is removed** (CLI, dashboard setting, docs, the relay `control` message). Every item goes to all
  devices; the person mutes on the phone.
- The workspace reads relay-written state from its inbox, checks signed answers and decisions before it acts (§12.3)
  and sends owner state once.

### 12.9 No v1 (D2) and the cut-over

- New paths come first, added next to the old ones, so develop keeps working against the production relay.
- **Cut-over (S10)** removes every v1 path in one set: the relay (v1 envelopes, `ms_down`/`ms_up` adapters,
  `/v1/phone/questions|items|updates|messages|send`, v1 subscriber events, `needs_update`, the `phones`/`ph_…`
  targets, Mobile mode), the workspace (v1 send and receive), the phone and the browser app (old routes). Then one
  release on one day: relay deploy, every workspace `orch update`, TestFlight.
- After the cut-over the relay takes only `orch.msg/2` (`ms_cutover`, `ms_ingress`):

| Sent | Answer |
|---|---|
| `schema: "orch.msg/1"` (any v1 envelope) | `422 old_format` ("Update orch: this relay takes only the new message format.") |
| `to: "phones"` or `to: "ph_…"` | `422 invalid` ("Send to person instead.") |
| `to` a chat id other than `chat` | `422 invalid` |
| a device or webhook to `person` or a chat | `422 invalid` |
| `relay` or `via` from any sender | `422 invalid` |
| an old route (`/v1/phone/questions`, …) | `410 gone` |

- Stored v1 rows are never deleted (D7). The relay job either keeps them as read-only history or migrates them once
  to v2 rows after a backup, and says which in its PR.
- **Status (3 Dec 2026, ORCH-2836 part 1):** the relay always serves `fanout` (no switch), pushes the person's phones
  for items to `person` or a chat, and Mobile mode is gone (`410`). Still to do in part 2, in this order: the phone
  app and the browser app read and write only the feed; then the old phone routes answer `410`, `phones`/`ph_…`
  answer `422`, the workspace drops its `serves` check and v1 builders for devices, subscribers take only format 2;
  then workspace-to-workspace items move to v2 both ways, and only then v1 envelopes get `422 old_format`, the
  adapters go and the relay says `v2_only` (MSG-L).

### 12.11 The host numbers its chat items (ORCH-3186)

§3.4 says the host gives each chat item a `seq`. For the items a workspace sends to `person` it is the host of the
chat (its General chat, its ticket chats), so it numbers them itself; the relay never adds a `seq`.

- **Which items:** `message`, `request` and `command` items to `person`. `state` (read marks, item state, ticket
  snapshots) takes no `seq`: it is no line of the chat.
- **The number (`ms_next_seq`):** one sequence per chat, kept by the workspace: the last `seq` it gave in that chat
  plus one. In a ticket chat it is never below the ticket's chat lines at send time (§6.3: `seq` n = the n-th line),
  so a dashboard mark in lines names a `seq` the relay knows. A retry sends the same bytes with the same `seq`.
- **Outside the envelope bytes:** the envelope (msgsig.md) covers the item without `seq`; `seq` is added on top,
  like `via` and `relay` (§3.2). Every receiver already compares the envelope bytes with the item minus those fields.
- **The relay (`ms_host_seq`)** takes a `seq` on top of the envelope bytes only when the rest is exactly what the
  envelope covers, the item is a `message`, `request` or `command`, `to` is `person` (or the chat, from that chat's host),
  and `seq` is a whole number from 1 to 2^53-1. Anything else is `422`. It stores the `seq` with the row; the chat's
  last `seq` is the highest one its own workspaces gave (§12.6), so a device's read mark up to it is taken.
- **Older parts keep working:** the relay says `chat_seq` in `serves` (relay-api.md); a workspace adds `seq` only
  then (an older relay compares the envelope bytes exactly and would refuse it). An item without `seq` (an older
  workspace) still shows; it is never counted as unread and takes no read mark. An older phone ignores `seq`.

### 12.10 What this replaces, and the model

| Earlier | After the cut-over |
|---|---|
| §3 `to` a phone or `phones` | §12.1 `to` a workspace, `person` or the chat |
| §3.3 "Not on a phone yet" | the item is in the person's feed; a device that never pairs simply never reads it |
| §5.7 phone writes | same rights, now for every device (phone and browser), signed (§12.5) |
| §5.8 Out | §12.7 |
| §6.3 read marks to `phones` | §12.6 |
| §6.5 last paragraph (send to every place) | §12.2, §12.3 (send once; the relay fans out) |
| §7 versions and adapters | removed (§12.9) |
| relay-api.md Mobile mode, `/v1/phone/items` and the v1 phone routes | `/v1/feed`, `/v1/feed/live` (relay-api.md "Relay fan-out") |

| Function | Rule |
|---|---|
| `ms_ingress` | sender-set `relay`/`via` refused, then the cut-over |
| `ms_cutover` | v2 only; targets per sender |
| `ms_chat_register` | the host registers its group chat (D6) |
| `ms_fanout_targets` | inboxes, device feeds and subscribers of one stored row |
| `ms_feed` | one device's feed, cursor, limit, since pairing |
| `ms_device_key`, `ms_device_write` | key only by pairing; every device write signed by its own key |
| `ms_relay_settle` | first settled wins, `409`, retries, `rev`, the `relay` field |
| `ms_owner_recheck` | the owner checks again, confirms or overrides with a higher `rev` |
| `ms_fold_relay` | relay and owner state together, "from the relay" label |
| `ms_reader`, `ms_read_marks` | one mark per (reader, chat), only grows, never past the last `seq` |
| `ms_next_seq`, `ms_host_seq` | the host numbers its items to `person`, outside the envelope bytes; the relay keeps the number (§12.11) |
| `ms_sub_event` | the reduced subscriber event |

## 13. `mac` messages: a workspace and a person's Mac (ORCH-4450)

Design: ORCH-4449 (`companion-mac-design-note`, §3 and §4). The routes, auth, reach rules and limits are in relay-api.md
"A person's Mac"; the signatures in msgsig.md "Version 2"; the sealing and the key check in crypto.md §4. This section
is the **message**: what is sent, by whom, what each side checks. Where a rule here and the relay's code differ, the
code is the contract (it is tested in `relay/tests/mac.rs`).

### 13.1 Not a chat item

`mac` is a message class of its own next to `message | request | command | state`. It goes from **one workspace to one
Mac** (`to: "ph_…"` of a `computer` device) or back. It has no `chat`, no `seq`, no `summary`, no fan-out, no subscriber
event and no phone push, and it is never in the feed (`/v1/feed`). The relay stores it in its own table (`mac_msgs`),
never with the chat rows, and deletes the row when it is done and after 24 h at the latest.

| Type | From, to | Signed with | What |
|---|---|---|---|
| `mac` | workspace → Mac | the workspace's Ed25519 key (`sig_v` 1, purpose `msg`) | a request: one action |
| `mac_result` | Mac → workspace | the Mac's P-256 sign key (`sig_v` 2, purpose `msg`) | the answer to one request |
| `mac_check` | Mac → workspace | as `mac_result` | one step of the key check (§13.6) |
| (not a message) | relay → workspace | not signed | the relay's `not_delivered` hint (§13.4) |

- **Senders.** Only workspaces send requests, only `computer` devices send results and checks. Each goes on its own
  routes with its own auth (relay-api.md), so a phone, a browser or the wrong kind of device is `401` there; a
  signed `from` that is not the caller is `403 wrong_sender`. A `computer` device never receives a `person` item, never answers questions, never decides commands (§12).
- **What came from the Mac stays on the workspace.** Results, files and text from a Mac are marked "from This Mac" on
  the ticket. orch never sends them through the relay again: not in a ticket snapshot or a proof file for the phone,
  not in a chat, a feed item, a subscriber event, nor a message to another workspace. The phone and the chats show "Screenshot
  from your Mac, kept on the workspace" with a link to the dashboard. Without this rule the sealing would cover one
  hop only. A helper that quotes such text in a chat message is the same case as a helper that quotes a mail: the
  secret scan runs, and the helper rule says not to (data from the Mac is never sent on without the person asking).
  The workspace side builds this (ORCH-4452); the relay cannot see it.

### 13.2 Ids and what the relay reads

Ids are a prefix and 26 Crockford base32 characters (`0123456789ABCDEFGHJKMNPQRSTVWXYZ`, capital letters; the sender
uses 128 random bits, the relay checks only the 26 characters): request `mq_`, result `ma_`, check step `mk_`, round `kr_`, the relay's
own `not_delivered` row `mr_` (that one is a plain id and not checked). The device is `ph_` + 10, the workspace `ws_` + 10.

The signed bytes of a **request** (strict reading, msgsig.md; exactly these fields, no others):

```json
{"v": 1, "id": "mq_…", "from": "ws_…", "to": "ph_…", "type": "mac", "action": "mac.screenshot",
 "created_ms": 1766236800000, "expires_ms": 1766236920000,
 "sealed": {"inline": "<base64url>"} | {"blob_id": "b_…", "size": 123, "sha256": "<64 hex>"}}
```

- `expires_ms` is required, after `created_ms` and at most `created_ms + 120000` (2 minutes).
- `sealed` is one of two shapes (`crypto.md` §4.1): `inline` = the base64url of the sealed bytes (`OMS1` ‖ …), for a
  plaintext up to 64 KB; or a file already uploaded by the sender (`POST /v1/mac/blobs`, answer `{blob_id, size,
  sha256}`; `size` and `sha256` are of the **sealed** bytes), for a plaintext up to 25 MB. The outer signature covers
  `sealed`, so nothing can be swapped without breaking it. The relay checks only the size and the `OMS1` start.
- `action` is one of the names in §13.3. Anything else is `422 bad_field`.

What the Mac opens (the **sealed plaintext** of a request, strict JSON, then the file bytes if any):
`{"v": 1, "ticket": {"id": "t_…", "title": "…"}, "run": "r_…", "args": {…}}`. The id, sender, addressee and action
are bound by the sealing (`info`, crypto.md) and by the outer signature, so they are not repeated inside. `ticket` and
`run` are filled in by orch from the helper's own run, never from the helper's arguments (ORCH-4452). A request the
person makes in the workspace's terminal has `run: ""`; `mac.check` and `mac.cancel` have `ticket: {"id": "", "title": ""}`.

### 13.3 Actions and permissions

One permission per action, as §5.1. **The relay** checks reach (relay-api.md: owner, admin switch, This Mac on, ticked
on the Mac) and the limits for every action. **The Mac** checks the person's rule per action (Off / Ask me each time /
Allowed). **The workspace** checks its own second lock before it sends. A helper's request is only an ask.

| Action | Default on the Mac | Args (sealed) | Result (sealed) |
|---|---|---|---|
| `mac.status` | Allowed | – | `{present: "at_mac"\|"away"\|"locked"}` |
| `mac.screenshot` | Ask | `{target: "window"\|"app"\|"display", app?, display?}` (default window) | PNG file |
| `mac.whats_open` | Ask | – | `{front_app, apps: [{name, windows: [title]}], front_tab?: {title, url}}` |
| `mac.open_url` | Ask (Allowed per host the person allowed) | `{url}`, https only, at most 2048 | `{opened: true}` |
| `mac.open_file` | Ask | `{put_id}` (a file put earlier, never in the same request) or `{app}` from the person's list, or `{reveal: {folder, path}}` | `{opened: true}` |
| `mac.files_list` | Ask | `{folder, path?}`; no `folder`: the folders the person picked | `{items: [{name, kind, size, modified}]}`, at most 500; without `folder`: `{items: [{folder: "f_…", name}]}` |
| `mac.files_find` | Ask | `{folder, words}` | `{items: [{path, size}]}`, at most 100 |
| `mac.files_read` | Ask | `{folder, path}` | text up to 64 KB, or the text of a PDF, or a picture file |
| `mac.files_get` | Ask | `{folder, path}` | the file, up to 25 MB |
| `mac.files_put` | Ask | `{name}` + the file, up to 25 MB | `{put_id, path}` (always in Downloads/From orch, quarantine mark set) |
| `mac.clipboard_set` | Ask | `{text}`, up to 64 KB | `{done: true}` |
| `mac.clipboard_get` | Ask | – | text up to 64 KB |
| `mac.tell` | Allowed | `{text, options?}`: `text` up to 500 characters, `options` 2 to 4 | `{answer?}` |
| `mac.cancel` | always | `{request}` | none: ends an open ask card |
| `mac.check` | always | `{round: "kr_…", nw: "<32 bytes, base64url>"}`: the workspace's nonce of the key check (§13.6) | none |

`mac.cancel` and `mac.check` are **not counted** in the relay's request limits (they have their own limit of 20 a minute per pair). `mac.check` needs reach rules 1 to 3 but not the
tick (the key check comes before it); every other action needs all four. The relay checks that the action is on this
list and counts, it never reads args or results. The wave 1 rules for what each action may touch (folders by `f_…` id and
never a typed path, no aliases, the block list, plain documents only for `open_file`, the ask card with no default
button and a 1 s delay, `tell` in a labelled frame, "always for this ticket" as a 7-day grant bound to the workspace's sign key, the
ticket, the action and the exact folder or host; a run that read something from the Mac asks again) are in the design
note §3.2 and are built by ORCH-4451 and ORCH-4452.

### 13.4 Life of a request

- **Two minutes.** A request lives until `expires_ms` unless the Mac **takes** it: the Mac acks (`POST
  /v1/computer/ack`) only after it opened the request. Taking ends the 2 minutes. An ask card then waits at most 5
  minutes for the person, after which the Mac answers `expired` itself (signed). The Mac refuses a request whose clock
  is past `expires_ms` + 30 s or whose `created_ms` is more than 5 minutes ahead. While the Mac is locked Companion
  takes nothing; the request runs out, and the workspace learns "Mac locked" from the signed `mac.status`.
- **`not_delivered` is a hint.** When the Mac has not acked by `expires_ms` (or signed out, was blocked or removed), the
  relay writes a row `{kind: "relay", status: "not_delivered", reply_to: <request id>}` for the workspace. It is written
  by the relay and not signed, so it proves nothing: the Mac may have taken the request a moment before. The
  workspace keeps the request open for a signed result until 10 minutes after sending. The helper is told "Your Mac did
  not answer; it is not known whether it ran" and, for actions that change something (`mac.open_url`, `mac.open_file`,
  `mac.files_put`, `mac.clipboard_set`, `mac.tell`), "do not send it again on your own". A signed result that comes later
  is still taken by the relay and counts.
- **Same id again** at the relay: the same signed bytes → `200 duplicate`; other bytes → `409 replayed` (msgsig.md step 6).
  The Mac keeps every seen `(from, id)` for 24 hours and refuses a seen one. A `mac.cancel` that arrives before its
  request is kept in the same store and applied when the request comes.
- **Retries resend the same bytes.** The sender stores the final signed message (and the sealed file) before the first
  send and resends exactly those bytes, so a retry is a `duplicate`, never a `replayed`. Signing the same bytes again may give
  another signature, and sealing again gives other bytes, so nothing is signed or sealed again for a retry.
- **Files** go with their message and leave with it: the addressee fetches the file **before** it acks, and it is deleted
  when the message is taken (the Mac acks the request, the workspace acks the result), after 24 hours at the latest, or
  after 1 hour when no message names it (relay-api.md "Files").

### 13.5 The result

The signed bytes of a **result** (exactly these fields; the last three optional):

```json
{"v": 1, "id": "ma_…", "from": "ph_…", "to": "ws_…", "type": "mac_result", "reply_to": "mq_…",
 "status": "done" | "refused" | "failed" | "expired" | "cancelled", "created_ms": 1766236800000,
 "decided": "rule" | "once" | "always" | "off", "reason": "<a-z and _, 1 to 40>", "sealed": {…}}
```

- `status`: `done` (it ran), `refused` (the rule or the person said no), `failed` (it was allowed and went wrong),
  `expired` (an ask card ran out), `cancelled` (a `mac.cancel` came first). `decided` says how it was allowed or refused
  (`off` = the rule is Off). `reason` is a short word the workspace may show ("busy", "locked").
- `sealed` (same two shapes as §13.2, sealed to the workspace's current seal key) only with `done` or `failed`
  (a result file goes as a blob). For `refused`, `expired` and `cancelled` it is left out, else `422 bad_field`.
- **One answer per request.** The relay accepts a result only for an open request **from that workspace to that Mac**
  that was not answered yet (`409 no_request` otherwise), from a Mac that passes all four reach rules.
- **The workspace acts on a result only when** the signature verifies with the Mac's sign key it checked (§13.6), `from`
  is that Mac, and `reply_to` is a request it sent to that Mac that is still open. An unsigned `not_delivered`
  never counts as a result.

### 13.6 The key check on the wire

The two 6-digit codes are in crypto.md §4.2. They travel as follows; the Mac sends `mac_check` and the workspace sends a
request with the action `mac.check`, so the relay carries both without knowing more than who and when.

```json
{"v": 1, "id": "mk_…", "from": "ph_…", "to": "ws_…", "type": "mac_check", "round": "kr_…",
 "step": "commit" | "reveal", "value": "<32 bytes, base64url>", "created_ms": 1766236800000}
```

| Step | Message | `value` |
|---|---|---|
| 1 | Mac → workspace `mac_check`, `commit` | the commit: SHA-256 of the transcript prefix (crypto.md §4.2) |
| 2 | workspace → Mac request `mac.check` | in the sealed args: `round` and the workspace's nonce `nw` |
| 3 | Mac → workspace `mac_check`, `reveal` | the Mac's nonce `Nm` |

`mac_check` is not sealed: a commit and a nonce reveal nothing the relay could use (one guess per round, 1 in a
million). It is signed like a result, never acted on unsigned. It needs reach rules 1 to 3 (not the tick) and goes
in the workspace's result list (`kind: "check"`). The relay does not bind a check to a request: the workspace
matches `round`.

### 13.7 What the relay and the standard still leave open

- The relay does not read args, results or files, so it cannot enforce the action rules of §13.3 (folders, hosts, sizes
  of text, how often). The Mac and the workspace do, and the Mac again counts its own limits (a Mac can only lower them).
- The workspace-side durable records (open requests, seen result ids, the check state per Mac) follow §6.4. They have no
  `ms_*` model function yet; `relay/tests/mac.rs` is the executable model of the relay's part.
