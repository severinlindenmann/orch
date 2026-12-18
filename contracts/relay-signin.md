# Sign in with the relay (Login 3, ORCH-3033)

Plan: ORCH-3027 `login-plan-2026-12-04.md` parts 2.4 and 2.5 (owner-approved 4 Dec, look A). The relay is the
sign-in provider for the workspaces connected to it. It signs a person in itself (password + authenticator code,
or an outside account the admin turned on) and hands the workspace a short-lived, signed, one-time hand-over.
Same shape as OpenID Connect's authorization code flow with PKCE, smaller than a full provider.

Words (docs/wording.md, plan Q4): "Sign in with <relay name>", "People", "authenticator code", "recovery codes".

## Trust and checks (summary)

| Threat | Check |
|---|---|
| Open redirect / code sent to a stranger | The relay sends the browser back only to `return_to` of a flow the **workspace** made over its own token. `return_to` must be `<origin>/signin/relay/back` with no query or fragment, and `<origin>` must be `http(s)://127.0.0.1|localhost|[::1]:<port>` (this computer: a code sent there reaches the person's own computer, which lacks the starter's browser binding) or exactly the workspace's **dashboard address** the relay admin set (`https://…` only). Anything else: `409 no_address`. |
| Login CSRF / code injection | The workspace binds each flow to the starting browser (random value in an HttpOnly cookie, its hash kept with the flow) and to `state`; the callback needs both. The relay's own pages check `Origin` on every POST and bind the code step to the browser that passed the password step (cookie). |
| Code theft | The code works once, for 60 s, only for the workspace that made the flow, only with the PKCE `code_verifier` (S256). A wrong verifier burns the code. |
| Replay / mix-up | The hand-over carries `iss` (relay public origin), `aud` (workspace id), `nonce` (the workspace's), `exp` (60 s). The workspace checks all of them and the Ed25519 signature with the relay key it pinned on first use. |
| Identity switch | A person has a fixed id (`rp_…`). Names are labels. Outside accounts are tied by `(issuer, subject)` only, linked once on purpose by that person during setup; never by e-mail, no self sign-up. On the workspace a relay name that equals a password person's name or one of the owner's names at this computer is refused unless the relay right is `owner`. |
| Guessing | 5 wrong tries per person per 15 min, then a wait (the right password waits too; unknown names share the same answer and timing). 30 failures per address per hour. 60 flows per workspace per hour, 20 open at once. |
| Lockout by strangers (ORCH-3771) | Anyone can use up a person's 5 tries (no account needed, one flow is enough). A browser that fully signed that person in before holds an `orch_known` cookie (random, HttpOnly, `Path=/signin`, 90 days, a new value at every sign-in, forgotten at an admin Reset or Remove) and counts its own 5 tries per 15 min for that person, so it still gets in; its wrong tries count for the person too; the old value works 10 more minutes. Accepted risk: each known browser adds its own 5 tries (a password guess still needs the second step); someone who knows the password can still use up the second-step count; the address limit still applies to a known browser; a new browser (new computer, cleared cookies) still waits while someone keeps the person's count used up; the person then signs in from a browser that signed in before, or with an outside account. |
| One-click continue (ORCH-4249, owner decided 15 Dec: 7 days) | A web-app sign-in with a typed authenticator code on a computer that is not marked shared also sets `__Secure-orch_cont` (random, only its hash kept with the session; `Path=/signin`, HttpOnly, Secure, `SameSite=Lax` so a link from a dashboard carries it; the session cookie stays Strict). A workspace's sign-in page then shows "Continue as <name>" with the workspace name and its address, never sent by itself, only when: the session lives, an authenticator code was typed in it in the last 7 days (a step-up renews it with a new cookie), the flow goes back exactly to the workspace's https dashboard address (never 127.0.0.1), the flow has not passed the password step and the person has a right there. The click is a same-origin POST `/signin/<flow>/continue`; the hand-over's `amr` is `["web"]` (no `otp`: the code was typed in that browser up to 7 days before, not now). It ends with the session: sign-out, "Sign out on every browser" (`POST /app/signout-all`: every web-app browser of the person, and the person's `gen` goes up so every dashboard ends its relay sign-in at its next check), the admin's browser sign-out on People, an admin Reset or removal, or marking the computer shared. Accepted risk: a stolen continue cookie opens every dashboard of the person for up to 7 days without a code; the person or the admin ends it at once. Framing stays forbidden (`frame-ancestors 'none'`). |
| Removal, reset | `POST /v1/signin/check`: the workspace re-checks every relay session at most every 10 minutes on use; a removed person or right, or a Reset (higher `gen`), ends it. A workspace that cannot reach the relay keeps a relay session at most 24 h after its last good check. |

## Workspace API (workspace auth, see relay-api.md)

| Method | Path | Request | Response |
|---|---|---|---|
| POST | `/v1/signin/flows` | `{state, nonce, code_challenge, code_challenge_method: "S256", return_to}`; `state`, `nonce`: 22–128 of `[A-Za-z0-9_-]`; `code_challenge`: 43 of base64url | `201 {flow: "sf_…", url: "<public origin>/signin/sf_…", expires}` (10 min). `422 invalid` bad field; `409 no_address` origin not allowed (message names the admin page field); `429 rate_limited` |
| POST | `/v1/signin/exchange` | `{code, code_verifier}` | `200 {ticket: "<JSON text>", sig: "<base64url Ed25519 over the ticket bytes>", key: "<base64url public key>", handover: "sh_…"}` (`handover`, additive, ORCH-4249: an opaque id of this sign-in for `places`; the workspace keeps it with the relay session and never shows it). Any problem (unknown, used, expired, other workspace, wrong verifier): `400 invalid_grant`, and the code is spent |
| GET | `/v1/signin/key` | – | `{alg: "ed25519", public_key}` |
| POST | `/v1/signin/check` | `{people: ["rp_…", …]}` (1–50) | `200 {people: {"rp_…": {name, right, gen} \| null}}` (`null`: removed, or no right on this workspace). The workspace ends a relay session whose ticket `gen` is lower than the answer's `gen` (after a Reset the person is signed out everywhere) |
| POST | `/v1/signin/places` | `{handover: "sh_…"}` | `200 {items: [{id, name, icon, color, current, dashboard_url, online, last_seen, web_app}]}` (ORCH-4249): every workspace the person of that sign-in has a right on, sorted by name; `current: true` for the asking workspace; `dashboard_url` null when the admin set none; `online` = heard from in the last minutes. Never pins, local ports or rights of others. `403 handover_ended` when the hand-over is unknown, made for another workspace, older than 30 days, or its person was removed, reset (higher `gen`) or lost the right on the asking workspace: the workspace then drops its copy of the list. Ask at sign-in and with the 10-minute check, not per page view |

Ticket (the signed text, compact JSON, keys in this order):
`{"v":1,"iss":"<public origin>","aud":"ws_…","sub":"rp_…","name":"Anna","right":"owner"|"member","nonce":"…","iat":<unix>,"exp":<iat+60>,"amr":["pwd","otp"],"gen":<n>}`
(`gen`: the person's generation, raised by every admin Reset; see check).
(`amr` for an outside account: `["oidc:<provider id>"]` plus `"otp"` when the relay asked its own code; `["web"]` for one-click continue, ORCH-4249).

The relay's Ed25519 key is derived from its master key (`SHA-256("orch-relay signin v1" ‖ master key)` as seed), so
there is no new key file. The workspace pins the key on its first exchange (next to its relay settings) and refuses
a ticket signed by another key; connecting the relay again (`orch relay connect …`) clears the pin.

## Browser pages (relay public listener)

- `GET /login` (ORCH-4249): `303` to `/app#start`, the web app, whose home is "Your workspaces" (`GET /app/places`, web
  session: every workspace the person has a right on, with its dashboard address, `online`, pins, `local_port` and
  how many things need the person there when the web app may show it).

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

## Admin API (admin listener, `X-Orch-Admin`)

| Method | Path | Request | Response |
|---|---|---|---|
| GET | `/admin/api/people` | – | `[{id, name, email, created, set_up, workspaces: {ws: right}, links: [{provider, issuer}], phones: [ph_…]}]` |
| GET | `/admin/api/people?limit=&offset=&q=&state=&ws=` | – | One page (ORCH-3440, additive: only when `limit` is given; `limit` 1–100, `offset` from 0): `{items: [person], total, offset, limit, counts: {all, set_up, waiting}}`. `q` finds name or e-mail (any case; `%`, `_` and `\` are plain characters), `state` = `set_up` \| `waiting`, `ws` = people who can open that workspace. `counts` are under the same `q` and `ws`; `total` also under `state`. Sorted by name |
| GET | `/admin/api/people/<id>` | – | `200 {…person}` (additive, ORCH-3440) or `404` |
| POST | `/admin/api/people` | `{name, email?, workspaces: {ws_…: "owner"\|"member"}}`; `name`: 1–40 of `[A-Za-z0-9_.@ -]` after trim (what a workspace can show; else `422`) | `201 {…person, setup_url}` (once, 24 h) |
| PATCH | `/admin/api/people/<id>` | `{name?, email?, workspaces?, devices?: true\|false}` | `200 {…person}`. `devices` (ORCH-4504, default `true`, every person item carries it): off → their phones and browsers reach nothing and a web app sign-in is refused (`403`, error `devices_off`); a `person_devices` history line |
| POST | `/admin/api/people/<id>/reset` | – | `200 {…person, setup_url}`: password, authenticator and recovery codes are cleared |
| DELETE | `/admin/api/people/<id>` | – | `204`: the person, rights and links are removed, their phones are removed (as `DELETE /admin/api/phones/<id>`) and their browsers signed out |
| PUT | `/admin/api/phones/<id>/person` | `{person: "rp_…"}` | `200 {…phone}`. ORCH-4504: only for a phone without a person (paired before); `null`, another person for a phone that has one, or a browser → `422` |
| PUT | `/admin/api/workspaces/<id>/dashboard` | `{url: "https://…"\|null}` | `200 {…workspace}`: the dashboard address the relay may send people back to |
| GET | `/admin/api/signin/providers` | – | `[{id, name, issuer, second_factor}]` (never the secret) |

## Outside providers (settings, not code)

File `ORCH_RELAY_SIGNIN_PROVIDERS_FILE` (default `<data dir>/signin-providers.json`):
`[{"id": "entra", "name": "Microsoft", "issuer": "https://…", "client_id": "…", "client_secret_file": "/etc/orch-relay/entra.secret", "second_factor": false}]`.
The redirect address to register at the provider is `<public origin>/signin/oidc/back`. All OIDC checks (discovery,
signature, issuer, audience, expiry, nonce, state, PKCE, exact redirect) go through the `openidconnect` crate.
No Microsoft entry ships yet (plan 3.6).
