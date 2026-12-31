# Signed messages (v1)

Part of the relay contract (relay-api.md points here). Kept in its own file because R4.1 lists signing among the
concepts that need the owner: he asked for signed messages himself (ORCH-1027, 20 Nov 2026) and took every
recommended choice of the design (ORCH-1198, 21 Nov 2026). `scripts/banned_words_allowlist.txt` names the files.

Workspaces and phones sign what they send, so a receiver acts only on messages from a sender a person accepted, even
if the relay or the network is broken into (design: ORCH-1198, decided 21 Nov 2026). This section is the format.
Wiring it into the routes, key registration, Accept and the switch that makes signing required come with the
sibling tickets of ORCH-1027. Code: `workspace/src/orch/msgsig.py`, `relay/src/msgsig.rs`,
`mobile/OrchMobile/MessageSignature.swift`. Shared test examples: `vectors/msgsig-v1.json`, made by
`scripts/gen_msgsig_vectors.py` (never edited by hand; the phone tests read a byte-identical copy in
`mobile/OrchMobileTests/Fixtures/`). All three pass every section. One exception: Wycheproof cases with a
mixed-order key are marked `either`, because libraries may differ on them. The relay never registers such a key.
The workspace and the phone cannot test for it cheaply. Such a key can only be the sender's own (the person
accepted its fingerprint), so it can at worst make its own messages judged differently, never forge another's.

**Keys.** Ed25519, raw 32-byte public keys (never SPKI). A key is refused (at registration and at Accept) when it is
not 32 bytes, when its y is not below p = 2^255 - 19, or when it is one of the eight small-order points (with either
sign bit). The relay also refuses keys with a torsion part at registration (`registration_key_ok`). A trust store
keeps each full key under one contact; if one key is listed under two, the signed `from` decides (never the order
of the list).
- `key_id` = the first 8 bytes of SHA-256("ed25519" ‖ key) as 16 lowercase hex characters. It only finds the key;
  trust is always the full key.
- Fingerprint (what people compare) = the first 160 bits of the same hash in Crockford base32
  (`0123456789ABCDEFGHJKMNPQRSTVWXYZ`), 8 groups of 4 characters split by spaces. A device computes its own
  fingerprint from its own key, never from the relay.

**What is signed.** The sender writes the message once as UTF-8 JSON bytes (the *signed bytes*) and signs
`"orch-sig-v1" 0x00 <purpose> 0x00 <signed bytes>`, purpose one of `msg`, `push`, `report`, `key-rotate`,
`key-withdraw`, and `seal-key` (ORCH-4450, version 2 below). Nothing is put into a canonical form: the receiver checks the exact bytes and then reads only them.
Bodies for `report`, `key-rotate` and `key-withdraw` are defined with their tickets. They use the same envelope
and strict reading rules.

**Envelope** (the wire). `POST /v1/messages` takes today's message JSON plus a top-level field `envelope`. The relay
stores the envelope as it came, and the inbox and the phone feed hand it back unchanged:

```
"envelope": {"sig_v": 1, "key_id": "<16 hex>", "signed": "<base64url of the signed bytes>", "sig": "<base64url, 64 bytes>",
             "relay_meta": {…}}   // optional, added by the relay, shown only; no decision ever reads it
```

base64url without padding, unused trailing bits zero. Unknown envelope fields, another `sig_v`, a bad `key_id`, a
signature other than 64 bytes or signed bytes outside 2..262144 bytes → `bad_envelope`. No envelope, or a
missing or empty `sig` → `missing_signature`. The outer `id`, `from`, `type`, `ticket`, `reply_to` and `body`
must equal the signed ones, and so must a string `to`. For a signed group `to`, the outer `to` is one workspace
(`ws_…`, the copy's addressee) and the receiver checks the group. Every signed `files` entry must match the
relay's stored blob (size and sha256). Any difference → `422 signed_mismatch`. Messages the relay makes itself (`refresh-hint`, `webhook`, `control`, subscriber
answers) carry no envelope and come from a closed list in code.

**Strict reading of the signed bytes** (same rules in all three languages, else `bad_json`): valid UTF-8; no BOM;
the first byte is `{` and the last is `}` (no whitespace or anything else around the object); no duplicate keys
(compared after unescaping); no lone surrogates; no raw control characters; numbers are integers only (no
fraction, no exponent, no `-0`, no leading zero) within ±(2^53 - 1); no NaN or Infinity; nesting at most 32 deep.
Two keys of one object that are the same text in another Unicode spelling (equal after NFC) are duplicates too.

**Numbers with a fraction** (ORCH-2517). Signed bytes hold whole numbers only, so a sender writes a number that is
not whole as a whole number, in the request and in the signed bytes alike (the relay compares the two):

| What | Written as | Rule |
|---|---|---|
| a degree (`location`) | `lat_e6`, `lon_e6` | whole millionths of a degree (about 11 cm), ±90000000 and ±180000000 |
| a spot on a page or picture (a pin's `anchor`, a review answer's `note.pins[]`) | `x_e6`, `y_e6` | whole millionths of the width and height, 0..1000000, from the top-left |
| a length in seconds (`duration`), metres (`accuracy_m`) | the same field | the nearest whole number; anything above zero is at least 1 |

`<name>_e6` = the nearest whole number to `<name>` × 1000000; a reader shows `<name>_e6` ÷ 1000000. Phones from
before this rule send `lat`/`lon` and `x`/`y` with fractions and cannot sign them: such a message goes unsigned
and is refused wherever "signed only" is on. One object carries one form, never both (`422 invalid` at the
relay; a receiver reads nothing from a mix). Shared examples: `whole_numbers` and the `good_phone_*` /
`strict_phone_*` messages in the vectors, the `*-whole-numbers` and `*-forms` send cases in
`vectors/phone-v3-v1.json`. No canonical form comes with this: the receiver still checks the exact bytes.

**Signed only by default** (ORCH-2764, the owner, 2 Dec 2026: signing is not an option). A workspace refuses an
unsigned message from another workspace unless a person on that computer let them in
(`orch relay contacts unsigned allow`); every workspace makes and registers its key by itself when it connects. An
old peer's unsigned message is refused and counted on its contact as "needs an orch update", never as Not valid
(the count ends when a signed message of it verifies or a person accepts its key, ORCH-5613);
a workspace whose key was accepted and that sends unsigned is Not valid (the signature may have been stripped).
Not valid always counts against the workspace that sent the message: a group copy that does not match what its
member signed counts against the group's host, never against the member.
Phones are let in unsigned by default for now (a phone has a key only after pairing again, and it cannot sign
`orch.msg/2` yet); `orch relay contacts unsigned refuse` refuses them too.

**Signed only on the phone.** Like a workspace, a phone has its own switch (Settings, "Accepted workspaces only"),
kept on the phone and on by default (ORCH-2764) until a person turns it off; the demo (mock relay) keeps it off.
On: a message without an envelope is refused (`missing_signature`) from every workspace, accepted or not. No relay
flag and no message can change it.

**Fields of a `msg`** (unknown fields outside `ext` are refused, never ignored; else `bad_field`):

| Field | Rule |
|---|---|
| `v` | `1` (the integer) |
| `id` | `m_` + 16 (message id, as today) |
| `from` | `ws_…` or `ph_…` (the signer) |
| `to` | `ws_…`, `ph_…`, `phones`, or a group `{"group": "grp_t_…", "host": "ws_…", "members_v": <int ≥ 0>}`; never equal to `from`. Only a workspace sends to phones or a group, and a group message is only `text`, `file` or `question`. A phone sends only to a workspace |
| `type` | `text`, `file`, `question`, `answer`, `delegate`, `start`, `allow` (relay-made types are never signed messages) |
| `created_ms` | integer milliseconds since 1970, > 0 |
| `origin` | `person` or `helper`, set by orch itself from a person's own action (dashboard on this computer, CLI with a terminal, phone). Helpers have no signing command. A phone always signs `person` |
| `body` | an object (the type's own content, as today) |
| `ticket`, `reply_to` | optional, `t_…` and `m_…` |
| `question_id`, `question_sha256` | `answer` only and then required (with `reply_to`): the question's id and the SHA-256 hex of the question's signed bytes. After the checks below the receiver acts on an answer only when both match a question it asked that `from` and that is still open (the receiving code's job, not the format's) |
| `expires_ms` | `allow`, `delegate`, `start` only and then required: `created_ms < expires_ms ≤ created_ms + 3600000`. `allow` also needs `reply_to` |
| `files` | on `text`, `file`, `question`, `answer`; required on `file`: 1 to 20 entries of exactly `{"blob_id": "b_…", "size": <0..100 MiB>, "sha256": "<64 hex>"}`, each blob once. A receiver checks size and hash in quarantine before anything opens the file; a file not listed here is refused |
| `ext` | optional, an object (else `bad_field`): what a newer orch adds, see **Newer senders** below |

**Newer senders** (ORCH-3713, R3.1: an older peer ignores unknown fields). `ext` is signed like every other
field. A receiver reads only the `ext` keys it knows, by name, and ignores the rest; it never merges `ext` into
the message (an `ext.to` or `ext.expires_ms` is no `to` or expiry). A newer orch puts every field an older
receiver may safely ignore there, also what belongs to one file (keyed by its `blob_id`). `ext` never widens or
narrows what a message permits (no allow, start, answer, expiry, origin or permission meaning): such a change is a
new top-level field or a new `v`, which an older receiver still refuses. Receivers from before `ext` (orch before
this change, relay and phone the same) refuse it: no sender writes `ext` until they are gone.
A message whose signature verified with a key the receiver accepted and whose fields are right but for what a
newer orch adds (an unknown top-level or file-entry key, a whole-number `v` above 1) is still refused with
`bad_field`, but the workspace counts it on the contact as `newer_format` ("from a newer orch: update orch on this
computer"), never as Not valid: the sender signed it, this side is old. Any other field fault in the same object,
or a signed `from` that is not the owner of the key that verified, stays a plain `bad_field` (Not valid). Examples: `good_ext`, `good_ext_shadowing_keys`, `field_ext_not_object`,
`field_unknown_top_field`, `field_newer_version` in the vectors (`newer` marks the ones a workspace counts this way).

Known `ext` keys: `keep_key` (ORCH-3550), on a `text` from a phone only: `{"name": "<a-z0-9->", "value": "<8..4096
chars>"}`, the person's Keep it as a key; the text says `[key <name>]` where the value was. A workspace takes it only
from a phone paired with it, stores the value as a key and saves the message without the value and without its
signed bytes (keeping their SHA-256); from any other sender it is refused and dropped. A phone sends it only to a
workspace whose ticket pages say `keeps_keys` (message.schema.json `ticket_view`).

**Who checks what, in this order** (the code returned is the one the vectors expect):

| Step | Relay (first gate) | Receiver: workspace or phone (the decisive gate) |
|---|---|---|
| 1 | envelope: `bad_envelope`, `missing_signature` | same |
| 2 | a registered key of the caller with that `key_id`, else `unknown_key` | a key a person accepted with that `key_id`, else `unknown_key` (a valid signature from a key not accepted yet is held, never acted on) |
| 3 | signature with the key rule above (`verify_strict` in the relay), else `bad_signature` (never held) | same |
| 4 | strict reading `bad_json`, fields `bad_field` | same |
| 5 | signed `from` = the caller, else `wrong_sender` | signed `from` = the contact whose key verified, else `wrong_sender` |
| 6 | the same id stored with the same signed bytes → `200 duplicate`; with other bytes → `replayed` (409 conflict) | `from` = itself → `from_self`; `to` must be itself, `phones` (on a phone) or a group it is in, else `wrong_to` |
| 7 | (no clock or `to` check, so a phone that was offline can still send) | `created_ms` more than 5 minutes ahead → `future` (a workspace: not for a phone's message without `expires_ms`, see **Wrong clocks**); `expires_ms` reached → `expired`; no `expires_ms` and older than 30 days → `too_old` |
| 8 | | (from, id) seen → `replayed`; else mark it seen atomically before acting. Seen ids are kept 31 days (longer than a message can stay fresh: 30 days plus the 5 minutes of clock skew) |

Over HTTP the relay answers `422` with the code above (`bad_envelope`, `missing_signature`, `unknown_key`,
`bad_signature`, `bad_json`, `bad_field`), `403 wrong_sender` (as rule 1, sender = caller), `409` for `replayed`, `422 key_withdrawn` /
`422 key_blocked` for a withdrawn or blocked key, and, once the admin turned on "signed only", `422
missing_signature` for a message without an envelope (the key and switch rules are in the key sections that
come with the relay ticket). A group message
is never an allow, an answer to a permission question or a start. A held person action is never run by itself on
Accept.

**Wrong clocks** (ORCH-5840; nothing on the wire changes). A refused message is acknowledged, so the sender reads
Delivered: a wrong clock must not lose a text.
- A workspace judges the time of a message by the later of its own clock and the relay's (`Date` of the inbox answer).
  What it writes down (the seen ids) keeps its own clock.
- A phone's message without `expires_ms` (its texts and answers) is never `future` for a workspace: it is taken, once
  as ever, and shown at the time it came. Its id stays on the seen list until 31 days after its own `created_ms`.
- Everything with `expires_ms`, and every workspace's message, more than 5 minutes ahead of that time stays `future`.

**Late `allow`, `delegate`, `start`** (ORCH-3711). The hour runs from sealing, and a message is sealed when it is
saved in the outbox. When it goes out later (the relay was away), the sender signs it again first: its own key, the
same signed fields, only `created_ms` and `expires_ms` new; only bytes its current key signed, and not after
7 days in the outbox (then it is Not sent, said to the person). A receiver that refuses one as `expired` and did
not take that (from, id) before answers a 1:1 `delegate` or `start` with a `failure` update ("Not started"); a
late `allow` only marks the task Allowed on the sender's ticket, its token is never kept. Nothing late is run.

**Signed v2 messages** (ORCH-2743). An `orch.msg/2` message from a workspace (`message-standard.md`: a read
mark, a command's item or grant state to the phones) carries the same `envelope`. Its signed bytes are the message
itself, exactly as sent without `envelope` and without the host's `seq` (message-standard.md §12.11), signed with
purpose `msg`; there is no separate signed object. The
strict reading above applies; the signed object must carry `schema: "orch.msg/2"`, a message `id` (`m_` + 16) and
`from` = the sender whose key verified (else `bad_field` / `wrong_sender`). The relay refuses an outer message
that differs from the signed one in any field or type (`422 signed_mismatch`), but for the host's `seq` on an item to
`person` or its own chat (`ms_host_seq`), runs the replay check as for v1,
stores the envelope with the message and hands it on unchanged; a v1 translation for an older receiver goes on
without it. A v1 signed object never passes as v2 (it has no `schema`) and v2 signed bytes never pass as v1
(`schema` is an unknown v1 field). A message that cannot be written in the strict form goes unsigned and is
refused wherever "signed only" is on. Code: `msgtrust.seal_v2`, `relay.post_v2`, `relay/src/msgsig.rs`
`relay_check_v2`, `signgate::check_v2`; tests: `relay/tests/signed_v2.rs`.

**Push copy** (ORCH-5809). The phone shows a push's words only when the workspace signed them, and a message with
details, links or a ticket page may not go through Apple. So a workspace also signs those words alone:
`{"schema": "orch.push/1", "id", "from", "created_at", "kind", "summary"}` plus `update_title` when the message has
`body.update.title`, signed with purpose `push` (never `msg`, so it can never pass as a message). It goes with
`POST /v1/messages` as `push_envelope`, only to a relay that `serves` `push_copy`, and is built at each post, never
saved. The words are read from the message's own signed bytes after their signature checks out. The relay takes it out before its checks, never stores it, and puts it into the push as `envelope` only when
the message itself may not ride and the signed object says exactly what the message says (compared as parsed JSON).
The phone checks key, signature, `schema`, `id`, `from`, `kind` against the push and the age, as for a message.

**Who wrote in a group** (ORCH-6914). To a relay that `serves` `push_group` the copy of a group's line (`body.group`,
chat-groups.md) also has `group`: `{"title", "ws", "name"}` = `body.group.title`, `body.by` and that member's `name` in
`body.group.members`. A device whose check passes titles the push `<name> in “<title>”`, with its OWN name for `ws`
where it knows that workspace. A member's plain line is no push of its own but news of the ticket (relay-api.md, What
rings), so a `state` `ticket` whose newest chat line has `member` (message.schema.json `history_tail`) gets a copy too:
`{"schema", "id", "from", "created_at", "kind": "state", "group"}` with the page's `title` and the line's `member`,
and never a `summary`: names only, no word of the line. The relay lets either ride only when `group` says exactly what
the message says. Nobody else sees a change: an older relay does not serve the word and gets the copy as before; a
newer relay takes a copy without `group`; an older phone or browser ignores `group` and refuses a copy of kind
`state`, so it shows the workspace's name and the notice it showed before. vectors/push-copy-v1.json `groups`.
Code: `msgtrust.push_copy`, `msgv2::add_push_copy`, `PushCheck.copyText`; tests: `relay/tests/push_copy.rs`,
`workspace/tests/test_push_copy.py`, `mobile/OrchMobileTests/SignedPushAndListsTests.swift`.

**A workspace that receives one** (ORCH-2872) runs the receiver's column of the table above on it, in the same
order and with the same codes and the same key rules (accepted, first contact, changed, withdrawn): envelope, key,
signature, strict reading, `schema` and `id` (`bad_field`), signed `from` = the contact whose key verified, never
itself, then `to`, freshness and replay. Three things differ from a v1 `msg`:

- `to` is the receiving workspace. A `state` may also be a copy the relay fanned out (message-standard.md §12.1:
  `to` is `person` or the chat id `c_…`); a state only changes what is shown. Every other kind with another `to`
  is `wrong_to`.
- Freshness is read from `created_at` (`YYYY-MM-DDThh:mm:ssZ`, else `bad_field`): more than 5 minutes ahead →
  `future`, older than 30 days → `too_old`. A command's own `expires_at` is the receiving code's job.
- The delivered message must equal the signed one in every field and type (`signed_mismatch`); only what the relay
  adds on delivery may come on top (`envelope`, `via`, `seq`, `relay`). What goes on is the signed message plus
  `via` and `seq`; `relay` is never taken from a signed message.

**A phone that reads the feed** (ORCH-5779) checks every message, request and ticket page (`state` `ticket`) a workspace
sent to `person` or a chat: envelope, key, signature, strict reading, `schema`, `id`, signed `from`. It shows the signed
message (plus the relay's `seq` and `via`), never the relay's copy. From a workspace the person has not accepted yet it is
held and counted, and read again after Accept. Any other message or request that fails is not shown and is named as changed
(one without an envelope from a workspace not accepted yet is only not shown); a ticket page that fails is not used. Age is
no reason to refuse here: the feed is the chat's history and a question may stay open longer than 30 days (a push keeps the freshness rule).

A state the relay wrote itself (`relay`, no envelope) about another workspace's item is the relay's, not that
workspace's unsigned message: it is never counted against that workspace. A held v2 command is dropped on Accept
like a held `delegate` or `start`. Code: `msgtrust._check_v2`; tests: `workspace/tests/test_msgtrust.py`, e2e
MSG-N.

## Version 2 (P-256, a Mac's keys; ORCH-4450)

orch Companion keeps a Mac's keys in the Secure Enclave, which holds only P-256 keys. So signed messages get a second
version for the Mac, `sig_v` 2. Everything else of this file stays as it is: the signed bytes, the purposes, the
strict reading, the order of the checks and the codes. Only the key and the signature differ. Code:
`relay/src/macsig.rs` (the workspace and the app follow with their tickets). Shared test examples:
`vectors/msgsig-v2-p256.json`, made by `scripts/gen_mac_vectors.py` (never edited by hand; the expected result is
written per case, so each side is tested against this contract and not against another side). The keys in the file
are test keys made from public labels.

**Key.** ECDSA on P-256 (secp256r1), the **sign key** of the Mac, 33 bytes SEC1 **compressed** (prefix `02` or `03`),
on the wire as base64url without padding. Refused: any other length, an uncompressed key (65 bytes), a prefix other
than `02`/`03`, an x with no point on the curve. The Mac has a second P-256 key, the **seal key** (key agreement, 65
bytes SEC1 uncompressed, prefix `04`, on the curve). It never signs; it appears only in a seal-key statement.
- `key_id` = the first 8 bytes of SHA-256("p256" ‖ key) as 16 lowercase hex characters (the tag takes the place of
  "ed25519"). It only finds the key; trust is always the full key.
- Fingerprint = the first 160 bits of the same hash in Crockford base32, 8 groups of 4, as in v1.

**Signature.** ECDSA with SHA-256 over the signing input of v1 (`"orch-sig-v1" 0x00 <purpose> 0x00 <signed bytes>`).
64 bytes `r ‖ s`, each 32 bytes big-endian (the P1363 form, never DER), base64url without padding (86 characters).
`r` and `s` must be in 1 to n-1, and **s must be low** (`s ≤ n/2`): the signer turns a high `s` into `n - s`, the
verifier refuses a high `s`. So one message has one valid signature, and a retry that resends the same bytes is a
`duplicate`, never a `replayed` (step 6 of the table above). Wycheproof's `ecdsa_secp256r1_sha256_p1363_test.json` is the library test; the
vectors file adds the cases of this contract (`raw`: `high_s`, `r_zero`, `s_zero`, `r_equals_n`, `r_above_n`, lengths
63 and 65, a key not on the curve, an uncompressed key, a bad prefix, and more).

**Envelope.** As v1 with `"sig_v": 2` and the v2 `key_id`: exactly the fields `sig_v`, `key_id`, `signed`, `sig`.
There is **no `relay_meta`**: any other field is `bad_envelope`. `sig_v` 1 for a P-256 key id, `sig_v` 3, an 85 or 87
character `sig`, padding, characters outside base64url, an uppercase or short `key_id` → `bad_envelope`. The signed bytes
are 2..262144 bytes as in v1. Order of the checks as in v1: envelope, key id (`unknown_key`), signature
(`bad_signature`), then the strict reading (`bad_json`, `bad_field`).

**Who may use it.** The relay accepts `sig_v` 2 **only from `computer` devices** (a Mac), on the Mac routes of
relay-api.md "A person's Mac", and only with the sign key the relay registered at the Mac's sign-in. Everywhere else
`sig_v` 1 stays the only version (`bad_envelope` for `sig_v` 2). A Mac's messages use the purposes `msg` and
`seal-key`. A workspace keeps its Ed25519 key.

**Purpose `seal-key`** (new, both versions) signs a **statement** that certifies a seal key, so a key for sealing
(`mac.md` §1) is always vouched for by a key a person checked. Strict reading, exactly these fields, `v` 1,
`created_ms` an integer > 0, `seal` 65 bytes SEC1 uncompressed on the curve (base64url):

| Side | Signed by | Signed bytes |
|---|---|---|
| a Mac | its P-256 sign key, `sig_v` 2 | `{"v":1,"device":"ph_…","seal":"<65 bytes>","created_ms":…}` (`device` = the Mac) |
| a workspace | its Ed25519 key, `sig_v` 1 | `{"v":1,"ws":"ws_…","name":"<1-80 characters, no control characters>","seal":"<65 bytes>","created_ms":…}` (`ws` = the workspace; the name is signed, so the relay cannot rename a workspace) |

A statement signed for another purpose (`msg`), for another `device` or `ws`, with a compressed or off-curve seal key,
or by a P-256 key for a workspace is refused. A receiver takes only a statement with a **higher** `created_ms` than
the one it holds (no rollback); the same bytes again are a no-op. Vectors: `seal_statements` (`mac_good`,
`mac_changed_after_signing`, `mac_signed_by_other_device`, `mac_seal_compressed`, `mac_seal_not_on_curve`,
`mac_wrong_purpose`, `workspace_good`, `workspace_name_swapped`, `workspace_signed_by_p256`).

**Signed calls (`X-Orch-Mac-Sig`).** Every call of a Mac to the relay carries `X-Orch-Mac-Sig: t=<unix seconds>,sig=<base64url, 64 bytes>`.
The signature is ECDSA P-256 / SHA-256 (low S) **directly** over these bytes, joined by one `0x00` byte, **without** the
`orch-sig-v1` prefix (a call text can never be read as a message):

```
"orch-mac-req" 0x00 <relay origin> 0x00 <method> 0x00 <path and query> 0x00 <SHA-256 of the body, 64 lowercase hex> 0x00 <t>
```

`<relay origin>` = the relay's public address with no trailing `/`; `<method>` as sent (`GET`, `POST`, `PUT`);
`<path and query>` exactly as sent; the body hash of a call without a body is that of the empty text
(`e3b0c442…b855`); `<t>` the same decimal number as in the header. The relay refuses a `t` more than 60 s from its
clock, a wrong signature and a signature it saw in the last 2 minutes (relay-api.md). Vectors: `mac_req` (a good `GET`
and `POST` with a query; changed method, path, query, body, time, origin, key; a signature by another key; high S).

**Sign-in proof.** In `POST /v1/computer/signin` the Mac proves it holds the sign key it sends: the same signature
form over
`"orch-mac-signin" 0x00 <relay origin> 0x00 <code_challenge> 0x00 <state>`, base64url in `proof`. No prefix either.
Vectors: `signin_proof` (a good one; other origin, challenge, state; a key the caller does not hold).
