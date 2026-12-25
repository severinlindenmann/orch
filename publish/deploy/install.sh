#!/bin/sh
# First install on the server (run as root): user, folders, admin token, settings, service.
# Usage: ./install.sh <binary> <private-ip or interface> <https://public-host>
# Apps run as containers on the Kiri engine (https://github.com/libracoder/kiri): install Kiri and its firewall
# rules first (docs/publish.md, "Container mode: host setup"); this script gives the publish user the engine.
# Publish needs its own host name, not the relay's (docs/publish.md, Deploy).
set -eu
[ "$#" -ge 1 ] && [ "$#" -le 3 ] || { echo "Usage: $0 <binary> <private-ip> <https://public-host>" >&2; exit 1; }
BIN="$1"; IP="${2:-127.0.0.1}"
ORIGIN="${3:-${ORCH_PUBLISH_PUBLIC_ORIGIN:-}}"
# Root writes, chowns and chmods these files below: never through a link put in their place (ORCH-5170).
no_links() {
    for f in env admin-token app-env.key publish.caddy; do
        [ ! -L "/etc/orch-publish/$f" ] || { echo "/etc/orch-publish/$f is a link; the installer does not follow it. Look where it points, put the real file in its place, then run this again." >&2; exit 1; }
    done
}
no_links
# Never source the settings file: it contains values, not shell commands.
if [ -f /etc/orch-publish/env ]; then
    ORIGIN=$(sed -n 's/^ORCH_PUBLISH_PUBLIC_ORIGIN=//p' /etc/orch-publish/env)
    echo "Keeping existing settings in /etc/orch-publish/env (including the public origin)."
fi
# EnvironmentFile permits a value enclosed in matching quotes.
case "$ORIGIN" in
    \"*\") ORIGIN=${ORIGIN#\"}; ORIGIN=${ORIGIN%\"} ;;
    \'*\') ORIGIN=${ORIGIN#\'}; ORIGIN=${ORIGIN%\'} ;;
esac
ORIGIN=${ORIGIN%/}
# A single HTTPS DNS/IPv4 authority, optionally with a port; no paths or Caddy syntax.
case "$ORIGIN" in
    *[!a-zA-Z0-9.:/-]*) echo 'Invalid public origin; use a single HTTPS host without paths or spaces.' >&2; exit 1 ;;
esac
if ! printf '%s\n' "$ORIGIN" | LC_ALL=C grep -Eq '^https://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]{1,5})?$'; then
    echo "Set a public origin such as https://publish.example.com as argument 3 or ORCH_PUBLISH_PUBLIC_ORIGIN; for an existing install, edit /etc/orch-publish/env." >&2
    exit 1
fi
AUTHORITY=${ORIGIN#https://}
case "$AUTHORITY" in
    *:*)
        PORT=${AUTHORITY##*:}
        if [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
            echo 'Invalid public origin port; use a number from 1 to 65535.' >&2
            exit 1
        fi
        ;;
esac
[ -f "$BIN" ] || { echo "Binary not found; pass the downloaded orch-publish binary as argument 1." >&2; exit 1; }
SOCK="${ORCH_PUBLISH_ENGINE_SOCKET:-/run/kiri/docker.sock}"

id orch-publish >/dev/null 2>&1 || useradd --system --home /var/lib/orch-publish --shell /usr/sbin/nologin orch-publish
install -d -o orch-publish -g orch-publish -m 0750 /var/lib/orch-publish /srv/orch-publish /srv/orch-publish/apps
# The settings folder belongs to root (older installs gave it to orch-publish): the service reads it and can put
# nothing in it. Looked at again now that nobody else can change it.
install -d -o root -g orch-publish -m 0750 /etc/orch-publish
no_links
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
ORCH_PUBLISH_BACKUP_KEY_FILE=/etc/orch-publish/app-backup.key
ORCH_PUBLISH_PUBLIC_ORIGIN=$ORIGIN
ORCH_PUBLISH_SANDBOX=container
EOF
chown orch-publish:orch-publish /etc/orch-publish/admin-token
chmod 0600 /etc/orch-publish/admin-token
# Both keys are 64 hex characters, text that can be copied (ORCH-5639); a key that is there already is never replaced.
# the key that encrypts the apps' own variables at rest (ORCH-2590): apart from the data folder, only the server reads it
[ -f /etc/orch-publish/app-env.key ] || (umask 077 && head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > /etc/orch-publish/app-env.key)
# the key that seals app backups (ORCH-5269): keep a copy off this server, without it no backup opens
[ -f /etc/orch-publish/app-backup.key ] || (umask 077 && head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > /etc/orch-publish/app-backup.key)
echo "Save both key files in your password manager:"
echo "  App variable key: cat /etc/orch-publish/app-env.key"
echo "  Backup key: cat /etc/orch-publish/app-backup.key"
printf '%s\n' "  A key from an older install is 32 raw bytes; print it as text: od -An -tx1 <file> | tr -d ' \n'"
echo "Restore the saved text to the same files with mode 0600 and owner orch-publish."
echo "Without the backup key no backup opens; without the app variable key the apps' own variables are lost."
chown orch-publish:orch-publish /etc/orch-publish/app-env.key /etc/orch-publish/app-backup.key
chmod 0600 /etc/orch-publish/app-env.key /etc/orch-publish/app-backup.key
install -m 0644 "$(dirname "$0")/orch-publish.service" /etc/systemd/system/orch-publish.service
systemctl daemon-reload && systemctl enable --now orch-publish
# the update command (run by the admin as root) and its once-a-day look for a newer version
install -m 0755 "$(dirname "$0")/orch-server-update" /opt/orch/bin/orch-server-update
install -m 0644 "$(dirname "$0")/orch-publish-update-check.service" "$(dirname "$0")/orch-publish-update-check.timer" /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now orch-publish-update-check.timer
sed "s|__PUBLIC_ORIGIN__|$ORIGIN|g" "$(dirname "$0")/publish.caddy" > /etc/orch-publish/publish.caddy
chmod 0644 /etc/orch-publish/publish.caddy
echo "Copy the site block from /etc/orch-publish/publish.caddy into /etc/caddy/Caddyfile, keeping any existing sites."
echo "Then run: caddy validate --config /etc/caddy/Caddyfile && systemctl reload caddy"
echo "Check: curl --fail $ORIGIN/health"
