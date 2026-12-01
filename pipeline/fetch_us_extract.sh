#!/usr/bin/env bash
# Writes a whole-US OSM extract to <out.osm.pbf>. Geofabrik serves GitHub runners
# at about 0.6 MB/s (about 5 hours for the US file), so this downloads the planet
# from the OSUOSL mirror (about 150 MB/s) and cuts the US out with osmium, using
# Geofabrik's small US border polygon. Needs about 100 GB free while it runs.
# Usage: pipeline/fetch_us_extract.sh <out.osm.pbf> [planet_url]
set -euo pipefail
OUT="$1"
PLANET_URL="${2:-https://ftp.osuosl.org/pub/openstreetmap/pbf/planet-latest.osm.pbf}"
dir="$(dirname "$OUT")"
command -v osmium >/dev/null || { sudo apt-get update -qq && sudo apt-get install -y -qq osmium-tool; }

start=$(date +%s)
curl -fsSL --retry 5 --connect-timeout 30 -o "$dir/us.poly" \
  https://download.geofabrik.de/north-america/us.poly
curl -fL --retry 5 --connect-timeout 30 --speed-limit 1000000 --speed-time 60 -sS \
  -o "$dir/planet.osm.pbf" "$PLANET_URL"
ls -l "$dir/planet.osm.pbf"; echo "planet_download_seconds=$(( $(date +%s) - start ))"

start=$(date +%s)
# "simple" is one pass over the planet; ways crossing the border are cut there,
# which routing tolerates (the border is mostly coast or a country edge).
osmium extract --strategy simple -p "$dir/us.poly" --overwrite -o "$OUT" "$dir/planet.osm.pbf"
rm -f "$dir/planet.osm.pbf"
ls -l "$OUT"; echo "extract_seconds=$(( $(date +%s) - start ))"
df -h "$dir"
