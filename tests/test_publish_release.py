import os
import stat
import subprocess

import pytest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "pipeline", "publish_release.sh")

# Stands in for the gh CLI: logs every call, answers the release lookup as
# FAKE_LOOKUP says (ok / 404 / 500) and lists the assets in FAKE_ASSETS.
FAKE_GH = r"""#!/usr/bin/env bash
echo "$*" >> "$FAKE_LOG"
case "$*" in
  "api repos/o/r/releases/tags/"*)
    # A draft has no tag, so it is not found here (only in the release list).
    if grep "^release create" "$FAKE_LOG" | grep -vq -- "--draft"; then echo 42; exit 0; fi
    case "$FAKE_LOOKUP" in
      ok) echo 42 ;;
      404) echo "gh: Not Found (HTTP 404)" >&2; exit 1 ;;
      *) echo "gh: Server Error (HTTP 502)" >&2; exit 1 ;;
    esac ;;
  "api repos/o/r/releases?per_page=100 "*)
    # FAKE_DRAFT: a draft of this tag already exists.
    if [ -n "$FAKE_DRAFT" ] || grep -q -- "^release create.*--draft" "$FAKE_LOG"; then echo 42; fi ;;
  "api --paginate repos/o/r/releases/42/assets"*) cat "$FAKE_ASSETS" ;;
  "release upload "*)
    # FAKE_UPLOAD_FAIL: the first upload fails having stored nothing.
    if [ -n "$FAKE_UPLOAD_FAIL" ] && [ ! -e "$FAKE_LOG.failed" ]; then touch "$FAKE_LOG.failed"; exit 1; fi
    for a in "$@"; do case "$a" in /*) echo "9 $(basename "$a")" >> "$FAKE_ASSETS" ;; esac; done ;;
esac
exit 0
"""


@pytest.fixture()
def env(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    out = tmp_path / "out"
    out.mkdir()
    for name in ("manifest.json", "valhalla-32_-118.tar"):
        (out / name).write_text("x")
    assets = tmp_path / "assets.txt"
    assets.write_text("1 manifest.json\n2 valhalla-32_-118.tar\n3 valhalla-40_-124.tar\n")
    log = tmp_path / "gh.log"
    e = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", GITHUB_REPOSITORY="o/r",
             FAKE_LOG=str(log), FAKE_ASSETS=str(assets), FAKE_LOOKUP="ok", RETRY_WAIT="0")
    return e, out, log


def run(e, out, **extra):
    return subprocess.run(["bash", SCRIPT, "offline-data-2026-12", str(out), "notes"],
                          env=dict(e, **extra), capture_output=True, text=True)


def calls(log):
    return log.read_text().splitlines() if log.exists() else []


def test_existing_release_uploads_and_deletes_stale_assets(env):
    e, out, log = env
    r = run(e, out)
    assert r.returncode == 0, r.stderr
    c = calls(log)
    assert not any(x.startswith("release create") for x in c)
    upload = next(i for i, x in enumerate(c) if x.startswith("release upload offline-data-2026-12"))
    assert "--clobber" in c[upload] and f"{out}/manifest.json" in c[upload]
    deletes = [i for i, x in enumerate(c) if x.startswith("api -X DELETE")]
    assert [c[i] for i in deletes] == ["api -X DELETE repos/o/r/releases/assets/3"]
    assert deletes[0] > upload  # current files are in place before stale ones go


def test_missing_release_is_created(env):
    e, out, log = env
    r = run(e, out, FAKE_LOOKUP="404")
    assert r.returncode == 0, r.stderr
    c = calls(log)
    assert any(x.startswith("release create offline-data-2026-12") for x in c)
    assert not any("--draft" in x for x in c)


def test_lookup_error_fails_without_creating(env):
    e, out, log = env
    r = run(e, out, FAKE_LOOKUP="500")
    assert r.returncode != 0
    c = calls(log)
    assert not any(x.startswith("release create") or x.startswith("release upload") for x in c)
    assert "HTTP 502" in r.stderr


def test_no_prune_keeps_other_assets(env):
    e, out, log = env
    r = run(e, out, PRUNE="0")
    assert r.returncode == 0, r.stderr
    assert not any(x.startswith("api -X DELETE") for x in calls(log))


def test_failed_upload_is_retried_for_missing_files_only(env):
    e, out, log = env
    (out / "map-32_-118.mbtiles.gz").write_text("m")
    r = run(e, out, FAKE_UPLOAD_FAIL="1")
    assert r.returncode == 0, r.stderr
    uploads = [x for x in calls(log) if x.startswith("release upload")]
    assert len(uploads) == 2
    # manifest.json and the tar were already listed; only the new file is sent again.
    assert f"{out}/map-32_-118.mbtiles.gz" in uploads[1] and "manifest.json" not in uploads[1]


def test_size_mismatch_counts_as_missing(env, tmp_path):
    e, out, log = env
    assets = tmp_path / "assets.txt"
    assets.write_text("1 manifest.json 1\n2 valhalla-32_-118.tar 999\n")
    r = run(e, out, FAKE_UPLOAD_FAIL="1")
    assert r.returncode == 0, r.stderr
    uploads = [x for x in calls(log) if x.startswith("release upload")]
    assert len(uploads) == 2 and "valhalla-32_-118.tar" in uploads[1] and "manifest.json" not in uploads[1]


def test_draft_creates_a_draft_release(env):
    e, out, log = env
    r = run(e, out, FAKE_LOOKUP="404", DRAFT="true")
    assert r.returncode == 0, r.stderr
    (create,) = [x for x in calls(log) if x.startswith("release create")]
    assert create.endswith("--draft")


def test_draft_creates_a_draft_release_and_finds_it_untagged(env):
    e, out, log = env
    r = run(e, out, FAKE_LOOKUP="404", DRAFT="true")
    assert r.returncode == 0, r.stderr
    assert any(x.startswith("api --paginate repos/o/r/releases/42/assets") for x in calls(log))


def test_existing_draft_is_reused(env):
    e, out, log = env
    r = run(e, out, FAKE_LOOKUP="404", FAKE_DRAFT="1", DRAFT="true")
    assert r.returncode == 0, r.stderr
    c = calls(log)
    assert not any(x.startswith("release create") for x in c)
    assert any(x.startswith("release upload offline-data-2026-12") for x in c)
