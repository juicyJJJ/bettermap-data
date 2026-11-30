"""Cell and tile geometry shared by the pipeline steps.

A cell is 2 x 2 degrees with its south-west corner on even degrees; its ID is
"<lat>_<lon>" (e.g. "32_-118" covers lat 32-34, lon -118 to -116). The Swift
`OfflineCell` uses the same rule.

All bounding boxes are (south, west, north, east). Intersection is strict
(boxes that only share an edge do not intersect), so a tile or way that ends
exactly on a cell edge belongs only to the cell it lies in.
"""
from __future__ import annotations

import math

CELL_SIZE = 2
MAX_MERCATOR_LAT = 85.0511287798066

# Valhalla tile level sizes in degrees.
VALHALLA_LEVEL_SIZES = {0: 4.0, 1: 1.0, 2: 0.25}

BBox = tuple[float, float, float, float]


def cell_id(lat: float, lon: float) -> str:
    return f"{math.floor(lat / CELL_SIZE) * CELL_SIZE}_{math.floor(lon / CELL_SIZE) * CELL_SIZE}"


def cell_bbox(cell: str) -> BBox:
    lat_s, lon_s = cell.split("_")
    lat, lon = int(lat_s), int(lon_s)
    return (lat, lon, lat + CELL_SIZE, lon + CELL_SIZE)


def cells_for_bbox(s: float, w: float, n: float, e: float) -> list[str]:
    """Every cell the box overlaps, sorted by ID (string order). A degenerate
    box (a point or a line) yields the cell that contains it."""
    lat0 = math.floor(s / CELL_SIZE)
    lon0 = math.floor(w / CELL_SIZE)
    lat1 = max(lat0, math.ceil(n / CELL_SIZE) - 1)
    lon1 = max(lon0, math.ceil(e / CELL_SIZE) - 1)
    return sorted(
        f"{a * CELL_SIZE}_{b * CELL_SIZE}"
        for a in range(lat0, lat1 + 1)
        for b in range(lon0, lon1 + 1)
    )


def bbox_intersects(a: BBox, b: BBox) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _lat_to_tile_y(lat: float, z: int) -> float:
    lat = max(-MAX_MERCATOR_LAT, min(MAX_MERCATOR_LAT, lat))
    r = math.radians(lat)
    return (1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * (1 << z)


def _lon_to_tile_x(lon: float, z: int) -> float:
    return (lon + 180.0) / 360.0 * (1 << z)


def tile_for(lat: float, lon: float, z: int) -> tuple[int, int]:
    """XYZ tile (x, y) containing a point."""
    n = 1 << z
    x = min(n - 1, max(0, math.floor(_lon_to_tile_x(lon, z))))
    y = min(n - 1, max(0, math.floor(_lat_to_tile_y(lat, z))))
    return x, y


def tile_bbox(z: int, x: int, y: int) -> BBox:
    """Bounds of an XYZ tile (y = 0 at the north)."""
    n = 1 << z

    def lat(ty: int) -> float:
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * ty / n))))

    return (lat(y + 1), x / n * 360.0 - 180.0, lat(y), (x + 1) / n * 360.0 - 180.0)


def tile_range(z: int, bbox: BBox) -> tuple[int, int, int, int]:
    """Inclusive XYZ tile ranges (x_min, x_max, y_min, y_max) of the tiles at
    zoom z that strictly overlap the box."""
    s, w, n, e = bbox
    count = 1 << z
    x_min = math.floor(_lon_to_tile_x(w, z))
    x_max = math.ceil(_lon_to_tile_x(e, z)) - 1
    y_min = math.floor(_lat_to_tile_y(n, z))
    y_max = math.ceil(_lat_to_tile_y(s, z)) - 1
    x_min = min(count - 1, max(0, x_min))
    y_min = min(count - 1, max(0, y_min))
    x_max = min(count - 1, max(x_min, x_max))
    y_max = min(count - 1, max(y_min, y_max))
    return x_min, x_max, y_min, y_max


def valhalla_tile_bbox(level: int, tile_index: int) -> BBox:
    """Bounds of a Valhalla tile: a grid from (-90, -180), row-major."""
    size = VALHALLA_LEVEL_SIZES[level]
    ncols = round(360 / size)
    row, col = divmod(tile_index, ncols)
    south = -90 + row * size
    west = -180 + col * size
    return (south, west, south + size, west + size)


def valhalla_tile_path(level: int, tile_index: int) -> str:
    """Relative path of a .gph tile, e.g. 2/000/000/000.gph."""
    size = VALHALLA_LEVEL_SIZES[level]
    max_index = round(360 / size) * round(180 / size) - 1
    digits = len(str(max_index))
    digits += (-digits) % 3
    s = str(tile_index).zfill(digits)
    groups = [s[i:i + 3] for i in range(0, len(s), 3)]
    return f"{level}/" + "/".join(groups) + ".gph"


def parse_valhalla_tile_path(rel_path: str) -> tuple[int, int]:
    """Inverse of valhalla_tile_path: (level, tile_index)."""
    parts = rel_path.replace("\\", "/").split("/")
    level = int(parts[0])
    groups = parts[1:-1] + [parts[-1].removesuffix(".gph")]
    return level, int("".join(groups))
