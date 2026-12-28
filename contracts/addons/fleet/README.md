# Fleet add-on contract (`orch fleet`)

One orch installation on one Linux server, written in one file (`fleet.yaml`): the server's roles (relay, publish,
workspaces), the pinned versions with their checksums, where the secrets are kept, the relay groups and the customer
workspaces. `orch fleet apply` makes the server match the file; a second run with the same file changes nothing.
Plan: ORCH-4400 (fleet-plan-2026-12-18.md, versions 2 and 3); epic ORCH-4399.

Schema: `fleet-file.schema.json`. Examples: `contracts/examples/fleet-file/` (JSON: a fleet file is YAML, and JSON is
YAML). Sample: `workspace-addons/fleet/src/orch_fleet/samples/fleet.yaml`.

## The file (format 1)

| Name | Meaning |
|---|---|
| `version` | 1. A file with a higher number is refused with "update orch on this server". |
| `install` | Name of the installation. The server keeps it; a file with another name is refused. |
| `servers` | Exactly one entry in format 1 (more hosts come later): `name`, `roles` (relay, publish, workspaces), `private_if` (such as wt0), `private_wait` (seconds to wait for its address, default 120), `apps` (kiri or none), `relay.host` and `publish.host` for those roles (two different names), `firewall` (`enabled` default true, `keep_public_ssh` default false, `private_udp_port`, `rollback_after` seconds; `apps: kiri` needs it on, its rules keep apps apart). |
| `releases` | `orch.commit` (40 characters) and, for each role, `relay`/`publish` and with apps `kiri`: `version` and `sha256` per processor type (x86_64, aarch64). Nothing defaults to "the newest". |
| `store` | Where secrets are kept. `kind: file` (a root-only folder, default `/var/lib/orch-fleet/store`; warned about on every run) or `kind: command` with `get` and `put` as lists of words with `{name}` for the item name; the value goes on stdin. |
| `groups` | Relay groups: `name`. |
| `workspaces` | `name`, `user` (Linux user), `folder` (full path), `code` (2 to 4 capitals or digits), `group`, `agent`, `addons`, `relay` (true/false), `publish` (false or the rights `files`, `apps`, `permanent`, `public`), `model` (`source` api or subscription, `item` = store item of the key for api, `budget.usd`, `budget.period` month or week, `subscription_fallback`), `dashboard.port`. |

Rules the add-on checks beyond the schema, each refused with the line number and what to do:
- Unknown names are refused (typo protection); names starting with `x-` are kept and never read.
- A name written twice in one place is refused.
- No secret value in the file: orch's secret scan runs on the whole text first.
- Workspace `name`, `user`, `folder`, `code` and dashboard ports are unique; ports 8102, 8103, 8410, 8411, 8412 belong
  to relay and publish, 8490 and 8491 to Kiri's own web routers (server setup moves them off 80 and 443, which are
  Caddy's), 2019 to Caddy's admin address and 9100 to 9199 to publish's apps; system users (root, orch-relay, orch-publish, kiri) are refused.
- Settings for a role the server does not have are refused, and a role needs its settings and release.
- Once a workspace exists, its `user`, `folder` and `code` cannot change.

## `orch fleet apply <file> --plan [--json]`

Shows what a run would do and changes nothing. Each object is one line: `+` new, `~` change (old -> new), `=` nothing
to change, `!` on the server but not in the file (only reported, never removed). Exit 0, or 2 when refused.
`--json`: `{"ok": true, "install", "plan": [{"action": "add|change|keep|orphan", "kind": "server|release|group|workspace",
"name", "fields"}], "warnings": []}`; refused: `{"ok": false, "refused": "<sentence>"}`.
A run without `--plan` is refused in version 0.1 (applying comes with the next parts).

## `orch server setup` with flags instead of a file

`--role relay|publish` (once or twice), `--relay-host`, `--publish-host`, `--private-if`, `--apps kiri|none`,
`--firewall on|off`, `--keep-public-ssh`. The flags stand for a format 1 file with one server, `install: server`, the file store
and no workspaces, and the same setup runs. A file and flags together are refused, so are flags on a server set up from a
file, a role that is left out later, and an orch whose list is older than what the server runs.

`releases` comes from `workspace-addons/fleet/src/orch_fleet/releases.json`, shipped with orch:
`{"schema": "orch.fleet-releases/1", "relay"|"publish"|"kiri": {"version", "sha256": {"x86_64", "aarch64"}}}`, written by
`scripts/gen_fleet_releases.py` after a release (each program downloaded and checked). `orch.commit` is the commit of the
orch that runs. A missing or broken list, or an unknown commit, stops the run before anything changes.

## Files on the server (`/var/lib/orch-fleet`, root only)

Folder 0700, files 0600, owned by root; a link, another owner or group/other rights are refused.
- `state.json`: `{"version": 1, "install", "objects": {"<kind>/<name>": {"fields": {...}, "ids": {...}}}}`: names to
  server ids and salted fingerprints, never a secret value. A cache: the servers stay the truth.
- `salt`: the random salt of the fingerprints (`fp1:` + 32 hex).
- `lock`: one run at a time; a second run is refused at once and names the process of the first.
- `journal.jsonl`: one line per step: `run`, `at`, `step`, `outcome` (ok, changed, would change, failed, skipped), `line`.
- `result.json`: how the last run ended: `run`, `ok`, `failed` (steps), `again` (the line to run again), `steps`, `at`.
- `server.json`: what `server status` shows: install, server, roles, private address, hosts, versions; `"from": "flags"`
  when it was set up with flags.
- `server-setup.yaml`: the file the flags stand for (only after a setup with flags); the daily checks read it.
- `store/`: the items of the file store.
