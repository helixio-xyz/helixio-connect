"""Vendor profiles, and the rules the engine takes from them."""

import datetime

import helixio as hlx
import pytest

from helixio_connect import BloombergSource, FakeTransport, Mapping
from helixio_connect.bloomberg.engine import Engine, Run
from helixio_connect.vendors import BLOOMBERG, CUSTOMAPI, VENDORS, by_name

MON = datetime.date(2026, 11, 16)


def test_bloomberg_allows_everything_and_lays_the_shipped_mapping_beneath():
    assert BLOOMBERG.name == "bloomberg"
    assert BLOOMBERG.shipped_mapping and BLOOMBERG.equity_default_rule
    assert BLOOMBERG.bonds


def test_customapi_starts_empty_and_reads_no_bonds():
    assert CUSTOMAPI.name == "customapi"
    assert not CUSTOMAPI.shipped_mapping and not CUSTOMAPI.equity_default_rule
    assert not CUSTOMAPI.bonds


def test_a_vendor_is_found_by_name_and_an_unknown_one_is_refused_naming_the_known():
    assert by_name("bloomberg") is BLOOMBERG and by_name("customapi") is CUSTOMAPI
    assert set(VENDORS) == {"bloomberg", "customapi"}
    with pytest.raises(ValueError, match="bloomberg, customapi"):
        by_name("reuters")


def _demand(names):
    src = BloombergSource(transport=FakeTransport())
    return (
        hlx.MarketContext(MON)
        .with_data_source(src)
        .demand_of([("equity_spot", name) for name in names])
    )


def test_an_unmapped_equity_is_asked_by_the_default_rule_for_bloomberg():
    fake = FakeTransport().quote("AAPL US Equity", 231.5, MON)
    pieces = Engine(Mapping.from_toml("")).pieces(_demand(["AAPL US"]), MON, Run(MON, fake))
    assert [name for name, _, _ in pieces["equity_spots"]] == ["AAPL US"]


def test_an_unmapped_equity_is_not_asked_for_customapi():
    fake = FakeTransport().quote("AAPL US Equity", 231.5, MON)
    engine = Engine(Mapping.from_toml(""), CUSTOMAPI)
    pieces = engine.pieces(_demand(["AAPL US"]), MON, Run(MON, fake))
    assert pieces["equity_spots"] == [] and fake.requests == []


def test_a_mapped_equity_is_asked_for_customapi():
    fake = FakeTransport().quote("acme", 12.5, MON)
    mapping = Mapping.from_toml('[[equity]]\nname = "ACME"\nsecurity = "acme"\n')
    pieces = Engine(mapping, CUSTOMAPI).pieces(_demand(["ACME", "OTHER"]), MON, Run(MON, fake))
    assert pieces["equity_spots"] == [("ACME", 12.5, MON)]
