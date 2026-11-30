#!/usr/bin/env bash
# Builds the offline data for one Geofabrik region into $WORK/out:
#   valhalla-<cell>.tar, roads-<cell>.sqlite.gz, map-<cell>.mbtiles.gz, assets.zip, manifest.json
# Usage: pipeline/build.sh <region> [work_dir]
# Needs: docker, java 21+, osmium-tool, python3 with the `osmium` module, curl, jq, zip, pigz.
set -euo pipefail

REGION="${1:-california}"
WORK="$(mkdir -p "${2:-work}" && cd "${2:-work}" && pwd)"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
VALHALLA_IMAGE="ghcr.io/valhalla/valhalla:3.9.2"
VALHALLA_VERSION="3.9.2"
GEOFABRIK="https://download.geofabrik.de/north-america/us"
FONTS_URL="https://github.com/openmaptiles/fonts/releases/download/v2.0/noto-sans.zip"
SPRITE_URL="https://tiles.openfreemap.org/sprites/ofm_f384/ofm"
PLANETILER_URL="https://github.com/onthegomap/planetiler/releases/download/v0.9.3/planetiler.jar"
THREADS="$(nproc)"

OUT="$WORK/out"
mkdir -p "$OUT" "$WORK/assets"
cd "$WORK"

step() { echo "::endgroup::"; echo "::group::$(date -u +%H:%M:%S) $*"; }
echo "::group::start"
export PYTHONPATH="$REPO"

step "Download $REGION extract and outline"
curl -fsSL --retry 5 -o region.poly "$GEOFABRIK/$REGION.poly"
curl -fsSL --retry 5 -o region.osm.pbf "$GEOFABRIK/$REGION-latest.osm.pbf"
ls -l region.osm.pbf region.poly

step "Coverage and cells"
# Coverage = outer ring of the .poly ([lon, lat] pairs); cells = 2-degree cells the outline touches.
python3 - region.poly coverage.json cells.txt <<'PY'
import json, sys
from pipeline.cells import cells_for_bbox, cell_bbox
poly, cov_out, cells_out = sys.argv[1:4]
lines = [l.strip() for l in open(poly) if l.strip()]
rings, ring = [], None
for line in lines[1:]:  # first line is the polygon name
    if ring is None:
        if line == "END":
            break  # end of file
        ring = {"hole": line.startswith("!"), "pts": []}
    elif line == "END":
        rings.append(ring)
        ring = None
    else:
        lon, lat = map(float, line.split()[:2])
        ring["pts"].append([lon, lat])
rings = [r for r in rings if r["pts"]]
outer = [r for r in rings if not r["hole"]]
outer.sort(key=lambda r: len(r["pts"]), reverse=True)
coverage = outer[0]["pts"]
if coverage[0] != coverage[-1]:
    coverage.append(coverage[0])

def inside(lon, lat, pts):
    c = False
    for i in range(len(pts) - 1):
        x1, y1 = pts[i]; x2, y2 = pts[i + 1]
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            c = not c
    return c

lons = [p[0] for p in coverage]; lats = [p[1] for p in coverage]
cells = []
for cell in cells_for_bbox(min(lats), min(lons), max(lats), max(lons)):
    s, w, n, e = cell_bbox(cell)
    hit = any(s < lat < n and w < lon < e for lon, lat in coverage)
    if not hit:
        steps = 40
        hit = any(inside(w + (e - w) * (i + .5) / steps, s + (n - s) * (j + .5) / steps, coverage)
                  for i in range(steps) for j in range(steps))
    if hit:
        cells.append(cell)
json.dump(coverage, open(cov_out, "w"))
open(cells_out, "w").write("\n".join(cells) + "\n")
print(f"coverage: {len(coverage)} points; {len(cells)} cells: {' '.join(cells)}")
PY

step "Assets: glyphs, sprite"
rm -rf assets && mkdir -p assets/glyphs fonts
curl -fsSL --retry 5 -o fonts/noto-sans.zip "$FONTS_URL"
for font in "Noto Sans Regular" "Noto Sans Bold" "Noto Sans Italic"; do
  mkdir -p "assets/glyphs/$font"
  for range in 0-255 256-511 8192-8447; do
    unzip -q -j -o fonts/noto-sans.zip "$font/$range.pbf" -d "assets/glyphs/$font"
  done
done
curl -fsSL --retry 5 -o assets/sprite.json "$SPRITE_URL.json"
curl -fsSL --retry 5 -o assets/sprite.png "$SPRITE_URL.png"
curl -fsSL --retry 5 -o assets/sprite@2x.json "$SPRITE_URL@2x.json"
curl -fsSL --retry 5 -o assets/sprite@2x.png "$SPRITE_URL@2x.png"
find assets -type f | sort

step "Valhalla $VALHALLA_VERSION: config, admins, timezones, tiles"
rm -rf valhalla && mkdir -p valhalla
vdocker() { docker run --rm --entrypoint "" -v "$WORK:/data" -w /data "$VALHALLA_IMAGE" "$@"; }
vdocker valhalla_build_tiles --version
vdocker bash -c "valhalla_build_config \
    --mjolnir-tile-dir /data/valhalla/tiles \
    --mjolnir-admin /data/valhalla/admins.sqlite \
    --mjolnir-timezone /data/valhalla/timezones.sqlite \
    --mjolnir-tile-extract '' --mjolnir-traffic-extract '' \
    --mjolnir-concurrency $THREADS > /data/valhalla/valhalla.json"
# The brief's names: tiles in /data/tiles, admins in /data/admins.sqlite (kept under valhalla/ here).
vdocker bash -c "valhalla_build_timezones > /data/valhalla/timezones.sqlite" || {
  echo "::warning::valhalla_build_timezones failed; building without timezones"
  rm -f valhalla/timezones.sqlite
  jq '.mjolnir.timezone = ""' valhalla/valhalla.json > valhalla/v.json && mv valhalla/v.json valhalla/valhalla.json
}
vdocker valhalla_build_admins -c /data/valhalla/valhalla.json /data/region.osm.pbf
vdocker valhalla_build_tiles -c /data/valhalla/valhalla.json /data/region.osm.pbf
vdocker chown -R "$(id -u):$(id -g)" /data/valhalla
du -sh valhalla/tiles
find valhalla/tiles -name '*.gph' | wc -l
jq '.mjolnir.tile_dir = "__TILE_DIR__"
    | .mjolnir.tile_extract = "" | .mjolnir.traffic_extract = ""
    | .mjolnir.admin = "" | .mjolnir.timezone = ""' valhalla/valhalla.json > assets/valhalla-config.json
jq '.mjolnir | {tile_dir, tile_extract, traffic_extract, admin, timezone}' assets/valhalla-config.json

step "Package Valhalla tiles per cell"
python3 - "$WORK" <<'PY'
import sys, os
from pipeline.package_valhalla import package
work = sys.argv[1]
cells = open(os.path.join(work, "cells.txt")).read().split()
r = package(os.path.join(work, "valhalla/tiles"), os.path.join(work, "out"), cells)
print(f"{len(r)} valhalla cells")
PY
rm -rf valhalla/tiles
ls -l out

step "Planetiler"
curl -fsSL --retry 5 -o planetiler.jar "$PLANETILER_URL"
java -Xmx10g -jar planetiler.jar \
  --osm-path=region.osm.pbf --output=region.mbtiles --maxzoom=14 \
  --download --download-dir=planetiler-data --tmpdir=planetiler-tmp \
  --threads="$THREADS" --force
rm -rf planetiler-tmp planetiler-data
ls -l region.mbtiles

step "Split map tiles per cell"
python3 - "$WORK" <<'PY'
import sys, os
from pipeline.split_mbtiles import split
work = sys.argv[1]
cells = open(os.path.join(work, "cells.txt")).read().split()
r = split(os.path.join(work, "region.mbtiles"), os.path.join(work, "maps"), cells)
print(f"{len(r)} map cells")
PY
rm -f region.mbtiles

step "Roads database"
# Referenced nodes are kept (no -R): ways need their node locations.
osmium tags-filter --overwrite -o roads-input.osm.pbf region.osm.pbf \
  nw/highway n/railway=level_crossing,crossing nwr/railway=station \
  nwr/amenity nwr/shop nwr/tourism nwr/leisure n/enforcement r/type=enforcement
ls -l roads-input.osm.pbf
python3 - "$WORK" <<'PY'
import sys, os
from pipeline.roads_db import build
work = sys.argv[1]
r = build(os.path.join(work, "roads-input.osm.pbf"), os.path.join(work, "roads"))
print(f"{len(r)} roads cells: {' '.join(sorted(r))}")
PY

step "Compress roads and map files"
pigz -6 -n -p "$THREADS" roads/*.sqlite maps/*.mbtiles
ls -l roads maps

step "assets.zip"
(cd assets && rm -f "$OUT/assets.zip" && zip -q -r -X "$OUT/assets.zip" .)
unzip -l "$OUT/assets.zip"

step "Manifest"
DATA_DATE="$(osmium fileinfo -g header.option.osmosis_replication_timestamp region.osm.pbf 2>/dev/null | cut -c1-10 || true)"
[ -n "$DATA_DATE" ] || DATA_DATE="$(date -u +%Y-%m-%d)"
python3 - "$WORK" "$DATA_DATE" "$VALHALLA_VERSION" "$REGION" <<'PY'
import json, os, shutil, sys
from pipeline import manifest
work, data_date, version, region = sys.argv[1:5]
out = os.path.join(work, "out")
cells = open(os.path.join(work, "cells.txt")).read().split()
cell_files = {}
for cell in cells:
    v = os.path.join(out, f"valhalla-{cell}.tar")
    if not os.path.exists(v):
        continue  # no routing data: the cell is not offered
    files = {"valhalla": v}
    for kind, src_dir, name in (("roads", "roads", f"roads-{cell}.sqlite.gz"),
                                ("map", "maps", f"map-{cell}.mbtiles.gz")):
        src = os.path.join(work, src_dir, name)
        if os.path.exists(src):
            dst = os.path.join(out, name)
            shutil.move(src, dst)
            files[kind] = dst
    cell_files[cell] = files
coverage = json.load(open(os.path.join(work, "coverage.json")))
path = manifest.write(out, data_date, version, region, coverage, cell_files)
m = json.load(open(path))
print(f"manifest: {len(m['cells'])} cells, dataDate {m['dataDate']}, valhallaVersion {m['valhallaVersion']}")
for c in m["cells"]:
    print(c["id"], " ".join(f"{f['kind']}={f['size']}" for f in c["files"]))
PY
ls -l "$OUT"
du -sh "$OUT"
echo "::endgroup::"
