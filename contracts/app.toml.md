# app.toml (publish app manifest)

Every app folder has one `app.toml` at its root. `orch publish app <folder> [--days N|--permanent]` packs the folder and sends it.
Apps are temporary (default 7 days, max 90) or permanent, like files; lifetime is set at deploy, not in app.toml.

```toml
name   = "weekly-report"          # ^[a-z0-9][a-z0-9-]{0,38}[a-z0-9]$ (2-40, starts and ends with a letter or digit), becomes /a/weekly-report
about  = "Weekly ticket report"   # one line, shown in the admin portal
stack  = "python"                 # static | python | node | docker
start  = "python3 main.py"         # python/node: command that starts the server; docker: optional, overrides the image CMD
health = "/health"                # python/node/docker: GET must answer 200 within 20 s
test   = "python3 -m unittest discover -s tests"   # optional: must exit 0 before the switch
store  = "sqlite"                 # none | json | markdown | sqlite
reach  = "public"                 # public = on the internet (default); private = only on the private network
auth   = true                     # true = needs the app's private link (default); false = open to everyone who can reach it
```

`reach` and `auth` combine freely:

| | `auth = true` (default) | `auth = false` |
|---|---|---|
| `reach = "public"` (default) | internet, private link needed | internet, open link (needs the workspace right `public`) |
| `reach = "private"` | private network only, private link needed | private network only, open to everyone on it |

A private-reach app is served only on the server's private-network address (`ORCH_PUBLISH_PRIVATE_URL`, e.g.
`http://publish-vps.office.internal/a/<name>/`); on the public address it answers exactly like an app that does not exist.
A server without a private-network address refuses `reach = "private"` (`422 invalid`).

Older manifests: `public = true` means `auth = false`, `public = false` means `auth = true`. Giving `public` together with
`auth` is refused (`422 invalid`).

| Field | Required | Default |
|---|---|---|
| name, stack | yes | – |
| about | no | "" |
| start | python/node: yes; docker: optional (image CMD otherwise); static: not allowed | – |
| health | python/node/docker: yes; static: not allowed | – |
| test | no | none |
| store | no | `none` |
| reach | no | `"public"`; `"private"` needs a server with a private-network address |
| auth | no | `true`; `false` with `reach = "public"` needs the workspace right `public` |
| public | no | older spelling, see above |

## Stacks

| Stack | What the host does |
|---|---|
| static | Serves the files. `.md` files are shown as HTML in the orch style. `index.html` or `index.md` is the start page |
| python | Python 3.12. `requirements.txt` (if there) is installed into the app's own venv with `uv`. Stdlib or FastAPI |
| node | Node 22. `package.json` (if there): `npm ci --omit=dev` |
| docker | Only on a server with the container engine (Kiri). The bundle has a `Dockerfile` at its top level; the host builds it and runs the image. Any language. `test` runs inside the built image |

## Environment the host gives the app

| Var | Example | Meaning |
|---|---|---|
| `HOST` | `127.0.0.1` | Listen on `$HOST:$PORT`. `0.0.0.0` when the app runs in a container (only the host can reach that port) |
| `PORT` | `9104` | The port to listen on |
| `BASE_PATH` | `/a/weekly-report` | The app is served under this path. Use relative links (`style.css`, not `/a/<name>/style.css`): apps with `auth = true` are served under a secret address and root-absolute links get no access. Use `BASE_PATH` only where an absolute path is unavoidable, e.g. server-side redirects |
| `DATA_DIR` | `/var/lib/orch-publish/apps/weekly-report/data` (`/data` in a container) | The only writable folder; kept across deploys. Empty and read-only when `store = "none"` |
| `STORE` | `sqlite` | The store from app.toml. The app picks file names itself (`data.json`, `*.md`, `app.db`) |

### The app's own variables (keys, tokens, settings)

API keys, tokens and settings never go in the folder. The upload leaves out every file whose name starts with `.`
(`.env`) and every file whose name looks like a key or a secrets file (`secrets.*`, `credentials*.json`, `*.pem`,
`*.key`, `id_rsa`) and every folder named `secrets`, and `orch publish app` and `orch publish check` name what they left out. What is inside the
other files is not scanned; only the app's name and the paths inside are. A code file named `secrets.py` or
`secrets.js`, or a code folder named `secrets`, is left out too: give it another name. Set keys on the server instead; the app reads them like the
variables above:

    orch publish env set weekly-report OPENAI_API_KEY      # type the value (not shown), or pipe it in
    orch publish env set weekly-report --from .env         # NAME=value lines of a local file (the file stays here)
    orch publish env list weekly-report                    # names only, never values
    orch publish env unset weekly-report OPENAI_API_KEY

- Names: `[A-Z_][A-Z0-9_]{0,63}`; the names above (`PATH`, `HOME`, `LANG`, `HOST`, `PORT`, `BASE_PATH`, `DATA_DIR`,
  `STORE`) and names starting `ORCH_`, `LD_`, `DOCKER_`, `SYSTEMD_` are orch's own and refused. At most 50
  variables, 8 KB per value, 64 KB in all. A value is one line (base64 a PEM key or a file first).
- A running app restarts by itself and uses the new values; a stopped app gets them when it starts. They stay across
  new uploads and go when the app is deleted (a new app under the same name starts with none).
- The server keeps them in its own private folder (`<data>/app-env/`, 0700, files 0600), **encrypted at rest**
  (ORCH-2590: AES-256-GCM with the server's own key, `ORCH_PUBLISH_ENV_KEY_FILE`, default `<data>/app-env.key`,
  0600, which no app can read; the app's name is bound in, so a file under another app's name does not open). Names
  and set times are stored readable, values only sealed. It hands them to the app process only (systemd and the
  container engine read them from a private file of that one start, removed again once the start is over; the engine
  keeps them in the container's own settings while it runs, which only the server can read): never on a command
  line, in its answers, the admin page or orch's logs. A value is never shown again after it is saved; to change it,
  set it again. The build and `test` steps do not get them. What the app itself prints or serves is up to the app: never log or show a key.
- Setting variables is as powerful as uploading the app (the same workspace may do both). On a server without a
  sandbox (`ORCH_PUBLISH_SANDBOX` unset) apps run as the server user and could read each other's files: such a
  server is for trusted apps only.

## Browser sandbox
**Apps run sandboxed.** Every page an app serves is sandboxed by the server (`Content-Security-Policy: sandbox ...`), so
that one app can never read another app's pages. Scripts, forms, popups and downloads work. But the page has no origin of its
own: `localStorage`, `sessionStorage`, IndexedDB and cookies throw or stay empty. Keep state on the app's backend and
identify people by a link token or a typed name. `fetch()` to the app's own paths works: the server answers the cross-origin
check for apps with `auth = false`, and for apps with `auth = true` only under their own secret address. An app with `auth = true` is served under a secret
`/a/<name>/~<key>/` address (the server redirects there after the view link or cookie check). That private link, and the address
it opens, is the key to the app, as before; both change when the link is reset. The server keeps its key for these addresses in `app-cap.key` in the data folder; it must stay private to the publish user. Use relative links (`style.css`, `data.json`),
not root-absolute ones (`/a/<name>/style.css`), or they get no access. Apps with `reach = "private"` are served under a secret `~` address too, also with `auth = false` (a plain request is redirected there), so use relative links in all private-network apps. An app cannot switch the sandbox off.

## Sandbox

The server picks one of three modes with `ORCH_PUBLISH_SANDBOX`:

| Mode | How an app runs |
|---|---|
| unset | A plain child process (development and tests only) |
| `systemd` | One transient unit per app: own dynamic user, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `NoNewPrivileges`, `MemoryMax=256M`. Stacks static, python, node. Apps share the server's network, so only one workspace can have apps (docs/publish.md, Sandbox) |
| `container` | One container per app on the container engine (Kiri, Docker Engine API on `ORCH_PUBLISH_ENGINE_SOCKET`, default `/run/kiri/docker.sock`). All four stacks |

Container mode, per app: its own network (one per app, so apps cannot reach each other), port published on `127.0.0.1` only, memory 128 MB, 0.5 CPU (the server's operator can give one app more), 64
processes, read-only root with a `/tmp` tmpfs, no capabilities, `no-new-privileges`, runs as uid 61000 with the
publish server's group. Code at `/app` (read-only while running), data at `/data` (the only writable folder). python uses
`python:3.12-slim`, node `node:22-slim`; requirements are installed in a build step with network. Static apps run
no process in any mode. Listen on `$HOST`, not on a fixed `127.0.0.1`: in a container `$HOST` is `0.0.0.0` and a
loopback-only app fails its health check.

Scale to zero (container mode): an app that gets no request for 15 minutes (setting `ORCH_PUBLISH_IDLE_SECS`, 0 = never) is
stopped and starts again on the next request (about 0.2 s for a small app). Keep everything in `DATA_DIR`; timers and
background work inside the app stop while it sleeps. An app with a request still open (long poll, SSE) never sleeps.
Static apps never sleep. The API keeps `status: running` for a sleeping app and reports `awake: false`.

Templates to start from: `orch publish new <name> --stack static|python|node|docker --store …`.
Rust: `orch publish new docker --lang rust <folder>` (stack stays `docker`; see `docs/publish-templates.md`).
