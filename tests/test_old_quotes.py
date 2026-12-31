"""A quote past the source's age limit is reported, and refused where asked."""

import datetime
import pickle

import helixio as hlx
import pytest
from support import ISIN, TUE, fetch, terminal, with_bond
from test_securities import ask as security_ask

import helixio_connect.bloomberg.source as source_module
from helixio_connect import BloombergSource, CustomApiSource, Mapping, OldMarketData, record

D = datetime.date
USD = [("discount", "USD")]
FIVE_YEARS = "USOSFR5 Curncy"
#: TUE is 17 November 2026: five business days before it is the 10th.
AT_LIMIT, PAST_LIMIT = D(2026, 11, 10), D(2026, 11, 9)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: TUE)


def dated(security, observed):
    fake = terminal(TUE)
    fake.set_reference(security, "LAST_UPDATE_DT", observed)
    return fake


def old(source):
    return [(i.family, i.key, i.security, i.reason) for i in source.last_report.old]


def refused(source, keys=USD):
    with pytest.raises(hlx.SourceError) as caught:
        fetch(source, TUE, keys)
    assert isinstance(caught.value.__cause__, OldMarketData)
    return caught.value.__cause__


def test_an_old_pillar_is_answered_reported_and_logged(caplog):
    source = BloombergSource(transport=dated(FIVE_YEARS, PAST_LIMIT))
    with caplog.at_level("WARNING"):
        fetch(source, TUE, USD)
    said = "was last updated on 2026-11-09"
    assert old(source) == [("strip", "USD-SOFR-OIS:5Y", FIVE_YEARS, said)]
    assert source.last_report.complete
    assert f"{FIVE_YEARS} {said}" in caplog.text


def test_the_limit_counts_business_days_and_includes_its_last():
    source = BloombergSource(transport=dated(FIVE_YEARS, AT_LIMIT))
    fetch(source, TUE, USD)
    assert old(source) == []
    tighter = BloombergSource(transport=dated(FIVE_YEARS, AT_LIMIT), max_quote_age=4)
    fetch(tighter, TUE, USD)
    assert len(old(tighter)) == 1


def test_no_limit_reports_nothing():
    source = BloombergSource(transport=dated(FIVE_YEARS, D(2024, 1, 2)), max_quote_age=None)
    fetch(source, TUE, USD)
    assert old(source) == []


def test_an_old_quote_is_refused_where_asked_from_the_cache_too():
    fake = dated(FIVE_YEARS, PAST_LIMIT)
    source = BloombergSource(transport=fake, old_quotes="raise")
    cause = refused(source)
    assert "USD-SOFR-OIS:5Y (USOSFR5 Curncy) was last updated on 2026-11-09" in str(cause)
    assert "max_quote_age" in str(cause) and cause.report is source.last_report
    assert str(pickle.loads(pickle.dumps(cause))) == str(cause)
    sent = len(fake.requests)
    refused(source)
    assert len(fake.requests) == sent


@pytest.mark.parametrize(
    ("template", "ordinal"), [("USD-SOFR-MeetingOIS", 2), ("USD-SOFR-3M-FUT", 8)]
)
def test_an_old_generic_is_reported(template, ordinal):
    row = next(r for r in Mapping.load().pillars(template) if r.ordinal == ordinal)
    source = BloombergSource(transport=dated(row.security, PAST_LIMIT))
    fetch(source, TUE, USD)
    assert [issue[1] for issue in old(source)] == [row.key]


def test_an_old_generic_the_curve_does_not_use_is_not_reported():
    # The first contract starts before the last meeting window ends.
    row = next(r for r in Mapping.load().pillars("USD-SOFR-3M-FUT") if r.ordinal == 1)
    source = BloombergSource(transport=dated(row.security, PAST_LIMIT), old_quotes="raise")
    fetch(source, TUE, USD)


def test_an_old_spot_is_reported():
    source = BloombergSource(transport=dated(Mapping.load().fx("EUR/USD").security, PAST_LIMIT))
    fetch(source, TUE, [("fx", "EUR/USD")])
    assert [issue[:2] for issue in old(source)] == [("fx", "EUR/USD")]


@pytest.mark.parametrize("rule", ["", '[rules]\nbond_pricing_source = "BGN"\n'])
def test_an_old_bond_price_is_reported_and_refused(rule, tmp_path, caplog):
    overlay = tmp_path / "rules.toml"
    overlay.write_text(rule)
    fake = with_bond(terminal(TUE), PAST_LIMIT).quote(f"/isin/{ISIN}@BGN", 98.5, PAST_LIMIT)
    source = BloombergSource(overlay, transport=fake)
    fetch(source, TUE, [*USD, ("bond_quote", ISIN)])
    assert [issue[:2] for issue in old(source)] == [("bond_quote", ISIN)]
    strict = BloombergSource(overlay, transport=fake, old_quotes="raise")
    refused(strict, [*USD, ("bond_quote", ISIN)])
    ask = security_ask([ISIN], quotes_as_of=TUE)
    caplog.clear()
    source.securities(ask)
    assert "2026-11-09" in caplog.text
    with pytest.raises(OldMarketData):
        strict.securities(ask)


def test_a_past_date_and_a_recording_are_not_refused():
    source = BloombergSource(transport=dated(FIVE_YEARS, PAST_LIMIT), old_quotes="raise")
    record(source, TUE, USD, fixings=())
    later = BloombergSource(transport=terminal(PAST_LIMIT), old_quotes="raise")
    fetch(later, PAST_LIMIT, USD)
    assert old(later) == []


def test_a_custom_api_quote_is_checked_too(api):
    mapping = Mapping.from_toml(
        '[fx]\n"EUR/USD" = { security = "eurusd", scale = 1, field = "close", '
        'date_field = "asof" }\n',
        "desk.toml",
    )
    api.quote("eurusd", 1.1, PAST_LIMIT)
    source = CustomApiSource(api.url, mapping, old_quotes="raise")
    refused(source, [("fx", "EUR/USD")])


@pytest.mark.parametrize(
    "settings",
    [
        {"max_quote_age": -1},
        {"max_quote_age": True},
        {"max_quote_age": 1.5},
        {"old_quotes": "ignore"},
        {"max_quote_age": None, "old_quotes": "raise"},
    ],
)
def test_a_wrong_setting_is_refused(settings):
    with pytest.raises(ValueError, match="max_quote_age|old_quotes"):
        BloombergSource(**settings)


def test_sources_with_different_limits_differ():
    assert BloombergSource() != BloombergSource(max_quote_age=1)
    assert BloombergSource() != BloombergSource(old_quotes="raise")
