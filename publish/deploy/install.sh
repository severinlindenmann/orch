#!/bin/sh
# First install on the server (run as root): user, folders, admin token, settings, service.
# Usage: ./install.sh <path-to-orch-publish-binary> <private-ip>
# Apps run as containers on the Kiri engine (https://github.com/libracoder/kiri): install Kiri and its firewall
# rules first (docs/publish.md, "Container mode: host setup"); this script gives the publish user the engine.
# Publish needs its own host name, not the relay's (docs/publish.md, Deploy).
set -eu
BIN="$1"; IP="$2"; SOCK="${ORCH_PUBLISH_ENGINE_SOCKET:-/run/kiri/docker.sock}"
id orch-publish >/dev/null 2>&1 || useradd --system --home /var/lib/orch-publish --shell /usr/sbin/nologin orch-publish
install -d -o orch-publish -g orch-publish -m 0750 /var/lib/orch-publish /etc/orch-publish /srv/orch-publish /srv/orch-publish/apps
command -v kiri >/dev/null || { echo "Install Kiri first: the .deb from https://github.com/libracoder/kiri/releases (0.2.x; docs/publish.md, Container mode: host setup)." >&2; exit 1; }
[ "$(stat -c %G "$SOCK" 2>/dev/null)" = kiri ] || { echo "$SOCK is not the Kiri engine socket (group kiri); apps must not run on a plain Docker engine." >&2; exit 1; }
kiri host-access orch-publish
runuser -u orch-publish -- docker -H "unix://$SOCK" info >/dev/null || { echo "orch-publish cannot reach the Kiri engine." >&2; exit 1; }
install -d -m 0755 /opt/orch/bin && install -m 0755 "$BIN" /opt/orch/bin/orch-publish
[ -f /etc/orch-publish/admin-token ] || head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=\n' > /etc/orch-publish/admin-token
[ -f /etc/orch-publish/env ] || cat > /etc/orch-publish/env <<EOF
ORCH_PUBLISH_LISTEN=127.0.0.1:8102
ORCH_PUBLISH_ADMIN_LISTEN=$IP:8411
ORCH_PUBLISH_PRIVATE_LISTEN=$IP:8410
ORCH_PUBLISH_PRIVATE_URL=http://$IP:8410
ORCH_PUBLISH_ENGINE_SOCKET=$SOCK
ORCH_PUBLISH_DATA_DIR=/var/lib/orch-publish
ORCH_PUBLISH_APPS_DIR=/srv/orch-publish/apps
ORCH_PUBLISH_ADMIN_TOKEN_FILE=/etc/orch-publish/admin-token
ORCH_PUBLISH_ENV_KEY_FILE=/etc/orch-publish/app-env.key
ORCH_PUBLISH_PUBLIC_ORIGIN=https://publish.severin.io
ORCH_PUBLISH_SANDBOX=container
EOF
chown orch-publish:orch-publish /etc/orch-publish/admin-token
chmod 0600 /etc/orch-publish/admin-token
# the key that encrypts the apps' own variables at rest (ORCH-2590): apart from the data folder, only the server reads it
[ -f /etc/orch-publish/app-env.key ] || (umask 077 && head -c 32 /dev/urandom > /etc/orch-publish/app-env.key)
chown orch-publish:orch-publish /etc/orch-publish/app-env.key
chmod 0600 /etc/orch-publish/app-env.key
install -m 0644 "$(dirname "$0")/orch-publish.service" /etc/systemd/system/orch-publish.service
systemctl daemon-reload && systemctl enable --now orch-publish
echo "Add the Caddy site (deploy/publish.caddy into /etc/caddy/sites/), then: curl -s localhost:8102/health"
