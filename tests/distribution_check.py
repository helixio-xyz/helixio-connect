"""Compare a built wheel or source archive with the checkout, member by member."""

import tarfile
import zipfile
from email.parser import BytesParser
from pathlib import Path


def require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def package_files(root: Path) -> set[str]:
    package = root / "helixio_connect"
    files = {*package.rglob("*.py"), package / "py.typed"}
    for name in ("mappings", "profiles"):
        files.update((package / "bloomberg" / name).rglob("*.toml"))
    return {p.relative_to(root).as_posix() for p in files}


def check_archive(root: Path, archive: Path, version: str) -> None:
    require(bool(version) and version != "0.0.0", "missing release version")
    expected = {name: name for name in package_files(root)}
    notices = ("LICENSE.md", "NOTICE.txt", "DISCLAIMER.md")
    prefix = f"helixio_connect-{version}"
    if archive.suffix == ".whl":
        info = prefix + ".dist-info/"
        for name in notices:
            expected[info + "licenses/" + name] = name
        metadata = info + "METADATA"
        generated = {metadata, info + "RECORD", info + "WHEEL", info + "entry_points.txt"}
        with zipfile.ZipFile(archive) as wheel:
            files = {m.filename: wheel.read(m) for m in wheel.infolist()}
            require(len(files) == len(wheel.infolist()), "duplicate wheel entry")
        require(
            files.get(info + "entry_points.txt", b"").strip()
            == b"[console_scripts]\nhelixio-connect = helixio_connect.__main__:main",
            "unexpected CLI entry points",
        )
        require(b"Tag: py3-none-any" in files.get(info + "WHEEL", b""), "unexpected wheel tag")
    else:
        for name in (*notices, "pyproject.toml", "README.md", ".gitignore"):
            expected[name] = name
        metadata = "PKG-INFO"
        generated = {metadata}
        files = {}
        with tarfile.open(archive, "r:gz") as sdist:
            for m in sdist:
                require(m.isfile() and m.name.startswith(prefix + "/"), f"invalid path {m.name}")
                name = m.name[len(prefix) + 1 :]
                require(name not in files, f"duplicate entry {name}")
                stream = sdist.extractfile(m)
                require(stream is not None, f"unreadable entry {name}")
                files[name] = stream.read()
    for name in sorted(files.keys() ^ (expected.keys() | generated)):
        raise ValueError(f"unexpected or missing archive member {name}")
    for name, source in expected.items():
        require(files[name] == (root / source).read_bytes(), f"changed content {name}")
    headers = BytesParser().parsebytes(files[metadata])
    require(
        headers["Name"] == "helixio-connect" and headers["Version"] == version,
        "package identity mismatch",
    )
    require(headers["License-Expression"] == "Apache-2.0", "license mismatch")
    require(set(headers.get_all("License-File", [])) == set(notices), "missing notices")
    require(
        files[metadata].split(b"\n\n", 1)[1].strip() == (root / "README.md").read_bytes().strip(),
        "package description differs from README",
    )


def check_release(tag: str, dist: Path) -> None:
    """Verify the two files that will be uploaded for a release tag."""
    root = Path(__file__).resolve().parents[1]
    version = tag.removeprefix("v")
    require(tag.startswith("v") and bool(version), "expected a v-prefixed release tag")
    prefix = f"helixio_connect-{version}"
    expected = {f"{prefix}-py3-none-any.whl", f"{prefix}.tar.gz"}
    files = {path.name for path in dist.iterdir() if not path.name.startswith(".")}
    require(files == expected, f"expected only the wheel and source archive for {tag}")
    for name in sorted(expected):
        check_archive(root, dist / name, version)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=check_release.__doc__)
    parser.add_argument("tag")
    parser.add_argument("dist", type=Path)
    args = parser.parse_args()
    check_release(args.tag, args.dist)
