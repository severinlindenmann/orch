# Relay partners: relay keys and the relay card (v1)

Two companies' relays talk to each other only after both admins connected them (relay-to-relay concept, ORCH-3382,
accepted by the owner on 7 Dec 2026; build plan ORCH-3383 to ORCH-3386). This contract grows with each ticket:

| Part | Ticket | Section |
|---|---|---|
| Relay keys, the relay card, the code | ORCH-3383 | 1-4 (this version) |
| Invite, hello, accept, codes match, pause, remove, block | ORCH-3384 | 5-8 |
| Calls between partners (RFC 9421), sealed items, texts | ORCH-3385 | 9 |
| Links between workspaces | ORCH-3386 | 10 |

Vectors: `vectors/relay-partners-v1.json` (section 9: its `fed` part), written by `scripts/gen_relay_partners_vectors.py` (expected results by
hand, not by any implementation). Replayed by the relay (`relay/tests/partners_vectors.rs`) and by
`contracts/validate.py relay-partners`.

Signing between relays was asked for by the owner (ORCH-3382); it is a relay server matter only. Workspace keys stay
what `msgsig.md` says.

## 1. Relay keys

Each relay has two key pairs, made **once**:

| Key | Type | Purpose |
|---|---|---|
| Signing key | Ed25519 | signs the card and, in later parts, every statement and call of this relay |
| Box key | X25519 | partners seal items to it (ORCH-3385) |

- Made when the relay first starts, in one transaction with the relay id (`rl_` + 10 of `a-z0-9`, random once,
  never derived from the address, so a move keeps it).
- The private halves are sealed with the relay's master key (`crypto.md` section 2, AAD `relay_keys|<key id>`) in
  the relay database (`relay_keys`). Backup = the database **and** the master key.
- A relay that had keys never makes new ones by itself. When they are missing, or the master key cannot open them,
  the keys are **lost**: the card is not served (`503 no_card`) and the admin page says so. Only the admin makes
  new keys: `orch-relay admin keys new --confirm-lost` (admin API `POST /admin/api/relay-keys/new`
  `{"confirm": "lost"}`, refused with `409` while the keys are fine). New keys keep the relay id and raise `seq`;
  every partner must connect again and compare the new code (ORCH-3384). Planned rotation is not in v1.

**Signing key rule** (as `msgsig.md` registration): 32 bytes, canonical `y < p`, not a small-order point, on the
curve, no torsion part.
**Box key rule:** 32 bytes, high bit clear, `u < p` (one spelling), and not a low-order point: a key for which an
X25519 multiplication with a clamped scalar gives all zero is refused (that covers `0`, `1`, `p - 1` and the two
order-8 points; vectors `box_keys`).

## 2. The code (fingerprint)

The relay's code is the `msgsig.md` fingerprint of its signing key: the first 160 bits of
SHA-256(`"ed25519"` ‖ key), Crockford base32, **8 groups of 4** (`7Q2K M9XD 4HBT RW8C 0PJE 3VNA KS6F YZ1G`). The box
key is bound to it by the card signature, so one code covers both. Key id (an index only) = the first 16 hex
characters of the same hash. Comparing a code ignores spaces, dashes and case.

Trust comes **only** from the two admins reading their codes to each other on a call. DNS and TLS are never the
trust decision; the card is a convenience that must match the code.

The admin page shows the code as "Your relay's code" (Signatures page); `orch-relay admin keys show` prints it.

## 3. The relay card

`GET /.well-known/orch-relay` on the public port, no sign-in, `Cache-Control: public, max-age=300`.

```
{"card": "<base64url of the signed bytes>", "sig": "<base64url of 64 bytes>"}
```

Signed bytes (compact JSON, read with the strict reading of `msgsig.md`: no duplicate keys, whole numbers only):

```
{"v":1,"type":"relay-card","relay_id":"rl_…","name":"…","origin":"https://…","sign_key":"<43>","box_key":"<43>","created_ms":…,"seq":…}
```

Signature: Ed25519 by `sign_key` over `"orch-sig-v1" 0x00 "relay-card" 0x00 <signed bytes>`. Relay purposes are
their own list (`relay-card`, `relay-hello`, `relay-accept`, `relay-call`, `relay-answer`, `relay-link`,
`relay-withdraw`, `relay-state`; the last added with ORCH-3384) and never overlap the workspace purposes of `msgsig.md`, so a relay signature can never pass as a
workspace message and back.

| Field | Rule |
|---|---|
| `v` | `1` |
| `type` | `"relay-card"` |
| `relay_id` | `rl_` + 10 of `a-z0-9` |
| `name` | 1-80 characters in NFC, no spaces at either end, and no hidden or reordering characters (ORCH-3668; letters that only look alike are not covered: the admins compare the code): no character of general category `Cc`, `Cf` (bidi, zero-width, soft hyphen, tags), `Co`, `Cs`, `Zl`, `Zp`, no space but U+0020, and none of these invisible code points: U+034F, U+115F-1160, U+17B4-17B5, U+180B-180F, U+2065, U+2800, U+3164, U+FE00-FE0F, U+FFA0, U+FFF0-FFF8, U+1D173-1D17A, U+E0000-E0FFF (fixed numbers, also where a Unicode version has not given them out, so readers on other versions agree) (vectors `card_name_*`); the admin's name for the relay, else the host of its address |
| `origin` | `ORCH_RELAY_PUBLIC_ORIGIN` in its one spelling (below), `https` only |
| `sign_key`, `box_key` | base64url without padding, 32 bytes, the key rules of section 1 |
| `created_ms` | when the keys were made, 0 … 2^53 - 1 |
| `seq` | 1 … 2^53 - 1; rises when the name or the address changes, or after new keys |

The same keys, name, address and `seq` always give the same bytes and the same signature, so partners pin the
exact card bytes. A later card with the same keys and a higher `seq` is accepted; a card with other keys never.

**The relay's name.** The admin sets it with `PUT /admin/api/relay-card` `{"name": "Acme AG"}` (`null` = the host of the
address again; `422 invalid` for a name the rules above refuse) or `orch-relay admin name set <name>` / `name clear`. The
new card is served at once. A connected partner reads the card at our address again once a day and takes it when relay id,
address and both keys are the pinned ones and `seq` is higher; until then it shows the old name.

**One spelling of an origin:** lowercase, no path, query or user info, no trailing `/` or `.`, no default port
(`:443` for https), port without leading zeros; IP v6 literals are refused (vectors `origins`).

## 4. Reading a card

A reader checks, in this order, and refuses with the first code that applies:

| Step | Refusal |
|---|---|
| body at most 8192 bytes | `too_big` |
| body is strict JSON | `bad_json` |
| exactly `card` and `sig`, both strict base64url (no padding, one spelling) | `bad_field` |
| signed bytes at most 4096 bytes | `too_big` |
| `sig` is 64 bytes | `bad_field` |
| signed bytes are strict JSON (a whole number beyond 2^53 - 1 is a reading error) | `bad_json` |
| exactly the nine fields, each by its rule | `bad_field` |
| `sign_key` passes the signing key rule | `bad_key` |
| `box_key` passes the box key rule | `bad_box_key` |
| the signature verifies (strict) | `bad_signature` |
| `origin` equals the address it was fetched from (after the one spelling) | `wrong_origin` |
| the code equals the code the other admin gave | `wrong_fingerprint` |
| `relay_id` equals the one the invite named | `wrong_relay` |

Nothing in the card is used before the signature verified. The last three are checked only when the reader has
something to compare with (ORCH-3384: the invite text names the address, the relay id and the code).

## 5. Invite (ORCH-3384)

Admin A makes an invite on Partners > Add partner (`POST /admin/api/partners/invites` `{"label"?}`, label = a name
for the invite only A sees, 1-80 characters). Relay A makes an invite id (`pi_` + 10 of `a-z0-9`) and a secret
(32 random bytes, base64url), stores only SHA-256 of the secret, and shows the **invite text** once:

```
orch-partner:1:<origin A>:<relay_id A>:<code A without spaces>:<invite id>:<secret>
```

Reading it: spaces and line breaks are dropped; the text is split from the right into five parts after the prefix
(the origin may hold a `:port`). The origin must already be in its one spelling (section 3), the code is 32 of
`0-9A-Z`, the secret decodes to 32 bytes. Anything else is not an invite text (vectors `invites`).

An invite works **once**, for **24 hours**, and dies after **5 failed tries**. The admin can take it back
(`DELETE /admin/api/partners/invites/<id>`).

## 6. Hello, accept and state notes (ORCH-3384)

Every statement is signed bytes (compact JSON, read strictly: exactly its fields, `v` = 1, `type` = its purpose,
`created_ms` a whole number 0 … 2^53 - 1, every other field a string), signed by the sender's relay signing key
over `"orch-sig-v1" 0x00 <purpose> 0x00 <bytes>`. The reader checks the fields first, then the signature; refusals
`bad_json`, `bad_field`, `bad_signature` (vectors `statements`). Field order does not matter to the reader; the
signature covers the bytes as sent. Card hashes and the connection id are base64url of SHA-256.

| Statement | Purpose / `type` | Fields | Sent by |
|---|---|---|---|
| hello | `relay-hello` | `v, type, invite_id, a_relay_id, a_sign_key, b_card_sha256, created_ms, nonce` (16 random bytes) | B, once |
| accept | `relay-accept` | `v, type, conn_id, invite_id, from_relay, to_relay, a_card_sha256, b_card_sha256, created_ms` | each side when its admin confirms |
| state note | `relay-state` | `v, type, conn_id, from_relay, to_relay, state` (`paused`, `resumed`, `removed`), `created_ms` | either side |

`a` is always the relay that made the invite, `b` the one that answered it. **conn_id** = SHA-256 of the hello
bytes: new on every connect, so nothing of an earlier connection applies to a new one.

### 6.1 Connect

1. B pastes the invite (`POST /admin/api/partners/accept` `{"invite": "<text>"}`). Relay B fetches A's card from
   the invite's origin (public https only, looked up on every call, no redirects, no proxy, 10 s), and checks it
   with section 4 against the invite's origin, code and relay id. Mismatch: `422 card_mismatch` ("This invite does
   not match the relay at that address"); A is never called. A partner that is not removed with the same code:
   `409`. A partner with the invite's relay id under another code: `409` once B's admin confirmed it; while it
   is still waiting for B's admin it is removed (`removed_by_you`, a log line names both addresses) and replaced
   by this one, because pasting an invite is the admin's own choice of whom to connect and a hello is not; if
   A then refuses the hello, the replaced row comes back as it was. So a relay that claimed another relay's id
   first cannot keep the real one out (ORCH-3769).
2. B stores A as `waiting` and posts `POST /fed/v1/hello` to A:
   `{"invite_id", "secret", "card", "card_sig", "hello", "sig"}` (`card`, `card_sig` = B's served card).
3. A checks, in order: the invite exists and is open (else `401 invite_gone`, no try counted); the secret matches
   in constant time (`401 bad_code`); B's card (section 4, `422 bad_card`); B is not A itself; B's signing key is
   not blocked (`403 blocked`, with the date); the hello verifies with the key in B's card (`401 bad_hello`) and
   names this invite, A's relay id, A's signing key and the hash of B's card; `created_ms` within 5 minutes of A's
   clock (`401 clock`); no partner that is not removed has B's signing key (`409 already_partner`). Then A
   fetches B's card from the **origin in B's card** (same rules as step 1) and requires the same signing key and
   relay id there (`422 bad_card`), so nobody can show another relay's address under their own key. Then no
   partner that is not removed may have B's relay id under another key (`409 relay_id_taken`; a line on that
   partner's log names B's checked address). The name and the relay id are only what B says: the relay id is a random label, not bound to the key
   (it stays when keys are made new), so the codes the admins compare are what tell relays apart (ORCH-3769).
   A hello never replaces a partner. Every refusal after the first check counts as a try. In **one
   transaction** A checks the invite is still open, marks it used and stores B as `waiting`. If the hello fails,
   B drops its waiting row. The very same hello again (same invite, same bytes) after it was stored answers `200`
   again and changes nothing, so a lost answer can be retried.
4. Both admins see "Compare the code": their code next to ours. They read them to each other on a call.
5. Each admin presses **The codes match** (`POST /admin/api/partners/<id>/confirm`). Their relay marks its own
   yes and posts the accept to `/fed/v1/accept` on the other relay. The receiver checks the partner it names, the
   block list, that the stored card still reads, and the signature with the **pinned** key; every one of these
   refusals is the same `401 unknown_key`, so a stranger cannot learn who our partners are or whom we blocked.
   Then that it is addressed to it and to this connection (`401 wrong_connection`), its time (`clock`), and that it names the same
   invite and both card hashes. A partner is **`active` only when both admins confirmed**; the order does not
   matter. Pressing again resends the accept and changes nothing else.
6. A partner still `waiting` after 24 hours is dropped (`removed`, why `expired`).

Answers to hello and accept are not trusted on their own: only the other side's signed statement moves a
partner. A proxy that fakes a `200` cannot make anyone connected.

### 6.2 Pause, resume, remove, block

| Action (admin API `POST /admin/api/partners/<id>/<action>`) | Our side, at once | Note to the partner |
|---|---|---|
| `pause` (only `active`) | `paused_us` on | `paused` → their `paused_them` on |
| `resume` | `paused_us` off; their pause stays theirs | `resumed` → their `paused_them` off |
| `remove` | `removed` (`removed_by_you`) | `removed` → `removed` (`removed_by_them`, or `not_accepted` while waiting) |
| `block` | the signing key goes on the block list; `removed` (`blocked`) | `removed` |

The change on our side is made first and stays, whether the note arrives or not (`told: false`, the failure in
`last_fail` and the log). Remove, Block and Pause also work when this relay's own keys are lost (then nothing can
be told); The codes match needs them. Block ends **every** partner row with that signing key. The times of our
notes only rise (`max(now, last + 1)`), so two clicks in one millisecond still arrive in order. Of the other
relay's answer only a short code (`a-z` and `_`, at most 40) is kept, never its free text. A state note is checked like an accept and must be **newer** than the last note from that
partner (`409 stale` otherwise), so a replayed or reordered note changes nothing.

A note or accept that did not arrive is **sent again** about every 10 minutes, for 7 days after the click
(ORCH-3728, ORCH-5026), each time with a new time and signature: after no connection, no answer, `408`, `429`, any
`5xx`, `401 clock`, or `409 wrong_state` (a pause that came before our accept). The accept goes first. Only the
newest of pause and resume is sent again. Any other answer is final. The receiver needs nothing new for this.

The block list keeps the key's hash for good: Remove, a new invite, either side inviting the other, or accepting
their invite never lift it. A relay with a blocked key can connect again only with **new keys** (a new code),
compared again on a call.

### 6.3 When the routes answer

With no open invite and no partner that is not removed, every `/fed/v1/*` route answers exactly like a route that
does not exist (`404`), whatever the method or body size. Open routes take at most 600 calls a minute in all
(`429` beyond), bodies of at most 16 KB, and error bodies `{"error": <code>, "message"}`. The cap is counted first,
in memory: a call over it touches no database and is answered from the last look (`429` when the routes were open
then, `404` when closed; the first calls of the next minute look again). Calls to closed routes count against
the cap too. Calls under the cap look at the database; they drop old log lines at most once a minute, and expire
waiting partners on every call. Refusals of strangers (an unknown invite id, an unknown partner) leave no log line.

## 7. What the admin sees

`GET /admin/api/partners`: `items` (partners not removed, plus removed ones for 7 days and blocked ones; one line
per relay, the newest), open
`invites`, `blocked` keys, `our_code`. Each partner: `id`, `name`, `origin`, `relay_id` (from their card;
untrusted text, always shown next to their code), `label`, `their_code`, `our_code`, `state`
(`waiting`/`active`/`removed`), `shown`, `ours_ok`, `theirs_ok`, `paused_us`, `paused_them`, times, `end_why`,
`last_fail`.

| `shown` | Words on the page |
|---|---|
| `needs_you` | Compare the code |
| `waiting_them` | Waiting for them |
| `connected` | Connected |
| `paused_us` | Paused by you |
| `paused_them` | Paused by them |
| `removed` | Removed (by you / by them / not accepted / ran out) |
| `blocked` | Blocked |

`GET /admin/api/partners/<id>` adds the last 20 log lines; `orch-relay admin partners …` calls the same API.

## 8. Storage and the log

Tables (additive): `partners` (their card sealed with the master key, AAD `partners|<id>`, read again with
section 4 on every load), `partner_invites` (hash only), `blocked_keys` (never deleted), `fed_log`. The log
holds time, partner, direction (`admin`, `in`, `out`, `local`), what, result and why; never a secret, never
content; lines older than 90 days are dropped, and past 100 000 lines from outside (`in`) the oldest of those go first. A refusal before the
signature is checked (unreadable stored card, blocked key, bad signature) can come from anyone who knows a partner's
public relay id, so it writes at most one line a minute per partner; the next such line says how many were left out.
A partner row's signing key is unique among partners that are not removed. `GET /admin/api/partners/log.csv`
exports it; a cell starting with `= + - @`, tab or CR gets a leading `'`.

## 9. Texts between partners: `/fed/v1/deliver` (ORCH-3385)

A text goes from a workspace of ours to a workspace of the partner in one **item**. The call that carries it is
**signed** by our relay (HTTP Message Signatures, RFC 9421, one fixed profile), the item is **sealed** to the
partner's box key (HPKE, RFC 9180), and the answer is signed by the partner and bound to the call. TLS is never
the trust: a proxy that ends TLS can neither read an item nor fake a call or an answer. Not in this part: files,
questions, tasks, pull mode, receipts; which workspaces may talk (links), the workspace signature inside the
item and how a text reaches its workspace are section 10. Items arrive in **no particular order**
(batches, retries); `reply_to` names the item answered.

### 9.1 The signed call

`POST /fed/v1/deliver` on the partner's public origin, behind the gate of 6.3 (closed routes answer `404`):

```
Content-Type: application/json
Content-Digest: sha-256=:<base64 of SHA-256(body)>:
Signature-Input: fed=("@method" "@authority" "@path" "@query" "content-digest");created=<unix seconds>;nonce="<base64url, 16 bytes>";keyid="<key id>";alg="ed25519";tag="orch-relay-call"
Signature: fed=:<base64 of 64 bytes>:
```

- One label `fed`, these five components in this order, the parameters in this order, nothing else. `created`
  is a whole number without leading zeros; `keyid` is the key id of the sender's signing key (section 2, 16
  lowercase hex); `Signature` holds exactly one 64-byte value in standard base64 (one spelling). Each of the three
  headers appears once.
- The signature base (RFC 9421 2.5), lines joined by `\n`, no line break at the end:

  ```
  "@method": POST
  "@authority": <the receiver's origin without the scheme>
  "@path": /fed/v1/deliver
  "@query": ?
  "content-digest": sha-256=:…:
  "@signature-params": ("@method" "@authority" "@path" "@query" "content-digest");created=…;nonce="…";keyid="…";alg="ed25519";tag="orch-relay-call"
  ```

  The receiver uses **its own** origin for `@authority` (never the Host header), so a call signed for one relay
  never passes at another. Ed25519 signs the base bytes directly. The tag is the purpose (`relay-call`,
  `relay-answer`); a base starts with `"@`, so it can never pass as a framed statement of section 6.
- The receiver checks in this order and answers the first refusal:

| Step | Refusal |
|---|---|
| a query on the path | `400 bad_field` |
| `Content-Type` is exactly `application/json` | `415 bad_type` |
| `Content-Digest` is there | `400 bad_digest` |
| the two signature headers follow the profile | `401 bad_signature` |
| a partner that is not removed has a signing key with that key id, the key is not blocked, its stored card reads, and the signature verifies with that **pinned** key (every partner with the key id is tried; the signature covers the `Content-Digest` header, so the body is not read yet) | `401 unknown_key` (one answer for all, as accept) |
| `created` within 5 minutes of the receiver's clock | `401 clock` |
| at most 120 calls a minute of this partner (before anything is written) | `429 busy` |
| body at most 1 MiB (counted while reading) and it matches `Content-Digest` | `413 too_big`, `400 bad_digest` |
| the nonce was not seen from this key in the last 15 minutes; it is stored in the database, so a restart opens no replay | `401 replay` |
| at most 2 calls of this partner at once | `429 busy` |
| the partner is `active` and neither side paused, read again in the same database step as the store | `403 not_active`, `403 paused` |
| body: strict JSON, exactly `{"v":1,"from_relay","to_relay","items"}`; 1-50 items, each exactly `{"id","enc","ct"}` (`fx_` + 20 of `a-z0-9`, 32 bytes, at most 64 KiB + 16, base64url) | `422 bad_json`, `422 bad_field`, `422 too_many` |
| `from_relay` is the partner's relay id, `to_relay` ours | `422 wrong_relay` |

All items of one call are taken in **one database transaction**.

### 9.2 Signed answers

Every answer after the nonce step is signed by the receiver and carries `Content-Digest` (also for an empty body):

```
Signature-Input: fed=("@status" "content-digest" "signature";req;key="fed");created=…;nonce="…";keyid="…";alg="ed25519";tag="orch-relay-answer"
```

Base: `"@status": <code>`, `"content-digest": …`, `"signature";req;key="fed": <the call's Signature value :…:>`,
then `"@signature-params"`. So an answer belongs to exactly one call. The sender checks the digest, the profile,
that `keyid` is the partner's pinned key, the signature, and its time (5 minutes). Refusals before the nonce step
are not signed (a stranger gets no signature from us). An answer that is not signed or does not check counts as
**no answer**: the items stay and are sent again.

### 9.3 The sealed item

- HPKE base mode, DHKEM(X25519, HKDF-SHA256) `0x0020`, HKDF-SHA256 `0x0001`, AES-256-GCM `0x0002`, one message
  per seal, to the box key of the partner's pinned card. An all-zero X25519 result is refused (RFC 9180 7.1.4).
- `info` = `orch-fed-v1 item` 0x00 from_relay 0x00 to_relay 0x00 `<box key id of the receiver>`;
  `aad` = `orch-fed-v1` 0x00 from_relay 0x00 to_relay 0x00 `<item id>`. An item cannot be moved to another
  partner, another id or another box key.
- The opened item is compact JSON read strictly (no duplicate keys), at most 64 KiB, exactly:
  `{"v":1,"type":"text","id","from":"ws_…@rl_…","to":"ws_…@rl_…","created_ms","reply_to":null|"fx_…","envelope":{…}}`.
  `envelope` is the sending workspace's own signed message (`msgsig.md`), kept unchanged and checked by 10.4.
  `reply_to` is always `null` today: the message inside names what it answers.
- Who sent an item is known per call (the relay signature); the workspace signature inside is what proves it
  later. Neither relay admin is kept out: each reads its own side (owner's choice C2).

### 9.4 The answer of a delivery

`200 {"results":[{"id","result","error"?}]}`, one per item in the order sent:

| `result` | Means | Sender |
|---|---|---|
| `accepted` | stored for good: the duplicate check (by relay id and item id) and the store are one database step | done, log `delivered` |
| `duplicate` | this id was stored before (kept 14 days); nothing changed. Another ciphertext under a seen id is logged | done |
| `busy` | the inbox is full (10 000 items or 100 MB for this partner, 500 MB for all) | send again later |
| `refused` + `error` | `bad_seal` (does not open), `bad_item`, `wrong_address` (from is not the partner's relay or to not ours), `type_not_allowed` (only `text` here), `too_old` (more than 7 days old or 5 minutes ahead) | final, log `refused` |

A stored item is an ordinary message of the receiving workspace (10.4), sealed at rest and kept like every other
message. `busy` counts what the workspaces have not read yet.

### 9.5 Push and retries

A text is sealed and stored in our outbox when it is queued (refused unless its link is live, 10.2). The pusher sends up to 50 items or 1 MiB per call, at once and then every 30 seconds for what is due,
partners side by side, at most 40 calls per partner and round.

| What came back | Then |
|---|---|
| signed `200` | each item by its result; an item missing from the results waits like `busy` |
| signed `400`, `413`, `415`, `422` | several items: sent again one by one; a single item waits like below (a refusal of the whole call is never final: it can be a version or a bug on either side) |
| anything else (no answer, not signed, `401`, `403`, `404`, `408`, `429`, `5xx`) | the items wait 1 min, 5 min, 30 min, 2 h, then every 6 h, each up to a tenth longer, at least `Retry-After` (at most 6 h) |
| still not delivered 6 days after it was queued (also while paused) | `gave_up` (shown in the partner's counts, kept 7 more days) |

Our own pause holds the outbox; texts for a partner that is removed or blocked are dropped (log `dropped`).
**Try again now**: `POST /admin/api/partners/<id>/retry` (`orch-relay admin partners retry <id>`) makes every
waiting text of that partner due now. Given-up texts stay given up: their sender was told (10.5).

### 9.6 What the admin sees and the log

`GET /admin/api/partners/<id>` adds `items`: `outbox_waiting`, `outbox_gave_up`, `inbox_items`. The partner log
(section 8) gets one line per item on each side: time, partner, direction, `text`, from, to, size, result
(`delivered`, `duplicate`, `refused`, `busy`, `gave_up`, `dropped`, `stopped`) and why; a failed call one line `deliver`.
Of the items of one call that are not delivered, the first 5 get a line each and the rest one line together, so a
partner cannot push other lines out of the log. Never the content. The CSV columns are `time,partner,direction,what,from,to,size,result,why`.

### 9.7 Storage

`fed_nonces` (key hash, nonce; 15 minutes), `fed_seen` (relay id, item id, ciphertext hash; 14 days),
`fed_inbox` (one line per received item, never its text; 90 days), `fed_outbox` (sealed wire items with tries and next time).

## 10. Links between workspaces: `/fed/v1/link` (ORCH-3386)

A **link** joins one workspace of ours and one of the partner's. It passes plain texts, per direction, only while
**both** admins have that direction on. Each relay keeps two halves: our admin's choice and the newest choice the
other relay signed. What passes is the smaller of both, and each relay decides with its own row only.

Workspaces keep their real ids across relays, so the bytes a workspace signs (`msgsig.md`) name the real sender and
receiver and travel unchanged; no message format changes for a partner.

### 10.1 The link statement

`POST /fed/v1/link` `{"link": <base64url of the bytes>, "sig"}`, signed and checked as every statement of section 6
(purpose `relay-link`, clock 5 minutes, pinned key, behind the gate of 6.3), compact JSON with exactly:

`{"v":1,"type":"relay-link","conn_id","from_relay","to_relay","link_id","ver","ws","ws_name","ws_key","peer_ws","send","recv","created_ms"}`

| Field | Rule |
|---|---|
| `link_id` | `fl_` + 20 of `a-z0-9`, made by the relay that offers the link |
| `ver` | whole number 1 … 2^53 - 1 and not above `created_ms`; every new choice has a higher one: max(now in ms, last + 1) |
| `ws`, `ws_name`, `ws_key` | the **sender's** workspace, its name (rules of a workspace name) and its registered Ed25519 public key (base64url). All three `""` = a no to an offer; then `send` and `recv` are `""` |
| `peer_ws` | the **receiver's** workspace, `""` while the sender does not know it (an offer) |
| `send`, `recv` | what the sender's admin lets its own workspace send and receive: `"text"` or `""`. Both `""` = off |

The first statement for a new `link_id` is an **offer**: `peer_ws` is `""`. The other admin answers it by picking a
workspace of theirs. The workspaces and keys of a link never change; a workspace with a new key needs a new link.

| Answer | When |
|---|---|
| `200 {"ok":true}` | taken, or the same statement again (`created_ms` is not compared) |
| `422 bad_field` | a field does not follow its rule |
| `409 wrong_state` | the partner is not connected yet |
| `409 stale` | `ver` is lower than the newest one taken, or equal with other content |
| `409 fixed` | another workspace or key than the link has, or `peer_ws` is not our workspace of this link |
| `409 unknown_link` | the first statement names a `peer_ws`, or no `ws` |
| `409 too_many` | 100 links of this partner, or 20 offers without an answer |
| `409 id_taken` | on an answered link: `ws` is the id of a workspace here, or answered for under another partner |
| `409 pair_linked` | these two workspaces already have another link that is on |

An offer never reserves a workspace id; only an answered link does. A choice the partner did not take is sent again
with every retry of partner notes (section 7) until it is taken; `bad_field`, `stale`, `fixed`, `unknown_link`,
`too_many`, `id_taken` and `pair_linked` are final and shown to the admin. Offers nobody answered end after 14 days.

### 10.2 When a link is live

Out (our workspace sends): partner `active`, neither side paused, our `send`, their `recv`, the partner took our
newest choice, our workspace exists, is linked to the relay and still has the key of the link.
In: partner `active`, neither side paused, our `recv`, their `send`, our workspace exists and is linked to the relay.

Off counts **at once** on the side that switched it off: it takes and sends nothing more, also while the other side
does not know yet. A call that was already sent may still arrive.

### 10.3 Sending

`POST /v1/messages` with `to` = the partner workspace's id. The relay takes a signed `text` without files whose body
has only `text`, `via`, `update` (without `title`), `general`, `day`, `by`: what the sender's ticket is about never
goes to a partner. The signed message does name the sender's ticket by its id and short key (`ticket`, `key`), so an
answer finds its way back; a workspace continues a ticket a partner names only when it wrote to that partner's
workspace about it, or got it from there. Everything else is `403 not_allowed`, also a link that is not live (with
why, in plain words). A workspace without a link gets the same `404` as for any id it
cannot reach. The message row and the outbox row are one database step.

While a link that both admins switched on exists, the partner's workspace is an entry of `workspaces.json` with the
name `<partner> · <workspace>`, `can_send` and `accepts_from` for texts only, `signing_key` = the key of the link and
`partner` `{name, relay_id}`.

Waiting texts are looked at again before every push: they are **stopped** when our side is off, the link is gone, our
workspace has a new key or the partner was removed; they **wait** (6 days at most) during a pause or while the
partner's side is off.

### 10.4 Receiving

After an item opened (9.3), in the same database step, first refusal wins:

| Step | Refusal of the item |
|---|---|
| a link of this partner joins exactly these two workspaces and is live inwards | `no_link` (one answer for unknown, off and one-sided) |
| the envelope verifies with the key **pinned on the link** (purpose `msg`), and `from` is the sender of the item | the code of `msgsig.md` |
| the signed `to` is the receiver of the item | `wrong_address` |
| signed at most 7 days ago and at most 5 minutes ahead | `too_old` |
| a plain text as in 10.3 that follows `message.schema.json` | `not_allowed` |
| the message id was not stored with other signed bytes | `replayed`; the same bytes = `duplicate` |
| at most 500 texts in 24 hours on this link and 2000 of this partner | `busy` |

It is then stored as a normal `orch.msg/1` message built **from the signed bytes** and read through the inbox. The
receiving workspace treats it as outside data like any other workspace's text, and says that it is another company.

A partner's relay vouches for its own workspaces: it chooses `ws_key`. A hostile partner relay can therefore speak as
any workspace **of its own**, never as one of ours or of another partner.

### 10.5 Not delivered

A text that ends without being delivered (refused, given up, stopped, partner removed) is told to its sender with a
relay-made message: `type` `control`, `from` `admin`, `reply_to` = the message id, body
`{"control":"partner_failed","why":<code>}`. `why` is `gave_up`, `link_off`, `partner_removed`, `unreadable` or the
refusal code of 10.4 or 9.4. The outbox keeps the ended text until that message is written, in one database step, so a
restart neither loses nor doubles it. A text whose call was under way when it ended may still have arrived.

### 10.6 Admin

`GET /admin/api/partners` adds `offers` per partner (links that wait for our answer).
`GET /admin/api/partners/<id>` adds `links`: `{id, mine, ours, theirs, send, receive, their_send, their_receive,
passes_out, passes_in, state, refused, linked_before}`. `state` is `offer`, `declined`, `refused`, `off`,
`key_changed`, `waiting_them`, `off_them`, `live`, `waiting` or `nothing_passes`. `linked_before` = this workspace id
was linked under another partner with another key before.
`POST …/links` `{workspace, send, receive}` shares a workspace; `POST …/links/<link>` `{workspace?, send, receive}`
answers an offer, changes what passes, or switches off (both false; for an offer that is a no). Both answer with the
link and `told` (did their relay take it). Each choice gets a line in the partner log.

Storage: `fed_links` (partner, link id, both halves, the newest choice taken by the partner).
