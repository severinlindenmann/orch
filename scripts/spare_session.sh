#!/bin/bash
# spare_session.sh (ORCH-4747, first step): one whole agent session works on a spare Mac instead of this computer,
# and the commits it makes come back onto your branch. Tests already go there (scripts/spare_mac.cjs); this moves
# the session itself, which is what fills this computer's memory.
#
#   scripts/spare_session.sh run --name <job> [--anthropic-key] -- <agent command...>   < prompt
#
#   ANTHROPIC_API_KEY=... scripts/spare_session.sh run --name bud-12 --anthropic-key -- \
#       claude -p --model sonnet --dangerously-skip-permissions < brief.md
#
# What goes there: a copy of your last commit's files (no history, through the extra-power command) and the prompt,
#   as a file in that copy which is removed before the session starts. The one secret a run may bring is an
#   Anthropic sign-in (--anthropic-key: an API key with a spend limit or a subscription token, ORCH-5245), handed
#   over by extra-power's own option.
# What comes back: the session's output as it runs, its exit code, and its commits (work it left uncommitted comes
#   as one last commit), put on your branch with `git am`. Look at them before you push: they are the agent's work.
#   Push and pull request stay here: the spare Mac gets no GitHub sign-in and no ticket store.
# No spare Mac on: the session runs here, as extra-power does for every job.
# The agent is any command (R1.5). A bridge script (R4.6): its job moves into orch with ORCH-4747.
set -u
MARK="@@spare-session"
die() { echo "spare-session: $*" >&2; exit 2; }

# Runs on the spare Mac inside the job folder (or here, when extra-power found no Mac). What the run needs is in
# .spare-session/ of the copy; it is read and removed before the session starts.
IFS= read -r -d '' THERE <<'EOT' || true
set -u
s=.spare-session
code=$(cat $s/code)   # this run's one-time code: not exported, so the session cannot mark output as its commits
name=$(cat $s/name); email=$(cat $s/email)
exec < $s/prompt
rm -rf $s
case "$PWD" in "$HOME"/jobs/*) ;; *) echo "spare-session: no spare Mac took it, the session runs here" >&2; exec "$@" ;; esac
g="$PWD.git"; t=$(mktemp -d)
# a spare Mac may have no git identity of its own, and without one no commit can be made
export GIT_AUTHOR_NAME="${name:-spare-session}" GIT_COMMITTER_NAME="${name:-spare-session}"
export GIT_AUTHOR_EMAIL="${email:-spare-session@localhost}" GIT_COMMITTER_EMAIL="${email:-spare-session@localhost}"
trap 'rm -rf "$t" .git; git --git-dir="$g" config core.bare true' EXIT
# the job folder becomes a normal working tree for the session (extra-power keeps its git folder beside it)
git --git-dir="$g" config core.bare false && echo "gitdir: $g" > .git && git rm -rq --cached --ignore-unmatch $s &&
  base=$(git commit-tree "$(git write-tree)" -m "spare-session: where the session started") &&
  git update-ref refs/heads/spare-session "$base" && git symbolic-ref HEAD refs/heads/spare-session ||
  { echo "spare-session: could not prepare the copy on the spare Mac" >&2; exit 70; }
# the pushed copy still holds the prompt and the code in its git folder: drop it before the session can read them
git for-each-ref --format='delete %(refname)' | grep -vx 'delete refs/heads/spare-session' | git update-ref --stdin && git reflog expire --expire=now --all && git -c gc.autoDetach=false gc -q --prune=now ||
  { echo "spare-session: could not remove the prompt from the copy on the spare Mac" >&2; exit 70; }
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
shift; job=""; key=()
while :; do
  case "${1:-}" in
    --name) [ $# -ge 2 ] || break; job=$2; shift 2 ;;
    --anthropic-key) key=(--with-anthropic-key); shift ;;
    --) shift; break ;;
    *) die "usage: spare_session.sh run --name <job> [--anthropic-key] -- <agent command...>" ;;
  esac
done
[ -n "$job" ] && [ $# -gt 0 ] || die "usage: spare_session.sh run --name <job> [--anthropic-key] -- <agent command...>"
[ ${#key[@]} = 0 ] || [ -n "${ANTHROPIC_API_KEY:-}" ] ||
  die "--anthropic-key: ANTHROPIC_API_KEY is not set here. Set it, or leave the option out."
top=$(git rev-parse --show-toplevel 2>/dev/null) || die "not inside a git working tree. Run it from the repository."
cd "$top" || exit 2
[ -z "$(git status --porcelain)" ] ||
  die "this working tree has changes that are not committed. Commit them first: the session starts from your last commit."
EP=${EXTRA_POWER_CMD:-$HOME/workspace-orch/.agents/skills/extra-power/extra-power}
[ -f "$EP" ] || die "the extra-power command is not on this computer ($EP). Run the agent command here instead."

# without a git identity on this computer the copy could not be sent and the commits not taken back
git var GIT_AUTHOR_IDENT >/dev/null 2>&1 && git var GIT_COMMITTER_IDENT >/dev/null 2>&1 || {
  name=$(git config user.name); email=$(git config user.email)
  export GIT_AUTHOR_NAME="${name:-spare-session}" GIT_COMMITTER_NAME="${name:-spare-session}"
  export GIT_AUTHOR_EMAIL="${email:-spare-session@localhost}" GIT_COMMITTER_EMAIL="${email:-spare-session@localhost}"
}

w=$(mktemp -d); h="$top/.spare-session"
trap 'rm -rf "$w" "$h"' EXIT
mkdir "$h" || die "could not make $h"
code=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
echo "$code" > "$h/code"
git config user.name > "$h/name"; git config user.email > "$h/email"
if [ -t 0 ]; then : > "$h/prompt"; else cat > "$h/prompt"; fi
[ -z "$(git ls-files --others --exclude-standard .spare-session)" ] &&
  die "this repository ignores .spare-session/, so the prompt would not travel. Remove that ignore rule."

{ bash "$EP" run --name "$job" ${key[@]+"${key[@]}"} -- bash -c "$THERE" spare-session "$@" </dev/null; echo $? > "$w/rc"; } |
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      "$MARK patch $code "*) printf '%s' "${line#"$MARK patch $code "}" > "$w/patch" ;;
      *) printf '%s\n' "$line" ;;
    esac
  done
rc=$(cat "$w/rc" 2>/dev/null || echo 70)

if [ -s "$w/patch" ]; then
  before=$(git rev-parse --short HEAD)
  if base64 --decode < "$w/patch" | gunzip -c | git am -q 2>"$w/am.err"; then
    echo "spare-session: $(git rev-list --count "$before"..HEAD) commit(s) came back onto $(git rev-parse --abbrev-ref HEAD). Files they change:" >&2
    git --no-pager diff --stat "$before"..HEAD >&2
    echo "spare-session: next: look at them (git log -p $before..) before you run or push anything: hooks, scripts and CI files among them would run with your logins." >&2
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
