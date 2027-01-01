# Shared MCP servers: calls through the relay (ORCH-5189)

**The relay's side is built**: the admin's sign-in and its renewal (ORCH-5190), the calls, the ticked tools and the log
(ORCH-5191; admin routes in `relay-api.md`). So is the workspace's (ORCH-5192, `workspace/src/orch/mcpshared.py`). This is the contract for ORCH-5190 to 5194, the plan the owner picked on ORCH-4623: the relay admin
signs in to an MCP server once with a team account, ticks tools and workspaces, and helpers in those workspaces use the
server through the relay. No workspace ever holds that sign-in.

Written against the official MCP documents of version **2026-07-28** (Streamable HTTP, Versioning, Multi Round-Trip
Requests, Tools, Authorization, Security Best Practices; read on 27 Dec 2026) and, for older servers and helper tools,
**2025-11-25**.

Schema: `mcp-shared.schema.json`. Examples: `examples/mcp-shared-refresh/`, `-request/`, `-answer/`, `-log/`. Vectors both
sides replay: `vectors/mcp-shared-v1.json`; `validate_mcp_shared.py` is a second reading of the rules that checks them.
T0: `… contracts/validate.py mcp-shared`.

    helper -> orch's door in the workspace -> relay -> the real server
              (key of this run)              (workspace's    (team sign-in, added
                                              relay key)      by the relay only)

Words: **real server** = the MCP server behind the relay. **Newer** = MCP 2026-07-28 and later, no sessions; **older** =
2025-11-25 and earlier, connects with `initialize`. **Ticked copy** = the tools the admin ticked, as they were then.

## 1. The refresh field

`GET /v1/refresh` gets one more field, beside `mcp` and never inside it (an older orch would take the entry for a normal
server and ask the person to sign in):

    "mcp_shared": {"<server>": {"label": "<text>"}}

- `<server>`: `^[a-z0-9_-]{1,64}$`. The relay saves no other name here. `label`: one line of 1 to 64 characters, shown as
  plain text.
- Holds exactly the servers ticked for this workspace; none = `{}`. A missing field (older relay) reads as `{}`. An entry
  that breaks the rules is left out by itself, unknown fields are ignored.
- **Never in it:** the server's address, the account, its tools, whether it is stopped or signed out, other workspaces.
- A tick or *Take away* raises `version` and sends the usual refresh-hint. The field only says what to show: whether a
  call passes is decided on the relay, on every call.
- What is no longer in it is gone in the workspace: no row, no address for the next helper run.
- **Name taken twice:** the shared server wins over an entry of the same name in `mcp`, over the workspace's own and over
  the server of an add-on. The relay refuses to save a second server of the name (`409 conflict`). The workspace's own
  sign-in for that name is never sent to the relay, and the Skills page says that the relay's server is used instead of
  the workspace's own.
- **A run keeps what a name meant when it started.** A shared server that is gone never turns into the workspace's own of
  that name, or the other way round, in the middle of a run: the helper reads `not_shared`.
- A relay passes nothing of this on to partner relays, phones or other people.

## 2. The route

`POST /v1/mcp/shared/<server>` with the workspace's existing relay key. One JSON-RPC message per call. The workspace takes
the relay's address from its own link, never from the refresh field or an answer, and follows no redirect.

| Request | Answer |
|---|---|
| `POST`, a request | `200`, `application/json` or `text/event-stream` (section 5) |
| `POST`, a notification | `202`, no body |
| `DELETE` with a session id (older servers) | `204` ended, `404` not a session of this workspace |
| `GET` and every other method | `405`, `Allow: POST, DELETE` |
| a `<server>` that breaks the name rule, anything after it | `404` |

The relay offers **no sign-in to workspaces** here: no `WWW-Authenticate`, no `/.well-known/` document about this route,
no page a workspace could send a person to. So nobody can reuse the admin's consent.

### 2.1 Headers the relay reads

`Authorization: Bearer <relay key>`, `X-Orch-Workspace`, `X-Orch-Version`, `Content-Type`, `Content-Length`, `Accept`,
`MCP-Protocol-Version`, `Mcp-Method`, `Mcp-Name`, `Mcp-Param-*`, `Mcp-Session-Id`. Everything else is ignored, also
`Last-Event-ID`, `Cookie` and an `Mcp-Param-*` the ticked copy does not mark. An `Origin` header: `403` (no browser calls
this). One of these headers twice: `400`. The workspace is the one the key belongs to: another id in `X-Orch-Workspace` is
`401`.

The door sends only these. It takes the `Mcp-*` ones from the helper and never the helper's `Authorization`, which is the
key of the run.

### 2.2 Headers the real server gets

Made anew for every call; **no header of the workspace is copied**:

| Header | From |
|---|---|
| `Content-Type`, `Accept`, `User-Agent: orch-relay` | fixed; no `Accept-Encoding`, and a packed answer counts as unreadable |
| the sign-in | the relay: `Authorization: Bearer …`, or the one header the admin set for a fixed key |
| `MCP-Protocol-Version` | the version the relay agreed on with the server |
| `Mcp-Method`, `Mcp-Name` (newer) | the message |
| `Mcp-Param-*` (newer) | the arguments, by the `x-mcp-header` marks of the **ticked copy** (section 4.3) |
| `Mcp-Session-Id` (older) | the server's own id, kept on the relay |

Nothing sent up names the workspace, its person, the run or the ticket.

### 2.3 Headers the workspace gets back

`Content-Type`, `Content-Length` or `Transfer-Encoding`, `Cache-Control: no-store`, `X-Accel-Buffering: no` on a stream,
`Mcp-Session-Id` (the relay's own, older servers) and `X-Orch-Call` (the call id, on every logged tool call; on a stream
it arrives with the first heartbeat, so a call cut later is found in both logs). **No header of the real server is
copied**: no `Set-Cookie`, `WWW-Authenticate`, `Location`.

## 3. What a helper can do

### 3.1 Order of the checks

The first that fails answers: method and path, the relay key, `Origin`, messages a minute (every request with a good key
counts, also one that cannot be read), length, one readable message, tool calls a minute, **the tick**, version and
headers, session, the MCP method, and for `tools/call`: the tool, stopped, signed in, calls at once, the log line.

Renewing and connecting take time, so tick, tool, stopped, address and sign-in are read **together, once more, right
before the first byte goes out** (changed: refused, nothing sent), and the tick, the tool and stopped again right before
the answer goes back.

"Not ticked for you", "no longer", and "no such server" are one and the same answer (`not_shared`).

### 3.2 Methods

| Method | Answer |
|---|---|
| `server/discover` (newer) | the relay's own: `supportedVersions: ["2026-07-28"]`, `capabilities: {"tools": {}}` |
| `initialize` (older) | the relay's own, same capabilities; the version asked for if it is `2025-11-25`, `2025-06-18` or `2025-03-26`, else `2025-11-25` |
| `notifications/initialized` | `202` |
| `ping` (older; the newer version has none) | `{}`, from the relay |
| `tools/list` | the ticked copy, whole, in name order; a `cursor` is refused (`-32602`) |
| `tools/call` | section 4 |
| `notifications/cancelled` | `202`; in a session it cuts the call of that id **of the same session**, else nothing |
| every other request | `-32601`; newer: with status `404`, as MCP says; older: with `200`, because there a `404` means "session over" |
| every other notification | `202`, dropped |

- The relay's own answers name the server as `{"name": "<server>", "version": "1"}` and hold no `instructions`: a text of
  the server reaches a helper only after the admin saw it. Newer: `resultType: "complete"`, `ttlMs: 0`,
  `cacheScope: "private"`.
- These answers also come while the server is stopped or signed out, so that the helper reads the reason when it calls.
- **A tool in the list** has `name`, `description` and `inputSchema`, nothing else: no `annotations` ("only reads" is the
  server's word; the portal shows it, a helper tool could trust it), no `icons`, `_meta`, `title`, `outputSchema`.
- **Cannot be ticked:** a name outside `^[A-Za-z0-9_./-]{1,128}$`, a tool made only for an app, and one whose
  `x-mcp-header` marks break the MCP rules. **Ticking:** the admin ticks a tool with the hash of the text the relay showed;
  when the server's text changed since, it is `409` and nothing is ticked. The relay compares the server's list with the
  ticked copy once a day and shows what is new, changed or gone; helpers get the ticked copy until the admin ticks again.
  At most 200 tools and 512 KB per server. Characters nobody can see (zero-width, direction marks, tag characters) are
  taken out of descriptions before the admin sees them; a tool that has them in an input's name or fixed value cannot be
  ticked. Small apps (ORCH-4670) do not work through the relay.

### 3.3 Newer and older

A request is **newer** when its `_meta` holds `io.modelcontextprotocol/protocolVersion`, or when `MCP-Protocol-Version`
names something else than `2025-11-25`, `2025-06-18` or `2025-03-26` and the method is not `initialize`. Everything else
is older.

The helper meets the kind of server it would meet without the relay:

- **Newer server:** newer requests are served without any state. An older helper tool may connect with `initialize` too;
  it gets no session id, and one it sends is ignored.
- **Older server:** only `initialize` starts. A newer request gets `400 older_protocol`, which is no MCP error on purpose:
  a tool that knows both goes on with `initialize`.
- A newer request must carry `io.modelcontextprotocol/protocolVersion` and `…/clientCapabilities` in `_meta` (else `400`,
  `-32602`), a version the relay knows (else `400`, `-32022` with `supported`), and the headers `MCP-Protocol-Version`,
  `Mcp-Method`, for a tool call `Mcp-Name` and the `Mcp-Param-*` of the ticked copy, equal to the message once decoded,
  numbers by their value (else `400`, `-32020`).

### 3.4 Sessions (older servers only)

- The answer to `initialize` carries `Mcp-Session-Id: mcs_` and 43 random base64url characters, made by the relay. One per
  `initialize`, so one per helper run. Every further message needs it: none `400 no_session`.
- It counts only for this workspace, this server and the sign-in it began with. Any other one is unknown: `404`, the same
  for ended, never made and another workspace's. The helper's tool then starts anew.
- The relay opens the real server's session with the first tool call and keeps that id to itself. No session there, no
  call: `unreachable`.
- Ended by `DELETE`, an hour without a message, *Take away*, *Stop for everyone*, *Sign out*, another account or address,
  a restart of the relay (kept in memory only), and by the real server's own `404`: that call is `maybe_done`, the next
  message gets the `404`. A workspace holds at most 32 per server; one more ends the one unused for longest.
- One session opens at most one at the real server, and its end is told there with `DELETE`, so none pile up on the team
  account.

## 4. A tool call

### 4.1 Passed on

The relay reads the message and writes a new one: an id of its own, `method`, and of `params` only `name` and `arguments`.
Its own `_meta` (newer) says version, client `orch-relay` and **no** capabilities. So dropped are `inputResponses`,
`requestState`, `task`, `progressToken`, trace fields and every unknown key. Arguments are data; the relay does not check
them against the tool's inputs. More than 64 levels deep counts as unreadable. A whole number that needs more than 64 bits
is refused (`400`, `-32602`): rounded it could name another thing.

### 4.2 Sent once

**The relay never sends a call a second time.** This also holds when the server says `401`: the relay renews the sign-in
and the helper reads `signin_renewed`. A renewal asked for by a `401` happens at most once a minute per server; a `401`
right after it means `signin_needed`, and the admin gets the notice. After any `401` the log says `unknown`: the call did
reach the server.

Renewal is one at a time per server and finishes without the helper. The new sign-in is kept only when nobody signed out
or changed the account or the address meanwhile.

A connection that was never made means "not done". Once the first byte of the call went out, every end without a readable
answer means "may have happened" (`maybe_done`): time, size, a lost connection, a `5xx`, a `4xx` without a JSON-RPC
message (but `401`, `403`), *Take away*, *Stop*, *Sign out*, a changed address, the workspace or the helper hanging up.
Hanging up cancels: the relay closes its connection to a newer server, and sends an older one `notifications/cancelled`
first.

### 4.3 `Mcp-Param-*`

For each property of the ticked `inputSchema` with `x-mcp-header`, reached through `properties` only, whose argument is a
text, a whole number or true/false: one header `Mcp-Param-<mark>`. Missing or `null`: none. A whole number there beyond
±(2^53 − 1): `400`, `-32602`. Written as it is when it is printable ASCII without a space at either end and does not start
with `=?`; else `=?base64?<base64 of UTF-8>?=`. The same for `Mcp-Name`. All of them together over 8 KB: `call_too_big`.

### 4.4 The answer

- Of a result only `content`, `structuredContent` and `isError` go on. `_meta`, and with it everything a server could use
  to look like the relay, is dropped, also `_meta` and `annotations` of each part of `content`. An unknown `resultType`
  counts as unreadable. A result with `isError: true` goes on as it is: code `null`, log `error`.
- **The sign-in is taken out** of every name and text, after reading the JSON and **before** anything is cut to length:
  every access token that may still be valid, also earlier ones, the renewal token, the client secret, the fixed key, each
  replaced by `[hidden]`, also in a number (a fixed key may be digits alone). A fixed key has at least 16 characters;
  an access token, a renewal token or a client secret under 8 is not kept, so hiding never makes an answer longer.
  The real server's session id goes the same way when it has 16 characters or more.
- **A question for the person** (`input_required`, or a request of an older server; its `ping` is answered) ends the call:
  `asks_person`.
- An error of the server becomes a tool error with its message, at most 2,000 characters. Its number and `data` are
  dropped.
- A whole number that needs more than 64 bits goes on as a text with all its digits.
- Progress, log lines and other messages of the server are dropped. Nothing of an answer is kept.

## 5. How the answer arrives

- When `Accept` names `text/event-stream`, the relay may answer with a stream, and does so at the latest after 15 seconds:
  `: waiting` as a heartbeat line every 15 seconds, then **one** event with the final message, then the end. No event ids.
- Otherwise one JSON message. A notification that was read is always `202`, also when nothing is done with it.
- **Which form an error has.** Before the caller is known and the message read: HTTP status and `{"error", "message"}`
  (`common.md`); so are `older_protocol`, `no_session` and a session that is over. Version and header failures are the
  `400` of 3.3. Everything else is a JSON-RPC message with `200`, but `404` for an unknown newer method:
  - for `tools/call` a tool error, because the model reads it: `isError: true`, one text, the code in `_meta`;
  - for any other request `{"code": 4000, "message": "<words>", "data": {…}}` (4000 is outside the numbers MCP keeps).

  Both, and every good tool answer, carry `"io.severin.orch/mcp-shared": {"call": "<id>" | null, "code": "<code>" |
  null}`, the tool ones in `_meta`, the others as `data`. Only the relay writes this key, so the door reads the outcome
  from it and never from the words.

### 5.1 HTTP errors

Only for a body `{"error", "message"}`. A body that is a JSON-RPC message is passed on with its status, whatever that is.

| Status | `error` | When | The door |
|---|---|---|---|
| 400 | `invalid` | not JSON, a list of messages, an odd id or one over 256 bytes, no tool name | passes it on |
| 400 | `older_protocol` | a newer request for an older server | passes it on |
| 400 | `no_session` | an older server, no session id | passes it on |
| 401 | `unauthorized`, `unlinked` | the relay key is wrong or stopped | `relay_key`; **never** a `401` to the helper: its tool would start a sign-in |
| 403 | `forbidden` | an `Origin` header | `relay_key` |
| 404 | `not_found` | a session that is over; an odd path | with a session id: passes it on; else `not_shared` |
| 405 | `not_allowed` | not `POST` or `DELETE` | passes it on |
| 408 | `too_slow` | the body did not arrive within 30 seconds; the connection is closed | `call_too_big` |
| 411 | `length_required` | no `Content-Length` | cannot happen |
| 413 | `too_large` | more than 1 MB, said before the body is read; more than 100,000 values | `call_too_big` |
| 429 | `rate_limited` | more than 300 messages in a minute, said before the body is read | `rate_limited` |
| 5xx | any | the relay broke | `maybe_done` |

### 5.2 The words

`{server}` is the name from the address, `{tool}` the tool, `{text}` the server's message, `{kinds}` what the scan found.
Log: what both logs say (section 7).

| Code | From | Log | The helper reads |
|---|---|---|---|
| `not_shared` | relay | refused | {server} is not shared with this workspace. Go on without it. |
| `tool_off` | relay | refused | The relay admin has not allowed this tool of {server}. Use another one or go on without it. |
| `stopped` | relay | refused | The relay admin stopped {server} for everyone. Go on without it. |
| `signin_needed` | relay | refused | The relay admin must sign in to {server} again. Go on without it. |
| `signin_renewed` | relay | unknown | {server} did not accept this call, and its sign-in was renewed just now. Check that nothing happened, then call the tool again. |
| `rate_limited` | relay | refused | This workspace made too many calls in a minute. Wait a minute, then call the tool again. |
| `busy` | relay | refused | Too many calls to shared tools are running. Wait a moment, then call the tool again. |
| `call_too_big` | both | refused | This call is too big for the relay. Send less. |
| `not_logged` | relay | refused | The relay could not write down this call, so it did not make it. Try again later. |
| `unreachable` | relay | refused | The relay can't reach {server} right now. Try again later. |
| `account_refused` | relay | error | {server} refused this: the team account may not do it. Do not try again. |
| `asks_person` | relay | unknown | {server} asks something only a person can answer, and that does not pass through the relay. Do not repeat this call; go on without it. |
| `server_error` | relay | error | {server} answered with an error: {text} |
| `answer_too_big` | relay | unknown | The answer of {server} is too big for the relay. It may already have happened; check before you repeat it, and ask for less. |
| `maybe_done` | both | unknown | The call to {server} was cut before its answer arrived. It may already have happened; check before you repeat it. |
| `secret_found` | door | refused | orch did not send this call: its arguments hold a secret ({kinds}). Leave it out and call the tool again. |
| `blocked_here` | door | refused | The tool {tool} of {server} is blocked for helpers in this workspace. |
| `relay_key` | door | refused | The relay did not accept this workspace. A person must look at the relay connection. Go on without {server}. |
| `relay_away` | door | refused | orch can't reach the relay right now. Go on without {server} or try again later. |

`account_refused` = the server's `403`. A redirect is not followed and is `server_error` with
`it moved to another address`. No text the relay writes itself holds a sign-in, an address, a query or the name of another
workspace; `{text}` is the server's, with only the sign-in taken out.

## 6. Limits (first values)

| What | Value | Over it |
|---|---|---|
| one call, as sent by the workspace | 1 MB (1,048,576 bytes) | `413` |
| one answer, every byte read from the server | 16 MB (16,777,216 bytes) | cut, `answer_too_big` |
| one tool call, from arriving to its answer, renewal and connecting included | 5 minutes; progress does not extend it | cut, `maybe_done` |
| tool calls at once; one whose helper hung up counts until the server's session it was opening is there or given up | 4 per workspace, 16 per relay | `busy`, nothing waits in line |
| tool calls a minute | 60 per workspace, over all servers | `rate_limited` |
| messages of every kind a minute | 300 per workspace | `429` |
| the body of a message arrives | within 30 seconds | `408`, the connection is closed |
| handing the answer to the workspace | 60 seconds; the call keeps its place among those at once until then | cut, the answer is dropped |
| values in one message or answer (texts, numbers, yes/no, empty ones, lists and objects, not the names in objects) | 100,000 | message: `413`; answer: `answer_too_big` |
| sessions of older servers | 32 per workspace and server, 1 hour unused | the one unused for longest ends |

"1 MB" is still allowed, one byte more is not. No database lock is held while the relay waits. The door measures the call
before it sends it. Addresses: https and public only, looked up and pinned for each connection, no redirect (as the
relay's push, `subs_push.rs`), also for every address of the sign-in. HTTP/1.1 only: HTTP/2 would send
the headers of a call before the last check of what is allowed.

## 7. The two logs

**Relay**, one line per tool call of a known workspace, kept 90 days: `{call, at, workspace, server, tool, result, code,
ms, sent, received, args, count}`.
- `call`: `mc_` and 16 of `a-z0-9`, made by the relay. `result`: `started` is written **before** the call goes out (cannot
  write: `not_logged`, no call), then `ok`, `error`, `refused` (it was not sent) or `unknown` (it may have happened). A
  line still `started` when the relay starts becomes `unknown`.
- Only a tool call that could be read and fits the protocol gets a line: the `400`, `404`, `408`, `411` and `413` of
  section 5 and a message with a wrong version or header get none; nothing went out.
- `server` and `tool` are written only when they are ticked for this workspace, else `(not shared)` and `(not allowed)`: a
  helper chooses those texts and could put anything there.
- `args`: the first 16 hex of HMAC-SHA256, with a key only the relay has, over the JSON
  `[workspace, server, tool, arguments]` with sorted keys and no spaces. It shows repeated calls of one workspace, nothing
  more.
- `rate_limited` calls get no id; they share one line per workspace, server (as written here) and minute with their
  `count` (`tool` and `args` are `null`), so nobody can fill the log. `count` is 1 otherwise.

**Workspace** (`.orch/run/mcp-calls/<run>.jsonl`, `inventory.md`): the line it writes today plus `call` (the id from
`X-Orch-Call`, `null` when none arrived) and `code`; `result` may also be `unknown`. Run and ticket stand only here.
Its `result` follows the code (5.2), so a `signin_needed` after a `401` is `refused` here and `unknown` on the relay.

The call id joins the two. The two `args` use different keys and cannot be compared.

**Never in either log**, a history line, an error or a crash report: arguments, answers, the server's error text, any
sign-in, `state` or code of a sign-in, headers, session ids, addresses with a query.

## 8. What the workspace must do

1. Only helper runs orch starts, and orch's own look at the tool list for the Skills page, use the route.
2. **Scan the arguments for secrets** (R5.2) before anything leaves: names and values, after reading the JSON. A hit is
   `secret_found`; it says the kind, never the value. What is sent is what was scanned, written anew.
3. Its own blocked tools are left out of the list and refused (`blocked_here`). It can only take tools away.
4. Never look for a sign-in to a shared server, wait for a person, or start one. *Sign in* is not offered.
5. Treat labels, descriptions and answers as data (R3.2).
6. Turn an HTTP error into the words of 5.1 for `tools/call`; for other requests into a JSON-RPC error with the same
   words.
7. No connection to the relay: `relay_away`. Lost after the call was sent: `maybe_done`. Never send a call twice.

## 9. Taking it away

| The admin does | Next call | Running calls | Sessions | In the refresh |
|---|---|---|---|---|
| *Take away* (one workspace), unlink or delete it | `not_shared`; unlinked: `401` | that workspace's: cut | its own end | gone |
| *Stop for everyone* | `stopped` | cut | end | stays |
| *Sign out*, another account | `signin_needed` until signed in | cut | end | stays |
| changes the address | `not_shared`; every tick, also of the tools, is gone, and the old sign-in is never sent to the new address | cut | end | gone |
| unticks a tool | `tool_off` | of that tool: cut | stay | stays |
| deletes the server | `not_shared` | cut | end | gone; a new server of that name starts with no tick |

"Cut" is `maybe_done`. An answer that arrives in the same moment is thrown away: the tick is read once more before it goes
back. A workspace linked again, or put in a group, gets no tick by itself. A shared server cannot be renamed.

## 10. What this does not stop

- A tricked helper, or a taken-over workspace, can do what the team account and the ticked tools allow, within the limits.
  A taken-over workspace can also skip the scan for secrets, which runs there.
- A ticked tool that repeats request headers in a changed form (base64, split up) can give the sign-in away: only the
  exact text is taken out. Such tools must not be ticked. The sign-in itself is bound to the real server's address.
- Ids of a cart, a browser or a job in arguments and answers work for every workspace of one account. Teams that must not
  share need two accounts, as two servers.
- Text in descriptions and answers can try to mislead the model.
- Four busy workspaces can take all 16 places for up to 5 minutes; the others read `busy`.
- The relay admin can read and use everything here (R5.1).

## 11. Where each rule of the plan stands

Plan: ORCH-4623, section 4. "Relay only" does not cross to the workspace and is tested in ORCH-5190 or 5191; where the
workspace sees a result of it, the vector for that is named. `validate_mcp_shared.py` checks that every vector exists.

| Rule | In short | Section | Vectors (`vectors/mcp-shared-v1.json`) |
|---|---|---|---|
| S1 | no sign-in offered to workspaces | 2 | `no-origin`, `get-is-refused` |
| S2 | return page parks the answer | relay only | none |
| S3 | which client is used | relay only | none |
| S4 | bound to name and address | 3.1, 9 | `signed-out`, `after-new-address`, `new-address-before-it-is-sent` |
| S5 | renewal | 4.2 | `answer-401-renewed`, `answer-401-again` |
| W1 | tick checked on every call, twice | 3.1, 9 | `not-ticked`, `taken-away-*`, `key-of-another-workspace` |
| W2 | only a tick gives access | 1, 9 | `not-ticked`, `refresh-none`, `after-link-again` |
| W3 | two teams, two accounts | 10 | none: advice |
| W4 | a name is taken once | 1 | `refresh-shared-wins`, `door-name-changed-in-a-run` |
| T1 | list from the ticked copy | 3.2 | `list-newer`, `list-older`, `discover`, `initialize-newer-server` |
| T2 | unticked tool refused | 3.2, 5.2 | `tool-not-ticked` |
| T3 | a workspace blocks more | 8 | `door-blocked` |
| T4 | "only reads" never trusted | 3.2 | `list-newer` |
| P1 | allowed methods | 3.2 | `ping-older`, `ping-newer`, `resources-newer`, `resources-older`, `batch` |
| P2 | questions to the person | 4.1, 4.4 | `call-drops-extras`, `answer-asks`, `answer-older-asks` |
| P3 | sessions | 3.4 | `session-*` |
| P4 | handles | 10 | none: cannot be seen |
| P5 | message and headers made anew | 2.2, 4.1, 4.3, 4.4 | `answer-repeats-the-sign-in`, `answer-part-plays-relay`, `call-newer`, `call-drops-extras`, `call-older`, `header-mismatch`, `param-*` |
| P6 | heartbeat, one answer | 5 | `answer-progress-dropped`, `stream-*` |
| N1 | public https, no redirect | 6 | `answer-redirect` |
| N2 | limits | 6 | `limit-*` |
| N3 | never sent again | 4.2 | `answer-5xx`, `answer-lost`, `answer-too-big`, `answer-401-renewed` |
| L1 | one line per call, no contents | 7 | `log-*`, `cannot-log` |
| L2 | the call id joins the logs | 7 | `log-*`, `args-*` |
| L3 | arguments scanned | 8 | `door-secret` |
| R1 | take away, stop, sign out | 9 | `taken-away-while-running`, `stopped`, `signed-out`, `after-*` |

## 12. Open points

Not decided here. The contract takes the careful side until someone does.

1. **Repeat after a `401`.** The plan says a call that may have reached the server is never sent again, so the helper
   checks and repeats it itself (4.2). A `401` nearly always means "not done"; the relay could repeat it once.
2. **"Needs a newer orch" in the portal.** `X-Orch-Version` may read `develop b2f532fb`, which does not say whether that
   orch knows the field. A small header on the refresh call could.
3. **Numbers the plan does not have:** 300 messages a minute, 32 sessions, 1 hour, 8 KB of `Mcp-Param-*`, 64 levels,
   100,000 values, 30 and 60 seconds, 16 characters for a fixed key, 8 for other secrets, 256 bytes
   for an id.
4. Large whole numbers: decided in ORCH-5191 (4.1, 4.4; vectors `number-beyond-64-bits`,
   `answer-number-beyond-64-bits`).
5. **Tools that repeat request headers.** Should the portal test for it before a tool can be ticked?
6. **`title` and `outputSchema`** are left out of the list, as the plan names only name, description and inputs. Some
   helper tools show a nicer name with `title`.
7. **A stopped server** stays in the workspace's list, so the helper learns why. The other way: it disappears.
8. The address checks: decided in ORCH-5190 and 5191, the relay has its own way out for these servers (`mcpnet.rs`).
