"""Reads a Geofabrik/Osmosis .poly outline: the coverage outline for the
manifest and the 2-degree cells the region touches.

The app's manifest holds one coverage ring ([lon, lat] pairs), so coverage is
the largest outer ring. Cells are chosen from every outer ring, so islands
(e.g. California's Channel Islands) get their data too. Holes are ignored for
cell selection: including a cell too many is harmless, missing one is not.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field

from .cells import cell_bbox, cells_for_bbox

SAMPLE_STEPS = 40  # grid of sample points per cell when no ring vertex falls inside it


@dataclass
class Ring:
    hole: bool
    points: list[list[float]] = field(default_factory=list)  # [lon, lat], closed


def parse(text: str) -> list[Ring]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    rings: list[Ring] = []
    ring: Ring | None = None
    for line in lines[1:]:  # first line is the polygon name
        if ring is None:
            if line == "END":
                break  # end of file
            ring = Ring(hole=line.startswith("!"))
        elif line == "END":
            if ring.points:
                if ring.points[0] != ring.points[-1]:
                    ring.points.append(list(ring.points[0]))
                rings.append(ring)
            ring = None
        else:
            lon, lat = map(float, line.split()[:2])
            ring.points.append([lon, lat])
    return rings


def _inside(lon: float, lat: float, pts: list[list[float]]) -> bool:
    c = False
    for i in range(len(pts) - 1):
        x1, y1 = pts[i]
        x2, y2 = pts[i + 1]
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            c = not c
    return c


def _ring_cells(pts: list[list[float]]) -> list[str]:
    lons = [p[0] for p in pts]
    lats = [p[1] for p in pts]
    found = []
    for cell in cells_for_bbox(min(lats), min(lons), max(lats), max(lons)):
        s, w, n, e = cell_bbox(cell)
        hit = any(s < lat < n and w < lon < e for lon, lat in pts)
        if not hit:
            hit = any(
                _inside(w + (e - w) * (i + .5) / SAMPLE_STEPS, s + (n - s) * (j + .5) / SAMPLE_STEPS, pts)
                for i in range(SAMPLE_STEPS) for j in range(SAMPLE_STEPS)
            )
        if hit:
            found.append(cell)
    return found


def coverage_and_cells(rings: list[Ring]) -> tuple[list[list[float]], list[str]]:
    outer = [r for r in rings if not r.hole]
    if not outer:
        raise ValueError("no outer ring in .poly")
    coverage = max(outer, key=lambda r: len(r.points)).points
    cells: set[str] = set()
    for ring in outer:
        cells.update(_ring_cells(ring.points))
    return coverage, sorted(cells)


def main(argv: list[str]) -> None:
    poly_path, cov_out, cells_out = argv[:3]
    with open(poly_path) as f:
        rings = parse(f.read())
    coverage, cells = coverage_and_cells(rings)
    with open(cov_out, "w") as f:
        json.dump(coverage, f)
    with open(cells_out, "w") as f:
        f.write("\n".join(cells) + "\n")
    outer = sum(1 for r in rings if not r.hole)
    print(f"coverage: {len(coverage)} points; {outer} outer ring(s); {len(cells)} cells: {' '.join(cells)}")


if __name__ == "__main__":
    main(sys.argv[1:])
