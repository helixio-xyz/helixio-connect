"""Exercise the live adapter with a local stand-in for the optional dependency."""

import contextlib
import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import helixio as hlx
import pytest

from helixio_connect import (
    BloombergSource,
    XbbgTransport,
    record,
    synthetic_transport,
)
from helixio_connect.bloomberg import xbbg_transport

DAY = datetime.date(2024, 2, 29)
KEYS = [("fx", "EUR/USD")]


@pytest.fixture
def provider(monkeypatch):
    empty = SimpleNamespace(to_pylist=lambda: [])
    api = SimpleNamespace(
        bdp=Mock(return_value=empty),
        bdh=Mock(return_value=empty),
        BlpError=RuntimeError,
        BlpTimeoutError=TimeoutError,
    )
    monkeypatch.setattr(xbbg_transport, "_xbbg", lambda: api)
    return api


def adapter():
    return XbbgTransport(engine_factory=contextlib.nullcontext)


def test_warn_once_before_first_download(provider, caplog):
    live = adapter()
    live.reference(["TEST"], ["PX_LAST"])
    assert not caplog.records

    def download(*args, **kwargs):
        assert "remaining allowance is unknown" in caplog.text.lower()
        return SimpleNamespace(to_pylist=lambda: [])

    provider.bdh.side_effect = download
    for connection in [live, live, adapter()]:
        assert connection.history(["TEST"], ["PX_LAST"], DAY, DAY) == []
    assert caplog.text.count("historical download limits") == 2


def test_synthetic_and_cache_are_quiet(caplog):
    source = BloombergSource(transport=synthetic_transport(DAY))
    record(source, DAY, KEYS, fixings=())
    hlx.MarketContext(DAY).with_data_source(source).fetch(KEYS)
    assert "historical download limits" not in caplog.text


def test_custom_history_is_quiet(caplog):
    from helixio_connect import CustomApiSource, FakeTransport, Mapping

    mapping = Mapping.from_toml('[fx]\n"EUR/USD" = "TEST"', "local.toml")
    fake = FakeTransport().quote("TEST", 1.2, DAY)
    source = CustomApiSource("https://example.invalid", mapping, transport=fake)
    hlx.MarketContext(DAY).with_data_source(source).fetch(KEYS)
    assert "historical download limits" not in caplog.text


def test_limit_is_not_a_gap(provider):
    provider.bdh.side_effect = RuntimeError("DAILY_LIMIT_EXCEEDED")
    source = BloombergSource(transport=adapter())
    with pytest.raises(hlx.SourceError) as failure:
        record(source, DAY, KEYS)
    assert "Bloomberg Support" in str(failure.value.__cause__)
    assert provider.bdh.call_count == 1


def test_limit_in_fixing_response(provider):
    error = {"field": "__SECURITY_ERROR__", "value_str": "download limit exceeded"}
    provider.bdh.return_value = SimpleNamespace(to_pylist=lambda: [error])
    with pytest.raises(hlx.SourceError, match="Bloomberg Support"):
        record(BloombergSource(transport=adapter()), DAY, keys=[])
    assert provider.bdh.call_count == 1


@pytest.mark.parametrize("error", [TimeoutError(), RuntimeError("unknown service")])
def test_other_failures_are_not_limits(provider, error):
    from helixio_connect import BloombergError

    provider.bdh.side_effect = error
    with pytest.raises(BloombergError) as failure:
        adapter().history(["TEST"], ["PX_LAST"], DAY, DAY)
    assert "usage limit" not in str(failure.value)
    assert failure.value.__cause__ is error
