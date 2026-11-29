#!/usr/bin/env bash
# Keeps dedicated, read-only checkouts up to date so Sentinel indexes a known branch
# (e.g. main/develop) instead of somebody's working tree.
#
# DANGER: every directory listed is reset with `git reset --hard`. List ONLY clones
# that exist for indexing - never a repository you edit by hand.
#
# List file: one absolute path per line, '#' starts a comment.
# Default: $SENTINEL_CHECKOUTS or ~/sentinel/checkouts.list (see checkouts.list.example).
# Each checkout follows the branch it currently has checked out.
set -u
LIST="${SENTINEL_CHECKOUTS:-$HOME/sentinel/checkouts.list}"
[ -f "$LIST" ] || { echo "no list file: $LIST" >&2; exit 2; }

rc=0
while IFS= read -r line; do
  d="${line%%#*}"; d="$(echo "$d" | xargs)"
  [ -n "$d" ] || continue
  if [ ! -d "$d/.git" ]; then echo "not a git checkout: $d" >&2; rc=1; continue; fi
  br="$(git -C "$d" symbolic-ref --short -q HEAD)" || { echo "detached HEAD: $d" >&2; rc=1; continue; }
  if timeout 120 git -C "$d" fetch -q origin "$br" && git -C "$d" reset -q --hard "origin/$br"; then
    echo "$d $br $(git -C "$d" rev-parse --short HEAD)"
  else
    echo "fetch failed: $d ($br)" >&2; rc=1
  fi
done < "$LIST"
exit $rc
