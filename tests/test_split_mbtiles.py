import sqlite3

import pytest

from pipeline import cells, split_mbtiles

CELL_A = "32_-118"   # lat 32-34, lon -118 to -116
CELL_B = "10_10"   # lat 10-12, lon 10-12


def tms_row(z, y):
    return (1 << z) - 1 - y


@pytest.fixture()
def source(tmp_path):
    path = tmp_path / "region.mbtiles"
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE metadata(name TEXT, value TEXT);"
        "CREATE TABLE tiles(zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB);"
        "CREATE UNIQUE INDEX tile_index ON tiles(zoom_level, tile_column, tile_row);"
    )
    conn.executemany("INSERT INTO metadata VALUES(?, ?)", [("name", "test"), ("format", "pbf"), ("maxzoom", "14")])
    conn.execute("INSERT INTO tiles VALUES(0, 0, 0, ?)", (b"z0",))
    x, y = cells.tile_for(33.0, -117.0, 10)
    conn.execute("INSERT INTO tiles VALUES(10, ?, ?, ?)", (x, tms_row(10, y), b"in-a"))
    x, y = cells.tile_for(10.0, 10.0, 10)
    conn.execute("INSERT INTO tiles VALUES(10, ?, ?, ?)", (x, tms_row(10, y), b"elsewhere"))
    # the same XYZ tile row, un-flipped, would be a different location: must not be picked up
    x, y = cells.tile_for(33.0, -117.0, 10)
    conn.execute("INSERT INTO tiles VALUES(10, ?, ?, ?)", (x, y, b"wrong-row"))
    conn.commit()
    conn.close()
    return str(path)


def tiles_of(path):
    conn = sqlite3.connect(path)
    try:
        return {(z, c, r): d for z, c, r, d in conn.execute("SELECT * FROM tiles")}
    finally:
        conn.close()


def test_split_mbtiles_low_zoom_in_every_cell(source, tmp_path):
    out = split_mbtiles.split(source, str(tmp_path / "out"), [CELL_A, CELL_B])
    assert sorted(out) == sorted([CELL_A, CELL_B])
    assert tiles_of(out[CELL_A])[(0, 0, 0)] == b"z0"
    assert tiles_of(out[CELL_B])[(0, 0, 0)] == b"z0"


def test_split_mbtiles_selects_by_location_with_tms_rows(source, tmp_path):
    out = split_mbtiles.split(source, str(tmp_path / "out"), [CELL_A, CELL_B])
    x, y = cells.tile_for(33.0, -117.0, 10)
    a = tiles_of(out[CELL_A])
    assert a[(10, x, tms_row(10, y))] == b"in-a"
    assert b"elsewhere" not in a.values() and b"wrong-row" not in a.values()
    assert b"in-a" not in tiles_of(out[CELL_B]).values()
    assert b"elsewhere" in tiles_of(out[CELL_B]).values()


def test_split_mbtiles_keeps_metadata_and_omits_empty_cells(source, tmp_path):
    out = split_mbtiles.split(source, str(tmp_path / "out"), [CELL_A])
    conn = sqlite3.connect(out[CELL_A])
    assert dict(conn.execute("SELECT name, value FROM metadata")) == {"name": "test", "format": "pbf", "maxzoom": "14"}
    conn.close()
    # drop the world tile: a cell with no tiles is omitted and leaves no file
    src = sqlite3.connect(source)
    src.execute("DELETE FROM tiles WHERE zoom_level = 0")
    src.commit()
    src.close()
    out = split_mbtiles.split(source, str(tmp_path / "out2"), [CELL_A, "-60_-100"])
    assert list(out) == [CELL_A]
    assert not (tmp_path / "out2" / "map--60_-100.mbtiles").exists()


def test_split_mbtiles_removes_partial_file_on_error(tmp_path):
    bad = tmp_path / "bad.mbtiles"
    conn = sqlite3.connect(bad)
    conn.execute("CREATE TABLE metadata(name TEXT, value TEXT)")  # no tiles table
    conn.commit()
    conn.close()
    out_dir = tmp_path / "out"
    with pytest.raises(sqlite3.OperationalError):
        split_mbtiles.split(str(bad), str(out_dir), [CELL_A])
    assert list(out_dir.iterdir()) == []
