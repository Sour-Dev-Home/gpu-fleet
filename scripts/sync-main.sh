#!/usr/bin/env bash
# Bring main up to date after a PR merged (ship-pr.sh's last step).
#
# If another worktree has main checked out (the main folder usually does while work happens in a worktree), git
# refuses `switch main`, and that worktree is someone else's to update: fetch origin/main only and say where main is.
set -euo pipefail

here=$(git rev-parse --show-toplevel)
holder=$(git worktree list --porcelain | awk -v here="$here" '
  /^worktree / { path = substr($0, 10) }
  /^branch refs\/heads\/main$/ { if (path != here) print path }')

if [ -n "$holder" ]; then
  git fetch -q origin main
  echo "main is checked out in $holder: fetched origin/main ($(git log --oneline -1 origin/main)), left that checkout as it is"
  exit 0
fi

git switch -q main
git pull -q --ff-only
echo "main at $(git log --oneline -1)"
