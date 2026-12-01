import json
import os
import sqlite3

import pytest

from pipeline import roads_db

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "tiny.osm")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("roads")
    return roads_db.build(FIXTURE, str(out))


def q(path, sql, *args):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def test_cells_written(built):
    assert sorted(built) == ["32_-118", "32_-120"]
    assert os.path.basename(built["32_-118"]) == "roads-32_-118.sqlite"


def test_roads_db_keeps_only_listed(built):
    db = built["32_-118"]
    way_ids = {r[0] for r in q(db, "SELECT id FROM ways")}
    assert 100 in way_ids          # residential with maxspeed
    assert 101 not in way_ids      # footway
    assert 103 not in way_ids      # parking aisle
    tags = json.loads(q(db, "SELECT tags FROM ways WHERE id=100")[0][0])
    assert tags == {"highway": "residential", "name": "Bellflower Boulevard", "maxspeed": "25 mph"}
    assert "surface" not in tags
    geom = json.loads(q(db, "SELECT geom FROM ways WHERE id=100")[0][0])
    assert geom[0] == [33.9, -117.9] and len(geom) == 4
    assert q(db, "SELECT id FROM ways_rtree WHERE minlat<=33.901 AND maxlat>=33.901") == [(100,)]
    node_ids = {r[0] for r in q(db, "SELECT id FROM nodes")}
    assert 9 in node_ids and 12 in node_ids       # stop, speed camera
    assert 10 not in node_ids and 1 not in node_ids  # untagged
    assert 11 not in node_ids                       # cafe is a place name, not a node row
    assert q(db, "SELECT id FROM nodes_rtree WHERE id=9") == [(9,)]


def test_way_in_every_cell_it_touches(built):
    assert q(built["32_-118"], "SELECT id FROM ways WHERE id=102") == [(102,)]
    assert q(built["32_-120"], "SELECT id FROM ways WHERE id=102") == [(102,)]


def test_enforcement_relation(built):
    db = built["32_-118"]
    rows = q(db, "SELECT tags, members FROM relations WHERE id=200")
    assert json.loads(rows[0][0])["type"] == "enforcement"
    assert json.loads(rows[0][1]) == [{"type": "node", "ref": 12, "role": "device"}]
    assert q(db, "SELECT minlat, maxlon FROM relation_bbox WHERE id=200") == [(33.94, -117.93)]


def test_names_fts(built):
    db = built["32_-118"]
    assert q(db, "SELECT name FROM names WHERE names MATCH 'bellflow*'") == [("Bellflower Boulevard",)]
    kind, lat, lon = q(db, "SELECT kind, lat, lon FROM names WHERE name='Bellflower Boulevard'")[0]
    assert kind == "street" and 33.9 < lat < 33.903 and lon == -117.9
    assert q(db, "SELECT kind, category FROM names WHERE names MATCH 'corner'") == [("place", "amenity=cafe")]
    assert q(db, "SELECT COUNT(*) FROM names WHERE name='Footpath Lane'") == [(0,)]
    # one street row per (name, cell)
    assert q(built["32_-120"], "SELECT COUNT(*) FROM names WHERE name='Borderline Road'") == [(1,)]
    assert q(built["32_-118"], "SELECT COUNT(*) FROM names WHERE name='Borderline Road'") == [(1,)]


def _way(db, way_id):
    row = q(db, "SELECT tags, clat, clon FROM ways WHERE id=?", way_id)
    return (json.loads(row[0][0]), row[0][1], row[0][2]) if row else None


def test_rest_area_and_services_ways_kept_with_center(built):
    db = built["32_-118"]
    tags, clat, clon = _way(db, 104)
    assert tags == {"highway": "rest_area", "name": "Valley View Rest Area"}   # no surface
    assert (round(clat, 4), round(clon, 4)) == (33.961, -117.959)
    tags, clat, clon = _way(db, 106)
    assert tags == {"highway": "services"}
    assert (round(clat, 4), round(clon, 4)) == (33.981, -117.979)
    assert q(db, "SELECT id FROM ways_rtree WHERE id=104") == [(104,)]


def test_parking_way_keeps_place_tags_and_center(built):
    tags, clat, clon = _way(built["32_-118"], 105)
    assert tags == {"amenity": "parking", "name": "Civic Lot", "access": "public", "fee": "no", "capacity": "40"}
    assert (round(clat, 4), round(clon, 4)) == (33.971, -117.969)
    # a named parking way is also searchable as a place
    assert q(built["32_-118"], "SELECT kind, category FROM names WHERE names MATCH 'civic'") == [("place", "amenity=parking")]


def test_turn_lanes_way_kept_with_turn_tags_only(built):
    tags, _, _ = _way(built["32_-118"], 107)
    assert tags == {"highway": "track", "turn:lanes:forward": "left|through"}


def test_node_kinds_kept(built):
    db = built["32_-118"]
    kept = {r[0] for r in q(db, "SELECT id FROM nodes")}
    # signals, level crossing, crossing, parking, rest area, enforcement tag, stop, speed camera
    assert {13, 14, 15, 16, 17, 18, 9, 12} <= kept
    assert not kept & {19, 11}
    assert json.loads(q(db, "SELECT tags FROM nodes WHERE id=14")[0][0]) == {"railway": "level_crossing"}
    parking = json.loads(q(db, "SELECT tags FROM nodes WHERE id=16")[0][0])
    assert parking["amenity"] == "parking" and parking["access"] == "customers"
    assert q(db, "SELECT lat, lon FROM nodes WHERE id=13") == [(33.95, -117.95)]


def test_enforcement_relation_with_way_member(built):
    db = built["32_-118"]
    tags, members = q(db, "SELECT tags, members FROM relations WHERE id=201")[0]
    assert json.loads(tags) == {"type": "enforcement", "enforcement": "maxspeed"}
    assert json.loads(members) == [
        {"type": "way", "ref": 100, "role": "from"},
        {"type": "node", "ref": 9, "role": "device"},
    ]
    # bbox spans way 100 (33.9-33.903, -117.9) and node 9 (33.92, -117.91)
    box = q(db, "SELECT minlat, maxlat, minlon, maxlon FROM relation_bbox WHERE id=201")[0]
    assert [round(v, 4) for v in box] == [33.9, 33.92, -117.91, -117.9]
    # way-only member relation; non-enforcement relation ignored
    assert q(db, "SELECT COUNT(*) FROM relations WHERE id=202") == [(1,)]
    assert q(db, "SELECT COUNT(*) FROM relations WHERE id=203") == [(0,)]
    # relation 202's way (102) straddles two cells, so the relation is stored in both
    assert q(built["32_-120"], "SELECT COUNT(*) FROM relations WHERE id=202") == [(1,)]


def test_named_poi_way_indexed_as_place(built):
    db = built["32_-118"]
    kind, category, lat, lon = q(db, "SELECT kind, category, lat, lon FROM names WHERE names MATCH 'sycamore'")[0]
    assert (kind, category) == ("place", "leisure=park")
    assert (round(lat, 4), round(lon, 4)) == (33.996, -117.879)
    assert q(db, "SELECT COUNT(*) FROM ways WHERE id=108") == [(0,)]   # indexed, not stored as a road


def test_street_name_point_lies_on_way_inside_its_cell(built):
    # Borderline Road runs lon -117.99 to -118.01; its overall midpoint (-118.0)
    # belongs to 32_-118, so the 32_-120 row needs a point of its own.
    for cell, path in built.items():
        for lat, lon in q(path, "SELECT lat, lon FROM names WHERE kind='street'"):
            assert roads_db.cell_id(lat, lon) == cell, (cell, lat, lon)
    ((lat, lon),) = q(built["32_-120"], "SELECT lat, lon FROM names WHERE name='Borderline Road'")
    assert lat == pytest.approx(33.95) and -118.01 <= lon < -118.0


MISSING_NODE_OSM = """<?xml version='1.0' encoding='UTF-8'?>
<osm version="0.6" generator="hand">
  <node id="1" lat="33.9000" lon="-117.9000"/>
  <node id="3" lat="33.9020" lon="-117.9000"/>
  <node id="4" lat="33.9030" lon="-117.9000"/>
  <way id="100">
    <nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/>
    <tag k="highway" v="residential"/>
  </way>
</osm>
"""


def test_invalid_node_location_skips_only_that_node_and_is_logged(tmp_path, caplog):
    osm = tmp_path / "missing.osm"
    osm.write_text(MISSING_NODE_OSM)
    with caplog.at_level("WARNING", logger="pipeline.roads_db"):
        out = roads_db.build(str(osm), str(tmp_path / "out"))
    (geom,) = q(out["32_-118"], "SELECT geom FROM ways WHERE id=100")[0]
    assert json.loads(geom) == [[33.9, -117.9], [33.902, -117.9], [33.903, -117.9]]
    assert "1 node location" in caplog.text and "1 way" in caplog.text


def test_stale_roads_files_removed(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "roads-10_10.sqlite").write_bytes(b"old run")
    (out / "other.txt").write_text("keep")
    result = roads_db.build(FIXTURE, str(out))
    assert not (out / "roads-10_10.sqlite").exists()
    assert (out / "other.txt").exists()
    assert sorted(os.listdir(out)) == sorted([os.path.basename(p) for p in result.values()] + ["other.txt"])


def _dump(paths):
    """Every row of every table, per cell."""
    out = {}
    for cell, path in paths.items():
        conn = sqlite3.connect(path)
        try:
            # skip the rtree/fts5 shadow tables (ways_rtree_node, names_data, ...)
            shadow = ("ways_rtree_", "nodes_rtree_", "names_")
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
                      if not r[0].startswith(shadow)]
            out[cell] = {t: sorted(conn.execute(f"SELECT * FROM {t}").fetchall(), key=repr) for t in tables}
        finally:
            conn.close()
    return out


def test_enforcement_members_first_pass():
    # route relation 203 is not an enforcement relation, so it contributes nothing
    assert roads_db._enforcement_members(FIXTURE) == ({9, 12}, {100, 102})


def test_disk_backed_location_index_gives_same_result(built, tmp_path):
    idx_file = tmp_path / "nodes.idx"
    out = roads_db.build(FIXTURE, str(tmp_path / "out"), idx=f"sparse_file_array,{idx_file}")
    assert idx_file.exists()
    assert _dump(out) == _dump(built)
    assert {"ways", "nodes", "relations", "relation_bbox", "names"} <= set(next(iter(_dump(out).values())))
