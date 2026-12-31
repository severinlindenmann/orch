# Install a relay on a fresh server

Use Linux (Ubuntu 24.04 or newer), systemd, and the binary for the server's CPU:
`uname -m` prints `x86_64` or `aarch64`. Install Caddy, curl and tar using your
server's package manager first. Set up a DNS name pointing at the public server
address and allow TCP 80/443. The admin listener must stay on the private network;
do not open TCP 8412 to the internet.

1. Open https://github.com/severinlindenmann/orch/releases and choose a `relay-v*`
   release. Downloads are public and do not need `gh` or a GitHub account. Set the
   exact tag and CPU below, then download and verify the matching files:

   ```sh
   tag=relay-v0.4.0  # choose a published relay tag from Releases
   arch=x86_64     # or aarch64, matching uname -m
   base="https://github.com/severinlindenmann/orch/releases/download/$tag"
   for file in "orch-relay-linux-$arch" "orch-relay-linux-$arch.sha256" \
       "relay-deploy-$tag.tar.gz" "relay-deploy-$tag.tar.gz.sha256"; do
       curl --fail --location --output "$file" "$base/$file" || exit 1
   done
   sha256sum --check "orch-relay-linux-$arch.sha256" || exit 1
   sha256sum --check "relay-deploy-$tag.tar.gz.sha256" || exit 1
   tar -xzf "relay-deploy-$tag.tar.gz"
   chmod +x "orch-relay-linux-$arch"
   "./orch-relay-linux-$arch" --version
   ```

   The version includes the source commit. Keep it with your server inventory.

2. Substitute your private-network IP and public HTTPS origin below:

   ```sh
   sudo sh deploy/install.sh "./orch-relay-linux-$arch" 100.64.0.2 https://relay.example.com
   ```

   This creates the service user, data directory, master key, admin token and
   systemd service. Back up `/etc/orch-relay/master.key` into your password manager;
   losing it makes stored messages unreadable. Do not paste keys or tokens into
   tickets or logs. Re-running the installer preserves existing settings and keys.

3. Copy the site block from `/etc/orch-relay/relay.caddy` into
   `/etc/caddy/Caddyfile`, keeping existing sites. Stock Caddy does not automatically
   load `/etc/caddy/sites/`. Validate before reloading:

   ```sh
   sudo caddy validate --config /etc/caddy/Caddyfile
   sudo systemctl reload caddy
   curl --fail --retry 5 --retry-connrefused http://127.0.0.1:8103/health
   curl --fail https://relay.example.com/health
   ```

   Health starts with `ok` and includes the same commit as `--version`. If the
   service fails, inspect `sudo journalctl -u orch-relay -n 50` on the server. If
   HTTPS fails, check DNS and ports 80/443 before retrying; do not disable TLS checks.

4. From your private network, open `http://100.64.0.2:8412/admin` and use the admin
   token kept in `/etc/orch-relay/admin-token`. The public Caddy block proxies only
   port 8103. Verify that port 8412 is unreachable from outside the private network.

## Updates

The admin page shows the version that runs (sidebar) and, on Overview, a note when a newer one is published. The
server looks once a day (`orch-relay-update-check.timer`); the look reads one small file from the relay's GitHub
releases and changes nothing. To update, run this on the server:

```sh
sudo /opt/orch/bin/orch-server-update relay
```

It downloads the newest program for this server's CPU from the relay's GitHub release over HTTPS, compares its SHA-256
with the published one, keeps the old program as `/opt/orch/bin/orch-relay.previous`, swaps, restarts the service and
waits until `/health` answers with the new version. If it does not answer in about a minute, the old program is put back
and started again. Data and settings are never touched. Add `--check` to only look. Only one update runs at a time,
and only root can run it: the relay itself runs without rights to its own program and has no button that installs.

Connected workspaces notice the new release by themselves: within about five minutes their next inbox pull sees the
new version on `/health` and reads what the relay now serves again (for example `seq` for the phones' unread counts).
Nobody has to run `orch relay refresh` after an update.

Back up data and keys before an update (`MOVE.md` shows how). To go back by hand:
`sudo install -m 0755 /opt/orch/bin/orch-relay.previous /opt/orch/bin/orch-relay && sudo systemctl restart orch-relay`.

What the check covers: the download comes from GitHub over HTTPS and matches the published SHA-256. It is as
trustworthy as the GitHub repository's releases; there is no second, independent proof of the program.

A server installed before version 0.2.0 has no update command yet. Add it once from a downloaded deploy folder
(step 1 above), then use it for every later update:

```sh
sudo install -m 0755 deploy/orch-server-update /opt/orch/bin/orch-server-update
sudo install -m 0644 deploy/orch-relay-update-check.service deploy/orch-relay-update-check.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now orch-relay-update-check.timer
```

The update command replaces the program only. Changes to the deploy folder itself (service file, Caddy block, this
command) come with a release's deploy folder and are named in its notes. When the program is the newest one and the
service file or this command on the server is not the release's, the command says so and prints the line that takes
them (from releases that name the two files in their versions file); it never replaces them itself.

Service sandbox (ORCH-4311): `orch-relay.service` and `orch-publish.service` run in a tight systemd sandbox (no
capabilities, own user namespace, a system call filter; `systemd-analyze security orch-relay` scores about 1.1, publish
about 1.3). A server installed before it gets it by copying the new service file from a release's deploy folder
(this replaces the old file, so carry any own edit of it into a drop-in first):
`sudo install -m 0644 deploy/orch-relay.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl
restart orch-relay`; for publish the same with `deploy/orch-publish.service` from the publish release and
`orch-publish`. Then remove a drop-in that only repeated these sandbox lines; keep one that opens a right again on
purpose, such as the private port 80 drop-in (`docs/publish.md`, Private-network listener).

## Publishing releases

Maintainers: after full CI and the release smoke checks required by AGENTS.md pass, set the Cargo package version
(including Cargo.lock) and create the matching `relay-vVERSION` tag on that tested commit. The `relay-release`
workflow builds Linux x86_64 and ARM64 binaries and publishes checksums plus this deploy folder as a release that
never changes afterwards. It then writes `relay-latest.json` (version, commit, one SHA-256 per CPU, of the
service file and of the update command; made by
`deploy/versions-file.sh`) to the fixed `relay-latest` release: that file is what servers read, as a plain download.
An older tag never replaces a newer entry, and a tag on a commit that is not on develop or main is refused before
anything is published; that check (`deploy/release-source.sh`) is read from the develop branch, not from the tagged
commit. What really guards a release is the right to write to the GitHub repository: the workflow file runs as the
tagged commit has it, and an account with write access can push a release tag or replace a release's files by hand.
Limiting that to the owner is a GitHub setting (a tag rule for the release tags, releases that cannot be changed), not
something this folder can do. A manual workflow run tests the build and packaging without publishing
from a branch. Relay releases do not replace the repository's latest app release. Publish works the same way with
`publish-vVERSION` tags (`publish-release` workflow, `publish-latest.json`).

After a relay or publish release, bring the list of checksums that ships with orch up to date (`orch server setup` with
flags installs from it) and send the changed file as a pull request:
`cd workspace-addons/fleet && uv run python ../../scripts/gen_fleet_releases.py`. Until then setup installs the version before.
