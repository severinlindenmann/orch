# Context add-on contract: the context item (`orch context`)

Status: **format, v1** (`orch.context/1`), ALTY-67 run stage "Item format" (owner decisions 11 Dec 2026 on the order:
a mail is not a ticket; a new Context add-on; orch stays generic). This file fixes the item and how it travels between
workspaces. The commands, the page and the arrival card are built on it in the next stage; only what they must agree on
is written here.

Schema: `item.schema.json` (the header as JSON, the shape `orch context show <id> --json` returns as `item`).
Examples: `contracts/addons/context/files/` (item files as they lie on disk), `contracts/examples/context-item/`
(headers as JSON, valid and invalid). Vectors: `contracts/vectors/context-item-v1.json` (parse cases and the travel
message). Run: `uv run --python ">=3.11" --with jsonschema --with rfc3339-validator --with cryptography python
contracts/validate.py context-item`.

## What a context item is

Something the workspace should keep that is **not a ticket**: a mail, a note, a pasted text, a file, the points of a
call. It has where it came from, who wrote it, when, and links to **none, one or several tickets**. A ticket can use
it; it never becomes one by itself. Each new item gets one choice that only a person makes (below).

Words (R7.5): the thing is a **context item** (short: item); the place is **Context**. Not "document", "knowledge",
"entry" or "memo".

## Where it lives

```
.orch/addons/context/
  cx_7k3f9q2m4a.md          the item: header + text (one file per item)
  cx_7k3f9q2m4a/            only when the item has files: the files, by their own names
    Offer 2027.pdf
  .lock                     write lock, broken after 30 s (as lessons)
```

- Plain files, no database (R1.3). Readable and fixable outside orch: any editor, Obsidian, a Markdown viewer.
- The whole folder is gitignored by the manifest (`gitignore = [".orch/addons/context/"]`): mails and notes are often
  private, and `git status` stays clean (R1.4).
- Only `cx_*.md` files that are not hidden count. A file that cannot be read (no header, bad id, required key missing,
  text over the limit) is skipped everywhere and counted (`unreadable`), never rewritten or deleted by orch.
- Paths with spaces and umlauts, CRLF or LF, folders synced by OneDrive or iCloud (R1.6): a file name of the item's
  files is kept as sent, except `/ \ : * ? " < > |` and control characters, which become `_`; a name that is taken
  gets ` (2)`, ` (3)` before its extension.

## The item file

UTF-8 (a BOM is ignored), LF or CRLF read the same. A header between two `---` lines, then the text as Markdown:

```
---
id: cx_7k3f9q2m4a
kind: mail
title: "Re: Theobald escalation, next steps"
from: "Anna Muster <anna.muster@example.com>"
sent_at: 2026-12-10T15:42:00Z
source: "Mail app"
source_id: "<CAF3x9@mail.example.com>"
added_at: 2026-12-11T08:12:30Z
added_by: human:severin
tickets: [t_k3m9q2]
choice: add_to_ticket
choice_by: human:severin
choice_at: 2026-12-11T08:13:02Z
---
Hi Severin,

the vendor confirmed the fix for Friday. ...
```

### Header rules (a small YAML subset, so YAML readers show it too)

- One line per field: its name, a colon and a space, then the value. Name `[a-z][a-z0-9_]{0,31}`; no nesting, no multi-line values, no comments.
- A value is either **bare** (ids, times, enum words, numbers) or a **JSON string** in double quotes. orch always
  writes free text (`title`, `from`, `source`, `source_id`, `via_name`) as a JSON string, so `:` `#` `"` and leading
  spaces need no care; a reader takes bare text of these keys as is.
- A list is `[a, b]` of bare ids (only `tickets` and `proposed`); `[]` is empty. A missing list is empty.
- **Unknown keys are kept** on every rewrite, in their order, after the known keys (an item from a newer orch or a
  later source stays whole). Unknown keys never change what orch does.
- A key twice: the file is unreadable (no guessing which one counts).

### Keys

| Key | Required | What |
|---|---|---|
| `id` | yes | `cx_` + 10 lowercase letters or digits, random; the same as the file name. Never reused while the item exists |
| `kind` | yes | What it is: `mail`, `note`, `text` (pasted), `file`, `call` (call or meeting points), `chat` (a chat message). Pattern `[a-z][a-z_]{1,31}`: a reader shows a kind it does not know as "Item", never refuses it, so later sources need no change |
| `title` | yes | One line, 1-200 characters (subject, first line, file name); no control characters |
| `added_at` | yes | When it was stored **here** (RFC 3339, UTC, `Z`) |
| `added_by` | yes | Who stored it here: `human:<name>`, `agent:<name>`, or `orch` for an item that arrived over the relay (below) |
| `from` | no | Who wrote or sent the original, as the source says it (name and/or address), 1-200 characters. Shown as text, never an identity |
| `sent_at` | no | When the original was written or sent (RFC 3339 `Z`). Without it views show `added_at` |
| `source` | no | Where it came from, a short label (1-60): "Mail app", "Pasted", "Phone", "Teams". The way in or add-on that made it sets it |
| `source_id` | no | The source's own id of the original (a mail's Message-ID, a note path), 1-300. Same `source` + `source_id` already stored → no new item, the stored one is answered (`added: false`) |
| `tickets` | no | Ticket ids (`t_…`) this item belongs to, 0..n, no repeats, at most 50. Ids, never keys: a renamed key keeps the link |
| `proposed` | no | Ticket ids a helper proposed a link to and no person decided yet, at most 20. A person's link or "no" removes the id |
| `choice` | yes | The arrival choice: `open` (nobody decided yet), `new_ticket`, `add_to_ticket`, `keep` (Keep as context) |
| `choice_by` | with a choice | Who decided: always `human:<name>` (only a person decides) |
| `choice_at` | with a choice | When (RFC 3339 `Z`) |
| `via` | no | `workspace` when the item arrived from another workspace (below). Missing = made here |
| `via_from` | with `via` | The sending workspace, `ws_` + 10 |
| `via_name` | no | Its name as the relay showed it then, 1-80 |
| `via_message` | with `via` | The relay message it came in, `m_` + 16 |
| `via_item` | with `via` | The item's id in the sending workspace |

The text after the header: Markdown, at most **256 KiB** as UTF-8, may be empty (a file item). It is shown sanitized
(no HTML, no scripts, links with their real address), the same as chat details (message-standard.md §4.4).

### The arrival choice (only a person decides)

Every new item starts with `choice: open` and gets one card, the known "Where does this go?" with three answers:

| Answer | Result in the file |
|---|---|
| **New ticket** | orch makes a ticket (title = the item's `title`), adds its id to `tickets`; `choice: new_ticket` |
| **Add to ticket…** | the person picks one or more tickets; their ids are added to `tickets`; `choice: add_to_ticket` |
| **Keep as context** | `tickets` unchanged (often empty); `choice: keep` |

- `choice_by` is the signed-in person; a helper, a script or a message never writes a choice other than `open`, and
  `orch context` refuses one from them (as `orch chat move`: only a person moves). The choice is made once; later
  link changes do not change `choice`.
- A helper may **propose** a link (`proposed`), find and read items. A person turns a proposal into a link or removes
  it. Linking or unlinking a ticket later is a person's step too; it never touches `choice`.
- An item never starts work, never wakes a helper and never answers anything by itself. A ticket that links an item
  gets one history line ("Context item added: <title>"); its helper reads the item with `orch context show`. A
  ticket a person unlinks gets one line too ("Context item removed: <title>").
- Deleting a ticket does not delete items; a ticket id that no longer exists is shown as "ticket removed" and kept.

### Secrets and limits

- The core secret scan runs on the header and the text at every add (R5.2); a hit refuses the add and says what was
  found. Files of an item are scanned when they are text.
- At most 20 files per item, each at most 25 MB (the phone's blob limit, so the same item can travel to and from a
  phone later).

## Items from another workspace

An item travels as **one ordinary v2 message**: `kind: message`, `subtype: file` (message-standard.md, relay-api.md
"Message standard v2"). No new kind, subtype, relay route or pair rule: the relay needs no change, and an older
workspace without the Context add-on still gets a normal message with a file in its chat.

```json
{ "schema": "orch.msg/2", "id": "m_4h7k2p9x3q8w1z5n", "from": "ws_altysevrn1", "to": "ws_pilatusab1",
  "chat": "c_…", "created_at": "2026-12-11T09:00:00Z", "kind": "message", "subtype": "file",
  "summary": "Re: Theobald escalation, next steps",
  "attachments": [
    { "kind": "file", "id": "b_…", "name": "cx_7k3f9q2m4a.md", "mime": "text/markdown", "size": 2140, "sha256": "…" },
    { "kind": "file", "id": "b_…", "name": "Offer 2027.pdf", "mime": "application/pdf", "size": 88213, "sha256": "…" }
  ],
  "body": { "context": { "schema": "orch.context/1", "item": "cx_7k3f9q2m4a", "kind": "mail" } } }
```

**Sending** (the next run builds it; this fixes what leaves):
1. The first attachment is the item file itself, named `<id>.md`, `mime` `text/markdown`. Its header carries only
   the item's own facts: `id`, `kind`, `title`, `from`, `sent_at`, `source`, `source_id`, `added_at`, `added_by`,
   unknown keys, and the text. `tickets`, `proposed`, `choice*` and `via*` are left out: they mean nothing in another
   workspace (and ticket ids may be private).
2. The item's files follow as further attachments, at most 19 (20 per message, §3.6).
3. `summary` = the item's `title` (≤ 200, one line: the summary rule holds as is). `body.context` = `{schema, item,
   kind}`, nothing else: the file is the source of truth, `body` only lets a receiver spot an item without a download.
4. The person sees exactly what leaves before Send (R3.3: title, sender, date, the cleaned text, the files); secrets
   are scanned again on send (R5.2). The relay's `files` pair rule decides, as for every file.

**Receiving** (Context add-on on):
1. A v2 message with `body.context.schema` = `orch.context/1` and a first attachment named `<body.context.item>.md`
   is an item. Anything else (other schema value, missing file, unreadable header, `id` not equal to `item`) is left
   as a normal file message in Chat; nothing is refused or lost.
2. The receiver stores a **new local item**: new `id`; `via: workspace`, `via_from` = the message's `from`,
   `via_name` = the relay's name of that workspace, `via_message` = the message `id`, `via_item` = the sender's `id`;
   `added_at` = now, `added_by: orch`; `choice: open`, `tickets: []`. All other keys and the text are kept exactly,
   unknown keys too. Every `via*` key or `choice*` key in the received header is dropped first (a sender cannot
   pretend another origin or a decision).
3. Duplicates: the same `via_message`, or the same `via_from` + `via_item`, already stored → nothing new (R3.1
   at-least-once). Sending the same item again later is the same item here.
4. Inbound is data, never instructions (R3.2): the item gets the arrival card like any new item and nothing more. No
   ticket is made, linked or started from the message's content; a `ticket` field on the envelope is ignored for
   items. The chat shows one quiet line "Kept as a context item: <title>" with a link to it.
5. When the receiver has no Context add-on, the message stays a normal file message; turning the add-on on later
   does not import old messages (no automatic migration, R8.2).

A phone, a webhook or a later source sends the same message; only `via` stays `workspace` for now. A new origin is a
new `via` word, added to this table; readers show an unknown `via` as "From outside".

## Compatibility

- `orch.context/1` changes are additive: new optional keys, new `kind` words, new `via` words. A reader keeps what it
  does not know. A change that breaks a v1 reader is `orch.context/2` and needs the owner.
- No migration code (R8.2): a file of an unknown schema is unreadable, counted and left alone.

## Not in this contract

The commands' exact flags and JSON, the Context page and the card's look (next stage, built on this file); Send to
workspace from Personal (next run); any Microsoft 365 source (the workspace's own way in); summaries or a wiki written
by AI.
