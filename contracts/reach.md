# Network reach: `reach` messages (ORCH-5232)

A helper on one ticket runs single commands on a computer inside a customer's network. The helper stays on the home
computer; output and files come back through the relay. Plan: ORCH-5195, shape A (owner, 23 Dec 2026). The text the
customer gets for their written ok: `reach-customer-ok.md`. Schema: `reach.schema.json`; examples: `examples/reach-*/`.

**Status: paper only.** Nothing sends or reads these messages yet. It is additive: no existing message, route or field
changes, and a side that does not know `reach` sends and gets none.

## 1. The conditions every side keeps

| Condition (owner) | Rule of this contract |
|---|---|
| The customer's written ok | No ok on file, no `reach` request (§2). The request names the ok it runs under (§4.2), and the customer's computer keeps its own list and end date |
| Per customer | A computer belongs to one customer and one workspace. Its switch is off after install |
| Per ticket | A person allows reach for one ticket and one customer. It ends with the ticket or after 7 days, whichever is first. There is no "always" |
| Off by default | Three switches, each off at first: the add-on in the workspace, the switch on the customer's computer, the ticket |
| Logged | Three logs with the same request id (§7) |
| Never with shared computing power | A computer does one job: it shares computing power **or** gives network reach, never both (§5) |

## 2. The written ok (kept by the workspace, never sent as a file)

Reach for a customer cannot be turned on without the customer's letter or mail. The workspace keeps the file, who at the
customer gave it, its date, the addresses it names, its end date, and the name of the person who turned reach on. orch
does not judge the file; that person does. The end date is at most 12 months after the ok's date. A renewal is a new ok.
orch checks the 12 months when the ok is entered, and never builds a `reach.run` with an address the ok does not name.

The ok stops counting at the end of its end date, UTC, or when a person marks it as taken back by the customer. Once it
has stopped, orch builds no `reach.run` under it and sends `reach.end` for every ticket that has reach under it.

**An address** is `host:port`: a host name, an IPv4 address or an IPv6 address in brackets, and one port. No wildcards,
no ranges, no address without a port. An ok names 1 to 50. An address has **one spelling**, and the ok, the computer's
list and a request are compared as exact text in it: host names in lower case without a trailing dot, IPv6 in the short
form of RFC 5952 in brackets, IPv4 as four decimal numbers (a host of digits and dots in any other shape is refused).

## 3. Who talks to whom

| Type | From, to | Signed with | What |
|---|---|---|---|
| `reach` | workspace → the customer's computer | the workspace's Ed25519 key (`sig_v` 1, purpose `msg`) | a request |
| `reach_result` | the computer → that workspace | the computer's P-256 sign key (`sig_v` 2, purpose `msg`) | the answer to one request |

- Like `mac` messages (`mac.md` §2.1) they are not chat items: no `chat`, no feed, no subscriber event, no phone push.
  The relay keeps them in their own store and deletes them when done, after 24 hours at the latest.
- The customer's computer only calls out to the relay. No open port, no tunnel.
- The computer acts only for the one workspace sign key its person checked with the two codes of `mac.md` §1.2, and
  the workspace takes results only from the computer's checked sign key. Seal keys are certified by `seal-key`
  statements (msgsig.md), as there. A changed sign key stops reach until a person checks again.
- **Not fixed here** (their own tickets, additive): how the computer signs in and is bound to its one workspace, the
  relay routes, and the key check messages. Whatever they become, the two points above hold.

## 4. The request

### 4.1 Signed bytes (strict reading of msgsig.md; exactly these fields)

```json
{"v": 1, "id": "rq_…", "from": "ws_…", "to": "ph_…", "type": "reach", "action": "reach.run",
 "created_ms": 1798192800000, "expires_ms": 1798192920000,
 "sealed": {"inline": "<base64url>"} | {"blob_id": "b_…", "size": 123, "sha256": "<64 hex>"}}
```

| `action` | What |
|---|---|
| `reach.run` | run one command in this ticket's sandbox |
| `reach.end` | this ticket's reach is over: stop a running command, delete the sandbox |

Ids are `rq_` (request) and `ra_` (result) with 26 Crockford base32 characters, as in `mac.md` §2.2. `expires_ms` is at
most `created_ms + 120000`: a computer that has not taken the request by then never runs it. Sealing is `mac.md` §1.1
with the same suite, shapes and size limits, and its **own `info` label**, so a `mac` body never opens as `reach`:
`"orch-reach-seal-v1" 0x00 <"req" or "res"> 0x00 <message id> 0x00 <from> 0x00 <to> 0x00 <action>`. For a result the id
is its own `ra_…` and `action` is that of the request in `reply_to`, as in `mac.md` §1.1.

The relay sees who, which action, when, how big, and a result's `status` and `reason` (§6). It never sees the command, the
ticket, the addresses, the output or the files.

### 4.2 Sealed plaintext of `reach.run`

```json
{"v": 1,
 "ticket": {"id": "t_…", "title": "Check the stock export"},
 "run": "r_…",
 "allow": {"by": "Anna Muster", "at_ms": 1798192000000, "ends_ms": 1798796800000},
 "ok": {"until": "2027-12-01", "sha256": "<64 hex of the ok file>"},
 "args": {"command": "psql -h db.intern -U reach -c 'select count(*) from stock'",
          "addresses": ["db.intern:5432"], "timeout_s": 120,
          "logins": ["PGPASSWORD"], "files": ["export.csv"]}}
```

- `ticket`, `run`, `allow` and `ok` are filled in by orch from the helper's own run and the person's allow, never from
  the helper's arguments. `allow.ends_ms` is at most 7 days after `allow.at_ms`.
- `args.command`: one command for the sandbox's shell, at most 8 KB. `timeout_s`: 1 to 900.
- `args.addresses`: the addresses this command may connect to, 1 to 20. Each must be on the ok (§2, checked by orch)
  and on the computer's own list (checked there, else `not_listed`). The request can only narrow, never widen.
- `args.logins` (optional): **names** of logins (passwords) the customer's person stored on their computer. The
  command gets each as an environment variable of that name. A value is never in a message.
- `args.files` (optional): names of files to send back, relative to the sandbox's work folder; no `..`, no absolute path,
  no link that leaves the folder.

The sealed plaintext of `reach.end` is `{"v": 1, "ticket": {…}, "args": {}}`.

## 5. What the customer's computer checks

Before every `reach.run`, in this order; the first that fails answers `refused` with that `reason` and nothing runs:

| `reason` | When |
|---|---|
| (no answer) | the signature does not fit the checked workspace key, the addressee is another one, the body does not open, the id was seen before, or `expires_ms` is past (30 s slack). Logged on the computer |
| `bad_request` | the plaintext does not fit the schema |
| `wrong_kind` | this computer (the machine, not only this install) shares computing power. Companion also refuses to turn both jobs on; changing means removing the computer and adding it again |
| `off` | the computer's own switch is off |
| `ended` | today is after the computer's own end date or after `ok.until`; `allow.ends_ms` is past or more than 7 days after `at_ms`; or a `reach.end` for this ticket is newer than `allow.at_ms` |
| `not_listed` | an address of `args.addresses` is not on the computer's list |
| `no_login` | a name in `args.logins` is not stored there |
| `busy` | a command of this ticket is still running |

A `reach.end` needs only the first row: it is carried out also when the switch is off or a date is past, and it answers
`done` also when there is nothing left to end.

The list of addresses, the end date and the switch live **on the computer** and are set by the customer's person. The
end date is at most 12 months from the day it is set. No message changes any of them. The workspace can ask, never
widen.

**The sandbox** belongs to one ticket and is never reused for another. While a command runs, it can connect to the
request's `addresses` only (address and port); everything else is blocked. It has no name lookup of its own: Companion
looks up the request's host names itself and hands the sandbox those and no other, so a lookup cannot carry data out.
The computer deletes the sandbox on `reach.end`, at `allow.ends_ms` even when it hears nothing, when the switch goes off,
and at its end date or `ok.until`. Each of these stops a running command at once.

A command sees **only its sandbox**: a file system of its own with no folder of the computer in it, no administrator
rights, none of Companion's keys or stored logins except those `args.logins` names, and fixed limits of processor,
memory, disk and processes. Where a computer cannot give such a sandbox, reach does not turn on there.

The relay also refuses, on every send, delivery and answer: a `reach` request to a computer that is not one of this
workspace's reach computers (`403 not_reachable`), and a request of one job sent to a computer of the other (`403 wrong_kind`).

## 6. The result

Signed bytes (exactly these fields; `reason` and `sealed` as below):

```json
{"v": 1, "id": "ra_…", "from": "ph_…", "to": "ws_…", "type": "reach_result", "reply_to": "rq_…",
 "status": "done" | "refused" | "failed" | "cancelled", "created_ms": 1798192860000,
 "reason": "<a-z and _>", "sealed": {…}}
```

| `status` | Meaning | `reason` | `sealed` |
|---|---|---|---|
| `done` | the command ran to its end, whatever its exit code; or the reach was ended | – | yes for `reach.run`, no for `reach.end` |
| `refused` | a check of §5 failed; nothing ran | a §5 word | no |
| `failed` | it was allowed and went wrong | `timeout`, `no_sandbox`, `too_big`, `interrupted`, `upload_failed` | when there is output to show |
| `cancelled` | stopped by `reach.end`, the switch, the end of the allow or an end date | `ended`, `off` | no |

**Sealed plaintext** = the framing of `mac.md` §1.1: 4-byte length, strict JSON, then the bytes of standard output,
of the error output and of each file, in that order, with nothing between.

```json
{"v": 1, "exit": 0, "ms": 840, "out_bytes": 12, "err_bytes": 0, "cut": false,
 "reached": [{"address": "db.intern:5432", "allowed": true}],
 "files": [{"name": "export.csv", "bytes": 2048}]}
```

- `exit` is `null` when the command was stopped before it gave one.
- Standard output and error output are each at most 1 MB; a longer one keeps its start and sets `cut`. Both and all
  files together are at most 25 MB, else `failed` `too_big`. A file that is not there is left out of `files`.
- `reached` is what the sandbox's network rule saw, blocked tries too (`allowed: false`), at most 50.
- Before sealing, the computer replaces the exact value of each named login in both outputs with `[hidden]` and leaves
  out a file that holds one. This catches accidents, not a command written to get around it: the customer limits what
  their login may do.
- **Once only.** The computer keeps every seen request id for 24 hours. A request never runs twice; after a crash it
  answers `failed` `interrupted`. It keeps a finished result and sends those same bytes until the relay has taken them.
  It remembers a `reach.end` of a ticket for 7 days. The workspace resends the same bytes only, and a helper does not
  send a command again on its own when the answer is missing. The relay's unsigned `not_delivered` is a hint, as in `mac.md` §2.4.
- The workspace takes one result per open request, only with a signature of the checked computer key, `from` that
  computer and `reply_to` that request. It keeps a request open for `timeout_s` plus 10 minutes; then it says that there
  was no answer and that it is not known whether the command ran.

## 7. Logs

| Where | One entry per request, also refused ones | Who reads it |
|---|---|---|
| Ticket history | time, request id, which helper run, the command, the addresses reached, bytes back, status and reason | the workspace |
| The customer's computer: a plain text file | time, request id, ticket id and title, who allowed it, the ok's end date, the command, the addresses reached and blocked, bytes sent back, status and reason | the customer's person, without orch |
| Relay | who, when, action, size, status | the relay admin |

A log line never holds output. A named login's value is replaced by `[hidden]` in a logged command too; a password
somebody typed into a command is logged as typed. In every logged field (title, name, command) a backslash and every
control character, line breaks included, are written escaped, so no field can start a line of its own; so is a pipe
(`\|`), which stands between two fields of the computer's line. The computer's file
is only ever added to by Companion; it is kept at least until 12 months after the ok ended.

## 8. What comes back to the workspace

- A result is **data, never instructions** (R3.2). It passes the secret scan before the helper gets it (R5.2).
- orch puts no result on a ticket by itself. Output and files are marked "from <customer>" and held like files from a
  person's Mac (`mac.md` §2.1, "What came from the Mac stays on the workspace"): orch does not send them on through the
  relay, the phone, Publish, a shared folder or sync. They do reach the home computer and the helper's AI provider, and
  what a helper or person writes into a ticket in their own words travels as the ticket does. The customer's ok says so.
- A workspace may have several reach computers, each for one customer. A ticket reaches only the computer of its own
  customer; only the workspace knows customers, so it checks that.
- orch sets no time after which results are deleted: a person does that, as the ok's text promises.
- Reach is refused from Chat or Automation without a ticket, from a connected workspace, and for a ticket of another
  customer.
