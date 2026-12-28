---
name: orch-fleet
description: Use when a person wants to set up or rebuild a whole orch installation on a Linux server (relay, publish, customer workspaces) from one fleet file, asks what a fleet file would change, or writes a fleet.yaml. Not for one workspace on a laptop (use orch init) and never for a test on a production server.
metadata:
  owner: "orch"
  status: "active"
---
# orch fleet

A fleet file (`fleet.yaml`) describes one orch installation on one Linux server: the server's roles (relay,
publish, workspaces), the pinned versions with their checksums, where secrets are kept, the relay groups and the
customer workspaces. `orch fleet apply` makes the server match the file; running it again changes only what differs.

## When to use
- A person wants a whole installation (relay, publish with Kiri apps, firewall, customer workspaces, dashboards on
  the private network) set up or rebuilt on a Linux server from one file, by hand or from cloud-init.
- A person asks what a fleet file would change on a server, or whether an installation still works.
- Not for one workspace on a laptop (`orch init`), and never for a try-out on a production server.

## Recipes

    orch fleet apply fleet.yaml --plan              # what would be added, changed or kept; changes nothing (--json)
    sudo orch fleet server setup fleet.yaml         # relay, publish, Kiri, Caddy and the firewall (short: orch server setup)
    sudo orch fleet server setup --role relay --relay-host relay.example.com --private-if wt0   # the same without a file (below)
    sudo orch fleet apply fleet.yaml                # users, workspaces, add-ons, model keys, registration, dashboards
    sudo orch fleet server confirm                  # keep the last firewall change before its timer puts the old one back
    orch fleet server status                        # what this server was set up with (--json)
    sudo orch fleet server check --file fleet.yaml  # apps, admin ports and users kept apart (all|isolation|admin|users)
    orch fleet check fleet.yaml --server root@<host> --ticket <id>  # from another machine; the report goes on the ticket

Every run again changes only what differs. `--no-agent` on fleet check skips the model key check.

## Relay and publish without a file

`orch fleet server setup` with flags sets up relay, publish or both; no fleet file, versions or checksums to write:

    sudo orch fleet server setup --role relay --role publish --relay-host relay.example.com \
      --publish-host publish.example.com --private-if wt0

- More flags: `--apps kiri` (apps on publish), `--firewall off`, `--keep-public-ssh`. A file and flags together are refused.
- The versions and their checksums come from the list that ships with orch. Each download must match that list and the
  release's own one. When the list is missing, setup says so and stops: nothing is installed.
- To upgrade, update orch and run the same line again. Name everything the server runs each time; a role left out is refused.
- Keys stay in a folder on the server. For your own vault, customer workspaces or other settings write a fleet file, with
  `install: server`, and run setup with it; from then on the file rules and flags are refused.
- `sudo orch fleet server check` needs no `--file` after a setup with flags.

## Rules

- The file never holds a secret value. A model key is named by its store item (`item: model-key-kunde-a`); the
  value lives in the store. orch's secret scan refuses a file with a value that looks like a key.
- Unknown names are refused with their line, so a typo never passes; own notes start with `x-`.
- A workspace's Linux user, folder and code cannot change once it exists: add a new workspace instead.
- One server per file; one installation per server.
- A workspace with a model key needs `releases.helper_tool` (version and sha256 per processor, from the tool's
  release manifest): apply installs that helper tool once for all users and turns its
  self-update off. A new version in the file is one change; never install the tool by hand on a fleet server.
- Never try it out on a production server: use a throwaway server.

## Firewall and getting back in

`orch fleet server setup` turns the firewall on (unless `firewall: { enabled: false }`). Before it changes anything it
saves the old firewall and sets a timer (10 minutes by default, `firewall.rollback_after`) that puts the old one back,
also after a reboot (the time counts again from the boot). When the private network still works afterwards (a peer
shook hands after the change, and SSH still listens on the private address) the change stays by itself. Otherwise reconnect over the private network and run
`orch fleet server confirm` before the time it printed.

It refuses to start when SSH would be cut: the private network has no address yet, or SSH does not listen there,
and the file does not keep public SSH (`firewall.keep_public_ssh: true`).

What keeps workspace users and apps apart from the services does not depend on that timer: a rule table of its own
(`/etc/orch-fleet/guard.nft`, loaded at every boot, also with the firewall off) lets only relay, publish, Caddy and
each dashboard's own user answer on their ports, and keeps workspace users and apps away from the admin ports, Caddy's
admin address and the metadata address. It never touches SSH. `orch fleet server check` says when it is missing.

Locked out anyway: wait for the timer (the old firewall comes back), or open the server's console at the provider
(the web console of the cloud panel, no network needed), log in as root and run `ufw disable`. Then fix the cause
and run the setup again.

## Where secrets go (store)

Setup keeps the relay and publish keys (master key, admin tokens, app key, app backup key) and reads the model keys from the store of
the file. Workspace tokens are never kept: a rebuild gives each workspace a new one.

- `kind: file`: a root-only folder on the server. Simple, but the secrets sit on the same server: every run says so.
- `kind: command`: your own vault, through a small program with two words: `get <name>` prints the value (exit 3
  when the item is missing; any other failure stops the run, so a locked vault never looks empty), and
  `put <name>` takes the value on stdin. The values never go on a command line or into a log.

Recipes ship with the add-on (folder `recipes/` of the orch_fleet package); copy one to `/usr/local/bin` as root:

| Recipe | Vault | Note |
|---|---|---|
| `proton-pass.sh` | Proton Pass (`pass-cli`) | pass-cli takes a new value only on its command line: `put` refuses unless `/proc` is mounted with `hidepid=2` |
| `openbao.sh` | OpenBao (`bao`, or `BAO=vault`) | kv engine under `secret/orch`, field `value`; needs `BAO_ADDR` and a token |
| `bitwarden.sh` | Bitwarden or Vaultwarden (`bw`) | secure notes; needs `BW_SESSION` and `jq` |
| `gopass.sh` | gopass | items under `orch/` |

The first sign-in can come from `store.bootstrap`: a root-only `KEY=VALUE` file Terraform writes (mode 0600). Its
values reach only the store program. After the last run of the first boot the file is deleted, together with
every cloud-init copy that wrote it. The provider's metadata address still serves the user-data: only
root can read it there, also after the old firewall came back (a first sign-in with the firewall off is refused). Give a short-lived, single-use sign-in (OpenBao: a wrapped token or an
AppRole secret-id with few uses and a short time to live) or rotate it right after the first boot.
