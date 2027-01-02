# Crypto (one page)

Prototype rule: standard pieces only, no own crypto. AES-256-GCM everywhere; random from the OS.

## 1. Publish files: end to end

The server stores only ciphertext. The key never reaches the server.

- The CLI (`orch publish file`) encrypts: a new random 32-byte key and a random 12-byte IV per file. The browser decrypts.
- Two blob formats: v2 (`OPF2`, "Blob format v2" below) for new uploads, and v1 for older links and older servers.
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
  hold a key or token. The summary (ORCH-5632): with fan-out the first line of such a text is the item's
  `summary`, whole for the own devices, and a subscriber event keeps the summary. The relay cuts it there
  (`ms_sub_text`, message-standard.md §12.7): a word with a file key (`#k=`) or a view token (`apv_`), in any
  spelling, ends before its first `?`, `#` or `%` (the link keeps its address) or reads "link"; the same for
  the ticket title of a `state` `ticket` event. Off switches: sign out a lost phone (no new messages); Stop sharing the file or renew
  the app's token in Publish (links already on the phone stop working).
- This workspace's own signed-in dashboard (the live page and its ticket page, never a snapshot or a send) puts
  the key back on every link to a file this workspace shared, also inside text (a history line, a question, a
  note), so the person never reads a cut link (ORCH-2765, ORCH-3339). The ticket file still keeps `#k=…`.
  In text it also puts the view token on every link to an app this workspace published, with the rules of the
  own phones (`whole_links`, ORCH-3593). A ticket chat message may carry such an app link with its token: the
  scan lets exactly that token through, only in a link to that app on this workspace's publish server (the
  same `mask_own_links`); the ticket file keeps the link as `?token=…`. Any other secret is still refused.
- A shared link opens wherever the person reads it (ORCH-6867, owner 31 Dec: convenience before security). Every
  answer of the signed-in dashboard goes through one door that puts keys and view tokens back (`server._whole`; an
  add-on's page and a problem report keep links cut), and so does every item to `person` (`onesend.wire`), also the
  words and "What matters" lines of a question and the text of a ticket's page. The key of a link ANOTHER workspace
  shared is kept when a ticket is saved, in `.orch/secrets/files/seen-links.json`, and goes back only onto that same
  address. A key goes back after a blank, an opening or Markdown mark, a word with a colon, or as a Markdown link's
  address, never inside another address. What a page sends back to be saved (the settings, a
  button's `args`) stays cut, and ask-when.md, workspace-rules.md and the lessons drop keys when written. A helper that writes a link whose key is missing or cut is refused
  (`linkkeys.refuse_cut`); a person never is. Unchanged: the ticket file, git, logs, other workspaces, groups and
  subscribers never hold a key.
- The browser page fetches `/f/<id>/blob`, decrypts with WebCrypto (`importKey("raw")` + `decrypt({name: "AES-GCM", iv, additionalData, tagLength: 128})`), then offers the download.
- Cap: 100 MB = 100 × 1024 × 1024 bytes of **file content** (env `PUBLISH_MAX_FILE_MB`, default 100). The server accepts blobs up to cap + 64 KiB + 36 bytes (header + overhead). The sender may encrypt piece by piece (the blob is the same); the browser decrypts in one go, tried up to 500 MB.
- Test vectors: `vectors/publish-blob-v1.json` (one good blob, one good blob with a `note`, plus `wrong key` and `truncated` cases that must fail). Python, Rust (tests only) and the browser JS must all pass them.
- The **chat preview** of a file is **not** encrypted (ORCH-4629): chat apps read it without the key. It holds the kind of
  file, the workspace name (while shown on shared pages), for a picture a small cropped copy without metadata, and a text
  line only when the sender wrote one. Never the file name, the note, the size or the key. On by default; the person turns
  it off per workspace, `--no-preview` per file. publish-api.md "Chat preview cards".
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

### Blob format v2 (`OPF2`, ORCH-5321): in pieces

For every new upload to a server that takes it. A reader opens any part of the file without the rest, so a video starts
at once and a download shows its progress. v1 links keep opening: a reader looks at the first 4 bytes.

```
P            = 1048576                       piece size, fixed (1 MiB of file bytes)
blob[0:4]    = "OPF2"                        magic, ASCII
blob[4:16]   = wrap IV, 12 random bytes
blob[16:64]  = AES-256-GCM(link key, wrap IV, AAD "OPF2", inner key)      32 bytes + 16 tag
blob[64:68]  = H, u32 big-endian: length of the locked header, 17 <= H <= 65552
blob[68:68+H] = AES-256-GCM(inner key, IV 0, AAD blob[0:68], header JSON)  H - 16 bytes + 16 tag
then piece i = 0, 1, ... n-1, one after another, n = ceil(size / P):
             = AES-256-GCM(inner key, IV i+1, AAD B, file bytes [i*P : min((i+1)*P, size)])   + 16 tag
IV k         = k as a 12-byte big-endian number
B            = SHA-256(blob[0:68+H]), 32 bytes
header JSON  = as v1: {"name", "type", "size", optional "note"}
```

- **Keys:** the link key (43 characters after `#k=`) locks nothing but the inner key. Every upload, also one that
  replaces a file behind the same link, makes a new random inner key and wrap IV. So no key and IV pair ever locks two
  different contents. A new try after a broken
  connection may send the same blob again only from the same bytes, held in memory; bytes read from the disk again get a
  new inner key.
- **Reader rules** (any failure = "wrong key or broken file"): magic; H in range; open the inner key, then the header;
  header is UTF-8 JSON with a whole number `size`, 0 to 2^53-1; the whole blob is exactly `68 + H + size + 16 * n` bytes (from
  `Content-Range` when read in parts): a cut or longer blob is refused before the first piece. A piece is used only
  after its tag was checked; its length comes from the locked `size`, never from what the server says. Pieces may be opened in any order.
- A file replaced while someone has it open: the next piece fails, the page says so and offers to open it again.
- What the server can still do: refuse, or give an older whole version of the same link (as with v1). It cannot change,
  move, cut or mix pieces, and learns nothing but the size.
- Which format a sender writes: v2 when the server's `whoami` lists `OPF2` in `file_formats`, else v1.
- The page gives the service worker (`/f/worker.js`) the inner key as a key object it cannot read out, never the link key.
- Vectors: `vectors/publish-blob-v2.json`. Python, Rust (tests only), the browser JS, the relay's page frame and the phone
  must all pass them.
- Challenge (Claude API credit, 25 Dec 2026): counter IVs, wrapping and splicing found fine; the retry rule, the `size` rule
  and the piece length rule came from it.

## 1b. Message envelope (workspaces and phones)

Ed25519 over the exact message bytes with a purpose tag: `msgsig.md` (vectors: `vectors/msgsig-v1.json`, Python,
Rust and the phone; includes the Wycheproof Ed25519 cases).
A person's Mac uses ECDSA P-256 (`sig_v` 2): msgsig.md "Version 2", vectors `vectors/msgsig-v2-p256.json`.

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
| relay workspace / phone token | `orn_` + 43 chars | relay admin / phone sign-in | SHA-256 hash only |
| app view token | `apv_` + 22 chars (16 bytes) | publish, per private app | SHA-256 hash only |
| webhook token | `whk_` + 22 chars | relay | SHA-256 hash only |
| allow token | `ora_` + 22 chars | the receiving workspace | not on the server; in both workspaces' `.orch/secrets/allows.json` |
| Mac token (ORCH-4450) | `mc_` + 43 chars (32 random bytes) | relay, at a Mac's sign-in | SHA-256 hash only |
| phone sign-in code (ORCH-6954) | `sc_` + 43 chars, 60 s, one use, only with its PKCE verifier | relay, after the person's password and code | SHA-256 hash only |
| admin token | 43 chars | install script | file `/etc/orch-{publish,relay}/admin-token`, 0600 |

- Tokens are compared in constant time. A token shown once is never shown again; lost → the admin makes a new one.
- On the workspace, tokens live only in `.orch/secrets/` (gitignored, see local-files.md). On the phone, in the iOS Keychain.
- Tokens never go into tickets, messages (except `allow_token`), logs or URLs, except the public `?token=` of private apps and webhooks.

## 4. A person's Mac (ORCH-4450)

Sealing and the key check between a workspace and a person's Mac: mac.md §1.

## 5. The encrypted copy of a workspace (ORCH-4876)

The sync add-on's daily copy into a folder the person picked. The folder's owner (a cloud drive) sees only sizes, times
and the workspace's folder name. Code: `workspace-addons/sync/src/orch_sync/safecopy.py`.

- Recovery code: 20 random bytes as base32, 8 groups of 4. The workspace keeps it in `.orch/secrets/sync-copy.json`; the
  person writes it down. Lost code and lost workspace = the copy can't be read. No rotation in the prototype.
  A key file that is there but damaged is never replaced by itself: status says `key_damaged` and names the way on.
  Only choosing the folder again (`copy on`) starts a new copy with a new code, in a folder of its own; the damaged
  file stays as `.orch/secrets/sync-copy.damaged-<time>.json` and the old copies still open with the old code (ORCH-5508).
- The dashboard shows the code only to the owner's own session (`POST /api/copy-code`, never stored, cached or logged;
  ORCH-5201). `orch sync act copy-code`, `copy-on`, `copy-off` and `copy-written` refuse a helper.
- Keys: HKDF-SHA256(code bytes, no salt, info `orch-sync-copy-v1`, 64 bytes). First 32: AES-256-GCM. Last 32: names.
- Every file in the folder: `"OSC1" | nonce, 12 random bytes | ciphertext+tag`. AAD = `"OSC1"` + the file's own name, so
  files can't be swapped or renamed.
- `parts/<first 2>/<name>`: at most 8 MiB of one file. `name` = HMAC-SHA256(names key, plain bytes), hex: the same
  content is stored once.
- `days/<YYYY-MM-DDTHHMMSSZ>.orchcopy`: zlib of the JSON `{"schema": "orch.sync-copy/1", "made_at", "workspace",
  "synced", "files": [[path in .orch, size, [part names]], ...], "notes"}`, written last. The newest 14 stay; parts no day needs are removed.
- `synced`: sync was on once in this workspace, so it may hold another computer's history lines; a restore then shows them
  as unverified, as before (history.md). Missing counts as true.
- `notes` (ORCH-6791): of orch's own notes in its home folder only what holds something back:
  `{"answers": {ticket: {key: note}}, "merges": [pull requests], "held": [pull requests]}` (`orch.startnote`,
  `_holds_back`). A restore writes them down before the first ticket is in place and drops any other kind of note, so a
  copy can never say that an answer counts. `null`: they could not be read, the restore says so. Missing (an older
  copy): it restores as before.
- A restore needs a workspace with no tickets; the unused starter task of `orch init` does not count and makes way. It then
  says what is not in the copy and must be set again (settings, logins and keys, a new encrypted copy) and, for a
  `synced` copy, that unproven history lines stay "not verified here".
- Files whose parts are not in the folder (gone, or a cloud drive still downloads them): the restore names them and asks;
  with a yes everything else comes back. `run/copy-missing.json` (`{"copy", "day", "files"}`) remembers them, and the same
  command run again brings only those that are back, never over a file that is here (ORCH-6912).
- In the copy: `ticket-counter.json`, `tickets/` (with files and evidence), `spaces/` (with the files of their to-dos; since
  ORCH-6583, a copy without them restores as before), `evidence/`, `chat/`, `run/own-lines/`. Never: `secrets/`, settings,
  links, files and folders named like a key (`.env`, `*.pem`, ...).
