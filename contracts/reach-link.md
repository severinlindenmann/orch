# Network reach: how the computer and its workspace are linked (ORCH-5234)

`reach.md` says what a request and a result are. It leaves open how the computer in the customer's network joins its one
workspace, the relay's routes and the messages of the key check (its §3). They are here. Nothing in `reach.md` changes; a
relay or a workspace that does not know this file has none of these routes and sends nothing.

Schema of the new message: `reach-link.schema.json`; examples: `examples/reach-check/`.

## 1. Joining

1. A person in the workspace asks for a code: `POST /v1/reach/codes` →
   `201 {code: "rj_…", computer: "ph_…", expires}`. `computer` is the id the computer will have, so the workspace knows whose code
   it was. The code counts 30 minutes and once; the relay keeps only its hash. At most 5 are open and 50 computers joined per workspace.
2. The customer's person gives it on their computer. The computer makes its own keys and sends
   `POST /v1/reach/computer/join {code, name, sign_key, proof}`. `sign_key` is its 33-byte P-256 key, `proof` the signature of
   `"orch-reach-join" 0x00 <relay address> 0x00 <code> 0x00 <name>` by it. Answer:
   `201 {computer: "ph_…", token, workspace: {id, name, sign_key, seal}}`.

The computer now belongs to that workspace. It is no phone, no Mac and no person: its token opens `/v1/reach/computer/…`
and nothing else. A key that is already a Mac's or a reach computer's is refused (`403 wrong_kind`). **Joining alone allows
nothing:** neither side acts before the key check (§3), and the computer's switch is off.

It ends when either side removes it (`DELETE /v1/reach/computers/{id}`, `POST /v1/reach/computer/leave`), when the relay
admin does (`DELETE /admin/api/reach/{id}`), or with the workspace. What waits for it is deleted with it.

## 2. Routes

A workspace call carries the workspace's token as always. A computer's call carries `X-Orch-Computer`, its token and
`X-Orch-Mac-Sig` over exactly this call, as a Mac's does (`relay-api.md`, "A person's Mac"), each taken once within 60 s.

| Workspace | |
|---|---|
| `GET /v1/reach/computers` | its reach computers: `{items: [{id, name, sign_key, seal, added_at, last_seen, online, switch}]}`. `switch` is `{on, since}`, or `null` before the computer told it (§2.1) |
| `PUT /v1/reach/seal-key {envelope}` | its seal key's statement (`msgsig.md`), for its reach computers only |
| `POST /v1/reach/requests {envelope}` | a `reach` request, or its step of the key check. `201` queued, `200` the same bytes again, `409 replayed` other bytes with this id |
| `GET /v1/reach/results?wait=0..30` | results and key check steps until acked, and the relay's hints `{relay: true, reply_to, status: "not_delivered"}` |
| `POST /v1/reach/results/ack {ids}` | it has them; they and their files go |
| `POST /v1/reach/blobs`, `GET /v1/reach/blobs/{id}` | sealed files, as for a Mac |
| `GET /v1/reach/log` | the relay's log of this workspace (`reach.md` §7), the newest 200 |

| Computer (`/v1/reach/computer/…`) | |
|---|---|
| `GET place` | its workspace: id, name, sign key, seal key statement. It checks both; the relay's word is never enough |
| `PUT seal-key`, `POST blobs`, `GET blobs/{id}` | as above |
| `PUT switch {on: true \| false}` | whether network reach is on there (§2.1). `422` for anything else |
| `GET requests?wait=0..30` | what its workspace sent and nobody took, while `expires_ms` is not past |
| `POST ack {id}` | it has the request and it is not handed out again. `410` when it ran out before |
| `POST results {envelope}` | a `reach_result`, or its step of the key check. One result per request, else `409 no_request` |

The relay admin sees every reach computer and the whole log at `GET /admin/api/reach`.

Limits: commands count like a Mac's requests (30 a minute and 300 a day per computer); a `reach.end` never uses that up.
A computer's step of the key check has at most 1 KB; 20 a minute are taken and 20 may wait for the workspace, else `429`.
The log is kept for 400 days, longer than a written ok can last.

### 2.1 The switch, only to show it (ORCH-5235)

The computer tells the relay when its switch goes on or off, or its end date passes. `since` is the relay's time of the
last change it was told. A workspace shows both to its people and decides nothing by them: nobody signed them for the
workspace, and only the computer's own check (`reach.md` §5) counts. A side that does not know `switch` ignores it, and
an older relay answers the route with `404`, which the computer passes over.

## 3. The key check

The two codes of `mac.md` §1.2, with the same hashes, the customer's computer in the place of the Mac. The person there and
the person in the workspace compare them **over a way that is not the relay**, best by phone. The steps are one message type,
`reach_check`, signed by its sender and not sealed: none of the values is a secret.

| Step | From | `value` |
|---|---|---|
| `commit` | the computer | the commit |
| `nonce` | the workspace | `Nw` |
| `reveal` | the computer | `Nm` |

```json
{"v": 1, "id": "rk_…", "from": "ph_…", "to": "ws_…", "type": "reach_check", "round": "kr_…", "step": "commit",
 "value": "<base64url of 32 bytes>", "created_ms": 1798192800000}
```

The step of the workspace also has `expires_ms`, at most 2 minutes later. Then the workspace shows code A, the computer's
person types it and gets code B, and the person in the workspace types that. The rules of `mac.md` hold: one open round
per workspace, 10 minutes, at most 5 commits an hour, and a wrong code ends the round. A changed sign key on either side
stops reach until both check again.
