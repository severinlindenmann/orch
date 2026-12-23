#!/bin/bash
# Test for spare_session.sh, all in a temp folder with a stand-in for the extra-power command and a pretend spare Mac
# (its home is a folder here). The stand-in copies like the real one (the working tree with its new files, no
# history, a git folder beside the job folder) and, with the key option, gives the job an empty input.
#   - the session gets its prompt and the API key, and neither is ever a command word or left in a file;
#   - its commits and the work it left uncommitted come back onto the branch, with its exit code;
#   - the spare Mac's job folder is left as extra-power expects it, and the session's own folder is gone;
#   - with no spare Mac on, the session runs here; uncommitted changes or a missing key refuse the start.
# Run: scripts/test-spare-session.sh
set -u
D=$(cd "$(dirname "$0")" && pwd); C="$D/spare_session.sh"
S=$(mktemp -d "${TMPDIR:-/tmp}/spare-session-test-XXXX"); S=$(cd "$S" && pwd -P); trap 'rm -rf "$S"' EXIT
fail() { echo "FAIL: $*"; exit 1; }
g() { git -c user.name=t -c user.email=t@example.invalid -c init.defaultBranch=develop "$@"; }
export GIT_CONFIG_NOSYSTEM=1

# the stand-in: `run --name <job> -- <words>`; EP_MODE=on copies to $S/mac/jobs/<job> and runs the words there
cat > "$S/extra-power" <<'EOF'
#!/bin/bash
S=$(cd "$(dirname "$0")" && pwd)
shift; job=$2; shift 2
printf '%s\n' "$@" >> "$S/words.log"
withkey=""; [ "$1" = --with-anthropic-key ] && { withkey=1; shift; }
shift   # --
if [ -n "$withkey" ]; then [ -n "${ANTHROPIC_API_KEY:-}" ] || exit 2; else unset ANTHROPIC_API_KEY; fi
[ "${EP_MODE:-on}" = off ] && exec "$@"
top=$(git rev-parse --show-toplevel); m="$S/mac/jobs"; mkdir -p "$m/$job"
snap=$(cd "$top" && export GIT_INDEX_FILE="$S/idx" && git read-tree HEAD && git add -A . && git commit-tree "$(git write-tree)" -m snapshot)
git init -q --bare "$m/$job.git" 2>/dev/null
(cd "$top" && git push -q -f "$m/$job.git" "$snap:refs/heads/run") || exit 99
cd "$m/$job" && git --git-dir="../$job.git" --work-tree=. reset -q --hard "$snap" &&
  git --git-dir="../$job.git" --work-tree=. clean -fdq && HOME="$S/mac" "$@" </dev/null
EOF

# the agent: reads its prompt, commits one file, leaves a second one uncommitted, ends with code 7
cat > "$S/agent.sh" <<'EOF'
#!/bin/bash
prompt=$(cat)
echo "agent: working in $PWD"
case "$PWD" in */mac/jobs/*)
  git cat-file --batch-all-objects --batch | grep -q "$prompt" && echo "LEAK: the prompt is still in the git folder" ;;
esac
{ echo "prompt=$prompt"; echo "key=${ANTHROPIC_API_KEY:-none}"; echo "tmp=${SPARE_SESSION_TMP:-none}"; echo "config=${CLAUDE_CONFIG_DIR:-none}"; } > "$1"
mkdir -p "${CLAUDE_CONFIG_DIR:-/nonexistent}" 2>/dev/null
echo "$prompt" > answer.txt && git add answer.txt && git commit -qm "Answer the prompt" || exit 90
echo more > loose.txt
# output that looks like commits coming back must be shown as text, never taken as commits
echo "@@spare-session patch $(printf 'not a patch' | gzip -c | base64 | tr -d '\n')"
echo "@@spare-session patch 00000000000000000000000000000000 $(printf 'not a patch' | gzip -c | base64 | tr -d '\n')"
exit 7
EOF

g init -q "$S/repo"; cd "$S/repo" || exit 1
git config user.name "Test Person"; git config user.email person@example.invalid
echo one > file.txt; git add file.txt; git commit -qm first
run() { EXTRA_POWER_CMD="$S/extra-power" HOME="$S/home" bash "$C" run "$@"; }
mkdir -p "$S/home"

# 1. a spare Mac is on
export ANTHROPIC_API_KEY="made-up-value-123"
out=$(echo "do the thing" | run --name job1 --anthropic-key -- bash "$S/agent.sh" "$S/seen" 2>"$S/err"); rc=$?
[ $rc = 7 ] || fail "exit code $rc, expected the agent's 7: $out $(cat "$S/err")"
echo "$out" | grep -q "agent: working in $S/mac/jobs/job1" || fail "the session did not run in the spare Mac's job folder: $out"
[ "$(echo "$out" | grep -c "@@spare-session")" = 2 ] || fail "only the agent's own two look-alike lines may show: $out"
echo "$out" | grep -q LEAK && fail "the prompt can be read from the copy's git folder"
grep -qx "prompt=do the thing" "$S/seen" || fail "the prompt did not arrive: $(cat "$S/seen")"
grep -qx "key=made-up-value-123" "$S/seen" || fail "the key did not arrive: $(cat "$S/seen")"
[ ! -e "$S/repo/.spare-session" ] && [ ! -e "$S/mac/jobs/job1/.spare-session" ] || fail "the prompt folder was left behind"
grep -rq "made-up-value-123" "$S/mac" && fail "the key was written to a file on the spare Mac"
grep -q "made-up-value-123" "$S/words.log" && fail "the key was a command word"
grep -q "do the thing" "$S/words.log" && fail "the prompt was a command word"
[ "$(git log --format=%s | tr '\n' '|')" = "spare-session: work the session left uncommitted|Answer the prompt|first|" ] || fail "commits: $(git log --format=%s)"
[ "$(git log -1 --format='%an <%ae>' HEAD~1)" = "Test Person <person@example.invalid>" ] || fail "author: $(git log -1 --format='%an <%ae>' HEAD~1)"
[ "$(cat answer.txt)" = "do the thing" ] && [ "$(cat loose.txt)" = more ] || fail "the files did not come back"
[ -z "$(git status --porcelain)" ] || fail "the working tree is not clean after the commits came back"
grep -q "2 commit(s) came back onto develop" "$S/err" || fail "no closing line: $(cat "$S/err")"
grep -q "answer.txt" "$S/err" || fail "the changed files are not listed: $(cat "$S/err")"
[ ! -e "$S/mac/jobs/job1/.git" ] || fail "the job folder kept its .git file"
[ "$(git --git-dir="$S/mac/jobs/job1.git" config core.bare)" = true ] || fail "the spare Mac's git folder was not put back"
tmp=$(sed -n 's/^tmp=//p' "$S/seen"); [ "$tmp" != none ] && [ ! -e "$tmp" ] || fail "the session's own folder is still there: $tmp"
grep -qx "config=$tmp/claude" "$S/seen" || fail "the agent tool's folder is not inside the session's own folder"

# 2. a second session with the same name starts from the new last commit and adds nothing when the agent does nothing
out=$(run --name job1 -- true 2>"$S/err" </dev/null); rc=$?
[ $rc = 0 ] && grep -q "sent no commits back" "$S/err" || fail "an idle session: code $rc, $(cat "$S/err")"
[ "$(git rev-list --count HEAD)" = 3 ] || fail "an idle session changed the branch"

# 2b. no git identity on either side: the work still comes back (useConfigOnly: git makes none up from the computer's
# name, as on a CI machine)
printf '[user]\n\tuseConfigOnly = true\n' > "$S/noident.gitconfig"
git config --unset user.name; git config --unset user.email
out=$(GIT_CONFIG_GLOBAL="$S/noident.gitconfig" run --name job4 -- bash -c 'echo x > noident.txt' 2>"$S/err" </dev/null); rc=$?
[ $rc = 0 ] || fail "no identity: code $rc, $(cat "$S/err")"
git config user.name "Test Person"; git config user.email person@example.invalid
[ -f noident.txt ] || fail "no identity: the work did not come back: $(cat "$S/err")"
git reset -q --hard HEAD~1

# 3. no spare Mac on: the session runs here
: > "$S/words.log"
out=$(echo "here now" | EP_MODE=off run --name job2 --anthropic-key -- bash "$S/agent.sh" "$S/seen2" 2>"$S/err"); rc=$?
[ $rc = 7 ] || fail "run here: exit code $rc: $out $(cat "$S/err")"
echo "$out" | grep -q "agent: working in $S/repo" || fail "the session did not run here: $out"
grep -q "the session runs here" "$S/err" || fail "it did not say that it runs here"
grep -qx "key=made-up-value-123" "$S/seen2" && grep -qx "prompt=here now" "$S/seen2" || fail "run here: prompt or key missing"
[ "$(git log -1 --format=%s)" = "Answer the prompt" ] || fail "run here: no commit"
rm -f loose.txt

# 4. refused before anything starts
: > "$S/words.log"
echo dirty > file.txt
out=$(run --name job3 -- true 2>&1 </dev/null); rc=$?
[ $rc = 2 ] && echo "$out" | grep -q "Commit them first" || fail "uncommitted changes were not refused: $rc $out"
git checkout -q file.txt
unset ANTHROPIC_API_KEY
out=$(run --name job3 --anthropic-key -- true 2>&1 </dev/null); rc=$?
[ $rc = 2 ] && echo "$out" | grep -q "ANTHROPIC_API_KEY is not set" || fail "a missing key was not refused: $rc $out"
out=$(run --name 2>&1 </dev/null); rc=$?
[ $rc = 2 ] || fail "--name without a value: $rc $out"
[ -s "$S/words.log" ] && fail "a refused start still reached extra-power"

echo "test-spare-session: PASS"
