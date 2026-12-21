"""Generic pillars through the market data API: helixio's own USD recipe."""

import datetime
import logging

import helixio as hlx
import pytest
from http_fake import USD_GENERICS, as_transport, usd_curve

import helixio_connect.bloomberg.source as source_module
from helixio_connect import BloombergSource, CustomApiSource, Mapping

D = datetime.date
MON, FRI = D(2026, 11, 16), D(2026, 11, 13)


@pytest.fixture(autouse=True)
def no_default_source():
    yield
    hlx.set_data_source(None)


@pytest.fixture
def today(monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: MON)
    return MON


def npv(source, day):
    hlx.set_data_source(source)
    swap = hlx.templates.get("USD-SOFR-OIS").swap(day).with_fixed_rate(0.035).build()
    book = hlx.Book().add("SWAP-1", swap, 1.0)
    value = book.npv(as_of=day)
    return value, book.last_fetch().to_rows()


def customapi(api):
    return CustomApiSource(api.url, Mapping.from_toml(USD_GENERICS, "desk.toml"))


def bloomberg_over(api):
    return BloombergSource(
        Mapping.from_toml(USD_GENERICS, "desk.toml"), transport=as_transport(api)
    )


def test_helixios_own_usd_recipe_is_answered_over_http(api, today):
    usd_curve(api, MON)
    source = customapi(api)
    assert source.mapping.answerable_recipes() == [], "no recipe row: helixio's own"
    _, report = npv(source, MON)
    answered = sorted(row[1] for row in report if row[2] == "answered")
    assert answered == [
        "USD:USD-SOFR-3M-FUT",
        "USD:USD-SOFR-DEPO",
        "USD:USD-SOFR-MeetingOIS",
        "USD:USD-SOFR-OIS",
    ]
    assert {path for path, _ in api.data_requests} == {"/v1/reference"}


def test_today_values_as_a_bloomberg_source_holding_the_same_values(api, today):
    usd_curve(api, MON)
    over_http, _ = npv(customapi(api), MON)
    in_memory, _ = npv(bloomberg_over(api), MON)
    assert over_http == pytest.approx(in_memory, rel=1e-12)


def test_a_past_date_values_from_history_as_a_bloomberg_source_does(api, today):
    usd_curve(api, MON, FRI)
    over_http, report = npv(customapi(api), FRI)
    assert all(row[2] == "answered" for row in report if row[0] == "strip")
    assert "/v1/history" in {path for path, _ in api.data_requests}
    in_memory, _ = npv(bloomberg_over(api), FRI)
    assert over_http == pytest.approx(in_memory, rel=1e-12)


def test_the_contracts_convexity_is_read_from_the_contracts_own_id(api, today, caplog):
    caplog.set_level(logging.WARNING)
    usd_curve(api, MON)
    npv(customapi(api), MON)
    asked = [p for path, p in api.data_requests if p.get("fields") == "convexity"]
    assert asked and all(i.startswith("sofr_fut_20") for i in asked[0]["ids"].split(","))
    assert "Hull-White" not in caplog.text, "every contract reported its own adjustment"


def test_a_past_date_before_the_seeded_schedule_leaves_the_meetings_out(api, today, caplog):
    long_ago = D(2015, 6, 1)
    usd_curve(api, MON, long_ago)
    source = customapi(api)
    caplog.set_level(logging.WARNING)
    with pytest.raises(hlx.SnapshotError, match="USD-SOFR-MeetingOIS"):
        hlx.MarketContext(long_ago).with_data_source(source).fetch([("discount", "USD")])
    assert "the meetings of USD-SOFR-MeetingOIS on 2015-06-01 cannot be established" in caplog.text
