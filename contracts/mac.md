# A person's Mac: sealing, the key check and `mac` messages (ORCH-4450)

Companion on a person's Mac and the workspaces that person owns, through the relay. Design: ORCH-4449. The relay
routes: relay-api.md "A person's Mac"; the Mac's sign-in: relay-signin.md; message signatures version 2: msgsig.md
"Version 2". Other keys and tokens: crypto.md; chat messages: message-standard.md (`mac` messages are not chat items).

## 1. Sealing and the key check

Companion on a person's Mac and the workspaces that person owns talk through the relay (relay-api.md "A person's
Mac"). The relay is not trusted with what is asked or answered: arguments, results and files are **sealed** to the
receiver before they reach it. Standard pieces only: HPKE (RFC 9180), ECDSA P-256 and SHA-256, AES-256-GCM. Nothing is
invented but the byte layout around them. The relay sees who, which action, when and how big; never the content.
Design: ORCH-4449 (`companion-mac-design-note`, §2 and §4). Test examples: `vectors/mac-seal-v1.json` and
`vectors/mac-check-v1.json`, made by `scripts/gen_mac_vectors.py` (never edited by hand; the expected result is written
per case, independent of the relay and the apps). A library must pass them all.

### 1.1 Sealing

- **HPKE, RFC 9180, base mode (0x00)**, suite DHKEM(P-256, HKDF-SHA256) `0x0010`, HKDF-SHA256 `0x0001`,
  AES-256-GCM `0x0002`. One message = one HPKE single shot with a fresh sender key, so there is no session to lose.
  Sequence number 0, empty `aad`. The generator proves its own HPKE against the CFRG test vector for exactly this suite
  (mode 0, kem 16, kdf 1, aead 2) before it writes a file; the vectors file repeats that vector (`rfc9180`).
  CryptoKit (`HPKE.Ciphersuite.P256_SHA256_AES_GCM_256`, macOS 14 and later) and a library with RFC 9180 support in
  the workspace do this; a library that is not tested against the CFRG vectors is not used.
- **Receiver keys.** A request is sealed to the **Mac's seal key**, a result to the **workspace's current seal key**.
  Both are P-256 key agreement keys, 65 bytes SEC1 uncompressed, each certified by its owner's sign key in a signed
  statement (msgsig.md, purpose `seal-key`), so the relay cannot swap them. The workspace's seal key changes every
  24 hours; the old private key is deleted when its last open request is done, so a server disk that leaks later
  opens at most a day of traffic the relay may have kept. The Mac takes only a statement with a higher `created_ms` and
  only one signed by the sign key it checked (§1.2).
- **`info`** binds the seal to its message:
  `"orch-mac-seal-v1" 0x00 <"req" or "res"> 0x00 <message id> 0x00 <from> 0x00 <to> 0x00 <action>` (UTF-8, joined by one
  `0x00` byte). For a request the id is the `mq_…`, `from` the workspace, `to` the Mac. For a **result** it is the
  result's own id `ma_…`, `from` the Mac, `to` the workspace, and `action` is the action of the request it answers. A sealed
  body cut from one message and pasted into another does not open (vectors `wrong_info_other_*`).
- **Sealed bytes (`OMS1`)** = `"OMS1"` (4 bytes ASCII) ‖ `enc` (65 bytes, the HPKE encapsulated key) ‖ ciphertext (the
  AES-256-GCM output with its 16-byte tag at the end). At least 4 + 65 + 16 bytes. A reader checks the magic, then
  opens; a wrong magic (`OMS2`), a flipped bit, a cut message or another recipient's key is "does not open"
  (vectors `wrong_magic`, `flipped_ciphertext_*`, `truncated`, `wrong_recipient_key`).
- **Plaintext framing** = a 4-byte big-endian length `N` ‖ `N` bytes of strict JSON (msgsig.md rules, compact, UTF-8) ‖
  the file bytes, if any. A request's JSON is `{"v":1,"ticket":{…},"run":"…","args":{…}}`; a result's JSON describes the
  answer (§2.3 and §2.5). The ids, sender, addressee and action are **not** repeated inside:
  `info` and the outer signature hold them.
- **Size.** Up to **64 KB** of plaintext goes inline (`sealed: {"inline": "<base64url of the sealed bytes>"}`); more
  goes as a file (`sealed: {"blob_id", "size", "sha256"}` of the sealed bytes) up to **25 MB** of plaintext. The relay's
  limit for the sealed form is the plaintext limit plus 89 bytes (4 magic, 65 enc, 16 tag, 4 length).
- **Seal first, then sign.** The sender seals, then signs the outer message that carries `sealed` (msgsig.md; the
  signature covers the inline bytes, or the blob's size and hash). Someone who strips the signature and signs the
  sealed bytes as himself fails: `info` names the real sender, and the body does not open for another one.
- **Files at the relay** are sealed bytes again encrypted with the relay's master key (crypto.md §2, AAD `mac:<blob id>`), kept
  outside the database, deleted when taken, after a day at the latest, and kept in a folder a backup can leave out. The relay never has
  a key to the content.

### 1.2 The key check (two 6-digit codes)

A relay that lies about keys could read and forge everything. So the person checks **once per workspace and Mac**,
with commit-then-reveal codes (the pattern of ZRTP and Bluetooth numeric comparison), so the relay cannot try many
keys until a code fits. Only the two **sign keys** are checked; seal keys are certified by them, so the daily seal key
change needs no new check. All hashes are SHA-256; `round id` is the ASCII text `kr_…`; the workspace's sign key is its
raw 32-byte Ed25519 key, the Mac's its 33-byte compressed P-256 key.

1. On the Mac the person ticks the workspace. Companion starts a round and sends the **commit** =
   SHA-256(`"orch-mac-commit-v1"` ‖ round id ‖ Mac sign key ‖ SHA-256(workspace sign key it received) ‖ `Nm`), with `Nm` a
   random 32-byte nonce (a `mac_check` message, step `commit`).
2. The workspace answers with its own random 32-byte nonce `Nw` (a `mac.check` request).
3. Companion reveals `Nm` (a `mac_check`, step `reveal`); the workspace checks it against the commit.
4. Both compute the transcript `T` = SHA-256(`"orch-mac-check-v1"` ‖ round id ‖ workspace sign key ‖ Mac sign key ‖
   `Nm` ‖ `Nw`). **Code A** = the first 8 bytes of SHA-256(`"A"` ‖ `T`) read as a big-endian number, mod 10^6, written
   with six digits and leading zeros. **Code B** the same with `"B"`.
5. The Personal page shows code A. The person types it on the Mac. Companion compares it with its own A. Not equal:
   "The code does not match. Nothing was changed", and the round is spent.
6. Equal: the Mac accepts the workspace's sign key and shows code B. The person types B on the Personal page; the
   workspace accepts the Mac's sign key only when B matches its own B for that round, within 10 minutes. A wrong B ends the
   round on the workspace side too, and both sides list the failed round.

The relay gets one guess per round (1 in a million) on each side. So that it cannot collect rounds and pick the one that
fits, the workspace keeps **one** round open, whatever Mac it is for (a new commit ends the one before), counts the 10
minutes from the commit it received (a later reveal shows no code), and answers at most 5 commits an hour; a commit over
that gets no nonce and leaves the open round as it is. A Mac that shows "does not match" never shows a code B,
so there is nothing to type into the workspace by mistake, and two Macs cannot be mixed up (each round has its id). A
changed sign key on either side stops all requests between the two until the person checks again. The result is kept by
fingerprint: on the Mac per workspace, on the workspace per Mac. Vectors (`mac-check-v1.json`): four rounds, with a
leading zero in A, in B and in neither, and one with another Mac key; each gives the commit, `T`, code A and code B.

### 1.3 What sealing protects, said plainly

- **The Mac never acts for a key the person did not check.** A relay admin cannot make a Mac do anything, even with full
  control of the relay.
- **A relay admin cannot read** requests, results or files: not on the wire, not in the relay's database, not in its backups.
- **What the relay still sees:** which workspace uses which Mac, the action name, the times, the sizes and the result
  status. The action name stays visible because the relay's limits count it.
- **Where it ends:** the workspace belongs to the person. Code B is typed into the workspace's Personal page. When the
  dashboard signs in through the relay, a relay admin who signs in as that person could type a B of his own making.
  That admin could then also read the ticket files on that dashboard, so the sealing cannot protect more than the
  dashboard's sign-in does. With a dashboard that has its own password, or with B typed in the workspace's terminal,
  this gap is closed. The Personal page says so in one line when the dashboard signs in through the relay.

## 2. `mac` messages

Design: ORCH-4449 (`companion-mac-design-note`, §3 and §4). The routes, auth, reach rules and limits are in relay-api.md
"A person's Mac"; the signatures in msgsig.md "Version 2"; the sealing and the key check in §1. This section
is the **message**: what is sent, by whom, what each side checks. Where a rule here and the relay's code differ, the
code is the contract (it is tested in `relay/tests/mac.rs`).

### 2.1 Not a chat item

`mac` is a message class of its own next to `message | request | command | state`. It goes from **one workspace to one
Mac** (`to: "ph_…"` of a `computer` device) or back. It has no `chat`, no `seq`, no `summary`, no fan-out, no subscriber
event and no phone push, and it is never in the feed (`/v1/feed`). The relay stores it in its own table (`mac_msgs`),
never with the chat rows, and deletes the row when it is done and after 24 h at the latest.

Commands run on a computer in a customer's network are their own message types, `reach` and `reach_result`
(`reach.md`). Nothing in this file changes for them.

| Type | From, to | Signed with | What |
|---|---|---|---|
| `mac` | workspace → Mac | the workspace's Ed25519 key (`sig_v` 1, purpose `msg`) | a request: one action |
| `mac_result` | Mac → workspace | the Mac's P-256 sign key (`sig_v` 2, purpose `msg`) | the answer to one request |
| `mac_check` | Mac → workspace | as `mac_result` | one step of the key check (§2.6) |
| (not a message) | relay → workspace | not signed | the relay's `not_delivered` hint (§2.4) |

- **Senders.** Only workspaces send requests, only `computer` devices send results and checks. Each goes on its own
  routes with its own auth (relay-api.md), so a phone, a browser or the wrong kind of device is `401` there; a
  signed `from` that is not the caller is `403 wrong_sender`. A `computer` device never receives a `person` item, never answers questions, never decides commands (message-standard.md §12).
- **What came from the Mac stays on the workspace.** Results, files and text from a Mac are marked "from This Mac" on
  the ticket. orch never sends them through the relay again: not in a ticket snapshot or a proof file for the phone,
  not in a chat, a feed item, a subscriber event, nor a message to another workspace. The phone and the chats show "Screenshot
  from your Mac, kept on the workspace" with a link to the dashboard. Without this rule the sealing would cover one
  hop only. A helper that quotes such text in a chat message is the same case as a helper that quotes a mail: the
  secret scan runs, and the helper rule says not to (data from the Mac is never sent on without the person asking).
  The workspace side builds this (ORCH-4452); the relay cannot see it.
  The same hold covers the other ways out of the workspace: `orch publish` refuses such a file alone, in a shared
  folder or in an app, and the sync add-on never pushes it to the sync remote (it stays on this computer).
  A command that copies the **words** of a file into a ticket, a card or Chat checks the file first, because the
  words then leave as part of the ticket. Every place where orch reads a file and something of it can leave:

  | What reads the file | Where it goes | Held by |
  |---|---|---|
  | `relay send --file`, group files, voice, any other blob | relay | `relay.scan_blob` |
  | proof files, named files, card pictures and pages, Inbox pictures with their small preview, place and camera | phone | `phone_view._scan_verdict`, `phone_inbox._item` |
  | result documents (`.json` evidence) | phone | `phone_view.result_candidates` |
  | `orch ask` with a `.md`, `.txt` or `.json` file (`--file`, `--before`, `--after`, `--option`) | card: phone, sync | `cli_review._read_small` |
  | `orch check record --output` | ticket: phone, sync | `tickets._output_tail` (the whole file) |
  | `ticket new` and `ticket edit --texts-stdin`, `ticket found`, `orch inbox drop --text-stdin` | ticket, Inbox: phone, sync | the piped bytes, in `cli.py` and `cli_inbox.py` |
  | `orch inbox forward --context-file` and `--context-stdin` (ORCH-6211) | other workspaces | the read bytes, in `cli_inbox.py`; `--file` and every part by `scan_blob` |
  | `orch chat points` | Chat card: phone | the file, in `cli_chat.py` |
  | `orch factory idea`, `draft`, `propose`, `autopilot`, `change`, `stop` (file or stdin) | cards; another workspace | `orch_factory.cli` |
  | `orch automation fix propose --diff` | card: phone | `fixcheck.propose` |
  | problem reports, with added files | relay admin | `relay_problems.scan` |
  | `orch publish`: file, folder, app and its `app.toml`, `env set` (file or stdin) | publish | `publish.py` |
  | `orch services share` | other computers on the private network | `share_server` (404) |
  | sync: ticket files; the choice "keep mine" | sync remote | `step.stage`, `pause.resolve` |

  Not held, on purpose: what a helper types or quotes itself; `orch run send --file` and job
  tables (they stay in the workspace); a note or a mail draft in the
  person's own account; a file the helper's own agent tool reads, or a reviewing model reads for the ticket; and what
  goes sealed back to the person's own Mac. orch pushes no project files to git; a helper that does so with git
  itself follows the helper rule. An empty file is never held.
  The hold is by the exact bytes (SHA-256): a changed copy (another picture format, a crop, a zip, text copied into
  a new file) is not held, only secret-scanned; the helper rule covers it. If the list of held files
  (`.orch/local/mac-held.json`) is there but cannot be read, orch sends no file at all until it can (fail closed).

### 2.2 Ids and what the relay reads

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
- `sealed` is one of two shapes (§1.1): `inline` = the base64url of the sealed bytes (`OMS1` ‖ …), for a
  plaintext up to 64 KB; or a file already uploaded by the sender (`POST /v1/mac/blobs`, answer `{blob_id, size,
  sha256}`; `size` and `sha256` are of the **sealed** bytes), for a plaintext up to 25 MB. The outer signature covers
  `sealed`, so nothing can be swapped without breaking it. The relay checks only the size and the `OMS1` start.
- `action` is one of the names in §2.3. Anything else is `422 bad_field`.

What the Mac opens (the **sealed plaintext** of a request, strict JSON, then the file bytes if any):
`{"v": 1, "ticket": {"id": "t_…", "title": "…"}, "run": "r_…", "args": {…}}`. The id, sender, addressee and action
are bound by the sealing (`info`, crypto.md) and by the outer signature, so they are not repeated inside. `ticket` and
`run` are filled in by orch from the helper's own run, never from the helper's arguments (ORCH-4452). A request the
person makes in the workspace's terminal has `run: ""`; `mac.check` and `mac.cancel` have `ticket: {"id": "", "title": ""}`.

### 2.3 Actions and permissions

One permission per action, as message-standard.md §5.1. **The relay** checks reach (relay-api.md: owner, admin switch, This Mac on, ticked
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
| `mac.check` | always | `{round: "kr_…", nw: "<32 bytes, base64url>"}`: the workspace's nonce of the key check (§2.6) | none |
| `mac.session` | Off (Mouse and keyboard; Off or Ask only) | `{minutes: 1-15, apps: [bundle id] 1-5, sites: [host] 0-5, why ≤ 200}`; a browser needs sites | `{sid, ends_ms, apps, sites}` (sid starts with `ms_`) |
| `mac.control` | inside the running session of this workspace and ticket | `{sid, steps: [step] 1-20, read_after?}` (steps: design note ORCH-4660 §3) | `{done, stopped?, failed?: {step, why}, screen?}` |
| `mac.screen_read` | inside the session | `{sid, depth?: 1-30}` | `{app, window, address?, items: [{el, role, title?, value?, x, y, w, h}]}`, at most 1500 items, 64 KB |
| `mac.session_end` | always | `{sid}` | `{ended: true}` |

`mac.cancel`, `mac.check` and `mac.session_end` are **not counted** in the relay's request limits (they have their own limit of 20 a minute per pair). `mac.control` and `mac.screen_read` count in their own bucket per pair (`ctl_per_minute`, `ctl_per_day`), not in the day count of the other actions. `mac.check` needs reach rules 1 to 3 but not the
tick (the key check comes before it); every other action needs all four. The relay checks that the action is on this
list and counts, it never reads args or results. The wave 1 rules for what each action may touch (folders by `f_…` id and
never a typed path, no aliases, the block list, plain documents only for `open_file`, the ask card with no default
button and a 1 s delay, `tell` in a labelled frame, "always for this ticket" as a 7-day grant bound to the workspace's sign key, the
ticket, the action and the exact folder or host; a run that read something from the Mac asks again) are in the design
note §3.2 and are built by ORCH-4451 and ORCH-4452.

**Wave 2: the watched session (ORCH-4580, design note ORCH-4660).** Mouse and keyboard act only inside a session the
person allowed on the Mac's own card (no "Always") or started in Companion's menu: at most 15 minutes, 1 to 5 apps by
bundle id (a fixed never-list: terminals, code editors, System Settings, password managers, Companion, the system's
sign-in windows), sites for a browser. It ends on Stop, on any key, click or scroll of the person or a mouse move of 4
points, on lock, sleep or screen saver, on a never-listed app in front, when Companion cannot watch the input, after 60 s
of secure input, or when the minutes are over; only the person may Resume within 30 s. No key goes into an open menu or
after a right-click (`menu_open`), and an Open or Save window takes nothing but escape (`file_window`): there `/` reaches
every folder, so the person picks the file. A request for a session that is
not running is refused `no_session`, one for a session that ended `stopped_<why>`.

**Shortcuts are not offered (ORCH-4667).** There is no action that runs an Apple Shortcut, inside or outside a session.
macOS has no command to stop a running one, so "ends at once" would not hold, and it tells an app only a Shortcut's
name, id and number of actions, not what they do: Companion could not see that it changed or that it holds a Run Shell
Script. Reading the contents would need Full Disk Access. Ways around it are refused too: `open_url` takes https only
(no `shortcuts://`), `open_file` refuses shortcut files, a click on a menu is refused, and the Shortcuts app, Automator
and Script Editor are on the never-list. Open: keys pressed while a context menu is open are not checked for the menu
(ORCH-5004).

Both explicit screen reads and `read_after` collect accessibility text on a worker, leaving Stop and the input
watcher responsive. Every attribute or single-child fetch checks cancellation and a 1.5-second deadline; at most
1500 nodes are visited. A read that hits a limit returns what it has, with `cut` = `slow` or `long`. A stopped or changed session, app or window discards the result. In a browser, focus must
be inside the active page's web area, whose full address must match the active tab before and after collection.
An element whose role does not answer is left out, and a value whose label or subrole call failed is `[hidden]`.
Browser controls, other tabs and embedded web areas are excluded; if the page cannot be identified, no text is
returned. Only the separate cleaned address (without user info, query or fragment) is included as page metadata.

### 2.4 Life of a request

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

### 2.5 The result

The signed bytes of a **result** (exactly these fields; the last three optional):

```json
{"v": 1, "id": "ma_…", "from": "ph_…", "to": "ws_…", "type": "mac_result", "reply_to": "mq_…",
 "status": "done" | "refused" | "failed" | "expired" | "cancelled", "created_ms": 1766236800000,
 "decided": "rule" | "once" | "always" | "off", "reason": "<a-z and _, 1 to 40>", "sealed": {…}}
```

- `status`: `done` (it ran), `refused` (the rule or the person said no), `failed` (it was allowed and went wrong),
  `expired` (an ask card ran out), `cancelled` (a `mac.cancel` came first). `decided` says how it was allowed or refused
  (`off` = the rule is Off). `reason` is a short word the workspace may show ("busy", "locked"). ORCH-4851:
  `upload_failed` (with `failed`: it ran, but its file did not reach the relay after several tries),
  `front_never_listed` (`mac.session` not started: an app of the never-list is in front) and `no_listener` (Companion
  could not watch the input).
- `sealed` (same two shapes as §2.2, sealed to the workspace's current seal key) only with `done` or `failed`
  (a result file goes as a blob). For `refused`, `expired` and `cancelled` it is left out, else `422 bad_field`.
- **One answer per request.** The relay accepts a result only for an open request **from that workspace to that Mac**
  that was not answered yet (`409 no_request` otherwise), from a Mac that passes all four reach rules.
- **The workspace acts on a result only when** the signature verifies with the Mac's sign key it checked (§2.6), `from`
  is that Mac, and `reply_to` is a request it sent to that Mac that is still open. An unsigned `not_delivered`
  never counts as a result.

### 2.6 The key check on the wire

The two 6-digit codes are in §1.2. They travel as follows; the Mac sends `mac_check` and the workspace sends a
request with the action `mac.check`, so the relay carries both without knowing more than who and when.

```json
{"v": 1, "id": "mk_…", "from": "ph_…", "to": "ws_…", "type": "mac_check", "round": "kr_…",
 "step": "commit" | "reveal", "value": "<32 bytes, base64url>", "created_ms": 1766236800000}
```

| Step | Message | `value` |
|---|---|---|
| 1 | Mac → workspace `mac_check`, `commit` | the commit: SHA-256 of the transcript prefix (§1.2) |
| 2 | workspace → Mac request `mac.check` | in the sealed args: `round` and the workspace's nonce `nw` |
| 3 | Mac → workspace `mac_check`, `reveal` | the Mac's nonce `Nm` |

`mac_check` is not sealed: a commit and a nonce reveal nothing the relay could use (one guess per round, 1 in a
million). It is signed like a result, never acted on unsigned. It needs reach rules 1 to 3 (not the tick) and goes
in the workspace's result list (`kind: "check"`). The relay does not bind a check to a request: the workspace
matches `round`.

### 2.7 What the relay and the standard still leave open

- The relay does not read args, results or files, so it cannot enforce the action rules of §2.3 (folders, hosts, sizes
  of text, how often). The Mac and the workspace do, and the Mac again counts its own limits (a Mac can only lower them).
- The workspace-side durable records (open requests, seen result ids, the check state per Mac) follow message-standard.md §6.4. They have no
  `ms_*` model function yet; `relay/tests/mac.rs` is the executable model of the relay's part.
