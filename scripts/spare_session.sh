#!/bin/bash
# spare_session.sh (ORCH-4747, first step): one whole agent session works on a spare Mac instead of this computer,
# and the commits it makes come back onto your branch. Tests already go there (scripts/spare_mac.cjs); this moves
# the session itself, which is what fills this computer's memory.
#
#   scripts/spare_session.sh run --name <job> [--env NAME]... -- <agent command...>   < prompt
#
#   scripts/spare_session.sh run --name bud-12 --env CLAUDE_CODE_OAUTH_TOKEN -- \
#       claude -p --model claude-opus-5-5 --dangerously-skip-permissions < brief.md
#
# What goes there: a copy of your last commit's files (no history, through the extra-power command), the prompt on
#   the session's standard input, and the value of each --env NAME. Those values travel on standard input, never as
#   a command word (a word shows in process lists and in the spare Mac's job list), and are not written to a file.
# What comes back: the session's output as it runs, its exit code, and its commits (work it left uncommitted comes
#   as one last commit), put on your branch with `git am`. Look at them before you push: they are the agent's work.
#   Push and pull request stay here: the spare Mac gets no GitHub sign-in, no ticket store and no secret of this
#   computer.
# No spare Mac on: the session runs here, as extra-power does for every job.
# The agent is any command (R1.5). A bridge script (R4.6): its job moves into orch with ORCH-4747.
set -u
MARK="@@spare-session"
die() { echo "spare-session: $*" >&2; exit 2; }

# Runs on the spare Mac inside the job folder (or here, when extra-power found no Mac). It says it is ready first:
# only then does this computer send anything, so no earlier step of the copy can swallow the input.
IFS= read -r -d '' THERE <<'EOT' || true
set -u
echo "@@spare-session ready"
IFS= read -r code   # this run's one-time code: not exported, so the session cannot mark output as its commits
while IFS= read -r l && [ -n "$l" ]; do export "${l%%=*}=$(printf %s "${l#*=}" | base64 --decode)"; done
case "$PWD" in "$HOME"/jobs/*) ;; *) echo "spare-session: no spare Mac took it, the session runs here" >&2; exec "$@" ;; esac
g="$PWD.git"; t=$(mktemp -d)
# a spare Mac may have no git identity of its own, and without one no commit can be made
export GIT_AUTHOR_NAME="${GIT_AUTHOR_NAME:-spare-session}" GIT_COMMITTER_NAME="${GIT_COMMITTER_NAME:-spare-session}"
export GIT_AUTHOR_EMAIL="${GIT_AUTHOR_EMAIL:-spare-session@localhost}" GIT_COMMITTER_EMAIL="${GIT_COMMITTER_EMAIL:-spare-session@localhost}"
trap 'rm -rf "$t" .git; git --git-dir="$g" config core.bare true' EXIT
# the job folder becomes a normal working tree for the session (extra-power keeps its git folder beside it)
git --git-dir="$g" config core.bare false && echo "gitdir: $g" > .git &&
  base=$(git commit-tree "$(git write-tree)" -m "spare-session: where the session started") &&
  git update-ref refs/heads/spare-session "$base" && git symbolic-ref HEAD refs/heads/spare-session ||
  { echo "spare-session: could not prepare the copy on the spare Mac" >&2; exit 70; }
# the agent tool keeps its own files (conversation, settings) in a folder that is deleted when the session ends
export SPARE_SESSION_TMP="$t" CLAUDE_CONFIG_DIR="${CLAUDE_CONFIG_DIR:-$t/claude}"
"$@"; rc=$?
# programs the session left running still hold its values and could write into the job folder: stop this run's only
for e in /proc/[0-9]*/environ; do
  p=${e#/proc/}; p=${p%/environ}
  [ "$p" != $$ ] && grep -qzxF "SPARE_SESSION_TMP=$t" "$e" 2>/dev/null && kill "$p" 2>/dev/null
done
if [ -n "$(git status --porcelain)" ]; then
  git add -A && git commit -qm "spare-session: work the session left uncommitted" ||
    echo "spare-session: the work the session left uncommitted could not be committed and is lost" >&2
fi
[ "$(git rev-parse HEAD)" != "$base" ] &&
  printf '\n@@spare-session patch %s %s\n' "$code" "$(git format-patch --stdout --binary "$base"..HEAD | gzip -c | base64 | tr -d '\n')"
exit $rc
EOT

[ "${1:-}" = run ] || { sed -n '2,19p' "$0"; exit 2; }
shift; job=""; envs=()
while :; do
  case "${1:-}" in
    --name) job=${2:-}; shift 2 ;;
    --env) envs+=("${2:-}"); shift 2 ;;
    --) shift; break ;;
    *) die "usage: spare_session.sh run --name <job> [--env NAME]... -- <agent command...>" ;;
  esac
done
[ -n "$job" ] && [ $# -gt 0 ] || die "usage: spare_session.sh run --name <job> [--env NAME]... -- <agent command...>"
for n in ${envs[@]+"${envs[@]}"}; do
  [[ $n =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] && [ -n "${!n+x}" ] || die "--env $n: no such value is set here. Set it, or leave the option out."
done
top=$(git rev-parse --show-toplevel 2>/dev/null) || die "not inside a git working tree. Run it from the repository."
cd "$top" || exit 2
[ -z "$(git status --porcelain)" ] ||
  die "this working tree has changes that are not committed. Commit them first: the session starts from your last commit."
EP=${EXTRA_POWER_CMD:-$HOME/workspace-orch/.agents/skills/extra-power/extra-power}
[ -f "$EP" ] || die "the extra-power command is not on this computer ($EP). Run the agent command here instead."

payload() {   # what the far side gets on standard input: this run's code, name=value lines, an empty line, the prompt
  local n v
  echo "$code"
  for n in ${envs[@]+"${envs[@]}"}; do printf '%s=%s\n' "$n" "$(printf %s "${!n}" | base64 | tr -d '\n')"; done
  for n in name email; do
    v=$(git config "user.$n") || continue
    v=$(printf %s "$v" | base64 | tr -d '\n')
    [ $n = name ] && printf 'GIT_AUTHOR_NAME=%s\nGIT_COMMITTER_NAME=%s\n' "$v" "$v" || printf 'GIT_AUTHOR_EMAIL=%s\nGIT_COMMITTER_EMAIL=%s\n' "$v" "$v"
  done
  echo
  [ -t 4 ] || cat <&4
}

code=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
w=$(mktemp -d); trap 'rm -rf "$w"' EXIT
mkfifo "$w/in"; exec 3<>"$w/in" 4<&0
{ bash "$EP" run --name "$job" -- bash -c "$THERE" spare-session "$@" < "$w/in"; echo $? > "$w/rc"; } 3<&- 4<&- |
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      "$MARK ready") payload >&3 & exec 3>&- ;;
      "$MARK patch $code "*) printf '%s' "${line#"$MARK patch $code "}" > "$w/patch" ;;
      *) printf '%s\n' "$line" ;;
    esac
  done &
exec 3>&- 4<&-
wait
rc=$(cat "$w/rc" 2>/dev/null || echo 70)

if [ -s "$w/patch" ]; then
  before=$(git rev-parse --short HEAD)
  if base64 --decode < "$w/patch" | gunzip -c | git am -q 2>"$w/am.err"; then
    echo "spare-session: $(git rev-list --count "$before"..HEAD) commit(s) came back onto $(git rev-parse --abbrev-ref HEAD). Files they change:" >&2
    git --no-pager diff --stat "$before"..HEAD >&2
    echo "spare-session: next: look at them (git log -p $before..) before you run or push anything: hooks, scripts and CI files among them would run with your sign-ins." >&2
  else
    git am --abort 2>/dev/null
    keep="$(git rev-parse --absolute-git-dir)/spare-session-$job.patch"
    base64 --decode < "$w/patch" | gunzip -c > "$keep"
    echo "spare-session: the session's commits did not fit onto this branch. They are kept in $keep. Next: git am \"$keep\" after you look at why." >&2
    [ "$rc" = 0 ] && rc=71
  fi
else
  echo "spare-session: the session ended with code $rc and sent no commits back." >&2
fi
exit "$rc"
