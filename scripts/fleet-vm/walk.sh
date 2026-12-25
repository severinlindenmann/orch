#!/bin/bash
# End-to-end walk of the fleet add-on (ORCH-4486) on the test machine orch-edge, never on a production server.
#
#   scripts/fleet-vm/walk.sh <debian-13|ubuntu-24.04> <orch commit | branch:<name>>
#   (next to it: walk.tf, walk-guard.sh and walk-fleet.yaml.in; the template comes from the commit, or WALK_TEMPLATE=<file>)
#
# 1. An outside host (incus container): the other end of the private network (WireGuard wt0), the secret store
#    (a small program behind ssh: a rebuilt server finds its keys there) and the place fleet check runs from.
# 2. The server: a VM whose user-data is the fleet template rendered by OpenTofu's templatefile, plus one part of
#    its own that joins the private network (as the docs say: its own cloud-init part). Nothing else goes in.
# 3. Then: cloud-init status --wait and the result marker, fleet check from the outside host, rerun of the first
#    boot (nothing to change), kill-and-rerun of apply, reboot, the firewall rollback timer firing, then what must
#    still hold with no firewall at all (walk-guard.sh), a grep for every
#    secret value over all logs, destroy and rebuild (same keys from the store), fleet check again.
# Lines starting with RESULT are the evidence (also in results.txt). Logs of every phase go to logs/<phase>/.
# Takes the harness lock (one VM run at a time with vm.sh). WALK_KEEP=1 keeps both machines for a look;
# WALK_PHASES picks what follows the first boot (default: "rerun kill reboot rollback rebuild"), so machines side by
# side can share the walk; the first boot, its check and the secret grep always run.
# WALK_FILE=walk-fleet-relay.yaml.in walks a server without publish; WALK_MEMORY and WALK_CPU size the server.
set -uo pipefail

SYSTEM=${1:?usage: walk.sh <debian-13|ubuntu-24.04> <orch commit>}
COMMIT=${2:?usage: walk.sh <debian-13|ubuntu-24.04> <orch commit>}
case "$SYSTEM" in
  ubuntu-24.04) IMAGE=images:ubuntu/24.04/cloud ;;
  debian-13) IMAGE=images:debian/13/cloud ;;
  *) echo "System: debian-13 or ubuntu-24.04" >&2; exit 2 ;;
esac
HERE=$(cd "$(dirname "$0")" && pwd)

STATE=${XDG_STATE_HOME:-$HOME/.local/state}/fleet-vm
mkdir -p "$STATE"
exec 9>"$STATE/lock"
echo "Waiting for the harness lock ..."
flock 9
if [[ "$COMMIT" == branch:* ]]; then  # the branch's newest commit when the lock is ours (others push meanwhile)
  COMMIT=$(git ls-remote https://github.com/severinlindenmann/orch "refs/heads/${COMMIT#branch:}" | cut -f1)
fi
[[ "$COMMIT" =~ ^[0-9a-f]{40}$ ]] || { echo "The commit must be the full 40-character id (or branch:<name>)." >&2; exit 2; }
echo "orch commit: $COMMIT"
W=$STATE/walk-$SYSTEM-$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$W/logs" && chmod 700 "$W"
TPL=${WALK_TEMPLATE:-$W/cloud-init.yaml.tftpl}  # default: the template of the commit under test
[ -n "${WALK_TEMPLATE:-}" ] || curl -fsSL -o "$TPL" \
  "https://raw.githubusercontent.com/severinlindenmann/orch/$COMMIT/workspace-addons/fleet/src/orch_fleet/templates/cloud-init.yaml.tftpl" \
  || { echo "Could not fetch the template of $COMMIT." >&2; exit 2; }
T=fleet-walk-${SYSTEM//./}
O=fleet-walk-outside
T_IP=100.90.0.10
O_IP=100.90.0.1
OUT_ORCH=/root/orch
FLEETPY="PYTHONPATH=$OUT_ORCH/workspace-addons/fleet/src uv run -q --project $OUT_ORCH/workspace --no-dev --with pyyaml python -P -m orch_fleet"
SERVERPY="/opt/orch/fleet/current/venv/bin/python -P -m orch_fleet"
exec > >(tee -a "$W/walk.log") 2>&1

R() { echo "RESULT $*" | tee -a "$W/results.txt"; }
say() { echo "== $(date -u +%H:%M:%S) $*"; }
remove() { incus delete --force "$T" >/dev/null 2>&1 || true; incus delete --force "$O" >/dev/null 2>&1 || true; }
finish() {
  rm -f "$W/secret-values"  # the values grep used; never kept
  [ "${WALK_KEEP:-0}" = 1 ] || remove
  echo "Walk folder: $W"
}
remove
trap finish EXIT
ox() { incus exec "$O" -- "$@"; }
tx() { incus exec "$T" -- "$@"; }
PHASES=" ${WALK_PHASES:-rerun kill reboot rollback rebuild} "
phase() { [[ "$PHASES" == *" $1 "* ]]; }
# A long command runs inside the server on its own and is asked about, so a dropped incus connection (seen 22 Dec:
# "tls: bad record MAC") neither ends it nor counts as its result.  tstart <name> <command>; twait <name> <log file>
tstart() {
  tx sh -c "rm -f /root/$1.rc; setsid sh -c '( $2 ) > /root/$1.log 2>&1; echo \$? > /root/$1.rc' >/dev/null 2>&1 </dev/null &"
}
twait() {
  local rc=""
  for _ in $(seq 1 1440); do
    rc=$(tx cat "/root/$1.rc" 2>/dev/null) && [ -n "$rc" ] && break; rc=""; sleep 5
  done
  for _ in 1 2 3 4 5; do tx cat "/root/$1.log" > "$2" 2>/dev/null && break; sleep 5; done
  return "${rc:-124}"
}

# --- OpenTofu, pinned by checksum, renders the template like a Terraform user ------------------------------------
TOFU_V=1.13.12
case "$(uname -m)" in
  aarch64) TOFU_A=arm64 TOFU_SHA=b7e63253f186194c3b6f3a394dc6b80ee3eda728d65014997cc38cec9d40f6cc ;;
  x86_64) TOFU_A=amd64 TOFU_SHA=8b3aaaedb04ee0744419d9af85b19f86f7c2e9573c1624bb6cadd3d7ed4634db ;;
esac
TOFU=$STATE/bin/tofu-$TOFU_V
if [ ! -x "$TOFU" ]; then
  mkdir -p "$STATE/bin" && z=$STATE/bin/tofu.zip
  curl -fsSL -o "$z" "https://github.com/opentofu/opentofu/releases/download/v$TOFU_V/tofu_${TOFU_V}_linux_$TOFU_A.zip"
  echo "$TOFU_SHA  $z" | sha256sum -c - || exit 1
  python3 -c 'import sys,zipfile; zipfile.ZipFile(sys.argv[1]).extract("tofu", sys.argv[2])' "$z" "$STATE/bin"
  mv "$STATE/bin/tofu" "$TOFU" && chmod 755 "$TOFU" && rm -f "$z"
fi

# --- 1. the outside host -----------------------------------------------------------------------------------------
say "outside host $O"
incus launch images:debian/13/cloud "$O" >/dev/null || exit 1
for _ in $(seq 1 60); do ox cloud-init status --wait >/dev/null 2>&1 && break; sleep 2; done
ox sh -c 'export DEBIAN_FRONTEND=noninteractive; apt-get -q update && apt-get -q install -y wireguard-tools \
  openssh-server openssh-client git curl python3 python3-yaml' >/dev/null || { R "FAIL outside packages"; exit 1; }
# keys: WireGuard both ends, the server's store sign-in (ssh key), the outside host's key for root on the server
ox sh -c 'umask 077; mkdir -p /root/walk && cd /root/walk && wg genkey > o.key && wg pubkey < o.key > o.pub &&
  wg genkey > t.key && wg pubkey < t.key > t.pub && ssh-keygen -q -t ed25519 -N "" -C walk-store -f store &&
  ssh-keygen -q -t ed25519 -N "" -C walk-outside -f /root/.ssh/id_ed25519'
O_LAN=$(ox sh -c "ip -4 -o addr show scope global | awk '{print \$4}' | cut -d/ -f1 | head -1")
ox sh -c "cat > /etc/wireguard/wt0.conf <<EOF
[Interface]
Address = $O_IP/24
ListenPort = 51820
PrivateKey = \$(cat /root/walk/o.key)
[Peer]
PublicKey = \$(cat /root/walk/t.pub)
AllowedIPs = $T_IP/32
EOF
chmod 600 /etc/wireguard/wt0.conf && wg-quick up wt0" >/dev/null 2>&1 || { R "FAIL outside WireGuard (in a container)"; exit 1; }
# the store: user vault, a forced command, items in a folder only vault reads
ox sh -c 'id vault >/dev/null 2>&1 || useradd -m -s /bin/sh vault; install -d -o vault -m 700 /var/lib/walk-vault
cat > /usr/local/bin/walk-vault <<"EOF"
#!/bin/sh
# get <name> prints the value (exit 3 when missing); put <name> takes it on stdin
set -eu
set -- $SSH_ORIGINAL_COMMAND
case "${2:-}" in ""|*[!A-Za-z0-9._/-]*|*..*) exit 2 ;; esac
f=/var/lib/walk-vault/$(printf %s "$2" | tr / _)
case "$1" in
  get) [ -f "$f" ] || exit 3; cat "$f" ;;
  put) umask 077; cat > "$f.new" && mv "$f.new" "$f" ;;
  *) exit 2 ;;
esac
EOF
chmod 755 /usr/local/bin/walk-vault
install -d -o vault -m 700 /home/vault/.ssh
echo "restrict,command=\"/usr/local/bin/walk-vault\" $(cat /root/walk/store.pub)" > /home/vault/.ssh/authorized_keys
chown vault /home/vault/.ssh/authorized_keys; chmod 600 /home/vault/.ssh/authorized_keys
systemctl enable --now ssh' >/dev/null 2>&1
# orch at the commit and uv (checked) for fleet check
ox sh -c "set -e; a=\$(uname -m); cd /root/walk
  case \$a in x86_64) s=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9 ;;
              aarch64) s=8c02faed8eca1fba99194a9ee56c4795ff78d894bb28559cc2898257d7a88fef ;; esac
  curl -fsSL -o uv.tgz https://github.com/astral-sh/uv/releases/download/0.14.0/uv-\$a-unknown-linux-gnu.tar.gz
  echo \"\$s  uv.tgz\" | sha256sum -c - >/dev/null && tar -xzf uv.tgz && install -m 755 uv-\$a-unknown-linux-gnu/uv /usr/local/bin/uv
  git init -q $OUT_ORCH
  for n in 1 2 3 4 5; do git -C $OUT_ORCH fetch -q --depth 1 https://github.com/severinlindenmann/orch $COMMIT && break; sleep 10; done
  git -C $OUT_ORCH checkout -q FETCH_HEAD
  cd $OUT_ORCH/workspace && uv sync -q --no-dev" >/dev/null 2>&1 || { R "FAIL outside orch and uv"; exit 1; }
R "outside host up: WireGuard $(ox wg show wt0 listen-port) on $O_LAN, store and orch $(ox git -C $OUT_ORCH rev-parse --short HEAD)"

# --- 2. the server's user-data: the rendered template + the private network part --------------------------------
say "render the template with OpenTofu $TOFU_V"
sed "s/@COMMIT@/$COMMIT/" "$HERE/${WALK_FILE:-walk-fleet.yaml.in}" > "$W/fleet.yaml"
mkdir -p "$W/tf" && cp "$HERE/walk.tf" "$W/tf/main.tf"
BOOT="WALK_STORE_KEY_B64=$(ox base64 -w0 /root/walk/store)"
(cd "$W/tf" && "$TOFU" init -input=false >/dev/null && TF_VAR_bootstrap_env="$BOOT" "$TOFU" apply -input=false \
  -auto-approve -var fleet_yaml="$W/fleet.yaml" -var template="$TPL" >/dev/null \
  && "$TOFU" output -raw user_data > "$W/user-data-template.yaml") || { R "FAIL tofu render"; exit 1; }
rm -f "$W/tf/terraform.tfstate"*  # holds the rendered sign-in
R "template rendered by OpenTofu $TOFU_V: $(wc -l < "$W/user-data-template.yaml") lines"

O_HOSTKEY=$(ox cat /etc/ssh/ssh_host_ed25519_key.pub | awk '{print $1, $2}')
CADDY_ROOT=/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt  # Caddy's own CA (.internal names)
cat > "$W/user-data-private.yaml" <<EOF
#cloud-config
# The private network part (in real life: the NetBird join). Lists add to the template's, never replace them.
merge_how:
  - name: list
    settings: [append]
  - name: dict
    settings: [no_replace, recurse_list]
packages: [wireguard-tools, openssh-server]
bootcmd:
  - |
    set -e
    mkdir -p /etc/systemd/network
    cat > /etc/systemd/network/50-wt0.netdev <<'X'
    [NetDev]
    Name=wt0
    Kind=wireguard
    [WireGuard]
    PrivateKey=$(ox cat /root/walk/t.key)
    ListenPort=51820
    [WireGuardPeer]
    PublicKey=$(ox cat /root/walk/o.pub)
    Endpoint=$O_LAN:51820
    AllowedIPs=$O_IP/32
    PersistentKeepalive=25
    X
    printf '[Match]\nName=wt0\n[Network]\nAddress=$T_IP/24\n' > /etc/systemd/network/50-wt0.network
    chown root:systemd-network /etc/systemd/network/50-wt0.netdev && chmod 640 /etc/systemd/network/50-wt0.netdev
    modprobe wireguard || true  # loaded before networkd needs it: on a slow VM networkd gave up waiting (22 Dec)
    systemctl enable systemd-networkd >/dev/null 2>&1 || true
    systemctl restart systemd-networkd && networkctl reload || true
    install -d -m 700 /root/.ssh
    grep -qF walk-outside /root/.ssh/authorized_keys 2>/dev/null || echo "$(ox cat /root/.ssh/id_ed25519.pub)" >> /root/.ssh/authorized_keys
    chmod 600 /root/.ssh/authorized_keys
    usermod -p '*' root
    # The test host names (in real life: public DNS) and trust in Caddy's own CA, which certifies .internal names
    # (in real life: a public certificate). Nothing of the fleet template changes.
    grep -q fleetwalk /etc/hosts || echo '127.0.0.1 relay.fleetwalk.internal publish.fleetwalk.internal' >> /etc/hosts
    printf '[Path]\\nPathExists=$CADDY_ROOT\\n[Install]\\nWantedBy=multi-user.target\\n' > /etc/systemd/system/walk-trust-caddy.path
    printf '[Service]\\nType=oneshot\\nExecStart=/bin/sh -c "cp $CADDY_ROOT /usr/local/share/ca-certificates/walk-caddy.crt && update-ca-certificates"\\n' > /etc/systemd/system/walk-trust-caddy.service
    # networkd that timed out leaves wt0 without its peer: make it again until the peer is there
    cat > /usr/local/sbin/walk-wt0 <<'X'
    #!/bin/sh
    for _ in \$(seq 1 90); do
      if command -v wg >/dev/null; then
        wg show wt0 peers 2>/dev/null | grep -q . && exit 0
        ip link del wt0 2>/dev/null; systemctl restart systemd-networkd
      fi
      sleep 20
    done
    exit 1
    X
    chmod 755 /usr/local/sbin/walk-wt0
    # Type=simple: cloud-init's last stage installs wg and waits for multi-user.target, so this must not hold it up
    printf '[Service]\\nType=simple\\nExecStart=/usr/local/sbin/walk-wt0\\n[Install]\\nWantedBy=multi-user.target\\n' > /etc/systemd/system/walk-wt0.service
    systemctl daemon-reload || true  # this early in boot: never wait on a start (it would deadlock cloud-init)
    systemctl enable walk-trust-caddy.path && systemctl --no-block start walk-trust-caddy.path
    systemctl enable walk-wt0.service && systemctl --no-block start walk-wt0.service
write_files:
  - path: /usr/local/bin/orch-store-walk
    permissions: "0755"
    content: |
      #!/bin/sh
      # The walk's store program: get|put <name> on the outside host over the private network. The first sign-in
      # (WALK_STORE_KEY_B64, from the fleet bootstrap file) is kept in root's folder, as a store CLI keeps its login.
      set -eu
      key=/root/.config/orch-store-walk/key
      if [ ! -f "\$key" ] && [ -n "\${WALK_STORE_KEY_B64:-}" ]; then
        umask 077; mkdir -p "\${key%/*}"; printf %s "\$WALK_STORE_KEY_B64" | base64 -d > "\$key"
      fi
      [ -f "\$key" ] || { echo "orch-store-walk: not signed in" >&2; exit 1; }
      exec ssh -i "\$key" -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=yes \
        -o UserKnownHostsFile=/etc/orch-store-walk/known_hosts vault@$O_IP "\$1" "\$2"
  - path: /etc/orch-store-walk/known_hosts
    content: |
      $O_IP $O_HOSTKEY
EOF
python3 - "$W/user-data-template.yaml" "$W/user-data-private.yaml" > "$W/user-data.mime" <<'PY'
import sys
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
m = MIMEMultipart()
for f in sys.argv[1:]:
    p = MIMEText(open(f).read(), "cloud-config")
    p.add_header("Content-Disposition", "attachment", filename=f.rsplit("/", 1)[-1])
    m.attach(p)
print(m.as_string())
PY
chmod 600 "$W"/user-data*

# the values a log must never show: the sign-in, the WireGuard keys; the store's items are added after each boot
{ echo "${BOOT#*=}"; ox cat /root/walk/t.key; ox cat /root/walk/o.key; ox sed -n 3p /root/walk/store; } > "$W/secret-values"
chmod 600 "$W/secret-values"

wait_up() {  # the server's agent answers and cloud-init ended; the incus agent of a slow nested VM can drop for a
  # while (seen after a reboot: 25 min), so ask again, up to 2 h
  local st=""
  for _ in $(seq 1 720); do
    st=$(tx cloud-init status 2>/dev/null | awk '/^status:/{print $2}')
    case "$st" in done|error|disabled|degraded) return 0 ;; esac
    sleep 10
  done
  return 1
}

boot() {  # $1 = phase name: launch the server from the user-data, wait for cloud-init, read the marker
  say "boot $1: $T from $IMAGE"
  incus launch "$IMAGE" "$T" --vm -c limits.memory="${WALK_MEMORY:-3GiB}" -c limits.cpu="${WALK_CPU:-2}" \
    -c security.secureboot=false -d root,size="${WALK_DISK:-16GiB}" \
    -c cloud-init.user-data="$(cat "$W/user-data.mime")" >/dev/null || { R "FAIL $1: launch"; return 1; }
  local t0=$(date +%s)
  wait_up
  R "$1: cloud-init $(tx cloud-init status 2>&1 | tail -1) after $(( $(date +%s) - t0 )) s"
  R "$1: result marker $(tx cat /var/lib/orch-fleet/result.json 2>/dev/null | python3 -c 'import json,sys
d=json.load(sys.stdin); print({k: d.get(k) for k in ("ok", "failed", "again", "steps")})' 2>&1)"
  # the outside host trusts the new server's ssh key (read through incus, not over the network)
  ox sh -c "echo '$T_IP $(tx cat /etc/ssh/ssh_host_ed25519_key.pub 2>/dev/null | awk '{print $1, $2}')' > /root/.ssh/known_hosts"
  # the outside host reaches the server's public side by its LAN address (a rebuilt server gets a new one) and
  # trusts the server's own Caddy CA (in real life: public DNS and a public certificate)
  ox sh -c "sed -i '/fleetwalk/d' /etc/hosts; echo '$(T_LAN) relay.fleetwalk.internal publish.fleetwalk.internal' >> /etc/hosts"
  tx cat "$CADDY_ROOT" > "$W/caddy-root.crt" 2>/dev/null && incus file push "$W/caddy-root.crt" \
    "$O/usr/local/share/ca-certificates/walk-caddy.crt" >/dev/null && ox update-ca-certificates >/dev/null 2>&1
  R "$1: test names: server trusts its Caddy CA $(tx test -f /usr/local/share/ca-certificates/walk-caddy.crt && echo yes || echo no), outside host $([ -s "$W/caddy-root.crt" ] && echo yes || echo no)"
  collect "$1"
}

T_LAN() { tx sh -c "ip -4 -o addr show scope global | grep -v wt0 | awk '{print \$4}' | cut -d/ -f1 | head -1"; }

collect() {  # every log of the server into logs/<phase>/
  local d=$W/logs/$1; mkdir -p "$d"
  for f in /var/log/cloud-init-output.log /var/log/cloud-init.log; do tx cat "$f" > "$d/${f##*/}" 2>/dev/null; done
  tx journalctl --no-pager -o short-iso > "$d/journal.txt" 2>/dev/null
  tx sh -c 'cd /var/lib/orch-fleet 2>/dev/null && tar -cf - --exclude=store . 2>/dev/null' > "$d/orch-fleet-state.tar"
  tx sh -c 'tar -cf - /var/log/orch* /var/log/caddy /home/*/.orch*/logs 2>/dev/null' > "$d/other-logs.tar"
  tx sh -c 'ufw status verbose 2>&1; systemctl list-timers --all --no-pager 2>&1' > "$d/firewall-timers.txt"
}

check() {  # $1 = phase: fleet check from the outside host over the private network
  say "fleet check from outside ($1)"
  ox sh -c "cd /root && $FLEETPY check /root/fleet.yaml --server root@$T_IP --public-ip $(T_LAN) --no-agent --json" \
    > "$W/check-$1.json" 2> "$W/check-$1.err"
  local rc=$?
  python3 - "$W/check-$1.json" "$1" "$rc" <<'PY' | tee -a "$W/results.txt"
import json, sys
f, phase, rc = sys.argv[1:]
try:
    d = json.load(open(f))
except ValueError:
    print(f"RESULT {phase}: fleet check exit {rc}, no report"); sys.exit()
print(f"RESULT {phase}: fleet check exit {rc}: {d['passed']} passed, {d['failed']} failed, {d['not_checked']} not checked")
for x in d["checks"]:
    mark = {True: "ok", False: "FAIL", None: "--"}[x["ok"]]
    print(f"RESULT   {mark} {x['check']}: {x['line']}")
PY
}

store_values() {  # add every value in the store to the grep list
  ox sh -c 'for f in /var/lib/walk-vault/*; do [ -f "$f" ] && cat "$f" && echo; done' 2>/dev/null \
    | grep -v '^$' >> "$W/secret-values"
  sort -u -o "$W/secret-values" "$W/secret-values" && sed -i '/^$/d' "$W/secret-values"
}

# --- 3. the walk ----------------------------------------------------------------------------------------------------
incus file push "$W/fleet.yaml" "$O/root/fleet.yaml" >/dev/null
boot first || exit 1
R "first: wt0 handshake $(tx wg show wt0 latest-handshakes 2>/dev/null | awk '{print ($2 > 0 ? "yes" : "no")}')"
R "first: bootstrap file gone $(tx test -e /etc/orch-fleet/bootstrap.env && echo no || echo yes); user-data copies naming it: $(tx sh -c 'grep -l bootstrap.env /var/lib/cloud/instances/*/user-data.txt* /var/lib/cloud/instances/*/cloud-config.txt 2>/dev/null | wc -l')"
R "first: firewall safety timer $(tx systemctl is-active orch-fleet-firewall-rollback.timer 2>/dev/null) (inactive = confirmed)"
R "first: store items $(ox sh -c 'ls /var/lib/walk-vault | tr "\n" " "')"
check first

if phase rerun; then
say "rerun of the whole first boot"
tstart rerun "sh /usr/local/lib/orch-fleet/first-boot.sh"
twait rerun "$W/rerun.log"
R "rerun: exit $?, steps changed: $(grep -c ': changed' "$W/rerun.log"), last line: $(tail -1 "$W/rerun.log")"
fi

if phase kill; then
say "kill-and-rerun: apply with a third workspace, killed while it makes it, then again"
tx python3 - <<'PY'
import yaml
p = "/etc/orch-fleet/fleet.yaml"
d = yaml.safe_load(open(p))
if not any(w["name"] == "walk-c" for w in d["workspaces"]):
    d["workspaces"].append({"name": "walk-c", "user": "walk-c", "folder": "/home/walk-c/workspace", "code": "WC",
                            "group": "walk", "addons": ["dashboard"], "relay": True, "dashboard": {"port": 8423}})
yaml.safe_dump(d, open(p, "w"), sort_keys=False)
PY
ox python3 - <<'PY'
import yaml
p = "/root/fleet.yaml"
d = yaml.safe_load(open(p))
if not any(w["name"] == "walk-c" for w in d["workspaces"]):
    d["workspaces"].append({"name": "walk-c", "user": "walk-c", "folder": "/home/walk-c/workspace", "code": "WC",
                            "group": "walk", "addons": ["dashboard"], "relay": True, "dashboard": {"port": 8423}})
yaml.safe_dump(d, open(p, "w"), sort_keys=False)
PY
tx sh -c "PYTHONUNBUFFERED=1 setsid $SERVERPY apply /etc/orch-fleet/fleet.yaml > /root/kill-run.log 2>&1 & echo \$! > /root/kill.pid"
# killed at its first line about the new workspace, so a fast machine has not finished yet
for _ in $(seq 1 600); do tx grep -q walk-c /root/kill-run.log 2>/dev/null && break; sleep 1; done
running=$(tx sh -c 'kill -0 "$(cat /root/kill.pid)" 2>/dev/null && echo yes || echo no')
# /bin/kill: dash's own kill does not take "--" and its error was hidden, so nothing was killed (walk 20 Dec)
tx sh -c '/bin/kill -s KILL -- -"$(cat /root/kill.pid)"'
sleep 2
R "kill: apply was running before the kill: $running; after it: $(tx sh -c 'kill -0 "$(cat /root/kill.pid)" 2>/dev/null && echo "still running" || echo gone'); its last line: $(tx tail -1 /root/kill-run.log)"
tstart after-kill "$SERVERPY apply /etc/orch-fleet/fleet.yaml"
twait after-kill "$W/after-kill.log"
R "kill: apply again exit $?, last line: $(tail -1 "$W/after-kill.log"); walk-c user $(tx id -u walk-c >/dev/null 2>&1 && echo yes || echo no)"
tstart after-kill-2 "$SERVERPY apply /etc/orch-fleet/fleet.yaml"
twait after-kill-2 "$W/after-kill-2.log"
R "kill: third apply exit $?, last line: $(tail -1 "$W/after-kill-2.log")"
collect kill
fi

if phase reboot; then
say "reboot"
t0=$(date +%s)
incus restart "$T" >/dev/null
wait_up || R "FAIL reboot: the server's agent or cloud-init did not answer in 2 h"
R "reboot: up after $(( $(date +%s) - t0 )) s"
# the services start after cloud-init on a slow VM: give them up to 15 min, then the dashboards and handshake 60 s
for _ in $(seq 1 90); do
  tx sh -c 'for u in orch-relay orch-publish caddy; do systemctl is-active -q $u || exit 1; done' && break; sleep 10
done
sleep 60  # the dashboards and the handshake after a boot
R "reboot: services $(tx sh -c 'for u in orch-relay orch-publish caddy; do printf "%s=%s " $u $(systemctl is-active $u); done'), wt0 $(tx wg show wt0 latest-handshakes 2>/dev/null | awk '{print ($2 > 0 ? "handshake" : "no handshake")}'), ufw $(tx ufw status 2>/dev/null | head -1)"
check reboot
collect reboot
fi

if phase rollback; then
say "firewall rollback timer: a change with no private network answering"
public_ssh() { tx ufw status | grep -E '^22(/tcp)?( \(v6\))?( on [^ ]+)? +ALLOW' | grep -vc ' on wt0'; }  # rules, not wt0's
tx sh -c 'ufw status numbered' > "$W/ufw-before-rollback.txt" 2>&1
tx python3 - <<'PY'
import yaml
d = yaml.safe_load(open("/etc/orch-fleet/fleet.yaml"))
d["servers"][0]["firewall"].update({"keep_public_ssh": True, "rollback_after": 900})
yaml.safe_dump(d, open("/root/fleet-rollback.yaml", "w"), sort_keys=False)
PY
tx chmod 600 /root/fleet-rollback.yaml
# the store sits behind the private network and setup reads it first, so the network goes away only once setup is
# past its keys (its caddy line), right before the firewall step
tx rm -f /root/rollback-setup.log  # an older run's caddy line must not count
( for _ in $(seq 1 900); do
    tx grep -q '^caddy: ' /root/rollback-setup.log 2>/dev/null && { ox wg-quick down wt0 >/dev/null 2>&1; break; }; sleep 1
  done ) &
cutter=$!
t0=$(date +%s)
tstart rollback-setup "PYTHONUNBUFFERED=1 $SERVERPY server setup /root/fleet-rollback.yaml"
twait rollback-setup "$W/rollback-setup.log"
rc=$?
kill "$cutter" 2>/dev/null; wait "$cutter" 2>/dev/null
R "rollback: setup exit $rc after $(( $(date +%s) - t0 )) s; firewall line: $(grep -i firewall "$W/rollback-setup.log" | tail -1)"
R "rollback: timer $(tx systemctl is-active orch-fleet-firewall-rollback.timer 2>&1), public ssh allowed now: $(public_ssh)"
due=$(tx sed -n 's/^OnCalendar=//p' /etc/systemd/system/orch-fleet-firewall-rollback.timer 2>/dev/null)
for _ in $(seq 1 120); do  # the timer (900 s) removes its own units when it put the old firewall back
  tx test -f /var/lib/orch-fleet/firewall-rolled-back && break; sleep 10
done
sleep 10
tx sh -c 'ufw status numbered' > "$W/ufw-after-rollback.txt" 2>&1
back=$(tx cat /var/lib/orch-fleet/firewall-rolled-back 2>/dev/null)
# setup reloads systemd after the timer started, so this also shows that a reload does not move the deadline
late=$(( $(date -d "${back:-2100-01-01}" +%s) - $(date -d "${due:-1970-01-01}" +%s) ))
if [ "$late" -ge -2 ] && [ "$late" -le 30 ]; then ok=ok; else ok=FAIL; fi
R "$ok rollback: deadline ${due:-none}, old firewall came back at ${back:-never} ($late s after it)"
R "rollback: after the deadline timer $(tx systemctl is-active orch-fleet-firewall-rollback.timer 2>&1), rules as before: $(cmp -s "$W/ufw-before-rollback.txt" "$W/ufw-after-rollback.txt" && echo yes || echo no), public ssh allowed: $(public_ssh)"
ox wg-quick up wt0 >/dev/null 2>&1
# a rollback on a first boot leaves no firewall at all: what keeps users and apps out must stand without it
tx ufw --force disable >/dev/null 2>&1
tx sh -s "$T_IP" < "$HERE/walk-guard.sh" > "$W/guard.txt" 2>&1
grep -c . "$W/guard.txt" >/dev/null || echo "FAIL guard: no output" > "$W/guard.txt"
while read -r line; do case "$line" in ok*|FAIL*) R "$line" ;; esac; done < "$W/guard.txt"
R "$([ "$(grep -c '^ok' "$W/guard.txt")" = 23 ] && echo ok || echo FAIL) guard: $(grep -c '^ok' "$W/guard.txt") of 23 points"
R "$(tx sh -c "$SERVERPY server check --file /etc/orch-fleet/fleet.yaml isolation" > "$W/guard-isolation.txt" 2>&1 && echo ok || echo FAIL) guard: apps kept apart with ufw off: $(tail -1 "$W/guard-isolation.txt")"
# last, as it empties every table (Kiri's and ufw's too): the system's nftables service started, reloaded, stopped
for act in start reload stop; do
  tx systemctl "$act" nftables >/dev/null 2>&1
  # the whole table, compared inside the server: a pipe into grep -q here fails now and then under pipefail
  R "$(tx sh -c 'nft -nn list table inet orch_fleet_guard | cmp -s - /etc/orch-fleet/guard.listing' && echo ok || echo FAIL) guard: stands after nftables $act"
done
tx ufw --force enable >/dev/null 2>&1
collect rollback
fi

if phase rebuild; then
say "destroy and rebuild from the same user-data"
store_values
ox sh -c 'cd /var/lib/walk-vault && sha256sum * 2>/dev/null' > "$W/store-before.txt"
incus delete --force "$T" >/dev/null
boot rebuild
ox sh -c 'cd /var/lib/walk-vault && sha256sum * 2>/dev/null' > "$W/store-after.txt"
R "rebuild: store items unchanged (keys found again, none made new): $(cmp -s "$W/store-before.txt" "$W/store-after.txt" && echo yes || { echo no; diff "$W/store-before.txt" "$W/store-after.txt" | head -5; })"
check rebuild
fi

say "secret grep over every log"
store_values
n=$(wc -l < "$W/secret-values")
hits=$(grep -rlF -f "$W/secret-values" "$W/logs" "$W"/*.log "$W"/*.json "$W"/*.err 2>/dev/null | grep -v user-data || true)
R "secrets: $n values grepped over all logs of every phase; files with a value: ${hits:-none}"
R "done"
