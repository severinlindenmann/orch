# Relay partners: relay keys and the relay card (v1)

Two companies' relays talk to each other only after both admins connected them (relay-to-relay concept, ORCH-3382,
accepted by the owner on 7 Dec 2026; build plan ORCH-3383 to ORCH-3386). This contract grows with each ticket:

| Part | Ticket | Section |
|---|---|---|
| Relay keys, the relay card, the code | ORCH-3383 | 1-4 (this version) |
| Invite, hello, accept, codes match, pause, remove, block | ORCH-3384 | 5-8 |
| Calls between partners (RFC 9421), sealed items | ORCH-3385 | later |
| Links between workspaces, the `fed` field | ORCH-3386 | later |

Vectors: `vectors/relay-partners-v1.json`, written by `scripts/gen_relay_partners_vectors.py` (expected results by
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
