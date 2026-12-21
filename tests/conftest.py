"""Test configuration: `live` tests run only on a Terminal machine that opts in."""

import os

import pytest


def pytest_collection_modifyitems(config, items):
    if os.environ.get("HELIXIO_CONNECT_LIVE") == "1":
        return
    skip = pytest.mark.skip(reason="needs a Bloomberg Terminal; set HELIXIO_CONNECT_LIVE=1")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def api():
    """A helixio market data API server on a free local port, stopped after the test."""
    from http_fake import FakeApi

    fake = FakeApi().start()
    yield fake
    fake.stop()
