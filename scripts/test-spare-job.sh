#!/bin/bash
# Test for spare_job.sh, all in a temp folder: stand-ins for orch's key store, the extra-power command, a pretend
# spare Mac (its home is a folder here) and Claude Code.
#   - the key comes from `orch secret env <profile>` in the named workspace and is never a command word or in a file;
#   - the brief is the session's prompt, the session's output is shown and kept in the log, with the key replaced;
#   - the session's commits come back and the command ends with the session's exit code;
#   - a key already in the environment is used as it is; a missing brief or a brief holding the key refuses the start;
#   - with no spare Mac on nothing runs on this computer; commits that hold the key are named and not to be pushed.
# Run: scripts/test-spare-job.sh
set -u
D=$(cd "$(dirname "$0")" && pwd); C="$D/spare_job.sh"
S=$(mktemp -d "${TMPDIR:-/tmp}/spare-job-test-XXXX"); S=$(cd "$S" && pwd -P); trap 'rm -rf "$S"' EXIT
fail() { echo "FAIL: $*"; exit 1; }
export GIT_CONFIG_NOSYSTEM=1
KEY="made-up-value-123"
mkdir -p "$S/bin" "$S/home" "$S/ws" "$S/empty"

# orch's key store: `orch secret env <profile> -- <words>` starts the words in an empty folder with an empty home,
# the system's program folders and the key in the profile's variable
cat > "$S/bin/orch" <<EOF
#!/bin/bash
{ echo "cwd=\$PWD"; printf '%s\n' "\$@"; } >> "$S/orch.log"
[ "\$1 \$2 \$4" = "secret env --" ] || exit 64
[ "\$3" = spare-mac ] || { echo "Refused: there is no profile named \$3." >&2; exit 1; }
shift 4; cd "$S/empty" && exec /usr/bin/env -i HOME="$S/empty" PATH=/usr/bin:/bin ANTHROPIC_API_KEY="$KEY" "\$@"
EOF

# the extra-power command, as in test-spare-session.sh: copies the working tree to $S/mac/jobs/<job>, runs the words there
cat > "$S/extra-power" <<'EOF'
#!/bin/bash
S=$(cd "$(dirname "$0")" && pwd)
shift; job=$2; shift 2
printf '%s\n' "$@" >> "$S/words.log"
[ "$1" = --with-anthropic-key ] || exit 98
shift 2
[ -n "${ANTHROPIC_API_KEY:-}" ] || exit 2
[ "${EP_MODE:-on}" = off ] && exec "$@"
top=$(git rev-parse --show-toplevel); m="$S/mac/jobs"; mkdir -p "$m/$job"
snap=$(cd "$top" && export GIT_INDEX_FILE="$S/idx" && git read-tree HEAD && git add -A . && git commit-tree "$(git write-tree)" -m snapshot)
git init -q --bare "$m/$job.git" 2>/dev/null
(cd "$top" && git push -q -f "$m/$job.git" "$snap:refs/heads/run") || exit 99
cd "$m/$job" && git --git-dir="../$job.git" --work-tree=. reset -q --hard "$snap" &&
  git --git-dir="../$job.git" --work-tree=. clean -fdq && HOME="$S/mac" "$@" </dev/null
EOF

# Claude Code: answers its prompt, commits one file, and (a careless job) prints the key twice in one line
cat > "$S/bin/claude" <<'EOF'
#!/bin/bash
prompt=$(cat)
echo "claude: words: $*"
echo "claude: in $PWD, scrub=${CLAUDE_CODE_SUBPROCESS_ENV_SCRUB:-off}"
echo "claude: brief was: $prompt"
echo "claude: sign-in: api=${ANTHROPIC_API_KEY:+set} token=${CLAUDE_CODE_OAUTH_TOKEN:+set}"
echo "careless: ${ANTHROPIC_API_KEY:-none} and again ${ANTHROPIC_API_KEY:-none}" >&2
[ -z "${CLAUDE_LEAK:-}" ] || echo "${ANTHROPIC_API_KEY:-none}" > kept.txt
echo "$prompt" > done.txt && git add -A && git commit -qm "Do the brief" || exit 90
exit "${CLAUDE_EXIT:-0}"
EOF
printf '#!/bin/bash\n' > "$S/bin/bwrap"   # the spare Mac has bubblewrap (case 6: it has not)
chmod +x "$S/bin/orch" "$S/bin/claude" "$S/bin/bwrap"

git -c init.defaultBranch=develop init -q "$S/repo"; cd "$S/repo" || exit 1
git config user.name "Test Person"; git config user.email person@example.invalid
echo one > file.txt; git add file.txt; git commit -qm first
echo "say hello" > "$S/brief.md"
run() { EXTRA_POWER_CMD="$S/extra-power" HOME="$S/home" PATH="$S/bin:${SYS:-/usr/bin:/bin}" bash "$C" run "$@"; }
unset ANTHROPIC_API_KEY

# 1. the key comes from orch's key store, the session runs on the spare Mac, the log stays here
out=$(run --name job1 --brief "$S/brief.md" --workspace "$S/ws" --model haiku 2>"$S/err"); rc=$?
[ $rc = 0 ] || fail "exit code $rc: $out $(cat "$S/err")"
grep -qx "cwd=$S/ws" "$S/orch.log" || fail "orch was not asked in the workspace folder: $(cat "$S/orch.log")"
grep -qx "spare-mac" "$S/orch.log" || fail "the default key profile was not used: $(cat "$S/orch.log")"
L="$S/repo/.git/spare-job-job1.log"
[ -f "$L" ] || fail "no log at $L: $(cat "$S/err")"
[ "$out" = "$(cat "$L")" ] || fail "the log is not what was shown"
grep -q "claude: in $S/mac/jobs/job1, scrub=1" "$L" || fail "the session did not run on the spare Mac with the key kept from its commands: $out"
grep -q "claude: words: -p --model haiku --dangerously-skip-permissions --output-format text" "$L" || fail "the agent command: $out"
grep -qx "claude: brief was: say hello" "$L" || fail "the brief did not arrive as the prompt: $out"
grep -qx "careless: \[key hidden\] and again \[key hidden\]" "$L" || fail "the key was not replaced in the log: $out"
grep -rq "$KEY" "$S/repo" "$S/mac" "$S/home" "$S/empty" "$S/err" "$S/orch.log" "$S/words.log" && fail "the key was written somewhere"
[ "$(git log --format=%s | tr '\n' '|')" = "Do the brief|first|" ] || fail "commits: $(git log --format=%s)"
[ -z "$(git status --porcelain)" ] || fail "the working tree is not clean afterwards"
grep -q "job1 ended with code 0. Its log: $L" "$S/err" && grep -q "next: look at what came back" "$S/err" || fail "no closing lines: $(cat "$S/err")"

# 2. a key already in the environment is used; orch is not asked; the session's exit code and --log are kept
: > "$S/orch.log"
echo "say more" > "$S/brief2.md"
out=$(CLAUDE_EXIT=3 ANTHROPIC_API_KEY="$KEY" run --name job2 --brief "$S/brief2.md" --log "$S/job2.log" 2>"$S/err"); rc=$?
[ $rc = 3 ] || fail "exit code $rc, expected the session's 3: $(cat "$S/err")"
[ ! -s "$S/orch.log" ] || fail "orch was asked although the key was there"
grep -q "claude: brief was: say more" "$S/job2.log" || fail "--log was not used"
grep -q "$KEY" "$S/job2.log" && fail "the key is in the log"
grep -q "next: read the end of the log" "$S/err" || fail "a failed job does not say what to do next: $(cat "$S/err")"

# 3. refused before anything starts
: > "$S/words.log"; : > "$S/orch.log"
out=$(run --name job3 --brief "$S/none.md" 2>&1); rc=$?
[ $rc = 2 ] && echo "$out" | grep -q "missing or empty" || fail "a missing brief was not refused: $rc $out"
echo "use $KEY please" > "$S/bad.md"
out=$(ANTHROPIC_API_KEY="$KEY" run --name job3 --brief "$S/bad.md" 2>&1); rc=$?
[ $rc = 2 ] && echo "$out" | grep -q "holds the key itself" || fail "a brief with the key was not refused: $rc $out"
echo "$out" | grep -q "$KEY" && fail "the refusal printed the key"
out=$(run --name "bad name" --brief "$S/brief.md" 2>&1); rc=$?
[ $rc = 2 ] || fail "a job name with a space: $rc $out"
out=$(run --name .. --brief "$S/brief.md" 2>&1); rc=$?
[ $rc = 2 ] || fail "the job name '..': $rc $out"
out=$(run --name job3 --brief 2>&1); rc=$?
[ $rc = 2 ] || fail "--brief without a value: $rc $out"
[ -s "$S/words.log" ] || [ -s "$S/orch.log" ] && fail "a refused start still reached orch or extra-power"
# no such profile: orch's own refusal is passed on with its code
out=$(run --name job3 --brief "$S/brief.md" --key other 2>&1); rc=$?
[ $rc = 1 ] && echo "$out" | grep -q "no profile named other" && echo "$out" | grep -q "Next: a person sets the profile up once" || fail "a missing profile: $rc $out"
[ -s "$S/words.log" ] && fail "a missing profile still reached extra-power"


# 4. no spare Mac on: nothing is started on this computer, code 75
before=$(git rev-parse HEAD)
out=$(EP_MODE=off ANTHROPIC_API_KEY="$KEY" run --name job4 --brief "$S/brief.md" 2>"$S/err"); rc=$?
[ $rc = 75 ] && echo "$out" | grep -q "no spare Mac is on" || fail "no spare Mac: $rc $out $(cat "$S/err")"
echo "$out" | grep -q "claude:" && fail "the session ran on this computer"
grep -q "next: start the job on this computer the usual way" "$S/err" || fail "no spare Mac: no next step: $(cat "$S/err")"
[ "$(git rev-parse HEAD)" = "$before" ] || fail "no spare Mac: the branch changed"

# 5. a session that commits the key: the command says so and ends with 72 (the env scrub is what prevents it)
echo "say three" > "$S/brief3.md"
out=$(CLAUDE_LEAK=1 ANTHROPIC_API_KEY="$KEY" run --name job5 --brief "$S/brief3.md" 2>"$S/err"); rc=$?
[ $rc = 72 ] && grep -q "hold the key. Do not push" "$S/err" || fail "commits with the key: $rc $(cat "$S/err")"
grep -q "$KEY" "$S/err" && fail "the warning printed the key"

# 6. a spare Mac without bubblewrap: the session still runs and says that its commands can read the key
# (this computer may have a real one, as GitHub's machines do: the system's programs are linked without it)
mkdir "$S/sys"; ln -s /usr/bin/* /bin/* "$S/sys/" 2>/dev/null; rm -f "$S/sys/bwrap" "$S/bin/bwrap"
git reset -q --hard "$before"; echo "say six" > "$S/brief6.md"
out=$(SYS="$S/sys" ANTHROPIC_API_KEY="$KEY" run --name job6 --brief "$S/brief6.md" 2>"$S/err"); rc=$?
[ $rc = 0 ] && echo "$out" | grep -q "scrub=0" && echo "$out" | grep -q "bubblewrap is not installed" || fail "no bubblewrap: $rc $out"

# 7. a subscription token reaches Claude Code under its own name only, and is hidden like any key
git reset -q --hard "$before"; echo "say seven" > "$S/brief7.md"
tok="sk-ant-oat01-made-up"
out=$(ANTHROPIC_API_KEY="$tok" run --name job7 --brief "$S/brief7.md" 2>"$S/err"); rc=$?
[ $rc = 0 ] && echo "$out" | grep -qx "claude: sign-in: api= token=set" || fail "subscription token: $rc $out"
echo "$out" | grep -q "$tok" && fail "the token was shown"

# 8. a session that itself ends with 75 or 72 is a failed job (1), not "no spare Mac" or "key in the commits"
git reset -q --hard "$before"; echo "say eight" > "$S/brief8.md"
out=$(CLAUDE_EXIT=75 ANTHROPIC_API_KEY="$KEY" run --name job8 --brief "$S/brief8.md" 2>"$S/err"); rc=$?
[ $rc = 1 ] || fail "a session's own 75: $rc $(cat "$S/err")"

echo "test-spare-job: PASS"
