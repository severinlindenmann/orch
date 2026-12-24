#!/bin/bash
# F6 speed measurement on a spare computer (job 10-f6-focus). Never committed.
# usage: bash e2e/perf/f6/run.sh setup|go <phase...>|status|teardown     (from the tree root)
set -u
[ "$(uname)" = Linux ] || { echo "not the spare computer: refusing"; exit 9; }
RH=$HOME
BT=$RH/bt/b5741-${VARIANT:?}
OUT=$BT/out
mkdir -p "$OUT"
stage=${1:-status}; shift || true

load_env() {
  [ -f "$BT/env.sh" ] || { echo "no setup yet"; exit 3; }
  . "$BT/env.sh"
}

case $stage in
setup)
  uptime
  # keep our own copy of the tree: the job folder is a cache the spare may remove
  mkdir -p "$BT/tree"
  tar -cf - --exclude=.venv --exclude=target --exclude=node_modules --exclude=.git . | (cd "$BT/tree" && tar -xf -)
  if [ -f "$BT/env.sh" ]; then . "$BT/env.sh"; [ -d "$T" ] || rm -f "$BT/env.sh"; fi
  if [ ! -f "$BT/env.sh" ]; then
    mkdir -p -m 700 "$RH/.orch-test"
    T=$(mktemp -d "$RH/.orch-test/b5741.XXXX")
    mkdir -p "$T/home" "$T/orch-home" "$T/tools" "$T/tmp"
    # everything in /usr/local/bin except agent programs; stand-ins for those come from setup.py
    for f in /usr/local/bin/*; do
      b=$(basename "$f"); case $b in claude|codex|copilot|gemini|orch) continue ;; esac
      ln -sf "$f" "$T/tools/$b"
    done
    UVDIR=$(dirname "$(command -v uv)")
    NODEDIR=$(dirname "$(command -v node)")
    cat > "$BT/env.sh" <<EOF
export T=$T
export BT=$BT
export HOME=$T/home
export ORCH_HOME=$T/orch-home
export ORCH_HOME_STRICT=1
export ORCH_INSTALL_KIND=test
export ORCH_NO_PULL_LOOK=1
export ORCH_NO_HEALTH_CHECK=1
export TMPDIR=$T/tmp
export UV_CACHE_DIR=${UV_CACHE_DIR:-$RH/.cache/uv}
export npm_config_cache=${npm_config_cache:-$RH/.npm}
export PATH=$T/stubs:$T/home/.local/bin:$T/tools:$UVDIR:$NODEDIR:/usr/bin:/bin
export PW_DIR=$BT/pw/node_modules
export LANG=C.UTF-8
EOF
    [ -d "$RH/.local/share/uv/python" ] && echo "export UV_PYTHON_INSTALL_DIR=$RH/.local/share/uv/python" >> "$BT/env.sh"
    [ -d /opt/ms-playwright ] && echo "export PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright" >> "$BT/env.sh"
  fi
  . "$BT/env.sh"
  mkdir -p "$T/stubs"
  echo "T=$T"
  cd "$BT/tree" || exit 4
  if [ ! -x "$HOME/.local/bin/orch" ]; then
    ORCH_REPO="$BT/tree" sh install.sh > "$OUT/install.log" 2>&1 || { tail -30 "$OUT/install.log"; exit 5; }
  fi
  orch --version 2>&1 | head -2
  if [ ! -d "$PW_DIR/playwright" ]; then
    npm install --silent --prefix "$BT/pw" playwright@1.64.1 > "$OUT/npm.log" 2>&1 || { tail -20 "$OUT/npm.log"; exit 6; }
  fi
  PY=$(head -1 "$HOME/.local/bin/orch" | sed 's/^#!//')
  echo "export ORCH_PY=$PY" >> "$BT/env.sh"
  "$PY" e2e/perf/f6/setup.py > "$OUT/setup.log" 2>&1; rc=$?
  tail -60 "$OUT/setup.log"
  exit $rc
  ;;
wait)
  # hold this run's place while the detached phases work; a dropped connection ends only this wait
  # it ends when out/release exists (or after HOLD seconds), so more phases can be started meanwhile
  end=$(( $(date +%s) + ${HOLD:-12600} ))
  rm -f "$OUT/release"
  while [ ! -f "$OUT/release" ] && [ "$(date +%s)" -lt "$end" ]; do
    sleep 60
    echo "-- $(date +%T) load $(cut -d' ' -f1-3 /proc/loadavg) :: $(tail -1 "$(ls -t "$OUT"/go.*.log | head -1)" | cut -c1-220)"
  done
  echo "phases ended"; tail -${TAILN:-60} "$(ls -t "$OUT"/go.*.log | head -1)"
  ;;
go)
  # start the given phases detached, so a dropped connection does not end them
  load_env
  cd "$BT/tree" || exit 4
  if [ -f "$OUT/go.pid" ] && kill -0 "$(cat "$OUT/go.pid")" 2>/dev/null; then echo "already running: $(cat "$OUT/go.pid")"; exit 0; fi
  nohup setsid bash e2e/perf/f6/phases.sh "$@" > "$OUT/go.$(date +%H%M%S).log" 2>&1 < /dev/null &
  echo $! > "$OUT/go.pid"
  echo "started $! : $*"
  ;;
status)
  uptime
  ls -la "$OUT" 2>/dev/null | tail -40
  [ -f "$OUT/go.pid" ] && { kill -0 "$(cat "$OUT/go.pid")" 2>/dev/null && echo RUNNING || echo ENDED; }
  for f in "$OUT"/go.*.log; do [ -f "$f" ] && { echo "== $f"; tail -${TAILN:-25} "$f"; }; done
  ;;
cat)
  for f in "$@"; do echo "=====FILE $f"; cat "$OUT/$f" 2>/dev/null; done
  ;;
teardown)
  if [ -f "$BT/env.sh" ]; then
    . "$BT/env.sh"
    [ -f "$OUT/go.pid" ] && kill -- -"$(cat "$OUT/go.pid")" 2>/dev/null
    for ws in "$T"/perf/ws*; do [ -d "$ws" ] && (cd "$ws" && orch stop > /dev/null 2>&1); done
    sleep 2
    # every process that still carries our test home in its environment
    for p in /proc/[0-9]*; do
      if tr '\0' '\n' < "$p/environ" 2>/dev/null | grep -q "^ORCH_HOME=$T/orch-home$"; then
        pid=${p#/proc/}; [ "$pid" = "$$" ] || kill "$pid" 2>/dev/null
      fi
    done
    tmux ls 2>/dev/null | head -5
    sleep 2
    case $T in "$RH"/.orch-test/b5741.*) rm -rf -- "$T" ;; esac
    echo "removed $T"
  fi
  case $BT in "$RH"/bt/b5741-*) rm -rf -- "$BT" ;; esac
  echo "removed $BT"; ls "$RH/bt" 2>/dev/null | head; ls "$RH/.orch-test" 2>/dev/null | grep b5741
  ;;
esac
