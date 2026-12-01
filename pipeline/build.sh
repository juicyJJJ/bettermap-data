#!/usr/bin/env bash
# Builds the offline data for one Geofabrik region into $WORK/out:
#   valhalla-<cell>.tar, roads-<cell>.sqlite.gz, map-<cell>.mbtiles.gz, assets.zip, manifest.json
# The stages are in stages.sh, shared with the whole-US workflow (build-us.yml).
# Usage: pipeline/build.sh <region> [work_dir]
# Needs: docker, java 21+, osmium-tool, python3 with the `osmium` module, curl, jq, zip, pigz.
set -euo pipefail
shopt -s nullglob

REGION="${1:-california}"
WORK="$(mkdir -p "${2:-work}" && cd "${2:-work}" && pwd)"
GEOFABRIK="https://download.geofabrik.de/north-america/us"
source "$(dirname "$0")/stages.sh"
cd "$WORK"
echo "::group::start"

step "Download $REGION extract and outline"
curl -fsSL --retry 5 -o region.poly "$GEOFABRIK/$REGION.poly"
curl -fsSL --retry 5 -o region.osm.pbf "$GEOFABRIK/$REGION-latest.osm.pbf"
ls -l region.osm.pbf region.poly

stage_cells "$WORK/region.poly"
stage_assets
stage_valhalla "$WORK/region.osm.pbf"
stage_maps "$WORK/region.osm.pbf"
stage_roads "$WORK/region.osm.pbf"
stage_assets_zip

step "Manifest"
# Only cells with routing data are offered, so only their roads and map files are published.
for f in "$WORK"/roads/roads-*.sqlite.gz "$WORK"/maps/map-*.mbtiles.gz; do
  [ -e "$f" ] || continue
  cell="$(basename "$f" | sed -E 's/^(roads|map)-//; s/\.(sqlite|mbtiles)\.gz$//')"
  [ -e "$OUT/valhalla-$cell.tar" ] && mv "$f" "$OUT/"
done
python3 -m pipeline.manifest describe "" files.json "$OUT"/valhalla-*.tar "$OUT"/roads-*.sqlite.gz "$OUT"/map-*.mbtiles.gz
python3 -m pipeline.manifest assemble "$OUT" "$(data_date region.osm.pbf)" "$VALHALLA_VERSION" "$REGION" \
  coverage.json rings.json files.json
ls -l "$OUT"
du -sh "$OUT"
echo "::endgroup::"
