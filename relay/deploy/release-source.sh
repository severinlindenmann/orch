#!/bin/sh
# Stop a release whose commit is not on develop or main. Servers offer the newest release as an update, so a tag
# pushed on an unreviewed branch commit must never become one: develop only takes reviewed, tested merges and
# main only takes the owner's. Uses the GitHub compare API (GH_TOKEN, contents: read is enough).
# The release workflows run develop's copy of this file, not the tagged commit's (ORCH-5163).
# Usage: release-source.sh <owner/repo> <commit sha>
set -eu
[ "$#" -eq 2 ] || { echo 'Usage: release-source.sh <owner/repo> <commit sha>' >&2; exit 1; }
REPO=$1; SHA=$2
printf '%s\n' "$REPO" | LC_ALL=C grep -Eq '^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$' || { echo 'Name the repository as owner/repo.' >&2; exit 1; }
printf '%s\n' "$SHA" | LC_ALL=C grep -Eq '^[0-9a-f]{40}$' || { echo 'Give the full 40-character commit.' >&2; exit 1; }
for branch in develop main; do
    # base...head: "behind" or "identical" means the commit is already part of the branch
    status=$(gh api "repos/$REPO/compare/$branch...$SHA" --jq .status 2>/dev/null) || status=''
    case "$status" in
        behind|identical) echo "Commit $SHA is on $branch."; exit 0 ;;
    esac
done
echo "Commit $SHA is not on develop or main. Merge it through a pull request first, then tag the merged commit." >&2
exit 1
