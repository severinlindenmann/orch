#!/bin/bash
# spare_job.sh (ORCH-5245, step 2 of the remote hosts plan, smallest part): one command runs a job brief as a Claude
# Code session on a spare Mac, with the key from orch's key store, and keeps the session's log here.
#
#   scripts/spare_job.sh run --name <job> --brief <file> [--model <model>] [--key <profile>]
#                            [--workspace <folder>] [--log <file>]
#
#   scripts/spare_job.sh run --name bud-12 --brief ~/jobs/bud-12.md --workspace ~/workspace-orch
#
# The session itself is scripts/spare_session.sh (ORCH-4747): a copy of your last commit's files goes there, the
#   brief is its prompt, its commits come back onto your branch. Push, pull request and ticket steps stay here.
# The sign-in: an Anthropic API key with a spend limit, or a Claude subscription token (`claude setup-token`); the
#   only secret a spare Mac may get (owner, ORCH-4747 and ORCH-5245). It comes
#   from orch's key store: this command starts itself again through `orch secret env <profile>` (default profile:
#   spare-mac, in the workspace --workspace names, default: this folder's), which records the use on the helper's
#   run. Started with ANTHROPIC_API_KEY already set (for example by a person's own `orch secret env`), it uses that.
#   The key is never a command word and never written to a file, here or there. On the spare Mac the session's own
#   commands (shell, tool servers) do not get it (where bubblewrap is installed there), and wherever it still shows in the output it is replaced before
#   the output is shown or logged.
# The log: everything the session printed, in <git folder>/spare-job-<job>.log (or --log), also shown as it runs.
# Exit code: the session's. No spare Mac on: nothing is started here and the code is 75, so the caller can run
#   the job its usual way. Commits that hold the key: code 72.
# A bridge script (R4.6): its job moves into orch with ORCH-4747 (step 3), then it is deleted.
#
# One time, by a person (orch refuses a helper), in the workspace that keeps the key:
#   pbpaste | orch secret add spare-mac-key --type token
#   orch secret profile set spare-mac --env ANTHROPIC_API_KEY=spare-mac-key
#   orch secret profile agents-enable spare-mac
set -u
die() { echo "spare-job: $*" >&2; exit 2; }
USAGE="usage: spare_job.sh run --name <job> --brief <file> [--model <model>] [--key <profile>] [--workspace <folder>] [--log <file>]"
SELF="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"

[ "${1:-}" = run ] || { sed -n '2,27p' "$0"; exit 2; }
shift; job=""; brief=""; model=sonnet; profile=spare-mac; ws=""; log=""; inside=""
while [ $# -gt 0 ]; do
  case "$1" in
    --name|--brief|--model|--key|--workspace|--log|--inside)
      [ $# -ge 2 ] && [ -n "$2" ] || die "$1 needs a value. $USAGE"
      case "$1" in
        --name) job=$2 ;; --brief) brief=$2 ;; --model) model=$2 ;; --key) profile=$2 ;;
        --workspace) ws=$2 ;; --log) log=$2 ;; --inside) inside=$2 ;;
      esac
      shift 2 ;;
    *) die "$USAGE" ;;
  esac
done
[ -n "$job" ] && [ -n "$brief" ] || die "$USAGE"
case "$job" in .*|-*|*[!A-Za-z0-9._-]*) die "--name takes letters, digits, dot, dash and underscore only, and starts with a letter or digit." ;; esac

# --inside <folder>: this is the second start, under `orch secret env`, which starts in an empty folder. The first
# start hands over its working tree (and, below, its home folder and PATH, so ssh finds the spare Mac's sign-in).
if [ -n "$inside" ]; then
  [ -n "${ANTHROPIC_API_KEY:-}" ] ||
    die "the key profile '$profile' did not set ANTHROPIC_API_KEY. A person sets it: orch secret profile set $profile --env ANTHROPIC_API_KEY=<key name>"
  [ -z "$log" ] || : > "$log"   # the key arrived: a later refusal is not the key store's
  cd "$inside" || exit 2
fi

case "$brief" in /*) ;; *) brief="$PWD/$brief" ;; esac
[ -f "$brief" ] && [ -s "$brief" ] || die "the brief $brief is missing or empty. Give the job's text as a file."
top=$(git rev-parse --show-toplevel 2>/dev/null) || die "not inside a git working tree. Run it from the job's working tree."
[ -n "$log" ] || log="$(git rev-parse --absolute-git-dir)/spare-job-$job.log"
case "$log" in /*) ;; *) log="$PWD/$log" ;; esac

if [ -z "${ANTHROPIC_API_KEY:-}" ]; then
  # first start: no key here. orch's key store hands it to the second start only.
  ORCH=${ORCH_CMD:-orch}
  command -v "$ORCH" >/dev/null 2>&1 || die "orch is not on this computer's PATH, so the key cannot be read from its key store."
  [ -z "$ws" ] || cd "$ws" || die "the workspace folder $ws is not there."
  rm -f "$log"
  "$ORCH" secret env "$profile" -- /usr/bin/env HOME="$HOME" PATH="$PATH" \
    ${EXTRA_POWER_CMD:+EXTRA_POWER_CMD="$EXTRA_POWER_CMD"} /bin/bash "$SELF" run \
    --name "$job" --brief "$brief" --model "$model" --key "$profile" --log "$log" --inside "$top"
  rc=$?
  [ -e "$log" ] || echo "spare-job: orch's key store did not hand over the key (profile '$profile'), so nothing was started. Next: a person sets the profile up once (the three lines at the top of $SELF); a helper also needs its own active run (orch run claim)." >&2
  exit $rc
fi

key=$ANTHROPIC_API_KEY
case "$(cat "$brief")" in *"$key"*) false ;; esac ||
  die "the brief holds the key itself. Take it out: the brief travels as a file."
: > "$log" || die "cannot write the log $log"
w=$(mktemp -d); trap 'rm -rf "$w"' EXIT
echo "spare-job: $job starts (model $model); log: $log" >&2

# What runs as the session. Only on a spare Mac (extra-power's job folders are ~/jobs/<job>): with none on,
# spare_session.sh would run it here, and a session with every permission and a handed-over sign-in is not started on this
# computer by this command.
# CLAUDE_CODE_SUBPROCESS_ENV_SCRUB: Claude Code keeps the key for its own calls and takes it out of what it starts
# (shell commands, tool servers), so a job's command cannot print it or write it into the job folder by accident.
# It needs the bubblewrap program on the spare Mac; where that is missing the session says so and runs without.
IFS= read -r -d '' AGENT <<'EOT' || true
case "$PWD" in "$HOME"/jobs/*) ;; *) echo "spare-job: no spare Mac is on, so the job was not started." >&2; exit 75 ;; esac
# a subscription token goes to Claude Code under its own name; as an API key it is refused
case "${ANTHROPIC_API_KEY:-}" in sk-ant-oat*) export CLAUDE_CODE_OAUTH_TOKEN="$ANTHROPIC_API_KEY"; unset ANTHROPIC_API_KEY ;; esac
scrub=1   # needs the bubblewrap program there; without it Claude Code would not start at all
command -v bwrap >/dev/null 2>&1 || { scrub=0; echo "spare-job: bubblewrap is not installed on this spare Mac, so the session's own commands can read the key. Its output and commits are still checked." >&2; }
CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=$scrub claude -p --model "$1" --dangerously-skip-permissions --output-format text; rc=$?
case $rc in 72|75) rc=1 ;; esac   # those two codes mean something else to the caller
exit $rc
EOT
start=$(git rev-parse HEAD)
{ bash "$(dirname "$SELF")/spare_session.sh" run --name "$job" --anthropic-key -- bash -c "$AGENT" spare-job "$model" \
    < "$brief" 2>&1; echo $? > "$w/rc"; } |
  while IFS= read -r line || [ -n "$line" ]; do
    printf '%s\n' "${line//"$key"/[key hidden]}"
  done | tee "$log"
rc=$(cat "$w/rc" 2>/dev/null || echo 70)

echo "spare-job: $job ended with code $rc. Its log: $log" >&2
# the commits are the session's work: one that holds the key must not be pushed
case "$(git log -p --text --no-textconv --no-ext-diff --format="%an %ae %cn %ce %B" "$start"..HEAD 2>/dev/null; cat "$(git rev-parse --absolute-git-dir)/spare-session-$job.patch" 2>/dev/null)" in
  *"$key"*)
    echo "spare-job: the session's commits hold the key. Do not push them. Next: git reset --hard ${start:0:12}, replace the key (it left this computer in a file), then start the job again." >&2
    exit 72 ;;
esac
if [ "$rc" = 0 ]; then
  echo "spare-job: next: look at what came back (git log -p ${start:0:12}..), then push and open the pull request from here." >&2
elif [ "$rc" = 75 ]; then
  echo "spare-job: next: start the job on this computer the usual way, or again when a spare Mac is on (extra-power status)." >&2
else
  echo "spare-job: next: read the end of the log (tail -30 \"$log\") to see why, then start the job again." >&2
fi
exit "$rc"
