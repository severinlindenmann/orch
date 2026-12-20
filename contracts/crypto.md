# Crypto (one page)

Prototype rule: standard pieces only, no own crypto. AES-256-GCM everywhere; random from the OS.

## 1. Publish files: end to end

The server stores only ciphertext. The key never reaches the server.

- The CLI (`orch publish file`) encrypts: a new random 32-byte key and a random 12-byte IV per file. The browser decrypts.
- Blob format v1 (`OPF1`), exact byte slices:

```
blob[0:4]    = "OPF1"                        magic, ASCII
blob[4:16]   = IV, 12 bytes
blob[16:-16] = AES-256-GCM ciphertext
blob[-16:]   = GCM tag, 16 bytes (128 bit)
AAD          = the 4 bytes "OPF1"
plaintext    = u32 big-endian header length N | header JSON, N bytes UTF-8 | file bytes
header JSON  = {"name": "report.pdf", "type": "application/pdf", "size": 12345}
               optional "note": "<plain text, 1-280 characters>"   (the sender's note)
```

- WebCrypto, Python `AESGCM.decrypt(iv, blob[16:], aad)` and Rust `aes-gcm` all take ciphertext and tag joined (`blob[16:]`), as above.
- Reader rules: magic must be `OPF1`; blob at least 32 bytes; decrypt and check the tag **before** using any byte;
  then `1 <= N <= 65536`, header is valid UTF-8 JSON, and `size` equals the bytes left after the header. Any failure = "wrong key or broken file".
- `note` (optional, v2): one line from the sender, at most 280 characters, shown by the browser as **text** (`textContent`, never HTML). Readers ignore
  a missing, empty or non-string `note`, and a longer one is cut at 280 characters. It sits inside the ciphertext, so the server never sees it. Old readers ignore the unknown
  field. Vector: `good_with_note`.
- The file name is inside the ciphertext, so the server and the admin see only id, size and expiry.
- Link: `https://publish.severin.io/f/<id>#k=<key as base64url, no padding, 43 chars>`. Browsers never send the `#` part to the server.
- Where the key goes (ORCH-2540, owner 30 Nov): tickets, ticket views and messages to other workspaces keep the link
  without its key (`#k=…`). Only a ticket view a workspace sends to ONE of its paired phones (`to: ph_…`, never
  `phones`, which subscribers read too; subscriber copies drop a `#k=` part) carries the key, in the
  `url` of a link (attachment, ref or result link) to a file THIS workspace shared on its publish server, never in a text field; the relay
  keeps it encrypted at rest (its admin could read it). The phone opens such a link in the app (`/f/<id>/blob`,
  decrypted on the phone) and keeps a key it got when a later snapshot brings the same link without it. After an
  update to all `phones` whose view names such a file, the workspace sends each paired phone a quiet copy (same
  text, `update.kind: note`, never pushed, no chat line) with the keys in its view (owner q2, 30 Nov). Since the
  relay fans out (ORCH-2833, message-standard.md §12), a workspace sends the one item to `person` instead: it
  reaches only the person's own devices (subscriber events carry no body, §12.7), so its view carries the keys
  and no quiet copies are sent; the relay keeps its `ticket_view` as the ticket's `state` snapshot (each rev,
  encrypted at rest, its admin could read it). The owner kept this on 5 Dec (ORCH-3187 q1).
- Whole links on the own phones (ORCH-3539, owner pick A1, 9 Dec, `security`): to this workspace's own paired
  phones only (a `ph_…` in its list, or `person` / `phones` once the relay fans out), every link to a file it
  shared carries its key and every link to an app it published (`/a/<name>/…`, same publish server) carries the
  app's view token (`?token=apv_…`, kept since the deploy in `.orch/secrets/apps/view-tokens.json`; nothing is
  minted), in a link's `url` AND inside text (summary, history, question, chat text), with the word-start guard
  of ORCH-3346 (never inside another address; ORCH-3770: also not inside a markdown or angle-bracket address
  that holds a space, and the phone opens a link with a token or key only in its own shape, `/a/<app>/…?token=`
  or `/f/<id>#k=`, with no other address inside it). A chat text to the own phones may carry such an app link with
  its token: the outgoing scan lets exactly that token through, only in a link to that app on this
  workspace's publish server; any other secret in the same message is still refused. Other workspaces,
  groups, subscribers (`phones` without fan-out), the ticket file, the sent log and the Chat history never
  hold a key or token. Off switches: sign out a lost phone (no new messages); Stop sharing the file or renew
  the app's token in Publish (links already on the phone stop working).
- This workspace's own signed-in dashboard (the live page and its ticket page, never a snapshot or a send) puts
  the key back on every link to a file this workspace shared, also inside text (a history line, a question, a
  note), so the person never reads a cut link (ORCH-2765, ORCH-3339). The ticket file still keeps `#k=…`.
  In text it also puts the view token on every link to an app this workspace published, with the rules of the
  own phones (`whole_links`, ORCH-3593). A ticket chat message may carry such an app link with its token: the
  scan lets exactly that token through, only in a link to that app on this workspace's publish server (the
  same `mask_own_links`); the ticket file keeps the link as `?token=…`. Any other secret is still refused.
- The browser page fetches `/f/<id>/blob`, decrypts with WebCrypto (`importKey("raw")` + `decrypt({name: "AES-GCM", iv, additionalData, tagLength: 128})`), then offers the download.
- Cap: 100 MB = 100 × 1024 × 1024 bytes of **file content** (env `PUBLISH_MAX_FILE_MB`, default 100). The server accepts blobs up to cap + 64 KiB + 36 bytes (header + overhead). One-shot GCM in memory is fine at this size.
- Test vectors: `vectors/publish-blob-v1.json` (one good blob, one good blob with a `note`, plus `wrong key` and `truncated` cases that must fail). Python, Rust (tests only) and the browser JS must all pass them.
- Apps are **not** encrypted.
- Folder bundle (`orch publish file <folder>`, a small site of html + css + js + json): the OPF1 header has
  `"type": "application/vnd.orch.bundle"` and `"name": "<folder name>"`; the file bytes are a bundle:

```
bundle = u32 big-endian index length M | index JSON, M bytes UTF-8 | the files' bytes, one after another, in index order
index  = {"v": 1, "entry": "index.html", "files": [{"path": "index.html", "type": "text/html", "size": 120}, ...]}
```

  Reader rules (any failure = "broken file"): `1 <= M <= 1 MiB`; `v` is 1; 1 to 2000 files; each `path` is
  1 to 255 chars, `/`-separated, no leading `/`, no `\`, no NUL, no empty, `.` or `..` segment, unique; `size` is an
  integer >= 0; the sizes add up to exactly the bytes left after the index; `entry` is the path of an `.html`/`.htm` file in `files` (the page shown first).
  Writer: refuses paths the reader rejects; `entry` = `index.html` when the folder has one at the top, else the first `.html`/`.htm` file by path
  (a folder without any is refused); files sorted by path, compact JSON (`,` `:`), skips dot files and folders (`.env`, `.git`), `node_modules`,
  `__pycache__` and symlinks. The whole bundle counts against the same 100 MB cap.
  Paths in pages resolve like on a web server rooted at the folder (`../`, subfolders); the viewer lists every page.
  Vector: `vectors/publish-bundle-v1.json` (the bundle bytes, not encrypted: `good` with index.html, `good_no_index`
  with nested folders and no index.html; plus `must_fail` cases).

## 1b. Message envelope (workspaces and phones)

Ed25519 over the exact message bytes with a purpose tag: `msgsig.md` (vectors: `vectors/msgsig-v1.json`, Python,
Rust and the phone; includes the Wycheproof Ed25519 cases).
A Mac signs with ECDSA P-256 (`sig_v` 2): msgsig.md "Version 2", vectors `vectors/msgsig-v2-p256.json`.

## 2. Relay: TLS + encrypted at rest + admin can read

Not end to end, on purpose: the admin must be able to read agent communication.

| Key | Where | Encrypts |
|---|---|---|
| TLS certificate | Caddy (Let's Encrypt) | everything on the wire |
| Master key, 32 random bytes | `/etc/orch-relay/master.key`, mode 0600, owner `orch-relay`; copy in the owner's password manager | every message `body`, every blob, every shared credential and MCP config, the Deepgram voice key (AAD `setting:deepgram`), in SQLite and on disk |

- One key, AES-256-GCM, a new random 12-byte nonce per item. Stored as `nonce | ciphertext+tag`.
  AAD = the item id (message id, blob id, credential name; `setting:deepgram` for the voice key), so items can't be swapped.
- Envelope fields (`id, from, to, type, created_at, ticket, reply_to`) stay plain so the relay can route.
- The relay decrypts when it delivers a message, and when the admin reads it in the portal.
- What it protects against: a leaked database file or backup. It does not protect against someone who has root on the VPS (they have the key too). That is accepted for the prototype.
- Lost master key = all stored messages are lost. No rotation in the prototype.

## 3. Tokens

| Token | Format | Made by | Stored on the server |
|---|---|---|---|
| publish workspace token | `orp_` + 32 random bytes base64url (43 chars) | publish admin | SHA-256 hash only |
| relay workspace / phone token | `orn_` + 43 chars | relay admin / pairing | SHA-256 hash only |
| app view token | `apv_` + 22 chars (16 bytes) | publish, per private app | SHA-256 hash only |
| webhook token | `whk_` + 22 chars | relay | SHA-256 hash only |
| allow token | `ora_` + 22 chars | the receiving workspace | not on the server; in both workspaces' `.orch/secrets/allows.json` |
| Mac token (ORCH-4450) | `mc_` + 43 chars (32 random bytes) | relay, at a Mac's sign-in | SHA-256 hash only |
| phone pairing code | `pc_` + 22 chars, 24 h, one use | relay admin | SHA-256 hash only |
| admin token | 43 chars | install script | file `/etc/orch-{publish,relay}/admin-token`, 0600 |

- Tokens are compared in constant time. A token shown once is never shown again; lost → the admin makes a new one.
- On the workspace, tokens live only in `.orch/secrets/` (gitignored, see local-files.md). On the phone, in the iOS Keychain.
- Tokens never go into tickets, messages (except `allow_token`), logs or URLs, except the public `?token=` of private apps and webhooks.

## 4. A person's Mac: sealing and the key check (ORCH-4450)

Companion on a person's Mac and the workspaces that person owns talk through the relay (relay-api.md "A person's
Mac"). The relay is not trusted with what is asked or answered: arguments, results and files are **sealed** to the
receiver before they reach it. Standard pieces only: HPKE (RFC 9180), ECDSA P-256 and SHA-256, AES-256-GCM. Nothing is
invented but the byte layout around them. The relay sees who, which action, when and how big; never the content.
Design: ORCH-4449 (`companion-mac-design-note`, §2 and §4). Test examples: `vectors/mac-seal-v1.json` and
`vectors/mac-check-v1.json`, made by `scripts/gen_mac_vectors.py` (never edited by hand; the expected result is written
per case, independent of the relay and the apps). A library must pass them all.

### 4.1 Sealing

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
  only one signed by the sign key it checked (§4.2).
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
  answer (message-standard.md §13.3 and §13.5). The ids, sender, addressee and action are **not** repeated inside:
  `info` and the outer signature hold them.
- **Size.** Up to **64 KB** of plaintext goes inline (`sealed: {"inline": "<base64url of the sealed bytes>"}`); more
  goes as a file (`sealed: {"blob_id", "size", "sha256"}` of the sealed bytes) up to **25 MB** of plaintext. The relay's
  limit for the sealed form is the plaintext limit plus 89 bytes (4 magic, 65 enc, 16 tag, 4 length).
- **Seal first, then sign.** The sender seals, then signs the outer message that carries `sealed` (msgsig.md; the
  signature covers the inline bytes, or the blob's size and hash). Someone who strips the signature and signs the
  sealed bytes as himself fails: `info` names the real sender, and the body does not open for another one.
- **Files at the relay** are sealed bytes again encrypted with the relay's master key (§2, AAD `mac:<blob id>`), kept
  outside the database, deleted when taken, after a day at the latest, and kept in a folder a backup can leave out. The relay never has
  a key to the content.

### 4.2 The key check (two 6-digit codes)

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

The relay gets one guess per round (1 in a million) on each side. A Mac that shows "does not match" never shows a code B,
so there is nothing to type into the workspace by mistake, and two Macs cannot be mixed up (each round has its id). A
changed sign key on either side stops all requests between the two until the person checks again. The result is kept by
fingerprint: on the Mac per workspace, on the workspace per Mac. Vectors (`mac-check-v1.json`): four rounds, with a
leading zero in A, in B and in neither, and one with another Mac key; each gives the commit, `T`, code A and code B.

### 4.3 What sealing protects, said plainly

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

