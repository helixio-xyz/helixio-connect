"""A helixio market refreshed through a live source: the vendor is asked
again, the cache takes the new answers, and a later fetch reads them."""

import datetime

import helixio as hlx
import pytest
from http_fake import FakeApi

import helixio_connect.bloomberg.source as source_module
from helixio_connect import BloombergDummySource, CustomApiSource

D = datetime.date
FRI, MON = D(2026, 11, 13), D(2026, 11, 16)
EUR = [("fx", "EUR/USD")]

DESK = """
[[fx]]
pair = "EUR/USD"
security = "eurusd"
field = "close"
date_field = "asof"
"""


class Counting:
    """A transport that counts what reaches the one behind it."""

    def __init__(self, inner):
        self.inner = inner
        self.requests = 0

    def reference(self, *args, **kwargs):
        self.requests += 1
        return self.inner.reference(*args, **kwargs)

    def history(self, *args, **kwargs):
        self.requests += 1
        return self.inner.history(*args, **kwargs)

    def bulk(self, *args, **kwargs):
        self.requests += 1
        return self.inner.bulk(*args, **kwargs)


@pytest.fixture(autouse=True)
def no_default_source():
    yield
    hlx.set_data_source(None)


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: MON)
    return MON


def spot(market):
    return market.fx_rate("EUR", "USD")


def test_a_market_on_the_dummy_source_refreshes_to_the_new_values():
    source = BloombergDummySource(seed=1)
    vendor = source._built = Counting(source.transport)
    market = hlx.MarketContext(FRI).with_data_source(source).fetch(EUR)
    before = spot(market)
    assert vendor.requests > 0

    vendor.inner = BloombergDummySource(seed=2).transport  # the values change
    assert spot(market.fetch(EUR)) == before, "a fetch keeps what the market holds"
    refreshed = market.refresh()
    assert spot(refreshed) != before
    assert spot(market) == before, "the market refreshed is left as it was"

    vendor.requests = 0
    fresh = hlx.MarketContext(FRI).with_data_source(source).fetch(EUR)
    assert spot(fresh) == spot(refreshed)
    assert vendor.requests == 0, "the refreshed values are read from the cache"


def test_a_book_refreshes_its_market_through_the_source():
    source = BloombergDummySource(seed=1)
    vendor = source._built = Counting(source.transport)
    swap = hlx.templates.get("USD-SOFR-OIS").swap(FRI).with_fixed_rate(0.035).build()
    book = hlx.Book().add("SWAP-1", swap, 1.0)
    hlx.set_data_source(source)
    before = book.npv(as_of=FRI)
    vendor.inner = BloombergDummySource(seed=2).transport
    assert book.npv(as_of=FRI) == before
    book.refresh_market_data(as_of=FRI)
    assert book.npv(as_of=FRI) != before


def test_a_market_on_a_customapi_server_refreshes_to_the_new_values(tmp_path):
    desk = tmp_path / "desk.toml"
    desk.write_text(DESK, encoding="utf-8")
    api = FakeApi().start()
    try:
        api.quote("eurusd", 1.10, FRI)
        source = CustomApiSource(api.url, desk)
        market = hlx.MarketContext(FRI).with_data_source(source).fetch(EUR)
        assert spot(market) == pytest.approx(1.10)

        api.quote("eurusd", 1.25, FRI)  # the server's value changes
        assert spot(market.fetch(EUR)) == pytest.approx(1.10)
        refreshed = market.refresh()
        assert spot(refreshed) == pytest.approx(1.25)

        asked = len(api.data_requests)
        fresh = hlx.MarketContext(FRI).with_data_source(source).fetch(EUR)
        assert spot(fresh) == pytest.approx(1.25)
        assert len(api.data_requests) == asked, "the refreshed value is read from the cache"
    finally:
        api.stop()
