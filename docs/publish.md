# Publish: share a file or a small app

Publish is a small server (yours). It is optional and works on its own, without the relay. A file is encrypted on your computer
before it leaves. The key is part of the link (after the `#`), so the server never has it. Share the whole link; keep it private.

## Connect a workspace

Your admin clicks **Add workspace** on the publish page and gets a short text for your agent. It runs:

```sh
$ orch addon add publish --yes
$ orch publish connect <publish address> --workspace <workspace id>  # skip (asks for the token, typing stays hidden)
```

The admin can also add another workspace on the same computer from a connected one, in one line (it asks for the
publish admin token, or reads `ORCH_PUBLISH_ADMIN_TOKEN`; nothing secret is printed or saved outside that folder). The
new workspace may share files and apps; permanent and public stay off until the admin turns them on:

```sh
$ orch publish invite "Finance" --folder ~/Finance --admin-url https://publish-admin.example  # skip
```

## Share

```sh
$ orch publish whoami  # server
$ orch publish file report.csv --days 7  # server
$ orch publish list  # server
```

The link lasts 7 days unless you say `--days N` (up to 90) or `--permanent`. Put the link on the ticket so people find it:
`orch ref add <id> "<link>" --title "<what it is>"`. A folder with an `index.html` opens as a website.

## Check before sharing

Run `orch publish check <path>` to run the upload checks locally, without connecting or uploading.
A folder with `app.toml` is checked as an app; another folder is checked as a page bundle, and a file as a
single file. The command uses the same file selection and checks as uploading, reports files left out
of page bundles, and returns a nonzero exit code on refusal. `--json` gives a machine-readable result.
The file, folder and app names and every path inside are scanned for secrets; what is inside the files is
not (owner decision ORCH-4021, R5.2: compressed video and pictures always looked like secrets). Secret-looking
files (below) are still left out of page bundles, and a single file with such a name or in such a folder is
refused (ORCH-4024).

This checks the local files, not whether a deployed app's pages or pictures load. Publishing checks the names again
so edits made after checking cannot bypass the check.

## Keep a link, change what is behind it

```sh
$ orch publish file report.csv --days 7 --note "Draft, numbers for March"  # server
$ orch publish list  # server
$ orch publish view --json  # server
```

- **Without a terminal:** the dashboard's Publish page has Share a file: pick a file (as big as the publish server takes, 100 MB unless
  its owner changed it), choose Keep it for 7, 30 or 90 days and add a note. Extend in the row's menu has the same three choices.
- **Extend:** `orch publish extend <file id> --days 30` keeps the file longer under the same link. It is never shorter than now,
  and a permanent file stays permanent. You can extend again and again, also without the permanent right: a link lives as long
  as its workspace keeps extending it.
- **Replace:** `orch publish file report.csv --replace <file id>` puts new content under the same link and the same end date.
- **Note:** `--note "..."` (up to 280 characters) is shown to the person who opens the link.
- **Publish tab:** `orch publish view --json` is what the dashboard shows under Publish: your files and apps, no keys.

Redeploying an app (`orch publish app <folder>`) keeps its address and private view link; the old version keeps running if the
new one fails its test.

**Apps run sandboxed.** Every page an app serves is sandboxed by the server (`Content-Security-Policy: sandbox ...`), so
that one app can never read another app's pages. Scripts, forms, popups and downloads work. But the page has no origin of its
own: `localStorage`, `sessionStorage`, IndexedDB and cookies throw or stay empty. Keep state on the app's backend and
identify people by a link token or a typed name. `fetch()` to the app's own paths works: the server answers the cross-origin
check for public apps, and for private apps only under their own private address. The check allows the headers `content-type`,
`accept`, `x-requested-with` and `authorization`, so a page can send its own sign-in as `Authorization: Bearer ...` (the app
receives it; Basic and orch's own keys are dropped). The page keeps that sign-in only in memory: it is gone after a reload. A private app is served under a secret
`/a/<name>/~<key>/` address (the server redirects there after the view link or cookie check). That private link, and the address
it opens, is the key to the app, as before; both change when the link is reset. The server keeps its key for these addresses in `app-cap.key` in the data folder; it must stay private to the publish user. Use relative links (`style.css`, `data.json`),
not root-absolute ones (`/a/<name>/style.css`), or they get no access. An app cannot switch the sandbox off.

**An app with its own host name is not sandboxed.** The server's operator can give an app a host name of its own
(for example `travel.severin.io`, see [Apps on their own host name](#apps-on-their-own-host-name)). There the app has its
own origin: cookies, `localStorage`, IndexedDB and service workers work, root-absolute links work, and the old
`/a/<name>/` address redirects there. Where the operator turned own domains on, a workspace can also give its app a
domain of its own ([Own domain, set by the workspace](#own-domain-set-by-the-workspace)); the default link stays.

---

# Reference

## What it does
Public links on `publish.severin.io`: files at `/f/<id>` (end-to-end encrypted, the browser decrypts) and small apps at
`/a/<name>` (private with a token by default, or public). Temporary (default 7 days, max 90) or permanent.
One admin manages workspaces in a localhost-only portal.

## Tech stack
Rust: `axum`, `tokio`, `rusqlite` (bundled), `serde`/`serde_json`, `toml`, `sha2`, `rand`, `base64`, `tar` + `flate2`,
`tower-http`, `tracing`. Portal and file page: plain HTML/CSS/JS embedded with `include_str!` (orch style tokens), WebCrypto.
Apps: systemd `orch-app@<name>.service` units (from orch core). Caddy in front.

## Folder layout
```
publish/
  Cargo.toml  src/{main.rs, api.rs, admin.rs, files.rs, apps.rs, domains.rs, bigfiles.rs, sweep.rs, db.rs, ...}
  web/{portal.html, file.html, file.js, frame.html, frame.js, style.css, favicon.svg, apple-touch-icon.png, ...}
  onboarding/{onboarding.sh, onboarding.ps1}   (the orch-publish skill lives in workspace/src/orch/builtin/publish/skills/, the app templates in workspace/src/orch/templates/)
  deploy/{orch-publish.service, install.sh, publish.caddy}
  tests/
```

## Endpoints
`contracts/publish-api.md`. Blob format: `contracts/crypto.md`. App manifest: `contracts/app.toml.md`.

## Data storage
- SQLite `/var/lib/orch-publish/publish.db`: workspaces (name, description, tags, token hash, rights), files (id, workspace, size, expiry), apps.
- Blobs: `/var/lib/orch-publish/files/<id>` (ciphertext only).
- Apps: `/srv/orch-publish/apps/<name>/` (code), `/var/lib/orch-publish/apps/<name>/data` (DATA_DIR).
- Bigger files (ORCH-5204): set `PUBLISH_MAX_FILE_MB` (500 is tried) and let the proxy in front pass 5 % more for
  `/v1/files` (`request_body` in `deploy/publish.caddy`). The workspaces follow what the server says.
  New files are locked in pieces of 1 MB (ORCH-5321): the person who opens the link loads only what they look at. Links
  from before are one block: the browser needs about three times the file's size in free memory for them.
- Sweep every hour: deletes expired files and stops + removes expired apps. Env: `PUBLISH_MAX_FILE_MB` (100), `PUBLISH_DEFAULT_DAYS` (7), `PUBLISH_MAX_DAYS` (90).
- Upload and storage limits (ORCH-4008): at most `PUBLISH_UPLOADS_AT_ONCE` (4) uploads (files and app bundles) come in at the same time over all workspaces. A shared file goes to the disk as it comes in, whatever its size (ORCH-5204); an app bundle (up to 100 MB) is held in memory; a further one waits `PUBLISH_UPLOAD_WAIT_MS` (5000) for its turn, then gets 503 `busy`. One workspace reads at most `PUBLISH_UPLOADS_PER_WORKSPACE` (1; capped at a quarter of `PUBLISH_UPLOADS_AT_ONCE`, so a few workspaces cannot take every turn) uploads at once (a further one gets 429) and one app deploy (its place is taken before the bundle is read). An upload sending nothing for `PUBLISH_UPLOAD_IDLE_SECS` (30), taking longer than `PUBLISH_UPLOAD_SECS` (900) for each 100 MB, or past `PUBLISH_UPLOAD_GRACE_SECS` (30) averaging under `PUBLISH_UPLOAD_MIN_KBPS` (32) KB/s gets 408 (checked on the clock, so a trickle of bytes cannot hold a turn). 32 KB/s is about 0.26 Mbit/s: for honest workspaces on a weak uplink lower it, or 0 turns the floor off. An app bundle gives its turn back once read; it stays in memory through its deploy, one per workspace. Per workspace: `PUBLISH_WORKSPACE_MAX_FILES` (2000) files, `PUBLISH_WORKSPACE_MAX_MB` (5120) MB of stored file bytes and `PUBLISH_WORKSPACE_MAX_APPS` (20) apps; past them an upload or a new app gets 507 `quota_exceeded` (0 = no limit). The quota counts the stored blob bytes, never the size the client claims.
- Start page (the bare address): says it is a private server, one line on what orch is and a "Get orch on GitHub" button. `ORCH_PUBLISH_OPERATOR_NAME`, `ORCH_PUBLISH_OPERATOR_ROLE` and `ORCH_PUBLISH_OPERATOR_URL` (http/https) add "This server is run by <name>, <role>" below it; without a name it shows "Made with orch.".

## Tests
- T0: `cargo test --test files -- upload` (one test file per area: files, apps, admin, auth).
  On a computer that several helpers share, wait for a test slot first (in `publish/`):
  `python3 -I ../workspace/src/orch/hostslots.py run tests publish -- cargo test --test files`.
- Previews in a real browser (local, not in CI): `node e2e/walkthrough/publish-previews.mjs [out dir]` builds and starts
  the server on 127.0.0.1, shares one file of each kind (html, folder, png, pdf, md, py, csv, docx), checks the
  preview and the sandbox, and saves a screenshot of each. Embedded YouTube and Vimeo with and without a frame address:
  `node e2e/walkthrough/publish-video-embeds.mjs [out dir]` (needs the internet). Scripts that import each other, in
  Chrome's and Safari's engine, with no server to build: `node e2e/walkthrough/publish-imports.mjs`.
- In-process tests with a temp dir and a fake app runner (no systemd). The JS decrypt, the piece reader and the service worker are tested with `node --test web/file.test.js`
  against `contracts/vectors/publish-blob-v1.json`. Real systemd only in e2e on the VPS.
- CI: `publish/**`, `contracts/**`; `cargo fmt --check`, `cargo clippy -D warnings`, `cargo test`, `node --test`.

## Deploy
Before you start: publish needs a host name of its own (for example `publish.example.com`), with a DNS record
pointing at the server. It cannot share one with the relay: both answer the same paths (`/v1/...`, `/health`).
A cloud machine with one name only (for example Azure's `<name>.<region>.cloudapp.azure.com`) needs a second
name first, from your own domain. See also the relay's Deploy section (`docs/relay.md`).

Built by the `publish` CI job (artifact `orch-publish-linux-x86_64`), copied to the server and `systemctl restart orch-publish`, check `/health`. First install: `publish/deploy/install.sh` (user, folders, admin token, settings, service); the Caddy site is `publish/deploy/publish.caddy`. Moving to a new server: `relay/deploy/MOVE.md`.

Releases and updates work as for the relay: `publish-vVERSION` tags build Linux binaries with SHA-256 checksums and the
deploy folder (`publish-release` workflow), `orch-publish --version` prints version and commit, the admin page shows
the running version and a note when a newer one is published, and the admin updates with
`sudo /opt/orch/bin/orch-server-update publish` on the server (old program kept, health check, automatic return to
the old one). See [the relay's INSTALL.md, Updates](../relay/deploy/INSTALL.md#updates); for a server installed before
0.2.0 use the `orch-publish-update-check` unit names in the first-time step.

## Command line
`orch-publish --help` (`-h`) prints help, `--version` (`-V`) the version; neither reads settings, writes to the data
folder (no admin token, no apps folder) or binds a port. Unknown arguments are refused (exit 2). The server refuses to
start as root (`--allow-root`, `ORCH_PUBLISH_ALLOW_ROOT=1` or the `systemd` sandbox, which needs root, allows it), when its ports are taken, or when another
orch-publish holds the data folder (`<data dir>/.orch-publish.lock`); the ports and the lock come before anything is
written.

Admin commands talk to the running server's admin port; they read the admin token (environment, `--env-file`, default
`/etc/orch-publish/env`, then `/etc/orch-publish/admin-token` or `<data dir>/admin-token`) and never make one:
```
orch-publish admin workspaces list
orch-publish admin workspaces remove <id> --dry-run   # then without --dry-run: its files and apps go with it
orch-publish admin apps move <name> <workspace id> --dry-run   # then without --dry-run
```
Publish has no groups (they live on the relay). `GET /admin/api/workspaces/<id>/removal` answers
`removes: {files, apps}` (a separate route, so an older server answers 404 instead of deleting).
A delete runs to its end even when the admin client gives up waiting (a running deploy of one of its apps is waited
for). One that was cut off anyway (a restart) can be run again: both routes still answer while files or apps of the
deleted workspace are left, its files are no longer served, and the hourly sweep removes what is left (ORCH-4010).

A delete, restart, stop or replace that cannot be saved (full disk, database error) answers `500` with one sentence and
leaves the file or app as it was. The hourly sweep also removes what a crash left: files in `<data dir>/files` that belong
to no upload and are older than a day, and folders of deleted apps (`.gone-...` in the apps folder). So after putting back
an older `publish.db`, files uploaded since then are removed a day later: copy them first if you need them (ORCH-5028).

An admin token file that is empty or cannot be read stops the start with a sentence that names the file; the server never
goes on with another token. A number setting that is not a number (`PUBLISH_WORKSPACE_MAX_MB=10GB`) is named in the log
and its default is used.

`apps move` gives an app to another workspace (ORCH-2844). Its name, code, data folder and variables stay where they
are (all are keyed by the app's name) and it is not restarted. The receiving workspace needs the apps right, and the
public right when the app opens without a link on the internet, and room under its app limit (as for a deploy). On a
server that runs apps for one workspace only, the last app of the workspace that has them can go to another one, which
then is the one with apps; one of several can not (ORCH-5603). The old workspace no longer lists, changes or redeploys
it; its private view link stops (the new workspace makes a new one: `orch publish settings <name> --new-token`) and an
open private-network app gets a new `~<key>` address. The server logs one line `app moved to another workspace`.
An app with its own host name answers nothing there until `ORCH_PUBLISH_APP_HOSTS` names the new workspace and the
server restarted; the command prints the exact line to write. A domain the old workspace set itself is removed with
the move; the new workspace adds it again in the app's settings. Routes: `GET /admin/api/apps/<name>/move?to=<id>`
(preview, changes nothing) and `POST /admin/api/apps/<name>/move` with `{"to": "<id>"}`.

When the private network is down, the admin reaches the admin page through an ssh port forward, as for the relay
(`docs/relay.md`, "When the private network is down"), with port 8411:
`ssh -N -L 8411:<private address>:8411 <server>`, then `http://127.0.0.1:8411/admin`. Only the admin, with their own
ssh login; no port is opened and the admin token is still needed.

## Private-network listener (app reach)
An app with `reach = "private"` in `app.toml` is served only on a third listener, on the private network. Two settings, both
or neither (one alone stops the server at start with a one-sentence message):
- `ORCH_PUBLISH_PRIVATE_LISTEN`: address to bind, e.g. `<private-network IP>:80`.
- `ORCH_PUBLISH_PRIVATE_URL`: the address people use, e.g. `http://publish-vps.office.internal` (the auth cookie gets
  `Secure` only when this URL is `https`).

Without them the server refuses `reach = "private"` (`422 invalid`). The listener serves only `/a/<name>/...` of private-reach
apps, `/_/` page assets and `/health`; everything else, and public-reach apps, answer `404`. On the public address a
private-reach app answers exactly like an app that does not exist. Sleeping apps wake on either listener.

The listen address must be an IP address and port on the private network (100.64.0.0/10, 10/8, 172.16/12, 192.168/16,
fd00::/8, or loopback for local runs); `0.0.0.0`, `::` and public IPs stop the server at start, and so does a
`ORCH_PUBLISH_PRIVATE_URL` equal to the public URL. The listener answers `404` unless the request's `Host` is the host (and port,
default from the URL scheme) of `ORCH_PUBLISH_PRIVATE_URL` (DNS rebinding guard; `/health` is exempt). If the listener cannot
bind, the server logs one error and keeps serving the public and admin listeners; private-reach apps stay hidden.
An app that moves between reaches on redeploy gets a new private link. Open apps (`auth = false`) on the private network are also served under a secret `/a/<name>/~<key>/` address, so that a page from elsewhere cannot read them cross-origin; their pages must use relative links.

How production is set up: the listener binds only the private-network IP, so it is never on the public interface. A private
DNS name that points at that IP (e.g. `publish.office.internal`) is the private URL. The private network's own access policy
must allow TCP 80 to this host. If the host firewall has a general allow for port 80, add a deny on the public interface (step 3).

Host setup on the VPS (Linux only):
1. Check port 80 is free on the private IP: `ss -ltnp 'sport = :80'`.
2. Bind the private-network IP on port 80. Port 80 is below 1024, so give the service the right to bind it, with a systemd
   drop-in `/etc/systemd/system/orch-publish.service.d/private-listen.conf`:
   ```
   [Service]
   Environment=ORCH_PUBLISH_PRIVATE_LISTEN=<private-network IP>:80
   Environment=ORCH_PUBLISH_PRIVATE_URL=http://publish-vps.office.internal
   CapabilityBoundingSet=CAP_NET_BIND_SERVICE
   AmbientCapabilities=CAP_NET_BIND_SERVICE
   PrivateUsers=false
   ```
   The shipped unit's sandbox (ORCH-4311) drops every capability and gives the service its own user namespace, in
   which a capability does not count for the host's ports; the last three lines open exactly this one right again.
   Without them the bind fails. A private port above 1024 needs no drop-in at all.
   Then `systemctl daemon-reload && systemctl restart orch-publish`. In the plain sandbox mode (`ORCH_PUBLISH_SANDBOX`
   unset) app processes inherit `CAP_NET_BIND_SERVICE`; container mode and `systemd` mode do not.
3. Firewall: a host may already allow port 80 from anywhere, so deny it on the public side first, and allow it in on the
   private-network interface:
   `sudo ufw insert 1 deny in on <public interface> to any port 80 proto tcp` (adjust if the host serves something
   public on 80), then `sudo ufw allow in on <private-network interface> to any port 80 proto tcp`.
   If the host has no general deny-from-app-subnet rule, also keep app containers out:
   `sudo ufw insert 1 deny in from <app subnets> to any port 80 proto tcp`.
   Check the order with `sudo ufw status numbered`. Do not add a public proxy route for the listener.

## Apps on their own host name
Only the operator gives an app a host name, with one setting (in `/etc/orch-publish/env`):

    ORCH_PUBLISH_APP_HOSTS=travel.severin.io=travel@<publish workspace id>

Several entries are separated by commas or spaces. Each binds a host name to an app name and the workspace that owns
it (the id on the admin page's workspace list); when another workspace owns that name, the host answers `404`. A bad
entry (no `@`, a bad host name, a host named twice, the publish server's own host) stops the server at start.
The app's reach picks the listener: an app with `reach = "public"` is served on its host name on the public listener,
an app with `reach = "private"` on the private-network listener (`ORCH_PUBLISH_PRIVATE_URL` set, ORCH-4443), each only
there; on the other listener the name answers `404`. A host name must not be the server's private address.

On its host name the app gets every path (nothing of publish itself answers there) and:
- no sandbox and no cross-origin answer from the server: the page is same-origin with its backend;
- its own cookies with any `Path` and the `__Host-`/`__Secure-` prefixes, but never a `Domain` attribute (host-only)
  and never an `orch_` name; `Clear-Site-Data` is dropped (it reaches every `*.severin.io` name); other headers pass;
- a private app (view link) keeps its link: the view token or an old `~<key>` address is turned into a host-only
  `orch_app` cookie (HttpOnly, SameSite=Lax, Secure on https) and the browser moves to the clean address; a new view
  link logs everyone out. Only the right view link is taken: any other `token` parameter or `~` path is the app's own
  and reaches it unchanged for a signed-in visitor. orch cookies never reach the app; `Authorization` passes as before (Bearer only, no orch keys);
- `/a/<name>/...` on the shared address answers `307` to `https://<host>/...` (path and query kept, not cached).
- The server's own notice pages there (private, paused, expired, offline) take their style from
  `<public address>/_/style.css`; that path on the app's host belongs to the app.

Outside the server: a DNS record for the name pointing at the publish server, and a Caddy site that proxies it to the
same port as the main site (Caddy sets up https itself and keeps the `Host` header), see `deploy/publish.caddy`.
For a private-reach app the DNS record points at the server's private-network address and a Caddy site on the
private interface proxies it with https (a service worker needs https) to the private listener's port. The link check
is the same as on the public listener; an open private app there takes writes only from its own page (or a script
that sends no `Origin`), as its secret address does on `/a/`. Then restart `orch-publish`. Known limit: every `*.severin.io` name is the same site for the browser, so a page on an
own host name could set a cookie for `severin.io` with JavaScript; give host names only to apps you trust. For apps of
strangers a separate apps domain on the Public Suffix List is the later fix.

## Frame address for HTML pages (embedded videos)
Shared HTML pages run in a safe frame. On the public address that frame has no origin of its own, so embedded
YouTube and Vimeo players stay blank (ORCH-4147). With a frame address of its own they play
(in `/etc/orch-publish/env`):

    ORCH_PUBLISH_FRAME_URL=https://publish-view.example.com

It must be a bare https address (http only when the public address is http too, for a test server), not an IP
address, and a host name other than the public address, its private-network name and every app host name (else the
server does not start). The frame address and every name below it are kept from workspaces' own domains, and names
below it answer nothing.

A sub-domain of the public address's domain (as above) is the simple choice (owner, 15 Dec: no new domain). It is
less separate than a domain of its own: the frame shares the browser process with the file page, requests from it to
that domain carry the domain's same-site cookies, and a page in it can set cookies for the whole domain. It still
cannot read the file page, its key, its cookies or its storage (another origin). Writes from the frame
reach apps signed out (ORCH-4214): once a frame address is set, a POST, PUT, PATCH or DELETE to `/a/<name>/` loses its
cookies unless it comes from the address it was sent to (public or private-network; on the private network
open apps by their private address, not by an IP address or another name) (or from a client that sends no
browser headers), so a private app answers 401 and a public app sees no cookie. This also covers a page that hides
its origin. An app on `/a/<name>/` whose own sandboxed page sends a cookie with its writes (only a SameSite=None one reaches it
from there) loses that cookie too:
let its script send a key instead, or give the app a host name of its own. Independent of the frame, a write with a
private app's cookie gets 403 unless it comes from the address it was opened on. Cookies a page sets for the whole
domain still reach every service on it, and other services on the domain that count on SameSite cookies against
forged writes must check Origin themselves; the server warns at start when the frame shares its domain. For the strongest separation use a
domain kept only for the frame (`https://view.example.net`). Caddy gets one block
for it (see `deploy/publish.caddy`), and the DNS name points at the server. Unset: the frame stays on the public
address as before. The private-network listener never uses it.

On the frame address the server answers only `GET /_/frame.html` (the frame script inline); every other path, and a
service worker's fetch of its script, is a 404. Each load sends `Clear-Site-Data: "cache", "storage"` (plus `"cookies"` only when no
other name of this server is on the frame's domain: that part clears the whole domain's cookies), so a shared page finds no storage another
one left there; on a sub-domain, cookies a page sets stay until they expire. Only pages that embed something (an `iframe` in their HTML or
script) use the frame address; all others stay in the opaque frame. Two embedding pages open at the same moment
(or one in Safari, which does not clear) could still see each other's storage; a fresh name per view (wildcard
name) would close that. Limits: age-restricted or sign-in videos, Vimeo videos with a password (needs a form) and Vimeo
videos allowed only on named domains do not play.

## Own domain, set by the workspace
A workspace can give its own app a domain (ORCH-3268, first part of ORCH-3167), next to the default link, which stays.
Off until the operator turns it on with the server's public addresses (in `/etc/orch-publish/env`):

    ORCH_PUBLISH_DOMAIN_IPS=203.0.113.10, 2001:db8::10
    ORCH_PUBLISH_DOMAIN_RESERVED=relay.example.com, .internal.example.com

`ORCH_PUBLISH_DOMAIN_IPS` are the addresses a domain's DNS must point at (IPv4 and, when the server has one, IPv6).
`ORCH_PUBLISH_DOMAIN_RESERVED` is optional: names no workspace may take, a name or `.suffix` for a name and all below
it. Always kept: the server's own name and everything below it, its private-network name, and the names in
`ORCH_PUBLISH_APP_HOSTS`. A bad entry in either setting stops the server at start.

The workspace sets it in the dashboard (Publish, the app's Settings, Addresses: Add your own domain; the DNS entries
to make and the state are shown there) or with `orch publish domain <app> <domain>`; `--check` looks the DNS up
again, `--remove` takes the domain away, and with neither it shows the state.

How a domain becomes the app's (`PUT /v1/apps/<name>/domain`, contracts/publish-api.md):
1. The workspace that owns the app stores the name. One domain per app; only apps with `reach = "public"`.
2. The server answers with the DNS entries to make: a TXT entry `_orch-publish.<domain>` with a code, and A/AAAA
   entries (or a CNAME to the publish server's name) for the domain itself. The A entry must be its own entry for
   the name: once the TXT proof exists, a wildcard `*` entry no longer covers it (the guides say so).
3. The server checks both (on store, and on `POST .../domain/check`). The code is made from the server's own key for
   this workspace and this name: it proves that the workspace controls the name. Without it a name that merely
   points at the server (another site on the same machine, a domain an app gave up) could be taken by any workspace.
   The address check passes only when every address the name resolves to is one of `ORCH_PUBLISH_DOMAIN_IPS`.
4. From the first good check the domain is `ready`: requests with that `Host` go to the app and nothing else (same
   rules as [Apps on their own host name](#apps-on-their-own-host-name): own origin, no sandbox, host-only cookies).
   Several workspaces may wait on one name; only the one with its own code in DNS gets it, and then the others are
   told the name is used.
5. The TXT entry stays (ORCH-3687): the server looks the proof of a verified name up again at most every 6 hours (the
   hourly sweep, or the proxy's question and "check again" when it is due). A lookup that misses it puts a
   `problem` on the domain (status `waiting`, no new https) while the name is still served; found again (also at
   once with "check again"), all is well. A lookup no resolver answered counts as nothing, and only one check at a
   time looks the proof up. After 3 misses in a row the name is no longer the app's: nothing is served on it and the row waits for its
   proof like a new name. When the proof entry holds another workspace's code and no longer the holder's, the name
   changed hands: that workspace takes it at once when it stores or checks the name (with both codes the holder
   keeps it). So a domain that lapsed or was sold stops showing the old app, and its new holder can claim it.

A domain stops when the workspace removes it, the app is deleted or expires, the app turns to the private network,
the admin moves the app to another workspace, or its proof is gone (above). A verified name stays the app's while its
proof is there, also when its addresses point elsewhere for a while. The admin can still take a name away by hand:
`DELETE /admin/api/apps/<name>/domain` (the admin app list shows each app's `domain`).

While own domains are on, the publish site itself answers only under its public name (and when the `Host` is a
plain address or a name without a dot, as health checks use). Every other name is a verified domain or answers
`404` on every path: a domain that was removed never shows the publish site, even while the proxy still holds
https for it. When you turn own domains off again, take the catch-all site out of the proxy too.

**https for own domains.** The proxy in front asks the server before it gets a TLS cert for a name it has no site
for: `GET http://127.0.0.1:8102/_/ask-domain?domain=<name>` (Caddy "on-demand TLS" with an `ask` address; the sample
is in `deploy/publish.caddy`). The answer is `200` only for a verified domain of a live public app whose DNS points
at the server at that moment; every other name gets `404`, so nobody can make the server fetch certs for names
of their choice. The question is answered only on the server itself: the connection must come from loopback, with a
loopback `Host`, and without `X-Forwarded-For`, `X-Forwarded-Host`, `Forwarded` or `Via`. A visitor's request always
carries one of these, because the proxy adds it; keep it that way when you change the proxy. The proxy's catch-all
site passes the `Host` on unchanged; the server routes by that header only, never by a forwarded-host header. Sites
with their own block in the proxy (the publish name, the relay, other sites) are not touched by the catch-all.

Limits: names are plain ASCII host names (an international name in its `xn--` form), no wildcards. The DNS lookups
use the machine's resolvers (`/etc/resolv.conf` for the TXT entry). As for operator host names, an app on a name
below a shared domain can set a cookie for that domain with JavaScript.

## Sandbox (`ORCH_PUBLISH_SANDBOX`)
- unset or empty: plain child process with the server's own rights (development and tests); the server warns at start.
  `systemd`: one transient unit per app (static, python, node). Any other value than `systemd` and `container` (also
  `Container`) stops the start. The start line in the log names the mode (`app sandbox container`). The old name
  `PUBLISH_SANDBOX` counts too when the new one is not set.
- `systemd` mode is only for a server with one workspace that has apps (ORCH-4841). Its apps, and their build and test
  steps, use the server's own network: an app can open the port of every other app without that app's link, and reach
  the admin port and the private network. So the server refuses the apps right for a second workspace (`409`; a new
  workspace made without naming rights gets no apps right). A workspace counts as long as it has the right or still
  owns a python or node app: to hand apps to another workspace, turn the right off and delete those apps first. On a
  server that already has several such workspaces, only one keeps running apps: the oldest that owns a python or node
  app (when none does, the oldest with the right). For the others deploy and move answer `403`, and an app that is not
  started says why in its log. Their files and the static apps they already have stay online. Give this
  mode only to a workspace you trust with the whole server; for several workspaces use `container`, the mode
  `install.sh` sets.
- Stopping an app (stop, redeploy, delete, sleep): it gets 5 s to end on SIGTERM, then it is killed (unit
  `TimeoutStopSec=5`, `docker stop -t 5`); a stop command that hangs longer than 15 s is followed by a kill
  (`systemctl kill --signal=SIGKILL`, `docker kill`), so `orch publish stop` always answers (ORCH-3189).
- Stopping the server (SIGTERM from `systemctl stop/restart`, or Ctrl-C): it stops every app at once the same way
  and exits, within about 20 s; the unit's `TimeoutStopSec=30` is only the backstop (ORCH-3189).
- `container`: one container per app on the Kiri engine, driven with the `docker` CLI against
  `ORCH_PUBLISH_ENGINE_SOCKET` (default `/run/kiri/docker.sock`; CLI path `ORCH_PUBLISH_DOCKER`, default `docker`).
  Per app: its own network (`orch-net-…`, one /28 from 10.213.0.0/16, never removed), port published on 127.0.0.1 only, 128 MB, 0.5 CPU (more for one app: "One app that needs more" below), 64 processes, read-only root,
  `/tmp` tmpfs, no capabilities, `no-new-privileges`, uid 61000 with the server's group (data and code folders are group-writable, mode 2770), code at `/app` (read-only), data at `/data`.
  Images `python:3.12-slim` / `node:22-slim`; build steps (venv + pip, `npm ci --omit=dev`) and test steps run in the
  same image (512 MB). Stack `docker` (needs `ORCH_PUBLISH_SANDBOX=container` AND `ORCH_PUBLISH_DOCKER_APPS=1`, off by default because image builds run in a privileged builder; otherwise "This server doesn't run apps with their own Dockerfile."): the bundle has
  a `Dockerfile`; the host builds `orch-app-<instance>-<name>:<version>-<random>`, runs it, and removes the old image after the switch.
  The Dockerfile may not use `--mount`, `--network`, `--security`, `--device` or parser directives; a built image with `dev.kiri.*` / `orch.*` labels or a `VOLUME` is refused. One image build runs at a time.
  Containers carry the labels `orch.publish.app` and `orch.publish.instance` (a hash of the data folder, so a second server on the same engine never touches them). At server start, before it answers requests, leftover step containers and containers of unknown apps of this instance are removed.
  Real-engine test: `cargo test --test container -- --ignored --test-threads=1` (nightly in CI: `real-parts.yml`).
  Scale to zero: `ORCH_PUBLISH_IDLE_SECS` (default 900 in container mode, 0 = never; other modes never sleep) stops a python/node/docker
  app that got no request for that long (the sweeper looks every `ORCH_PUBLISH_SLEEP_SWEEP_SECS`, default 30). The next request starts it
  again (one start per app, other requests wait for it; health is polled every 25 ms) and is answered when the app is healthy; if it cannot
  start, the visitor gets a 503 page and the log tail goes to the server log. Measured on the edge machine (Kiri 0.2.0): cold start of a
  small python app to first 200 = 150-230 ms; an idle app uses about 15 MB. A sleeping app keeps `status: running` and shows `awake: false`
  (the admin portal says "Sleeping"). Requests still open (SSE, long polls) keep an app awake. After a server restart, apps are not started:
  they wake on their first request. Apps must keep state in `DATA_DIR`; timers and background work stop while the app sleeps.
  After a wake the first requests arrive together: use a normal listen backlog (Python's `http.server` default of 5 is small; the templates' `ThreadingHTTPServer` is fine, or set `request_queue_size`). Requests are proxied as plain HTTP: WebSocket upgrades are not forwarded, so they do not work through `/a/<name>/` and do not keep an app awake (SSE and long polls do). At most 4 apps start at the same time. A failed wake is not retried for 30 s (visitors get the 503 page at once); a restart clears that.

## One app that needs more (ORCH-5269)
Only the operator sets these, on the server (or through the admin port); the workspace sees them in its app list.
They stay through a deploy and a move to another workspace, and go when the app is deleted.
```
orch-publish admin apps set shop --memory 512MB --cpus 1 --awake on --backup on
orch-publish admin apps set shop                      # what is set, the last backup, how it last ended
```
- Memory 128 MB to 2 GB, processors 0.5 to 2. A running app restarts when they change. All apps with more memory
  together stay under `ORCH_PUBLISH_APPS_MEMORY_MB` (4096), so they cannot take the memory of the server itself.
- Stay awake: the app never sleeps, starts with the server, and starts again when it ends by itself (after 30 s, 60 s,
  up to 10 minutes while it keeps ending). A restart, a deploy and a crash still interrupt its background work, and
  during a deploy the old and the new version run side by side for some seconds: work that must happen once (sending a
  paid order) needs its own guard in the app, for example an order number the receiver refuses twice.
- An app with stay awake or backup on does not expire. Turned off again, it has no end date until its workspace sets one.

**Backups.** With `--backup on` the app's data folder is backed up once a day; `apps backup <name>` does it now.
- The folder is copied while the app runs, then the app is held still for the seconds it takes to copy what changed, so
  a backup is one moment of the folder. SQLite opens it like after a power cut. The app must not write files only it can
  read (mode 0600): then the backup fails and says which file. Links are left out.
- Each backup is one file, sealed (AES-256-GCM) with `ORCH_PUBLISH_BACKUP_KEY_FILE` (default `app-backup.key` next to the
  app variable key). **Keep a copy of that key off the server: without it no backup opens.** On a server
  installed before this, make the key once as root:
  `install -o orch-publish -g orch-publish -m 0600 <(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n') /etc/orch-publish/app-backup.key`
- **Save both keys** in your password manager: `/etc/orch-publish/app-backup.key` (backups) and
  `/etc/orch-publish/app-env.key` (the apps' own variables; without it they are lost and must be set again). A new
  install writes each as 64 hex characters: `cat <file>` shows the text to save. A key from an older install is 32
  raw bytes, which the server keeps reading; print it as text with `od -An -tx1 <file> | tr -d ' \n'`. To restore,
  put the saved text back into the same file (mode 0600, owner `orch-publish`).
- The last 7 are kept. With the S3 store on, all of them are in it (`backups/<app>/`) and the newest 2 also in
  `<data folder>/backups/`. Without S3 they are only on the server's own disk and are lost with it.
- A backup never leaves less than `ORCH_PUBLISH_BACKUP_MIN_FREE_MB` (5120) free. A failed one is tried again after an
  hour; `ops.backup` in `GET /admin/api/apps` has `error`, and `late: true` after 36 hours without a good one.
- After an app is deleted its backups stay 30 days: deploy the app again under the same name, then restore. Backups
  belong to the workspace too (a move takes them along): one that another workspace made under the same name is
  refused without `--other-workspace`.
```
orch-publish admin apps backups shop
orch-publish admin apps restore shop <backup id>      # stops the app; --start starts it again
orch-publish admin apps restore shop --file <path>    # on a new server: the file from S3, and the key file in place
```
A restore keeps the data it replaces for a week, as `data.before-restore-<day>-…` beside it. The app stays stopped without `--start`:
it may not know any more what it did after the backup (orders sent), so look first. A backup holds the data folder only,
not the app's code or its variables. Running apps can be backed up in container mode, not in `systemd` mode.

## Container mode: host setup

Run these on the server that runs orch-publish. Apps get the internet; they cannot reach the server itself, the
private network (VPN), the local network or the cloud metadata address.

1. Install Kiri, the container engine apps run on (<https://github.com/libracoder/kiri>): download the `kiri`
   .deb for your machine and its `SHA256SUMS` from <https://github.com/libracoder/kiri/releases>, check
   `sha256sum -c SHA256SUMS --ignore-missing`, then `sudo apt install ./kiri_*.deb`. Publish is tested with
   Kiri 0.2.x (0.2.0 on the edge machine, 0.2.2 on the shared server); take the newest 0.2 release. A newer
   line (0.3 and later) is not tested yet: run "Check once after setup" below before you use it. Publish
   does not start without Kiri: `install.sh` stops with "Install Kiri first", also when you only want to
   share files.
2. Give the publish user access to the engine: `sudo kiri host-access <publish user>`. Caution: this is
   root-equivalent for that user (whoever controls the engine socket controls the machine). Only the publish user
   gets it; see the security note of the deploy.
3. Find the public network interface: `ip route show default` (the name after `dev`, used as `<public interface>`).
4. If the host uses ufw, add these rules in this order (apps live in 10.213.0.0/16, one /28 per app; change the pool
   with `ORCH_PUBLISH_APP_SUBNETS`). `<kiri0 gateway>` is the address of `kiri0` (`ip -4 addr show kiri0`). Kiri's
   image mirror port changes between runs, so the rule allows that one address, not a port. If ufw is not on yet
   and you reach the server over the private network, first allow SSH there, or `ufw enable` cuts you off:
   `sudo ufw allow in on wt0 to any port 22 proto tcp` (keep your public SSH rule too if you use one). Run the
   rules one by one: if one fails, stop and fix it before the next, so ufw is never left half set up.

```
sudo ufw allow in on kiri0 to <kiri0 gateway> proto tcp   # Kiri's builder reaches Kiri's image mirror only
sudo ufw route deny in on kiri0 to 169.254.0.0/16
sudo ufw route deny in on kiri0 to 10.0.0.0/8
sudo ufw route deny in on kiri0 to 172.16.0.0/12
sudo ufw route deny in on kiri0 to 192.168.0.0/16
sudo ufw route deny in on kiri0 to 100.64.0.0/10           # the private network (VPN)
sudo ufw route allow in on kiri0 out on <public interface>
sudo ufw route deny from 10.213.0.0/16 to 169.254.0.0/16
sudo ufw route deny from 10.213.0.0/16 to 10.0.0.0/8
sudo ufw route deny from 10.213.0.0/16 to 172.16.0.0/12
sudo ufw route deny from 10.213.0.0/16 to 192.168.0.0/16
sudo ufw route deny from 10.213.0.0/16 to 100.64.0.0/10   # the private network (VPN)
sudo ufw route allow out on <public interface> from 10.213.0.0/16
sudo ufw allow from 10.213.0.0/16 to 10.213.0.0/16 port 53 proto udp   # app DNS on its gateway only
sudo ufw allow from 10.213.0.0/16 to 10.213.0.0/16 port 53 proto tcp
sudo ufw enable                                          # or: sudo ufw reload, when ufw was already on
```

The deny rules come first so the final allow only opens the public internet. The `kiri0` denies matter for image
builds (the builder is not in the app range). Per-app networks are never removed (Kiri 0.2.0 keeps a DNS listener
on the old gateway after `docker network rm`); a redeploy reuses them. Kiri 0.2.0 also ignores
`enable_icc=false`, so apps on different networks are separated by the network and the firewall, not by that flag.
Kiri may add its own forward rules ahead of ufw's, which is why the check below is part of the setup.

### Check once after setup

Deploy a python app, then run each of these inside its container (`docker exec <container> python -c ...`, or
`docker run --rm --network <app network> python:3.12-slim ...`). Every one of them must FAIL (time out or be refused):

1. Connect to another app's container IP and port.
2. Connect to another app's published port through the app network's gateway address.
3. Connect to a private-network (VPN) address, any 100.x.y.z host that is up.
4. Connect to `169.254.169.254` (cloud metadata).
5. Connect to a port on the host that is not open to the world (for example the admin port).

Then run `ip -6 addr` (and `ip -6 route`) in the container: there must be no global or ULA IPv6 address.
Do this on the edge machine before turning container mode on for the shared server.

## Big files in S3 (`ORCH_PUBLISH_S3_*`)
Optional, for the operator: big files go to an S3-compatible store (Garage, MinIO, AWS; path-style addresses) in the
background, so they do not fill the publish disk. Users and apps notice nothing: uploads and deploys work as before,
links stay the same. All settings empty = everything stays on this disk (today's behaviour).

| Setting | |
|---|---|
| `ORCH_PUBLISH_S3_ENDPOINT` | S3 address publish talks to, no path (`https://s3.internal.example`). `http://` only for this computer or a private address (`http://10.0.0.5:3900`, a container name); any other `http://` address stops the start |
| `ORCH_PUBLISH_S3_BUCKET` | bucket; the key needs read, write, list and delete on it |
| `ORCH_PUBLISH_S3_KEY_ID`, `ORCH_PUBLISH_S3_SECRET_FILE` | access key id, and a file (mode 600) that holds its secret; never the secret inline |
| `ORCH_PUBLISH_S3_REGION` | default `garage` |
| `ORCH_PUBLISH_S3_THRESHOLD` | files at or above this move (`10MB` default; `500KB`, `1GB`); videos from 1 MB on |
| `ORCH_PUBLISH_S3_PUBLIC_URL` | optional https address in front of the bucket (`https://files.example`); only pictures, audio and video of apps open to everyone are sent there by a presigned link (60 s). It must pass the Host header on unchanged |
| `ORCH_PUBLISH_S3_PREFIX` | optional start of every object name; the leftover check looks only below it |
| `ORCH_PUBLISH_S3_APPS` | per app: `travel=off, big=50MB` (`off` = no new moves for that app) |
| `ORCH_PUBLISH_S3_CA_FILE` | optional PEM file of a private CA, for a store whose TLS is not from a public CA |

Half-set or invalid settings stop the start (fail closed). With files in S3, clearing the settings, or naming another
bucket or prefix, stops the start too and says how many files are there (they could not be served). The endpoint and
the key may change (the same bucket on a new address).

The store side: a bucket and a key with read, write, list and delete on it; no CORS needed (publish sends the
browser to the store only for a plain `<img>`, `<audio>` or `<video>` load; what a script reads, such as `fetch()`
or a `crossorigin` picture, streams through publish with its own headers). Set a lifecycle rule that
aborts unfinished multipart uploads after a day: publish aborts its own on failure, but not while the store is off.

What moves: shared files (`/f/`, ciphertext only; the key stays in the link) and files of static apps. Never: pages
(`.html`, `.htm`, `.md`), `app.toml`, files of python, node and docker apps, an app's data folder.

How: everything lands on the disk first. A mover (every minute, and right after an upload or deploy) uploads each big
file (one PUT up to 16 MB, parts above; the SHA-256 of every body goes with the request, so the store refuses a changed body),
checks its size, writes a pointer (`s3_objects` in `publish.db`), and only then removes the local copy. Object
names: `<workspace>/files/<file id>/<random>` and `<workspace>/<app>/<version folder>/<path>`; a replace or a new app
version gets new names, so a queued delete never hits a live object. A request reads the local copy first, then the
pointer: shared files and everything of private apps stream through publish (Range passed on).

Delete, replace, expiry, app removal and a new app version delete the old objects (a queue, retried while the store is
off). An upload to the store may take as long as it needs: it fails only after 60 seconds without progress, and is
tried again on the next pass. A failed upload alone does not make files in S3 unavailable; one small call to the store
then decides whether it is down. While the store cannot be reached, big uploads stay on the disk and move later; files
already in S3 answer `503` "This file is temporarily unavailable. Try again in a few minutes." with `Retry-After`, and
the file page says so.
Once a day the mover lists the store and counts objects older than a day that publish no longer knows (leftovers):
logged and shown in `GET /admin/api/storage`, never deleted by itself. `orch publish list` shows "in S3" per file
and how many files of each app are on publish and in S3.

Test against a real store by hand: `ORCH_TEST_S3_ENDPOINT=… ORCH_TEST_S3_BUCKET=… ORCH_TEST_S3_KEY_ID=…
ORCH_TEST_S3_SECRET_FILE=… cargo test --test bigfiles real_store -- --ignored` (writes and deletes below `orch-test/`).

## Plain download links (`orch publish file <file> --raw`)

For a program that cannot open a private link, such as a print shop's that fetches a PDF by its address (ORCH-5069):

    orch publish file book.pdf --raw --hours 24 --yes
    https://publish.example.com/d/f_<26 characters>/book.pdf

- **Not encrypted**: anyone with the link can download the file and the publish server can read it. The command says so
  and does nothing without `--yes`; an agent asks the person first, for each file or for a batch with every file named.
- Off for every workspace until the admin turns on "Plain download links" for it on the admin page. Turning it off stops
  its links at once (on again within their time, they work again).
- One file up to 200 MB (encrypted files have their own limit, `PUBLISH_MAX_FILE_MB`), 1 to 168 hours, never longer: it cannot be extended, replaced
  or made permanent. `orch publish delete <id>` stops it. A download that already runs is finished.
- Always a download, never shown as a page. A download that broke off can go on (`Range`, `curl -C -`).
- It counts against the workspace's files and MB like every other file, from the moment the upload starts.
- Big ones move to the S3 store like other files and are still sent through publish. Stop and expiry (hourly clean-up)
  delete the copy there too; the link itself ends on time.

The proxy in front must let 200 MB through for `/v1/files/raw`: see the two `request_body` lines in
`publish/deploy/publish.caddy` (an existing server's Caddyfile needs them once, by hand). The address is the only
protection of the file, so keep it out of every log: publish never writes it, and the Caddy block has no access log (if
you turn one on, add `log_skip /d/*`). Caddy's own error log names it when publish does not answer: the comment in
`publish.caddy` has the global `log` filter that drops the address.

## Not included
Several admins, app logs view, own databases beyond SQLite.

## Workspace profile

A workspace proposes its own description and tags with `PATCH /v1/me` (see contracts/publish-api.md); the owner approves it or keeps the current text (Approve / Keep current) in the admin portal (overview banner, "Waiting for your approval" badge, a card with current vs proposed text), and the old values stay in effect until then. Approve / Keep current are bound to the exact proposal (`rev`); a new access key drops a pending change. Same text rules as the relay. The admin "connect your agent" text ends with a line asking the agent to do this.

## Keeping, replacing and noting a file

- `orch publish extend f_… --days N` keeps a file longer (`PATCH /v1/files/<id>`); the link stays the same and an expired file is never revived.
- `orch publish file <path> --replace f_…` swaps the content behind the same link (`PUT /v1/files/<id>`). It reuses the key saved in `.orch/secrets/files/keys.json`, so it only works on the computer that shared the file; the expiry stays.
- `orch publish file <path> --note "…"` adds a one-line note (up to 280 characters) to the **encrypted** header (`crypto.md`, vector `good_with_note`). The server never sees it; the browser shows it as text.
- `orch publish list` follows the server's paging, so it shows every file, not only the first 100.
- `orch publish view --json` is the read-only "Publish" tab of the dashboard: files and apps with name and expiry, links **without** a key, and a hint to use the CLI for copy, extend and delete.

## Chat previews

A file link pasted in a chat shows a card. By default orch makes a preview on this computer when it shares a file: a
photo or picture shows a cropped copy, every other file a card with its kind ("A PDF from Finance", never the file name).
**The preview is not encrypted**: anyone with the link and some chat apps can see it. The file stays encrypted.

- `--no-preview`: chats show only "A private file from …". `--preview page` shows the first page of a PDF (macOS, or with
  `pdftoppm` installed), `--preview pixelate` a rough mosaic of a picture, `--preview-text "…"` one line of text.
- `orch publish file` prints what chats show and where the picture is kept (`.orch/run/previews/`, the last 50).
- `orch publish preview f_… --off` takes a preview away; chat apps that already showed it may keep it. `--replace` keeps
  the choice made for that link.
- Settings → Add-ons → Publish → "Show a preview in chats" (or `orch look link-previews off`) turns it off for the
  workspace and removes the previews of links shared before. Only a person can change it. The publish admin can remove any preview.
- An ended link shows "This link has ended"; it stays a 410 answer, and some chat apps show no card for that.
- An older publish server has no previews: the link works, and orch says that the admin should update it.

Format and rules: `contracts/publish-api.md` "Chat preview cards".

## Previews

After the browser decrypts a file, `/f/<id>` shows it by type (by file name ending, not by the type the sender
wrote in the header). The document is the focus: one slim header line (logo, file name, "size · until Thu 19 Nov" as a
date in the viewer's own time zone, Download, Copy link, full screen), the sender's optional note on one small line
(from the encrypted header, shown as text, click to read all of a long one; no sender or workspace name), the viewer
filling the rest of the window height (full screen with the button or the F key, Esc leaves), and a tiny footer
("Only people with this link can open the file." plus pages, pixels or lines). Publish's own blue accent, dark, system
font. The expiry comes from the `X-Orch-Expires-At` header of `/f/<id>/blob`. No inline styles or scripts (CSP).

What the page loads (ORCH-5321, files in pieces; a link from before loads whole):

- **Video and sound** start within seconds and can be skipped through. A service worker (`/f/worker.js`, only for `/f/`)
  answers the player: it fetches the pieces it asks for, opens them and hands them on. It gets the file's inner key as a
  key object it cannot read out, never the key in the link, and keeps it in memory only; when the browser stopped it, it
  asks the page again. It answers only the page's own random address, for sound and video types only.
- **Text, code, tables:** the first 1 MB. **No preview:** nothing before Download is pressed.
- **Pictures, PDF, web pages:** the whole file, with "Loading 45 of 120 MB" from 8 MB on.
- **Download** shows "45% · 203 of 450 MB downloaded" next to the name. Chrome, Edge and Firefox write straight to the
  disk; the page must stay open. Safari collects the pieces first and then saves them.
- **No service worker** (private windows, a forced reload): the page collects the pieces, with progress. In a browser
  inside an app on a phone (no worker there), a file over 100 MB says "Open this link in Safari or Chrome."
- A broken line goes on from the piece it stopped at. A file the sender replaced meanwhile says so.

| Files | Preview |
|---|---|
| png, jpg, jpeg, gif, webp, avif, bmp, ico | image (`<img>`, blob URL), size in pixels, full screen |
| svg | image, only as `<img>` (scripts in the SVG never run) |
| pdf | the browser's own PDF viewer in a frame (blob URL), page count, full screen |
| mp4, webm, mov, m4v / mp3, m4a, wav, ogg, oga, flac, aac, opus | native video / audio player, length |
| md, markdown | rendered (headings, lists, task lists, quotes, code, tables, links); raw HTML is shown as text; only http(s) and mailto links; https images are shown (no referrer), other images become their alt text |
| txt, log, py, js, ts, tsx, jsx, json (pretty-printed), yaml, toml, sh, swift, rs, go, sql, css, xml, ini, .env files, Dockerfile, Makefile, c, java, kt, rb, php, lua, … | monospace with line numbers and light highlighting (own ~40-line highlighter, no library); first 1 MB |
| csv, tsv | table, first 500 rows, column count |
| html, htm | rendered in a sandboxed frame ("Runs in a safe frame"), full screen |
| folder (`orch publish file <folder>` with at least one .html page) | the same frame, opening `index.html` or else the first page by name; with several pages a page switcher; paths resolve like on a web server rooted at the folder (subfolders, `../`, css `url()`, img/script src, `fetch()`, links between pages); CDN scripts, Google Fonts and https APIs work; "Website · N files"; Download gives a .zip |
| everything else (Word, Excel, PowerPoint, zip and other archives, programs) | card with the file name, kind and size, "No preview … yet", Download file |

Folder format: `contracts/crypto.md` "Folder bundle" (vector `contracts/vectors/publish-bundle-v1.json`). The CLI
leaves out dot files and folders (`.env`, `.git`), `node_modules`, `__pycache__`, `secrets/` folders, symlinks and secret-looking files
(`*.pem`, `*.key`, `*.p8`, `*.p12`, `*.pfx`, `id_rsa*`, `id_ed25519*`, `credentials*.json`, `secrets.*`, ...), refuses
names the viewer can't read (`\`, over 255 characters, not valid text), and prints the shared and left-out file names.
An app (`orch publish app`) leaves out the same dot files and secret-looking files (its `secrets/` code folder stays in). A single file
(`orch publish file <file>`, the dashboard's Share) follows the same rule and is refused instead (ORCH-4024): its own
name, the name a link points to, and every folder on its way (inside the workspace counted from the workspace folder,
outside it the whole path). Inside `.orch` only a ticket's files (`.orch/tickets/<id>/files/`), the files made for it
(`.orch/tickets/<id>/artifacts/`) and the dashboard's upload folder (`.orch/run/share/`) are shared.
`orch publish list` shows each file's whole link when its key is on this computer.

How HTML stays safe (for security review):
- The file page itself keeps a strict CSP: `script-src 'self'` (no inline, no eval), `img-src 'self' data: blob: https:` (https for images in markdown),
  `media-src blob:`, `frame-src 'self' blob:`, `object-src 'none'`, `base-uri 'none'`, `form-action 'none'`,
  `frame-ancestors 'none'`. All markdown, code and table output is built from escaped text; no file byte becomes markup.
- HTML runs only in `<iframe sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads
  allow-modals" src="/_/frame.html">`: no `allow-same-origin` (opaque origin: it cannot read the file page, its `#k=`
  key, cookies, storage or other files), no top navigation, no forms. Popups are allowed so links to other sites open
  in a new tab (ORCH-4145); the file page sends `Cross-Origin-Opener-Policy: same-origin`, so such a tab, also one the
  page's script opens with `window.open`, gets no handle on it (it cannot send the file page to another site).
  The key is never sent to the frame; the frame gets only the decrypted files by `postMessage` after it says ready,
  and it accepts one message, only from its parent.
- With a frame address (`ORCH_PUBLISH_FRAME_URL`, see "Frame address for HTML pages") a page that embeds something
  (`iframe` in one of its HTML or script files) loads
  `<frame address>/_/frame.html` and gets `allow-same-origin` in addition: its origin is the frame address, another
  origin than the file page, so it still cannot read the file page, its key, cookies or storage, but embedded players
  get a real origin. The file page reads the address from `<meta name="orch-frame">`, adds it to its `frame-src`,
  takes one "ready" only from that window and origin and posts the files only to that origin; the frame takes the
  files only from the public origin, once, and drops its listener before the page's own code runs. The iframe hands
  on `allow="accelerometer; autoplay; clipboard-write; encrypted-media; fullscreen; gyroscope; picture-in-picture;
  web-share"`. There the frame's CSP has no `'self'` in `script-src` (its script is inline), `media-src` adds
  `https:`, `frame-ancestors` is the public origin and the `sandbox` directive adds `allow-same-origin`; its
  `Referrer-Policy` is `strict-origin-when-cross-origin`, so embeds see only the frame address (YouTube refuses
  embeds that send no referrer).
- `/_/frame.html` has its own CSP: `default-src 'none'; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob: https:;
  style-src 'unsafe-inline' blob: https:; img-src blob: data: https:; font-src blob: data: https:; media-src blob: data:;
  connect-src blob: data: https:; frame-src https:; form-action 'none'; base-uri 'self'; frame-ancestors 'self';
  sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads allow-modals`
  (the `sandbox` directive keeps the opaque origin even if some page frames or opens it without the attribute).
  `frame-src https:` lets embedded https pages show (Google Maps works). An embed inherits the opaque origin, so video
  players that need their own (YouTube, Vimeo) stay blank; with a frame address they play (above). Inline scripts and eval are allowed there
  because shared pages need them; https: lets pages that load a CDN script, style or font work (the page can then
  reach the internet, like any web page the user opens, but it holds nothing but its own content).
- Inside the frame, `frame.js` writes the page with `document.write` and serves the folder's files: relative `src`,
  `href`, CSS `url()` and `@import` become blob: URLs, and `fetch()` / `XMLHttpRequest` of a relative path answer
  from the folder. Links are sorted when they are clicked, so ones the page's script makes later count too (ORCH-4822):
  another page of the folder opens in the frame (a link to a folder is its `index.html`), any other file downloads (a
  tab of its own would inherit the frame's sandbox, and Chrome shows no PDF there), `#part` scrolls, a file that is
  not in the folder says so on the page; links to other sites (`http(s):`, `//`, `mailto:`, `tel:`) get
  `target="_blank" rel="noopener noreferrer"`. A script that sets `location` to a file of the folder is not covered.
  Not supported: `import.meta.url` in a script file, web workers from a file of the folder, service workers.
- Scripts of the folder may import each other (ORCH-6611): `import "./x.js"`, `export ... from`, `import()` while the
  page runs, circles, and the page's own import map (`"chart": "./vendor/chart.js"`, `"kit/": "./kit/"`). As on any web
  server a file needs `./`, `../` or `/` in front. A script in the page that imports a file which is not there still asks
  the server for that name, as before. `frame.js` gives each script file a name (`orch:/<page>/<path>`) and
  lists the names in an import map; it changes only the text of an import that points to a file of the folder.
  What a hostile page could try, each with a case in `e2e/walkthrough/publish-imports.mjs`:
  - an import of a file that is not there, of `../../..`, of a path of this server or of a file on the disk: refused.
    `..` stops at the top of the folder; no name from a script file is asked from the server.
  - an import of an outside address: neither changed nor newly allowed. `https:` scripts load as before, `http:` not.
  - an import map to the server, a broken map, names such as `__proto__`: nothing opens, the page's files still load.
  - circles and 1500 files in a row: each file loads once. The text of a script is read once, in one go
    (`publish/web/frame.test.js`); the limits for a shared folder are the same, and going to another page of the folder
    gives the scripts of the page before back.
  - reading the file page or its key: the frame's sandbox and content rules did not change.
- The PDF frame is not sandboxed (Chrome's viewer refuses sandboxed frames). It is shown only when the bytes start
  with `%PDF-` (else the download card), and its blob is always typed `application/pdf` by the page, never by the
  sender, so it cannot become an HTML document. Same for images and media.

## Icons

Every orch web page has a favicon from one family (`brand/favicon-<surface>.svg` and a 180 px
`brand/apple-touch-icon-<surface>.png`): the orch orbit on a dark tile, tinted per surface so tabs are easy to tell
apart: workspace dashboard green `#2fc6a3`, publish blue `#60a5fa`, relay violet `#a78bfa`. Publish serves its copy at
`/_/favicon.svg` and `/_/apple-touch-icon.png` (public and admin), and the publish logo and admin accents use the blue.
Make the PNGs with `node e2e/walkthrough/favicon-png.mjs brand/favicon-<surface>.svg brand/apple-touch-icon-<surface>.png`.

A Rust app: `orch publish new docker --lang rust <folder>`. Hosting your own server and the reasoning: `docs/publish-templates.md`.

### Public address at first install

Run `sudo sh publish/deploy/install.sh ./orch-publish <private-ip> https://publish.example.com`.
Alternatively set `ORCH_PUBLISH_PUBLIC_ORIGIN` in the installer's environment. A re-run keeps the existing
settings file, including its origin; change that file explicitly if moving the address.
The installer renders `/etc/orch-publish/publish.caddy`. Copy its site block into `/etc/caddy/Caddyfile`,
keeping other sites, then run `sudo caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy`.
Stock Caddy does not automatically import `/etc/caddy/sites/`. Point public DNS at the server and allow
ports 80/443; keep admin ports on the private network. Check `curl --fail https://publish.example.com/health`.
