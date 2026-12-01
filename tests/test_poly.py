import json
import math
import time

from pipeline import poly

# Mainland square in cell 32_-118 plus an island in 32_-120 (like the Channel
# Islands off California), and a hole inside the mainland.
POLY = """california
1
   -117.8   32.2
   -116.2   32.2
   -116.2   33.8
   -117.8   33.8
   -117.8   32.2
END
2
   -119.6   33.2
   -119.4   33.2
   -119.4   33.4
   -119.6   33.2
END
!3
   -117.0   33.0
   -116.9   33.0
   -116.9   33.1
   -117.0   33.0
END
END
"""


def test_parse_rings():
    rings = poly.parse(POLY)
    assert [r.hole for r in rings] == [False, False, True]
    assert rings[0].points[0] == [-117.8, 32.2]
    assert len(rings[1].points) == 4


def test_cells_include_islands_and_coverage_is_largest_ring():
    coverage, cells = poly.coverage_and_cells(poly.parse(POLY))
    assert cells == ["32_-118", "32_-120"]
    assert coverage[0] == [-117.8, 32.2] and coverage[0] == coverage[-1]
    assert len(coverage) == 5


def test_cell_without_vertex_in_interior_found_by_edge_crossing():
    # A large triangle whose vertices all lie outside cell 34_-120 but covers part of it.
    text = "x\n1\n -121.0 33.0\n -117.0 33.0\n -121.0 37.0\n -121.0 33.0\nEND\nEND\n"
    _, cells = poly.coverage_and_cells(poly.parse(text))
    assert "34_-120" in cells


def test_unclosed_ring_is_closed():
    text = "x\n1\n -117.8 32.2\n -116.2 32.2\n -116.2 33.8\nEND\nEND\n"
    coverage, _ = poly.coverage_and_cells(poly.parse(text))
    assert coverage[0] == coverage[-1] and len(coverage) == 4


def test_main_writes_files(tmp_path):
    src = tmp_path / "region.poly"
    src.write_text(POLY)
    cov, cells_txt = tmp_path / "coverage.json", tmp_path / "cells.txt"
    poly.main([str(src), str(cov), str(cells_txt)])
    with open(cov) as f:
        assert len(json.load(f)) == 5
    assert cells_txt.read_text().split() == ["32_-118", "32_-120"]


def test_cell_wholly_inside_ring_found_by_center_test():
    # A big square: cell 34_-120 has no vertex and no edge, but lies inside.
    text = "x\n1\n -123.0 31.0\n -115.0 31.0\n -115.0 39.0\n -123.0 39.0\nEND\nEND\n"
    _, cells = poly.coverage_and_cells(poly.parse(text))
    assert "34_-120" in cells
    assert len(cells) == 25  # lat 30..38, lon -124..-116


def test_edge_on_cell_boundary_does_not_select_neighbour():
    # Exactly cell 32_-118: no edge enters its neighbours' interiors.
    text = "x\n1\n -118.0 32.0\n -116.0 32.0\n -116.0 34.0\n -118.0 34.0\nEND\nEND\n"
    _, cells = poly.coverage_and_cells(poly.parse(text))
    assert cells == ["32_-118"]


def _wiggly_ring(n, lon0, lat0, rx, ry):
    pts = []
    for i in range(n):
        a = 2 * math.pi * i / n
        k = 1 + 0.08 * math.sin(37 * a) + 0.03 * math.sin(911 * a)
        pts.append(f" {lon0 + rx * k * math.cos(a):.6f} {lat0 + ry * k * math.sin(a):.6f}")
    return "us\n1\n" + "\n".join(pts) + "\nEND\nEND\n"


def test_large_ring_is_fast():
    # ~US-sized: 50,000 vertices spanning ~60 x 25 degrees.
    text = _wiggly_ring(50_000, -98.0, 37.0, 30.0 / 1.11, 12.5 / 1.11)
    rings = poly.parse(text)
    lons = [p[0] for p in rings[0].points]
    lats = [p[1] for p in rings[0].points]
    assert max(lons) - min(lons) > 55 and max(lats) - min(lats) > 22
    start = time.perf_counter()
    _, cells = poly.coverage_and_cells(rings)
    elapsed = time.perf_counter() - start
    assert elapsed < 20, elapsed
    assert "36_-98" in cells  # center
    assert "48_-126" not in cells and "24_-72" not in cells  # bbox corners
    assert 100 < len(cells) < 31 * 14


def test_antimeridian_ring_cells_are_normalized():
    text = "aleutians\n1\n -190.0 50.5\n -170.0 50.5\n -170.0 51.5\n -190.0 51.5\nEND\nEND\n"
    coverage, cells = poly.coverage_and_cells(poly.parse(text))
    lons = sorted(int(c.split("_")[1]) for c in cells)
    assert {c.split("_")[0] for c in cells} == {"50"}
    assert lons == [-180, -178, -176, -174, -172, 170, 172, 174, 176, 178]
    assert all(-180 <= lon < 180 for lon in lons)
    assert coverage[0] == [-190.0, 50.5]  # coverage keeps raw longitudes


def test_main_writes_rings_json(tmp_path):
    src = tmp_path / "region.poly"
    src.write_text(POLY)
    cov, cells_txt, rings_json = tmp_path / "coverage.json", tmp_path / "cells.txt", tmp_path / "rings.json"
    poly.main([str(src), str(cov), str(cells_txt), str(rings_json)])
    with open(rings_json) as f:
        rings = json.load(f)
    assert len(rings) == 2  # outer rings only; the hole is left out
    assert rings[0][0] == [-117.8, 32.2] and len(rings[0]) == 5
    assert rings[1] == [[-119.6, 33.2], [-119.4, 33.2], [-119.4, 33.4], [-119.6, 33.2]]
    assert cells_txt.read_text().split() == ["32_-118", "32_-120"]
