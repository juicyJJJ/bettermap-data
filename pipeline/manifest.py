"""Writes manifest.json, which the app reads to find cells and verify downloads."""
from __future__ import annotations

import hashlib
import json
import os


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
