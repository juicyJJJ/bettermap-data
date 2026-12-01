import hashlib
import json

from pipeline import manifest


def test_manifest_sha256(tmp_path):
    roads = tmp_path / "roads-32_-118.sqlite.gz"
    roads.write_bytes(b"roads data")
    tar = tmp_path / "valhalla-32_-118.tar"
    tar.write_bytes(b"x" * 5000)
    path = manifest.write(
        str(tmp_path), "2026-11-03", "3.9.2", "california",
        [[-124.0, 32.0], [-114.0, 32.0], [-114.0, 42.0], [-124.0, 42.0]],
        {"32_-118": {"roads": str(roads), "valhalla": str(tar)}},
    )
    with open(path) as f:
        data = json.load(f)
    assert path.endswith("manifest.json")
    assert data["dataDate"] == "2026-11-03" and data["valhallaVersion"] == "3.9.2" and data["region"] == "california"
    assert data["coverage"][0] == [-124.0, 32.0]
    (cell,) = data["cells"]
    assert cell["id"] == "32_-118"
    files = {f["kind"]: f for f in cell["files"]}
    assert files["roads"] == {
        "kind": "roads", "name": "roads-32_-118.sqlite.gz", "size": 10,
        "sha256": hashlib.sha256(b"roads data").hexdigest(),
    }
    assert files["valhalla"]["size"] == 5000
    assert files["valhalla"]["sha256"] == hashlib.sha256(b"x" * 5000).hexdigest()


def _files(tmp_path, names):
    paths = []
    for i, name in enumerate(names):
        p = tmp_path / name
        p.write_bytes(b"d" * (i + 1))
        paths.append(str(p))
    return paths


def test_describe_parses_cell_and_kind_and_records_release(tmp_path):
    paths = _files(tmp_path, ["valhalla-32_-118.tar", "roads-50_172.sqlite.gz", "map--2_-80.mbtiles.gz"])
    entries = manifest.describe(paths, "offline-files-us-2026-11-23-routing")
    assert [(e["cell"], e["kind"]) for e in entries] == [
        ("32_-118", "valhalla"), ("50_172", "roads"), ("-2_-80", "map")]
    assert entries[0] == {
        "cell": "32_-118", "kind": "valhalla", "name": "valhalla-32_-118.tar", "size": 1,
        "sha256": hashlib.sha256(b"d").hexdigest(), "release": "offline-files-us-2026-11-23-routing"}
    assert "release" not in manifest.describe(paths[:1], None)[0]


def test_describe_rejects_unknown_file_names(tmp_path):
    import pytest
    (bad,) = _files(tmp_path, ["notes.txt"])
    with pytest.raises(ValueError):
        manifest.describe([bad], None)


def test_assemble_groups_by_cell_and_drops_cells_without_routing(tmp_path):
    routing = manifest.describe(_files(tmp_path, ["valhalla-32_-118.tar"]), "r-routing")
    maps = manifest.describe(_files(tmp_path, ["map-32_-118.mbtiles.gz", "map-34_-118.mbtiles.gz",
                                               "roads-32_-118.sqlite.gz"]), "r-maps")
    rings = [[[-124.0, 32.0], [-114.0, 32.0], [-114.0, 42.0], [-124.0, 32.0]],
             [[-190.0, 51.0], [-170.0, 51.0], [-170.0, 55.0], [-190.0, 51.0]]]
    path = manifest.assemble(str(tmp_path / "out"), "2026-11-23", "3.9.2", "us", rings[0],
                             routing + maps, coverage_rings=rings)
    data = json.load(open(path))
    assert data["region"] == "us" and data["coverage"] == rings[0] and data["coverageRings"] == rings
    (cell,) = data["cells"]  # 34_-118 has no routing data, so it is not offered
    assert cell["id"] == "32_-118"
    assert [(f["kind"], f["release"]) for f in cell["files"]] == [
        ("map", "r-maps"), ("roads", "r-maps"), ("valhalla", "r-routing")]
    assert all("cell" not in f for f in cell["files"])


def test_write_keeps_the_old_format(tmp_path):
    tar = tmp_path / "valhalla-32_-118.tar"
    tar.write_bytes(b"x")
    data = json.load(open(manifest.write(str(tmp_path), "d", "v", "r", [[0.0, 0.0]],
                                         {"32_-118": {"valhalla": str(tar)}})))
    assert "coverageRings" not in data and "release" not in data["cells"][0]["files"][0]


def test_cli_describe_then_assemble(tmp_path):
    import subprocess, sys, os
    root = os.path.join(os.path.dirname(__file__), "..")
    paths = _files(tmp_path, ["valhalla-32_-118.tar", "map-32_-118.mbtiles.gz"])
    (tmp_path / "coverage.json").write_text("[[0, 0], [1, 0], [1, 1], [0, 0]]")
    (tmp_path / "rings.json").write_text("[[[0, 0], [1, 0], [1, 1], [0, 0]]]")
    run = lambda *a: subprocess.run([sys.executable, "-m", "pipeline.manifest", *a], cwd=root,
                                    capture_output=True, text=True, check=True)
    run("describe", "rel-a", str(tmp_path / "a.json"), paths[0])
    run("describe", "", str(tmp_path / "b.json"), paths[1])
    r = run("assemble", str(tmp_path / "out"), "2026-11-23", "3.9.2", "us", str(tmp_path / "coverage.json"),
            str(tmp_path / "rings.json"), str(tmp_path / "a.json"), str(tmp_path / "b.json"))
    data = json.load(open(tmp_path / "out" / "manifest.json"))
    files = {f["kind"]: f for f in data["cells"][0]["files"]}
    assert files["valhalla"]["release"] == "rel-a" and "release" not in files["map"]
    assert "1 cells" in r.stdout
