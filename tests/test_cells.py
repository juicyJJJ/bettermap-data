from pipeline import cells


def test_cell_id_matches_swift_cases():
    assert cells.cell_id(33.9, -117.5) == "32_-118"
    assert cells.cell_id(-0.1, -0.1) == "-2_-2"
    assert cells.cell_id(34.0, -116.0) == "34_-116"


def test_cells_for_bbox():
    assert cells.cells_for_bbox(33.5, -118.5, 34.5, -117.5) == ["32_-118", "32_-120", "34_-118", "34_-120"]
    assert cells.cells_for_bbox(33.1, -117.9, 33.2, -117.8) == ["32_-118"]
    assert cells.cells_for_bbox(33.0, -117.0, 33.0, -117.0) == ["32_-118"]


def test_valhalla_tile_bbox():
    assert cells.valhalla_tile_bbox(2, 0) == (-90, -180, -89.75, -179.75)
    assert cells.valhalla_tile_bbox(0, 0) == (-90, -180, -86, -176)
    # second row, third column at level 1 (360 columns)
    assert cells.valhalla_tile_bbox(1, 362) == (-89, -178, -88, -177)


def test_valhalla_tile_path_round_trip():
    assert cells.valhalla_tile_path(2, 0) == "2/000/000/000.gph"
    assert cells.valhalla_tile_path(2, 756425) == "2/000/756/425.gph"
    assert cells.valhalla_tile_path(1, 1234) == "1/001/234.gph"
    for level, index in [(2, 756425), (1, 1234), (0, 7), (2, 0)]:
        assert cells.parse_valhalla_tile_path(cells.valhalla_tile_path(level, index)) == (level, index)


def test_tile_bbox():
    s, w, n, e = cells.tile_bbox(0, 0, 0)
    assert (w, e) == (-180.0, 180.0)
    assert round(n, 3) == 85.051 and round(s, 3) == -85.051
    s, w, n, e = cells.tile_bbox(1, 0, 1)  # south-west quadrant
    assert (round(s, 3), w, round(n, 3), e) == (-85.051, -180.0, 0.0, 0.0)


def test_tile_for_and_range_agree_with_tile_bbox():
    x, y = cells.tile_for(33.5, -117.5, 10)
    s, w, n, e = cells.tile_bbox(10, x, y)
    assert s <= 33.5 < n and w <= -117.5 < e
    x0, x1, y0, y1 = cells.tile_range(10, cells.cell_bbox("32_-118"))
    assert x0 <= x <= x1 and y0 <= y <= y1
    # every tile in the range overlaps the cell, and its neighbours don't
    box = cells.cell_bbox("32_-118")
    assert cells.bbox_intersects(cells.tile_bbox(10, x0, y0), box)
    assert cells.bbox_intersects(cells.tile_bbox(10, x1, y1), box)
    assert not cells.bbox_intersects(cells.tile_bbox(10, x0 - 1, y0), box)
    assert not cells.bbox_intersects(cells.tile_bbox(10, x1 + 1, y1), box)
    assert not cells.bbox_intersects(cells.tile_bbox(10, x0, y0 - 1), box)
    assert not cells.bbox_intersects(cells.tile_bbox(10, x1, y1 + 1), box)
