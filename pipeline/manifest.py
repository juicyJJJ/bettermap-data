"""Writes manifest.json, which the app reads to find cells and verify downloads."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys

# Data file names as the pipeline writes them: <kind>-<cell><suffix>.
_FILE_NAME = re.compile(r"^(valhalla|roads|map)-(-?\d+_-?\d+)(\.tar|\.sqlite\.gz|\.mbtiles\.gz)$")


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write(out_dir: str, data_date: str, valhalla_version: str, region: str,
          coverage: list[list[float]], cell_files: dict[str, dict[str, str]]) -> str:
    """cell_files maps cell id -> {kind: file path}, kind being "valhalla",
    "roads" or "map" (the files as uploaded, so sizes and hashes match the
    downloads). Coverage is the region outline as [lon, lat] pairs. Returns the
    path of manifest.json."""
    cells = []
    for cell in sorted(cell_files):
        files = [
            {
                "kind": kind,
                "name": os.path.basename(path),
                "size": os.path.getsize(path),
                "sha256": sha256_file(path),
            }
            for kind, path in sorted(cell_files[cell].items())
        ]
        cells.append({"id": cell, "files": files})
    manifest = {
        "dataDate": data_date,
        "valhallaVersion": valhalla_version,
        "region": region,
        "coverage": coverage,
        "cells": cells,
    }
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "manifest.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    return path


def describe(paths: list[str], release: str | None) -> list[dict]:
    """Size and hash of data files built on one runner, for assembling the
    manifest on another. `release` is the tag of the release the files are
    uploaded to (None: the manifest's own release). Raises ValueError for a
    name that isn't <kind>-<cell>.<ext>."""
    entries = []
    for path in paths:
        name = os.path.basename(path)
        m = _FILE_NAME.match(name)
        if not m:
            raise ValueError(f"not a data file name: {name}")
        entry = {"cell": m.group(2), "kind": m.group(1), "name": name,
                 "size": os.path.getsize(path), "sha256": sha256_file(path)}
        if release:
            entry["release"] = release
        entries.append(entry)
    return entries


def assemble(out_dir: str, data_date: str, valhalla_version: str, region: str,
             coverage: list[list[float]], entries: list[dict],
             coverage_rings: list[list[list[float]]] | None = None) -> str:
    """Writes manifest.json from describe() entries. Only cells with routing
    data are offered. `coverage_rings` (every outer ring) goes alongside
    `coverage` (the largest ring, for app versions that read only that).
    Returns the path of manifest.json."""
    by_cell: dict[str, list[dict]] = {}
    for e in entries:
        f = {k: v for k, v in e.items() if k != "cell"}
        by_cell.setdefault(e["cell"], []).append(f)
    cells = [
        {"id": cell, "files": sorted(files, key=lambda f: f["kind"])}
        for cell, files in sorted(by_cell.items())
        if any(f["kind"] == "valhalla" for f in files)
    ]
    manifest = {
        "dataDate": data_date,
        "valhallaVersion": valhalla_version,
        "region": region,
        "coverage": coverage,
    }
    if coverage_rings is not None:
        manifest["coverageRings"] = coverage_rings
    manifest["cells"] = cells
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "manifest.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    return path


def main(argv: list[str]) -> None:
    """describe <release or ""> <out.json> <files...>
    assemble <out_dir> <data_date> <valhalla_version> <region> <coverage.json> <rings.json> <fragment.json...>"""
    cmd, args = argv[0], argv[1:]
    if cmd == "describe":
        release, out, paths = args[0], args[1], args[2:]
        entries = describe(paths, release or None)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(entries, f)
        print(f"described {len(entries)} files for release {release or '(manifest)'}")
    elif cmd == "assemble":
        out_dir, data_date, version, region, cov_path, rings_path = args[:6]
        entries = []
        for frag in args[6:]:
            with open(frag) as f:
                entries += json.load(f)
        with open(cov_path) as f:
            coverage = json.load(f)
        with open(rings_path) as f:
            rings = json.load(f)
        path = assemble(out_dir, data_date, version, region, coverage, entries, rings)
        with open(path) as f:
            m = json.load(f)
        kinds: dict[str, int] = {}
        for c in m["cells"]:
            for fl in c["files"]:
                kinds[fl["kind"]] = kinds.get(fl["kind"], 0) + 1
        print(f"manifest: {len(m['cells'])} cells, files per kind {kinds}, dataDate {data_date}")
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main(sys.argv[1:])
