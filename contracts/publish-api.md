# orch-publish API (v1)

Base: `https://publish.severin.io` (reverse proxy → `<private-network IP>:8102`). JSON in, JSON out.
Times, IDs, errors and lists follow `common.md`.

**Workspace auth** (all `/v1/` routes): two headers.

```
X-Orch-Workspace: ws_pilatus001
Authorization: Bearer orp_<43 chars>
```

Wrong or missing → `401`. Right token but no right for this action → `403`. A workspace only sees and changes its own files and apps (others → `404`).
Rights per workspace (set by the admin): `files` (temporary files), `apps` (temporary apps), `permanent` (may make files and apps permanent), `public` (may make apps with `reach = "public"` and `auth = false`, i.e. open on the internet; without it such apps are refused. Private-network apps without auth need no extra right), `raw` (may make plain download links, ORCH-5069; additive, absent = off, and taking it away stops the workspace's plain links at once).

## Workspace API

| Method | Path | Request | Response |
|---|---|---|---|
| GET | `/v1/whoami` | – | `{id, name, description, tags, icon, color, look_by, show_on_shared_pages, link_previews, rights, pending, max_file_mb, default_days, max_days}` (look fields: look.md). `file_formats` (ORCH-5321, additive): the blob formats the server takes, `["OPF1", "OPF2"]`; absent = `OPF1` only. `raw_max_mb` and `raw_max_hours` (ORCH-5069, additive): the limits of plain download links; a server without them cannot make any. `pending` = `{description: string\|null, tags: [..]\|null, at, rev}` or `null`. `own_domains` (ORCH-3268, additive): `null` while the server has own domains off, else `{records: [{type: "A"\|"AAAA", value}], cname}`: where a domain's DNS must point (the server's addresses, or a CNAME to `cname`) |
| PATCH | `/v1/me` | `{description?: string ≤ 280, tags?: [string ≤ 24, ≤ 8 items]}` (at least one; tags are trimmed) | `202 {…whoami, status: "pending"}`. Only a proposal: the owner must approve it in the admin panel, until then the old values stay in effect. One pending change per workspace; a new one replaces it. `description`: one line of plain text (Unicode categories L, M, N, P, S, Zs; NFC-normalised; no Default_Ignorable_Code_Point characters or U+2800; at most 2 combining marks in a row); tags lowercase `[a-z0-9-]` 1–24 chars. Admin-set values follow the same rules. Guarded write: only while the calling token is current, else `401`. Bad input → `422 invalid` |
| PATCH | `/v1/me` (look) | `{icon?: <id>\|null, color?: <token>\|null, show_on_shared_pages?: bool, link_previews?: bool}` (at least one; look.schema.json `publish_me_patch`) | `200 {…whoami}`. Applied at once, not pending; `icon`/`color` set `look_by = workspace`. `show_on_shared_pages` (default `true`): whether shared file pages show the workspace name and icon. `link_previews` (default `true`, ORCH-4629): whether chats may show previews of its links; off removes the existing ones at once and refuses new ones ("Chat preview cards" below). Rules as in relay-api.md `PATCH /v1/me` (look): one bad value → `422`, nothing stored; not mixed with `description`/`tags` |
| POST | `/v1/files?days=7` or `?permanent=1` | body = encrypted blob (`application/octet-stream`, crypto.md) | `201 {id, url, size, expires_at\|null}`. `url` has no key; the CLI adds `#k=<key>`. `days` 1–90, default 7 |
| POST | `/v1/files/raw?name=book.pdf&hours=24` | body = the file as it is, **not encrypted**; `Content-Length` needed (`411` without) | `201 {id, raw: true, name, url, size, expires_at}`: a plain download link (ORCH-5069), `url` = `<public URL>/d/<id>/<name, percent-encoded>`. `hours` 1–168, default 24, counted from the end of the upload; never permanent. Up to `raw_max_mb` (200 MB, else `413`), streamed to the disk; the announced size holds its place in the quota while it comes in (`507`). `name`: 1–200 bytes of plain NFC text, no `/`, `\`, leading dot or space at an end (`422`). Needs the `raw` right (`403`). `PATCH`, `PUT` and the preview calls of `/v1/files/<id>` answer `409 conflict` for it; `DELETE` stops it |
| GET | `/v1/files` | – | list of `{id, size, created_at, expires_at, preview: <kind>\|null}` (`preview`: ORCH-4629, additive); `stored: local\|s3` (ORCH-4026, additive) only while the server keeps big files in S3; a plain download link has `raw: true, name, url` (ORCH-5069, additive) |
| DELETE | `/v1/files/<id>` | – | `204` |
| PATCH | `/v1/files/<id>` | `{days}` (1–90) | `200 {id, expires_at\|null}`. New expiry = now + days, never earlier than the current one; a permanent file stays permanent. May be repeated without end, also without the `permanent` right (intended). Needs the `files` right. An expired file → `410` (never revived); other workspace's file → `404`. Bad `days` → `422` |
| PUT | `/v1/files/<id>` | body = encrypted blob (as POST) | `200 {id, url, size, expires_at\|null}`. Swaps the blob behind the same id and expiry (same format check and size cap) and removes its chat preview: that one showed the old content. Needs the `files` right. Expired → `410`; other workspace's file → `404` |
| GET | `/v1/preview-frame` (`?mosaic=1`) | – | `{look, png}`: the workspace's 1200x630 frame (base64 PNG) with a see-through window (x 40, y 44, 1120 x 542) that the sender lays over a picture, and the look (name, icon, colour) it was drawn with. Needs the `files` right |
| PUT | `/v1/files/<id>/preview` | `{kind, text?, image?, look?}` (unknown fields refused; `look` from the frame, needed with `image`) | `200 {id, kind, title, text\|null, image: bool}`. NOT encrypted, see "Chat preview cards". Needs the `files` right. Other workspace's file → `404`; expired → `410`; `link_previews` off, or a `look` that is no longer the workspace's → `409 conflict`; bad value → `422` |
| DELETE | `/v1/files/<id>/preview` | – | `204`, also when there is none; the link stays. Other workspace's file → `404` |
| PUT | `/v1/apps/<name>?days=7` or `?permanent=1` | body = `.tar.gz` of the app folder (has `app.toml`), max 100 MB | `200 {name, url, stable_url\|null, status, expires_at\|null, view_token\|null}` (`url` on the private-network address when `reach = "private"`, `https://<host>` when the operator gave the app its own host name; `stable_url` see `GET /v1/apps`). Runs `test`, starts, checks `health`. On failure the old version keeps running: `422 test_failed\|health_failed` with `output`. A redeploy keeps the existing `view_token` unless `?new_token=1`. One deploy per workspace at a time: a second while one is still running → `429 rate_limited` (try again when it is done). An app of another workspace under that name: `409 conflict` ("name taken"); this tells a workspace that a name exists, which is accepted: names are global and appear in every app URL, and only owner-created workspaces can try names. An app that was stopped or deleted while its deploy ran: also `409 conflict`, the message says which; the new version is not started (a stopped app stays stopped). An app given other variables while its deploy ran: the new version goes live and restarts once with the new ones (`status` says `failed` when it does not start with them). The secret `~<cap>` address of an open private-network app is random per app and changes on create and whenever reach or auth changes; an old one answers `404` |
| GET | `/v1/apps` | – | list of `{name, stack, store, reach: public\|private, auth: bool, public, status: running\|stopped\|failed, awake: bool, url, stable_url\|null, expires_at, updated_at}`; `stable_url` (ORCH-2638, additive) is the secret `<private address>/a/<name>/~<cap>/` of an open private-network app (`reach = "private"`, `auth = false`) and `null` for every other app: the plain `url` only redirects a page visit (`GET`) there, so phones and scripts use `stable_url`; it changes with the `~<cap>` (see the PUT row) and an older server leaves it out; `public` = `!auth` (kept for older clients); `url` is on the private-network address when `reach = "private"` and `https://<host>` for an app with its own host name; `awake` is false while an idle app sleeps (container mode, status stays `running`, it starts on the next request); `domain` (ORCH-3268, additive): `null`, or the app's own domain `{host, url, status: waiting\|ready, problem: string\|null, records: [{type, name, value}], added_at, checked_at}` (see the domain rows); `storage` (ORCH-4026, additive, only while the server keeps big files in S3): `{local_files, local_bytes, s3_files, s3_bytes, s3: bool}` (`s3` false = the operator turned moves off for this app); `ops` (ORCH-5269, additive, read-only here): `{memory_mb, cpus, stay_awake: bool, last_end: {at, why}\|null, backup: {on: bool, last_at\|null, off_server: bool, error\|null, late: bool}}`, what the operator set for the app; with `stay_awake` or `backup.on` the app does not expire (`expires_at` null) |
| PATCH | `/v1/apps/<name>?reach=public\|private&auth=1\|0&new_token=1&days=N` or `&permanent=1` | – | Change an app's settings without a new upload; every parameter is optional and what is left out stays. `200` = the app as in `GET /v1/apps` plus `view_token\|null` (a new private link when `new_token=1`, when `auth` turns on, or when the app moves between reaches; the old link stops working). Same rules as a deploy: open on the internet needs the `public` right, `permanent` its right, `private` a private-network address (`422`), `new_token` on an open app `422`; another workspace's app `404`. The app keeps running; access is read per request. A later upload from the folder uses its `app.toml` again (orch writes the flags it is given into it) |
| GET | `/v1/apps/<name>/env` | – | `200 {name, vars: [{name, set_at}]}`: the app's own variables (app.toml.md), names only, never values. Needs the `apps` right; another workspace's app `404`. Values are encrypted at rest (ORCH-2590); when the server cannot open them (its key is missing or changed) `500 env_unreadable` with a sentence and no value |
| PATCH | `/v1/apps/<name>/env` | `{set?: {NAME: value}, unset?: [NAME], replace?: bool}` (≤ 512 KB on the wire) | `200 {name, vars: [{name, set_at}], status}`. All or nothing: `replace` starts from none, then `unset`, then `set`. Ownership is checked again under the app lock. A running app restarts with the new values (`status` as after a restart); a stopped one stays `stopped`. Stored values the server cannot open (`500 env_unreadable`) are only ever replaced as a whole (`replace: true`), never merged into. Bad name, reserved name, value > 8 KB, a zero byte or a line break, > 50 variables or > 64 KB in all → `422` with a sentence that names at most the variable, never a value. Values are never logged or returned |
| PUT | `/v1/apps/<name>/domain` | `{domain: "travel.example.com"}` | The app's own domain (ORCH-3268; one per app, a new one replaces the old and starts unverified). `200` = the app as in `GET /v1/apps`; its DNS is checked at once (the same name again: at most every 5 s). `domain.status` is `waiting` until two DNS checks pass, then `ready`: (1) a TXT entry `_orch-publish.<domain>` holds the code `orch-publish=<32 hex>` that only this workspace gets for this name (proof that the workspace controls the name; looked up again at most every 6 h once verified: keep it; after 3 misses in a row the name is no longer the app's and stops being served, ORCH-3687); (2) every address the name resolves to (A, AAAA, through a CNAME too) is one of the server's. `domain.records` lists the entries to make, `domain.problem` is one sentence that says what to do. The default link `url` stays. Needs the `apps` right and the app must be the caller's (else `404`), with `reach = "public"` (`422`). An app switched to `reach = "private"` afterwards keeps the name stored, but nothing answers on it: `domain.status` is `waiting` and `domain.problem` says so, until the reach is public again. `403` while the server has own domains off. `422` for anything but a host name (no scheme, port, path, wildcard or address) and for names kept for the server (its own names and those below, the operator's list). `409` when another app is verified for the name (unless the TXT entry now holds this workspace's code and not that app's: then the name changed hands and moves to this app), or the operator gave the app a host name |
| POST | `/v1/apps/<name>/domain/check` | – | Looks the DNS up again (at most every 5 s; in between the stored answer). `200` = the app; `404` when it has no domain |
| DELETE | `/v1/apps/<name>/domain` | – | `204`; the name stops answering at once, the default link stays. Deleting the app, or an admin move to another workspace, removes the domain too |
| POST | `/v1/apps/<name>/restart` | – | `200 {name, status}` |
| POST | `/v1/apps/<name>/stop` | – | `200 {name, status}` |
| DELETE | `/v1/apps/<name>` | – | `204` (code and data are removed) |

`<name>`: `^[a-z0-9][a-z0-9-]{0,38}[a-z0-9]$` (2-40, starts and ends with a letter or digit; checked on deploy only), unique on the server (first workspace wins). `view_token` is set when `auth = true`.
Expired apps are stopped and removed by the hourly sweep, like files.

## Private-network listener

Optional third listener `ORCH_PUBLISH_PRIVATE_LISTEN` (e.g. `<private-network IP>:80`) with its address
`ORCH_PUBLISH_PRIVATE_URL` (e.g. `http://publish-vps.office.internal`). It must have no public proxy route. It serves only
`/a/<name>/...` of apps with `reach = "private"` (same auth rules as below, cookie without `Secure` when the URL is `http`),
the page assets under `/_/` and `/health`. Everything else, including public-reach apps, answers `404` there. Both settings
are set together or not at all.

## Public routes (no workspace auth)

| Method | Path | What |
|---|---|---|
| GET | `/f/<id>` | Small HTML page. Its JS reads `#k=` from the URL, fetches the blob, decrypts in the browser, shows a preview by type (docs/publish.md "Previews") and offers the download. States: decrypting, ready, expired (`410`), missing key, wrong key. Headers: `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data: blob: https:; media-src 'self' blob:; frame-src 'self' blob:; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'` |
| GET | `/_/frame.html` | The sandboxed preview frame for HTML files and folder pages (loaded by the file page in `<iframe sandbox="allow-scripts">`, gets the decrypted files by `postMessage`). Own CSP: see docs/publish.md "Previews" |
| GET | `/_/favicon.svg`, `/_/apple-touch-icon.png` | The blue orch publish icon (also on the admin listener) |
| GET | `/f/<id>/meta` | `{workspace: {name, icon, color} \| null}` for the file page header: the sharing workspace's name and look while its `show_on_shared_pages` is on, else `workspace: null` (and the page shows only the orch logo). `404` / `410` as for the blob. Headers `Cache-Control: no-store`, `Referrer-Policy: no-referrer`. The page inserts `name` as text on the client (`textContent`); the server never renders it into the page body or its `<title>`; the one place it writes the name is the block of chat preview tags in the head ("Chat preview cards") (vectors/look-v1.json `meta`) |
| GET | `/f/<id>/card.png`, `/f/<id>/preview.jpg`, `/_/link-ended.png` | The pictures of the chat preview cards, below |
| GET | `/f/<id>/blob` | The encrypted blob (`application/octet-stream`). One `Range: bytes=…` gives `206` with `Content-Range` (resume a download); a range past the end `416`; several ranges, a broken header or any `If-Range` the whole blob. `404` / `410` when gone |
| GET, HEAD | `/d/<id>/<name>` | A plain download link (ORCH-5069): the file as it was sent, as `application/octet-stream`, always `Content-Disposition: attachment`, with `nosniff`, `Content-Security-Policy: default-src 'none'; sandbox`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`. `Range` as for the blob. `410` after its end (checked at each request), `404` when stopped, when the workspace no longer has the `raw` right, or when the name does not match; `503` with `Retry-After` while the S3 store is off. From S3 it is streamed through publish, never a redirect. `/f/<id>` of a plain file is `404`, and so is `/d/` of an encrypted one. The id (26 random characters) is the link's whole secret: publish never logs it and leaves it out of the object name in S3 |
| ANY | `/a/<name>/...` | The app (only apps with `reach = "public"`; a private-reach app answers here exactly like a missing app). Apps with `auth = true` need `?token=<view_token>` once; the server sets a cookie (HttpOnly, SameSite=Lax, path `/a/<name>/`) and redirects without the token. No token → small "This app is private" page (`401`) An app with its own host name (`ORCH_PUBLISH_APP_HOSTS`, operator only) answers `307` to `https://<host>/<rest>?<query>` here and is served on that host without the sandbox (docs/publish.md, "Apps on their own host name") |
| ANY | any path, `Host: <an app's own domain>` | Only that app answers (ORCH-3268): the whole path is the app's, nothing of publish itself (API, `/f/`, `/_/`, `/health`) answers on the name. Only the request's `Host` counts (whole name, lower case, port and trailing dot ignored), never a forwarded-host header. While own domains are on, every other name that is not the server's own (a domain that waits or was removed, a name nobody stored) answers `404` on every path: the publish site shows only under its public name, or when the `Host` is a plain address or has no dot. While they are off, nothing changes |
| GET | `/_/ask-domain?domain=<name>` | For the proxy in front, before it gets https for a name (ORCH-3268). `200` only when the name is a verified own domain of an app that exists, still belongs to the workspace that set it, has `reach = "public"` and has not expired, and the name's DNS points at the server now (looked up at most once a minute per name). Everything else is the same `404`, and so is every caller that is not on the server itself: the connection must come from loopback with a loopback `Host` and without `X-Forwarded-For`, `X-Forwarded-Host`, `Forwarded` or `Via` (the proxy adds one to everything it passes on) |
| GET | `/onboarding.sh`, `/onboarding.ps1` | Small scripts: install orch if missing, then `orch addon add publish --yes` and `orch publish connect` (below) |
| GET | `/health` | `200 ok`, or `200 ok <release>` when the build named its release (e.g. `ok b3b88f76`, the commit; #1208). Readers check the first word only |

Known prototype risk: apps run on the same origin as `/f/` pages and each other. A hostile app could read another app's pages in the browser. Only the owner's workspaces deploy apps.

## Chat preview cards

What a chat app shows when someone pastes a file link (ORCH-4629, owner 20 Dec: look C, previews on by default). Chat
apps read `/f/<id>` without the key, so everything here is **outside** the encryption (crypto.md section 1).

- `/f/<id>` is a fixed page. The server fills exactly one block of `<meta>` tags in its head (`og:title`,
  `og:description`, `og:image` with type, size and alt text, `og:type`, `og:site_name`, `twitter:card`); every value is
  attribute-escaped. There is no `og:url`: a chat app would open that address, without the key. The CSP is unchanged.
- **Private card**, for every link without a preview: title `A private file from <workspace>` (`A private file` while
  `show_on_shared_pages` is off), text `Encrypted. Only people with the full link can open it.`, picture
  `/f/<id>/card.png`. No date, no size, no file name.
- **Preview**, when the sender uploaded one: `kind` is one of `photo`, `picture`, `pdf`, `document`, `spreadsheet`,
  `presentation`, `page`, `video`, `audio`, `archive`. The title is always the server's own (`A PDF from Finance`), never
  the file name. `text` (plain, one line, up to 160 characters) replaces the fixed text and exists only when the sender
  wrote it. Without `image`, `card.png` draws a card for the kind.
- `image`: base64 of a JPEG, only for `photo`, `picture` and `pdf`, exactly 1200x630, at most 300 KB, with no EXIF, comment,
  colour profile or bytes after its end, else `422`. The server never decodes it. It is served as
  `/f/<id>/preview.jpg`.
- **Ended links** keep their `410` (`404` for one that never was) and show one fixed card, `This link has ended` with
  `/_/link-ended.png`, that names no workspace. Some chat apps show no card at all for these answers.
- The pictures answer with their exact type and `X-Content-Type-Options: nosniff`. Their address in the tags changes
  with their content. When the file ends or is deleted, its picture and preview are gone with it.
- Turning `link_previews` off removes every preview of the workspace (on again brings none back); while it is off `PUT`
  answers `409`.
- Turning `show_on_shared_pages` off drops the uploaded pictures (they carry the name and icon); their links show the
  drawn card for the kind, without a name.
- A preview picture counts towards the workspace's storage limit (`507 quota_exceeded`).
- What a chat app already showed is out of the server's hands: it may keep its copy.

The sender (orch) makes the picture on its own computer: turned as taken, cropped, new pixels only. `orch publish file
--no-preview` sends none; nothing is uploaded while the workspace's switch is off. The note of a file is never used.

## Onboarding

The admin creates a workspace. The portal shows the prompt once:

```
Connect this workspace to orch-publish. Run in the project folder:
  orch addon add publish --yes
  orch publish connect https://publish.severin.io --workspace ws_pilatus001
When it asks for the token, paste: orp_...
(Without a terminal: pass this text to orch publish connect --paste through a separate standard-input stream, never a shell command or project file)
If orch is not installed yet, run this instead (it asks for the same token):
  macOS/Linux: curl -fsSL https://publish.severin.io/onboarding.sh | sh -s -- --workspace ws_pilatus001
  Windows:     & ([scriptblock]::Create((irm https://publish.severin.io/onboarding.ps1))) -Workspace ws_pilatus001
```

The token is on no command line (shell history, the process list). The scripts ask for it with hidden typing, or read
`ORCH_PUBLISH_TOKEN` without a terminal, and hand it to `orch publish connect` on standard input.

`onboarding.sh/.ps1` only install orch if missing (they run the GitHub `install.sh/.ps1`) and then run `orch addon add publish --yes` and `orch publish connect`.
`connect` (in the CLI): runs `orch init` if needed, checks the token with `/v1/whoami`, writes `.orch/secrets/publish.json`,
copies the `orch-publish` skill (shipped inside the CLI) to `.agents/skills/`, adds the AGENTS.md block. Layout: local-files.md.

## Admin API (only on `<private-network IP>:8411`, reached directly from the owner's devices on the private network; never public)

Auth: header `X-Orch-Admin: <admin token>` (file `/etc/orch-publish/admin-token`). The portal at `/admin` asks for it once and keeps it in a cookie.

| Method | Path | Request | Response |
|---|---|---|---|
| GET | `/admin` | – | Portal HTML |
| GET | `/admin/api/workspaces` | – | list of `{id, name, description, tags, description_by, tags_by, icon, color, look_by, show_on_shared_pages, link_previews, pending, rights, files, apps}` (`*_by` = `admin`\|`workspace`) |
| POST | `/admin/api/workspaces` | `{name, description, tags: [], icon?, color?, rights: {files, apps, permanent, public}}` (`icon`/`color` given → `look_by = admin`) | `201 {id, token, prompt}` (token shown only here). In the `systemd` sandbox only one workspace can have the apps right: `409 conflict` when `rights.apps` is asked for a second one (also on PATCH); a second one made without `rights` gets `apps: false` |
| PATCH | `/admin/api/workspaces/<id>` | `{name?, description?, tags?, icon?, color?, rights?}` | `200 {id, name, description, tags, icon, color, look_by, rights}`. Admin-set description/tags are marked `admin`. `rights` changes only the rights it names; the others stay. One exception: a body that names all of `files`, `apps`, `permanent` and `public` but not `raw` turns `raw` off. `icon`/`color` only while `look_by` is `null` or `admin`, else `409 conflict` and nothing stored (check and write in one transaction; a new token keeps the look and `look_by`); bad value → `422` (as relay-api.md) |
| POST | `/admin/api/workspaces/<id>/token` | – | `200 {token, prompt}` (new token, old one stops; a pending profile change is dropped) |
| POST | `/admin/api/workspaces/<id>/profile/approve` | `{rev}` (of the proposal the owner looked at) | `200` the workspace. Pending description/tags become live. `404` nothing pending, `409 conflict` when `rev` no longer matches |
| POST | `/admin/api/workspaces/<id>/profile/reject` | `{rev}` | `204`. Proposal dropped, old values stay. `404` / `409` as above |
| DELETE | `/admin/api/workspaces/<id>` | – | `204` (its files and apps are removed) |
| GET | `/admin/api/files` | – | list of `{id, workspace, size, created_at, expires_at, preview: <kind>\|null}` (content is unreadable) |
| DELETE | `/admin/api/files/<id>` | – | `204` |
| DELETE | `/admin/api/files/<id>/preview` | – | `204`: takes the chat preview of any file away (the link stays) |
| GET | `/admin/api/apps` | – | same as `/v1/apps` plus `workspace` |
| GET | `/admin/api/storage` | – | Big files in S3 (ORCH-4026): `{s3: false}` while it is off, else `{s3: true, endpoint, public_url, bucket, prefix, threshold, down, objects, bytes, queued_deletes, leftovers: null\|{count, bytes, sample, checked_at}}`; never the secret |
| POST | `/admin/api/apps/<name>/restart` \| `/stop` | – | `200 {name, status}` |
| DELETE | `/admin/api/apps/<name>` | – | `204` |
| PATCH | `/admin/api/apps/<name>/ops` | `{memory_mb?: 128-2048, cpus?: 0.5-2, awake?: bool, backup?: bool}` | `200` = `ops` as in `GET /v1/apps` plus `name`, `status`, `restarted: bool` (ORCH-5269; a running app restarts when memory or processors change). `422` out of bounds or an unknown field, `409` over the server's memory for such apps |
| GET | `/admin/api/apps/<name>/backups` | – | `200 {name, items: [{id, app, workspace, created_at, size, on_server, off_server, note}]}`, newest first; also for an app that is gone |
| POST | `/admin/api/apps/<name>/backups` | – | a backup now; answers when it is done: `200` one item as above, `500 backup_failed` |
| POST | `/admin/api/apps/<name>/restore` | `{id}` or `{file: "<path on the server>"}`, `start?: bool`, `other_workspace?: bool` | `200 {name, status, kept: path\|null}`; the app is stopped unless `start`. `409` for a backup another workspace made under this name, unless `other_workspace`. `500 restore_failed` |
| DELETE | `/admin/api/apps/<name>/domain` | – | `204`: takes the app's own domain away (the app stays); `404` when it has none |
