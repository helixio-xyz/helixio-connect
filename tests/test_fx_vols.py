"""FX vol strips: the mapping that states them, and the source that answers a
demanded surface from them.

A vol strip is on helixio's FX vol template for the pair (`EUR-USD-FXVOL`),
which gives the numbers their meaning. The mapping states only where each
number is: one security per `<tenor>:<quote>` locator, usually written as one
pattern over a list of tenors.
"""

import contextlib
import datetime
import math

import helixio as hlx
import pytest

import helixio_connect.bloomberg.source as source_module
from helixio_connect import (
    BloombergSource,
    FakeTransport,
    Mapping,
    MappingError,
    synthetic_transport,
)
from helixio_connect.bloomberg.transport import HistoryRequest, ReferenceRequest

D = datetime.date
MON, TUE = D(2026, 11, 16), D(2026, 11, 17)
QUOTES = ("ATM", "25RR", "25BF", "10RR", "10BF")
CODES = {"ATM": "V", "25RR": "25R", "25BF": "25B", "10RR": "10R", "10BF": "10B"}

PATTERN = """
[strip."EUR-USD-FXVOL"]
scale = 0.01
security = "EURUSD{quote}{tenor} BGN Curncy"
tenors = ["1M", "3M"]
"""

#: (tenor, ATM, 25RR, 25BF, 10RR, 10BF) in vol points.
SMILE = [("1M", 6.0, -0.50, 0.20, -0.95, 0.70), ("3M", 6.1575, -0.59, 0.2175, -1.095, 0.78)]


def ticker(tenor, quote):
    return f"EURUSD{CODES[quote]}{tenor} BGN Curncy"


def filled(day, omit=()):
    fake = FakeTransport()
    for tenor, *values in SMILE:
        for quote, value in zip(QUOTES, values, strict=True):
            if (tenor, quote) not in omit:
                fake.quote(ticker(tenor, quote), value, day)
    return fake


def source(fake, mapping=None, **settings):
    return BloombergSource(
        mapping or Mapping.from_toml(PATTERN, "vols.toml"), transport=fake, **settings
    )


def answered(src, as_of, keys=(("fx_vol", "EUR/USD"),)):
    """What `src` answered for `keys`: the demand it saw and its answer."""
    seen = []

    class Seen:
        def recipes(self, ask):
            return src.recipes(ask)

        def fetch(self, demand, as_of):
            answer = src.fetch(demand, as_of)
            seen.append((demand, answer))
            return answer

    with contextlib.suppress(hlx.SnapshotError):
        hlx.MarketContext(as_of).with_data_source(Seen()).fetch(list(keys))
    assert seen, "helixio asked the source"
    return seen[0]


def vols(data):
    table = data.fx_vols.to_dict()
    return {
        (pair, tenor, quote): (value, observed)
        for pair, tenor, quote, value, observed in zip(
            table["pair"],
            table["tenor"],
            table["quote"],
            table["value"],
            table["observed"],
            strict=True,
        )
    }


#: What an EUR/USD option reads. An FX product's demand names its two curves and
#: not its spot, so a keyed fetch names the spot itself.
OPTION_KEYS = [("discount", "USD"), ("discount", "EUR"), ("fx", "EUR/USD"), ("fx_vol", "EUR/USD")]


@pytest.fixture
def today(monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: TUE)
    return TUE


# the mapping


def test_a_pattern_expands_to_one_pillar_per_tenor_and_quote():
    mapping = Mapping.from_toml(PATTERN, "vols.toml")
    rows = mapping.pillars("EUR-USD-FXVOL")
    assert [row.locator for row in rows] == [f"{t}:{q}" for t in ("1M", "3M") for q in QUOTES]
    assert mapping.pillar("EUR-USD-FXVOL", "3M:25RR").security == "EURUSD25R3M BGN Curncy"
    assert mapping.pillar("EUR-USD-FXVOL", "3M:ATM").security == "EURUSDV3M BGN Curncy"
    assert all(row.scale == 0.01 and row.field == "PX_LAST" for row in rows)
    assert mapping.vol_strip("EUR/USD")[0] == "EUR-USD-FXVOL"
    assert mapping.vol_strip("USD/EUR")[0] == "EUR-USD-FXVOL"
    assert mapping.vol_strip("GBP/USD") is None


def test_an_overlay_replaces_one_pillar_and_keeps_the_pattern(tmp_path):
    base = tmp_path / "base.toml"
    base.write_text(PATTERN, encoding="utf-8")
    desk = tmp_path / "desk.toml"
    desk.write_text(
        '[strip."EUR-USD-FXVOL".pillars]\n"3M:ATM" = "EURUSDV3M CMPN Curncy"\n', encoding="utf-8"
    )
    mapping = Mapping.load([base, desk], shipped=False)
    assert mapping.pillar("EUR-USD-FXVOL", "3M:ATM").security == "EURUSDV3M CMPN Curncy"
    assert mapping.pillar("EUR-USD-FXVOL", "3M:25RR").security == "EURUSD25R3M BGN Curncy"
    assert mapping.pillar("EUR-USD-FXVOL", "3M:ATM").scale == 0.01


def test_explain_shows_an_expanded_pillar():
    lines = Mapping.from_toml(PATTERN, "vols.toml").explain("EUR-USD-FXVOL:3M:25RR")
    held = {line.setting: line for line in lines}
    assert held["security"].value == "EURUSD25R3M BGN Curncy"
    assert (held["scale"].value, held["scale"].source) == (0.01, "vols.toml")


def test_a_locator_is_read_as_the_template_reads_it():
    mapping = Mapping.from_toml(
        '[strip."EUR-USD-FXVOL"]\nscale = 0.01\n\n[strip."EUR-USD-FXVOL".pillars]\n'
        '"3m:atm" = "EURUSDV3M BGN Curncy"\n'
    )
    assert mapping.pillar("EUR-USD-FXVOL", "3M:ATM") is not None


@pytest.mark.parametrize(
    ("text", "said"),
    [
        (PATTERN.replace('"3M"]', '"2Y"]'), "2Y"),
        (PATTERN.replace("EURUSD{quote}{tenor}", "EURUSDV{tenor}"), "lacks {quote}"),
        (PATTERN.replace("EURUSD{quote}{tenor}", "EURUSD{quote}3M"), "lacks {tenor}"),
        (PATTERN.replace('tenors = ["1M", "3M"]', ""), "states no tenors"),
        (PATTERN + '\n[strip."EUR-USD-FXVOL".pillars]\n"1M:ATM" = "X Curncy"\n', "both pillars"),
        (PATTERN.replace("scale = 0.01\n", ""), "no scale"),
        (
            '[strip."EUR-USD-FXVOL"]\nscale = 0.01\n\n[strip."EUR-USD-FXVOL".pillars]\n'
            '"3M:15RR" = "X Curncy"\n',
            "15RR",
        ),
        (
            '[strip."EUR-USD-FXSWAP"]\nscale = 1.0\nquote = "outright"\n'
            'security = "EUR{tenor} Curncy"\ntenors = ["1M"]\n',
            "unknown entry 'security'",
        ),
    ],
)
def test_an_invalid_vol_strip_is_refused_naming_the_file(text, said):
    with pytest.raises(MappingError, match="vols.toml") as refused:
        Mapping.from_toml(text, "vols.toml")
    assert said in str(refused.value)


# the shipped mapping


def test_the_shipped_three_month_pillars_are_the_five_bgn_tickers():
    mapping = Mapping.load()
    assert [mapping.pillar("EUR-USD-FXVOL", f"3M:{q}").security for q in QUOTES] == [
        "EURUSDV3M BGN Curncy",
        "EURUSD25R3M BGN Curncy",
        "EURUSD25B3M BGN Curncy",
        "EURUSD10R3M BGN Curncy",
        "EURUSD10B3M BGN Curncy",
    ]
    tenors = {row.locator.split(":")[0] for row in mapping.pillars("EUR-USD-FXVOL")}
    assert tenors == {"1W", "2W", "1M", "2M", "3M", "6M", "9M", "1Y"}
    assert mapping.pillar("EUR-USD-FXVOL", "1Y:ATM").security == "EURUSDV1Y BGN Curncy"


# the source


def test_a_demanded_surface_is_answered_in_decimals_stamped_today(today):
    fake = filled(today)
    demand, data = answered(source(fake), today)
    assert demand.fx_vols == ["EUR/USD"]
    got = vols(data)
    assert len(got) == 10
    assert got[("EUR/USD", "3M", "ATM")] == (pytest.approx(0.061575, abs=1e-15), today)
    assert got[("EUR/USD", "3M", "25RR")][0] == pytest.approx(-0.0059, abs=1e-15)
    references = [r for r in fake.requests if isinstance(r, ReferenceRequest)]
    assert len(references) == 1 and not any(isinstance(r, HistoryRequest) for r in fake.requests)


def test_a_past_date_reads_that_dates_close():
    fake = filled(MON)
    _, data = answered(source(fake), MON)
    assert vols(data)[("EUR/USD", "3M", "ATM")] == (pytest.approx(0.061575, abs=1e-15), MON)
    assert not any(isinstance(r, ReferenceRequest) for r in fake.requests)


def test_a_missing_quote_is_left_out_and_logged_and_the_rest_kept(today, caplog):
    with caplog.at_level("WARNING"):
        _, data = answered(source(filled(today, omit={("1M", "10RR")}), incomplete="warn"), today)
    got = vols(data)
    assert ("EUR/USD", "1M", "10RR") not in got and len(got) == 9
    assert "EURUSD10R1M BGN Curncy" in caplog.text


def test_a_pair_with_no_strip_sends_no_request(today):
    fake = filled(today)
    src = source(fake)
    demand = hlx.MarketContext(today).demand_of([("fx_vol", "EUR/USD")])
    empty = BloombergSource(Mapping.from_toml("", "empty.toml"), transport=fake)
    data = empty.fetch(demand, today)
    assert vols(data) == {} and fake.requests == []
    assert vols(src.fetch(demand, today))


def test_a_fetched_market_holds_the_surface(today):
    market = hlx.MarketContext(today).with_data_source(source(filled(today)))
    fetched = market.fetch([("fx_vol", "EUR/USD")])
    surface = fetched.fx_vols("EUR", "USD")
    assert len(surface.expiries()) == 2
    assert surface.smile(surface.expiries()[1]).quotes() == ["10P", "25P", "ATM", "25C", "10C"]


# verification, offline


def verify_script():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "verify_mapping.py"
    spec = importlib.util.spec_from_file_location("verify_mapping", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_verification_passes_the_atm_vols_and_reports_unchecked_dates(today):
    verify = verify_script()
    checked = verify.check_vols(Mapping.from_toml(PATTERN, "vols.toml"), filled(today), today)
    assert [(key, status) for _, key, status, _ in checked] == [
        ("EUR-USD-FXVOL:1M:ATM", "ok"),
        ("EUR-USD-FXVOL:3M:ATM", "ok"),
    ]
    assert checked[1][3] == "dates not checked: no field reported an expiry"


def test_verification_catches_a_vol_scale_left_at_one(today):
    verify = verify_script()
    mapping = Mapping.from_toml(PATTERN.replace("scale = 0.01", "scale = 1.0"), "vols.toml")
    statuses = {
        key: status for _, key, status, _ in verify.check_vols(mapping, filled(today), today)
    }
    assert "outside" in statuses["EUR-USD-FXVOL:3M:ATM"]


def test_verification_compares_a_reported_expiry_with_the_template(today):
    verify = verify_script()
    mapping = Mapping.from_toml(PATTERN, "vols.toml")
    # Traded 17 November: spot 19 November, delivery 19 February, expiry 17 February.
    agrees = filled(today).set_reference(ticker("3M", "ATM"), "OPT_EXPIRE_DT", D(2027, 2, 17))
    assert verify.check_vols(mapping, agrees, today)[1][3] == "3M expiry agrees (OPT_EXPIRE_DT)"
    differs = filled(today).set_reference(ticker("3M", "ATM"), "OPT_EXPIRE_DT", D(2027, 2, 18))
    assert verify.check_vols(mapping, differs, today)[1][3] == (
        "3M expiry differs: Bloomberg 2027-02-18, template 2027-02-17 (OPT_EXPIRE_DT)"
    )


# recordings


def test_a_cached_surface_gives_the_same_price(monkeypatch):
    day = D(2026, 11, 18)
    monkeypatch.setattr(source_module, "_today", lambda: day)
    live = BloombergSource(transport=synthetic_transport(day))
    option = hlx.products.fx_option(
        "EUR",
        "USD",
        base_amount=1_000_000.0,
        kind="call",
        expiry=D(2027, 2, 18),
        value_date=D(2027, 2, 22),
        strike=1.0,
    )
    book = hlx.Book().add("OPT", option, 1.0)
    first = hlx.MarketContext(day).with_data_source(live).fetch(book)
    live.transport.requests.clear()
    again = hlx.MarketContext(day).with_data_source(live).fetch(book)
    assert not live.transport.requests
    assert again.fx_vols("EUR", "USD").expiries() == first.fx_vols("EUR", "USD").expiries()
    assert option.npv(again) == pytest.approx(option.npv(first), abs=1e-9)


# no terminal


def test_an_option_is_valued_on_the_synthetic_transport():
    day = D(2026, 11, 18)
    src = BloombergSource(transport=synthetic_transport(day))
    option = hlx.products.fx_option(
        "EUR",
        "USD",
        base_amount=1_000_000.0,
        kind="call",
        expiry=D(2027, 2, 18),
        value_date=D(2027, 2, 22),
        strike=1.0,
    )
    book = hlx.Book().add("OPT", option, 1.0)
    # The book alone: its demand names the curves, the spot and the surface.
    market = hlx.MarketContext(day).with_data_source(src).fetch(book)
    assert market.fx_vols("EUR", "USD").expiries()
    value = option.npv(market)
    assert math.isfinite(value) and value > 0.0
    book.attach_market(market)
    report = book.report([hlx.risk.NPV, hlx.risk.fx.FX_VEGA]).to_dict()
    vega = dict(zip(report["measure"], report["value"], strict=True))["FX_VEGA"]
    assert vega > 0.0
