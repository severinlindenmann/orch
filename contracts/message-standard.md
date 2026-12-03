# Message standard: one message format for every chat (proposal, v2)

Status: **proposal** for ORCH-2535 (owner approved draft A round 2 on ORCH-2516, 29 Nov 2026). It is the base for
ORCH-2536 (relay), ORCH-2537 (phone app), ORCH-2538 (dashboard chat) and the ORCH-2575 router. The relay part (§11,
ORCH-2536) is built: relay-api.md "Message standard v2". `message.schema.json` (`orch.msg/1`) stays valid and unchanged.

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
person inside its ticket (the ask list, `.orch/ask-when.md`). Chat info shows the row "Spending money: always asks
you".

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
  against its destination; summaries go through the secret scan like every outgoing text.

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

### 6.6 Ticket snapshots
`state` `ticket` keeps today's semantics: a full snapshot replaces, a `light` patch overlays only title, status,
started, running, summary, agent and updated_at; `rev` only grows and an older `rev` is dropped; a gap asks for a full
snapshot. 16 KiB cap as today.

## 7. Versions and adapters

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
| `control` (mobile mode off) | unchanged relay control, not a chat item |
| `refresh-hint` | unchanged, relay only |
| `webhook` | message note with `via.by: webhook` (payload in `body`) |
| subscriber events | unchanged read view, now fed by summaries and state |
| group `body.group`, `group_event`, `task`, `seen`, `leave`, `shared_*` | chat with host `seq`; group events → state item or message note; `seen` → state read; `task` → command + its item state |
| dashboard Chat day file (`.orch/chat/<day>.json`) | the workspace's General chat, items in v2 shape |
| dashboard dm threads (`.orch/chat/dm/<ws>.json`) | one chat per workspace pair, items in v2 shape, `read` → state read |

## 9. Shared view rules (phone and dashboard)
- Same chat ids, items, order (`seq`), members, read and item state in both; only density differs (phone: summary,
  6-line preview; dashboard: list, chat and info side by side, 12-line preview, details in the right pane on wide
  screens).
- One button component: filled primary, outlined secondary, **No** always present; **Always** sits behind **More…**
  and states its scope. After the decision the buttons go and the item's label shows (§6.2).
- One fold label: **Details**. One provenance line per item. Reply on long-press.
- Ticket keys and pull request numbers are chips in the dashboard; on the phone they sit in the item's footer only.
- Chat info: members, "Who may do what here" with Take back, "Spending money: always asks you", then Media, Files and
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
- **ORCH-2536 relay**: store and check v2 (§3, §3.6, §4.1), per-action pair rules (§5.1), `via` and sender checks,
  params hash, verified webhooks in (§5.8), `state` routing and checks (§6.5), first-answer-wins for decisions,
  `client_id` compare, version list and down-translation (§7.2, §7.3), phone commands (§5.7).
- **ORCH-2575 router**: §3.5 on top of `ms_up`; "may open new requests here" = a grant for `make_ticket`.
- **ORCH-2538 dashboard chat**: §8 stores moved onto v2 items, §6 both ways, §9, Always list and Take back (§5.5).
- **ORCH-2537 phone app**: §4, §6, §9, command cards and Allow this phone (§5.7), @ picker (§5.9).
