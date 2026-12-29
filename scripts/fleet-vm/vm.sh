#!/bin/bash
# Throwaway test VM for the fleet add-on (ORCH-4478): make a fresh Ubuntu 24.04 or Debian 13 VM with incus,
# reach it by ssh, run one test script in it as root, copy back its out/ folder, remove the VM.
#
#   scripts/fleet-vm/vm.sh <ubuntu-24.04|debian-13> <test-script> [files to copy in...]
#
# Runs on the test machine orch-edge (never on a production server). One VM at a time: a second run waits for
# the lock. Environment: FLEET_VM_KEEP=1 keeps the VM for a look afterwards (removed by the next run),
# FLEET_VM_AFTER=<script> runs that script on this machine after the test script, with FLEET_VM_IP, FLEET_VM_KEY,
# FLEET_VM_KNOWN (ssh) and FLEET_VM_OUT set, before the VM goes; the exit code is the first that failed.
# FLEET_VM_MEMORY (default 2GiB), FLEET_VM_DISK (default 10GiB). Exit code = the test script's exit code.
set -euo pipefail

usage() { echo "Usage: $0 <ubuntu-24.04|debian-13> <test-script> [files...]" >&2; exit 2; }
[ $# -ge 2 ] || usage
case "$1" in
  ubuntu-24.04) IMAGE=images:ubuntu/24.04/cloud ;;
  debian-13) IMAGE=images:debian/13/cloud ;;
  *) usage ;;
esac
SYSTEM=$1; SCRIPT=$2; shift 2
[ -f "$SCRIPT" ] || { echo "No test script at $SCRIPT." >&2; exit 2; }
command -v incus >/dev/null || { echo "incus is not installed on this machine (see ORCH-4478)." >&2; exit 2; }

NAME=fleet-test-${SYSTEM//./}  # incus names: letters, digits and hyphens only
STATE=${XDG_STATE_HOME:-$HOME/.local/state}/fleet-vm
mkdir -p "$STATE"
exec 9>"$STATE/lock"
flock 9  # one VM at a time on this machine

KEY=$STATE/id_ed25519
[ -f "$KEY" ] || ssh-keygen -q -t ed25519 -N '' -C fleet-vm -f "$KEY"
OUT=$STATE/out-$SYSTEM-$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$OUT"

remove() { incus delete --force "$NAME" >/dev/null 2>&1 || true; }
remove  # a VM a kept or stopped run left behind
if [ "${FLEET_VM_KEEP:-0}" != 1 ]; then trap remove EXIT; fi

USERDATA=$(cat <<EOF
#cloud-config
users:
  - name: root
    ssh_authorized_keys: ["$(cat "$KEY.pub")"]
disable_root: false
ssh_pwauth: false
package_update: false
EOF
)
echo "Making $NAME from $IMAGE ..."
incus launch "$IMAGE" "$NAME" --vm \
  -c limits.memory="${FLEET_VM_MEMORY:-2GiB}" -c limits.cpu=2 -c security.secureboot=false \
  -d root,size="${FLEET_VM_DISK:-10GiB}" \
  -c cloud-init.user-data="$USERDATA" >/dev/null

ip=""
for _ in $(seq 1 300); do  # the agent and an address come up after boot (nested arm64 on orch-edge: 3-8 min)
  ip=$(incus list "$NAME" -c 4 -f csv 2>/dev/null | grep -oE '^[0-9.]+' | head -1 || true)
  [ -n "$ip" ] && incus exec "$NAME" -- cloud-init status --wait >/dev/null 2>&1 && break
  sleep 3
done
[ -n "$ip" ] || { echo "The VM got no address within 15 minutes." >&2; exit 1; }
# The incus cloud images come without an SSH server: put one in through incus itself
incus exec "$NAME" -- sh -c 'command -v sshd >/dev/null || { export DEBIAN_FRONTEND=noninteractive;
  apt-get -q update && apt-get -q install -y openssh-server; } >/dev/null 2>&1; systemctl enable --now ssh' >/dev/null 2>&1 \
  || { echo "Could not start an SSH server in the VM." >&2; exit 1; }
# root's key through incus as well (cloud-init's users list does not reach root on every image); root's account
# is locked in these images, which sshd refuses even for a key: '*' unlocks it with no usable password
incus exec "$NAME" -- sh -c 'install -d -m 0700 /root/.ssh && cat > /root/.ssh/authorized_keys &&
  chmod 0600 /root/.ssh/authorized_keys && usermod -p "*" root' < "$KEY.pub"
# The VM's host key comes through incus itself (not over the network), so ssh checks it like any other host
KNOWN=$STATE/known_hosts-$SYSTEM
incus exec "$NAME" -- cat /etc/ssh/ssh_host_ed25519_key.pub | awk -v ip="$ip" '{print ip, $1, $2}' > "$KNOWN"
OPTS=(-i "$KEY" -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$KNOWN" -o LogLevel=ERROR -o ConnectTimeout=10)
SSH=(ssh "${OPTS[@]}" "root@$ip")
for _ in $(seq 1 30); do "${SSH[@]}" true 2>/dev/null && break; sleep 2; done
"${SSH[@]}" true || { echo "The VM at $ip does not answer on ssh." >&2; exit 1; }
echo "VM $NAME at $ip answers on ssh."

"${SSH[@]}" 'mkdir -p /root/test/out'
# tar over ssh, not scp: the images have no SFTP server, which scp needs
tar -c --transform='s|.*/||' -f - "$SCRIPT" "$@" | "${SSH[@]}" 'tar -x -f - -C /root/test'
set +e
"${SSH[@]}" "cd /root/test && bash ./$(basename "$SCRIPT")" 2>&1 | tee "$OUT/run.log"
rc=${PIPESTATUS[0]}
set -e
"${SSH[@]}" 'tar -c -f - -C /root/test out' 2>/dev/null | tar -x -f - -C "$OUT" || true
if [ -n "${FLEET_VM_AFTER:-}" ]; then
  # a second script on this machine against the VM (a check from outside), still under the lock
  set +e
  FLEET_VM_IP=$ip FLEET_VM_KEY=$KEY FLEET_VM_KNOWN=$KNOWN FLEET_VM_OUT=$OUT FLEET_VM_SCRIPT_EXIT=$rc \
    bash "$FLEET_VM_AFTER" 2>&1 | tee "$OUT/after.log"
  arc=${PIPESTATUS[0]}
  set -e
  [ "$rc" -ne 0 ] || rc=$arc
fi
echo "Test script exit $rc; output in $OUT"
exit "$rc"
