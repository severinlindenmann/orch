#!/bin/sh
# First install on the VPS (run as root): user, folders, master key, admin token, service.
# Usage: ./install.sh <binary> <private-ip or interface> <https://public-host>
set -eu
umask 077
[ "$#" -ge 1 ] && [ "$#" -le 3 ] || { echo "Usage: $0 <binary> <private-ip> <https://public-host>" >&2; exit 1; }
BIN="$1"; IP="${2:-127.0.0.1}"
ORIGIN="${3:-${ORCH_RELAY_PUBLIC_ORIGIN:-}}"
# Root writes, chowns and chmods these files below: never through a link put in their place (ORCH-5170).
no_links() {
    for f in env master.key admin-token relay.caddy; do
        [ ! -L "/etc/orch-relay/$f" ] || { echo "/etc/orch-relay/$f is a link; the installer does not follow it. Look where it points, put the real file in its place, then run this again." >&2; exit 1; }
    done
}
no_links
# Never source the settings file: it contains values, not shell commands.
if [ -f /etc/orch-relay/env ]; then
    ORIGIN=$(sed -n 's/^ORCH_RELAY_PUBLIC_ORIGIN=//p' /etc/orch-relay/env)
    echo "Keeping existing settings in /etc/orch-relay/env (including the public origin)."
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
    echo "Set a public origin such as https://relay.example.com as argument 3 or ORCH_RELAY_PUBLIC_ORIGIN; for an existing install, edit /etc/orch-relay/env." >&2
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
[ -f "$BIN" ] || { echo "Binary not found; pass the downloaded orch-relay binary as argument 1." >&2; exit 1; }

id orch-relay >/dev/null 2>&1 || useradd --system --home /var/lib/orch-relay --shell /usr/sbin/nologin orch-relay
install -d -o orch-relay -g orch-relay -m 0750 /var/lib/orch-relay
# The settings folder belongs to root (older installs gave it to orch-relay): the service reads it and can put
# nothing in it. Looked at again now that nobody else can change it.
install -d -o root -g orch-relay -m 0750 /etc/orch-relay
no_links
install -d -m 0755 /opt/orch/bin && install -m 0755 "$BIN" /opt/orch/bin/orch-relay
[ -f /etc/orch-relay/master.key ] || head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > /etc/orch-relay/master.key
[ -f /etc/orch-relay/admin-token ] || head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=\n' > /etc/orch-relay/admin-token
echo "Save both secret files in your password manager:"
echo "  Master key: /etc/orch-relay/master.key (new installs: cat /etc/orch-relay/master.key)."
printf '%s\n' "  Older 32-byte raw master key: od -An -tx1 /etc/orch-relay/master.key | tr -d ' \n'"
echo "  Admin token: cat /etc/orch-relay/admin-token"
echo "Restore the saved text to the same files with mode 0600 and owner orch-relay."
echo "Without the master key, all stored messages are lost."
[ -f /etc/orch-relay/env ] || cat > /etc/orch-relay/env <<EOF
ORCH_RELAY_LISTEN=127.0.0.1:8103
ORCH_RELAY_ADMIN_LISTEN=$IP:8412
ORCH_RELAY_DATA_DIR=/var/lib/orch-relay
ORCH_RELAY_MASTER_KEY_FILE=/etc/orch-relay/master.key
ORCH_RELAY_ADMIN_TOKEN_FILE=/etc/orch-relay/admin-token
ORCH_RELAY_PUBLIC_ORIGIN=$ORIGIN
# ORCH_RELAY_APNS_KEY_FILE=/etc/orch-relay/apns.p8
EOF
chown orch-relay:orch-relay /etc/orch-relay/master.key /etc/orch-relay/admin-token
chmod 0600 /etc/orch-relay/master.key /etc/orch-relay/admin-token
install -m 0644 "$(dirname "$0")/orch-relay.service" /etc/systemd/system/orch-relay.service
systemctl daemon-reload && systemctl enable --now orch-relay
# the update command (run by the admin as root) and its once-a-day look for a newer version
install -m 0755 "$(dirname "$0")/orch-server-update" /opt/orch/bin/orch-server-update
install -m 0644 "$(dirname "$0")/orch-relay-update-check.service" "$(dirname "$0")/orch-relay-update-check.timer" /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now orch-relay-update-check.timer
sed "s|__PUBLIC_ORIGIN__|$ORIGIN|g" "$(dirname "$0")/relay.caddy" > /etc/orch-relay/relay.caddy
chmod 0644 /etc/orch-relay/relay.caddy
echo "Copy the site block from /etc/orch-relay/relay.caddy into /etc/caddy/Caddyfile, keeping any existing sites."
echo "Then run: caddy validate --config /etc/caddy/Caddyfile && systemctl reload caddy"
echo "Check: curl --fail $ORIGIN/health"
