"""Inspect locally built archives. No registry access or vendor library required."""

import subprocess
import sys
from pathlib import Path

import pytest
from distribution_check import check_archive, check_release

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.3.0"


@pytest.fixture(scope="module")
def builds(tmp_path_factory):
    out = tmp_path_factory.mktemp("dist")
    subprocess.run(
        [sys.executable, "-m", "hatchling", "build", "-d", str(out)],
        cwd=ROOT,
        check=True,
    )
    return next(out.glob("*.whl")), next(out.glob("*.tar.gz"))


def test_real_packages_match_checkout(builds):
    check_release(f"v{VERSION}", builds[0].parent)


def test_release_rejects_mismatched_tag_and_extra_files(builds, tmp_path):
    with pytest.raises(ValueError, match="wheel and source archive"):
        check_release("v0.0.1", builds[0].parent)
    for archive in builds:
        (tmp_path / archive.name).write_bytes(archive.read_bytes())
    (tmp_path / "unrelated.txt").touch()
    with pytest.raises(ValueError, match="wheel and source archive"):
        check_release(f"v{VERSION}", tmp_path)


def test_extra_member_and_changed_mapping_block_check(builds, tmp_path):
    import zipfile

    for name in ("examples/output.pkl", "helixio_connect/bloomberg/mappings/fx/spot.toml"):
        target = tmp_path / (Path(name).name + ".whl")
        with zipfile.ZipFile(builds[0]) as src, zipfile.ZipFile(target, "w") as dst:
            for member in src.namelist():
                if member != name:
                    dst.writestr(member, src.read(member))
            original = src.read(name) if name in src.namelist() else b""
            dst.writestr(name, original + b"\n# synthetic-payload")
        with pytest.raises(ValueError) as exc:
            check_archive(ROOT, target, VERSION)
        assert name in str(exc.value)
        assert "synthetic-payload" not in str(exc.value)
