# Relay partners: relay keys and the relay card (v1)

Two companies' relays talk to each other only after both admins connected them (relay-to-relay concept, ORCH-3382,
accepted by the owner on 7 Dec 2026; build plan ORCH-3383 to ORCH-3386). This contract grows with each ticket:

| Part | Ticket | Section |
|---|---|---|
| Relay keys, the relay card, the code | ORCH-3383 | 1-4 (this version) |
| Invite, hello, accept, codes match, pause, block | ORCH-3384 | later |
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
`relay-withdraw`) and never overlap the workspace purposes of `msgsig.md`, so a relay signature can never pass as a
workspace message and back.

| Field | Rule |
|---|---|
| `v` | `1` |
| `type` | `"relay-card"` |
| `relay_id` | `rl_` + 10 of `a-z0-9` |
| `name` | 1-80 characters, no control characters, no spaces at either end; the admin's name for the relay, else the host of its address |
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
