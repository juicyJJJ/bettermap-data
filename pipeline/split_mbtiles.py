"""Splits one MBTiles file into per-cell MBTiles files."""
from __future__ import annotations

import os
import sqlite3

from .cells import cell_bbox, tile_range

MAX_ZOOM = 14


def _copy_cell(conn: sqlite3.Connection, mbtiles_path: str, cell: str) -> int:
    conn.executescript(
        "CREATE TABLE metadata(name TEXT, value TEXT);"
        "CREATE TABLE tiles(zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB);"
        "CREATE UNIQUE INDEX tile_index ON tiles(zoom_level, tile_column, tile_row);"
    )
    conn.execute("ATTACH DATABASE ? AS src", (mbtiles_path,))
    conn.execute("INSERT INTO metadata SELECT name, value FROM src.metadata")
    bbox = cell_bbox(cell)
    for z in range(MAX_ZOOM + 1):
        x_min, x_max, y_min, y_max = tile_range(z, bbox)
        flip = (1 << z) - 1
        conn.execute(
            "INSERT INTO tiles SELECT zoom_level, tile_column, tile_row, tile_data FROM src.tiles "
            "WHERE zoom_level = ? AND tile_column BETWEEN ? AND ? AND tile_row BETWEEN ? AND ?",
            (z, x_min, x_max, flip - y_max, flip - y_min),
        )
    count = conn.execute("SELECT COUNT(*) FROM tiles").fetchone()[0]
    conn.commit()
    conn.execute("DETACH DATABASE src")
    return count


def split(mbtiles_path: str, out_dir: str, cells: list[str]) -> dict[str, str]:
    """Copies every tile (z 0-14) whose bounds overlap a cell into
    map-<id>.mbtiles, keeping the metadata table. Tiles overlapping several
    cells are copied into each. MBTiles rows use TMS y, so XYZ tile ranges are
    flipped: tile_row = 2^z - 1 - y. Cells that end up with no tiles are
    omitted from the result (no file is left behind). If copying fails, the
    partial output file is removed and the error is raised."""
    os.makedirs(out_dir, exist_ok=True)
    result: dict[str, str] = {}
    for cell in cells:
        out_path = os.path.join(out_dir, f"map-{cell}.mbtiles")
        if os.path.exists(out_path):
            os.remove(out_path)
        conn = sqlite3.connect(out_path)
        count = None
        try:
            count = _copy_cell(conn, mbtiles_path, cell)
        finally:
            conn.close()
            if count is None:
                os.remove(out_path)  # copy failed: never leave a partial file behind
        if count == 0:
            os.remove(out_path)
        else:
            result[cell] = out_path
    return result
