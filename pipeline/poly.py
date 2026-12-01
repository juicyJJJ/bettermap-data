"""Reads a Geofabrik/Osmosis .poly outline: the coverage outline for the
manifest, the 2-degree cells the region touches and (optionally) every outer
ring.

Usage: python -m pipeline.poly <poly> <coverage.json> <cells.txt> [<rings.json>]

The app's manifest holds one coverage ring ([lon, lat] pairs), so coverage is
the largest outer ring. Cells are chosen from every outer ring, so islands
(e.g. California's Channel Islands) get their data too. Holes are ignored for
cell selection: including a cell too many is harmless, missing one is not.
The optional rings.json is a JSON list of every outer ring, each a list of
[lon, lat] pairs exactly as parsed (raw longitudes, closed).

A cell is selected when a ring edge passes through its interior, or else when
its center is inside the ring (then the whole cell is, as no edge touches it).
This is exact and fast enough for a whole-country outline.

Rings crossing the antimeridian (Alaska's Aleutians) may use longitudes below
-180 or above 180. Cells are computed in the ring's own continuous coordinates
and each cell's longitude is then normalized into [-180, 180), so cell -188
becomes 172.
"""
from __future__ import annotations

import json
import math
import sys
from bisect import bisect_right
from dataclasses import dataclass, field

from .cells import CELL_SIZE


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


def _segment_in_open_box(x1: float, y1: float, x2: float, y2: float,
                         w: float, s: float, e: float, n: float) -> bool:
    """Whether the segment has a point strictly inside the box (Liang-Barsky
    clip to the closed box, then test the clipped chord's midpoint: the chord
    is convex, so it meets the open box iff its midpoint does)."""
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1 - w), (dx, e - x1), (-dy, y1 - s), (dy, n - y1)):
        if p == 0:
            if q < 0:
                return False
        else:
            r = q / p
            if p < 0:
                if r > t0:
                    t0 = r
            elif r < t1:
                t1 = r
        if t0 > t1:
            return False
    t = (t0 + t1) / 2
    x, y = x1 + t * dx, y1 + t * dy
    return w < x < e and s < y < n


def _index_range(lo: float, hi: float) -> range:
    """Grid indices of the cells a [lo, hi] span overlaps (at least one)."""
    a = math.floor(lo / CELL_SIZE)
    b = max(a, math.ceil(hi / CELL_SIZE) - 1)
    return range(a, b + 1)


def _normalize_lon(lon: int) -> int:
    return (lon + 180) % 360 - 180


def _ring_cells(pts: list[list[float]]) -> list[str]:
    """Cells (row, col grid indices in the ring's own coordinates) the ring
    touches, returned as ids with longitudes normalized into [-180, 180)."""
    selected: set[tuple[int, int]] = set()

    # 1. Cells an edge passes through: test each edge against the cells its
    #    own bbox overlaps.
    for i in range(len(pts) - 1):
        x1, y1 = pts[i]
        x2, y2 = pts[i + 1]
        rows = _index_range(min(y1, y2), max(y1, y2))
        cols = _index_range(min(x1, x2), max(x1, x2))
        for r in rows:
            s, n = r * CELL_SIZE, (r + 1) * CELL_SIZE
            for c in cols:
                if (r, c) in selected:
                    continue
                w, e = c * CELL_SIZE, (c + 1) * CELL_SIZE
                if _segment_in_open_box(x1, y1, x2, y2, w, s, e, n):
                    selected.add((r, c))

    # 2. Every other cell in the ring's bbox lies wholly inside or outside the
    #    ring: test its center. Crossings of the ring with each row's center
    #    line are computed once per row (same rule as a ray-casting test).
    lons = [p[0] for p in pts]
    lats = [p[1] for p in pts]
    cols = _index_range(min(lons), max(lons))
    for r in _index_range(min(lats), max(lats)):
        lat = (r + 0.5) * CELL_SIZE
        xs = []
        for i in range(len(pts) - 1):
            x1, y1 = pts[i]
            x2, y2 = pts[i + 1]
            if (y1 > lat) != (y2 > lat):
                xs.append((x2 - x1) * (lat - y1) / (y2 - y1) + x1)
        if not xs:
            continue
        xs.sort()
        for c in cols:
            if (r, c) in selected:
                continue
            lon = (c + 0.5) * CELL_SIZE
            if (len(xs) - bisect_right(xs, lon)) % 2:  # crossings east of the center
                selected.add((r, c))

    return sorted({f"{r * CELL_SIZE}_{_normalize_lon(c * CELL_SIZE)}" for r, c in selected})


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
    if len(argv) not in (3, 4):
        raise SystemExit("usage: python -m pipeline.poly <poly> <coverage.json> <cells.txt> [<rings.json>]")
    poly_path, cov_out, cells_out = argv[:3]
    rings_out = argv[3] if len(argv) == 4 else None
    with open(poly_path) as f:
        rings = parse(f.read())
    coverage, cells = coverage_and_cells(rings)
    with open(cov_out, "w") as f:
        json.dump(coverage, f)
    with open(cells_out, "w") as f:
        f.write("\n".join(cells) + "\n")
    outer = [r.points for r in rings if not r.hole]
    if rings_out:
        with open(rings_out, "w") as f:
            json.dump(outer, f)
    print(f"coverage: {len(coverage)} points; {len(outer)} outer ring(s); {len(cells)} cells: {' '.join(cells)}")


if __name__ == "__main__":
    main(sys.argv[1:])
