"""Packs Valhalla .gph tiles into one tar per cell."""
from __future__ import annotations

import os
import tarfile

from .cells import VALHALLA_LEVEL_SIZES, bbox_intersects, cell_bbox, parse_valhalla_tile_path, valhalla_tile_bbox


def package(tile_dir: str, out_dir: str, cells: list[str]) -> dict[str, str]:
    """Writes valhalla-<id>.tar for each cell, holding every .gph tile whose
    bounds overlap the cell (relative paths kept, e.g. 2/000/755/123.gph). Tiles
    on levels other than 0-2 (such as transit) are ignored. Cells with no tiles
    are omitted."""
    os.makedirs(out_dir, exist_ok=True)
    tiles: list[tuple[str, tuple[float, float, float, float]]] = []
    for root, _dirs, files in os.walk(tile_dir):
        for name in sorted(files):
            if not name.endswith(".gph"):
                continue
            rel = os.path.relpath(os.path.join(root, name), tile_dir).replace(os.sep, "/")
            try:
                level, index = parse_valhalla_tile_path(rel)
            except ValueError:
                continue
            if level not in VALHALLA_LEVEL_SIZES:
                continue
            tiles.append((rel, valhalla_tile_bbox(level, index)))
    tiles.sort()

    result: dict[str, str] = {}
    for cell in cells:
        bbox = cell_bbox(cell)
        members = [rel for rel, box in tiles if bbox_intersects(box, bbox)]
        if not members:
            continue
        path = os.path.join(out_dir, f"valhalla-{cell}.tar")
        with tarfile.open(path, "w") as tar:
            for rel in members:
                tar.add(os.path.join(tile_dir, rel), arcname=rel)
        result[cell] = path
    return result
