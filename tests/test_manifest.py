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
