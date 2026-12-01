#!/usr/bin/env bash
# Publishes the files in <out_dir> as the assets of release <tag>, creating the
# release if it doesn't exist. Assets left from an earlier upload that this
# build no longer produces (e.g. a cell that dropped out) are deleted after the
# upload, so the release always matches the new manifest.
# Uploads are checked against the release afterwards: files missing or with
# another size (an upload cut off, or GitHub's rate limits) are sent again,
# waiting longer each round, and the script fails if any are still missing.
# Usage: pipeline/publish_release.sh <tag> <out_dir> <notes>
# Env: PRUNE=0 keeps assets not in <out_dir> (several jobs filling one release);
#      DRAFT=true creates a missing release as a draft (the app ignores drafts);
#      RETRY_WAIT seconds between retry rounds, times the round number (default 60).
# Needs: gh (with GH_TOKEN), GITHUB_REPOSITORY=owner/repo.
set -euo pipefail

TAG="$1"
OUT="$2"
NOTES="$3"
REPO="${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"

err="$(mktemp)"
assets="$(mktemp)"
trap 'rm -f "$err" "$assets"' EXIT

# Prints the release's id, or nothing when there is no such release. A draft has
# no tag yet, so releases/tags/<tag> doesn't find it; drafts are looked up in the
# release list. Only a 404 means "no such release"; any other failure returns 1
# so the job stops instead of creating a release that may already exist.
release_id() {
  gh api "repos/$REPO/releases/tags/$TAG" --jq .id 2>"$err" && return 0
  grep -q "HTTP 404" "$err" || return 1
  gh api "repos/$REPO/releases?per_page=100" \
    --jq ".[] | select(.draft and .tag_name == \"$TAG\") | .id" 2>"$err" | head -1
}
if ! RELEASE_ID="$(release_id)"; then
  cat "$err" >&2
  echo "::error::could not look up release $TAG"
  exit 1
fi
if [ -n "$RELEASE_ID" ]; then
  echo "release $TAG exists"
else
  draft=()
  [ "${DRAFT:-}" = true ] && draft=(--draft)
  gh release create "$TAG" --title "$TAG" --notes "$NOTES" "${draft[@]}"
  RELEASE_ID="$(release_id)" && [ -n "$RELEASE_ID" ] || { cat "$err" >&2; echo "::error::release $TAG not found after creating it"; exit 1; }
fi

RETRY_WAIT="${RETRY_WAIT:-60}"
gh release upload "$TAG" "$OUT"/* --clobber || echo "::warning::upload to $TAG stopped; sending the missing files again"

list_assets() {
  gh api --paginate "repos/$REPO/releases/$RELEASE_ID/assets" --jq '.[] | "\(.id) \(.name) \(.size)"' > "$assets"
}
# Fills `missing` with the files in $OUT the release lacks or holds with another size.
find_missing() {
  list_assets
  missing=()
  local f name size
  for f in "$OUT"/*; do
    name="$(basename "$f")"
    size="$(stat -c %s "$f")"
    awk -v n="$name" -v s="$size" '$2 == n && ($3 == "" || $3 == s) { ok = 1 } END { exit !ok }' "$assets" \
      || missing+=("$f")
  done
}
for round in 1 2 3 4 5 6; do
  find_missing
  [ "${#missing[@]}" -eq 0 ] && break
  echo "round $round: ${#missing[@]} file(s) missing from $TAG; retrying in $((RETRY_WAIT * round)) s"
  sleep $((RETRY_WAIT * round))
  gh release upload "$TAG" "${missing[@]}" --clobber || echo "::warning::upload round $round stopped"
done
find_missing
if [ "${#missing[@]}" -ne 0 ]; then
  echo "::error::${#missing[@]} file(s) still missing from $TAG: ${missing[*]:0:10}"
  exit 1
fi

if [ "${PRUNE:-1}" = 0 ]; then
  echo "$(wc -l < "$assets") assets in $TAG (not pruned)"
  exit 0
fi
count=0
while read -r id name _; do
  [ -n "$id" ] || continue
  if [ -e "$OUT/$name" ]; then
    count=$((count + 1))
  else
    echo "deleting stale asset $name"
    gh api -X DELETE "repos/$REPO/releases/assets/$id"
  fi
done < "$assets"
echo "$count assets in $TAG"
