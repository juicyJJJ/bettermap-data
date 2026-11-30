import tarfile

from pipeline import cells, package_valhalla


def make_tile(root, level, index):
    path = root / cells.valhalla_tile_path(level, index)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return cells.valhalla_tile_path(level, index)


def level2_index(lat, lon):
    return int((lat + 90) / 0.25) * 1440 + int((lon + 180) / 0.25)


def test_package_picks_tiles_overlapping_cell(tmp_path):
    tiles = tmp_path / "tiles"
    inside = make_tile(tiles, 2, level2_index(33.1, -117.1))
    outside = make_tile(tiles, 2, level2_index(10.1, 10.1))
    # a level 0 tile (4 deg) over the cell, and a transit-level file that must be ignored
    big = make_tile(tiles, 0, int((33 + 90) / 4) * 90 + int((-117 + 180) / 4))
    (tiles / "3").mkdir()
    (tiles / "3" / "000.gph").write_bytes(b"")
    out = package_valhalla.package(str(tiles), str(tmp_path / "out"), ["32_-118", "-40_-40"])
    assert list(out) == ["32_-118"]
    with tarfile.open(out["32_-118"]) as tar:
        names = set(tar.getnames())
    assert names == {inside, big}
    assert outside not in names
