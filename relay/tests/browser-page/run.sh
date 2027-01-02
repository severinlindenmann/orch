#!/usr/bin/env bash
# The relay browser page's click-through (ORCH-1197, #2495): a relay built from this checkout on loopback with a
# temp data folder, browsers signed in at /app with a relay account (signin.mjs) with Playwright: webapp.mjs (sign-in,
# Web app switch, sign-out), clickthrough.mjs (the page itself), screens.mjs, install.mjs and more.mjs (step 4: read
# aloud, groups, team chat, Start, the viewer with comment pins, location) walk.mjs (the release walk: an Android
# phone, a desktop, a shared computer; ORCH-4144) places.mjs (Your workspaces, ORCH-4249) and history.mjs
# (earlier chats after a new sign-in, ORCH-4940), updates.mjs (what shows after an update, ORCH-5602), stop.mjs (Stop a helper, ORCH-5928), read.mjs (Mark as read and the Tickets filter, ORCH-6352, ORCH-6353), reviewed.mjs (an answered result stays in the chat, ORCH-6358), needswalk.mjs (Needs you as one walk, ORCH-6361), tickets.mjs (the step, a computer that is not reachable, Settings, ORCH-6362) and badline.mjs
# (a bad line and a killed relay, with its own relay), words.mjs (an answer while it is written, ORCH-7021). ONLY=webapp runs one of them.
#
#   relay/tests/browser-page/run.sh [path/to/orch-relay]     default: relay/target/debug/orch-relay
#
# Needs node and Playwright with Chromium (PW_DIR = the folder that holds the playwright package, default
# `npm root -g`). Pictures and the relay log go to OUT (default: a temp folder). Exit 0 = every check passed.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
bin="${1:-$here/../../target/debug/orch-relay}"
[ -x "$bin" ] || { echo "no relay binary at $bin: run 'cargo build' in relay/ first" >&2; exit 2; }
tmp="$(mktemp -d)"
export OUT="${OUT:-$tmp/out}"
mkdir -p "$OUT" "$tmp/data"
export PW_DIR="${PW_DIR:-$(npm root -g)}"
port() { python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'; }
rp="$(port)"; ra="$(port)"
# ORCH-4142: browser pushes go to install.mjs's own receiver, never to a push service
export WEBPUSH_PORT="$(port)"
# ORCH-4143: reading aloud goes to more.mjs's own fake voice service, never to Deepgram
export SPEECH_PORT="$(port)"
head -c 32 /dev/urandom > "$tmp/master.key"
export ADMIN_TOKEN="ct-$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
export RELAY_BIN="$bin"
export PUB="http://127.0.0.1:$rp" ADM="http://127.0.0.1:$ra"
ORCH_RELAY_DATA_DIR="$tmp/data" ORCH_RELAY_MASTER_KEY_FILE="$tmp/master.key" \
  ORCH_RELAY_LISTEN="127.0.0.1:$rp" ORCH_RELAY_ADMIN_LISTEN="127.0.0.1:$ra" \
  ORCH_RELAY_ADMIN_TOKEN="$ADMIN_TOKEN" ORCH_RELAY_PUBLIC_ORIGIN="$PUB" \
  ORCH_RELAY_TEST_WEBPUSH_TO="http://127.0.0.1:$WEBPUSH_PORT/push" \
  ORCH_RELAY_TEST_SPEECH_URL="http://127.0.0.1:$SPEECH_PORT" \
  "$bin" > "$OUT/relay.log" 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; rm -rf "$tmp/data" "$tmp/master.key"' EXIT
for _ in $(seq 1 50); do
  curl -fs "$PUB/health" > /dev/null 2>&1 && break
  kill -0 "$pid" 2>/dev/null || { echo "the relay stopped at start; its log:" >&2; cat "$OUT/relay.log" >&2; exit 1; }
  sleep 0.2
done
curl -fs "$PUB/health" > /dev/null || { echo "the relay did not answer on $PUB/health; log in $OUT/relay.log" >&2; exit 1; }
# the page's own script against a stand-in page, no browser: the shared-computer switch, the wait for the connection
node --test "$here/../web-app-page.test.cjs"
# ORCH-4140: the web app's sign-in and switch first (webapp.mjs), then the page itself (clickthrough.mjs).
# the screens' rules first: plain cases, no browser (contracts/vectors/web-app-rules-v1.json)
node --test "$here/../../web/app/rules.test.js"
# the feed's folding against the contract's own cases (ORCH-5602)
node --test "$here/../../web/app/feed.test.js"
# the page's own script against a stand-in page, no browser: sign-out, read aloud, the microphone, waiting texts
node --test "$here/../web-app-page-more.test.cjs"
# the worker's push check (ORCH-4142): plain cases, no browser
node --test "$here/../../web/sw.test.js"
# the setup page's script: what it keeps and says when the relay refuses (no browser)
node --test "$here/../signin-setup.test.cjs"
# no word is lost to a bad line, a wrong clock or a reload (ORCH-5839), no browser
node --test --test-timeout=20000 --test-force-exit "$here/../web-app-words.test.cjs"
for s in ${ONLY:-webapp clickthrough screens install more walk places continue history chat updates stop read reviewed needswalk tickets words badline}; do node "$here/$s.mjs"; done
