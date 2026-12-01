#!/usr/bin/env bash
# Build stages shared by build.sh (one region, one runner) and the whole-US
# workflow (each stage on its own runner). Source this file with WORK (an
# absolute work directory) set; every stage reads and writes under $WORK:
#   stage_cells <poly>       coverage.json, rings.json, cells.txt
#   stage_assets             assets/ (glyphs, sprite)
#   stage_valhalla <pbf>     out/valhalla-<cell>.tar, assets/valhalla-config.json
#   stage_maps <pbf>         maps/map-<cell>.mbtiles.gz
#   stage_roads <pbf>        roads/roads-<cell>.sqlite.gz
#   stage_assets_zip         out/assets.zip
#   data_date <pbf>          prints the extract's date (YYYY-MM-DD)
# Needs: docker, java 21+, osmium-tool, python3 with the `osmium` module, curl, jq, zip, pigz.

: "${WORK:?WORK must be set}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VALHALLA_IMAGE="ghcr.io/valhalla/valhalla:3.9.2"
VALHALLA_VERSION="3.9.2"
FONTS_URL="https://github.com/openmaptiles/fonts/releases/download/v2.0/noto-sans.zip"
SPRITE_URL="https://tiles.openfreemap.org/sprites/ofm_f384/ofm"
PLANETILER_URL="https://github.com/onthegomap/planetiler/releases/download/v0.9.3/planetiler.jar"
THREADS="$(nproc)"
OUT="$WORK/out"
export PYTHONPATH="$REPO"
mkdir -p "$OUT" "$WORK/assets"

step() { echo "::endgroup::"; echo "::group::$(date -u +%H:%M:%S) $*"; }

stage_cells() {
  step "Coverage and cells"
  # Coverage = largest outer ring of the .poly ([lon, lat] pairs); rings = every outer
  # ring; cells = 2-degree cells any outer ring touches (islands included).
  (cd "$WORK" && python3 -m pipeline.poly "$1" coverage.json cells.txt rings.json)
}

stage_assets() {
  step "Assets: glyphs, sprite"
  (
    cd "$WORK"
    rm -rf assets/glyphs fonts && mkdir -p assets/glyphs fonts
    curl -fsSL --retry 5 -o fonts/noto-sans.zip "$FONTS_URL"
    for font in "Noto Sans Regular" "Noto Sans Bold" "Noto Sans Italic"; do
      mkdir -p "assets/glyphs/$font"
      # Latin, Latin Extended A/B, Latin Extended Additional (e.g. Vietnamese) and punctuation.
      for range in 0-255 256-511 7680-7935 8192-8447; do
        unzip -q -j -o fonts/noto-sans.zip "$font/$range.pbf" -d "assets/glyphs/$font"
      done
    done
    curl -fsSL --retry 5 -o assets/sprite.json "$SPRITE_URL.json"
    curl -fsSL --retry 5 -o assets/sprite.png "$SPRITE_URL.png"
    curl -fsSL --retry 5 -o assets/sprite@2x.json "$SPRITE_URL@2x.json"
    curl -fsSL --retry 5 -o assets/sprite@2x.png "$SPRITE_URL@2x.png"
    find assets -type f | sort
  )
}

stage_valhalla() {
  local pbf="$1"
  step "Valhalla $VALHALLA_VERSION: config, admins, timezones, tiles"
  (
    cd "$WORK"
    rm -rf valhalla && mkdir -p valhalla
    vdocker() { docker run --rm --entrypoint "" -v "$WORK:/data" -w /data "$VALHALLA_IMAGE" "$@"; }
    vdocker valhalla_build_tiles --version
    vdocker bash -c "valhalla_build_config \
        --mjolnir-tile-dir /data/valhalla/tiles \
        --mjolnir-admin /data/valhalla/admins.sqlite \
        --mjolnir-timezone /data/valhalla/timezones.sqlite \
        --mjolnir-tile-extract '' --mjolnir-traffic-extract '' \
        --mjolnir-concurrency $THREADS > /data/valhalla/valhalla.json"
    vdocker bash -c "valhalla_build_timezones > /data/valhalla/timezones.sqlite" || {
      echo "::warning::valhalla_build_timezones failed; building without timezones"
      rm -f valhalla/timezones.sqlite
      jq '.mjolnir.timezone = ""' valhalla/valhalla.json > valhalla/v.json && mv valhalla/v.json valhalla/valhalla.json
    }
    vdocker valhalla_build_admins -c /data/valhalla/valhalla.json "/data/$(basename "$pbf")"
    vdocker valhalla_build_tiles -c /data/valhalla/valhalla.json "/data/$(basename "$pbf")"
    vdocker chown -R "$(id -u):$(id -g)" /data/valhalla
    du -sh valhalla/tiles
    find valhalla/tiles -name '*.gph' | wc -l
    jq '.mjolnir.tile_dir = "__TILE_DIR__"
        | .mjolnir.tile_extract = "" | .mjolnir.traffic_extract = ""
        | .mjolnir.admin = "" | .mjolnir.timezone = ""' valhalla/valhalla.json > assets/valhalla-config.json
    jq '.mjolnir | {tile_dir, tile_extract, traffic_extract, admin, timezone}' assets/valhalla-config.json
  )
  step "Package Valhalla tiles per cell"
  python3 - "$WORK" <<'PY'
import sys, os
from pipeline.package_valhalla import package
work = sys.argv[1]
cells = open(os.path.join(work, "cells.txt")).read().split()
r = package(os.path.join(work, "valhalla/tiles"), os.path.join(work, "out"), cells)
print(f"{len(r)} valhalla cells")
PY
  rm -rf "$WORK/valhalla/tiles"
  ls -l "$OUT" | tail -5
}

stage_maps() {
  local pbf="$1"
  step "Planetiler"
  (
    cd "$WORK"
    curl -fsSL --retry 5 -o planetiler.jar "$PLANETILER_URL"
    # mmap storage keeps the node map on disk, which a whole-US build needs on a 16 GB runner.
    java -Xmx"${PLANETILER_HEAP:-10g}" -jar planetiler.jar \
      --osm-path="$pbf" --output=region.mbtiles --maxzoom=14 \
      --download --download-dir=planetiler-data --tmpdir=planetiler-tmp \
      --storage="${PLANETILER_STORAGE:-ram}" --nodemap-type=sparsearray --threads="$THREADS" --force
    rm -rf planetiler-tmp planetiler-data
    ls -l region.mbtiles
  )
  step "Split map tiles per cell"
  python3 - "$WORK" <<'PY'
import sys, os
from pipeline.split_mbtiles import split
work = sys.argv[1]
cells = open(os.path.join(work, "cells.txt")).read().split()
r = split(os.path.join(work, "region.mbtiles"), os.path.join(work, "maps"), cells)
print(f"{len(r)} map cells")
PY
  rm -f "$WORK/region.mbtiles"
  pigz -6 -n -p "$THREADS" "$WORK"/maps/*.mbtiles
  ls -l "$WORK/maps" | tail -5
}

stage_roads() {
  local pbf="$1"
  step "Roads database"
  # Referenced nodes are kept (no -R): ways need their node locations.
  osmium tags-filter --overwrite -o "$WORK/roads-input.osm.pbf" "$pbf" \
    nw/highway n/railway=level_crossing,crossing nwr/railway=station \
    nwr/amenity nwr/shop nwr/tourism nwr/leisure n/enforcement r/type=enforcement
  ls -l "$WORK/roads-input.osm.pbf"
  # ROADS_INDEX: pyosmium node location index ("flex_mem" by default; a whole-US
  # build passes a disk-backed one such as "sparse_file_array,<path>").
  python3 - "$WORK" "${ROADS_INDEX:-flex_mem}" <<'PY'
import sys, os
from pipeline.roads_db import build
work, idx = sys.argv[1], sys.argv[2]
r = build(os.path.join(work, "roads-input.osm.pbf"), os.path.join(work, "roads"), idx=idx)
print(f"{len(r)} roads cells")
PY
  rm -f "$WORK/roads-input.osm.pbf" "$WORK/nodes.idx"
  pigz -6 -n -p "$THREADS" "$WORK"/roads/*.sqlite
  ls -l "$WORK/roads" | tail -5
}

stage_assets_zip() {
  step "assets.zip"
  (cd "$WORK/assets" && rm -f "$OUT/assets.zip" && zip -q -r -X "$OUT/assets.zip" .)
  unzip -l "$OUT/assets.zip"
}

data_date() {
  local d
  d="$(osmium fileinfo -g header.option.osmosis_replication_timestamp "$1" 2>/dev/null | cut -c1-10 || true)"
  [ -n "$d" ] || d="$(date -u +%Y-%m-%d)"
  echo "$d"
}
