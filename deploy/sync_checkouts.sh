#!/usr/bin/env bash
# Keeps dedicated, read-only checkouts up to date so Sentinel indexes a known branch
# (e.g. main/develop) instead of somebody's working tree.
#
# DANGER: every directory used here is reset with `git reset --hard`. Sync ONLY clones
# that exist for indexing - never a repository you edit by hand. Paths under ~/repos,
# ~/worktrees or */.claude/worktrees are refused for exactly that reason.
#
# Where the paths come from (union of both, de-duplicated):
#   1. $SENTINEL_CHECKOUTS or ~/sentinel/checkouts.list - explicit list, optional
#   2. $SENTINEL_PROJECTS or ~/sentinel/projects.json -> "watch_paths" - what Sentinel
#      actually indexes, and the only place a new project has to be registered
# Reason for (2): a project added to `watch_paths` but forgotten in the list stays frozen
# at the commit the checkout was created from, with no error anywhere. Measured 2026-12-12:
# `~/indeks/szambonauci/main` was 50 commits behind `origin/main` while the timer reported
# success for the three projects it knew about, so `qdrant-find` served a stale index and
# `sztab qdrant status` showed "ostatni zapis 6 h temu" without saying why.
#
# Each checkout follows the branch it currently has checked out.
set -u
LIST="${SENTINEL_CHECKOUTS:-$HOME/sentinel/checkouts.list}"
PROJECTS="${SENTINEL_PROJECTS:-$HOME/sentinel/projects.json}"

paths_from_list() {
  [ -f "$LIST" ] || return 0
  while IFS= read -r line; do
    line="${line%%#*}"
    line="$(printf '%s' "$line" | xargs)"
    [ -n "$line" ] || continue
    printf '%s\n' "$line"
  done < "$LIST"
}

paths_from_projects() {
  [ -f "$PROJECTS" ] || return 0
  command -v python3 >/dev/null 2>&1 || { echo "python3 missing, cannot read $PROJECTS" >&2; return 0; }
  python3 - "$PROJECTS" <<'PY'
import json, sys
try:
    with open(sys.argv[1]) as handle:
        data = json.load(handle)
except (OSError, ValueError) as err:
    print(f"unreadable {sys.argv[1]}: {err}", file=sys.stderr)
    sys.exit(0)
for path in data.get("watch_paths") or []:
    if path:
        print(path)
PY
}

from_projects="$(paths_from_projects)"
from_list="$(paths_from_list)"
paths="$(printf '%s\n%s\n' "$from_projects" "$from_list" | awk 'NF && !seen[$0]++')"

if [ -z "$paths" ]; then
  echo "no paths to sync: neither $PROJECTS (watch_paths) nor $LIST has any" >&2
  exit 2
fi

# Warn when the hand-maintained list holds paths that Sentinel does not watch, so the two
# sources cannot quietly drift apart in either direction.
if [ -n "$from_projects" ] && [ -n "$from_list" ]; then
  list_only="$(comm -23 <(printf '%s\n' "$from_list" | sort -u) <(printf '%s\n' "$from_projects" | sort -u))"
  if [ -n "$list_only" ]; then
    echo "warning: in $LIST but not in watch_paths of $PROJECTS (indexing needs projects.json):" >&2
    while IFS= read -r extra; do echo "  $extra" >&2; done <<< "$list_only"
  fi
fi

is_listed() { printf '%s\n' "$from_list" | grep -qxF "$1"; }

rc=0
while IFS= read -r d; do
  [ -n "$d" ] || continue
  case "$d" in
    "$HOME/repos/"*|"$HOME/worktrees/"*|*/.claude/worktrees/*)
      echo "refused (working repository, not an indexing clone): $d" >&2
      rc=1
      continue
      ;;
  esac
  if [ ! -d "$d/.git" ]; then
    # Sentinel can index a plain directory, so this is only fatal when the path was listed
    # on purpose as a checkout to keep up to date.
    if is_listed "$d"; then echo "not a git checkout: $d" >&2; rc=1; else echo "skipped (no git checkout): $d"; fi
    continue
  fi
  br="$(git -C "$d" symbolic-ref --short -q HEAD)" || { echo "detached HEAD: $d" >&2; rc=1; continue; }
  if timeout 120 git -C "$d" fetch -q origin "$br" && git -C "$d" reset -q --hard "origin/$br"; then
    echo "$d $br $(git -C "$d" rev-parse --short HEAD)"
  else
    echo "fetch failed: $d ($br)" >&2; rc=1
  fi
done <<< "$paths"
exit $rc
