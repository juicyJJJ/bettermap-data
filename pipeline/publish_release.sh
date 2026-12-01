#!/usr/bin/env bash
# Publishes the files in <out_dir> as the assets of release <tag>, creating the
# release if it doesn't exist. Assets left from an earlier upload that this
# build no longer produces (e.g. a cell that dropped out) are deleted after the
# upload, so the release always matches the new manifest.
# Usage: pipeline/publish_release.sh <tag> <out_dir> <notes>
# Needs: gh (with GH_TOKEN), GITHUB_REPOSITORY=owner/repo.
set -euo pipefail

TAG="$1"
OUT="$2"
NOTES="$3"
REPO="${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"

err="$(mktemp)"
assets="$(mktemp)"
trap 'rm -f "$err" "$assets"' EXIT

# Only a 404 means "no such release"; any other failure stops the job instead of
# trying to create a release that may already exist.
if gh api "repos/$REPO/releases/tags/$TAG" --jq .id >/dev/null 2>"$err"; then
  echo "release $TAG exists"
elif grep -q "HTTP 404" "$err"; then
  gh release create "$TAG" --title "$TAG" --notes "$NOTES"
else
  cat "$err" >&2
  echo "::error::could not look up release $TAG"
  exit 1
fi

gh release upload "$TAG" "$OUT"/* --clobber

RELEASE_ID="$(gh api "repos/$REPO/releases/tags/$TAG" --jq .id)"
gh api --paginate "repos/$REPO/releases/$RELEASE_ID/assets" --jq '.[] | "\(.id) \(.name)"' > "$assets"
count=0
while read -r id name; do
  [ -n "$id" ] || continue
  if [ -e "$OUT/$name" ]; then
    count=$((count + 1))
  else
    echo "deleting stale asset $name"
    gh api -X DELETE "repos/$REPO/releases/assets/$id"
  fi
done < "$assets"
echo "$count assets in $TAG"
