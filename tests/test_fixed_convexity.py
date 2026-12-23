"""Convexity for a futures strip of fixed pillars: from a field, from a
model, or none, which is said once."""

import datetime
import logging
from types import SimpleNamespace

import helixio as hlx
import pytest
from support import terminal

import helixio_connect.bloomberg.source as source_module
from helixio_connect import BloombergSource, CustomApiSource, FakeTransport, Mapping, MappingError
from helixio_connect.bloomberg import generic
from helixio_connect.bloomberg.engine import Engine, Run

D = datetime.date
MON, FRI = D(2026, 11, 16), D(2026, 11, 13)
TEMPLATE = "USD-SOFR-3M-FUT"


def strip(settings="", locators=("2027-06", "2027-09")):
    pillars = "\n".join(f'"{loc}" = "fut_{loc}"' for loc in locators)
    return (
        f'[strip."{TEMPLATE}"]\nscale = 1.0\nfield = "close"\ndate_field = "asof"\n{settings}\n'
        f'[strip."{TEMPLATE}".pillars]\n{pillars}\n'
    )


def demand():
    return SimpleNamespace(
        strips={"template": [TEMPLATE]},
        fx=[],
        equity_spots=[],
        future_prices=[],
        credit=[],
        bond_quotes=[],
        fixings={"series": [], "date": []},
        fx_vols=(),
    )


def quoted(*locators, day=MON, convexity=None):
    fake = FakeTransport()
    for loc in locators:
        fake.quote(f"fut_{loc}", 96.5, day, field="close").set_reference(f"fut_{loc}", "asof", day)
        if convexity is not None:
            fake.set_reference(f"fut_{loc}", "conv", convexity)
    return fake


def answer(mapping, fake, as_of=MON, today=MON):
    pieces = Engine(mapping).pieces(demand(), as_of, Run(today, fake))
    ((template, _, entries),) = pieces["strips"]
    assert template == TEMPLATE
    return dict((e[0], e[1:]) for e in entries)


# loading


def test_convexity_settings_load_on_a_fixed_futures_strip():
    text = strip(
        'convexity_field = "conv"\nconvexity_model = { sigma = 0.02, mean_reversion = 0.05 }'
    )
    row = Mapping.from_toml(text).pillar(TEMPLATE, "2027-06")
    assert row.convexity_field == "conv" and row.convexity_scale == pytest.approx(1e-4)
    assert row.convexity_model == (0.02, 0.05)


def test_convexity_settings_reach_a_fixed_strip_from_its_family_defaults():
    text = '[defaults."rate future"]\nconvexity_model = { sigma = 0.01, mean_reversion = 0.02 }\n'
    row = Mapping.from_toml(text + strip()).pillar(TEMPLATE, "2027-06")
    assert row.convexity_model == (0.01, 0.02)


@pytest.mark.parametrize(
    "setting", ["count = 4", 'contract_field = "c"', 'follows = "USD-SOFR-MeetingOIS"']
)
def test_a_generic_only_setting_is_still_refused_on_a_fixed_strip(setting):
    name = setting.split(" =")[0]
    with pytest.raises(MappingError, match=f"strip {TEMPLATE}: {name} is stated .* no generic"):
        Mapping.from_toml(strip(setting))


# the adjustment


def test_the_adjustment_is_read_from_the_field_on_the_pillars_own_security():
    mapping = Mapping.from_toml(strip('convexity_field = "conv"'))
    fake = quoted("2027-06", "2027-09", convexity=2.0)
    assert answer(mapping, fake) == {
        "2027-06": (96.5, pytest.approx(0.0002)),
        "2027-09": (96.5, pytest.approx(0.0002)),
    }
    assert len(fake.requests) == 1, "today the field rides in the price request"


def test_on_a_past_date_the_field_is_read_in_one_reference_request():
    mapping = Mapping.from_toml(strip('convexity_field = "conv"'))
    fake = quoted("2027-06", "2027-09", day=FRI, convexity=2.0)
    assert answer(mapping, fake, as_of=FRI)["2027-06"] == (96.5, pytest.approx(0.0002))
    kinds = sorted(type(r).__name__ for r in fake.requests)
    assert kinds == ["HistoryRequest", "ReferenceRequest"]


@pytest.mark.parametrize("locator", ["2027-06", "JUN27"])
def test_without_a_field_the_model_gives_the_adjustment(locator, caplog):
    model = (0.02, 0.05)
    mapping = Mapping.from_toml(
        strip("convexity_model = { sigma = 0.02, mean_reversion = 0.05 }", (locator,))
    )
    got = answer(mapping, quoted(locator))
    start, end = generic.contract_period(TEMPLATE, locator)
    expected = generic.hull_white(model, start, end, MON, 96.5)
    assert expected > 0 and got[locator] == (96.5, pytest.approx(expected))
    assert "Hull-White adjustment" in caplog.text and "Bloomberg" not in caplog.text


def test_the_field_wins_over_the_model_where_the_security_reports_one():
    text = strip(
        'convexity_field = "conv"\nconvexity_model = { sigma = 0.02, mean_reversion = 0.05 }'
    )
    assert answer(Mapping.from_toml(text), quoted("2027-06", "2027-09", convexity=3.0))[
        "2027-06"
    ] == (96.5, pytest.approx(0.0003))


def test_a_locator_naming_no_contract_month_gets_no_model(caplog):
    mapping = Mapping.from_toml(
        strip("convexity_model = { sigma = 0.02, mean_reversion = 0.05 }", ("SEP27 - DEC27",))
    )
    got = answer(mapping, quoted("SEP27 - DEC27"))
    assert got == {"SEP27 - DEC27": (96.5,)}
    assert "names no contract month" in caplog.text


# no adjustment


def test_a_strip_with_neither_is_answered_flat_and_warned_once(caplog, monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: MON)
    caplog.set_level(logging.WARNING)
    source = BloombergSource(
        Mapping.from_toml(strip(), "desk.toml"), transport=quoted("2027-06", "2027-09")
    )
    for _ in range(3):
        data = source.fetch(demand(), MON)
    convexity = data.strips.to_dict()["convexity"]
    assert len(convexity) == 2 and all(c != c for c in convexity), "no adjustment: NaN"
    flat = [r for r in caplog.records if "carry no convexity adjustment" in r.getMessage()]
    assert len(flat) == 1
    assert "2027-06, 2027-09" in flat[0].getMessage() and "zero" in flat[0].getMessage()


def test_the_shipped_mapping_warns_of_no_flat_futures(caplog, monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: MON)
    caplog.set_level(logging.WARNING)
    source = BloombergSource(transport=terminal(MON))
    hlx.MarketContext(MON).with_data_source(source).fetch([("discount", "USD")])
    assert "carry no convexity adjustment" not in caplog.text


# --- through the market data API -----------------------------------------------------------


def test_a_customapi_fixed_strip_reads_its_convexity_from_the_server(api, monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: MON)
    for loc in ("2027-06", "2027-09"):
        api.quote(f"fut_{loc}", 96.5, MON)
        api.reference[(f"fut_{loc}", "conv")] = 2.0
    source = CustomApiSource(
        api.url, Mapping.from_toml(strip('convexity_field = "conv"'), "d.toml")
    )
    data = source.fetch(demand(), MON)
    assert data.strips.to_dict()["convexity"] == [pytest.approx(0.0002)] * 2
    ((_, params),) = api.data_requests
    assert set(params["fields"].split(",")) == {"close", "asof", "conv"}


def test_a_customapi_warning_names_the_id_not_a_vendor(api, monkeypatch, caplog):
    monkeypatch.setattr(source_module, "_today", lambda: MON)
    caplog.set_level(logging.WARNING)
    api.quote("fut_2027-06", 96.5, MON)
    source = CustomApiSource(api.url, Mapping.from_toml(strip(), "d.toml"), incomplete="warn")
    source.fetch(demand(), MON)
    message = "security fut_2027-09 returned no value; USD-SOFR-3M-FUT:2027-09 is left out"
    assert message in caplog.text and "Bloomberg" not in caplog.text
