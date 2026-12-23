set -e
umask 022
mkdir -p "$HOME/pw5204" && cd "$HOME/pw5204" && [ -d node_modules/playwright ] || npm i --silent playwright@1.64.1
cd "$OLDPWD"
export PW_DIR="$HOME/pw5204/node_modules"
mkdir -p shots
echo "== 450 MB"; date +%s; rc=0
E2E_SHOTS="$PWD/shots" E2E_SHARE_MB=450 sh e2e/run.sh P12 --mode local 2>&1 | tail -40 || rc=1
date +%s; echo "== 20 MB (as in CI)"
sh e2e/run.sh P12 --mode local 2>&1 | tail -15 || rc=1
ls -la shots; exit $rc
