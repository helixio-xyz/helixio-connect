"""Generate and cache invented data without a Terminal."""

import sys

import helixio as hlx
import pytest

import helixio_connect.bloomberg.source as source_module


@pytest.fixture(autouse=True)
def no_bloomberg(monkeypatch):
    """No Bloomberg library can be imported and no live transport built."""
    monkeypatch.setitem(sys.modules, "xbbg", None)
    monkeypatch.setitem(sys.modules, "blpapi", None)

    def no_terminal(*args, **kwargs):
        raise AssertionError("the example built a Bloomberg transport")

    monkeypatch.setattr(source_module.XbbgTransport, "_open", no_terminal)
    yield
    hlx.set_data_source(None)


@pytest.fixture
def example(tmp_path, monkeypatch):
    from datetime import date

    from helixio_connect import BloombergDummySource, record

    monkeypatch.chdir(tmp_path)
    source = BloombergDummySource(seed=42)
    report = record(source, date(2026, 11, 17))
    assert not list(tmp_path.iterdir())
    assert source.cache.provider == "bloomberg-dummy"
    return source, report


def test_a_usd_swap_is_valued_from_the_example_recording(example):
    source, _ = example
    (held,) = source.cache.recorded()
    day = held.as_of
    hlx.set_data_source(source)
    swap = hlx.templates.get("USD-SOFR-OIS").swap(day).with_fixed_rate(0.035).build()
    book = hlx.Book().add("SWAP-1", swap, 1.0)
    assert book.npv(as_of=day) != 0.0
    assert {row[2] for row in book.last_fetch().to_rows()} == {"answered"}


def test_the_example_answers_the_usd_curve_g10_spots_and_a_year_of_sofr(example):
    source, report = example
    (held,) = source.cache.recorded()
    keys = [("discount", "USD"), ("fx", "EUR/USD"), ("fx", "USD/JPY"), ("fx", "GBP/USD")]
    market = hlx.MarketContext(held.as_of).with_data_source(source).fetch(keys)
    assert market.fx_rate("EUR", "USD") > 0.0 and market.curve("discount(USD)") is not None
    (series,) = [s for s in report.fixings if s.series == "USD-SOFR"]
    assert (series.end - series.start).days >= 360 and series.prints > 200
