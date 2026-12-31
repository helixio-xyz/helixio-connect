# Contributing

Use synthetic inputs for every issue, pull request and regression test. Include
the Python and package versions, a minimal reproduction, and the expected and
actual behavior. Use `synthetic_transport` or `FakeTransport` to reproduce a
problem without vendor access. Follow the [development setup](docs/guide.md#development)
to install the pinned Helixio release from PyPI, then run `python scripts/offline_ci.py`.

The base test suite runs without a Bloomberg Terminal. The optional `xbbg`
mock tests may also require the Bloomberg runtime. Live tests run only when
you explicitly set `HELIXIO_CONNECT_LIVE=1` and include the `live` marker.

## When CI runs

[CI](.github/workflows/ci.yml) runs on every pull request and on every push
to `main`, on Linux with Python 3.12, 3.13 and 3.14. It installs the pinned Helixio
release from PyPI, then runs `python scripts/offline_ci.py`, Ruff and mypy.
A separate job runs the tests and mypy against the latest Helixio release, which
is what a new install of Connect gets.

Use a pull request for changes to `main`. CI runs the examples in the README
and guides, including documentation-only changes.

## Release checks

Before making the repository public or pushing a release tag, confirm the
provenance and redistribution permissions for Terminal-derived CDS lists,
curve membership and security metadata. Review the packaged mappings and
profiles, test fixtures and Git history. Keep generated verification reports
private. The archive checks verify file contents and cannot establish data rights.

Build and inspect both distributions locally from a clean checkout.

```sh
python -m pip install build twine
python -m build
python tests/distribution_check.py v0.4.0 dist
python -m twine check --strict dist/*
```

Use the intended version in the check. Pushing a `v*` tag triggers publication
to PyPI. Run the local checks without pushing a tag.

## Editing the Connect skill

Edit `skills/helixio-connect/` in the separate `helixio-ai` repository.
Run `python skills/manage.py render`, `python skills/manage.py check` and
`python -m pytest tests/test_connect_skill.py tests/test_skill_delivery.py`
there with Connect installed. The walkthrough tests use synthetic data.

## Data handling

Never attach vendor data, screenshots, raw responses, logs containing
data, account details or private mappings. For a proposed mapping, say
which instrument each identifier names and how you checked it. See the
[data notice](DISCLAIMER.md) and [private reporting instructions](SECURITY.md).
