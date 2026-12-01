import json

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


def test_island_without_vertex_in_cell_interior_still_found_by_sampling():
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
