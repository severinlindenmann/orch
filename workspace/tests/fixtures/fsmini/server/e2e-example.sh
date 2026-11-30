#!/bin/bash
# End-to-end run of the release binary against a scratch copy of example/content.
# Serves trip JSON, a photo twice (second time from the cache), a sync upload, a GPS upload (weather from
# open-meteo, dummy coordinates), and a reader sign-in with the code written to the log (no SMTP set).
# Usage: ./e2e-example.sh [port]     (needs: cargo build --release, curl, python3)
set -u
cd "$(dirname "$0")"
PORT=${1:-8811}
B=http://127.0.0.1:$PORT
WORK=$(mktemp -d)
LOG=$WORK/server.log
ST=sync-e2e GT=gps-e2e
T=beispielreise-2026
cp -R ../example/content "$WORK/content"
echo '["anna@example.com"]' > "$WORK/content/guests.json"
HOST=127.0.0.1 PORT=$PORT DATA_DIR=$WORK WEB_DIR=$PWD/web MINI_SYNC_TOKEN=$ST MINI_GPS_TOKEN=$GT MINI_SECRET=e2e-secret \
  ./target/release/server >"$LOG" 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null; rm -rf "$WORK"' EXIT
for _ in $(seq 50); do curl -sf $B/health >/dev/null && break; sleep 0.1; done

FAIL=0
ok() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1 (got '$2', want '$3')"; FAIL=1; fi; }
# j: evaluates a Python expression written in this script (never server data) on the JSON from stdin
j() { python3 -c "import sys,json;d=json.load(sys.stdin);print(eval(sys.argv[1]))" "$1"; }

echo "--- trip JSON"
ok "index lists the trip" "$(curl -s $B/api/index.json | j 'd["trips"][0]["id"]')" $T
ok "public trip has 2 public days" "$(curl -s $B/api/trips/$T.json | j 'len(d["entries"])')" 2

echo "--- photo variant, second load from cache"
U="$B/media/$T/tag-3-heimreise/p0.jpg?w=640&v=e2e"
H1=$(curl -s -D - -o $WORK/a.jpg "$U" -w 'time %{time_total}\n')
H2=$(curl -s -D - -o $WORK/b.jpg "$U" -w 'time %{time_total}\n')
ok "first load 200" "$(echo "$H1" | head -1 | tr -d '\r' | cut -d' ' -f2)" 200
ok "cache-control immutable" "$(echo "$H1" | grep -i '^cache-control' | grep -c immutable)" 1
ok "one variant on disk" "$(find $WORK/cache -name '*.jpg' | wc -l | tr -d ' ')" 1
ok "second load same bytes" "$(cmp -s $WORK/a.jpg $WORK/b.jpg && echo same)" same
echo "     first $(echo "$H1" | grep ^time | cut -d' ' -f2)s, second $(echo "$H2" | grep ^time | cut -d' ' -f2)s"
ET=$(echo "$H1" | grep -i '^etag' | cut -d' ' -f2 | tr -d '\r')
ok "revalidation 304" "$(curl -s -o /dev/null -w '%{http_code}' -H "If-None-Match: $ET" "$U")" 304
ok "Range on original 206" "$(curl -s -o /dev/null -w '%{http_code}' -H 'Range: bytes=0-99' "$B/media/$T/tag-3-heimreise/p0.jpg")" 206
ok "guest-only photo hidden" "$(curl -s -o /dev/null -w '%{http_code}' "$B/media/$T/tag-2-am-see/p2.jpg?w=640")" 404

echo "--- sync"
ok "manifest needs token" "$(curl -s -o /dev/null -w '%{http_code}' $B/api/sync/manifest)" 401
N=$(curl -s -H "Authorization: Bearer $ST" $B/api/sync/manifest | j 'len(d["files"])')
echo "     manifest lists $N files"
DAY='{"title":"Tag 4","date":"2026-11-04","content":"Neu.","status":"published"}'
SHA=$(printf '%s' "$DAY" | shasum -a 256 | cut -d' ' -f1)
ok "upload a new day" "$(printf '%s' "$DAY" | curl -s -X PUT -H "Authorization: Bearer $ST" -H "X-Sha256: $SHA" --data-binary @- $B/api/sync/file/trips/$T/entries/2026-11-04-tag-4.json | j 'd["sha256"]')" "$SHA"
ok "new day is live" "$(curl -s $B/api/trips/$T.json | j 'len(d["entries"])')" 3
ok "gps log merges" "$(printf '[1793000300, 46.951, 7.451, "bike"]\n' | curl -s -X PUT -H "Authorization: Bearer $ST" --data-binary @- $B/api/sync/file/gps/2026-10.jsonl | j 'd["merged"] and d["added"]')" 1
ok "delete the day" "$(curl -s -X DELETE -H "Authorization: Bearer $ST" $B/api/sync/file/trips/$T/entries/2026-11-04-tag-4.json | j 'd["deleted"]')" True

echo "--- GPS upload + weather"
NOW=$(date +%s)
ok "gps needs its token" "$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "Authorization: Bearer $ST" -H 'content-type: application/json' -d '[]' $B/api/gps)" 401
ok "gps accepted" "$(curl -s -X POST -H "Authorization: Bearer $GT" -H 'content-type: application/json' -d "[[$((NOW-120)),46.95,7.45,\"on_foot\",540],[$((NOW-60)),46.951,7.452]]" $B/api/gps | j 'd["added"]')" 2
for _ in $(seq 40); do [ -f $WORK/content/weather/now.json ] && break; sleep 0.25; done
if [ -f $WORK/content/weather/now.json ]; then echo "ok   weather/now.json: $(cat $WORK/content/weather/now.json)"; else echo "FAIL weather/now.json not written (open-meteo reachable?)"; grep -i weather "$LOG"; FAIL=1; fi

echo "--- reader sign-in with the logged code"
ok "start" "$(curl -s -X POST -H 'content-type: application/json' -d '{"name":"Anna","email":"anna@example.com"}' $B/api/auth/start | j 'd["sent"]')" True
sleep 0.3
CODE=$(grep -o 'Dein Anmeldecode: [0-9]\{6\}' "$LOG" | tail -1 | grep -o '[0-9]\{6\}')
echo "     code from the log: $CODE"
R=$(curl -s -c $WORK/jar -X POST -H 'content-type: application/json' -d "{\"email\":\"anna@example.com\",\"code\":\"$CODE\"}" $B/api/auth/verify)
ok "verify" "$(echo "$R" | j 'd["name"]')" Anna
ok "me signed in (cookie)" "$(curl -s -b $WORK/jar $B/api/me | j 'd["signedIn"]')" True
ok "reader sees the guest day" "$(curl -s -b $WORK/jar $B/api/trips/$T.json | j 'len(d["entries"])')" 3
ok "reader sees the guest photo" "$(curl -s -b $WORK/jar -o /dev/null -w '%{http_code}' "$B/media/$T/tag-2-am-see/p2.jpg?w=640")" 200
ok "comment" "$(curl -s -b $WORK/jar -X POST -H 'content-type: application/json' -d '{"trip":"'$T'","day":"2026-11-02-tag-2-am-see","text":"Schön!"}' $B/api/comments | j 'd["name"]')" Anna
ok "heart" "$(curl -s -b $WORK/jar -X POST -H 'content-type: application/json' -d '{"trip":"'$T'","day":"2026-11-02-tag-2-am-see"}' $B/api/react | j 'd["heart"]')" 1

echo
[ $FAIL = 0 ] && echo "ALL OK" || { echo "SOME FAILED"; echo "--- server log"; cat "$LOG"; }
exit $FAIL
