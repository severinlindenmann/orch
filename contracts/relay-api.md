# orch-relay API (v1)

Base: `https://relay.severin.io` (reverse proxy → `<private-network IP>:8103`). JSON in, JSON out.
Messages follow `message.schema.json` (`orch.msg/1`). The proposed v2 for every chat (one envelope, kinds message / request / command / state, per-action rights, one state everywhere) is `message-standard.md`; v1 stays valid until its adapters are in place. Times, IDs, errors and lists follow `common.md`.

**Workspace auth:** `X-Orch-Workspace: ws_…` + `Authorization: Bearer orn_<43 chars>`.
**Phone auth:** `X-Orch-Phone: ph_…` + `Authorization: Bearer orn_<43 chars>`.
**Mac auth (ORCH-4450):** `X-Orch-Computer: ph_…` + `Authorization: Bearer mc_<43 chars>` + `X-Orch-Mac-Sig: t=<unix>,sig=<base64url>`; works only on `/v1/computer/` (see "A person's Mac"). A Mac token is refused on every phone route.
Workspace tokens work only on `/v1/` workspace routes, phone tokens only on `/v1/phone/`.
**Client version (optional):** `X-Orch-Version: 33` (workspaces send what `orch --version` names, e.g. `develop b2f532fb`; the phone app sends `iOS 1.4 (212)`). The relay keeps the last one per workspace and phone and shows it on the admin page (`orch_version` in `GET /admin/api/workspaces` and `/admin/api/phones`, `null` until one was sent). Printable text up to 60 characters; anything else is ignored and never fails the call.

**Local dashboard port (optional, ORCH-4249):** `X-Orch-Local-Port: 64381` on any workspace call: the port of the dashboard on the workspace's own computer (1024–65535). The relay keeps the last one and shows it only to the person's own browser on the web app (`local_port` in `GET /app/places`, as a plain link to `127.0.0.1:<port>`), never to other workspaces. Anything else is ignored and never fails the call; a workspace without a running dashboard sends none (the last one stays until the next).
**Subscriber auth:** the `sub_…` token in the path or as `Authorization: Bearer` (see Subscribers); it works only on `/v1/sub/`.

## Rules the relay checks on every message

1. **Sender = caller.** `from` must equal the authenticated workspace, else `403`. Phones never post raw messages; the relay builds them.
2. **Pair rule** (one-way: Pilatus → Reports does not imply Reports → Pilatus). Members of one group with `talk` on also
   count as having `text` and `files` both ways (see "Groups" under the Admin API). Phones need no pair rule: pairing a phone with
   workspaces (admin "Add phone", or editing its list) is the rule both ways. The phone may send to those workspaces, and they may
   send it text and questions:

| Type | Allowed when |
|---|---|
| text with `body.ticket_view` | as text (a `ticket_view.light: true` update is a quiet status update of a ticket the phone already lists: only title, status, started, running, summary, agent, updated_at; the phone overlays them on its last full snapshot; the relay treats it like any other), and: `body.update` is set (schema), `body.ticket_view` is at most 16384 bytes as compact UTF-8 JSON (else `422 invalid`), and every attachment `blob_id` was uploaded by the sender with that `size` (another sender's or a missing blob → `404`, a wrong size → `422`). A full snapshot may carry `ticket_view.due` (the ticket's due: `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM`, local wall time, same pattern as ticket.schema.json; absent when none; a light update never has it), which the phone shows as "Due 18:30" / "Late since 18:30". The relay never reads the snapshot otherwise; `ticket_view.results` (phone block snapshots, blocks.md Phone results) is checked only by the schema and the same 16 KB cap |
| text with `body.proposal_result` | as text, plus the rules in "Ticket proposal result" (a workspace result for a proposal answer; the relay checks `reply_to`, `to` and the shape) |
| text with `body.review_result` | as text, plus the rules in "Review cards on the phone" (a workspace result for a phone verdict; the relay checks `reply_to`, `to`, `ticket` and the fixed text) |
| text with `body.taken_back` | as text, plus the rules in "Question taken back" (a workspace tells the phones one of its questions was taken back; the relay checks `reply_to`, `to`, `ticket`, the fixed text and that no answer exists; never from a group, a phone or another workspace) |
| text with `body.sorted` / `body.move` | as text, plus the rules in "Sorted for you on the phone" (`sorted`: a workspace tells the phone that wrote a General text where it went; the relay checks `to`, `reply_to` (a text of that phone to the sender) and the size. `move`: only a phone sends it, through `POST /v1/phone/send`, for one of its own General texts; a workspace message with it → `422 invalid`) |
| text with `body.load` | only a phone sends it, through `POST /v1/phone/send`, with `ticket` and nothing else (rules in "Load on open"); a workspace message with it → `422 invalid` |
| text with `body.drop` | only a phone sends it, through `POST /v1/phone/send`, with text, attachments or voice and optionally `ticket` (rules in "Share into the Inbox"); a workspace message with it → `422 invalid` |
| text with `body.inbox` / `body.inbox_view` | rules in "The Inbox on the phone" (`inbox`: only a phone sends it, through `POST /v1/phone/send`, with general true and a client_id and nothing else; a workspace message with it → `422 invalid`. `inbox_view`: a workspace note to one phone, at most 16 KB, every thumb a blob of the sender with its size) |
| text with `body.find` | only a phone sends it, through `POST /v1/phone/send`, with general true and a client_id and nothing else, and only to a workspace that answers it (rules in "Find a ticket"); a workspace message with it → `422 invalid` |
| question with `body.digest` / `card` / `card_files` | as question, plus the rules in "Review cards on the phone" (card size, file blobs uploaded by the sender, sizes and hashes, indexes) |
| text (phone fields) | `body.client_id`, `attachments`, `voice`, `location` and `feedback` are set only by the relay on the texts it builds for `POST /v1/phone/send`; a workspace text with any of them → `422 invalid` |
| text, question | to a workspace: pair rule `text` from → to. `to: "ph_…"`: that phone is paired (signed in) and the sender is on its list, else `403 not_allowed` naming the phone and why (`The phone "<name>" (ph_…) is not paired with <name>. In the relay admin, open People and give its person a right on <name> …`, or `… <name> was taken off its list …` when the phone or the workspace dropped it; signed out, removed or unknown: **Silent phones and workspaces**). A workspace unlinked for silence takes nothing: `403 not_allowed`. `to: "phones"` = every paired phone with the sender on its list (none = stored, reaches nobody). Only text and questions go to phones |
| answer | `reply_to` is a `question` that `to` sent to `from` (questions to `phones` / `ph_…` are answered by phones only, `POST /v1/phone/answer`). `ticket` (absent when the question has none: a ticket proposal) and `question_id` are copied from that question, not trusted from the sender. No pair rule of its own is needed, but the two must still be connected (a rule or a talk group, either way) and `to` not unlinked, else `403 not_allowed`; the same for `allow` |
| file | pair rule `files`, and the blob was uploaded by the sender; `size` and `sha256` must match the stored blob |
| delegate / start | pair rule `delegate` / `start`. The relay does **not** check the allow; the receiver does (local-files.md) |
| allow | `reply_to` is a delegate/start that `to` sent to `from` |
| refresh-hint, webhook | only made by the relay itself |
| control | only made by the relay (a workspace posting one → `403`): from `POST /v1/phone/control`, and `body.control: "not_delivered"` (from `admin`, `reply_to` = the message, `body.to`, `body.type` and `body.ids`: every dropped message of that sender to that receiver) to the sender of workspace-to-workspace messages that were never acked when the 90-day purge drops them |

3. **Same id twice:** identical message → `200 {id, duplicate: true}`, nothing new is stored. Same id, different content (or another sender) → `409 conflict`; another sender's id is told only after the message passed its own checks. A reply to a message the sender neither sent nor got answers `404`, as an unknown id does.
4. **Only the receiver** can fetch and ack its inbox messages.

## Message envelope (v1)

Messages from workspaces and phones carry an Ed25519 envelope in the top-level field `envelope`: format, reading
rules, who checks what and the error codes are in `msgsig.md` (vectors: `vectors/msgsig-v1.json`).

**MCP sign-in** (ORCH-4620): `GET /mcp/client/<workspace>/<server>`, no sign-in: the client description a sign-in
server reads to know orch with this relay's return address (`mcp-return.md`). Nothing is stored.
**MCP sign-in answer** (ORCH-4621): the page `GET /mcp/return/<workspace>/<server>` and the workspace's
`/v1/mcp/returns` (say which answer it waits for, fetch it, drop it): `mcp-return.md` section 6. Only in memory.
**Shared MCP servers** (ORCH-5189): `/v1/mcp/shared/<server>` and the field `mcp_shared` of `GET /v1/refresh`:
`mcp-shared.md`. The admin's side: `/admin/api/mcp-shared` below.

**Relay partners** (relay to relay, ORCH-3383 on): the relay's own keys, its card at `GET /.well-known/orch-relay`
(public, no sign-in) and the admin routes `GET`/`PUT /admin/api/relay-card` and `POST /admin/api/relay-keys/new` are in
`relay-partners.md`.

## Workspace API

| Method | Path | Request | Response |
|---|---|---|---|
| GET | `/v1/whoami` | – | `{id, name, description, tags, icon, color, look_by, phones: n, pending, signing_key, signing_key_state, msg, web_app}` (`web_app`: see Web app below) (`msg`: what this workspace reads, see Message standard v2 below) (`signing_key`: see Signing key below, `null` = none registered yet; `signing_key_state`: see Signing keys: change and withdraw) (`icon`/`color`/`look_by`: look.md): the approved values, plus `pending` = `{description: string\|null, tags: [..]\|null, at}` (only the proposed fields are set; `rev` identifies this exact proposal) or `null` |
| POST | `/v1/connect` | `{code: "orcc_…", token: "orn_<43 base64url>"}`; no sign-in headers | `200 {workspace, name}` (ORCH-4461). See **One-time connect code** below. `410 gone` unknown, used, replaced or expired code (one answer for all); `422 invalid` a badly formed code or token, the code stays usable |
| PATCH | `/v1/me` | `{description?: string ≤ 280, tags?: [string ≤ 24, ≤ 8 items]}` (at least one) | `202 {…whoami, status: "pending"}`. The change is only a proposal: the owner must approve it in the admin panel, and until then the old values stay in effect everywhere (directory, refresh snapshot, phones). One pending change per workspace; a new one replaces it. `description` is one line of plain text, characters from Unicode categories L, M, N, P, S and Zs only (no control, newline, bidi or zero-width characters), NFC-normalised, no Default_Ignorable_Code_Point characters (variation selectors, U+034F, U+3164, ...) or U+2800, at most 2 combining marks in a row; tags are lowercase `[a-z0-9-]`, 1–24 characters. Admin-set values follow the same rules. Writes only the pending fields, only while the calling token is still current (else `401`). Bad input → `422 invalid` |
| PATCH | `/v1/me` (look) | `{icon?: <id>\|null, color?: <token>\|null}` (at least one; look.schema.json `me_look_patch`) | `200 {…whoami}`. Applied at once, not pending; sets `look_by = workspace`. Left out = unchanged, `null` = default. One bad value → `422 invalid`, nothing stored. Look fields mixed with `description`/`tags` or any other field → `422` (send them on their own). Shown to the others in `workspaces.json` (`icon`, `color`, ORCH-4229): a change of the stored look bumps the version and sends a refresh-hint to every related workspace (not to itself), at most once a minute per workspace (`look_hint_at`; a change inside the minute travels with the next refresh); the same look sent again sends nothing (look.md, vectors/look-v1.json `me_patch`) |
| PATCH | `/v1/me` (message versions) | `{msg: {versions: [1, 2], actions?: [message, files, request, open_chat, make_ticket, start_ticket, stop_ticket]}}` (no other field) | `200 {…whoami, msg}`. Applied at once. `versions` holds 1 and/or 2; `actions` left out = message, files, request. Handed out as `msg` on whoami, every directory item and every phone of the refresh snapshot (`{versions: [1], …}` when never told). See **Message standard v2** below |
| PUT | `/v1/me/signing-key` | `{alg: "ed25519", public_key: <43 characters>}` (no other field) | `201 {alg, public_key, key_id, registered_at, status: "stored"}`; the same key again → `200 {…, status: "unchanged"}`; a different key while one is stored → `409 key_exists` (a key change is a statement signed by the old key, a later step: the token alone never swaps it); a bad key or body → `422 invalid`, nothing stored. See **Signing key** below |
| PUT | `/v1/me/pins` | `{items: [{kind: "file"\|"app", title: string 1–80, url: string ≤ 2048}]}` (at most 50 items, no other field; phone-api.schema.json `pins_put_request`) | `200 {items, updated_at}`. ORCH-3542: what the person pinned in Publish, for the Start tab of the phones that have this workspace on their list (only those read it, as `pins` of `GET /v1/phone/workspaces`; the same phones A1 calls the own phones). Replaces the whole list; `[]` clears it. Applied at once, not pending, no refresh-hint, not part of `workspaces.json`. `title` is one line of plain text (no control characters); `url` is `https://…`, or `http://` only to this computer (127.0.0.1, localhost, [::1]), with no user part. A shared file's link carries its key (`#k=…`, as the phone's link buttons already do, ORCH-2540) and an app's link the view token the workspace saved for it (`?token=apv_…`, as links to the own phones do since ORCH-3539 A1; ORCH-4420), so a private app opens from Start; the relay keeps it encrypted at rest and the relay admin can read it (owner decision, R5.1). One bad item → `422 invalid`, nothing stored. The workspace sends it after every pin or unpin and on every relay `connect`; a failed send is retried on the next one |
| PATCH | `/v1/me` (phone asks) | `{phone_asks: ["find"]}` (no other field) | `200 {…whoami}`. Applied at once. What this workspace answers when a phone asks (ORCH-5923); today only `find`. `[]` = nothing. whoami always carries `phone_asks` (a list), so a workspace sends this only to a relay that knows it. Phones read it as `ticket_search` on `GET /v1/phone/workspaces`. See **Find a ticket** below |
| PUT | `/v1/me/spaces` | `{items: [{id: s_…, name: string 1–80, icon?: string 1–16, goal?: string 1–300, ends?: YYYY-MM-DD, open, done, working: integer, chat?: t_…}]}` (at most 30 items, each `id` once, no other field; phone-api.schema.json `spaces_put_request`) | `200 {items, updated_at}`. ORCH-4228: the workspace's open Spaces, for the phones that have this workspace on their list (only those read it, as `spaces` of `GET /v1/phone/workspaces`). Replaces the whole list; `[]` clears it. Applied at once, not pending, no refresh-hint, not part of `workspaces.json`, encrypted at rest. The texts are one line of plain text (no control or hidden characters). A to-do, a note or a file has no field here: any other field → `422 invalid`, nothing stored. See "Spaces on the phone" |
| POST | `/v1/heartbeat` | – | `410 gone`: Mobile mode is removed (ORCH-2836). See **Mobile mode** below |
| POST | `/v1/messages` | one message (`orch.msg/1`, or `orch.msg/2`: see Message standard v2) | `201 {id}` (see rules above). Messages and file uploads together: at most 600 a minute per workspace (`429 rate_limited`). Live message bodies of one workspace: at most 2 GB (`507 insufficient_storage`; messages leave after 90 days). The total is kept in memory and read from the database again every 10 minutes |
| GET | `/v1/inbox?wait=0..30` | – | `{items: [message…], next: null}` not yet acked, oldest first, max 100. `wait` = long-poll seconds. A stored message the relay cannot open (wrong master key, damaged row) is held back here and in every phone list, feed and subscriber event, and named in the relay log; it stays unacked and is handed out once it opens again. `next` is set when the page was full, also when some of it was held back |
| POST | `/v1/inbox/ack` | `{ids: [m_…]}` (at most 500, else `422`) | `204`. Acked messages are no longer delivered (the admin can still read them). The relay keeps the ack time; for a phone's text it is that text's `delivered_at` (Phone API) |
| POST | `/v1/blobs` | raw bytes, max 100 MB | `201 {blob_id, size, sha256}`. Counts into the 600 a minute above (`429`). Live files of one workspace: at most 10 GB (`507 insufficient_storage`; files leave after 90 days). Both caps and the rate are relay settings |
| GET | `/v1/blobs/<blob_id>` | – | raw bytes; only for the uploader, receivers of a `file` message with this blob, and the workspace a stored phone text names it in (`body.attachments[].blob_id`, `body.voice.blob_id`, `body.feedback.pins[].voice_blob_id` of a phone text whose `to` is exactly the calling workspace; never via `to: phones`), the workspace a phone answer names it in (`body.verdict.note.words.voice[].blob_id` or `body.verdict.note.files[].blob_id` of a stored phone `answer` whose `to` is exactly the calling workspace), else `404`. That access lasts as long as the phone text is stored: removing the workspace from the phone or signing the phone out does not take it back. Always served as `application/octet-stream`. At most 4 downloads of one workspace at a time; a further one waits a few seconds, then `429 rate_limited` |
| POST | `/v1/webhooks` | `{mode: "once"\|"permanent", ticket?, verify?: "github"\|"stripe", secret?, inbox?: true}` | `201 {id, url, verify?, secret?, inbox?}`; `url` = `https://relay.severin.io/webhook/<id>?token=whk_…` (shown once). `inbox: true` makes an Inbox address (see `/inbox/<id>` below): its `url` is `https://relay.severin.io/inbox/<id>?token=whk_…`; `inbox` that is not true or false, or together with `verify` → `422`; at most 20 Inbox addresses and 200 other webhooks that still take calls per workspace (more → `422`). `verify` makes a verified webhook (Message standard v2, Webhooks in): `github` without `secret` gets a `whs_…` secret made by the relay, returned once as `secret` (paste it into GitHub's Secret field); `stripe` needs the endpoint's secret from Stripe as `secret` (16 to 200 visible characters), never echoed. A `secret` without `verify` → `422` |
| GET | `/v1/webhooks` | – | list of `{id, mode, ticket, created_at, last_call_at, verify, inbox}` (own only; `verify` null = plain; the secret is never listed) |
| DELETE | `/v1/webhooks/<id>` | – | `204` |
| GET | `/v1/subscribers` | – | `{items: [{id, name, kinds: {updates, questions, results, files}, created_at, mode: "push"\|"pull", state: "ok"\|"failing"\|"reading", fails_in_a_row, stopped, last_ok_at, last_at, deliveries: [{at, what, ok, status}]}], next: null}`: the subscribers whose **current** scope holds the calling workspace (read-only; see "Subscribers seen by a workspace") |
| POST | `/v1/transcribe` | Same as `/v1/phone/transcribe`, with workspace auth (agents transcribe audio files) | Same as `/v1/phone/transcribe` |
| GET | `/v1/refresh` | – | Full snapshot of everything assigned to this workspace now: `{version, skills: [{name, version, files: {"<relative path>": "<base64>"}}], mcp: {"<name>": {…server config…}}, credentials: {"<NAME>": "<value>"} (the reserved `orch-transcription` is `{url, token}`, see below); a model gateway the admin shared with this workspace is `gateway-<name>`: `{kind, url, token, models, headers?}` with THIS workspace's own key only, see Model gateways below), workspaces: <workspaces.schema.json>}` (its `phones` = the paired phones that may reach this workspace). What is missing was unassigned and gets removed locally (local-files.md) |
| DELETE | `/v1/phones/<ph_id>` | – | `204`. The calling workspace takes itself off that phone's list (ORCH-1162: the owner cut a lost phone or removed its person): the same as the phone dropping it (`DELETE /v1/phone/workspaces/<ws>`) or the admin unticking it, mutes included, and the workspace gets a refresh-hint. Every phone read is filtered by the list at read time, so the phone sees nothing of this workspace any more, old messages included, and can't send to it. It only takes access away: only the admin ticks the workspace again (while the workspace keeps the phone cut, its next refresh takes itself off again: the workspace's cut wins). An unknown phone, a phone without this workspace on its list and a second call all answer `404` (no phone id is confirmed) |

### Who wrote a text (ORCH-2458)

No new route. A plain `text` from one workspace to another (no `general`, no `update`, no `group`) may carry
`body.via`: `helper` when a helper wrote it, `dashboard` when the person did (the same two values a Chat text has,
chat-groups.md section 1). The sending workspace's orch sets it; the relay passes it on unchanged and checks
nothing. It is a display hint and never a right: the receiver's Chat folds a long text a helper wrote (summary
first, then Details) and shows a person's as written. A text without it, or with any other value, is treated as
before (folded when long); an older receiver ignores the field. Example body: `{"text": "…", "via": "helper"}`.

ORCH-5124 (additive, no new field): a receiver also reads `via: "dashboard"` on a
text with no `ticket` and no `reply_to` as "a person typed this in Chat" and keeps it a line of the conversation
(no ticket, no card, no helper, no `Passed on` receipt; `Read` follows as usual), or passes it to the one ticket
of its own that waits for an answer from the sender (as a reply link to that ticket's question would). A text
that only greets is never passed to a waiting ticket that way (ORCH-6430): it stays a line. It never
makes a new ticket, a card or a right: the only work it can continue is a ticket that itself asked the sender. A sender sets `dashboard` only for words a person wrote (the dashboard's Chat,
`orch chat send`, a person's own `orch relay send`); a text without the field, or with `helper`, is handled as
before on every receiver.

### Receipts between workspaces (ORCH-2348)

No new route, no new field: a receipt is an ordinary `text` message the receiving workspace's orch sends by itself,
with `body.update.kind = "ack"` and `reply_to` = the id of the message it is about (message.schema.json, unchanged).

- `body.text` is one of the fixed lines `Passed on to <KEY>` (`<KEY>` = the receiver's ticket key, e.g. `ORCH-1194`),
  `Passed on to Chat`, `Passed on to a ticket` (a ticket without a key), `In the Inbox` (ORCH-4711: a file that waits
  there for a person to put it on a ticket) or `Delivered` (it is there: a `delegate` or
  `start` that waits for the receiver's person to allow it, or, ORCH-2549, one a standing allow lets through with no
  question). No title, no content of the message goes back.
- A text about a ticket carries `ticket` (the receiver's own ticket, the sender's rule for every message) and `key`;
  one that went to Chat carries `body.general: true` and no `ticket`.
- At most one receipt per message; a file that got `In the Inbox` gets one more, `Passed on to <KEY>`, when it is put on
  a ticket within 2 days (ORCH-4711); that second one carries `body.general: true` and no `ticket`, so it links the
  sender to nothing. The sender shows "In their Inbox", then "On their ticket <KEY>", never back. A
  sender that does not know `In the Inbox` reads it as Delivered. A receipt is an update: it is never passed on to a ticket and never answered
  with a receipt.
- `Declined` (ORCH-2189, RP4 A): the one fixed line the receiver's orch sends when its person presses Decline on a
  1:1 `delegate` or `start`. Same form as above (`ack`, `reply_to` = the task, `body.general: true`, no `ticket`);
  it follows the `Delivered` the task got while it waited, so a task has at most these two. No reason and no name
  goes back. The sender shows "Declined" on that message and on the ticket it was about; it replaces Delivered and
  is never replaced. The ticket that handed the task over gets it back once (ORCH-5722): its helper is started
  with "Declined: <the task's title>", as for Not started, so it does not keep waiting. A sender that does not know the line yet reads it as Delivered (every line it does not know
  counts as that). Not sent for a task of a group (chat-groups.md has its own note) or one put aside by a helper
  (`orch relay done`).
- `Read` (ORCH-3017): the one fixed line the receiver's orch sends when its person reads the conversation with the
  sender (opens it in Chat, or writes in it). Same form as `Declined` (`ack`, `body.general: true`, no `ticket`);
  `reply_to` = the newest message of the sender's that the person has now read, so it is a read mark, not one line per
  message: the sender shows "Read" on every text and file it sent to that workspace up to that one (by its own send
  time; the mark only moves forward). At most one per newest message read; never for a status note. A sender that does
  not know the line reads it as Delivered (as every line it does not know).
- **Answered** needs no line: a text or file of the other workspace with `reply_to` = one of our messages answers it.
  The sender shows "Answered" on that message with a link to the reply, and the reply says which message it answers.
  A receipt or status note is never an answer; a text marked `result` is one (ORCH-4711).
- The sender takes a receipt only from the workspace it sent that message to, and only the fixed lines: any other
  words count as `Delivered` (the text is data, R3.2). An older orch that does not know receipts lists the text as
  any other update; a sender that hears nothing shows `Sent` as before.
- A receipt is not an answer. The sender's orch asks its own person once (a ticket question, three options) when a
  text or file about an open ticket has had no answer from that workspace for 3 days.
  Once that workspace has written on the ticket (or the message replies to one of its messages), only a message with
  a question mark in its words is waited on: a closing thank-you never becomes a question (ORCH-5079).
  A ticket that waits on a workspace that left this workspace's list more than 10 minutes ago asks at once, with "Go on
  without <name>" and "Keep waiting" (ORCH-6634); a list without any workspace says nothing.

### Where a request stands (ORCH-6261)

No new route: an optional `body.request_state` on ordinary `text` messages from the workspace that received a request,
each with `reply_to` = the asking message. Values: `waiting` (on the `Passed on to` receipt: their person has not
said yes), `accepted` (ORCH-6311: said yes, by the person or by a standing allow, and no helper has read it yet; on that
receipt when a standing allow said it, else one more receipt with the text `Delivered`, `body.general: true`),
`working` (a helper has read it: one more receipt, `Working on it`, `body.general: true`), `answered` (on the answer their person released), `done` (on the result; for a text that joined a handed-over task, ORCH-6417, on one more receipt with the text `Done`, `body.general: true`, when that task is finished), `declined` (on the
text `Not taken on`, optionally followed by `Reason: <line>`; a plain text, so an older workspace reads it as their
answer). The receiver of a state takes it only from the workspace it sent that message to, only these words, and
never goes back from answered, done or declined to working or accepted, nor from working to accepted. It is data (R3.2): it changes what the asking ticket
says, nothing else. Unknown to an older orch: ignored.

Since ORCH-6913 the same states, on the same messages, also come for a `delegate` or `start` from a workspace (not for a
task of a group): `waiting` on the receipt while it waits for their person, then `accepted`, `working`, `done` and
`declined`. An older receiver sends none for a task and the sender shows the lines as before.

`body.request_card` on a `question` to the phones (ORCH-6261; since ORCH-6254 also a handed-over task, options `Do it`, `Decline`, and the question where a talk waits, `Go on`, `Stop here`): `{title, said?, more?, first?, whole?, cut?, notes: {option: what it does}}`, for
another workspace's request (options `Do it`, `Answer only`, `Decline`) and for the answer that
waits for Send (options `Send`, `Decline`; `notes.Send` marks it). A v2 request carries it in `body.request_card`. A
phone app draws tiles from it; an app that does not know it shows the options as buttons. `first` and `whole` (ORCH-6262,
both or neither, when the message is more than one short line): the sender's first line, shown in place of `said` and
`more`, and the whole message (at most 8000 characters; `cut` is the line to show when it is longer). It is another
workspace's text: shown as plain text only, no markdown, no picture loaded, no live link. `Always start theirs` in the
options of an older workspace is not offered.

### Result of a handed-over task (ORCH-2530)

No new route, no new field: what became of a `delegate` or `start` goes back as ordinary messages the receiving
workspace's orch sends by itself, each with `reply_to` = the id of the hand-over message and `ticket` = the receiver's
own ticket (message.schema.json, unchanged).

- Finished (the receiver's ticket reaches Review or Done): the files its helper marked as result (at most 3, 10 MB
  each, only when the pair's rule lets files through) as `file` messages, then one `text` with
  `body.update.kind = "result"` whose first line is `Finished: <the task's title as it was handed over>`, then the
  ticket's summary, then how many result files went with it and how many could not be sent (too big, a secret inside,
  no right for files, more than 3). Once per finish; a ticket opened again tells its next finish with new ids. The ids are the same
  for a second try of the same finish, so the relay drops a repeat.
- The helper there could not start: one `text` with `body.update.kind = "failure"`, first line
  `Not started: <title>`. Once per finish.
- The task was closed there without a result (Won't do, ORCH-6226): one `text` with `body.update.kind = "failure"`,
  first line `Not done: <title>`. Once, and never the reason.
- The sender passes these on to the ticket the task was handed over from (as any `result` or `failure` text: its
  helper is started with it) and shows the task as `Finished` or `Not started`; after the `allow` for the task it
  shows `Allowed`. An older sender shows the text on its ticket and keeps `Waiting for <name>` or `Sent`.
- Only for a hand-over message that is in the receiver's own inbox, of type `delegate` or `start`, from exactly
  the workspace the result goes to. The words are data (R3.2).

### Result of a ticket made from a plain message (ORCH-4711)

The same messages go back, in the same form, when a ticket the receiver made FROM a plain `text` or `file` of another
workspace reaches Review or Done: one orch made for a new request, one a person made from Inbox items, or one a person
made from Chat. `reply_to` = that message, so the result lands on the ticket it was sent for.

- Not for a message that only landed on, or was put on, a ticket that existed already: that ticket's own work never goes
  out by itself. Not for a ticket that holds Inbox items of several workspaces. Not while the
  receiver's person has not answered the request card.
- Files: those marked `result`; when none is marked, the file evidence with no mark. Never one marked `check` or
  `support`.
- A ticket opened again tells its next finish only when the summary or the files are different. A later request about the
  same ticket of the sender's becomes the message the next result answers.
- Only for a message that is in the receiver's own inbox, from exactly the workspace the result goes to.
- Never to a workspace of a relay partner, or one the list does not name (ORCH-3386): the helper answers those by hand.

### Watching a ticket of another workspace (ORCH-4062)

No new route and no new message type: a workspace waits on a ticket of another workspace with ordinary `text`
messages between the two workspaces that carry a `watch` object in `body` (`v: 1`). Each also carries
`body.update.kind = "note"` and the sender's own `ticket` where it has one, so an orch that does not know `watch`
notes one quiet line and never starts a helper on it.

| kind | from | fields | meaning |
|---|---|---|---|
| `watch` | the waiting workspace | `ticket` (their key), `on` (`review` or `done`), `for` (own key) | tell me when `ticket` is in Review (or Done) |
| `event` | the watched workspace | `ticket`, `event` (`review`, `done` or `dropped`), `status`, `at`, `for`, `re` (the id of the `watch` message it answers), `title` (optional, at most 120 characters) | it happened |
| `ack` | the waiting workspace | `ticket`, `event`, `for` | got it: stop sending this event |
| `unwatch` | the waiting workspace | `ticket`, `for` | the wait is gone |

- Keys follow the `key` pattern (`^[A-Z0-9]{2,4}-[1-9][0-9]{0,8}$`). A `watch` carries only the two keys: no title,
  no text of the waiting ticket.
- The watched workspace takes a `watch` only when its person gave that contact the Always action `watch_ticket`
  (whole workspace or one ticket; off by default), never when its ticket waits on `for` of that workspace itself
  (directly or through its own wait chain), and at most 20 watchers per ticket and 50 per contact. It never answers
  a `watch`: refused, unknown and taken all look the same to the sender.
- `event` goes again after 1 h, 6 h and then every 24 h until an `ack` comes; after 3 days the watched ticket says
  once that the other workspace did not answer and drops the watcher (a new `watch` starts over). Before every
  `event` the watched workspace checks the Always again: taken back, the watcher goes and nothing is sent.
- The waiting workspace answers with an `ack` only an `event` for a `watch` it sent and still keeps (same ticket,
  same `re`), and the same event sent again; any other `event` gets no answer. It starts its ticket once (same
  compare-and-clear as a wait on a ticket of its own) and asks its person on `dropped`.
- `title` is text from another workspace: the receiver cleans it, drops it when it looks like a secret and gives it
  to a helper only as quoted data (R3.2). The summary and files are never sent.

### Signing key (ORCH-1200; signed messages design, ORCH-1027)

Each workspace makes its own Ed25519 key pair on `orch relay connect` (or once on the next relay command of a workspace
connected before). The private key stays in the guarded orch home (`keys/<workspace>/signing.key`, stored as `ors_` +
base64url of the 32-byte seed; the secret scan refuses that form and the value hider hides the seed in every text
form). It is never sent: only the public key is registered here.

- `public_key`: the raw 32-byte key, base64url without padding, written the one canonical way. Refused: another
  length or alphabet, padding, spare bits set, a non-canonical point encoding, a point not on the curve and the
  small-order (weak) keys. Vectors: `vectors/signing-key-v1.json` (Python `signkey.py`, relay `signkeys.rs`).
- `key_id`: the first 16 hex characters of SHA-256(`"ed25519"` + raw key). An index, never the trust decision.
- Fingerprint (what people compare): the same hash in Crockford base32, the first 32 characters as 8 groups of 4. A
  workspace shows its own (`orch relay key`, `orch relay status`, `orch relay whoami`), always computed from its own
  key, never read from the relay. The relay never sends a fingerprint to a workspace or phone (only its own admin
  page shows them).
- A new workspace token from the admin (`POST /admin/api/workspaces/<id>/token`) drops the stored key and any key
  change waiting for approval: the next registration is a new key, which receivers treat as a new contact, never as
  the old one. A key that was withdrawn or blocked stays refused if it is registered again.
- The relay keeps the key and shows it in whoami and in each directory item (`workspaces.schema.json` `signing_key`)
  as a HINT only: a receiver trusts a key once a person accepted its fingerprint, never because the relay lists it.

### One-time connect code (ORCH-4461)

A workspace on another machine joins the relay with a code; no key file is copied.

- The admin makes a code for a workspace (`connect-code`, admin listener only). It is `orcc_` + 32 random bytes in
  base64url; the relay keeps only its SHA-256. It works once, for one hour. One open code per workspace: a new one
  ends the older one, and so do Replace access key and deleting the workspace. Making a code changes nothing else.
- A workspace that has called the relay or registered a key counts as connected: its code needs `move: true`, because
  using it disconnects the computer it is on now. An unlinked workspace needs no `move`.
  This is checked again when the code is used: connected in the meantime and no `move` → `410`.
- The new machine makes its own access key and sends it with the code (`POST /v1/connect`, https only, never after a
  redirect). In one transaction the relay stores the key's hash, stops the old access key and drops the stored signing
  key and a waiting key change (the same as `POST …/token`). The machine then registers its own signing key, which
  receivers treat as a new contact. The answer holds no secret.
- The same code with the same access key again answers `200` until the code's hour is over and changes nothing, so a
  lost answer is no dead end. The same code with another key: `410`.
- History lines `connect_code`: code made, code used (with the caller's address). Never the code.

### Signing keys: change and withdraw (ORCH-1201)

The relay is the first gate for signed messages (design note ORCH-1027 section 4.1; the receiver is the deciding
gate). Statements are signed exactly like messages (`"orch-sig-v1" 0x00 purpose 0x00 bytes`, envelope
`{sig_v, key_id, signed, sig}`) and read with the same strict JSON reader.

| Method | Path | Request | Response |
|---|---|---|---|
| POST | `/v1/me/signing-key/change` | `{envelope, new_sig?}`, purpose `key-rotate` | `202 {status: "pending", kind: "signed"\|"no_old_key", key_id}`; held until the relay admin approves |
| POST | `/v1/me/signing-key/withdraw` | `{envelope}`, purpose `key-withdraw` | `200 {status: "withdrawn", key_id}` |

- Key change statement: `{"v":1,"type":"key-rotate","from":<ws>,"old_key_id":<id or null>,"new_public_key":<43
  chars>,"created_ms":<int>}`, no other fields. Signed by the current key (`old_key_id` = its id) with `new_sig` = the
  new key's signature over the same input (proof the workspace holds the new key): kind `signed`. Without the old key
  (lost computer): `old_key_id` null, the envelope signed by the new key, no `new_sig`: kind `no_old_key`, shown to
  the admin in red. A newer request replaces a pending one. Refused (422): a wrong signature or proof, a new key
  this workspace already used, a statement whose `old_key_id` is not the current key (an old statement replayed),
  and a change signed by a withdrawn or blocked key (`key_withdrawn` / `key_blocked`: such a key never vouches for
  a replacement; send the change without it). A workspace with no key registers with `PUT /v1/me/signing-key`.
- Until the admin approves, messages signed with the new key are refused (`unknown_key`) and the old key keeps
  working. On approval the old key ends as `replaced` and is refused from then on. Relay approval is a speed bump
  against a stolen token, never proof: every receiver shows Changed and needs its own Accept again.
- Withdraw statement: `{"v":1,"type":"key-withdraw","from":<ws>,"key_id":<the key's id>,"created_ms":<int>}`,
  signed by the key it withdraws. Final for that key.
- whoami and each directory item carry `signing_key_state` `{state: active|withdrawn|blocked, pending_change}`
  (`null` = no key), a hint like `signing_key`.
- `POST /v1/messages` with an `envelope` (section Signed messages (v1)): refused `422 key_withdrawn` /
  `422 key_blocked` when the sender's key ended; `422 unknown_key` when it has none or signs with another key;
  `409 replayed` for a known id with other signed bytes (the same bytes again stay `200 duplicate`). The relay keeps
  the signed bytes' digest with the message for 90 days (the message retention); receivers refuse text older than
  30 days themselves.
- A group message (signed `to` = the group) is delivered to one member per post, and the relay knows each message
  id once: the author signs one message per member, each with its own id. The same envelope posted for a second
  member is a `200 duplicate` and is not delivered again.
- **Signed messages only** (the hard cut, choice C): off by default. While off, a message without `envelope` goes
  through as before; a message WITH an envelope is always checked. When the admin turns it on, every message
  without an envelope is refused `422 missing_signature`. Relay-made messages (refresh-hint, webhook, control,
  subscriber answers) never carry an envelope and are not affected. Receivers keep their own local "signed only"
  setting, on by default (ORCH-2764, msgsig.md), which no relay switch can undo.

Admin API (admin token; the relay admin page **Signatures** uses it):

| Method | Path | Request | Response |
|---|---|---|---|
| GET | `/admin/api/signing-keys` | – | `{require_signed, workspaces: [{workspace, name, key: {public_key, key_id, fingerprint, state, registered_at}\|null, pending: {public_key, key_id, fingerprint, kind, requested_at}\|null, ended: [{public_key, key_id, fingerprint, state, at}]}]}` |
| PUT | `/admin/api/signing-keys/settings` | `{require_signed: bool}` | `200 {require_signed}` |
| POST | `/admin/api/signing-keys/<ws>/approve` | `{key_id}` of the pending key | `200`; `409 stale` when that is not the pending key any more |
| POST | `/admin/api/signing-keys/<ws>/reject` | `{key_id}` of the pending key | `200`; `409 stale` |
| POST | `/admin/api/signing-keys/<ws>/block` | `{key_id}` of the current key | `200`; also drops a pending change signed by it; `409 stale` |

Only the admin page shows fingerprints from the relay; a workspace or phone never reads a fingerprint from the relay.

### Signing key of a phone (ORCH-1204)

The phone makes its own Ed25519 key with CryptoKit, kept as one keychain item for this device only and readable only
while the phone is unlocked. It sends the public half (same `public_key` form and refusals as a workspace key) with
`POST /v1/phone/signin/token`, so the person's own sign-in (password and a code) is what ties the key to the phone. A
later sign-in of the same install sends the same key; signing out deletes it on the phone. A sign-in without
`public_key` clears the stored key. There is no other way to set it: a phone from before keys gets one by signing in
again, so a stolen phone token never binds a key. Its workspaces
see the key in the directory (`phones[].signing_key`, `workspaces.schema.json`) as a HINT only and accept the phone
once by its fingerprint; the phone shows its own fingerprint in Settings, computed from its own key.

### What the relay serves (ORCH-2833, additive)

`GET /v1/whoami` and `GET /v1/refresh` carry `serves`: a list of words for what this relay does beyond the base API.
A relay without the field serves none of them. Words so far:

| Word | Meaning | A workspace then |
|---|---|---|
| `fanout` | message-standard.md §12: `POST /v1/messages` takes `to` = `person` or the chat, stores once and fans out | sends every item for the person's devices once, as `orch.msg/2` to `person` (§12.8), never to `phones` or `ph_…`; re-checks device answers and decisions (§12.3) |
| `push_copy` | msgsig.md "Push copy" (ORCH-5809): `POST /v1/messages` with `orch.msg/2` may carry `push_envelope`, the signed words of the push | adds `push_envelope` to its `message` and `request` items |
| `push_group` | msgsig.md "Who wrote in a group" (ORCH-6914): the push copy may name the writer and the group, and `history_tail` lines may carry `member` | adds `group` to the copy, `member` to the lines members of a group wrote, and a copy (names only) to a ticket page whose newest chat line is a member's |
| `chat_seq` | message-standard.md §12.11: an item to `person` may carry the host's `seq` on top of its signed bytes; the relay keeps it as the chat's line | numbers its `message`, `request` and `command` items to `person` per chat (`ms_next_seq`) and adds `seq` outside the signed bytes |
| `stop_ticket` | message-standard.md §5.7 (ORCH-5928): the command `stop_ticket` from a person's device, and `ticket_view.run` | lists `stop_ticket` in `msg.actions` and names the running run in its ticket views |

Since the cut-over (§12.9, ORCH-2836 part 1) every relay serves `fanout`: `serves` is always `["fanout"]`, since ORCH-3186 `["fanout", "chat_seq"]`, since ORCH-5809 also `push_copy`, since ORCH-5928 also `stop_ticket`, and since ORCH-6914 also `push_group`. The
admin cut-over switch (`GET|PUT /admin/api/fanout`, ORCH-2835) is removed (`404`). A workspace of an older version
that checks the word finds it and takes the one send path.

### Message standard v2 (ORCH-2536)

The relay part of `message-standard.md` (§11). `orch.msg/1` keeps working unchanged; a message with
`schema: "orch.msg/2"` on `POST /v1/messages` (workspaces) or `POST /v1/phone/messages` (phones) is checked by the
relay's copy of the contract rules (`relay/src/msgv2.rs`, replaying `vectors/message-standard-v1.json`):

1. **Sender**: `from` = the signed-in workspace or phone (`403 forbidden`). `via` is set only by the relay: a sender's
   own `via` → `422`. The relay sets `via: {by: "workspace"}`, or `{by: "phone", person: "human:<phone id>", verified: false}`
   (the phone is known by its token; it carries no envelope) and then also `answer.by` / `decision.by` from that
   person. The phone's id, never the name it picked at pairing, names the person.
2. **Shape**: the summary rule first, with words that say how to repair it (`422`, "Summary is 236 characters; at
   most 200. Move the rest to details."), then `message-v2.schema.json` and the byte caps (`422`).
3. **One permission per action** (§5.1): every action the message needs is checked on its own against the pair rule
   (`message`/`request` → text, any non-link attachment → files, `open_chat` → text (talk), `make_ticket` →
   delegate, `start_ticket` → start). A phone address takes only messages (text); a phone may send only to a
   workspace on its list. Refused → `403 not_allowed` ("Management may not send this to Orch Dev."); unknown
   workspace or no rule either way → `404` as for v1. Unknown kinds, subtypes and actions → `422`.
4. **Commands**: `command.target` = `to`, `params_sha256` = SHA-256 of the canonical JSON of §5.3 (else `422`),
   `expires_at` in the future. The relay never runs or decides a command: the receiving workspace checks its grants
   and asks its person. The command id is its idempotency key: the same id and content again → `200 duplicate`,
   other content → `409`.
5. **Files**: a `b_…` attachment must be a blob the sender uploaded, with the same size and sha256 (`a_…`, `pb_…` are
   checked by their owner). A file an option shows must be one of the message's attachments.
6. **Answers and decisions** name the request or command they settle (`reply_to`, a stored v2 message): an answer goes
   to the asker from the one asked (a phone also for a request to `phones`); a decision goes from the command's
   target back to its sender, or from a phone on the target's list to the target; its `params_sha256` must be the
   command's and `by` a person (`human:…`; a phone need not send it, the relay sets it from the sign-in); an answer must pick an option of the request (or own words where
   `free_text` is on) and neither may come after the request or command expired (`422`). The first answer or decision on each way wins: a second one →
   `409 already_answered` / `409 already_decided`. The owner of the item settles it for good (§6.2).
7. **State** (`kind: state`): an `item` only from the item's owner (the asker of a request, the target of a command;
   for a v1 question its asker), a `ticket` snapshot only from `ticket.owner`, a `grant` only from its receiver, a
   `read` mark only from a phone (its `reader` is set to the phone's person) or from a workspace to its phones (a
   workspace does not read). Else `403`. One more way for a `grant` (ORCH-2622, **Take back from a phone**): a phone
   may send a `grant` that carries `taken_back_at` to the grant's receiver. It is a request, the workspace keeps the
   grant and decides: the relay takes it only when the receiver is on the phone's list and that workspace told its
   phones about this grant before (same id, same sender); it sets `taken_back_by` to the phone's person. A grant
   without `taken_back_at` from a phone (giving an Always), an id the workspace never told, another sender in it,
   another workspace as `to` → `403`.
8. **Signed messages** (ORCH-2743): an `orch.msg/2` message from a workspace carries an `envelope` whose signed
   bytes are the message itself (msgsig.md, Signed v2 messages); it is checked like v1 and stored and handed on
   with the message. With "Signed messages only" on, an unsigned one is refused `422 missing_signature` as for v1.

**Versions and translation** (§7.2, §7.3): a workspace says what it reads with `PATCH /v1/me {msg: …}`. A v2 message
to a workspace that lists version 2 and every action the message needs is stored and delivered as is (`/v1/inbox` hands out the v2 envelope). A
decision belongs to its command: it is delivered as v2 to a workspace that lists the command's action (the workspace
need not list `message` for it). For any
other receiver the relay translates it
down (`ms_down`, same id, `reply_to`, ticket and key) and the translation then passes every v1 rule and push of
this document. What v1 cannot carry (an expiring command, a command on an existing ticket, `open_chat`, a request
v1 cannot answer back, most state) → `422 needs_update` ("Fernscout needs an update for this.").

**Phones read v2** (ORCH-2622). A phone says what it reads with `msg: {versions: [1, 2], actions?}` in
`POST /v1/phone/signin/token` or later with `PATCH /v1/phone/settings {msg}`; the answer and
`GET /v1/phone/settings` carry the stored `msg` (`{versions: [1], …}` when never told; no `msg` at all = an older
relay that does not take it). A new sign-in without `msg` reads v1 only. A bad value → `422`, nothing stored. Its
workspaces see it as `msg` of that phone in their refresh snapshot.

- To one phone (`to: ph_…`): stored as v2 when that phone reads v2, else translated down, else `422 needs_update`.
- To `phones`: stored as v2 when every paired phone of the sender reads v2, or when v1 cannot carry it (a read mark,
  a grant, most item state) and at least one of them reads v2 (the older phones keep today's behaviour); otherwise
  the v1 translation, which every phone reads; with no phone that can read it → `422 needs_update`.
- A v2 message or request stored for phones is pushed with its `summary` alone (never details or links); state,
  answers, decisions and receipts are never pushed. Mutes and the text budget count as for v1.
- `GET /v1/phone/items?after=&limit=` (phone auth): the phone's `orch.msg/2` items **oldest first**, in the order
  the relay stored them, so state folds in order: what workspaces on its list sent to it or to `phones` (to `phones`
  only since this phone paired), what it sent to them, and every `command` sent to a workspace on its list (the
  command's card: the phone's person decides it, §5.4). `{items: [{message, workspace_name}], next, more}`;
  `limit` 1 to 200 (default 100); `next` is the place after the last item, sent back as `after` (`null` = nothing
  new, keep the one you have); `more` = call again now. Filtered by the phone's list as it is at read time. A bad
  `after` → `422`. v1 messages stay in `/v1/phone/messages`, `/v1/phone/questions` and `/v1/phone/updates`.
- A command's state reaches the phone as `state` `item` from the command's target (`open` = it waits for the
  person, then `allowed` / `refused` / `expired`, `started`, `finished` / `failed`, each with `rev`); an Always given
  or taken back as `state` `grant`.

**Phone** `POST /v1/phone/messages` (phone auth), one `orch.msg/2` message with `from` = the phone: a `message`
(note, answer, decision), a `state` `read` mark or a Take back (`state` `grant` with `taken_back_at`, rule 7), or a `command` `open_chat` (New chat), `make_ticket` or
`start_ticket` (Start a ticket) to a workspace on its list (else `403`; a `request` → `403`). The workspace runs a
phone's command only with its own grant for that phone; otherwise it shows its person the card with Allow this phone
(§5.7). An answer or decision needs its `client_id` (`422` without); the same `client_id` again with the same content
→ `200 {id, client_id, duplicate: true}`, with other content → `409`. A workspace that does not read v2 →
`422 needs_update` (a text still works through `/v1/phone/send`). `201 {id}`.
This older route takes no envelope, so it is only for a device with no key (paired before keys). A device that
registered a key at pairing is refused here (`403 not_allowed`) and sends the same message with its envelope to
`POST /v1/feed/messages` ("Device signature"): its token alone writes nothing.

**Webhooks in** (§5.8): each webhook stays its own sender (`webhook:wh_…`) and only ever delivers a `webhook`
message (message only). A webhook made with `verify` takes only calls the service proved, each once:
`github` = `X-Hub-Signature-256: sha256=<hex HMAC-SHA256(secret, raw body)>` plus a new `X-GitHub-Delivery`;
`stripe` = `Stripe-Signature: t=<unix>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>` with `t` within 300 seconds.
The proof itself is the replay mark (GitHub's delivery id is not covered by its proof). A missing or wrong
proof, an old call or a proof seen before → `401 bad_proof`, nothing stored, nothing counted
as used. Proofs are remembered for 90 days (the message retention). The delivered body says where it came from: `verified: true` and
`integration: github|stripe` for a verified webhook, `verified: false` for a plain one (the chat's "From GitHub" line).

## Usage counts and policy (draft 02; usage-counts.md, counts.schema.json)

| Method | Path | Request | Response |
|---|---|---|---|
| PUT | `/v1/usage/days/<YYYY-MM-DD>` | `$defs/upload` (`orch.usage/1`, counts only, `day` = the path) | `200 {day, replaced}`. Idempotent per workspace + day (replaces the stored day). Future or > 400 days old → `422`; counts off for this workspace or relay-wide → `403 not_allowed`; > 256 KB → `413`; with `share_names: false` a `name` on an item whose source is not admin, builtin or marketplace → `422 invalid`, nothing stored. Kept 400 days |
| GET | `/v1/policy` | – | `$defs/policy` `{usage_counts: on\|off, live_session: allowed\|locked_off}`; also in `GET /v1/refresh` as `policy` (a change raises `version` + refresh-hint) |
| GET / PUT | `/admin/api/policy` | PUT: `{usage_counts?: bool, live_session_locked?: bool}` | `{usage_counts, live_session_locked}` (defaults true, false). Admin auth as for all admin routes |
| PATCH | `/admin/api/workspaces/<id>` | `{usage_counts: bool}` | `200` workspace card. Off for this workspace only; effective = relay-wide AND this |
| GET | `/admin/api/usage?workspace=&from=&to=&kind=` | – | `{items: [{workspace, day, kind, name, ref, source, uses, runs, ok, failed, refused}], next}` |

## Phone API

| Method | Path | Request | Response |
|---|---|---|---|
| POST | `/v1/phone/pair`, `/v1/phone/invitations/redeem` | anything | Gone (ORCH-6954): always `410 gone`, "Phone codes and invitation links are no longer used. Update the orch app and sign in with your relay name." A phone is added only by signing in, see **A phone signs in with the relay account** |
| POST | `/v1/phone/push` | `{apns_token, sandbox: bool}` | `204` |
| GET | `/v1/phone/workspaces` | – | list of `{id, name, description, tags, icon, color, online, last_seen, open_questions, muted_until}` (only workspaces this phone may reach; `icon`/`color` = the workspace look or `null`, look.md: unknown values and missing fields fall back to letter + Automatic colour). `online` = called the relay in the last 2 minutes (unchanged); the phone itself shows a workspace as online while `last_seen` is at most 5 minutes old. `muted_until`: `null`, a time, or `"forever"`; (`mobile_mode` is no longer sent since ORCH-2836; a phone treats it as off when missing); `can` = `{chat, files, tasks}` booleans (optional; absent = the phone shows no permission chips), derived only from this phone’s pairing list and workspace existence, as for `/v1/phone/send`: `chat` and `files` true for an existing workspace on its list, `files` is a UI hint, not authorization (uploads are checked on send); `tasks` follows `chat` (a phone gives work as a chat text; the relay has no separate task rule). Order of keys is not significant; all three true = no chips on the phone, all false = no access; `talks_with` (ORCH-2846, optional) = ids of the other workspaces on this phone's list that the admin lets send texts to this workspace and receive texts from it (pair rules or a talk group, neither unlinked): the phone's “Add to this chat” offers only these for a chat this workspace hosts, there is no invite; absent from an older relay = offer none. `outdated` (ORCH-3183, additive): `true` while the workspace still sends the phones on the old path (a v1 message to `phones` or one phone) instead of the one feed; its chats on the phone stay old until it runs `orch update`, and the phone says so on it. Its next item to `person` or a chat sets it back to `false`. `dashboard_url` (ORCH-3542, additive): the workspace's dashboard address the relay admin set (`https://host[:port]`, the same one Sign in with relay sends people back to, relay-signin.md) or `null`; the phone's Start tab offers Open dashboard and opens it in its browser, where the person signs in the normal way (S3). `pins` (ORCH-3542, additive): the list the workspace sent with `PUT /v1/me/pins` (`[]` when it sent none); absent from an older relay = none. `spaces` (ORCH-4228, additive): the open Spaces the workspace sent with `PUT /v1/me/spaces` (`[]` when it sent none); absent from an older relay = none. `hidden` (ORCH-4525, additive): the phone's person hid it from their list; the Start tab lists it under Hidden, chats and pushes do not change; absent from an older relay = not hidden and Hide is not offered |
| PATCH | `/v1/phone/workspaces/<ws>` | `{muted_until?: <time> \| null \| "forever", hidden?: bool}` (at least one; only the fields sent change) | `200` the workspace item as listed. `hidden` (ORCH-4525) hides the workspace from, or shows it in, the lists of the phone's **person** on every device (relay-signin.md "Hidden workspaces"); the mute is this phone's only; `404` also when that person has no right on it. While muted (`"forever"`, or a time in the future) the relay sends this phone no push for anything from that workspace (texts and questions); messages are still stored and listed. `null` or a past time = not muted. A workspace not on the phone's list → `404` |
| PATCH | `/v1/phone/groups/<host ws>/<grp id>` | `{muted_until: <time> \| null \| "forever"}` | `200 {host, id, muted_until}`. Mutes ONE group chat (key = host + id) for this phone: no push for a message whose `body.group` or `body.group_ref` names that group (the host's other messages are unaffected). `null` or a past time = not muted. A host not on the phone's list → `404`. At most 100 group mutes per phone (`422 invalid` beyond). See **Muted** |
| DELETE | `/v1/phone/workspaces/<ws>` | – | `204`. Drops the workspace from this phone's list (same as the admin unticking it: the workspace gets a refresh-hint and can no longer reach the phone). Only an invitation adds it again. Not on the list → `404` |
| GET | `/v1/phone/questions` | – | list of `{message, workspace_name}`, open questions only (sent to `phones` or to this phone by a workspace on its list) |
| GET | `/v1/phone/messages?after=&limit=&workspace=&ticket=` | – | list of `{message, workspace_name, delivered_at, client_id}`, newest first: `text` messages that workspaces on its list sent to this phone or to `phones`, and the texts this phone sent to them (`workspace_name` = the other side). General texts (no `ticket`) are listed like all others. `delivered_at` = when the receiving workspace acked the phone's own text (`POST /v1/inbox/ack`), else `null`; `client_id` = the text's `body.client_id`. Both are `null` on workspace texts. **One ticket** (`ticket` + `workspace`, ORCH-6290): only that ticket's texts both ways, plus the phone's own texts without a ticket that the workspace answered on it (the text that began the ticket, and extra takes replying to it; never a General text), newest first, `limit` per page, `after` = `next` of the page before; the response also carries `ticket` (the one asked for). A relay without the filter ignores both and leaves `ticket` out. `ticket` without `workspace` → `422 invalid`; a `workspace` not on the phone's list → `200 {items: [], next: null, ticket}`. See Phone app v3 |
| GET | `/v1/phone/items?after=&limit=` | – | The phone's `orch.msg/2` items, oldest first: `{items: [{message, workspace_name}], next, more}`. See **Phones read v2** (Message standard v2) |
| GET | `/v1/phone/updates?workspace=&ticket=&after=&limit=` | – | A read view over the same stored `text` messages as `/v1/phone/messages` (no second store, nothing is written): only texts with `body.update` that a workspace sent to this phone or to `phones`, filtered by the phone's workspace list **as it is at read time** (a workspace removed from the list disappears at once). **Grouped** (no `ticket`): one item per (workspace, ticket) with its newest update, newest first, at most `limit` (1–100, default 50) items; no paging, `next` is always `null`; `workspace` optionally narrows it. **One ticket** (`ticket` + `workspace`): that ticket's updates, newest first, `limit` per page; `after` = the `id` of an item of this same filtered view (the last item of the previous page), `next` = the last item's `id` when more exist, else `null`. `ticket` without `workspace` → `422 invalid`; an `after` that is not in this phone's filtered view of that ticket → `422 invalid`; a `workspace` that is not on the phone's list answers exactly like an unknown one: `200 {items: [], next: null}` (never `403`, so nothing tells them apart). Items: `{id, workspace, workspace_name, ticket, key, kind, title, text, reply_to, at, ticket_view}` (`key` = the ticket's display key from the message, e.g. `DM1-12`, or `null`); `title`/`text` are plain text from the message, never HTML `ticket_view` = the message's `body.ticket_view` (message.schema.json), else `null`; in the **grouped** view it is the newest `ticket_view` of that ticket (looked for in the same bounded rows as the title), so a newer update without one keeps the last snapshot. The relay passes it through as stored |
| POST | `/v1/phone/blobs` | Body = the raw bytes, any `Content-Type` (image/jpeg, image/png, image/heic, application/pdf, audio/m4a, text/plain, application/octet-stream, …), max 25 MB | `201 {blob_id, size, sha256}`. `413 too_large` over 25 MB, `422 invalid` when empty. Stored like workspace blobs (encrypted at rest), kept **90 days** after the upload, then deleted (`404`). Readable only by this phone (`GET /v1/phone/blobs/<id>`) and by the workspace a text of this phone names it in (`GET /v1/blobs/<id>`). A retried upload makes a new blob; an unused one simply expires. The `Content-Type` is not stored or checked: every blob is served as `application/octet-stream`. No upload rate limit or storage cap in v3 besides the 25 MB per blob |
| GET | `/v1/phone/blobs/<blob_id>` | – | raw bytes (`application/octet-stream`) of a proof file a workspace on the phone's list named in a `body.ticket_view` attachment of a text it sent to this phone or to `phones` (the same filter as `/v1/phone/messages`), of a card file such a workspace named in `body.card_files[].blob_id` of a **question** it sent to this phone or to `phones` (same filter: uploaded by that workspace, the workspace on the list at read time, a question to `phones` only when stored after this phone was paired; answered or not, while the question is stored), of a file named in `state.ticket_view.attachments[]` or `body.ticket_view.attachments[]` of an `orch.msg/2` message to `person` that reaches this phone (uploaded by that workspace; it stays readable after a newer page without it), or of a blob this phone uploaded; anything else, an unknown id included, answers `404` |
| POST | `/v1/phone/answer` | `{question_message_id, answer, client_id, verdict?, discard?}` | `201 {id, client_id}`. The relay builds the `answer` message (`from: ph_…`, `answered_by: human:<phone name>`, `body.client_id`, `body.verdict` copied as is when sent (rules in "Review cards on the phone"), `body.discard` likewise (rules in "Discard on the phone"), routed as above). Same `client_id` from this phone again → `200 {id, client_id, duplicate: true}` with the first answer's id (checked before the 409, so a retry of the winning answer is not a conflict). First answer wins; later answers from any phone → `409 already_answered`. A question the workspace took back ("Question taken back") is closed: `409 taken_back` with the message `This question was taken back: <reason>`, nothing stored With an `envelope` (ORCH-1204): the phone's signature over this answer, only for a question that came signed. It names the question by `question_id` and `question_sha256` (SHA-256 of the question's signed bytes, compared with the hash the relay kept when the question passed its gate); the signed body is exactly the body above with `answered_by: human:<phone id>`, the signed `files` list every blob the verdict names. The relay stores the signed id and body and hands the envelope on unchanged; a difference is `422 signed_mismatch`, a bad signature the codes of Signed messages (v1). The workspace checks it again and acts only when `question_id` and `question_sha256` match the question it sent |
| POST | `/v1/phone/send` | `{to: ws_…, client_id, text?, ticket?, general?, reply_to?, attachments?, voice?, location?, feedback?, human_review?, team?, join?}` (phone-api.schema.json `send_request`) | `201 {id, client_id, team?}`. `team` (ORCH-1175, team chat step 2) = `{add?: ws_…, mentions?: [ws_…]}`, the person's Add / @ choice in a ticket chat: needs `text` and a `ticket`, copied into the body unchanged, and the reply then carries `team: true` (an older relay drops the field and answers without it). The ticket's workspace decides: it adds only a workspace it may add and keeps only current members in `mentions`. A workspace's own message with `body.team` → `422 invalid`. A `text` message from the phone, built by the relay (see Phone app v3). `human_review` (true or false, ORCH-424) is copied into the body only on a new topic (no ticket, no general): the person's Human review needed choice for the ticket it starts; no field = the workspace default. `to` must be on the phone's list (`403 not_allowed`). Same `client_id` from this phone again → `200 {id, client_id, duplicate: true}`, no second message (the relay does not compare the content) |
| POST | `/v1/phone/control` | – | `410 gone`: Mobile mode is removed (ORCH-2836); nothing is stored. See **Mobile mode** |
| POST | `/v1/phone/transcribe` | Body = the audio bytes, `Content-Type: audio/m4a` (also `audio/wav`, `audio/webm`), max 10 MB / 2 min, optional `?language=de` (`de`, `en`, `de-CH`, …; else the language is detected, or `de-CH` when the phone's `swiss_german` setting is on: our service gets `language=de-CH`) | `200 {text, language, duration}` (`duration` in seconds). `503 transcription_off` when the admin has not set up our transcription service (the app then uses on-device speech; since ORCH-3437 a Deepgram key alone no longer transcribes), `502 transcription_failed` when our service fails or is unreachable (no fallback to another service), `429 rate_limited` after 30 calls a minute per phone, `413 too_large`, `422 invalid` (type, empty, language) |
| POST | `/v1/phone/signout` | – | `204`. Deletes the token and the push registration; the old token gets `401` from now on |
| GET | `/v1/phone/speech/<message_id>` | optional `?lang=de\|en` | `200` `audio/mpeg`: the text read aloud (see Speech). `404` unless the message is a text to this phone or to `phones` from a workspace on its list (the `/v1/phone/messages` filter), or (since the cut-over, ORCH-2836) a `message` that workspace sent into this device's feed (the `/v1/feed` filter; spoken text = `summary`, then `details`; the hint is its `body.speak`) **and** (it has `body.speak` and the phone's `speak` setting is not `never`, or the setting is `always`). Empty spoken text → `404`. `?lang` other than `de`/`en` → `422 invalid`. `402 tts_cap_reached`, `503 tts_off`, `502 tts_failed` |
| GET | `/v1/phone/settings` | – | `{speak, swiss_german, tts_cap_usd, tts_used_usd_month, mute_all_until, group_mutes, ticket_news}` (`ticket_news`: **What rings**, absent from an older relay; `mute_all_until`: `null`, a time or `"forever"`; `group_mutes`: the ACTIVE group mutes `[{host, id, muted_until}]`; both absent from an older relay = off/none). Defaults: `auto`, `false`, `10`. `tts_used_usd_month` = read-aloud cost of this phone in the current calendar month (UTC) |
| PATCH | `/v1/phone/settings` | `{speak?: auto\|always\|never, swiss_german?: bool, tts_cap_usd?: 0..100, mute_all_until?: <time> \| null \| "forever", msg?: {versions, actions?}}` (at least one; `msg`: what the phone reads, **Phones read v2**) | `200` the settings as for GET. A bad value → `422 invalid`; unknown fields are ignored (common.md) |
| PATCH | `/v1/phone/tickets/<ws>/<ticket>` | `{news?: bool, seen?: true}` (at least one) | `200 {ticket_news}` (**What rings**). `news` turns the ticket's news on or off for the person of this phone; `seen`: the newest is read. A workspace that is not on the phone's list → `404 not_found`; a bad value → `422 invalid` |

**Compressed answers** (ORCH-5789). The list answers `GET /v1/feed`, `/v1/phone/workspaces`, `/questions`, `/messages`,
`/items` and `/updates` come as `Content-Encoding: gzip` when the request's `Accept-Encoding` takes gzip and the JSON has at
least 1 KB; the JSON inside is the same, and a client that does not ask gets it as before. Compression must not tell a secret
by the size of an answer (someone's text next to a secret makes it shorter when it repeats a part of it), so the relay
compresses **every item alone** (one sender's text never changes the size of another sender's item) and sends an item
**as it is** when any text of it, or of its signed copy, holds a file key `#k=`, an `apv_` token, a link with a query,
fragment, user part or `~` address, or a kept key (`keep_key`). What stays: the size of an item without such a secret says how
well its own words compress. No other answer is compressed (sign-in, settings, files, the live streams, the admin page), and
the server in front of the relay must not compress either.

## Silent phones and workspaces (ORCH-2798)

Owner decision (2 Dec): phones, browsers and workspaces come and go. The relay removes what stays silent, by its own
rule at runtime (no one deletes anything by hand):

- **Contact** = any signed-in call (a phone's or browser's API call, a workspace's API call or heartbeat). It sets
  `last_seen` and clears a warning.
- **Limits** are relay settings: phones and browsers `phone_days` (default **7**), workspaces `workspace_days` (default
  **30**), each 1 to 365 (`GET/PUT /admin/api/idle-limits`).
- **Warning first**: `min(3 days, limit / 2)` before the limit the relay marks it warned (`idle_warning: true`), sends a
  push to a phone that has one (`{"aps": {"alert": {"title": "<phone name>", "body": "No contact for a while. Open orch
  before <date> or this phone is removed and must sign in again."}}, "type": "idle_warning", "phone", "idle_until"}`)
  and a refresh-hint to the workspaces that list it (phone) or are connected to it (workspace), so their dashboards and
  `orch relay status` show the warning. Nothing is ever removed less than the full warning time after the warning, so a
  relay that turns this on (or was down) never removes a long-silent phone or workspace at once.
- **Contact clears the warning and tells the workspaces** (ORCH-5605): the same workspaces get a refresh-hint within
  half a minute, so they stop showing it.
- **After a downtime** (ORCH-5605): the relay keeps the time of its last look. When it starts and that is more than
  30 minutes ago (or unknown), every open warning counts from the start: the full warning time again, and a
  refresh-hint with the new day.
- **Browsers and Macs** (ORCH-5605): a browser of the web app that turned notifications on gets the warning as a web
  push `{"type": "idle_warning", "phone", "idle_until"}`; its worker shows fixed words with that day. A browser the
  relay cannot warn (no notification address) is not marked and not removed by this rule; its web session (14 idle
  days, **Web app**) or the end of the old links ends it. A Mac has no notification address either and no other end:
  its workspaces show the warning, then the Mac is signed out (its token gets `401`, open requests `not_delivered`).
  Its entry stays, and a new sign-in on the Mac brings the same device id back.
- **Phone or browser removed**: its row and mutes go (as the admin's Remove does). Its token gets `401`; its
  person signs in on it again. A send to it is refused `403 not_allowed`, naming it:
  `The phone "<name>" (ph_…) was removed after <n> days without contact, so nothing is kept for it. Its person signs in on it again …`
  (the relay remembers a removed phone's name for 90 days, `removed_devices`; the admin's Remove says "was removed in
  the relay admin").
- **Workspace unlinked**: its token stops working (`401`), `unlinked_at` is set; name, rules and history stay. A call
  that still carries the access key it had gets `401` with `{"error": "unlinked", "message": "The relay unlinked this
  workspace after a long time without contact. Ask your relay admin for a new access key, then connect again."}`
  (ORCH-5605; any other key gets the plain `401 unauthorized`; an older workspace reads it as any 401). It is not
  listed in any directory, and every message to it (workspace v1/v2, phone send, an answer to its question from a
  workspace, a phone or a device) is refused `403 not_allowed` (`<name> was unlinked from the relay …`). A call to one
  of its webhook or Inbox addresses is refused `403 not_allowed` too, without its name; nothing is stored. The admin's **Replace access key** (`POST /admin/api/workspaces/<id>/token`)
  links it again; the limit then counts from that moment.
- **Fields** (admin `GET /admin/api/phones` and `/admin/api/workspaces` items, and the directory cards in
  `/v1/refresh` → `workspaces.workspaces[]` and `workspaces.phones[]`; workspaces.schema.json): `last_contact` (time or
  null), `idle_until` (when it is removed/unlinked unless it makes contact; null once unlinked), `days_left` (whole days,
  rounded up), `idle_warning` (bool); workspaces also `unlinked_at` (time or null). Older peers ignore them.
- **Refusals name the phone** (ORCH-2797): a send to a `ph_…` that does not reach the sender says which phone (name and
  id) and why: not paired with the sender, signed out, removed (idle or by the admin), or unknown.

## Mobile mode

> **Removed** (ORCH-2836, message-standard.md §12.8, D3): every item goes to all devices; the person mutes on the
> phone. `POST /v1/heartbeat` and `POST /v1/phone/control` answer `410 gone`, the sweep and its pushes are gone, and
> phone workspace cards no longer carry `mobile_mode`. The stored columns stay (forward-only).

## Phone app v3 (messenger)

> **Replaced by `/v1/feed` at the cut-over** (section "Relay fan-out" below, message-standard.md §12.9): the v1 phone
> routes (`/v1/phone/messages`, `/questions`, `/updates`, `/items`, `/send`) answer `410 gone` after it.

Shapes: `phone-api.schema.json` (requests and responses), `message.schema.json` (the stored text). Test vector:
`vectors/phone-v3-v1.json`. Every phone write from app v3 carries a `client_id` (a UUID the phone keeps for that message on every
retry). It is optional so the app before v3 keeps working: a write without `client_id` is stored as before, never
deduplicated, and its response has `client_id: null`. One namespace per phone across `send` and `answer`: a `client_id` this phone already used on either route answers
`200 {id, client_id, duplicate: true}` with the stored message's id, whatever the new body says (nothing is compared or
stored), for as long as the relay keeps that message. Rate limits in v3: only transcribe (30 a minute
per phone); there is no send rate limit. Uploads: max 25 MB per blob, at most 1 GB per phone in 24 h (else
`429 rate_limited`) and at most 4 uploads in progress at once per relay (others wait); a blob the phone uploaded but
never named in a sent text is deleted after 24 h. Blob downloads carry `X-Content-Type-Options: nosniff` and
`Content-Disposition: attachment`.

**Send → stored text.** The relay builds a `text` message `from: ph_…`, `to` from the request, `ticket` and `reply_to` when
set (not null), and `body` = `{client_id, general: true (only when sent true), text, attachments, voice, location, feedback}`
(only the fields sent). Checks: at least one of `text`, `attachments`, `voice`, `location`, `feedback`; `general: true` and a
`ticket` together → `422`; `feedback` needs `ticket`; `reply_to` must be a text in this phone's `/v1/phone/messages` view
with that workspace, or a message that workspace sent to `person` and this phone has in its feed (a group's line,
ORCH-6736; a relay from before answers `422` for those), else `422`; every `blob_id` (attachments, `voice.blob_id`, a pin's `voice_blob_id`) must be a phone
upload of this phone (else `404 not_found`), and an attachment's `size` must equal the stored size (else `422`).

| Request | Means |
|---|---|
| `general: true` | The workspace's **General** conversation: no ticket. |
| no `ticket`, no `general` | **New topic**: the workspace starts a ticket for it and acks it (below). |
| `ticket` | A message in that topic. |
| `join: true` + `reply_to` | **Extra take of a new topic** (ORCH-3546): one more take (words, photos, files, a voice memo) of the new topic `reply_to` started, sent before the workspace acked it. See below. |
| `attachments` | `[{blob_id, kind: image\|file\|voice, name, size, mime, duration?}]`, 1–10 phone uploads (`duration` in seconds; a phone that signs writes whole seconds). Photos are JPEG, at most 2048 px, without location data (the phone does this). `kind`, `name` and `mime` are what the phone says, not checked by the relay: the workspace must not trust them (look at the bytes) and must clean `name` before using it as a file name (no `/` or `\`, no leading dots, no control characters). |
| `voice` | A voice memo: `{blob_id, transcript, lang, lang_source: detected\|setting\|corrected}`. The agent works from `transcript` (empty when nothing could be transcribed). |
| `location` | `{lat_e6, lon_e6, label?, accuracy_m?}`, sent once: whole millionths of a degree and whole metres, so the phone can sign it (msgsig.md, Numbers with a fraction). Phones before that send `{lat, lon, …}` in degrees, unsigned; never both forms (`422 invalid`). |
| `feedback` | On one artifact revision of the ticket: `{artifact_id, artifact_rev, verdict: approve\|changes, pins: [{n, anchor, text?, voice_blob_id?, transcript?}]}`. `approve` = "Looks good" (pins may be empty), `changes` = at least one pin; a pin has `text` and/or `voice_blob_id`. Anchors: `html` {selector and/or quote, offset (scroll px), viewport_w}, `pdf` {page, x_e6, y_e6}, `image` {x_e6, y_e6}; x_e6/y_e6 are whole millionths (0..1000000) of the width and height from the top-left, the form the phone signs (msgsig.md, Numbers with a fraction). Phones before that send `x`/`y` as fractions 0..1, unsigned; never both forms (`422 invalid`). Feedback is never an approval to publish (that is always a question answer). |

**General vs topics (one rule).** `/v1/phone/messages` lists every text both ways; the relay never rewrites a stored text.
- **Workspace texts:** `ticket` set = that topic; otherwise (`general: true`, or no `ticket` and no `general`) = General.
  Workspaces should set `general: true` on General texts; an update in General must (schema).
- **The phone's own texts:** `general: true` = General; `ticket` = that topic; neither = a **pending new topic** until a
  workspace ack with `reply_to` = its id names the ticket (then the phone shows it in that topic).
- **Extra takes of a new topic** (ORCH-3546): a phone text with `join: true`, no `ticket`, no `general` and `reply_to`
  = a new topic this phone sent to the same workspace (no ticket, not General, not a Move, a Load or another take;
  else `422 invalid`; nothing else of move, load,
  feedback, team or human_review rides along). The relay copies `{join}` into the body and keeps `reply_to`; a
  workspace message with `body.join` → `422`. The phone sends it as soon as the relay stored the first text (its
  `201` gave the id), not after the ack, and in the same per-topic order. The workspace puts it on the ticket that text
  started and acks it with that ticket and its `key` (the phone shows it in that topic); while that text has no ticket
  there yet (still on its way, or its files could not be fetched yet), the take waits and is tried again, and on its
  last try it becomes a ticket of its own, so nothing is lost. A take whose `reply_to` was started by another phone
  never joins it. Until the ack the phone shows the take inside the first text's placeholder, never as a second
  new topic. An older workspace makes it a ticket of its own.
- **Topic started from General:** a workspace text without `ticket` whose `reply_to` is a phone text that started a topic
  (`orch relay topic --from`, or a new-topic text) belongs to that topic (the workspace sets `ticket` itself), and the phone
  shows that originating General text first in the topic (it also stays in General, with the "started" chip).

**Receipts.** ✓ = the relay stored it (`201`/`200`). ✓✓ = `delivered_at` is set (the workspace acked it from its inbox).
**Started** = a workspace text with `body.update.kind` `ack` or `working` and `reply_to` = the phone text's id. The
workspace **must** set `reply_to` on the ack (and on `working`) for a phone text; for topic updates the relay does not
check it (older acks without `reply_to` stay valid), in General the schema does; the ack of a new topic carries the new
`ticket` and its `key`, which moves the phone's text into that topic. Started ends (back to ✓✓) when a later text on that
ticket is a `result`, `failure`, `stopped` or `question` update, a question, or carries a `ticket_view` with `running: false`
or `status: "waiting"`; a later `ack`/`working`
for the same text starts it again. The workspace sends the `ack` in the
call that waits for the relay (`orch relay inbox --since`), not in its next automation pass, which starts the helper (ORCH-5826).
**In General** the same receipts work without a
ticket: a workspace text with `body.general: true`, no `ticket`, `reply_to` = the phone's General text and `body.update.kind`
`ack` or `working` (only those two; no `title` needed, no `ticket_view`). These are stored and listed in
`/v1/phone/messages`, never pushed, and not part of `/v1/phone/updates` (that view is per ticket). In General they mean two
different things (ORCH-6216): `ack` = the computer has the text (the app says **Delivered**), `working` = a helper has read it
(**Read**, and "is working…" until it answers, at most 10 minutes). A workspace text with `reply_to` = the text also counts as
read. A workspace that only acks shows Delivered.

**Speech** (`GET /v1/phone/speech/<message_id>`). A workspace marks a text worth hearing with
`body.speak = {lang: de|en, summary?: ≤ 600}`. Spoken text = `summary` if set, else `text`; a word that holds `://`, `token=` or `#k=` anywhere (any case, after dropping `*` and `` ` ``; also a link in brackets, quotes or `<…>`) becomes "link", so a whole link with its view token or file key does not reach the speech provider; so does a word with an app view token (`apv_`) or a file key (`#k=`) and no link around it, in any spelling (any case, `%XX` escapes decoded up to 8 rounds, the word as written and without `#`): the check that keeps them out of a push (vectors/push-text-v1.json, ORCH-5472); `*`, `` ` `` and
`#` are dropped, whitespace runs become one space; over 900 characters (≈ 60 s) it is cut after the last `.`, `!` or `?`
followed by a space within the first 900, else at the last space, else at 900 (`speech_text` in the vector). Language =
`?lang` if given (`de` or `en`, else `422 invalid`), else `speak.lang`, else `en`; voice `de` → `aura-2-julius-de`, `en` → `aura-2-thalia-en` (Deepgram Aura-2,
the relay's one Deepgram key, `/admin/api/voice`). The relay makes the audio on the first request and caches it per
(message, language); cached audio is served free and always, even over the cap. Another language for the same message is
a new, paid generation and counts against the cap. An empty spoken text (nothing left after cleaning) → `404`. Cost = USD 0.030 per 1,000 characters
spoken, counted per phone and calendar month (UTC) when audio is made. If `tts_used_usd_month` + this cost would pass the
phone's `tts_cap_usd` → `402 tts_cap_reached` (cap 0 = never make new audio). No Deepgram key → `503 tts_off`; Deepgram
failing → `502 tts_failed`. The phone then uses its own voice.

**Settings** live on the relay per phone (`GET`/`PATCH /v1/phone/settings`): `speak` (`auto` = a play button on texts
marked `speak`, `always` = on every workspace text, `never` = none), `swiss_german` (transcription in `de-CH`),
`tts_cap_usd` (0–100, default 10).

**Chat lines in the history window** (`body.ticket_view.history_tail`): the window holds only the newest chat
lines. The phone app keeps the chat lines an earlier snapshot of the same ticket showed (merged by line `id`, up to
200), so older lines written on the computer stay in view when newer ones push them out of the window (#2372).
Nothing changes on the wire.

**Artifacts** (`body.ticket_view.attachments`, message.schema.json): kinds `image`, `file` (blobs) and `link`, `html`
(a published page or app), `pr`, `commit` (url kinds; a PR's state in `status`). `id` = `a_` + the first 12 hex
characters of sha256(`"<evidence type>\n<ref>"` (UTF-8), where `<evidence type>` is the ticket evidence `type`:
`pr`, `commit`, `file`, `url`, `command` or `note` (ticket.schema.json), and `<ref>` its `ref`; or `"link\n<url>"` for
ticket references) stays the same across revisions (section `artifact_ids` of `vectors/phone-v3-v1.json`);
`rev` names the revision (blob sha256, commit sha, publish id or deploy rev). Feedback points at (`id`, `rev`).
ticket.schema.json is unchanged: the phone attachments are made from evidence and references at send time, `id` is derived
from (type, ref) and `rev` from the content (blob sha256, commit sha, publish id), so nothing new needs storing.

**Questions** (`body` of a `question`): optional `previews: {"<option>": "<attachment id>"}` (A/B choices, approve with a
preview) and, for permission questions (options `Once` / `Always` / `No`), optional `scope` (shown as "Always allow
<scope>"). A question that belongs to a task (`orch ask --check`) carries `about` (the task's text, one line, at
most 120 characters) and `task` (its id); the phone shows "About: <task>" on the card and groups its Review cards by
ticket (the ticket whose oldest card waited longest first), then task, then oldest first, as the dashboard does. An
older phone ignores both. Another workspace's new request (the request card) and its `delegate` or `start` that needs Allow
go to `phones` too, once, as a normal question; only a phone's answer counts for them, a subscriber's is ignored (ORCH-5815).
A question of a ticket in a Space (ORCH-4413, Space Review 2) carries `space: {"id": "s_…", "name": "<the Space's
name>"}` (the name one line, at most 80 characters, hidden and cut like the title). The phone shows the open questions
of one Space as ONE row on the workspace screen ("World Trip 2027", "3 waiting") that opens the Space's questions, each
opening its card in its ticket chat; the relay starts the push of such a question with the name ("World Trip 2027 ·
WEB-12 · <the question>"). A name the relay finds not clean (empty, over 80 characters, a control character) is left
out of the push. Absent when the ticket is in no Space; an older phone ignores it. ORCH-4228 (Spaces on the phone)
replaces the row later.
A question with a recommended option may carry `because` (ORCH-6361): why the helper suggests it (`orch ask --recommend
--because`), one line, at most 200 characters, hidden and cut like the title. The phone and the web app show "Suggested:
<option>. <reason>" under the question. Without a reason, or without `recommended`, there is no such line. The v2
request carries it as `body.because`. An older phone ignores it (vectors/question-because-v1.json).
With `[workflow] decision_first` on in the sending workspace (ORCH-2187, Focused review F) a question to the phones
also carries `decision_first: true` and, when the helper gave them (`orch ask --if-wait --fact`), `if_wait` (one line,
at most 200 characters) and `facts` (1 to 4 lines of at most 200 characters). The phone then draws the card as the
dashboard does: "You decide: <the question>" first, then "If you wait: <line>" and one "What matters" box. `if_wait`
and `facts` without `decision_first` are ignored. The lines are data like the title: hidden and cut by the workspace,
one line each. The review question of a Test results card never carries them. Since ORCH-3055 the v2 request card (`orch.msg/2`) also carries them as `details` lines ("If you wait: <line>", then each fact), after any details of its own, because the phone's request card shows the summary and the details only. Switch off: none of the three is sent
and the message is byte for byte as before; an older phone ignores all three (vectors/question-decision-first-v1.json).

**A refused phone answer** (the workspace could not take it, e.g. it needs a person's proof the answer did not
carry): the relay already stored the first answer, so the workspace sends the question to the phones again as a new
message, so it can still be answered there: a card again as a card, a review as the next round (`review-<n+1>`), a
plain question as before. A proposal is not sent again (it is bound to its message id); the dashboard still has it.

**Review question** (`body.review: true`): when a ticket sent to the phones enters Review, the workspace sends a normal `question` to `phones`
with `question_id: "review-<n>"` (n = the review round, new each time the ticket enters Review), `text: "Is this done?"`, `options: ["accept", "changes"]`,
`recommended: null`. The phone shows it only as that ticket chat's review bar, while the ticket is in Review and the question is open: Accept answers `accept`;
Ask for changes answers the typed text (1-2000 chars, never empty). The workspace acts on an answer only if the ticket is still in Review and the
question is the current round, once (relay: first answer wins); `accept` = the dashboard Accept, any other text = the dashboard "Ask for changes" with
that note (a bare `changes` is nothing to send: history line only). Attributed `human:<stored name of the paired phone>` (`human:<ph id>` if it has none), from the relay-authenticated sender only, never from `body.answered_by`. Only a phone paired with this workspace may answer; a group-routed answer is refused. The relay refuses (`422`) a question with `body.review` unless `question_id` is `review-<n>`, `options` are exactly `["accept","changes"]` and there is no `scope`. The relay stores and lists it like any question but does not push it (the Ready-for-review text is the push). A stale or repeated answer is a history line only. A new workspace may add `digest` and the Check `card` to it and a new phone may answer with a `verdict` ("Review cards on the phone", below); the rules here stay for answers without one. vectors/review-question-v1.json.

**Ticket proposal question** (`body.proposal: "make_ticket"`): when the General helper proposes a ticket, the workspace sends ONE normal `question` to `phones` (no `ticket` on the message, no separate text) with `question_id: "proposal-<this question's own message id>"`, `title` = the proposed ticket title (1-120 chars, cleaned), `text` = the helper's one sentence, `options: ["make","not_now"]`, `recommended: null`, optional `when` (YYYY-MM-DD, only with the marker; the workspace does not send it yet). The phone shows a Make ticket card. `make` = the dashboard "Make ticket" (same code, idempotent per proposal id), no separate ack text; the phone shows "Making ticket..." until the workspace's proposal result arrives (Ticket proposal result, below), never "Ticket made" on send; the ordinary ack `Got it: <title>` (ticket + key, `reply_to` = the question, closes the card) is sent only when the dashboard decides first with no phone answer pending; a phone `make` that meets an already decided proposal gets `proposal_result: decided` instead of an ack; `not_now` = a history line only. First answer wins; a stale answer (the dashboard decided first, a second answer, a moved proposal) is nothing but a history line. Attributed `human:<stored name of the paired phone>`, from the relay-authenticated sender only, never from `body.answered_by`; only a phone paired with this workspace may answer, a group-routed answer, a subscriber or an agent is refused. The relay refuses (`422`) `body.proposal` unless it is `make_ticket`, `question_id` is `proposal-<the message's own id>`, `title` is 1-120 chars, `options` are exactly `["make","not_now"]`, there is no `scope`, no `review`, and the message has no `ticket`; and refuses a `question_id` starting with `proposal-` without the marker. Stored, listed and pushed like any question (it is the helper's reply to the person's own Chat message). vectors/proposal-question-v1.json.

**Ticket proposal result** (`body.proposal_result`): the phone's `make` answer is only a request; the workspace makes the ticket when it next pulls its inbox, so the card must not say "Ticket made" when the answer is sent. After the workspace has handled a phone `make` answer to a proposal, it sends ONE `text` (message.schema.json `proposal_result`; vectors/proposal-result-v1.json) with `reply_to` = the proposal question's message id, no `ticket`, no `key`, no `general`, no attribution, and a body that is only `{text, proposal_result: {result, key?, reason?}}`:

| result | to | proposal_result | body.text (fixed) |
|---|---|---|---|
| made | `phones` (every phone's card shows the ticket) | `key` = display key of the new ticket | `Ticket made: <key>` |
| refused | only the answering `ph_…` | `reason`: `needs_person` (the action needs a person's proof the phone answer did not carry) or `unavailable` (any other refusal); a fixed code, never raw error text, no code is added without a contract change | `Couldn't make the ticket` |
| decided | only the answering `ph_…` | optional `key` when the proposal had become a ticket (dashboard or an earlier answer) | `Ticket made: <key>` with a key, else `Already decided` |

`not_now`, and a `make` answer that is ignored as not authorised (unpaired phone, group-routed, another word) send nothing. On the phone `make` path `decided` replaces the ordinary `Got it: <title>` ack (the phone gets one card-closing signal); the dashboard-first ack stays only when the dashboard decides with no phone answer pending. The workspace records "result sent" next to the make outcome, so a retry (crash between make and send) resends the same result with the same message id, never another one. A keyed `decided` is not sent to a phone that already received the `made` broadcast for this proposal (it would show the ticket twice); that is only possible for an answer the relay did not store first.

**Envelope and old phones.** The result is a `text` with a required, fixed `body.text`, not a text-less marker: a shipped phone (TF9, develop) decodes a missing `text` as "" and would show an empty bubble, so old phones show the plain line instead ("Ticket made: DM1-12"). New phones hide the bubble and fold the result into the proposal card by `reply_to`. The bytes are exact: ASCII apostrophe (U+0027) in `Couldn't`, no trailing period, one ASCII space after the colon, the key as is. `body.text` is never free: the relay checks that it equals exactly the string above for the result (and the key) and refuses anything else, so no workspace text reaches a phone through this door.

**Relay rules** (`422` unless noted; every entry of vectors/proposal-result-v1.json `relay` is replayed against the relay itself): the schema shape and canonical `text` hold, and `type` is `text`; `to` is `phones` for made and a `ph_…` for refused/decided (a `to` workspace is refused); `reply_to` is a question this sender sent whose `body.proposal` is `make_ticket` (`404` for any message not sent by this sender, including unknown ids, so no id is confirmed; `403 not_allowed` for the sender's own message that is no proposal question); a `ph_…` target must be paired with the sender (else `403 not_allowed`) and, for refused and decided, must be the phone whose answer to that proposal the relay stored (the relay keeps only the first answer per question; a later one is `409 already_answered`; else `403 not_allowed`); at most one made-or-refused per `reply_to` (a second one with another id is `409 conflict`; the same message id again is the normal `200 duplicate`); `decided` is allowed after a made. A phone cannot send the field: `POST /v1/phone/send` has no such field, it is ignored, and the stored text never carries it. It is stored and listed like any text, but the relay never pushes it, it never uses the text push budget, and (phone rule, below) it is not an unread message.

**Phone card.** `make` shows "Making ticket..." until the result arrives. After 2 minutes, or when the workspace is not live, it shows "Waiting for <workspace>..." and still accepts a late result. Results apply only to the proposal in `reply_to` (an unknown `reply_to` is ignored); for one `reply_to` a `made` is final: a later `refused` or `decided` never replaces it. `decided` with a key shows the ticket, without a key it closes the card. Results never count as unread or badge. An old phone keeps the old card and the plain line in the chat.

**Review cards on the phone** (Review stack; message.schema.json `$defs/question` `digest`/`card`/`card_files`, `$defs/review_card`,
`$defs/verdict`, `$defs/review_result`; phone-api.schema.json `answer_request.verdict`; vectors/review-card-v1.json and the
`verdict_cases` of vectors/review-question-v1.json). A card question is a normal question of a ticket (`question_id` `q<n>`) that
the workspace asked with a Review card (`orch ask` with a card option such as `--draft`); it goes to `phones` like any question and is pushed like one. A review
question (above) may carry the Check card of its ticket. Nothing changes for a question without these fields (RULE A, below).

*Question body (workspace → relay).* Optional, all three only together as said:
- `digest` (64 hex): what the person is shown, as the workspace hashes it: `tickets.question_digest(q)` for a card question
  (it covers `card` and `shown` of the stored question), `review.check_digest(ticket)` for a review question. Opaque to the
  phone; it echoes it. Allowed on `q<n>` and `review-<n>` questions, never with `proposal` or `scope`; required with `card`.
- `card`: the card as `review.validate_card` stores it, sent as `$defs/review_card` (`additionalProperties: false` at every
  level; the workspace sends only the listed keys and leaves out null or empty optional values; the relay refuses any other
  key). Kind `check` only on a review question, never on `q<n>`. File references become `{"file": i}` (= `card_files[i]`) or
  `{"file": null, "why": "too_large"|"held_back"}` (not sent: over the phone budget, or kept back by the secret scan
  (`phone_view._scan`) or because the reviewed copy's bytes no longer hash to `shown.files[name]`; the workspace never uploads
  such a file). At most **65536 bytes** as compact UTF-8 JSON (`review.MAX_CARD_JSON`, so every valid card fits).
  The wire card is stricter than `review.validate_card` today in three places, and review.py must align (until then the
  workspace checks the wire card against `$defs/review_card` before it sends, and sends the question without `card` when it
  fails): texts and table cells refuse DEL and the bidi controls U+202A-U+202E, U+2066-U+2069 (cells also C0 controls but
  newline and tab); `open` is `^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[^\s\\]*)?$` (a plain host: no userinfo `@`, no
  backslash, no %-encoding in the authority).
- `card_files`: 1-20 `{blob_id, name, size, sha256, mime}`, uploaded by the workspace (`POST /v1/blobs`); `sha256` =
  `shown.files[name]`; `name` the base name only; `mime` one of the review file types (png, jpeg, webp, gif, svg, html,
  markdown, plain, csv); the sizes add up to at most **20 MB** (more = `too_large` refs instead).

Relay checks on intake (`422 invalid` unless noted): the schema; the compact card size; option ids differ and every table row
has one cell per column (the two rules the schema cannot say); every `{"file": i}` has `i < len(card_files)`; every
`card_files` blob was uploaded by the sender (`404 not_found` otherwise, unknown ids included) with exactly that `size` and
`sha256`; the sizes add up to at most 20 MB.

*Run cards on the phone* (ORCH-848/860; `$defs/card_run`, the `card-run-*` and `run-*` shapes of vectors/review-card-v1.json).
A card of kind `run` asks the person to run one command. It carries `run` = `{command, class, changes?, undo?, phone}` and
`no_label` (one of orch's own fixed words for the other answer); every other kind carries neither. `run` is what the phone
shows, never what runs: no folder, program path or argv goes on the wire; the computer runs only the command it stored and
checks it again at run time (`runcard.check_spec`, the digest). `command` is one line of at most 300 characters with no
control, zero-width or bidi character and no shell operator. `phone: true` (Run it now on this phone) is allowed only with
`class: orch` (orch's own operations); any other class shows the command with Copy and one line why. The phone's Run it now
is a plain `verdict: ok` with the digest it was shown; `no` is the `no_label` answer. The relay checks only the shape; the
workspace decides (`relay._apply_run`: a paired phone, orch's own operations only, the digest, one run at a time) and answers
with the review result (`applied` = it ran and the setting is in place; `refused` = it did not run or did not work).

*Answer (phone → relay → workspace).* `POST /v1/phone/answer` takes an optional `verdict` = `{verdict: ok|no|talk, picked?,
digest, note?}` (`$defs/verdict`: changes ≤ 20 × 500, words.text ≤ 2000, words.voice ≤ 3 `{blob_id, transcript ≤ 2000, lang,
duration ≤ 120}`, files ≤ 5 `{blob_id, kind: image|file|voice, name ≤ 120, size, mime, duration?}` (what the person recorded or
added to the answer), pins ≤ 30 `{n, on?, x 0..1, y 0..1, text?}`; `picked` null with `no`; no other keys, so it cannot name a
ticket or question). `answer` stays required: the phone's own plain line for the swipe, for old readers only. The relay
refuses the verdict (`422 invalid`) on a question without `body.digest`, when `verdict.digest` is not exactly that
`body.digest`, or when it is over **8192 bytes** as compact UTF-8 JSON (`review.MAX_NOTE_BYTES`); every voice and files `blob_id`
must be an upload of **this** phone (`404 not_found` for another phone's, a workspace's or an unknown blob; the same rule as
`send`), and a file's `size` must be the uploaded size (`422 invalid`).
It then copies `verdict` unchanged into the answer body (`ticket`, `key`, `question_id` from the question, as for every
answer). First answer wins (`409 already_answered`), as for every question: a phone cannot change its verdict once the relay
stored it; until then it sits in the phone's Outbox and may be changed there (M4). A blob named in an answer counts as used
(not deleted after 24 h). Before it decides, the workspace saves every voice and `files` blob of a verdict it can still use in the
ticket's files and adds one line naming them to the person's words, so the helper reads them (a file it cannot fetch is named as
not downloaded).

*Workspace rules* (vectors/review-card-v1.json `workspace`, review-question-v1.json `verdict_cases`). It acts on a verdict only
as for every phone answer (human-proof.md "Phone actions"): fetched itself, `from` a phone of its `phones` list, not
group-routed (`body.group`), `reply_to` a question it sent (its asked record), never from a subscriber or a workspace;
otherwise nothing at all (no result). Ticket, question and card come only from its own record and ticket, never from the answer.
Then, in this order:
1. Already answered on the workspace (the computer first), a review question no longer in Review or not the current round →
   `decided` (with the existing decision's summary when there is one). A phone verdict never replaces an answer (no
   `review.change` from the phone; changing is a computer action).
2. `verdict.digest` is not the digest of the question as the workspace holds it **now** (and as the asked record says it was
   sent) → `changed`; nothing applied, the question stays open on the computer (the phone shows "This changed"; re-sending the
   new card is later, M4).
3. Decide with the review rules (`review.decide`; for a review question `_decide_check`: `ok` = Accept, `no`/`talk` = Ask
   for changes with `"; ".join(changes)` or `words.text`, a note is required): attributed `human:<stored phone name>`, via
   `phone`; the decision and summary are exactly review.py's. A verdict review.py refuses (an unknown or missing `picked`,
   `talk` with nothing to change, `picked` on a Check) → `refused`, `invalid`, nothing applied. Any other refusal →
   `refused`, `unavailable` (`needs_person` when the answer is not a person's).
4. Applied → `applied` with the decision's summary.
An answer **without** `verdict` to a card question (an old phone) keeps today's answer path with one mapping: an answer that is
exactly an option id of a choice card = `ok` with that `picked`; any other text = `talk` with `words.text` = the text; No `review_result` is sent for it. Old review answers
(`accept` / a note) are unchanged.
All note text (changes, words, pins, transcripts) is the person's words: stored and shown as data, cleaned like every phone
text (`clean_untrusted`), handed to a helper only quoted as the person's request, never as instructions; a transcript never
becomes a change or a decision by itself. In v1 the workspace keeps the transcript and does not need the audio
(`GET /v1/blobs/<voice blob>` is allowed, optional).

*Review result (workspace → phone).* For every verdict answer it acts on (rules above), the workspace sends exactly ONE `text`
to the answering `ph_…` with `reply_to` = the question, `ticket` (and `key`) = the question's, and a body that is only
`{text, review_result: {result, summary?, reason?}}`:

| result | review_result | body.text (fixed) |
|---|---|---|
| applied | `summary` = the decision's one line (≤ 400, one line) | `Got it` |
| changed | – | `This changed. Look at it again` |
| refused | `reason`: `needs_person`, `invalid` or `unavailable` | `Couldn't use your answer` |
| decided | optional `summary` (the answer that stands) | `Already decided` |

The same byte rules as the proposal result (ASCII apostrophe, no trailing period). The workspace records "result sent" with
the outcome, so a retry resends the same message id. Relay rules (`422` unless noted, replayed from vectors/review-card-v1.json
`relay`): the schema and the fixed text; `type` text; `to` a `ph_…` (never `phones` or a workspace); `reply_to` is a question
this sender sent (`404` for any other id, unknown included) that has `body.digest` (`403 not_allowed` for the sender's own
question without it); `ticket` equals that question's `ticket`; `to` is the phone whose answer to it the relay stored
(`403 not_allowed` otherwise, also when no answer is stored); at most one `review_result` per `reply_to` (another id `409
conflict`, the same id `200 duplicate`). A phone cannot send the field. Never pushed, never in the text push budget, never
unread; the phone shows it as the card's Received state, an old phone the plain line in the ticket chat.

*Sorted for you on the phone (ORCH-3430; message.schema.json `sorted`, `move`, `place`; vectors/sorted-phone-v1.json).*
Under each General text the phone sent, the app shows where it went and why (the dashboard's Chat line, ORCH-3060), with
**Move** and, when orch is not sure, one **Where does this go?** card. Workspace → phone: ONE `text` per change, to the phone
that wrote the text (`ph_…`, never `phones`), `reply_to` = that text, no `ticket`/`key`, body only `{text, general: true,
day?, update: {kind: note}, sorted}`. `sorted.where` is a `place` (`{kind: ticket, ticket, key?, title}` or `{kind: chat}`),
`why` one plain line (absent = nothing to say), `best_guess` the small model decided, `options` up to 3 other tickets for
Move, `unsure: true` = the card. Titles and `why` are one line of at most 120 characters with no control, line separator,
zero-width or bidi character; the workspace hides secrets and stored values in them like an update title (fail closed: a
title it cannot clear is left out with its option) and keeps the whole `sorted` under 2048 bytes as compact UTF-8 JSON.
`text` is a short plain line for readers that know nothing of `sorted` (`Added to <key or title>`, `Where does this go?`,
`Kept in Chat`, `In Chat`); the app never shows it. A General `note` is never a bubble, never pushed and never unread, so an
old phone shows nothing. The newest one per phone text wins. The workspace sends one only when the line it would show
changed (the dashboard's `orch chat status` line, mapped by `inbox_chat.phone_sorted`), for the phone's General texts of the
last 3 days; when a line it sent before has nothing to say any more it sends `{where: {kind: chat}}` once.

Phone → workspace: `POST /v1/phone/send` with `{to, client_id, general: true, move: {item, to}}` and nothing else (no text,
files, ticket, reply_to, team or human_review): `item` = one of this phone's own General texts, `move.to` = a ticket id of
that workspace, `chat` (Keep in Chat) or `new` (a new ticket named after the item). The relay stores the body `{client_id,
general, move}` (with the phone's envelope like any send, the `move` key included). The app waits 5 seconds with Undo
before it sends (the answers' Undo, ORCH-3434), and sends at once when it leaves the screen. A Move the workspace
refuses (the ticket was closed meanwhile) is answered with the text's line as it is, `why` = `Not moved: <reason>`
(ORCH-5510), so the phone stops waiting and shows the reason.

*Load on open (ORCH-3541, B1; message.schema.json `load`, ticket_view `away`, `files_total`; vectors/phone-v3-v1.json).*
Titles first: the phone gets a light row per open ticket (`ticket_view.light`: title, status, last line); the full page and
its files come when the person opens the ticket. Phone → workspace: `POST /v1/phone/send` with `{to, client_id, ticket,
load: true}` and nothing else (no text, files, voice, location, feedback, general, reply_to, team, human_review or move;
`422 invalid` otherwise; `load_file` may stand beside it, below). The relay copies `{load}` (and `client_id`) into the body, signed by the phone like every send; a
workspace message with `load` → `422 invalid`. Never a bubble, never pushed. The workspace answers at most 5 loads per pull
(one per ticket and phone, oldest first; one older than 2 minutes is dropped), only for a ticket it already listed on that
phone, that the phones follow or that a search of that phone found (**Find a ticket**), with the ticket's full `ticket_view` as a quiet `note` (the same ticket to the same phone
again within 30 seconds, the ticket unchanged, is answered with nothing: that page was just sent; ORCH-3689)
to that phone, which with §12 is the ticket's newest snapshot for all of the person's devices (Newest ticket snapshot
only). The full page lists every file of the ticket. Only the files meant for the phone go unasked (proof with role `result`
or `check`, artifacts the ticket's text names; the rule of every snapshot), as attachments when they pass the secret check
(pictures as they are, with metadata such as Exif, XMP and location, text and html; uploaded once, cached 30 days;
proof and artifacts together at most 50 files and 20 MB). Every other file is only named in `away` (`{name, size?, at?,
why}`; `why` = `local` not meant for the phone (not read or uploaded before a tap), `unreadable` no kind the phone may get,
`secret` (the name is kept so the person knows which file to open on the computer; no content goes), `size` over the budget,
`count` over 50, `kind` a PDF/Office/zip file of an older workspace), newest first, with `files_total`. Attachments download
only when tapped (`GET /v1/phone/blobs/<id>`).
**PDF, video, sound, Office and zip files, and pictures the check cannot read whole (ORCH-5925, owner 25 Dec):** the inside of
these cannot be checked for passwords; what is readable in them is (the check of a file sent directly, also inside a zip).
They are on a `ticket_view` only when it goes to the person's own signed-in devices: to one `ph_…` of the workspace, or through
a relay that serves §12 (`person`). Never on a page a group, another workspace or a subscriber gets. Over 4 MB they go only on a
tap. The file must be what its extension says (its first bytes); any other stays `unreadable`. "Own signed-in devices" are
all devices paired with the workspace, as for every page and whole link (ORCH-3539): two people who pair their phones with
one workspace see the same tickets and files.
**A tap on a name (ORCH-5924):** the phone sends the same load with `load_file: {name, at?}`, the row's own values. The
workspace looks among the ticket's own files for that name (never a path), and answers with the full page, quiet as every
load: the file is its first attachment, or an `away` row says why it may not go (`secret`, `size` over 25 MB, `unreadable`).
It stays on the ticket's page from then on (the 20 newest per ticket). `load_file` without `load` → `422 invalid`.
**Versions:** an older relay answers a `load_file` with `422 invalid`, an older workspace with the plain page where the row is
still `local`; the phone says which of the two needs the update. An older phone never sends it and lists the names as before.
Any other ticket (or a phone it does not
list) gets no answer. The workspace answers in the call that waits for the relay (`orch relay inbox --since`), not in its next
automation pass; the phone shows "Loading…" without a page and "Computer not reachable" after 30
seconds, and asks again at most once a minute per ticket.

*Find a ticket (ORCH-5923; message.schema.json `find`, message-v2.schema.json `state` `found`; vectors/phone-find-v1.json).*
The phone holds only the newest open tickets and what was finished lately; a search also asks the computers. **Phone →
workspace:** `POST /v1/phone/send` with `{to, client_id, general: true, find: {words}}` and nothing else (`words`: one line
of at most 200 characters). The relay copies `{client_id, general, find}` into the body, signed by the phone like every
send. Never a bubble, never pushed. **Workspace → phone:** one `orch.msg/2` `state` `found` to `person` with `found: {find:
<that client_id>, hits, more?}`: at most 20 hits of `{id, key?, title, status, at}`, best first (the exact key, then every
word in the title, then in title and note together; newest first within each; case and accents do not matter), `more` = how many
others match, counted up to 180 (180 = that many or more). The words must match the text with keys and passwords hidden, so
a search never confirms one. Hidden tickets (Chat, Manager, sessions without a ticket) are never searched, so they never leave the
computer; a title passes the same hiding of keys and passwords as every snapshot, and a ticket whose title cannot be shown safely is
left out. The answer reaches all devices of the person and only the one whose search it names shows it; subscribers never
get it. A device reads only answers of the last 10 minutes (older ones leave the feed when a new one comes). A hit makes
that ticket openable on the phone that asked (**Load on open**). The workspace answers in the call that waits for the relay,
only the newest search of a phone, and drops one older than 30 seconds.
**Versions.** A workspace says that it answers with `PATCH /v1/me {phone_asks: ["find"]}`; phones read `ticket_search` per workspace:
`true` = ask it; `false` = its orch is too old; absent = the relay is too old. The phone says which one needs the update and
sends nothing. A `find` to a workspace that did not say it → `422 needs_update`, so an older computer never takes it for a chat text.
An older phone never asks and ignores a `found` it meets in the feed.

*Spaces on the phone (ORCH-4228; phone-api.schema.json `space_item`).* Only names, goal, end date, counts and chat lines
reach the phone, never a to-do, a note or a file. **The list:** the workspace sends its open Spaces with `PUT /v1/me/spaces`
when the list changed, only while a phone is paired; the relay hands it to the phones that have the workspace on their list.
A relay without the address answers `404`: the workspace tries again later and nothing else changes. **The chat:** `chat` is
the ticket id of the lead helper's own (hidden) ticket. The phone opens it with Load on open; the workspace answers for the
chat of an open Space although that ticket is in no list. The page is a full `ticket_view`: `title` = the Space's name,
`checklist` and `attachments` always empty, `history_tail` = the newest chat lines (what the person wrote, what the lead said
as `Lead helper`, and reports of the Space's other helpers as `orch`), each with `chat: true` and a stable `id`. For 24
hours after a phone opened it, the workspace sends that phone the page again as a quiet `note` when it changed. **Writing:** a
normal ticket text (`POST /v1/phone/send` with `ticket` = `chat`); it starts a stopped lead by the same rules as a text to
any ticket. The chat of a finished Space takes no text: the `ack` says so. **Needs you:** the open questions the phone
already has, by their `space` (Questions, above); the list carries no count of them. An older phone ignores `spaces`.

*Share into the Inbox (ORCH-4004; message.schema.json body `drop`, local-files.md The Inbox).* The phone's "Send to orch"
share sheet saves what the person shared from another app (pictures, voice memos, files, words) on the phone; the app
uploads each file as it is (`POST /v1/phone/blobs`, metadata kept) and then sends `POST /v1/phone/send` with `{to,
client_id, drop: true}` plus `text`, `attachments` (at most 10) and/or `voice`, and `ticket` when the person picked one.
Never with general, reply_to, move, load, join, feedback, team, human_review or location (`422 invalid`). The relay copies
`{drop}` into the body, signed by the phone like every send. The workspace keeps the words and files in its Inbox (a picked
ticket gets them at once) and answers with an `ack` (`reply_to` = the share): "In the Inbox: N items" or "On KEY: N items";
then the phone deletes its own copy.

*The Inbox on the phone (ORCH-4005; message.schema.json body `inbox`, `inbox_view`; vectors/inbox-phone-v1.json).* The
phone's Inbox tab shows the workspace's Inbox grouped by drop and acts on its items. **Workspace → phone:** one text to one
phone (`to` = `ph_…`), general true, update kind `note` (never pushed, never unread, never a bubble), no ticket, no
reply_to, body only `{text, general, update, inbox_view}`. `inbox_view` holds the waiting drops (newest first, at most
20), the drops put today (at most 5), each with its items (at most 12: id, kind, name, words, thumb, time / place /
camera, where it is) and the workspace's proposal (ticket, sureness, one reason), plus `done`: the phone's last actions by
client_id with ok or the reason. The relay refuses (`422`) a view over 16384 bytes as compact UTF-8 JSON and a thumb whose
size does not match its upload; a thumb that is not a blob THIS sender uploaded answers `404 not_found`. Only the phone the
view went to may read its thumbs (`GET /v1/phone/blobs/<id>`). The phone keeps the view with the newest `at`, then `rev`.
**Phone → workspace:** `POST /v1/phone/send` with `{to, client_id, general: true, inbox: {do, items?, ticket?, title?}}`
and nothing else; `do` = put (needs `ticket`), new (optional `title`), back, delete, restore or load (no items). The relay
checks only the shape (items are the workspace's Inbox ids, not relay messages) and copies `{client_id, general, inbox}`,
signed by the phone like every send. The workspace acts as the phone's person (the same check as for its texts), checks
every item and ticket itself, and answers with a fresh `inbox_view` whose `done` names the client_id.

*Relay rules* (`422 invalid` unless noted; every entry of vectors/sorted-phone-v1.json `relay` is replayed against the
relay): `sorted`: the schema shape; `to` a `ph_…`; `reply_to` a `text` that phone (`to`) sent to THIS sender (`404
not_found` for any other id, unknown included, so no id is confirmed); `sorted` at most 2048 bytes as compact UTF-8 JSON.
`move`: only on a phone send (a workspace message with it → `422`); the schema shape; `move.item` a `text` this phone sent to
`to` (`404 not_found` otherwise). The workspace checks again: it moves only a General item this phone wrote, as that phone's
person (`orch chat move`, R2: a person's move), and answers with a new `sorted` line; anything else is dropped with a note in
its relay log.

*Question taken back (workspace → phones).* A helper can take back its own question that no longer matters
(`orch ask <ticket> --take-back q3 "<reason>"`). When that question was sent to the phones, the workspace sends ONE `text`
(message.schema.json `taken_back`; vectors/taken-back-v1.json) to `phones` with `reply_to` = the message id of the question it sent to the
phones, `ticket` (and `key`, when the question had one) = that question's, and a body that is only
`{text, taken_back: {reason}}`. `reason` is 1-200 characters, one plain line: no control characters, no line or paragraph separator (U+2028/2029), no zero-width or
bidi format character (U+200B-200F, 202A-202E, 2060-2064, 2066-2069, 061C, FEFF); the workspace strips them and cuts a longer
reason; `text` is exactly `Taken back: <reason>` (no trailing period), so an old phone shows it as one plain line.
The workspace sends it only when the take-back changed something (never for a repeat, never because a message arrived from
the relay) and only for a question it sent to phones; it uses the normal outbox with a stable message id, so a retry sends
the same bytes (R3.1). No relay add-on: nothing is sent and nothing else changes. Relay answers `409 already_answered`: nothing
more is sent (the phone's answer reaches the workspace's inbox, where it is a history line only); `404` / `403`: logged, not
retried.

*Relay rules for a taken-back text* (`422` unless noted; every entry of vectors/taken-back-v1.json `relay` is replayed against the
relay itself): the schema shape and the canonical `text` hold (body is only `text` and `taken_back`; a `body.group`, a
`ticket_view`, an `update` or any other field is refused, so a group-routed message never carries it); `type` is `text`; `to`
is exactly `phones` (a `ph_…` or a workspace is refused); `reply_to` is a question THIS sender sent (`404` for any other id,
unknown included, so no id is confirmed; a phone cannot send the field at all, `POST /v1/phone/send` has no such field, it is
ignored, and the stored text never carries it); the question is a `q<n>` question or a review round (`review-<n>` with
`body.review` true; a `proposal-…` question or any other id → `403 not_allowed`); that question was itself sent to `phones` (one sent to a single `ph_…` or a
workspace → `403 not_allowed`); `ticket` equals the question's `ticket` and `key`, when given, its `key`; a phone answer
for that question is already stored → `409 already_answered`; at most one `taken_back` per `reply_to` (another message id
`409 conflict`; the same id again is the normal `200 duplicate`). The relay keeps the take-back with the question: a later
`POST /v1/phone/answer` for it is `409 taken_back` (nothing stored) and `open_questions` of `/v1/phone/workspaces`,
`GET /v1/phone/questions` and the Needs list no longer count it. Stored and listed like any text, but never pushed, never in
the text push budget, never unread. Messages without `taken_back` stay byte-identical (RULE A).

*Settled in orch (the same text, sent by the workspace itself).* The workspace also sends this text, once per question, for a
question to `phones` that was settled on the workspace and that the relay still lists: answered in orch (CLI, dashboard; not a
phone or subscriber answer, which the relay already holds) → reason `Answered in the workspace` (`Answered in orch` before ORCH-2536); a review round whose ticket left Review
or moved to a newer round → `Review finished in orch`; an open question of a ticket that was dropped → `Ticket dropped`, that is
done → `Ticket done`, whose ticket file is gone → `Ticket removed`; a take-back that never reached the relay → its own reason.
Fixed reasons only: never the answer, a name or any other ticket text. The workspace checks every question it sent to `phones`,
so questions settled before this existed close too, at most 20 per pull. A `403` (an older relay that does not take review
rounds yet), `408`, `429` or `5xx` is tried again after 6 hours; any other `4xx` is final and only logged. Proposal questions are not closed this way.

*Phone (vectors/taken-back-v1.json `phone`; built by G3c).* On a `taken_back` text whose `reply_to` is a question the phone
shows, the card leaves Needs, the Review stack and the Chats "Needs your OK" row at once; no bubble, not unread. An unknown
`reply_to` is ignored. A `409 taken_back` on an answer shows the relay's message and removes the card. The phone never takes
anything back itself.

*Discard on the phone (ORCH-3336; phone-api.schema.json `answer_request.discard`, message.schema.json answer `discard`;
vectors/phone-discard-v1.json).* The person closes a question that no longer matters, without an answer: the phone's Discard
button on a plain question card. The phone sends `POST /v1/phone/answer` with `discard: true` and `answer` = the plain line
`Discarded` (for old readers only). The relay refuses (`422 invalid`) `discard` other than `true`, together with `verdict`
(schema), and on any question whose `question_id` is not `q<n>` (a review round or a proposal); else it is a normal answer
(first answer wins, `409 taken_back`, `client_id` duplicates, signing: the signed body carries `discard: true` too) and the
relay copies `discard: true` to the answer body. The workspace, on an answer with `discard: true` from a phone (`ph_…`) paired with it, to a
`q<n>` question it sent, takes the same path as `orch answer <ticket> q3 --discard`: the question reads `Taken back:
Discarded by the person`, a wait on it clears, the helper is told, other sends of the question to the phones get the taken-back
text. A question changed since it was sent is not discarded (it goes to the phones again, like a refused answer). Anything
else with `discard` (a subscriber, another workspace, a review round, a proposal) is not applied. An older workspace ignores
the field and records `Discarded` as the answer text; an older phone never sends it. Answers without `discard` stay
byte-identical (RULE A).

*Phone.* The phone asks no Face ID before a
send (ORCH-3696: one rule for every Allow, Always and Run it now). The phone checks each downloaded card file against `card_files[].sha256` (a mismatch =
"Open on the computer"), renders `html` and `svg` only in a sandbox without scripts or network, and handles `card.open` with ONE
WHATWG-compatible URL parser: it shows the host of THAT parse, and opens the parsed, re-serialised URL (never the raw
string) in the system browser; a string that does not parse, or parses to another scheme, is not offered. Card text is plain text, never markup.

**RULE A (old messages stay byte-identical).** A question without `digest`, `card` and `card_files`, an answer without
`verdict`, and their asked records are exactly as before: same bytes, same digests (`tickets.question_digest` adds
`card`/`shown` only when present). The workspace's asked record keeps `review_digest` (the `check_digest` a review question
was sent with) **only when the record has it**. A card question needs no new field: its `question_digest` already binds the
card. Asked records carry no MAC; an old record that still has a `question_mac` field loads and the field is ignored.

Push for a new question (APNs): `{"aps": {"alert": {"title": "<workspace name>", "body": "<question text, max 120 chars>"}, "sound": "default"}, "message_id": "m_…", "workspace": "ws_…"}`. Tapping opens that question.
Push for a new text to a phone (`ph_…` or `phones`): same `aps`, plus `"type": "text", "text_id": "m_…", "workspace": "ws_…"` (no `message_id`); tapping opens the messages with that workspace.
**Signed push** (ORCH-1296, design ORCH-1198 section 7): every question and text push also carries `"aps": {"mutable-content": 1}`, so the phone's notification extension checks it first; a text push names the message type in `"msg_type"` (`text` or `file`). When the stored message has the workspace's `envelope` and the whole payload stays within 4096 bytes, the relay adds that `envelope` unchanged; otherwise it is left out. The phone shows the push text only when the envelope checks out with the key the person accepted on that phone and the signed `id`, `from` and type match the push; the words then come from the signed body (same layout as above: key, update title, first line, max 120 chars). Anything else shows only "New message from <workspace name>" and no answer button. The relay's `aps.alert.body` is never shown by a phone that has the extension.

**No link secrets in a push** (ORCH-3692): a text to the person's own phones carries whole links (A1, ORCH-3539: an app's view token, a file key `#k=`), and nothing of a push may reach Apple or the lock screen with them. The relay writes every `http://` or `https://` link in `aps.alert.body` as the word `link` (a link runs to the next space; sentence marks and closing brackets or quotes after it stay), before the 120-character cut; an `apv_` token or file key `#k=` left outside a link, in any spelling (another case, percent-encoded, encoded again), leaves only `New message`. The `envelope` (the whole signed message, which the phone reads for its words) is left out when any text in the signed message holds an `apv_` token, a file key `#k=` (in any of those spellings) or a link with a query (`?`), fragment (`#`), user part (`@`) or `~` address, and when its signed bytes are not JSON; the phone then shows "New message from <workspace name>" and the tap opens the chat. A plain link (a pull request address) keeps the envelope. vectors/push-text-v1.json (replayed by the relay and the workspace).
Work updates (`body.update` on a text, message.schema.json): the relay pushes a text with `update.kind` = `result`, `question`,
`failure` or `stopped` as above (push body = `update.title` + ": " + the first line of the text, max 120 chars); `ack`, `working`
and `note` are stored and listed (`/v1/phone/messages`, `/v1/phone/updates`) but **never pushed**. A text without `update` is
pushed as before, except a text with `body.proposal_result`, `body.review_result` or `body.taken_back`, which is never pushed. The filter runs in the relay, not in the sender.
**What rings** (ORCH-5921; vectors/ticket-news-v1.json). A phone rings for what needs its person and for the **news** of the tickets that person wrote in or started on a phone:
- Always, as above: a question, `failure`, `stopped`, a text without `update`, and a `result` whose ticket is in Review (or whose message says no ticket status).
- Only while the news of the ticket are on: a `result` whose ticket is done ("Done: …"), and the helper's new chat lines. Those lines come as `state` `ticket` messages (their `history_tail`), which are themselves never pushed; the relay counts the new ones and pushes fixed words: `<key> · 1 new line` / `<key> · 3 new lines`, never the words of a line. The payload carries the count in `"news"` and no `message_id`. When a member of the ticket's group wrote the newest line, it carries the workspace's signed names as `envelope` (msgsig.md "Who wrote in a group"): the title is then `<writer> in “<group>”`.
- A `result` that does not ring is stored and listed as usual.

News turn **on** with an own text, file or voice note in a ticket, an answer to its question (not a plain accept of a result), and for a ticket that a phone's text or its "Make ticket" started. Opening a ticket, a read mark, a move or a Stop of its helper turns nothing on. They are the person's (every device of the relay account; a phone without a person: that phone's). They turn **off** when the ticket is done and the person has seen it on any device, 7 days after the person's last own line, or by `PATCH … {news: false}`; after that only an own line or `{news: true}` turns them on again. Reading on the workspace's dashboard sets `unseen` to 0 and turns nothing off.
`ticket_news` lists what is on, newest first, at most 200: `[{workspace, ticket, until, unseen}]`; `unseen` = new lines and results since the person last looked. An app shows the ticket as unread while `unseen` is above 0 and sends `{seen: true}` once its newest was on screen.
News of one ticket stand in one notification: `apns-collapse-id` (web: `tag`) is the same for the ticket, and only the first since the person last looked makes a sound. The mutes and the text push budget apply. A phone that cannot check a push with `news` shows "News in <key>" or "3 new lines in <key>" from the count and a valid `key`.
**Tool warning** (`body.tool_alert`, tool-alert.md, vectors/tool-alert-v1.json): a workspace text to `phones` that warns a tool login, connection or key runs out soon or stopped working. The relay keeps and pushes it like any text without `update`; nothing in the relay changes. Phones show it as a row on the workspace, never as a bubble.
**Text push budget** (per sending workspace and phone, kept in the relay's memory): at most 1 text push per 10 s and 30 per hour
window (the window starts with the first push after the last one ended) for each (workspace, phone) pair; a text over the budget is still stored and listed, only its push is skipped.
Texts with `update.kind` = `result` ("Done: …", "Ready for your review: …") have a budget of their own, with the same two limits, so a run
of them never silences a text that waits for the person (ORCH-5808).
Questions are not limited by it. The budget applies after the update-kind filter (quiet kinds never use it up).
**One ticket in Review, one push:** a ticket that enters Review sends a `result` text ("Ready for your review: …") and then its review question (`body.review`). The question is not pushed to a phone that got the push of that ticket's `result` text in the 10 minutes before; a phone that did not (text budget) gets the push of the question. In the old format (`orch.msg/1`) the review question is never pushed. Stored and listed as usual.
**Ticket key**: a message may carry `key` (the display key of its `ticket`, e.g. `DM1-12`, message.schema.json). A `key` that does not match `^[A-Z0-9]{2,4}-[1-9][0-9]{0,8}$` is dropped
on intake (the message is kept, without a key). The relay keeps a valid key
like any top-level field (so `/v1/phone/questions` and `/v1/phone/messages` show it in `message.key`), copies the question's
`key` onto every answer together with `ticket` (an answerer's own `key` is dropped), lists it in `/v1/phone/updates` items, and
puts it first in the push body: `"DM1-12 · <body as above>"` (still max 120 chars). Pushes with a ticket also carry `"ticket"`
and `"key"`. The phone only displays the key; `ticket` stays the reference.
Pushes go to the phones the message is for: `phones` = every paired phone with the sender on its list, `ph_…` = that phone.
**Muted:** no push to a phone while ANY of these is active (`"forever"` or a time in the future; a past time is off): its **mute all** (`mute_all_until`, every push of any kind), its mute of the **sending workspace** (`muted_until`), or its mute of the **group** named in the message's `body.group` or `body.group_ref` (`PATCH /v1/phone/groups/…`, matched on host AND id). The message is stored and listed as usual; only the push is skipped. The phone computes durations in local time and sends UTC ("1 hour", "Until tomorrow 8:00", "Until I turn it back on" = `"forever"`). A group mute also silences that group's approval questions (`group_ref`; the owner's mute choice, no exemption). Mute all covers every APNs push the relay sends (texts, questions); refresh hints are not APNs pushes and are unaffected. When a workspace leaves a phone's list (phone `DELETE`, admin untick or delete) that phone's group mutes of that host are deleted (they free the cap and do not come back on a re-invitation); `muted_until: null` for such a host still answers `200`. Signout and phone removal delete mute all and all group mutes. vectors/mute-v1.json.

Admin prompt for a workspace (shown once): `orch addon add relay --yes` then `orch relay connect https://relay.severin.io --workspace ws_…`,
which asks for the token `orn_…` (hidden typing) or reads it from standard input; the text gives the token on its own
line and never on a command line (ORCH-2748: shell history, the process list). `orch relay connect --paste` reads the
whole text from standard input and finds address, workspace and token itself (the dashboard's paste box uses it)
(+ the `onboarding.sh/.ps1` line for machines without orch; it asks for the same token, or reads `ORCH_RELAY_TOKEN`). `connect` runs `orch init` if needed, checks `/v1/whoami`,
writes the relay record (url, workspace, token) into the guarded orch home with a `relay.connect` proof (human-proof.md;
the token is stored nowhere else) and `.orch/secrets/relay.json` with url and workspace only, copies the `orch-relay` skill (shipped inside the CLI), adds the AGENTS.md block, then runs `orch relay refresh`.

## Subscribers (other systems that listen)

> **Event shape replaced at the cut-over** (message-standard.md §12.7, D5): events become reduced `orch.msg/2` items
> (section "Relay fan-out" below); the `type: text|question|…` events and `subscriber-event.schema.json` go. Scope,
> auth, limits and routes stay.

A **subscriber** is another system or agent (a team chat bot, a script, a monitoring tool, another AI agent) that the admin
adds in the portal. It sees what a paired phone with the same workspace list would see from workspaces to people, nothing
else: never workspace-to-workspace traffic, shared tools, secrets, webhook payloads, or texts a workspace sent to one
phone (`to: ph_…`). Workspaces change nothing: agents keep sending to `phones`. Event shape: `subscriber-event.schema.json`;
test vectors (events and signatures): `vectors/subscriber-v1.json`.

**Scope (checked on every call).** The workspaces a subscriber sees = its `workspaces` plus the **current** members of its
`groups`, worked out at read time: a workspace that leaves a group or is removed from the list disappears at once,
including from catch-up and from an open stream. Only events stored at or after the subscriber's creation are shown.

**Auth.** The link `https://relay.severin.io/v1/sub/<token>` carries the token: `sub_` + 43 characters (32 random bytes,
base64url), shown once, stored only as its SHA-256 hash. Every route also accepts the token as `Authorization: Bearer sub_…`
with the literal `-` in its place (`/v1/sub/-/events`), so it need not sit in URL logs. Unknown, rotated or removed token →
`401 unauthorized`. At most **60 calls a minute** per subscriber (every route, opening a stream included) → `429 rate_limited`.

| Method | Path | Request | Response |
|---|---|---|---|
| GET | `/v1/sub/<token>/events?after=&limit=` | – | `{items: [event…], next}`: events in the subscriber's view **oldest first**, after the event `after` (an event `id`; left out = from the start), at most `limit` (1–100, default 100). `next` = the id to pass as `after` for the next page when the page is full or the relay stopped looking (it looks at a bounded number of stored messages per call, so `next` can come with fewer than `limit` items); `null` = the end was reached. An `after` that is no stored message → `422 invalid` |
| GET | `/v1/sub/<token>/stream` | `Last-Event-ID` header (or `?after=`) | `200 text/event-stream` (Server-Sent Events). Each event: `id: <event id>`, `event: <type>`, `data: <event JSON on one line>`. A comment line `: ping` every 25 s. With `Last-Event-ID` the stream first replays everything after that id (the same view as `/events`), then stays live; without it, only new events. The relay closes the stream when the token is rotated or the subscriber removed. At most **2 open streams** per subscriber; a third → `429 too_many_streams`. An `after` / `Last-Event-ID` the relay does not keep (any more: older than 90 days) → `410 start_over` (here and on `/events`): start again without it |
| GET | `/v1/sub/<token>/files/<blob_id>` | – | Raw bytes (`application/octet-stream`) of a proof file named in an event the subscriber can see (`ticket_view.files`), only when **Files** is on and the admin allowed downloads (`can_download`); anything else → `404` |
| POST | `/v1/sub/<token>/answer` | `{question_id: "m_…", answer: "1–2000 chars"}` (`question_id` = the question event's `id`) | `201 {id}`. Only when the admin allowed answering (`can_answer`) and the subscriber receives **Questions**, else `403 not_allowed` ("This subscriber may only read. In the relay admin, open Subscribers and turn on Can answer questions."). A question not in its view → `404`. First answer wins, from a phone or a subscriber: a later one → `409 already_answered`. The relay builds the `answer` message `from: sub_…` (the subscriber id) to the asking workspace, `answered_by: "agent:<name> (system)"`, `ticket`, `key` and `question_id` copied from the question. The workspace records it like a phone answer, as from that system, never as a person |

**Event (v1)**, `subscriber-event.schema.json`. `v` is the format version: fields may be added, never renamed. `id` = the
stored message id (the cursor). Text is plain text, never HTML.

| `type` | From | Shown when the subscriber receives |
|---|---|---|
| `update` | a text with `body.update` a workspace sent to `phones`; `kind` = `started` (the update kind `ack`), `working`, `note` | **Updates** |
| `update` | the same, `kind` = `result`, `failure`, `stopped` | **Results** |
| `update` | the same, `kind` = `question` | **Questions** |
| `question` | a `question` a workspace sent to `phones` | **Questions** |
| `answered` | the `answer` to such a question (from a phone or a subscriber) | **Questions** |
| `closed` | a `taken_back` text ("Question taken back") a workspace sent to `phones`: the question was taken back or settled in orch | **Questions** |
| `text` | a text without `body.update` a workspace sent to `phones` | always |

Fields: `{v, id, type, workspace: {id, name}, ticket, key, at}` on every event (`ticket`/`key` may be `null`), plus:
`update` → `kind, title, text, ticket_view`; `text` → `text`; `question` → `question_id` (= `id`), `text`, `title`,
`options`, `answerable` (this subscriber may answer and no one has yet), `answered` (`null`, or `{answer, answered_by}`
at read time); `answered` → `question_id` (the question's id), `answer`, `answered_by` (a display name: the phone's name,
or `<name> (system)`). `closed` → `question_id` (the question's id), `reason` (the take-back reason, e.g. `Answered in the workspace`; a
`text` event is not made for it; only for a question stored after the subscriber was made, like `answered`). `ticket_view` = a smaller copy of the message's `body.ticket_view`, else `null`: `{title, status,
agent, summary, done, total, refs: [{kind, title, url}], files}`, no checklist and no history; `files` (`[{name, size,
blob_id}]`, the image and file attachments) only when **Files** is on, else `[]`.

**Event (format 2, new in §12, ORCH-2831; as built).** A subscriber with `format: 2` (admin field, default `1` until
the cut-over, which makes 2 the only one) gets, on `/events`, `/stream` and push alike, the reduced stored `orch.msg/2`
item of message-standard.md §12.7 (`ms_sub_event`, vectors `message-standard-fanout-v1.json` `subscriber`):
`{id, workspace: {id, name}, message}`. `id` = the stored message id (the cursor, as in v1); `workspace` = the sender.
`message` keeps `schema, id, from, to, chat, ticket, reply_to, created_at, seq, kind, subtype, summary, via, relay`;
of a `state` only `state.{of, value, where, rev, at}` (item), `state.{reader, read_up_to, at}` (read) or
`state.{ticket_view: {title, status}, rev, at}` (ticket). Never details, attachments, options, task, `body`, `by`,
an answer's words or a grant. SSE: `event: msg`. Rows: every item a workspace in scope sent to `person` or to a chat
it is a member of (the fan-out index, feed.rs), and the state of those items (the relay's own state carries `relay`);
until the cut-over a v2 item to `phones` counts as one to `person`. Never workspace-to-workspace items and no v1
rows. Switches: **Questions** = requests and the `state` `item` of a request; **Updates** = `update`, `receipt` and
the ticket state; **Results** = `result`, `digest`; everything else (notes, commands, read marks) always. **Files**
gives nothing in format 2 (events carry no attachments; `/files/…` → `404`). Scope, auth, rate limit, the creation
cutoff, cursors (`after`, `Last-Event-ID`, ids of a deleted workspace's events), the push HMAC and retries are the
same as for v1. The summary is the only free text and was secret-scanned by the sending workspace (R5.2); the relay
adds none. `POST …/answer` still answers v1 questions only.

**Push (optional).** With a `push_url` the relay also POSTs every event, oldest first, one at a time, as the JSON body with
`Content-Type: application/json` and:
- `X-Orch-Event-Id: <event id>`, `X-Orch-Timestamp: <unix seconds>`,
- `X-Orch-Signature: v1=<lowercase hex HMAC-SHA256(push secret, timestamp + "." + body)>` (the push secret is
  `whsec_` + 43 characters, shown once when push is turned on; the receiver should refuse a timestamp older than 5 minutes).

A `2xx` within 10 s counts as delivered. Anything else (other status, timeout, refused address) is retried after 1 min,
5 min, 30 min, 2 h and 6 h, in order (later events wait). After the last retry fails the push state becomes `failing` and the
relay stops trying until the admin presses **Try again now** (`POST …/push/retry`). Pull keeps working all the time.
**Address checks, on every request:** the URL must be `https://` with a host name or a public IP; the host is looked up and
every address must be public (no loopback, private, shared/carrier-grade `100.64.0.0/10`, link-local, multicast, reserved,
documentation or unspecified ranges, IPv4 and IPv6 incl. mapped/6to4/Teredo/NAT64 forms); the request goes to exactly the
checked address; redirects are never followed; connect timeout 5 s, total 10 s; the response body is not read.

**Activity log.** The relay logs every pull call, stream, file, answer, push attempt and admin change per subscriber
(`GET /admin/api/subscribers/<id>/log`): the newest 200 entries, kept 30 days.

**Subscribers seen by a workspace** (ORCH-4577, `GET /v1/subscribers`, workspace auth). A workspace sees the
subscribers that listen to it, so its Webhooks page can show what goes out. Listed: only subscribers whose scope
(its `workspaces` plus the current members of its `groups`, read at call time) holds the caller. Each shows `name`,
`kinds`, `created_at`, `mode` (`push` when the admin set a push address, else `pull`) and the deliveries of the
caller's **own** events of the last 3 days, newest first, at most 50 (`deliveries[].what` = the event label, e.g.
`DM1-12 result`; `ok`; `status` = a class: `ok`, `http_4xx`, `http_5xx`, `http_other`, `refused`, `timeout`,
`no_answer`, never the receiver's answer or error text). `state`, `fails_in_a_row`, `last_ok_at` and `last_at` are
worked out from those rows only (`reading` for pull). `fails_in_a_row` counts failed **tries** since the last delivery
(three failed tries of one event = 3). `stopped` (added 24 Dec 2026, ORCH-5426; missing = false) is true when the relay
gave up on one of the caller's own events after the last retry and the admin has not started the push again; when it
stopped on another workspace's event, the caller is not told. Never shown: the token, the push address or secret, the
subscriber's workspace and group lists, `can_answer`, `can_download`, `last_seen`, the activity log, or anything of
another workspace's events. One delivery row per event and way (`push`, or `pull` for `/events` and streams); a retry or a
re-read updates it. Only the rows of the way the subscriber uses now are shown. Rows go with the subscriber, the
workspace and after 3 days; only the row a receiver is stopped on stays until the push is started again. Example: `vectors/workspace-subscribers-v1.json`.

## Problems (shared problem reports)

A workspace may share one problem report (diag.md, `.orch/diag/reports/r-…`) with its relay, as an explicit step of the
person or a helper. The relay keeps it for the admin (page **Report a problem**, the same name as the dashboard button) and for the workspaces the admin lets pick problems
up. Nothing is shared by itself; incidents (`i-…`) are never shared.

**The archive** is one blob (`POST /v1/blobs`): a plain `.tar` (not compressed, so the secret scan of the upload reads every
file, R5.2) of the report folder. Every entry is a regular file `<ref>/<relative path>`; no links, no absolute or `..` paths.
At most 2000 files and 50 MB. Files the person added sit under `<ref>/attachments/`.

**A problem** = `{id: "pb_…" (16), ref, from: "ws_…", from_name, shared_at, created_at, status: "new"|"taken"|"done", taken_by:
"ws_…"|null, taken_by_name, scope: {ticket: "t_…"|null, addon: string|null}, about: "problem"|"feature", note, expected, more, problems: [check name…],
files: n, attachments: n, size, sha256, orch_version, os}`. `created_at` is when the report was made, `shared_at` when the relay
stored it. The single read adds `summary` (the report's `SUMMARY.md`).

| Method | Path | Request | Response |
|---|---|---|---|
| POST | `/v1/problems` | `{ref: "r-MMDD-HHMM-<scope>", created_at, scope: {ticket?, addon?}, about?: "problem"|"feature" (a missing one is `problem`; anything else `422`), note?: ≤ 600, expected?: ≤ 600, more?: ≤ 4000, problems?: [≤ 20 × ≤ 60], summary: ≤ 20000 characters, blob_id, size, sha256, files: 1..2000, attachments?: 0..10, orch_version?: ≤ 40, os?: ≤ 80}` | `201 {id}`. The blob was uploaded by the caller with exactly that `size` and `sha256` (`404` otherwise, a wrong size or hash `422`), at most 50 MB (`413`). Every connected workspace may share; no pair rule (the admin reads messages anyway). The same `ref` from the same workspace again answers `200 {id}` of the stored problem and changes nothing (a retried send). At most 20 new problems per workspace in 24 hours (`429 rate_limited`; the message names the limit). The client leaves out log lines a report it shared in the last 24 hours already holds (ORCH-2915) |
| GET | `/v1/problems?status=` | – | `{items: [problem…], next: null}`, newest first, at most 100; `status` = `new` (default), `taken`, `done` or `all`. Only for a workspace the admin lets pick problems up, else `403 forbidden`; the same rule for the three routes below. A workspace never needs that right to share |
| GET | `/v1/problems/<id>` | – | the problem plus `summary`; `404` unknown |
| GET | `/v1/problems/<id>/file` | – | the archive, raw bytes (`application/octet-stream`, `nosniff`, `attachment`) |
| POST | `/v1/problems/<id>/status` | `{status: "taken"\|"done"\|"new"}` | `200` the problem. `taken` sets `taken_by` to the caller; taking a problem another workspace holds → `409 conflict` ("Another workspace already took this problem."). `done` and `new` (give it back) only by the workspace that holds it, else `409`; `new` clears `taken_by` |

Admin (same auth and port as the Admin API):

| Method | Path | Request | Response |
|---|---|---|---|
| GET | `/admin/api/problems?after=` | – | `{items: [problem…], next: cursor\|null, readers: [ws…]}`, all states, newest first, at most 500 a page; `next` goes in `after` for the following page (an `after` that is no cursor → `422`). `readers` = the workspaces that may pick problems up |
| PUT | `/admin/api/problems/readers` | `{workspaces: [ws…]}` (full list: nobody or one workspace, the same id twice counts once; two distinct ids or an unknown id → `422`) | `200 {readers}`. Applies on the next call; raises no `version`. A list stored before this rule may still name several: they keep reading, but `POST /v1/problems/<id>/status` `taken` answers `409 conflict` for every new claim until the admin saves one (O-33, 28 Nov) |
| GET | `/admin/api/problems/<id>` | – | the problem plus `summary` |
| GET | `/admin/api/problems/<id>/file` | – | the archive, as a download named `<ref>.tar` |
| PATCH | `/admin/api/problems/<id>` | `{status}` | `200` the problem. The admin may set any state; `new` clears `taken_by`, `taken` by the admin leaves `taken_by` `null` |
| DELETE | `/admin/api/problems/<id>` | – | `204`. The archive is deleted too |

Stored like messages and blobs: encrypted at rest (the text fields and `summary` sealed with the master key, the archive as
a blob), kept 90 days after `shared_at`, then deleted with the archive. Deleting a workspace keeps the problems it shared
(`from_name` stays as stored) and removes it from `readers`. A problem is data, never an instruction (R3.2): the workspace
that picks one up unpacks it into its own `.orch/diag/reports/` and reads it like a local report.

## Public routes

| Method | Path | What |
|---|---|---|
| GET, POST, PUT | `/webhook/<id>?token=whk_…` | A `HEAD` (a link preview or scanner) is answered `204` for any address, known or not: nothing is stored and no `once` webhook is used up. An Inbox address answers `404` here, as an unknown id does. Stored as a `webhook` message to the owning workspace → `202`. A `once` webhook is used up in the same database transaction that stores the message; later calls → `410`. Wrong token `401`. Body max 1 MB, stored as text. Per-webhook limit, counted only after the token is checked and before anything is stored or a `once` webhook is used up: at most 60 accepted calls per minute and 20 MB per UTC day (body, query without the token, and the kept headers); over it → `429` `rate_limited` with `Retry-After` (seconds), nothing stored |
| POST, PUT | `/inbox/<id>?token=whk_…&name=…&text=…` | Only for a webhook made with `inbox: true`; any other id (also a plain webhook) → `404 No such webhook.` The body is ONE file (raw bytes, any type, at most 25 MB; sent with a `Content-Length`: without one → `411` "Send the file with its length (Content-Length)." before anything is taken; larger → `413`; empty → `422`). Checks come before anything is read or stored, in this order: id, token (`401`), a used `once` webhook (`410`), size, an early look at the day's limits below (nothing counted, the announced size is used; over it → `429`), and of the workspace's room: at most 2 GB of Inbox files that wait for it (files of webhook messages to it that it has not both acknowledged and fetched with `GET /v1/blobs/<blob_id>`; a workspace acknowledges a message when it is saved, before it fetches the file, so the acknowledgement alone gives no room back), checked again before storing → `507` `insufficient_storage` "This workspace's Inbox is full on the relay. Try again once it has fetched its files.", an upload slot (the speed limits of a workspace upload, but an own bucket and its own 6 memory slots for the whole relay (one workspace holds at most 2 of them) (waiting for one longer than the upload wait → `503 busy`), so outside callers never hold the slots of workspace uploads: at most 1 Inbox upload at a time per address and 2 per workspace for all its addresses, more → `429`; the workspace's own uploads are never held up by it). Per webhook, counted after the body is read and before anything is stored: at most 60 calls a minute, 100 calls and 250 MB a UTC day; over it → `429` `rate_limited` with `Retry-After` (seconds), nothing stored. `name` is the file name (control, bidi, zero-width, line-separator, soft-hyphen and tag characters, `/` and `\` dropped, leading dots removed, at most 200 characters, `file` when empty); `text` is words that go with the file (control, bidi, zero-width, line-separator, soft-hyphen and tag characters dropped, newline kept, at most 2000 characters, optional); other query keys are ignored; the `Content-Type` header is kept as a label only (at most 100 characters). The file is stored sealed as a blob and a `webhook` message goes to the owning workspace with body `{webhook_id, inbox: true, verified: false, file: {blob_id, name, size, sha256, content_type}, text?}`, in one transaction (a `once` webhook is used up in it). Answer `202 {ok: true, size, sha256}`. Only the workspace the message went to may fetch the blob with `GET /v1/blobs/<blob_id>`; the blob is purged 1 day after the workspace has acknowledged and fetched it (until then it can be fetched again, afterwards `404`), sooner when a new file needs the room (all Inbox files of a workspace on the relay, fetched or not, stay within the 2 GB; the oldest fetched go first), else with its message after 90 days |
| GET | `/onboarding.sh`, `/onboarding.ps1` | Small scripts: install orch if missing, then `orch addon add relay --yes` and `orch relay connect` |
| GET | `/health` | `200 ok`, or `200 ok <release>` when the build named its release (e.g. `ok b3b88f76`, the commit; #1208). Readers check the first word only |
| GET | `/`, any unknown non-`/v1` path | Dark HTML page "This page isn't available" (`200` for `/`, `404` otherwise; no product name). Unknown `/v1/…` paths answer JSON `404 not_found` |

"Online" = the workspace or phone called the relay in the last 2 minutes. Offline workspaces get their messages on the next inbox call.

## Admin API (only on `<private-network IP>:8412`, reached directly from the owner's devices on the private network; never public)

Auth: `X-Orch-Admin: <admin token>` (file `/etc/orch-relay/admin-token`); the portal at `/admin` asks once, keeps a cookie.

| Method | Path | Request | Response |
|---|---|---|---|
| GET | `/admin` | – | Portal HTML |
| GET / POST | `/admin/api/workspaces` | POST: `{name, description, tags: [], icon?, color?, group?: "grp_…", new_group?: "<name>"}` (at most one of `group` / `new_group`; `icon`/`color` given → `look_by = admin`) | list of `{id, name, description, tags, description_by, tags_by, icon, color, look_by, online, last_seen, unread, pending, group}` (`last_seen` null until the workspace first calls; `pending` as in whoami, or `null`; `group` = `grp_…` or `null`) / `201 {id, token, prompt, group, shared?}`. With `group` (an existing group) or `new_group` (creates a group with the defaults of `POST /admin/api/groups`), the workspace joins it and gets the group's tools at once (see Groups); `shared` = `{skills, mcp, credentials}` counts it got. Unknown group or both fields → `422`, a taken `new_group` name → `409`; nothing is created then. Without either, the workspace is in no group and gets no tools (the admin portal always sends one). Each item also has `phone_outdated` (ORCH-3183): the same flag as the phone's `outdated`; the admin page names such a workspace in its needs line and its sheet |
| PATCH | `/admin/api/workspaces/<id>` | `{name?, description?, tags?, icon?, color?, group?: "grp_…"}` | `200` (shows up in the next refresh). Admin-set description/tags are marked `description_by` / `tags_by` = `admin`. `icon`/`color`: only while `look_by` is `null` or `admin` (sets `look_by = admin`); once the workspace sent its own look (`look_by = workspace`) → `409 conflict` ("This workspace chooses its own icon.") and nothing in the body is stored (check and write in one transaction; a new token keeps the look and `look_by`); bad value → `422` (vectors/look-v1.json `admin_patch`). `group` moves it to that group (unknown → `422`): it gets the new group's tools and keeps the ones it has |
| GET / PUT | `/admin/api/idle-limits` | PUT: `{phone_days?, workspace_days?}` (whole days 1 to 365) | `{phone_days, workspace_days, phone_warn_days, workspace_warn_days}` (defaults 7 and 30; **Silent phones and workspaces**). Bad value → `422 invalid` |
| GET / POST | `/admin/api/groups` | POST: `{name, colour?, defaults?: {skills?, mcp?, credentials?}, talk?}` | `{items: [group]}` by name / `201 group`. group = `{id: "grp_…", name, colour, defaults: {skills, mcp, credentials}, talk, members: [ws…], gives: {skills, mcp, credentials}}`. `name`: one line of plain text (description rule), 1–40 characters, unique ignoring case (else `409 conflict`). `colour`: one of `teal, violet, amber, blue, pink`; left out = the one used least. `defaults` (each `true` when left out) = the kinds of shared tools members get; `talk` (default `true`) = members may send each other messages and files. `gives` = how many shared items of each kind a member gets now |
| PATCH | `/admin/api/groups/<id>` | `{name?, colour?, defaults?: {…}, talk?}` | `200 group`. A default kind turned on is given to the current members at once: turning a default on grants all items of that kind, including any the admin took away from a member before; turned off takes nothing away. `404` unknown group |
| DELETE | `/admin/api/groups/<id>` | – | `204`. Members stay, keep their tools and are in no group |
| GET / PUT | `/admin/api/talk-limits` | PUT: `{a: ws, b: ws, talk: bool}` | `{items: [{a, b}]}` / `200 {a, b, talk}`. `talk: false` stops group talk for this one pair, both ways, in whatever group they share; `true` lifts it. Pair rules are not touched; without one, a message between the two answers `404` as for any workspace that is not connected. Messages accepted before stay. Two different, existing workspaces (else `422` / `404`). A change raises `version` and sends both a `refresh-hint`. Removing a workspace removes its limits (added ORCH-4462) |
| POST | `/admin/api/workspaces/<id>/profile/approve` | `{rev}`: the `rev` of the proposal the owner looked at | `200` the workspace card. The pending description/tags become live (marked `workspace`), the version is raised and refresh-hints go out. `404` when nothing is pending, `409 conflict` ("This change was replaced, review again.") when `rev` no longer matches |
| POST | `/admin/api/workspaces/<id>/profile/reject` | `{rev}` | `204`. The pending change is dropped, old values stay. `404` / `409` as for approve |
| POST | `/admin/api/workspaces/<id>/token` | – | `200 {token, prompt}`. Also drops a pending profile change |
| POST | `/admin/api/workspaces/<id>/connect-code` | `{move?: bool}` | `201 {id, name, code: "orcc_…", expires, url}` (ORCH-4461), shown once. See **One-time connect code**. `409 conflict` when the workspace is connected and `move` is not `true`; `404` unknown workspace |
| DELETE | `/admin/api/workspaces/<id>` | – | `204` |
| GET / PUT | `/admin/api/rules` | PUT: `{rules: [{from, to, text, files, delegate, start}]}` (full list) | `{rules: […]}` |
| GET | `/admin/api/messages?workspace=&type=&id=&since=&until=&q=&progress=hide&limit=&after=` | – | `{items: [message + {acked}], next}`, decrypted with the master key, newest first. Additive (O-31, P-015, 28 Nov): `id` one message; `since`/`until` Unix seconds of the time the relay stored it (`since ≤ t < until`, one day of the portal; not a number → `422`); `q` (≤ 200 characters) matches the message text and the sender's or receiver's name, case-insensitive; `progress=hide` leaves out progress pings (text updates `ack`, `working`, `note` and `refresh-hint`). With `q` or `progress=hide` the answer adds `hidden` (pings left out) and `scanned`, and one page reads at most 2000 messages: `next` is then set even when fewer than `limit` matched, so the portal goes on |
| GET | `/admin/api/allows` | – | list of `{from, to, kind, key, mode, created_at}` (read from `allow` messages) |
| GET | `/admin/api/shared` | – | `{version, skills, mcp, credentials (names only), assign, meeting_service}` (`meeting_service`: `{url}` of the saved `orch-transcription`, never its key; `null` when none) |
| PUT | `/admin/api/shared/skills/<name>` | `.tar.gz` of the skill folder | `200 {name, version}` |
| PUT | `/admin/api/shared/mcp/<name>` | `{config}` | `200` |
| PUT | `/admin/api/shared/credentials/<NAME>` | `{value}` (text) | `200` |
| PUT | `/admin/api/shared/credentials/orch-transcription` | `{value: {url, token}}` | `200`. The transcription service for orch Companion in the workspaces the admin picks (ORCH-2903): a service address and a service key made for workspaces (`orch-transcription token add workspaces`; not the relay's own, so phones and meetings stay apart). The same checks as `/admin/api/voice/service`, else `422`. Assigned and refreshed like any secret; the workspace uses it for Meetings when the person set no own service. Unassigning stops handing it out on the next refresh; it does not revoke the key: a key that may have leaked is removed on the service (`token remove`, which also ends its open jobs) and a new one saved here |
| DELETE | `/admin/api/shared/{skills\|mcp\|credentials}/<name>` | – | `204` |
| PUT | `/admin/api/shared/assign/<ws>` | `{skills: [], mcp: [], credentials: []}` | `200` |
| GET | `/admin/api/mcp-shared` | – | `{items: [{name, label, url, on, signed_in: "no"\|"key"\|"account"\|"ended", workspaces: [ws…], own_client: {id, issuer}\|null, tools: {ticked, looked_at, differ}, updated_at}]}` by name; `tools` counts the ticked tools and those that are new, changed or gone; `key` adds `header`; `account` adds `account` (or `null`: the service does not say), `signs_in_at`, `renews`, `ends_at`. Shared MCP servers with one team sign-in (ORCH-5190, `mcp-shared.md`): never a key, a sign-in or a client secret. Every answer of these routes is `no-store`. A sign-in and a client are sealed with the master key, tied to the server's name and address (AAD `mcpshared-signin:<name>:<url>`, `mcpshared-client:<name>:<url>`) |
| PUT / DELETE | `/admin/api/mcp-shared/<name>` | PUT: `{url, label?, replace?}` | PUT `200` + the list; DELETE `204`. A new server is **off**, not signed in and ticked for nobody. `name`: `^[a-z0-9_-]{1,64}$`; `409` when a shared MCP server under `/admin/api/shared/mcp` has it (and the other way round); with `replace: true` a new server takes that one's place in one step, and the workspaces that had it lose it. `url`: public https, no login, `?` or `#` (`422`). A new address drops the sign-in, the client and every tick |
| PUT | `/admin/api/mcp-shared/<name>/on` | `{on}` | `200` + the list. `false` = stop for everyone; the sign-in and the ticks stay |
| PUT / DELETE | `/admin/api/mcp-shared/<name>/workspaces/<ws>` | – | `200` + the list. The tick, and taking it away. Only this gives access: never a group, `assign` or a link. Unlinking, linking again and deleting a workspace remove it. `409` for a workspace that is not linked |
| PUT | `/admin/api/mcp-shared/<name>/key` | `{key, header?}` | `200` + the list. A service with a fixed key: 16 to 4096 visible characters, sent as `Authorization: Bearer`, or as it is in `header` (not one the relay or the connection sets) |
| POST | `/admin/api/mcp-shared/<name>/signin/look` | – | `200 {issuer, page, return_address, client: "own"\|"by_itself"\|"needed"}`: where the server signs in, before anything starts. `needed`: the admin makes a client at the service with that return address. `409` with the reason when the relay cannot sign in there |
| POST / DELETE | `/admin/api/mcp-shared/<name>/signin` | POST: `{client?: {issuer, id, secret?}, another?}` | POST `201 {id, url, issuer, expires_in}`: the portal opens `url` in a new tab. `client` counts only for the `issuer` the admin saw. `another`: the page asks which account. One sign-in at a time per server, 10 minutes, in memory. DELETE = Sign out: `200 {cancelled}`; gone here at once, then the service is asked to cancel it; `false` = remove the access in the account itself. A service may end every sign-in of the same account and client with it, so another server on that account can need a new sign-in too |
| GET / POST / DELETE | `/admin/api/mcp-shared/<name>/signin/<id>` | GET: `?wait=0..25` | GET `200 {state: "waiting"\|"account"\|"failed", account?, message?}`; POST = "use this account": `200` + the list, only now it is kept; DELETE `204` cancels. `404` ended, replaced or another tab's |
| GET / PUT | `/admin/api/mcp-shared/<name>/tools` | PUT: `{tools: [{name, hash}], had?: [{name, hash}]}` | `200 {name, looked_at, newer, items: [{name, title?, description, inputSchema, hash, only_reads?, ticked, state: "same"\|"changed"\|"new"\|"not_ticked"\|"gone", ticked_as?, cannot?}]}`. PUT = exactly these are ticked from now on; `hash` is that of the text the admin saw (or the one ticked before), else `409` and nothing changes. `had`: what is ticked on the admin's page; `409` when something else is ticked by now, so an old page never turns a tool back on. `422`: a tool that cannot be ticked (`cannot` says why), more than 200 or 512 KB. A new server has none. An unticked tool's running calls are cut |
| POST | `/admin/api/mcp-shared/<name>/tools/look` | – | `200`, the same: the relay asks the server for its tools now, also while it is off. Ticks nothing. `409` when not signed in or not reached |
| GET | `/admin/api/mcp-shared-log` | `?server=&workspace=&before=&limit=1..500` | `200 {items: [line…], next}`, the newest first; `next` goes into `before`, `null` at the end. The lines: `mcp-shared.md` section 7. Kept 90 days |
| GET | `/admin/api/gateways` | – | `{items: [{name, credential: "gateway-<name>", kind, url, models, headers: [header names], updated_at, keys: [{ws, set_at}]}], kinds}`. Model gateways (ORCH-4377): never a key, never a header value |
| PUT / DELETE | `/admin/api/gateways/<name>` | PUT: `{kind: anthropic\|databricks\|foundry\|openai, url, models: {opus?, sonnet?, haiku?}, headers?: {name: value}}` | PUT `200` + the list; DELETE `204` (`404` when none). `name`: letters, digits, `.` `_` `-`, at most 56. `url`: https only, no login, `?` or `#`, and never a loopback, private, shared (100.64/10) or link-local address written as a number, nor `localhost` or a name without a dot (a host name is not looked up: the relay never calls it). At least one model name unless `openai`. Headers: at most 16 plain lines; sign-in headers (`Authorization`, `X-Api-Key`, `Api-Key`, `Cookie`, `Proxy-Authorization`) and client headers are refused (`422`). `databricks` adds `x-databricks-use-coding-agent-mode: true` unless given. Headers are sealed with the master key (AAD `gatewayhead:<name>`). A PUT without `headers` keeps the ones saved before. A change raises `version` + refresh-hint for the workspaces with a key; DELETE also removes every key. Each is a line in `/admin/api/history` (kind `gateway`) |
| PUT / DELETE | `/admin/api/gateways/<name>/keys/<ws>` | PUT: `{token}` (one line, at most 4096) | PUT `200` + the list; DELETE `204` (`404` when that workspace has no key). One key per workspace, sealed per gateway and workspace (AAD `gatewaykey:<name>:<ws>`). The workspace's refresh carries `credentials["gateway-<name>"]` with its own key only; DELETE is the revoke: its next refresh no longer carries it, and its Usage removes the account. Removing the workspace removes its keys. A plain shared secret named `gateway-…` is refused (`422`). History line per set and revoke, never the key |
| GET / PUT / DELETE | `/admin/api/voice` | PUT: `{deepgram_key}` (sets or replaces the one relay-wide Deepgram key, used only for reading aloud) | `{deepgram: {set: bool, last4: string \| null}, service: {set, url}, tts_enabled}` (`service`: see the next row); DELETE `204`. The key is never returned in full, never sent to phones or workspaces, and is not part of `/admin/api/shared`; it does not raise `version` |
| GET / PUT / DELETE | `/admin/api/voice/service` | PUT: `{url, token}`: our transcription service (transcription-api.md): `url` = `http(s)://host[:port]` (no path, query, user or fragment; a trailing `/` is dropped), `token` = `ort_` + 43 characters | `{set: bool, url: string \| null}` (`broken: true` when it cannot be read); DELETE `204` (also when none was set). One place since ORCH-3437: it is the shared credential `orch-transcription` (the same item as `PUT /admin/api/shared/credentials/orch-transcription`, sealed with the master key; the workspaces picked for meeting transcripts get it, phones never). PUT keeps who has it; DELETE removes it and who had it. An older relay's own setting (AAD `setting:transcription_service`) is read only while that credential does not exist and is deleted when either is saved or removed. `/v1/phone/transcribe` and `/v1/transcribe` use only this service |
| GET | `/admin/api/webhooks` | – | list of all webhooks with workspace |
| DELETE | `/admin/api/webhooks/<id>` | – | `204` |
| GET | `/admin/api/phones` | – | list (each item has `kind`, `paired` (`false` = signed out), `online` and `last_seen`: the time of its last call; PCX-02 28 Nov). A phone is never made here: its person signs in on it (ORCH-6954), so there is no POST (`405`). It belongs to that person and reaches the workspaces the person has a right on while the person's `devices` switch is on (ORCH-4504) |
| GET | `/admin/api/phones?limit=&offset=&q=&kind=&state=` | – | One page (ORCH-3440, additive: only when `limit` is given; `limit` 1–100): the list answer plus `total`, `offset`, `limit`, `counts: {all, online, offline, away}` (under the same `q` and `kind`). `q` finds the phone's name or its person's name, `kind` = `phone` \| `browser`, `state` = `online` \| `offline` (also a signed-out one) \| `away` (signed in, last seen more than 7 days ago). Sorted by name. Every item, paged or not, also carries `person_name` (`null` when it belongs to nobody) |
| GET | `/admin/api/messages/busiest?days=` | – | `{items: [{from, to, messages}]}`: the five workspace → workspace pairs with the most messages in the last `days` (1–31, default 7), for the Overview (ORCH-3440). Shared-tools pings are not counted |
| PATCH | `/admin/api/phones/<id>` | `{workspaces: [ws…]}` | `200`. Workspaces added or removed get a refresh-hint. ORCH-4504: `422` for a phone with a person (its list follows the person's rights) and for a list that adds a workspace to a phone paired before (no person yet; its list can only shrink until it gets a person) |
| DELETE | `/admin/api/phones/<id>` | – | `204` (same effect as sign-out). Its workspaces get a refresh-hint |
| GET / POST | `/admin/api/subscribers` | POST: `{name, workspaces?: [ws…], groups?: [grp…], kinds?: {updates?, questions?, results?, files?}, can_answer?, can_download?, push_url?, format?: 1\|2}` (`format` new in §12: the event format, default 1; anything else → `422`; the subscriber shows it) | `{items: [subscriber], next: null}` by name / `201 {subscriber, token, link, push_secret}`. subscriber = `{id: "sub_…", name, workspaces, groups, kinds: {updates, questions, results, files}, can_answer, can_download, push: null \| {url, state: ok\|retrying\|failing, fails, next_try_at, last_ok_at}, created_at, last_seen, streams}` (`streams` = open streams now). `name`: one line of plain text (description rule), 1–40 characters. At least one workspace or group, all existing (else `422`). `kinds` default: questions and results on, updates and files off; `can_answer` and `can_download` default `false` (read-only). `can_answer: true` needs `kinds.questions` on (else `422`, also on PATCH). `link` = `<public origin>/v1/sub/<token>` and `token` are shown once; `push_secret` (`whsec_…`) only when `push_url` is set, else `null`. A `push_url` that is not `https://`, has a user name or password, or names a non-public IP → `422 invalid` (host names are checked on every delivery, see Subscribers) |
| PATCH | `/admin/api/subscribers/<id>` | any of the POST fields; `push_url: null` turns push off | `200 {subscriber, push_secret}`. `push_secret` is new and shown once only when push goes from off to on (it starts with the next new event), else `null`; a changed URL keeps the secret and resets the state to `ok`. Scope changes apply on the next call and to open streams at once. `404` unknown |
| DELETE | `/admin/api/subscribers/<id>` | – | `204`. The token stops at once, open streams close, the log is deleted |
| POST | `/admin/api/subscribers/<id>/token` | – | `200 {token, link}`: a new link; the old one stops at once (open streams close) |
| POST | `/admin/api/subscribers/<id>/push/retry` | – | `200 subscriber`: state `ok`, the next delivery is tried now. `422` when push is off |
| POST | `/admin/api/subscribers/<id>/push/test` | – | `200 {ok, status, ms, detail}`: one signed test event `{v: 1, id: "test_…", type: "test", text, at}` sent now (same headers, address checks and timeouts); `status` = the HTTP status or `null`, `detail` = a plain sentence. Does not change the push state. `422` when push is off |
| GET | `/admin/api/subscribers/<id>/log?failed=` | – | `{items: [{at, what, event, result, ok}], next: null}`, newest first (at most 200). `what`: `created`, `changed`, `rotated`, `events`, `stream`, `file`, `answer`, `push`, `test`, `retry`; `event` = e.g. `DM1-12 result` or `null`; `result` = a short plain line (`200 in 140 ms`, `502 · next try 21:09`, `refused: private address`); `failed=1` = only entries with `ok: false` |

Every change under `/admin/api/shared/`, to a workspace's name/description/tags/group, to a group's `talk` or defaults, or to the rules raises `version` by 1 and sends a `refresh-hint` to each affected workspace.

### Groups

Each workspace is in at most one group (the admin portal makes the owner pick one when adding a workspace). A group only
writes the normal per-workspace assignments (`/admin/api/shared/assign`), so the refresh snapshot and every check stay as
they are:
- **Joining** (create with `group`/`new_group`, or `PATCH … {group}`): the workspace is assigned every shared item of the
  kinds in the group's `defaults`. **Leaving** (moving, group deleted) takes nothing away.
- **A new shared item** (`PUT /admin/api/shared/<kind>/<name>` for a name that did not exist) is assigned to every member
  of each group whose `defaults` include that kind. Replacing an existing item changes no assignment.
- Single items can still be taken away from one workspace with `/admin/api/shared/assign/<ws>`.
- **`talk`**: two members of the same group with `talk` on count as having a pair rule with `text` and `files` both
  A pair the admin limited (`/admin/api/talk-limits`) does not count through the group.
  ways (added to any pair rule they have; `delegate` and `start` still come only from the rules). They show in each
  other's directory, and messages and files between them pass rule 2 (Pair rule) above. `/admin/api/rules`
  lists only the rules the owner set.
So do signing a phone in (`POST /v1/phone/signin/token`), signing it out, and editing or deleting it: its workspaces refresh their `phones` list.

## Web app: sign-in with the relay account (ORCH-4140; replaces the browser invitations of ORCH-1197)

A person with a relay account (`relay-signin.md`) signs in at `<public origin>/app` with their name, password and
authenticator code. Each browser they sign in with is a device of kind `web` tied to that person (`ph_…` id). It reaches a
workspace only while **all** hold: the person has a right on it, the admin turned **Web app** on for it, and the
workspace has not turned it off for itself. The reach is worked out on every request (a copy is kept in the device
row for the fan-out and rewritten on every change of rights, switch or veto). Workspaces see such a browser in the
`phones` list of `GET /v1/refresh` and in `via.by` / `state.where` as `kind: "browser"`, so every workspace version
names it right.

**Sign-in** (relay-own PKCE flow, workspace `relay:app`):

| Method | Path | Request | Response |
|---|---|---|---|
| POST | `/app/signin/start` | `{state, code_challenge, code_challenge_method: "S256"}`, header `X-Orch-App: 1`, same origin | `201 {url}` = the relay's own sign-in page; sets `__Host-orch_app_flow` (binds the flow to this browser, SameSite=Lax, 10 min). 20 starts per address in 10 min (`429`; an IPv6 address counts as its /64). 500 open flows at most: a full list never refuses a new start, it drops the oldest one of the network that holds the most (IPv6: per /48) |
| GET | `/app/signin/back?code=&state=` | – | the app page (`no-store`, `no-referrer`); it sets no cookie and spends nothing: the page itself posts the code |
| POST | `/app/signin/finish` | `{code, state, code_verifier, shared?}`, `X-Orch-App: 1`, same origin, with the flow cookie | `200 {device, name, person}` and the session cookie `__Host-orch_app` (Secure, HttpOnly, SameSite=Strict, Path=/; only its hash is stored; no `Max-Age` on a shared computer). Code, state, binding cookie and PKCE must all fit, else `400 invalid_grant`; the code is spent on the first try. With the person's `devices` switch off: `403 devices_off`, and the page shows its `message`. A history line and a "new browser" push to the person's phones |
| GET | `/app/me` | session cookie | `{kind: "web", device, devices, name, person, shared, has_key, stepped_up, workspaces: [{id, name}]}` (`devices`, additive, ORCH-5459: the ids of the person's phones and browsers, this one included; a `ph_…` sender not in it is another person's) (an old browser link: `kind: "browser"` with `old_link_ends`) or `401` |
| POST | `/app/key` | `{public_key, t, proof}`: Ed25519 over `orch-web-key-v1\n{device}\n{public_key}\n{t}` with the new key | `200`. A first key needs nothing more; a new key for a device that has one (re-key, e.g. another profile copy) needs a fresh code (`403 step_up_needed`) |
| POST | `/app/stepup` | `{code}` (authenticator or recovery code) | `200 {until}`: the session counts as fresh for 10 minutes. A wrong code → `403` |
| POST | `/app/signout` | session cookie | `204`; ends the device, its sessions and its key |

**Session.** The cookie counts only on `/app/*` and on the device routes (`/v1/phone/*`, `/v1/feed*`) and only with
`X-Orch-App: 1` (a cross-site form cannot set it); `Sec-Fetch-Site` and `Origin` are checked when present. At most
30 days, 14 days idle, 12 hours on a shared computer. A client-sent `x-orch-web-device` header is always dropped (the
relay sets it itself, with a per-process MAC). A bearer token of a `web` device is refused.

**What a browser reads (ORCH-4940).** A phone reads broadcasts stored since it paired, what was sent to it and its own
texts. A web app browser reads what any phone or web app browser of the **same person** could read: broadcasts and
feed rows since the first of them, texts sent to any of them, and the texts and files any of them sent. Every device
also reads, on `/v1/feed*`, the questions that were still open when it came (message-standard.md §12.2, ORCH-6634). So signing out
and in again shows the same chats and tickets. This holds for `/v1/phone/messages`, `/items`, `/updates`, `/blobs/<id>`,
`/speech/<id>`, the `reply_to` of `/v1/phone/send` and `/v1/feed*`. The workspace list is still the person's rights at
read time: no right, nothing. In `/v1/phone/messages` a `from` that is a `ph_…` id is always the person's own device.
Old browser links and phones read as before. A device that ended is remembered as long as messages are kept (90 days).
Writing, answering, keys and questions sent to one named device stay with that device.

**Proof on every write.** Every `POST`/`PUT`/`PATCH`/`DELETE` of a web device carries `X-Orch-Proof: <t>.<nonce>.<sig>`:
Ed25519 with the device's key over `orch-web-proof-v1\n{METHOD}\n{path and query}\n{sha256 hex of the body}\n{t}\n{nonce}`
(a random nonce; `<t>.<sig>` without it and without its line is still taken), `t` within 300 s of the relay's clock.
A proof is taken once: the same one again → `409 replayed`. A text with its `client_id` to `/v1/phone/send` is the
exception: the relay stores it once anyway. An upload (`POST /v1/phone/blobs`) takes its slot and day budget before
the body is read. Missing or wrong → `403 proof_needed`; a device with no key yet → `403 key_needed`. The key is made with WebCrypto
(`extractable: false`, IndexedDB) and never leaves the browser.

**Fresh code (step-up).** Always, an approving answer to a permission or review question, a command approval and
Merge need a session that typed a code in the last 10 minutes (the sign-in's own code counts when one was typed):
`403 step_up_needed`; the app asks for a code (`/app/stepup`) and sends again. A plain answer, a refusal and a text
need none.

**Workspace side.** `GET /v1/whoami` carries `web_app: {on, by, at, off_here, url}`. `PUT /v1/me/web-app {off: bool}`
turns the web app off (or on again) for this workspace alone and answers the same object; the admin's switch (`on`)
stays as it is. `workspace_off` (the same as `off_here`) and `workspace_off_at` come along; a relay from before
ORCH-5464 sends only those two and no `url`, so a workspace reads either name.

**Admin** (admin listener only): `PUT /admin/api/workspaces/<id>/web-app {on}` → `200 {on, by, at, off_here, url}`;
`POST /admin/api/browsers/<id>/signout` → `204`; `GET /admin/api/old-browser-links` → `{count, url, ends, ended}`;
`POST /admin/api/old-browser-links/stop` → `200`; `GET /admin/api/history` → `{items: [{seq, at, kind, who, what}]}`
(switch, workspace off, sign-in, key, sign-out, old links). The workspace list carries `web_app`, `mac` (ORCH-4450) and
`people_with_right`; a person carries `browsers: [{id, name, last_seen, online}]`, `macs` and `mac_blocks` (ORCH-4450, "A person's Mac"). Browsers and phones get no
link from the admin: their person signs in on them.

**Phones belong to a person** (ORCH-4504). A phone's stored list is the person's rights (any access; the workspace
Web app switch and veto are for browsers only) and is rewritten with a refresh-hint whenever a right, the person's
`devices` switch or the phone's person changes (and once at relay start); every check keeps reading that list. Phones
without a person are removed once at relay start (`phone_removed` history line); their person signs in on them. Phones
and old browser links a code was made for and never used go at relay start too, with the codes (ORCH-6954). Each phone whose list changes writes a `phone_reach` history line. A workspace a device dropped itself
(`DELETE /v1/phone/workspaces/<id>`) or that dropped the device (`DELETE /v1/phones/<id>`) stays off its list
whatever the rights say, until the device is removed.

**Old browser links** (kind `browser`, ORCH-1197). They keep working for 7 days after this relay version first
starts (`old_browser_links_end`), and only for workspaces of their old list that have Web app on (and the person's
rights when tied to one). Then their token gets `401 gone`. The admin page offers "Stop all old browser links now".
An unused one is gone.

## A phone signs in with the relay account (ORCH-6954)

The only way to add a phone: its person signs in on the relay's own page, as a Mac does (relay-signin.md,
"A Mac signs in": public client with PKCE, password, then an authenticator code typed in this sign-in; an outside
account is followed by the relay's code step; no one-click continue). The page says that a new phone is added.

| Method | Path | Request | Response |
|---|---|---|---|
| POST | `/v1/phone/signin` | no auth. `{code_challenge, code_challenge_method: "S256", state, name}` | `201 {url, expires}`. 10 starts per address per hour, 500 open in all |
| POST | `/v1/phone/signin/token` | no auth. `{code, code_verifier, public_key?, msg?}` (`public_key`: **Signing key of a phone**, a bad key → `422 invalid`; `msg`: **Phones read v2**) | `201 {phone_id, token, name, workspaces, msg, person: {id, name}}`. The code works once, for 60 s. `400 invalid_grant`; `403 devices_off`; `403 too_many_phones` (10 per person) |

The page goes back to `orch://signin/back?code=…&state=…` only. The phone belongs to that person and reaches what the
person may (ORCH-4504). The same `public_key` of the same person keeps its `phone_id` and ends the old token. An admin
Reset of the person removes every phone that signed in this way (phones paired with a code before codes went away stay).

**Whose phone it is.** Each phone in a workspace's directory (`GET /v1/refresh`, `workspaces.phones[]`) carries
`person: {id, name, right}`, `right` = `owner` \| `member` \| `null` on that workspace. The workspace takes this as
who the phone is (`human:relay.rp_…`, as a dashboard sign-in through the relay): an owner's phone may do everything, a
member's everything but allow another workspace. A tie made in the workspace to another of its people still narrows.

## A person's Mac (ORCH-4450)

orch Companion on a person's Mac can be asked by the helpers of the workspaces that person **owns**: take a
screenshot, read a file, open a link. The relay is the post office between the two. It checks who may reach whom and
how often, and it carries sealed messages; it never opens them. Design: ORCH-4449 (`companion-mac-design-note`),
code: `relay/src/mac.rs`, `relay/src/macsig.rs`. The other contracts that belong to it: `msgsig.md` "Version 2",
`relay-signin.md` "A Mac signs in", `mac.md` §2 (the `mac` messages), `mac.md` §1 (sealing and key
check). Test examples: `vectors/msgsig-v2-p256.json`, `vectors/mac-seal-v1.json`, `vectors/mac-check-v1.json`
(made by `scripts/gen_mac_vectors.py`).

The computer in a customer's network (network reach) uses the same post office with routes of its own under
`/v1/reach/`: `reach.md` (the messages) and `reach-link.md` (joining, routes, log).

**A Mac is a device of kind `computer`.** It is stored with the phones and browsers (`ph_…` id, tied to one person
`rp_…` from the start) and shown as "Mac" on the admin page. It never joins the chat feed: its list of workspaces is
always empty, so it is in no `phones` list of `GET /v1/refresh`, gets no fan-out, no push and no subscriber event.
Its token is refused on every phone route (`401`). It only takes `mac` requests and sends `mac_result` and
`mac_check` messages. Removing the person, a Reset (higher `gen`), Block or Sign out ends it at once.

**Mac auth** (every route `/v1/computer/*` except `signin` and `token`): three headers.

| Header | Value |
|---|---|
| `X-Orch-Computer` | `ph_…`, the device id (`token` answer) |
| `Authorization` | `Bearer mc_<43 chars>` (SHA-256 hash only is kept) |
| `X-Orch-Mac-Sig` | `t=<unix seconds>,sig=<base64url, 64 bytes>` |

The signature is made with the Mac's sign key (ECDSA P-256, `msgsig.md` "Version 2") over
`"orch-mac-req" 0x00 <relay origin> 0x00 <method> 0x00 <path and query> 0x00 <SHA-256 hex of the body> 0x00 <t>`
(`<relay origin>` = the relay's public address without a trailing `/`; the body hash of a call without a body is
that of the empty text). `t` must be within 60 s of the relay's clock. The relay keeps every signature it saw for
2 minutes and refuses one it has seen. So a token read from a log gives nothing. Answers for a bad call:

| Status, error | When |
|---|---|
| `401 unauthorized` | no or wrong id or token; the Mac is signed out, blocked, removed or its person was Reset |
| `401 bad_proof` | no `X-Orch-Mac-Sig`, `t` more than 60 s off, or the signature does not fit the call |
| `409 replayed` | this signature was already used (the same call must be made again with a new `t` and signature) |

Every call also sets the Mac's `last_seen` and keeps its `X-Orch-Version`. A call that fails after the signature
check has still used the signature.

**Reach.** A workspace may reach a Mac only when all of these hold. The relay checks them on every request, every
delivery and every answer (not only once):

1. the Mac's person has the right **owner** on the workspace (members may come later);
2. the relay admin's switch **May use a person's Mac** is on for the workspace (default off);
3. the workspace turned **This Mac** on for itself (`PUT /v1/mac/on`, default off) and the person's `devices` switch
   is on (`relay-signin.md`, `PATCH /admin/api/people/<id>`);
4. the person ticked the workspace on the Mac (`PUT /v1/computer/workspaces`).

Rules 1-3 are "before ticking": they decide what the Mac may be offered (`places`) and what may be ticked. The key
check (`mac.check`, `mac_check`) needs only rules 1-3, so it can run before the tick; everything else needs all four.
A failed rule is `403 not_reachable` ("This Mac cannot be reached from this workspace now.").

### Sign-in (no Mac auth)

| Method | Path | Request | Response |
|---|---|---|---|
| POST | `/v1/computer/signin` | `{code_challenge, code_challenge_method: "S256", state, name, sign_key, proof}`. `code_challenge`: 43 of base64url; `state`: 22-128 of `[A-Za-z0-9_-]`; `name`: the Mac's name, 1-60 printable characters (no control, direction or zero-width characters); `sign_key`: 33 bytes SEC1 compressed P-256, base64url; `proof`: base64url of 64 bytes, the sign key's signature over `"orch-mac-signin" 0x00 <relay origin> 0x00 <code_challenge> 0x00 <state>` (msgsig.md "Version 2"). The seal key is not sent here: the device id is not known yet (see `PUT /v1/computer/seal-key`) | `201 {flow: "sf_…", url: "<public origin>/signin/sf_…", expires}` (10 min). `422 invalid` for a bad field; `401 bad_proof` when the proof does not match the key (a flow cannot carry a key the caller does not hold); `429 rate_limited` after 10 starts per address (IPv6: per /64) in an hour (no `retry_after`). 500 open flows at most in all: a full list drops the oldest one of the network that holds the most (IPv6: per /48), it never refuses a new start |
| POST | `/v1/computer/token` | `{code, code_verifier}` | `200 {device: "ph_…", token: "mc_…", person: {id, name}}`. The code works once, for 60 s, only with the verifier; it is spent on the first try. Any problem with the code (unknown, used, ended, not a Mac flow, wrong verifier, no authenticator code typed in this sign-in): `400 invalid_grant`. After a good code: `403 devices_off` (the person's phones and browsers are off), `403 blocked` (the admin blocked this key), `409 other_person` (this key is signed in for another person now; after a sign-out another person may sign in and the Mac gets a new device id, ORCH-4851) |

The sign key is registered here and nowhere else. Signing in again with a known key of the same person **keeps the
device id** (new token, new name, the old token ends), so the key checks stay valid. A Mac that was removed earlier
and signs in again is a new device. A `mac_signin` line goes into the admin history. The browser part (pages, code
step, callback `orch-companion://signin/back`) is in `relay-signin.md` "A Mac signs in".

### The Mac side

| Method | Path | Request | Response |
|---|---|---|---|
| PUT | `/v1/computer/seal-key` | `{envelope}`: the Mac's seal key, certified by its sign key: `sig_v` 2, purpose `seal-key`, signed bytes `{"v":1,"device":"ph_…","seal":"<65 bytes SEC1 uncompressed, base64url>","created_ms":<int > 0, at most 5 minutes ahead of the relay's clock>}` (exactly these four fields; `device` = this Mac) | `201` stored, `200` the same statement again, `409 stale` when a newer one is stored (a statement with a lower `created_ms`, or the same `created_ms` with other bytes, is never taken: no rollback). `422` with the msgsig code (`bad_envelope`, `missing_signature`, `unknown_key`, `bad_signature`, `bad_json`, `bad_field`), `403 wrong_sender` (`device` is another Mac). The Mac is sent requests only after this call: before it a workspace gets `409 not_ready` |
| GET | `/v1/computer/places` | – | `{items: [{id: "ws_…", name, online, ticked, sign_key, seal}]}` sorted by name: the workspaces that pass rules 1-3. `sign_key` = the workspace's Ed25519 key as in `GET /v1/me/signing-key` (`{alg, public_key, key_id, registered_at}` or `null`); `seal` = the workspace's newest signed seal-key statement (the envelope as sent, or `null`). The Mac checks both itself; the relay's word is never enough |
| PUT | `/v1/computer/workspaces` | `{items: ["ws_…", …]}` (at most 50): the whole list of ticked workspaces | `200 {items}` (duplicates dropped). A workspace that does not pass rules 1-3 → `403 not_reachable` and nothing changes. `422 invalid` for a bad list |
| GET | `/v1/computer/live` | `Last-Event-ID` (optional) | An event stream (`text/event-stream`), see below |
| POST | `/v1/computer/ack` | `{id: "mq_…"}` | `200 {id, status: "taken"}` (also when called again). `404 not_found` (no such request for this Mac), `410 gone` (it ran out before the Mac took it: the workspace was told `not_delivered`), `403 not_reachable` |
| POST | `/v1/computer/results` | `{envelope}`: a `mac_result` or a `mac_check`, `sig_v` 2, purpose `msg`, signed with the Mac's sign key (fields: `mac.md` §2) | `201 {id, status: "stored"}`; `200 {id, status: "duplicate"}` for the same bytes again; `409 replayed` for the same id with other bytes; `409 no_request` (a `mac_result` whose `reply_to` is no open request from that workspace to this Mac, or one that was answered already); `403 not_reachable`; `422` with the msgsig codes (`bad_envelope`, `missing_signature`, `unknown_key`, `bad_signature`, `bad_json`, `bad_field`), `403 wrong_sender` (`from` is not this Mac) |
| POST | `/v1/computer/signout` | – | `204`. The token ends, the keys stay for a new sign-in, every request still waiting gets `not_delivered` |
| POST | `/v1/computer/blobs` | the sealed file (`OMS1…`, raw bytes), `Content-Length` | `201 {blob_id: "b_…", size, sha256}`. The signature covers the SHA-256 of these bytes (the token is checked first, the signature when the body is in) |
| GET | `/v1/computer/blobs/<id>` | – | the sealed file, only for the addressee of a stored message that names it (else `404`) |

**The stream.** `GET /v1/computer/live` is a signed call (the signature is made once, when the stream opens). At most
**2 streams per Mac**; a third gets `429 too_many_streams`. A bad `Last-Event-ID` → `422 invalid`. A comment line
` ping` comes every 25 s. The stream ends when the Mac is signed out, blocked or removed, or its person is Reset.

| Event | `id:` | `data:` |
|---|---|---|
| `places` | – | the answer of `GET /v1/computer/places`, sent first and again whenever it changed (a switch, a tick, a right, a workspace's new seal key) |
| `mac` | opaque cursor | one waiting request: `{seq, id: "mq_…", kind: "req", from: "ws_…", to: "ph_…", action, envelope, blob_id?}`; `envelope` is the signed message as the workspace sent it |

A `mac` event goes out for a request that is not taken yet, still inside its 2 minutes, from a workspace that passes
the reach rules now (all four; for `mac.check` rules 1-3). The Mac resumes with `Last-Event-ID: <last id>`; without
it every waiting request comes again. A request stays on offer until the Mac acks it. Each stream gets each request
once.

### The workspace side (workspace auth)

| Method | Path | Request | Response |
|---|---|---|---|
| PUT | `/v1/mac/on` | `{on: bool}` | `200 {on, by, at, workspace_on, workspace_at}`: This Mac on or off for this workspace (Personal sets it; off by default). `on`, `by`, `at` are the admin's switch (read only here) |
| PUT | `/v1/mac/seal-key` | `{envelope}`: the workspace's seal key, `sig_v` 1 (Ed25519), purpose `seal-key`, signed by the workspace's registered key, signed bytes `{"v":1,"ws":"ws_…","name":"…","seal":"<65 bytes SEC1 uncompressed, base64url>","created_ms":<int > 0, at most 5 minutes ahead of the relay's clock>}` (exactly these five fields; `name` 1-80 characters, no control characters) | as the Mac's `PUT /v1/computer/seal-key`: `201`, `200`, `409 stale`, `422`, `403 wrong_sender` (`ws` is another workspace). The workspace sends a new one every 24 h |
| GET | `/v1/mac/devices` | – | `{on, by, at, workspace_on, workspace_at, items: [{id: "ph_…", name, kind: "computer", person: {id, name}, online, last_seen, ticked, sign_key: {alg: "p256", public_key, key_id}, seal}]}`: the signed-in Macs of the workspace's owners that pass rules 1-3 (`ticked` says rule 4). `online` = the Mac has a stream open now. `seal` = the Mac's signed statement or `null` |
| POST | `/v1/mac/requests` | `{envelope}`: a `mac` request, `sig_v` 1, purpose `msg`, signed with the workspace's key (fields: `mac.md` §2) | `201 {id, status: "queued"}`; `200 {id, status: "duplicate"}` for the same bytes again; see the checks below |
| GET | `/v1/mac/results?wait=0..30` | – | `{items: [item]}`, oldest first, at most 50, until acked. Long-polls up to `wait` seconds (default 0) when nothing waits. `422 invalid` for a bad `wait` |
| POST | `/v1/mac/results/ack` | `{ids: ["mr_…"\|"ma_…"\|"mk_…", …]}` (1-100) | `200 {acked: n}`. The rows and their files go now; an id that is not this workspace's is skipped |
| POST | `/v1/mac/blobs` | the sealed file (`OMS1…`, raw bytes) | `201 {blob_id, size, sha256}` (checks as for a Mac's upload) |
| GET | `/v1/mac/blobs/<id>` | – | the sealed file, only for the addressee of a stored message that names it (else `404`) |

A result item is `{seq, id, kind, from, to, envelope, action?, reply_to?, status?, blob_id?, relay?}`:

| `kind` | What | `envelope` |
|---|---|---|
| `res` | a Mac's `mac_result` (`status` and `reply_to` repeated outside, for convenience; the signed bytes decide) | the signed message |
| `check` | a Mac's `mac_check` step of the key check | the signed message |
| `relay` | the relay's own `not_delivered` for a request (`relay: true`, `status: "not_delivered"`, `reply_to` = the request id, `id` = `mr_…`). Unsigned, `envelope: null`: **a hint, never proof** | `null` |

**Checks of `POST /v1/mac/requests`**, in this order (the first that fails answers):

| Status, error | When |
|---|---|
| `401 unauthorized` | workspace token |
| `422` msgsig codes | the workspace's key: no usable key `unknown_key`, `key_withdrawn`, `key_blocked` (as `POST /v1/messages`); then envelope, key id, signature, strict reading: `bad_envelope`, `missing_signature`, `unknown_key`, `bad_signature`, `bad_json` |
| `422 bad_field` | the signed bytes must hold exactly `v` 1, `id`, `from`, `to`, `type` `"mac"`, `action`, `created_ms`, `expires_ms`, `sealed`, nothing else; `id` = `mq_` + 26 Crockford base32 characters (capital letters, no I L O U); `to` = `ph_` + 10; `action` from the list in `mac.md` §2; `expires_ms` > `created_ms` and at most `created_ms` + 120000; `created_ms` at most 60 s ahead of the relay's clock and `expires_ms` at most 3 minutes from now (no request made for later); `sealed` as in `mac.md` §2.2 |
| `403 wrong_sender` | `from` is not the calling workspace |
| `200 duplicate` / `409 replayed` | the id is known: the same signed bytes → `duplicate`, other bytes → `replayed` (msgsig.md step 6) |
| `422 expired` | `expires_ms` has passed |
| `403 not_reachable` | the Mac is unknown, signed out, blocked or not this workspace's owner's, or the reach rules fail (rule 4 is not needed for `mac.check`) |
| `409 not_ready` | the Mac has not sent its seal key yet |
| `429 rate_limited` | a limit below; `retry_after` seconds |
| `422 signed_mismatch` | the file named in `sealed` was not uploaded by this workspace, or its size or hash differs, or another message names it already |

Nothing of a refused request is kept (the count and the file claim are undone together). The relay does not open
`sealed` and does not look at an inline body beyond its size and `OMS1` start.

**Life of a request.** A request waits for the Mac **2 minutes** (`expires_ms`). Taking it (`ack`) ends the 2 minutes.
When the Mac has not acked by `expires_ms` the relay marks it and writes a `not_delivered` row for the workspace
(also at once when the Mac signs out, is blocked or removed). That row is only a hint: the Mac may have taken the
request just before. A **signed** `mac_result` for the request is still taken afterwards (`201`), as long as the
request row exists (1 day at most). Rows of requests and results are deleted when acked (results), and in any case
after 24 h.

**Limits** (counted by the relay; `429 rate_limited` with `retry_after` seconds in the body and `Retry-After` in the
header; the Mac and the workspace count again on their side):

| Counter | Default | Notes |
|---|---|---|
| requests per workspace and Mac pair | 30 a minute, 300 a day | |
| requests per Mac (all workspaces) | 600 a day | |
| bytes of files per sender | 1 GB a day | per workspace and per Mac, counted on upload; an upload whose `Content-Length` would pass the day is refused before it is read |
| uploads at once | 2 per sender | more → `429 busy` (when the relay itself is short of upload room: `503 busy`); each upload may take 5 minutes (`408 request_timeout`) |
| sign-in starts | 10 an hour per address (IPv6: per /64), 500 open in all | `POST /v1/computer/signin`; past 500 the oldest of the busiest network goes, nobody is refused |
| streams | 2 per Mac | `429 too_many_streams` |

`mac.cancel` and `mac.check` are not counted in the request limits; they have their own fixed limit of 20 a minute per
workspace and Mac pair. The first three are an admin setting (below).

**Files** are sealed by the sender before upload (`mac.md` §1): the relay checks only the size (at most 25 MB of
plaintext, so at most 25 MiB + 89 bytes sealed) and the start `OMS1`, seals the bytes again with its own master key (AAD
`mac:<blob_id>`) and keeps them as files in the folder `mac-blobs/` of its data folder, not in the database, so a
backup can leave the folder out. A workspace uploads only while both switches (rules 2 and 3) are on, else
`403 not_reachable`. The upload answer's `sha256` is of the sealed bytes. Only the addressee of a stored
message that names the file may fetch it, a request's file only while that request is open (in its 2 minutes, not
taken, not answered, not ended) (`application/octet-stream`, `nosniff`, `no-store`). A file is deleted when
the addressee takes the message: the workspace when it acks the result, the Mac when it acks the request (so the
addressee **fetches before it acks**); after 24 h at the latest; after 1 h when no message names it. A message names
a file once.

### Admin (admin listener only)

| Method | Path | Request | Response |
|---|---|---|---|
| PUT | `/admin/api/workspaces/<id>/mac` | `{on: bool}` | `200 {on, by, at, workspace_on, workspace_at}`: the switch **May use a person's Mac** (default off). `404` unknown workspace. History line `mac_switch` |
| POST | `/admin/api/computers/<id>/signout` | – | `204`: the Mac's token ends at once; the person may sign it in again. `404 not_found` "No such Mac." |
| POST | `/admin/api/computers/<id>/block` | – | `204`: signed out, **removed**, and its sign key remembered: its next sign-in is `403 blocked`, for any person and also after the person is removed, until the admin unblocks. `404` as above |
| DELETE | `/admin/api/people/<id>/mac-blocks/<key>` | – | `204`; `<key>` = the blocked key as in `mac_blocks[].key`. `404` "No such blocked Mac." |
| GET | `/admin/api/mac-blocks` | – | `{items: [{key, name, fingerprint, at, person}]}`: the blocked Macs whose person was removed (`person` = the removed person's id, for the `DELETE` above). Additive, ORCH-4851 |
| GET / PUT | `/admin/api/mac-limits` | PUT: any of `{pair_per_minute, pair_per_day, mac_per_day, bytes_per_day, ctl_per_minute, ctl_per_day}` (whole numbers from 1 to 600, 100000, 100000, 100 GiB, 600 and 100000; a field left out keeps its value; the last two count `mac.control` and `mac.screen_read` per pair, default 60 and 1500; one Mac takes at most twice `ctl_per_minute` and twice `ctl_per_day` from all workspaces together) | `{pair_per_minute, pair_per_day, mac_per_day, bytes_per_day, ctl_per_minute, ctl_per_day}`. `422 invalid` for a number outside its range. A history line `mac_limits` |

The admin history (`GET /admin/api/history`) gets the kinds `mac_signin`, `mac_signout`, `mac_workspace` (a workspace
turned This Mac on or off), `mac_switch`, `mac_block`, `mac_unblock` and `mac_limits`, each with a plain line. Requests
and results are not written to it.
Fields added to older objects:

- **Workspace list** (`GET /admin/api/workspaces`): every item has `mac: {on, by, at, workspace_on, workspace_at}`
  (`by` is `admin` or `null`; times RFC 3339 or `null`).
- **Person** (`GET /admin/api/people`, `…/<id>`, in `relay-signin.md`): `macs: [{id, name, last_seen, online,
  signed_in, fingerprint}]` and `mac_blocks: [{key, name, fingerprint, at}]`. `key` = the sign key as 66 hex
  characters, `fingerprint` as in msgsig.md "Version 2". `signed_in` is false after a sign-out. `online` = its stream
  was seen in the last 60 s (`GET /v1/mac/devices` has the live value). `phones`
  of a person never lists a Mac.
- **Phones** (`GET /admin/api/phones`): a Mac is an item with `kind: "computer"`, `paired` = signed in, `workspaces: []`.
  A signed-out Mac counts as `offline` in `counts` and `state`, never as `waiting`.
  `DELETE /admin/api/phones/<id>` removes it like any device; use Block to refuse its key too.

**What the relay sees, and what it does not.** It sees which workspace uses which Mac, the action name, the times,
the sizes and the result status. It never sees arguments, results or files: they are sealed (HPKE) before they reach
it, and it cannot make the Mac act, because the Mac checks the workspace's signature and the key check the person
did (`mac.md` §1). A relay that lies about keys is the one thing sealing cannot stop alone; the key check exists
for that.

## Sign in with the relay (Login 3, ORCH-3033)

The relay signs people in to the dashboards of its workspaces: `relay-signin.md` is the contract (workspace routes
`/v1/signin/flows|exchange|key|check`, the pages under `/signin/…`, the admin routes `/admin/api/people…`,
`PUT /admin/api/phones/<id>/person`, `PUT /admin/api/workspaces/<id>/dashboard`, `GET /admin/api/signin/providers`).
Additive here: the admin lists carry `dashboard_url` (workspaces) and `person` (phones and browsers), both `null`
until the admin sets them, and `dashboard_urls` (ORCH-4461: every dashboard address, the main one first; `[]` when
none is set). Phones and other workspaces get only the main one, as `dashboard_url`.

## Relay fan-out (new in §12, ORCH-2828)

Contract: message-standard.md §12 (owner 2 Dec 2026). Model and cases: `validate.py` `ms_*` of §12.10,
`vectors/message-standard-fanout-v1.json`. Built additively first; the old routes go at the cut-over (§12.9).

**Sending (workspaces).** `POST /v1/messages` takes `to` = `ws_…`, `person` or the chat id (equal to `chat`). The
relay stores the row once and fans it out as a read view (§12.1, §12.2). A message from any sender that carries
`relay` or `via` → `422 invalid` before any other check.

**Push (ORCH-2836).** A message or request to `person` or a chat is pushed to every phone that reaches the sending
workspace, with the summary alone (§4.6) and the same rules as before (mutes, the text budget, quiet update kinds);
a `state` is never pushed (§6.1); new chat lines in a `ticket` state can ring as news of that ticket (**What rings**). A `state` `grant` to `person` is recorded, so a device may take that Always back.
The push carries the workspace's `envelope` (signed push, ORCH-1296) only when the message holds nothing beyond its
summary that a push may not carry (ORCH-3183), read as an allowlist: only the routing fields, `summary`, a question's
`request` and the body fields `update`, `by`, `group`, `group_ref`, `question_id`, `general`, `speak`; so never with
`details`, `links`, `attachments` or a ticket page. Then the workspace's signed copy of the words alone
(`push_envelope`, msgsig.md "Push copy", `serves` `push_copy`) rides as the push's `envelope` instead (ORCH-5809).
It is still left out above 4096 bytes. The phone checks a v2 envelope itself (signed `schema: "orch.msg/2"`, `id` and `from` as
pushed, `to` = `person` or a chat, `kind` = `request` for a question push, `message` for a text push) and then shows
`<key> · <summary>` (or `<update title>: <summary>`); otherwise "New message from <workspace>", and the tap still
opens the chat the item is in.

| Method | Path | Request | Response |
|---|---|---|---|
| PUT | `/v1/chats/<chat>` (workspace auth) **new in §12** | `{ticket: "t_…", members: [ws…]}` | `200 {chat, host, members}`. Only the host: `<chat>` must be `c_` + the first 16 hex characters of SHA-256(`"<caller>/<ticket>"`), else `403 not_host`; the caller is a member, 2 to 8 members, no repeats (`422`); every member connected with the host by `talk` both ways, else `403 not_allowed`. The same call again replaces the list (members that left stop getting the chat's items at once) |
| GET | `/v1/feed?after=&limit=` (device auth: `X-Orch-Phone` + `Authorization: Bearer`, origin rule) **new in §12** | – | `{items: [{cursor, workspace_name, from_name?, message}], next, more}`: the device's rows oldest first in store order (§12.2): items to `person` of a workspace on its list, items of its workspaces' group chats, command cards and device writes to its workspaces, and the state of all of them. `message` is the stored `orch.msg/2` with the relay's `via` and, on state it settled, `relay`. `workspace_name` names the workspace the item belongs to (a command card's target); `from_name` (additive, ORCH-2854) names the sending workspace, so a card says who asks even when that workspace is not on the device's list; left out for a device's own write or a workspace the relay does not know. Filtered by the device's list at read time; only rows since the device was paired. `limit` 1 to 200 (default 100); `next` = the cursor to send as `after` (`null` = nothing new); `more` = call again now. A bad `after` → `422`. **Newest ticket snapshot only** (additive, ORCH-3535): of the quiet ticket snapshots (`state` `ticket` from the ticket's own workspace, with `state.rev`) the feed keeps only the newest per (workspace, ticket), ordered by `state.rev` (the workspace counts it up per ticket), never by arrival: an older revision that comes late is left out itself. A full snapshot covers every older one; a light one (`ticket_view.light`) covers only older light ones (it overlays the last full page). The row, its signed bytes and every other reader stay; questions, results, failures and other messages are never left out or changed. A snapshot without `state.rev` stays |
| GET | `/v1/feed/live` (device auth) **new in §12** | `Last-Event-ID` = a cursor (or `?after=`) | `200 text/event-stream`: `id: <cursor>`, `event: msg`, `data: <the feed item on one line>`; first everything after the cursor, then live. `event: changed`, `data: {}`, no `id` (additive, ORCH-4939): a workspace on the device's list sent something in the old format (`orch.msg/1`, not a feed item) since the stream opened; read `/v1/phone/*` again. A client that does not know the event ignores it. `event: words`, no `id` (additive, ORCH-7021): see Live words below. `: ping` every 25 s. Closed when the device is cut. At most 2 open streams per device (`429 too_many_streams`). The browser uses it; the phone may use push plus `/v1/feed` |
| POST | `/v1/feed/messages` (device auth) **new in §12** | one `orch.msg/2` from the device to one workspace on its list, with the msgsig.md `envelope` (purpose `msg`, the device's key) | an answer or decision: `201 {id, settled: {value, rev, where, at}}` (settled at once, §12.3); `409 already_answered` / `409 already_decided` `{settled: {value, where, at}}`; same `client_id` and content → `200 {…, duplicate: true}`, other content → `409`. A read mark: `201 {id, read_up_to}` or `200 {kept: true}`. A device without a key → `403 no_key`; wrong key or signature → `422 bad_signature`; not on its list → `403 not_allowed`; beyond the chat's last `seq` → `422`; a chat the relay does not know → `404` |

**Live words (ORCH-7021).** What a helper writes right now as the answer to a device's General text, until the answer
itself comes as a message. Nothing is stored, pushed or written to a log; a relay without the route answers `404` and
the workspace then sends the answer alone.

- `POST /v1/live-words` (workspace auth): an ordinary signed `orch.msg/1` text to one `ph_…` with `body: {text,
  general: true, live: {n, end?}}` and `reply_to` = a text this very device wrote to this workspace in the last hour
  (else `403`). `text` = the whole text so far, not a piece. `n` = a rising number (milliseconds): an older one than
  the relay has is dropped. `live.end: true` = nothing more to show (the `text` is not read then). Same signature,
  schema and reach rules as `POST /v1/messages`, which refuses a body with `live`. `200 {}`. At most 400 a minute per
  workspace (`429`).
- The relay keeps the newest words per device and workspace in memory for 90 s, so the workspace sends words that
  still stand again every 30 s. The device's open `GET /v1/feed/live` gets `event: words`, `data: {workspace,
  reply_to, text, at, message}`, no `id`; an empty `text` is the end. Only that device gets them. `message` = the text as
  the workspace sent it, with its `envelope`: the app checks it like every message (msgsig.md), reads the words, `n` and
  `end` from the signed bytes only, and shows nothing from a workspace it has not accepted or with an `n` it had.
- The device shows them as the last line of that workspace's General chat with "Writing…" in place of the time, in
  memory only, never read aloud and with no notification. They go when a helper's message with that `reply_to`, or any
  newer one of the helper, stands in the chat; 3 s after the end; 90 s after the last event.

**Push times (ORCH-7021).** How long a push takes to reach the device; only the milliseconds are kept, for 30 days.

- `GET /v1/phone/push-seen?id=<message_id or text_id of the push>&at=<ms>` (device auth): `200 {}`, always. The browser's
  worker calls it while it shows the notification (no `at`: the relay's clock counts); the app sends the time iOS
  delivered it, when it is open. Each push counts once, and only within a day.
- `GET /v1/push-times` (workspace auth): `200 {days: 30, web: {count, median_ms, p90_ms, max_ms}, app: {…}}`, `{count: 0}`
  when nothing is measured. Shown by `orch relay push-times`.

**As built (ORCH-2829, ORCH-2830).** Details the table leaves open:

- **Device signature.** A `POST /v1/feed/messages` write is signed like a workspace's `orch.msg/2` (msgsig.md,
  ORCH-2743): the signed bytes are the message itself without `envelope`, purpose `msg`, checked with the key the
  device sent at pairing, and must say exactly what the request says (else `422 signed_mismatch`). Any other
  signature refusal is `422 bad_signature`; the same id with other signed bytes is `409`. A workspace's envelope on
  a message to `person` or a chat is checked and handed on as on the other v2 routes.
  The stored write keeps the envelope, so the owner's inbox gets it for its re-check; `via` = `{by: phone|browser,
  person: "human:<device id>", verified: true}`.
- **Other device writes** (a note, a command, a Take back) on `/v1/feed/messages` follow the rules of
  `POST /v1/phone/messages`, signed as above. A retry of a settled answer or decision (same `client_id`, same
  content) answers `200 {id, client_id, settled, duplicate: true}` with the item's state now.
- **Workspace read mark.** `POST /v1/messages` with `kind: state`, `subtype: read`, `to: person` (or the chat),
  `state.reader: "human:workspace"` (anything else `403`): `201 {id}` when the mark grew, `200 {id, kept: true,
  read_up_to}` when not (nothing stored or fanned out), `422` beyond the last `seq`, `404` for a chat the relay does
  not know, `403` for a chat it is not in. The chat's last `seq` is the highest `seq` the relay stored for that chat.
- **Owner state.** A `state` `item` from the item's owner must carry a `rev` above the relay's for that item (else
  `409`, "Send yours with a higher rev") and may not move the value back (`409`); it confirms or overrides a value
  the relay settled. The same rule is applied without refusing to owner state sent by the old routes.
- **Storage.** A forward-only, idempotent change: new tables (`fan_chats`, `fan_rows`: one index line per row and
  workspace it reaches, `item_state`, `read_marks`) and two added columns on `messages` (`chat`, `chat_seq`).
  Nothing is dropped or rewritten. Rows stored before it stay as read-only history behind the old routes (no
  migration of stored data); new `orch.msg/2` rows of the old routes are indexed too, so devices see command cards,
  device writes and items to `phones` in their feed until the cut-over.
- Items to `person` are not pushed yet; the phone reads them with `/v1/feed`. Subscriber events (§12.7) come with
  S5 (ORCH-2831).

**Relay-written state (§12.3).** After a settle the relay writes `state` `item` from the item's owner with the next
`rev`, `where: phone|browser`, `by: human:<device id>` and the envelope field `relay: {settled: true, at}`, and
fans it out to every feed, subscriber and inbox that saw the item, the owner's inbox included. The signed write
itself goes to the owner's inbox. The owner's later state with a higher `rev` wins; the relay never moves a value
back and never over a value the owner settled.

**Read marks (§12.6).** One per (reader, chat): a device's mark is its person's (`human:<device id>`, from the
sign-in, a `reader` in the message is ignored); a workspace's is its own dashboard (`reader: "human:workspace"`).
A mark never moves another reader's mark. The relay keeps the highest and fans out `state` `read` only when it grew.

**Subscriber events (§12.7, D5).** `/v1/sub/<token>/events` and `/stream` hand out
`{id, workspace: {id, name}, message}`: the reduced `orch.msg/2` item (ids, links, kind, subtype, summary, `via`,
`relay`; of state the value line, the read mark or the ticket's title and status; never details, attachments,
options, task, `by`, a grant or `body`). SSE `event: msg`. Scope: everything a workspace in scope sent to `person` or
a chat. HMAC and the secret scan as today. `POST /v1/sub/<token>/answer` stays.

**Cut-over (§12.9).** After it: a v1 envelope → `422 old_format`; `to: phones` or `ph_…` → `422 invalid`; the v1
phone routes and `/v1/phone/items` → `410 gone`; no `needs_update`. Stored v1 rows are kept (read-only history or a
one-time migration after a backup; the relay job says which).
