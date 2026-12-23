"""`CustomApiSource`: helixio valued from a market data API server."""

import datetime
import logging
import pickle

import helixio as hlx
import pytest

import helixio_connect.bloomberg.source as source_module
from helixio_connect import (
    BloombergSource,
    CustomApiError,
    CustomApiSource,
    FakeTransport,
    Mapping,
    MappingError,
    Recording,
    RecordingError,
    TransportError,
)

D = datetime.date
MON, TUE = D(2026, 11, 16), D(2026, 11, 17)
TENORS = ["1W", "1M", "3M", "6M", "1Y", "2Y", "3Y", "5Y", "7Y", "10Y", "15Y", "20Y", "30Y"]


def ois_id(ccy, tenor):
    return f"{ccy.lower()}_ois_{tenor.lower()}"


def pillars(template, ccy, tenors=TENORS):
    lines = "\n".join(f'{t} = "{ois_id(ccy, t)}"' for t in tenors)
    return f'[strip."{template}".pillars]\n{lines}\n'


DESK = (
    """
[defaults."OIS"]
scale = 0.01
field = "close"
date_field = "asof"

[[recipe]]
key = "USD"
currency = "USD"
discount = [["swaps", "USD-SOFR-OIS"]]
projection = { SOFR = "telescoping" }

[[fixing]]
series = "USD-SOFR"
security = "sofr"
field = "rate"
scale = 0.01

[[fx]]
pair = "EUR/USD"
security = "eurusd"
field = "close"
date_field = "asof"
"""
    + pillars("USD-SOFR-OIS", "USD")
    + pillars("JPY-TONA-OIS", "JPY")
)


@pytest.fixture(autouse=True)
def no_default_source():
    yield
    hlx.set_data_source(None)


@pytest.fixture
def today(monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: MON)
    return MON


@pytest.fixture
def desk(tmp_path):
    path = tmp_path / "desk.toml"
    path.write_text(DESK, encoding="utf-8")
    return path


def quote_curve(api, ccy, day=MON):
    for i, tenor in enumerate(TENORS):
        api.quote(ois_id(ccy, tenor), 3.6 + 0.02 * i, day)
    return api


def swap_book(day=MON):
    swap = hlx.templates.get("USD-SOFR-OIS").swap(day).with_fixed_rate(0.035).build()
    return hlx.Book().add("SWAP-1", swap, 1.0)


# building it


def test_its_mapping_is_the_users_alone(api, desk):
    source = CustomApiSource(api.url, desk)
    assert source.mapping.fx("EUR/USD").security == "eurusd"
    assert source.mapping.fx("GBP/USD") is None, "no shipped row lies beneath"
    assert [r.key for r in source.mapping.answerable_recipes()] == ["USD"]


def test_a_mapping_must_be_named():
    with pytest.raises(MappingError, match="no shipped mapping"):
        CustomApiSource("http://localhost:8000", None)


def test_a_generic_strip_loads(tmp_path):
    path = tmp_path / "desk.toml"
    path.write_text(
        '[strip."USD-SOFR-MeetingOIS"]\nbank = "FED"\nstart_field = "start"\n'
        'end_field = "end"\nscale = 0.01\n'
        '[strip."USD-SOFR-MeetingOIS".generics]\n1 = "fomc_1"\n',
        encoding="utf-8",
    )
    source = CustomApiSource("http://localhost:8000", path)
    assert [g.template for g in source.mapping.generic_strips()] == ["USD-SOFR-MeetingOIS"]


@pytest.mark.parametrize(
    "text, named",
    [
        ('[rules]\nbond_quote_field = "close"\n', r"\[rules\] bond_quote_field"),
        ('[day_count]\n"ACT/ACT" = "ACT/ACT.ICMA"\n', r"\[day_count\] ACT/ACT"),
    ],
)
def test_a_bond_rule_or_table_is_refused_naming_it(tmp_path, text, named):
    path = tmp_path / "desk.toml"
    path.write_text(text, encoding="utf-8")
    reason = f"desk.toml, {named}: a CustomApi source reads no bonds"
    with pytest.raises(MappingError, match=reason):
        CustomApiSource("http://localhost:8000", path)


def test_an_id_holding_a_comma_is_refused_naming_the_key_and_file(tmp_path):
    path = tmp_path / "desk.toml"
    path.write_text('[[fx]]\npair = "EUR/USD"\nsecurity = "fx,eurusd"\n', encoding="utf-8")
    with pytest.raises(MappingError, match=r"desk.toml.*EUR/USD.*'fx,eurusd'.*comma"):
        CustomApiSource("http://localhost:8000", path)


def test_a_token_is_refused_for_plain_http_to_another_host(desk):
    with pytest.raises(ValueError, match="only over https or to localhost"):
        CustomApiSource("http://md.desk.internal", desk, token_env="DESK_MD_TOKEN")
    CustomApiSource("https://md.desk.internal", desk, token_env="DESK_MD_TOKEN")
    CustomApiSource("http://localhost:8000", desk, token_env="DESK_MD_TOKEN")
    CustomApiSource("http://md.desk.internal", desk)


def test_nothing_is_asked_until_the_first_fetch_and_a_pickle_reconnects(api, desk, today):
    quote_curve(api, "USD")
    source = CustomApiSource(api.url, desk)
    restored = pickle.loads(pickle.dumps(source))
    assert api.requests == [] and not restored.transport_built
    assert restored == source
    hlx.set_data_source(restored)
    swap_book().npv(as_of=MON)
    assert restored.transport_built and api.requests[0][0] == "/v1/health"


# end to end


def test_a_swap_values_from_the_api(api, desk, today):
    quote_curve(api, "USD")
    hlx.set_data_source(CustomApiSource(api.url, desk))
    value = swap_book().npv(as_of=MON)
    assert value == pytest.approx(value) and abs(value) > 0
    reference = [p for path, p in api.data_requests if path == "/v1/reference"]
    assert reference and set(reference[0]["fields"].split(",")) == {"close", "asof"}


def test_the_value_matches_the_same_quotes_read_from_bloomberg(api, desk, today):
    """The engine is shared: the same numbers through either vendor value alike."""
    quote_curve(api, "USD")
    hlx.set_data_source(CustomApiSource(api.url, desk))
    via_api = swap_book().npv(as_of=MON)

    fake = FakeTransport()
    for (id_, field), value in api.reference.items():
        if field == "close":
            fake.quote(id_, value, MON, field="close")
            fake.set_reference(id_, "asof", MON)
    hlx.set_data_source(BloombergSource(Mapping.load(desk, shipped=False), transport=fake))
    assert swap_book().npv(as_of=MON) == pytest.approx(via_api, rel=1e-12)


def test_one_missing_pillar_is_left_out_and_logged(api, desk, today, caplog):
    quote_curve(api, "USD")
    del api.reference[(ois_id("USD", "7Y"), "close")]
    source = CustomApiSource(api.url, desk, incomplete="warn")
    market = hlx.MarketContext(MON).with_data_source(source).fetch([("discount", "USD")])
    assert market.discount_factor("USD", D(2030, 1, 2)) < 1.0
    assert any(
        "usd_ois_7y returned no value; USD-SOFR-OIS:7Y is left out" in r.getMessage()
        for r in caplog.records
    )


def test_a_strip_the_server_does_not_hold_is_a_gap(api, desk, today):
    hlx.set_data_source(CustomApiSource(api.url, desk))
    with pytest.raises(hlx.SnapshotError, match="USD-SOFR-OIS"):
        swap_book().npv(as_of=MON)


def test_a_server_failure_is_a_source_error_never_a_gap(api, desk, today):
    quote_curve(api, "USD")
    api.fail_status = 503
    hlx.set_data_source(CustomApiSource(api.url, desk))
    with pytest.raises(hlx.SourceError) as caught:
        swap_book().npv(as_of=MON)
    assert not isinstance(caught.value, hlx.SnapshotError)
    assert isinstance(caught.value.__cause__, CustomApiError)
    assert isinstance(caught.value.__cause__, TransportError)


def test_one_missing_pillar_is_refused_unless_accepted(api, desk, today):
    quote_curve(api, "USD")
    del api.reference[(ois_id("USD", "7Y"), "close")]
    source = CustomApiSource(api.url, desk)
    with pytest.raises(hlx.SourceError) as caught:
        hlx.MarketContext(MON).with_data_source(source).fetch([("discount", "USD")])
    assert "USD-SOFR-OIS:7Y (usd_ois_7y) returned no value" in str(caught.value.__cause__)
    assert [issue.key for issue in source.last_report.omitted] == ["USD-SOFR-OIS:7Y"]


def test_a_value_with_no_date_is_left_out_saying_so(api, desk, today, caplog):
    quote_curve(api, "USD")
    del api.reference[(ois_id("USD", "5Y"), "asof")]
    source = CustomApiSource(api.url, desk, incomplete="warn")
    hlx.MarketContext(MON).with_data_source(source).fetch([("discount", "USD")])
    assert any(
        "usd_ois_5y returned no asof to stamp its value with" in r.getMessage()
        for r in caplog.records
    )


def test_a_past_date_is_read_from_history_alone(api, desk, today, caplog):
    quote_curve(api, "USD", day=D(2026, 11, 13))
    source = CustomApiSource(api.url, desk)
    hlx.MarketContext(D(2026, 11, 13)).with_data_source(source).fetch([("discount", "USD")])
    assert "historical download limits" not in caplog.text
    assert {path for path, _ in api.data_requests} == {"/v1/history"}
    ((_, params),) = api.data_requests
    assert params["start"] == params["end"] == "2026-11-13"


def test_a_fixing_is_read_from_history_and_a_missing_print_is_a_gap(api, desk, today, caplog):
    api.print_("sofr", "rate", D(2026, 11, 10), 4.31)
    source = CustomApiSource(api.url, desk)
    asked = (
        hlx.MarketContext(MON)
        .with_data_source(source)
        .demand_of([("fixing", "USD-SOFR@2026-11-10"), ("fixing", "USD-SOFR@2026-11-11")])
    )
    data = source.fetch(asked, MON)
    assert data.fixings.to_dict()["date"] == [D(2026, 11, 10)]
    assert data.fixings.to_dict()["value"] == [pytest.approx(0.0431)]
    assert {path for path, _ in api.data_requests} == {"/v1/history"}
    assert "sofr on 2026-11-11" in caplog.text


def test_an_unmapped_shipped_key_sends_no_request(api, desk, today):
    hlx.set_data_source(CustomApiSource(api.url, desk))
    with pytest.raises(hlx.SnapshotError):
        hlx.MarketContext(MON).fetch([("discount", "GBP")])
    assert api.data_requests == []


def test_a_curve_with_no_recipe_of_the_users_is_built_by_helixios_own(api, desk, today):
    quote_curve(api, "JPY")
    source = CustomApiSource(api.url, desk)
    assert "JPY" not in [r.key for r in source.mapping.answerable_recipes()]
    market = hlx.MarketContext(MON).with_data_source(source).fetch([("discount", "JPY")])
    assert market.discount_factor("JPY", D(2031, 11, 17)) < 1.0


# recording and cache


def test_a_cached_fetch_works_with_the_server_gone(api, desk, today):
    quote_curve(api, "USD")
    api.quote("eurusd", 1.0841, MON)
    source = CustomApiSource(api.url, desk)
    keys = [("discount", "USD"), ("fx", "EUR/USD")]
    live = hlx.MarketContext(MON).with_data_source(source).fetch(keys)
    api.stop()

    assert source.cache.provider == "customapi"
    cache = hlx.MarketContext(MON).with_data_source(source).fetch(keys)
    assert cache.fx_rate("EUR", "USD") == live.fx_rate("EUR", "USD") == pytest.approx(1.0841)
    far = D(2056, 11, 16)
    assert cache.discount_factor("USD", far) == live.discount_factor("USD", far)


def test_a_customapi_recording_will_not_merge_into_a_bloomberg_one(api, desk, today):
    quote_curve(api, "USD")
    source = CustomApiSource(api.url, desk)
    hlx.MarketContext(MON).with_data_source(source).fetch([("discount", "USD")])
    with pytest.raises(RecordingError, match="customapi.*bloomberg|bloomberg.*customapi"):
        Recording().merge(source.cache)


def test_a_failed_fetch_records_nothing(api, desk, today, caplog):
    caplog.set_level(logging.ERROR)
    api.fail_status = 500
    source = CustomApiSource(api.url, desk)
    with pytest.raises(hlx.SourceError):
        hlx.MarketContext(MON).with_data_source(source).fetch([("discount", "USD")])
    assert source.cache.is_empty
