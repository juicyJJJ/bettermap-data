"""Builds one road/POI SQLite database per 2-degree cell from OSM data."""
from __future__ import annotations

import glob
import json
import logging
import math
import os

import osmium

from .cells import cell_bbox, cell_id, cells_for_bbox

log = logging.getLogger(__name__)

SCHEMA_SQL = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE ways(id INTEGER PRIMARY KEY, tags TEXT NOT NULL, geom TEXT NOT NULL,   -- tags: JSON object; geom: JSON [[lat,lon],...]
                  clat REAL, clon REAL);                                              -- center
CREATE VIRTUAL TABLE ways_rtree USING rtree(id, minlat, maxlat, minlon, maxlon);
CREATE TABLE nodes(id INTEGER PRIMARY KEY, lat REAL NOT NULL, lon REAL NOT NULL, tags TEXT NOT NULL);
CREATE VIRTUAL TABLE nodes_rtree USING rtree(id, minlat, maxlat, minlon, maxlon);
CREATE TABLE relations(id INTEGER PRIMARY KEY, tags TEXT NOT NULL, members TEXT NOT NULL); -- members: JSON [{"type":"node","ref":1,"role":"device"},...]
CREATE TABLE relation_bbox(id INTEGER PRIMARY KEY, minlat REAL, maxlat REAL, minlon REAL, maxlon REAL);
CREATE VIRTUAL TABLE names USING fts5(name, kind UNINDEXED, category UNINDEXED, lat UNINDEXED, lon UNINDEXED, tokenize='unicode61 remove_diacritics 2');
"""

# Same list as RoadDataService.speedQuery in the app.
MOTOR_HIGHWAYS = frozenset({
    "motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
    "living_street", "service", "road", "motorway_link", "trunk_link", "primary_link",
    "secondary_link", "tertiary_link",
})
EXCLUDED_SERVICES = frozenset({"parking_aisle", "driveway", "drive-through"})

# Same set as RoadWay.keptTags in the app.
KEPT_TAGS = frozenset({
    "highway", "maxspeed", "maxspeed:forward", "maxspeed:backward", "oneway", "junction",
    "maxspeed:conditional", "maxspeed:forward:conditional", "maxspeed:backward:conditional",
    "hazard", "school_zone",
    "name", "ref", "name:en", "alt_name", "official_name",
    "turn:lanes", "turn:lanes:forward", "turn:lanes:backward",
})
# Rest areas and parking lots also need these to be recognizable.
PLACE_EXTRA_TAGS = frozenset({"amenity", "parking", "access", "fee", "capacity"})

NODE_HIGHWAYS = frozenset({"stop", "traffic_signals", "speed_camera"})
NODE_RAILWAYS = frozenset({"level_crossing", "crossing"})
AREA_HIGHWAYS = frozenset({"rest_area", "services"})
POI_KEYS = ("amenity", "shop", "tourism", "leisure")


def is_motor_road(tags: dict[str, str]) -> bool:
    return tags.get("highway") in MOTOR_HIGHWAYS and tags.get("service") not in EXCLUDED_SERVICES


def has_turn_lanes(tags: dict[str, str]) -> bool:
    return any(k.startswith("turn:lanes") for k in tags)


def is_place_way(tags: dict[str, str]) -> bool:
    return tags.get("highway") in AREA_HIGHWAYS or tags.get("amenity") == "parking"


def is_kept_node(tags: dict[str, str]) -> bool:
    return (
        tags.get("highway") in NODE_HIGHWAYS | AREA_HIGHWAYS
        or tags.get("railway") in NODE_RAILWAYS
        or tags.get("amenity") == "parking"
        or any(k == "enforcement" or k.startswith("enforcement:") for k in tags)
    )


def poi_category(tags: dict[str, str]) -> str | None:
    for key in POI_KEYS:
        if key in tags:
            return f"{key}={tags[key]}"
    if tags.get("railway") == "station":
        return "railway=station"
    return None


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _haversine(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000.0 * math.asin(math.sqrt(h))


def _clip_segment(a: tuple[float, float], b: tuple[float, float],
                  box: tuple[float, float, float, float]):
    """Liang-Barsky: the part of segment a-b inside box (south, west, north, east),
    or None."""
    s, w, n, e = box
    t0, t1 = 0.0, 1.0
    dlat, dlon = b[0] - a[0], b[1] - a[1]
    for p, q in ((-dlat, a[0] - s), (dlat, n - a[0]), (-dlon, a[1] - w), (dlon, e - a[1])):
        if p == 0:
            if q < 0:
                return None
        else:
            r = q / p
            if p < 0:
                if r > t1:
                    return None
                t0 = max(t0, r)
            else:
                if r < t0:
                    return None
                t1 = min(t1, r)
    return ((a[0] + dlat * t0, a[1] + dlon * t0), (a[0] + dlat * t1, a[1] + dlon * t1))


def _point_in_cell(points: list[tuple[float, float]], cell: str) -> tuple[float, tuple[float, float]] | None:
    """Length of the way inside the cell and a point on the way that lies in the
    cell (the midpoint of the inside part when possible), or None when no point
    of the way falls in the cell."""
    box = cell_bbox(cell)
    pieces = []
    for i in range(len(points) - 1):
        clipped = _clip_segment(points[i], points[i + 1], box)
        if clipped is not None:
            pieces.append((clipped, _haversine(*clipped)))
    candidates: list[tuple[float, float]] = []
    total = sum(length for _, length in pieces)
    if total > 0:
        half, walked = total / 2, 0.0
        for (a, b), length in pieces:
            if walked + length >= half:
                f = (half - walked) / length if length else 0.0
                candidates.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
                break
            walked += length
    # Fall back to clipped endpoints and vertices (the midpoint can land on a cell
    # edge, which belongs to the neighbouring cell).
    for (a, b), _ in pieces:
        candidates.append(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
    candidates += points
    for point in candidates:
        if cell_id(*point) == cell:
            return total, point
    return None


def _enforcement_members(osm_path: str) -> tuple[set[int], set[int]]:
    """Node ids and way ids that are members of type=enforcement relations.

    A relation-only pass over the file (cheap: node and way blocks are not
    decoded), so the main pass only has to remember the locations of these few
    objects instead of every kept node and way."""
    node_ids: set[int] = set()
    way_ids: set[int] = set()
    fp = osmium.FileProcessor(osm_path, osmium.osm.RELATION).with_filter(
        osmium.filter.TagFilter(("type", "enforcement")))
    for r in fp:
        for m in r.members:
            if m.type == "n":
                node_ids.add(m.ref)
            elif m.type == "w":
                way_ids.add(m.ref)
    return node_ids, way_ids


class _Builder(osmium.SimpleHandler):
    def __init__(self, out_dir: str, relation_nodes: set[int] | None = None,
                 relation_ways: set[int] | None = None) -> None:
        super().__init__()
        import sqlite3
        self._sqlite3 = sqlite3
        self.out_dir = out_dir
        self.dbs: dict[str, "sqlite3.Connection"] = {}
        # (cell, street name) -> (longest way length, midpoint lat, lon)
        self.streets: dict[tuple[str, str], tuple[float, float, float]] = {}
        # Members of enforcement relations (from a first pass); only their
        # locations are remembered, for relation bounds.
        self.relation_nodes: set[int] = relation_nodes or set()
        self.relation_ways: set[int] = relation_ways or set()
        self.node_loc: dict[int, tuple[float, float]] = {}   # kept relation-member nodes
        self.way_box: dict[int, tuple[float, float, float, float]] = {}  # kept relation-member ways
        self.bad_locations = 0      # way node refs with no valid location (skipped)
        self.ways_with_bad = 0      # ways that had at least one

    def db(self, cell: str):
        conn = self.dbs.get(cell)
        if conn is None:
            path = os.path.join(self.out_dir, f"roads-{cell}.sqlite")
            if os.path.exists(path):
                os.remove(path)
            conn = self._sqlite3.connect(path)
            conn.execute("PRAGMA journal_mode=OFF")
            conn.execute("PRAGMA synchronous=OFF")
            conn.executescript(SCHEMA_SQL)
            conn.execute("INSERT INTO meta VALUES('cell', ?)", (cell,))
            self.dbs[cell] = conn
        return conn

    def _add_place(self, name: str, category: str, lat: float, lon: float) -> None:
        self.db(cell_id(lat, lon)).execute(
            "INSERT INTO names(name, kind, category, lat, lon) VALUES(?, 'place', ?, ?, ?)",
            (name, category, lat, lon),
        )

    def node(self, n) -> None:
        if not n.tags:
            return
        tags = {t.k: t.v for t in n.tags}
        if not n.location.valid():
            return
        lat, lon = n.location.lat, n.location.lon
        if is_kept_node(tags):
            db = self.db(cell_id(lat, lon))
            db.execute("INSERT OR REPLACE INTO nodes VALUES(?, ?, ?, ?)", (n.id, lat, lon, _dumps(tags)))
            db.execute("INSERT OR REPLACE INTO nodes_rtree VALUES(?, ?, ?, ?, ?)", (n.id, lat, lat, lon, lon))
            if n.id in self.relation_nodes:
                self.node_loc[n.id] = (lat, lon)
        category = poi_category(tags)
        if category and tags.get("name"):
            self._add_place(tags["name"], category, lat, lon)

    def way(self, w) -> None:
        if not w.tags:
            return
        tags = {t.k: t.v for t in w.tags}
        road = is_motor_road(tags)
        keep = road or has_turn_lanes(tags) or is_place_way(tags)
        category = poi_category(tags)
        named_poi = bool(category and tags.get("name"))
        if not (keep or named_poi):
            return
        points: list[tuple[float, float]] = []
        bad = 0
        for ref in w.nodes:
            # A node missing from the extract has no location: skip just that node.
            try:
                if ref.location.valid():
                    points.append((ref.location.lat, ref.location.lon))
                    continue
            except osmium.InvalidLocationError:
                pass
            bad += 1
        if bad:
            self.bad_locations += bad
            self.ways_with_bad += 1
        if not points:
            return
        min_lat = min(p[0] for p in points)
        max_lat = max(p[0] for p in points)
        min_lon = min(p[1] for p in points)
        max_lon = max(p[1] for p in points)
        clat, clon = (min_lat + max_lat) / 2, (min_lon + max_lon) / 2

        if named_poi and not keep:
            self._add_place(tags["name"], category, clat, clon)
            return
        if named_poi:
            self._add_place(tags["name"], category, clat, clon)

        allowed = KEPT_TAGS | PLACE_EXTRA_TAGS if is_place_way(tags) else KEPT_TAGS
        kept = {k: v for k, v in tags.items() if k in allowed}
        geom = _dumps([[lat, lon] for lat, lon in points])
        cells = cells_for_bbox(min_lat, min_lon, max_lat, max_lon)
        for cell in cells:
            db = self.db(cell)
            db.execute("INSERT OR REPLACE INTO ways VALUES(?, ?, ?, ?, ?)", (w.id, _dumps(kept), geom, clat, clon))
            db.execute("INSERT OR REPLACE INTO ways_rtree VALUES(?, ?, ?, ?, ?)",
                       (w.id, min_lat, max_lat, min_lon, max_lon))
        if w.id in self.relation_ways:
            self.way_box[w.id] = (min_lat, max_lat, min_lon, max_lon)

        name = tags.get("name")
        if road and name:
            for cell in cells:
                inside = _point_in_cell(points, cell)
                if inside is None:
                    continue  # the bounding box overlaps the cell but the way doesn't enter it
                length, mid = inside
                key = (cell, name)
                if key not in self.streets or length > self.streets[key][0]:
                    self.streets[key] = (length, mid[0], mid[1])

    def relation(self, r) -> None:
        if not r.tags:
            return
        tags = {t.k: t.v for t in r.tags}
        if tags.get("type") != "enforcement":
            return
        members = [{"type": m.type, "ref": m.ref, "role": m.role} for m in r.members]
        lats: list[float] = []
        lons: list[float] = []
        for m in members:
            if m["type"] == "n" and m["ref"] in self.node_loc:
                lat, lon = self.node_loc[m["ref"]]
                lats += [lat, lat]
                lons += [lon, lon]
            elif m["type"] == "w" and m["ref"] in self.way_box:
                a, b, c, d = self.way_box[m["ref"]]
                lats += [a, b]
                lons += [c, d]
            m["type"] = {"n": "node", "w": "way", "r": "relation"}[m["type"]]
        if not lats:
            return
        box = (min(lats), max(lats), min(lons), max(lons))
        for cell in cells_for_bbox(box[0], box[2], box[1], box[3]):
            db = self.db(cell)
            db.execute("INSERT OR REPLACE INTO relations VALUES(?, ?, ?)", (r.id, _dumps(tags), _dumps(members)))
            db.execute("INSERT OR REPLACE INTO relation_bbox VALUES(?, ?, ?, ?, ?)", (r.id, *box))

    def finish(self) -> dict[str, str]:
        if self.bad_locations:
            log.warning("skipped %d node location(s) missing from the extract in %d way(s)",
                        self.bad_locations, self.ways_with_bad)
        for (cell, name), (_length, lat, lon) in self.streets.items():
            self.db(cell).execute(
                "INSERT INTO names(name, kind, category, lat, lon) VALUES(?, 'street', NULL, ?, ?)",
                (name, lat, lon),
            )
        result = {}
        for cell, conn in sorted(self.dbs.items()):
            conn.commit()
            conn.close()
            result[cell] = os.path.join(self.out_dir, f"roads-{cell}.sqlite")
        return result


def build(osm_path: str, out_dir: str, idx: str = "flex_mem") -> dict[str, str]:
    """Reads an .osm/.pbf file and writes roads-<cell>.sqlite for every cell with
    data. Returns cell -> path.

    idx is the libosmium node location index. The default keeps it in memory;
    for a large extract pass a disk-backed one such as
    "sparse_file_array,/path/nodes.idx" (the file is created/overwritten)."""
    os.makedirs(out_dir, exist_ok=True)
    # Files from an earlier run for cells that no longer have data must not linger.
    for stale in glob.glob(os.path.join(glob.escape(out_dir), "roads-*.sqlite")):
        os.remove(stale)
    relation_nodes, relation_ways = _enforcement_members(osm_path)
    builder = _Builder(out_dir, relation_nodes, relation_ways)
    # Untagged objects are dropped in C++ (after the location index has seen the
    # nodes), so the ~all untagged nodes never reach the Python callbacks, which
    # ignore them anyway.
    builder.apply_file(osm_path, locations=True, idx=idx, filters=[osmium.filter.EmptyTagFilter()])
    return builder.finish()
