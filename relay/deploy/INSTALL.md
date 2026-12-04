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
   tag=relay-v0.1.0  # choose a published relay tag from Releases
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

## Updates and publishing releases

Download and verify the next binary, replace `/opt/orch/bin/orch-relay`, then
`sudo systemctl restart orch-relay` and check health and version. Back up data and
keys before an update. See `MOVE.md` for moving existing server data.

Maintainers: merge the installer and release changes before the first release.
After full CI and the release smoke checks required by AGENTS.md pass, set the
Cargo package version (including Cargo.lock) and create the matching `relay-vVERSION`
tag on that tested commit. The `relay-release` workflow builds Linux x86_64 and
ARM64 binaries and publishes checksums plus this deploy folder. A manual workflow
run tests the build and packaging without publishing from a branch. Relay releases
do not replace the repository's latest app release.
