#!/bin/sh
# API smoke test against a running server: ./smoke.sh http://127.0.0.1:8801  (default tokens of run-local.sh)
B=${1:-http://127.0.0.1:8801}; ST=${MINI_SYNC_TOKEN:-sync-test}; GT=${MINI_GPS_TOKEN:-gps-test}
c() { curl -s -o /dev/null -w "$1 -> %{http_code}\n" "${@:2}"; }
H="Authorization: Bearer $ST"
echo "--- sync auth"; c "manifest no token" $B/api/sync/manifest; c "manifest bad token" -H "Authorization: Bearer x" $B/api/sync/manifest; c "manifest ok" -H "$H" $B/api/sync/manifest
echo "--- path rules"
c "PUT outside (mini.sqlite)" -X PUT -H "$H" --data-binary x $B/api/sync/file/mini.sqlite
c "PUT traversal" -X PUT -H "$H" --data-binary x --path-as-is "$B/api/sync/file/trips/../../x"
c "PUT encoded traversal" -X PUT -H "$H" --data-binary x "$B/api/sync/file/trips/%2e%2e/x"
c "PUT cache/ " -X PUT -H "$H" --data-binary x $B/api/sync/file/cache/x.jpg
echo "--- put/get/delete"
printf 'hello' | curl -s -X PUT -H "$H" -H "X-Sha256: $(printf hello | shasum -a 256 | cut -d' ' -f1)" --data-binary @- $B/api/sync/file/trips/smoke/media/d/hello.txt; echo
c "PUT wrong sha" -X PUT -H "$H" -H "X-Sha256: 00" --data-binary hello $B/api/sync/file/trips/smoke/media/d/bad.txt
c "GET back" -H "$H" $B/api/sync/file/trips/smoke/media/d/hello.txt
c "DELETE" -X DELETE -H "$H" $B/api/sync/file/trips/smoke/media/d/hello.txt
c "DELETE again" -X DELETE -H "$H" $B/api/sync/file/trips/smoke/media/d/hello.txt
echo "--- size limit (25 MB, 26 MB sent)"
head -c 27262976 /dev/zero > /tmp/mini-26mb.bin; c "PUT 26MB json-ish file" -X PUT -H "$H" --data-binary @/tmp/mini-26mb.bin $B/api/sync/file/trips/smoke/big.bin; c "PUT 26MB with no Content-Length" -X PUT -H "$H" -H "Transfer-Encoding: chunked" --data-binary @/tmp/mini-26mb.bin $B/api/sync/file/trips/smoke/big2.bin; rm -f /tmp/mini-26mb.bin
echo "--- gps"
c "gps no token" -X POST -H 'content-type: application/json' -d '[]' $B/api/gps
NOW=$(date +%s)
curl -s -X POST -H "Authorization: Bearer $GT" -H 'content-type: application/json' -d "[[$((NOW-100)),47.5,8.5,\"car\",420],[$((NOW-50)),47.51,8.51],[1,0,0],[$((NOW-100)),47.5,8.5,\"car\",420]]" $B/api/gps; echo
echo "--- merge on PUT (laptop has [NOW-100] and an extra fix; server keeps the phone's)"
M=$(date -u +%Y-%m)
curl -s -X PUT -H "$H" --data-binary "[$((NOW-100)),47.5,8.5]
[$((NOW-70)),47.505,8.505,\"on_foot\"]
" $B/api/sync/file/gps/$M.jsonl; echo
curl -s -H "$H" $B/api/sync/file/gps/$M.jsonl | tail -4
sleep 3; echo "--- weather files"; curl -s -H "$H" $B/api/sync/manifest | python3 -c 'import sys,json;[print(f["path"],f["size"]) for f in json.load(sys.stdin)["files"] if f["path"].startswith("weather")]'
