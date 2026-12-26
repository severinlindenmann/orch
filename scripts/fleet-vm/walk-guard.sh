#!/bin/sh
# Runs as root on the walk's server while ufw is off, as after a rollback on a first boot (security review ORCH-4873):
# the port protection alone must hold. walk.sh starts it in its rollback phase; prints one "ok"/"FAIL" line per point.
#   walk-guard.sh <private address>
set -u
IP=$1
t() { [ "$2" = "$3" ] && echo "ok guard: $1" || echo "FAIL guard: $1 (got $2, wanted $3)"; }
asks() { runuser -u "$1" -- curl -s -o /dev/null -m 5 -w '%{http_code}' "$2"; }  # 000 = no answer
listen() {  # <user> <address> <port>: a web server of that user, up when this returns
  runuser -u "$1" -- /usr/bin/python3 -m http.server --bind "$2" "$3" --directory /usr/share/doc >/dev/null 2>&1 &
  for _ in $(seq 1 50); do ss -Hltn "sport = :$3" | grep -q . && return; sleep 0.2; done
  echo "FAIL guard: the test's own listener on $2:$3 did not start"
}

SIMOPEN=$(cat <<'PY'
import socket, struct, time
def sock():
    s = socket.socket()
    for o in (socket.SO_REUSEADDR, socket.SO_REUSEPORT):
        s.setsockopt(socket.SOL_SOCKET, o, 1)
    return s
port, end = 8103, time.time() + 12
ls = sock(); ls.bind(("127.0.0.1", port))
peer = struct.pack("=H2x4s120x", socket.AF_INET, socket.inet_aton("127.0.0.1"))  # packets without the MD5 option are
ls.setsockopt(socket.IPPROTO_TCP, 14, peer + struct.pack("=BBHi80s", 0, 0, 1, 0, b"k"))  # dropped: the client waits
ls.listen(5)
while time.time() < end:
    for ln in open("/proc/net/tcp").read().splitlines()[1:]:
        c = ln.split()
        if c[3] == "02" and c[2].endswith(f":{port:04X}"):  # a client that still waits for the service
            s = sock(); s.settimeout(1)
            try:
                s.bind(("127.0.0.1", port)); s.connect(("127.0.0.1", int(c[1].split(":")[1], 16)))
                s.recv(4096); s.sendall(b"HTTP/1.0 200 OK\r\nContent-Length: 0\r\n\r\n"); s.close(); raise SystemExit
            except OSError:
                s.close()
    time.sleep(0.05)
PY
)
t "ufw is off for this test" "$(ufw status | head -1)" "Status: inactive"

# 1. the metadata address (a stand-in here, on port 80, so Caddy stops first): root gets it, a workspace user never
systemctl stop caddy
ip addr add 169.254.169.254/32 dev lo
listen root 169.254.169.254 80
t "root reads the metadata address" "$(asks root http://169.254.169.254/)" 200
t "a workspace user is refused at the metadata address" "$(asks walk-a http://169.254.169.254/)" 000
for p in $(ss -Hltnp "src 169.254.169.254" | grep -o 'pid=[0-9]*' | cut -d= -f2); do kill "$p"; done
ip addr del 169.254.169.254/32 dev lo

# 2. a workspace user listens on each service port while the service is down: nobody gets an answer from them
systemctl stop orch-publish orch-relay
for at in 127.0.0.1:8103 "$IP:8412" 127.0.0.1:8102 "$IP:8411" "$IP:8410" 127.0.0.1:2019; do
  listen walk-b "${at%:*}" "${at##*:}"
  t "no answer from a workspace user's listener on ${at##*:}" "$(asks root "http://$at/")" 000
done
# the other way round: a client that waits for the service gets a connect out of the service's port (review of ORCH-4881)
systemctl stop orch-relay; for p in $(ss -Hltnp "sport = :8103" | grep -o 'pid=[0-9]*' | cut -d= -f2); do kill "$p"; done
sleep 1
runuser -u walk-b -- /usr/bin/python3 -c "$SIMOPEN" &
sleep 1
ss -Hltn "sport = :8103" | grep -q . || echo "FAIL guard: the test's own program on 8103 did not start"
t "no connect out of a service port to a waiting client" "$(asks root http://127.0.0.1:8103/)" 000
listen walk-b "$IP" 9999
t "the same listener on a free port does answer" "$(asks root "http://$IP:9999/")" 200

# 3. the services come back although the user still holds their ports (publish first proves its apps are kept apart)
systemctl start --no-block orch-relay orch-publish caddy
for _ in $(seq 1 60); do
  up=$(asks root http://127.0.0.1:8103/health)$(asks root http://127.0.0.1:8102/health)
  [ "$up" = 200200 ] && systemctl is-active -q caddy && break; sleep 5
done
t "relay and publish answer again on their own ports" "$up" 200200
t "Caddy runs again" "$(systemctl is-active caddy)" active
t "a workspace user is refused at Caddy's admin address" "$(asks walk-a http://127.0.0.1:2019/config/)" 000
for p in $(ss -Hltnp "sport = :9999" | grep -o 'pid=[0-9]*' | cut -d= -f2); do kill "$p"; done

# 4. Kiri's web routers pass a request on to any running app by its Host name (security review ORCH-5960): with an app
# running, root gets the app's own page there and a workspace user gets no answer
image=$(/opt/orch/fleet/current/venv/bin/python -P -c 'from orch_fleet import checks; print(checks.PROBE_IMAGE)')
app=walk-router-app
kiri run -d --rm --pull never --name $app --network orch-fleet-probe-b -p 127.0.0.1:18766:8000 "$image" \
  python -m http.server 8000 >/dev/null || echo "FAIL guard: the test's own app did not start"
router() { runuser -u "$1" -- curl -gsk -o /dev/null -m 5 -w '%{http_code}' -H "Host: $3" "$2"; }
for _ in $(seq 1 30); do
  [ "$(router root http://127.0.0.1:8490/ $app.kiri.localhost)" = 200 ] && break; sleep 1
done
t "root reaches the app through Kiri's router" "$(router root http://127.0.0.1:8490/ $app.kiri.localhost)" 200
for url in http://127.0.0.1:8490/ 'http://[::1]:8490/' https://127.0.0.1:8491/ 'https://[::1]:8491/'; do
  for host in $app.kiri.localhost localhost; do
    t "a workspace user is refused at Kiri's router $url as $host" "$(router walk-a "$url" "$host")" 000
  done
done
kiri rm -f $app >/dev/null 2>&1
