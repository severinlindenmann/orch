# Sign in with the relay (Login 3, ORCH-3033)

Plan: ORCH-3027 `login-plan-2026-12-04.md` parts 2.4 and 2.5 (owner-approved 4 Dec, look A). The relay is the
sign-in provider for the workspaces connected to it. It signs a person in itself (password + authenticator code,
or an outside account the admin turned on) and hands the workspace a short-lived, signed, one-time hand-over.
Same shape as OpenID Connect's authorization code flow with PKCE, smaller than a full provider.

Words (docs/wording.md, plan Q4): "Sign in with <relay name>", "People", "authenticator code", "recovery codes".

## Trust and checks (summary)

| Threat | Check |
|---|---|
| Open redirect / code sent to a stranger | The relay sends the browser back only to `return_to` of a flow the **workspace** made over its own token. `return_to` must be `<origin>/signin/relay/back` with no query or fragment, and `<origin>` must be `http(s)://127.0.0.1|localhost|[::1]:<port>` (this computer: a code sent there reaches the person's own computer, which lacks the starter's browser binding) or exactly one of the workspace's **dashboard addresses** the relay admin set (`https://…` only, port included; ORCH-4461: up to 5, no wildcards). Anything else: `409 no_address`. |
| Login CSRF / code injection | The workspace binds each flow to the starting browser (random value in an HttpOnly cookie, its hash kept with the flow) and to `state`; the callback needs both. The relay's own pages check `Origin` on every POST and bind the code step to the browser that passed the password step (cookie). |
| Code theft | The code works once, for 60 s, only for the workspace that made the flow, only with the PKCE `code_verifier` (S256). A wrong verifier burns the code. |
| Replay / mix-up | The hand-over carries `iss` (relay public origin), `aud` (workspace id), `nonce` (the workspace's), `exp` (60 s). The workspace checks all of them and the Ed25519 signature with the relay key it pinned on first use. |
| Identity switch | A person has a fixed id (`rp_…`). Names are labels. Outside accounts are tied by `(issuer, subject)` only, linked once on purpose by that person during setup; never by e-mail, no self sign-up. On the workspace a relay name that equals a password person's name or one of the owner's names at this computer is refused unless the relay right is `owner`. |
| Guessing | 5 wrong tries per person per 15 min, then a wait (the right password waits too; unknown names share the same answer and timing). 30 failures per address (IPv6: per /64) per hour. 60 flows per workspace per hour, 20 open at once. |
| Lockout by strangers (ORCH-3771) | Anyone can use up a person's 5 tries (no account needed, one flow is enough). A browser that fully signed that person in before holds an `orch_known` cookie (random, HttpOnly, `Path=/signin`, 90 days, a new value at every sign-in, forgotten at an admin Reset or Remove) and counts its own 5 tries per 15 min for that person, so it still gets in; its wrong tries count for the person too; the old value works 10 more minutes. Accepted risk: each known browser adds its own 5 tries (a password guess still needs the second step); someone who knows the password can still use up the second-step count; the address limit still applies to a known browser; a new browser (new computer, cleared cookies) still waits while someone keeps the person's count used up; the person then signs in from a browser that signed in before, or with an outside account. |
| One-click continue (ORCH-4249, owner decided 15 Dec: 7 days) | A web-app sign-in with a typed authenticator code on a computer that is not marked shared also sets `__Secure-orch_cont` (random, only its hash kept with the session; `Path=/signin`, HttpOnly, Secure, `SameSite=Lax` so a link from a dashboard carries it; the session cookie stays Strict). A workspace's sign-in page then shows "Continue as <name>" with the workspace name and its address, never sent by itself, only when: the session lives, an authenticator code was typed in it in the last 7 days (a step-up renews it with a new cookie), the flow goes back exactly to one of the workspace's https dashboard addresses (never 127.0.0.1), the flow has not passed the password step and the person has a right there. The click is a same-origin POST `/signin/<flow>/continue`; the hand-over's `amr` is `["web"]` (no `otp`: the code was typed in that browser up to 7 days before, not now). It ends with the session: sign-out, "Sign out on every browser" (`POST /app/signout-all`: every web-app browser of the person, and the person's `gen` goes up so every dashboard ends its relay sign-in at its next check), the admin's browser sign-out on People, an admin Reset or removal, or marking the computer shared. Accepted risk: a stolen continue cookie opens every dashboard of the person for up to 7 days without a code; the person or the admin ends it at once. Framing stays forbidden (`frame-ancestors 'none'`). |
| Removal, reset | `POST /v1/signin/check`: the workspace re-checks every relay session at most every 10 minutes on use; a removed person or right, or a Reset (higher `gen`), ends it. A workspace that cannot reach the relay keeps a relay session at most 24 h after its last good check. |

## Workspace API (workspace auth, see relay-api.md)

| Method | Path | Request | Response |
|---|---|---|---|
| POST | `/v1/signin/flows` | `{state, nonce, code_challenge, code_challenge_method: "S256", return_to}`; `state`, `nonce`: 22–128 of `[A-Za-z0-9_-]`; `code_challenge`: 43 of base64url | `201 {flow: "sf_…", url: "<public origin>/signin/sf_…", expires}` (10 min). `422 invalid` bad field; `409 no_address` origin not allowed (message names the admin page field); `429 rate_limited` |
| POST | `/v1/signin/exchange` | `{code, code_verifier}` | `200 {ticket: "<JSON text>", sig: "<base64url Ed25519 over the ticket bytes>", key: "<base64url public key>", handover: "sh_…"}` (`handover`, additive, ORCH-4249: an opaque id of this sign-in for `places`; the workspace keeps it with the relay session and never shows it). Any problem (unknown, used, expired, other workspace, wrong verifier): `400 invalid_grant`, and the code is spent |
| GET | `/v1/signin/key` | – | `{alg: "ed25519", public_key}` |
| POST | `/v1/signin/check` | `{people: ["rp_…", …]}` (1–50) | `200 {people: {"rp_…": {name, right, gen} \| null}}` (`null`: removed, or no right on this workspace). The workspace ends a relay session whose ticket `gen` is lower than the answer's `gen` (after a Reset the person is signed out everywhere) |
| POST | `/v1/signin/places` | `{handover: "sh_…"}` | `200 {items: [{id, name, icon, color, current, dashboard_url, online, last_seen, web_app, hidden}]}` (ORCH-4249): every workspace the person of that sign-in has a right on, sorted by name; `current: true` for the asking workspace; `dashboard_url` null when the admin set none; `online` = heard from in the last minutes. Never pins, local ports or rights of others. `403 handover_ended` when the hand-over is unknown, made for another workspace, older than 180 days (the longest a dashboard session lives; relays before ORCH-5435: 30 days), or its person was removed, reset (higher `gen`) or lost the right on the asking workspace: the workspace then drops its copy of the list. Ask at sign-in and with the 10-minute check, not per page view (and when the person opens the switcher and the copy is older than a minute) |
| POST | `/v1/signin/places/hidden` | `{handover: "sh_…", workspace: "ws_…", hidden: bool}` | `200 {id, hidden}` (ORCH-4525): hides `workspace` from, or shows it in, the lists of the person of that sign-in. `workspace` may be any the person has a right on, not only the asking one; else `404` (the same for one that does not exist). `403 handover_ended` as above. Setting the same value again changes nothing |

Ticket (the signed text, compact JSON, keys in this order):
`{"v":1,"iss":"<public origin>","aud":"ws_…","sub":"rp_…","name":"Anna","right":"owner"|"member","nonce":"…","iat":<unix>,"exp":<iat+60>,"amr":["pwd","otp"],"gen":<n>}`
(`gen`: the person's generation, raised by every admin Reset; see check).
(`amr` for an outside account: `["oidc:<provider id>"]` plus `"otp"` when the relay asked its own code; `["web"]` for one-click continue, ORCH-4249).

The relay's Ed25519 key is derived from its master key (`SHA-256("orch-relay signin v1" ‖ master key)` as seed), so
there is no new key file. The workspace pins the key on its first exchange (next to its relay settings) and refuses
a ticket signed by another key; connecting the relay again (`orch relay connect …`) clears the pin.

## Hidden workspaces (ORCH-4525)

A person can hide a workspace from their own list. The relay keeps it per person, so the switcher of every dashboard,
"Your workspaces" and the phone's Start tab show the same list; each item says `hidden: true | false`.

- **Display only.** Rights, sign-in, chats, questions, pushes and counts never look at it. A hidden workspace still opens.
- Set by the person only: their browser session, a live hand-over (a dashboard they are signed in to), their phone.
- The mark goes with the right, the person or the workspace. A right that stays when the admin edits the others keeps
  its mark; a right given again later starts as shown.
- An older relay sends no `hidden`: the client shows everything and does not offer Hide.

## Browser pages (relay public listener)

- `GET /login` (ORCH-4249): `303` to `/app#start`, the web app, whose home is "Your workspaces" (`GET /app/places`, web
  session: every workspace the person has a right on, with its dashboard address, `online`, pins, `local_port` and
  how many things need the person there when the web app may show it).
- `POST /app/places/hidden {workspace, hidden}` (ORCH-4525, web session and its browser checks): Hide and Show there;
  answers and refusals as `POST /v1/signin/places/hidden`.

- `GET /signin/<flow>`: "Sign in to <workspace name>" with the destination host shown, name + password, and one
  button per outside provider. `POST /signin/<flow>/password`, then `POST /signin/<flow>/code` (authenticator code
  or a recovery code). Success: `303` to `return_to?code=…&state=…`.
- `GET /signin/<flow>/with/<provider>` → the provider (its own state, nonce, PKCE); `GET /signin/oidc/back` →
  the linked person, then the relay's code step unless the provider is marked `second_factor: true`.
- The pages send `Referrer-Policy: same-origin` (so browsers send `Origin` on the form posts, which the relay
  checks exactly), no-store, and `frame-ancestors 'none'`.
- `GET /signin/setup` (token in the fragment): set a password (≥ 12 characters), scan the authenticator, type the
  first code, save ten recovery codes; then optionally "Also sign in with <provider>" (`POST /signin/setup/with/<provider>`, Origin checked and the
  15-minute setup cookie needed; links `(issuer, subject)`).
  When it loads, the page sends `{token, mark}` to `POST /signin/setup/start` (`mark`: 16 random bytes as hex, kept
  in the tab): the same link and mark get the same authenticator key, so a reload keeps the scanned entry good, and
  any other opener of the link gets another key.

**What the switches cover in "Your workspaces" (ORCH-4842).** `GET /app/places` lists every right by name and
dashboard address, whatever the switches say. `pins` (a file pin's link carries its key) and `local_port` are given
only for a workspace this browser reaches: its Web app switch on, no veto by the workspace, the person's `devices`
switch on, and neither side dropped the other (`DELETE /v1/phones/<id>`, relay-api.md). Otherwise the item has `pins: []` and `local_port: null`.

## A Mac signs in (ORCH-4450)

orch Companion on a person's Mac signs in with the same pages, as a **public client** with PKCE: it has no workspace
and no token yet. Routes, bodies and answers are in `relay-api.md` "A person's Mac" (`POST /v1/computer/signin`,
`POST /v1/computer/token`). This part says what is different from a workspace's flow.

| Part | Rule |
|---|---|
| Start | `POST /v1/computer/signin` with `code_challenge` (S256), `state`, the Mac's name, its sign key and a **proof** (the sign key signs `"orch-mac-signin" 0x00 <relay origin> 0x00 code_challenge 0x00 state`, msgsig.md "Version 2"). The relay keeps the flow (workspace `relay:mac`) and the key together, so a flow cannot carry a key the caller does not hold. 10 starts per address (IPv6: per /64) per hour, 500 open in all (a full list drops the oldest one of the network that holds the most, IPv6 per /48); a flow lives 10 minutes |
| Where it goes back | Always `orch-companion://signin/back?code=…&state=…`. The caller cannot choose it, so there is no `return_to` and no `no_address`. The page's `form-action` names the scheme `orch-companion:` (not an origin). Companion opens the address in an ephemeral `ASWebAuthenticationSession` (no cookies shared with Safari) with the callback scheme `orch-companion`, which hands the callback to that app only. A code taken from the address is useless without the verifier |
| The page | "Sign in to use <device name> with orch. Then you go back to orch Companion." Same name and password step and same guessing limits as every flow |
| The authenticator code is required | After the password the code step (authenticator or recovery code) always comes. The code must have been typed in this sign-in: `POST /v1/computer/token` accepts a code only when its `amr` holds `otp`, else `400 invalid_grant` |
| An outside account | Always followed by the relay's own code step, whatever the provider's `second_factor` says. A person with no authenticator set up sees the page "Set up your authenticator first" (`403`, "A Mac signs in only with a code from your authenticator app. Ask your relay admin for a new setup link.") and gets no code |
| Continue as | Never offered for a Mac (no one-click continue, whatever cookie the browser holds) |
| A right on a workspace | Not needed to sign in: the person's rights decide later what the Mac may be asked for (reach, relay-api.md) |
| The exchange | `POST /v1/computer/token {code, code_verifier}`. The code works once, for 60 s, only with the verifier; a wrong verifier burns it. Any problem with the code is `400 invalid_grant` |
| Refused after a good code | `403 devices_off` (the person's `devices` switch is off), `403 blocked` (the admin blocked this key), `409 other_person` (this key is signed in for another person: sign that person out on the Mac first). Nothing is stored then |
| Another person, after a sign-out | Once the Mac is signed out (by itself, by the admin, or because its person was reset), another person may sign in on it (ORCH-4851). The Mac gets a **new device id** and the other person's device is removed, so no tick and no key check carries over; Companion then forgets its ticks, checks and "Always" answers too |
| Signing in again | The same sign key of the same person keeps the device id, takes a new token and ends the old one, so earlier key checks stay valid. A block is never undone this way: a blocked key is refused until the admin unblocks it |
| Reset, removal | A Reset of the person (higher `gen`) or their removal ends the Mac's token at the next call; the person signs in again with the new password and code |

## Admin API (admin listener, `X-Orch-Admin`)

| Method | Path | Request | Response |
|---|---|---|---|
| GET | `/admin/api/people` | – | `[{id, name, email, created, set_up, workspaces: {ws: right}, links: [{provider, issuer}], phones: [ph_…], macs: [{id, name, last_seen, online, signed_in, fingerprint}], mac_blocks: [{key, name, fingerprint, at}]}]` (`macs` and `mac_blocks`: ORCH-4450, relay-api.md "A person's Mac"; `phones` never lists a Mac) |
| GET | `/admin/api/people?limit=&offset=&q=&state=&ws=` | – | One page (ORCH-3440, additive: only when `limit` is given; `limit` 1–100, `offset` from 0): `{items: [person], total, offset, limit, counts: {all, set_up, waiting}}`. `q` finds name or e-mail (any case; `%`, `_` and `\` are plain characters), `state` = `set_up` \| `waiting`, `ws` = people who can open that workspace. `counts` are under the same `q` and `ws`; `total` also under `state`. Sorted by name |
| GET | `/admin/api/people/<id>` | – | `200 {…person}` (additive, ORCH-3440) or `404` |
| POST | `/admin/api/people` | `{name, email?, workspaces: {ws_…: "owner"\|"member"}}`; `name`: 1–40 of `[A-Za-z0-9_.@ -]` after trim (what a workspace can show; else `422`) | `201 {…person, setup_url}` (once, 24 h) |
| PATCH | `/admin/api/people/<id>` | `{name?, email?, workspaces?, devices?: true\|false}` | `200 {…person}`. `devices` (ORCH-4504, default `true`, every person item carries it): off → their phones and browsers reach nothing and a web app sign-in is refused (`403`, error `devices_off`); their web app sessions (and with them one-click continue) end at once, and on again asks for a new sign-in (ORCH-4842); a `person_devices` history line |
| POST | `/admin/api/people/<id>/reset` | – | `200 {…person, setup_url}`: password, authenticator and recovery codes are cleared |
| DELETE | `/admin/api/people/<id>` | – | `204`: the person, rights and links are removed, their phones are removed (as `DELETE /admin/api/phones/<id>`) and their browsers signed out |
| PUT | `/admin/api/phones/<id>/person` | `{person: "rp_…"}` | `200 {…phone}`. ORCH-4504: only for a phone without a person (paired before); `null`, another person for a phone that has one, or a browser → `422` |
| PUT | `/admin/api/workspaces/<id>/dashboard` | `{url: "https://…"\|null}` or `{urls: ["https://…", …]}` (ORCH-4461) | `200 {…workspace}` with `dashboard_url` (the main one) and `dashboard_urls`: the dashboard addresses the relay may send people back to. `url` sets exactly one; `urls` sets the whole list (at most 5, the first is the main one, doubles dropped, `[]` clears). Both together, or one bad address: `422`, nothing stored |
| GET | `/admin/api/signin/providers` | – | `[{id, name, issuer, second_factor}]` (never the secret) |

## Outside providers (settings, not code)

File `ORCH_RELAY_SIGNIN_PROVIDERS_FILE` (default `<data dir>/signin-providers.json`):
`[{"id": "entra", "name": "Microsoft", "issuer": "https://…", "client_id": "…", "client_secret_file": "/etc/orch-relay/entra.secret", "second_factor": false}]`.
The redirect address to register at the provider is `<public origin>/signin/oidc/back`. All OIDC checks (discovery,
signature, issuer, audience, expiry, nonce, state, PKCE, exact redirect) go through the `openidconnect` crate.
No Microsoft entry ships yet (plan 3.6).
