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
