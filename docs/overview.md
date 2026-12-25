# orch prototype: overview

## How the parts fit

```
 laptop / customer PC (any agent tool)                    VPS (Caddy + systemd)
 ┌───────────────────────────────┐   HTTPS   ┌────────────────────────────────┐
 │ workspace: orch CLI + skills  │──────────▶│ publish.severin.io  (orch-publish) │ files /f/, apps /a/
 │ .orch/tickets/*.json          │           ├────────────────────────────────┤
 │ add-ons (optional, e.g.       │──────────▶│ relay.severin.io    (orch-relay)   │ messages, webhooks,
 │  dashboard, automation)       │           └────────────────────────────────┘ shared skills/creds
 └───────────────────────────────┘
                                                        ▲
                                    iPhone (orch-mobile)┘  only through the relay
```

- **workspace** works alone: tickets, checklists with evidence, questions, history. No server needed.
- **workspace-addons**: optional add-ons, turned on per workspace: dashboard (your tickets and what needs you, hosts add-on tabs), Focus (live helper sessions), automation (starts agent runs), Factory, pull requests (merge queue), files, lessons, context (mails and notes), monitor (this computer), insights, usage, skills, services, browse, personal and sync ([addons.md](addons.md)).
  The core knows no add-on by name; contract in `contracts/addon-manifest.md`. Once on, an add-on feels like part of orch (same CLI rules, design, skills).
- **publish**: shares files (end-to-end encrypted) and small apps under a public link.
- **relay**: workspaces talk to each other and to the phone; webhooks; shared skills, MCP servers, credentials.
- **mobile**: answer questions, get pushes, send text or voice to a workspace inbox.

## Onboarding (same for publish and relay)

1. Install orch once per machine (the repo is public):
   macOS/Linux `curl -fsSL https://raw.githubusercontent.com/severinlindenmann/orch/main/install.sh | sh` · Windows `irm https://raw.githubusercontent.com/severinlindenmann/orch/main/install.ps1 | iex`.
   It installs `uv` if missing, then orch itself from a zip download of this repo (`uv tool install`), so no git is needed.
2. `orch init` once per project folder (`.orch/` with the local harness in `.orch/harness/`, linked skills, a local `CLAUDE.local.md`; nothing in team files, `git status` stays clean; opt-in `orch share on` writes one block into AGENTS.md).
3. Optional add-ons: `orch addon list` shows them all, e.g. `orch addon add dashboard` / `orch addon add automation` (or a local folder). Later: `orch update` (orch + all add-ons together).
4. The admin opens the portal (private network) → "Add workspace" → name, description, tags (+ rights for publish).
5. The portal shows a prompt with `orch addon add publish --yes` + `orch publish connect …` / `orch addon add relay --yes` + `orch relay connect …` (+ the onboarding line for machines without orch). The user pastes it into any agent tool.
6. Phone: relay portal → "People" → "Add person" with the workspaces they may open → "Phones and browsers" → "New phone code" → pick the person → QR / `orch://pair` link → open on the iPhone.

## Domains, ports, access

| What | Public | Local on the VPS |
|---|---|---|
| publish | `https://publish.severin.io` (workspace API, `/f/`, `/a/`, onboarding) | API `<private-network IP>:8102` (the reverse proxy forwards publish.severin.io here), admin `<private-network IP>:8411`, apps `127.0.0.1:9100–9199` |
| relay | `https://relay.severin.io` (workspace + phone API, `/webhook/`, onboarding) | API `<private-network IP>:8103` (the reverse proxy forwards relay.severin.io here), admin `<private-network IP>:8412` |
| dashboard | – | on the laptop, `127.0.0.1:8420` |

- One VPS. Caddy does TLS and proxies the public paths only. `/admin` is never routed by Caddy.
- Admin portals: open `http://<private-network IP>:8411/admin` (publish) or `:8412/admin` (relay) from the owner's devices on the private network.
  Admin token required. Never public; no SSH tunnel. The admin address is set as the private-network interface
  (`ORCH_RELAY_ADMIN_LISTEN=wt0:8412`, `ORCH_PUBLISH_ADMIN_LISTEN=wt0:8411`), so a new private address needs no
  change; see docs/live-check.md.

## Monorepo `orch`

```
contracts/          schemas, examples, vectors, API docs (this folder's contracts/)
install.sh install.ps1   one-line installers (raw.githubusercontent.com)
workspace/          Python/uv: orch CLI (tickets, addon, update, publish/relay clients) + skills orch, orch-publish, orch-relay
workspace-addons/   one folder per add-on, e.g. dashboard/, automation/, focus/, factory/ (Python/uv; each has orch-addon.toml)
publish/            Rust: server, portal, file page, onboarding scripts, deploy/
relay/              Rust: server, portal, onboarding scripts, deploy/
mobile/             Swift: project.yml (XcodeGen makes OrchMobile.xcodeproj from it), app, share and notification extensions
e2e/                scenarios (e2e-scenarios.md), Playwright, scripts
.github/workflows/
```

## CI

- `ci.yml` runs on every PR. Job `changes` (paths filter) decides which folders changed.
  It calls one reusable workflow per folder: `workspace.yml`, `addons.yml`, `publish.yml`, `relay.yml`, `mobile.yml`.
- A change in `contracts/**` runs `contracts.yml` (validate examples) **and** every consumer: workspace, addons, publish, relay, mobile.
  A change in `workspace/**` also runs `addons.yml` (add-ons call the CLI).
- Job `gate` always runs and is the only required check: green when every called job passed or was skipped.
  On a draft PR it is red on purpose; marking the PR ready starts the real run. A re-run replays its old event, runs
  in a group of its own and never cancels the PR's current run.
- Server releases: `publish-release.yml` / `relay-release.yml`, started by a tag `publish-v*` / `relay-v*` or by hand: build the Linux
  binaries and the deploy folder. No workflow touches a server: the admin updates it with `orch-server-update` (`relay/deploy/INSTALL.md`, Updates).
- e2e (`e2e.yml`) runs by hand or nightly, not on every PR.
