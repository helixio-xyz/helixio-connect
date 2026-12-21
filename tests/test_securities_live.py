"""Securities against a live Terminal. Skipped unless HELIXIO_CONNECT_LIVE=1."""

import datetime

import helixio as hlx
import pytest

from helixio_connect import BloombergSource, Mapping, XbbgTransport
from helixio_connect.bloomberg.mapping import upcoming_contracts

pytestmark = pytest.mark.live

UST = "US91282CJJ18"  # US Treasury 4 1/2 11/15/33
FIX_TO_FLOAT = "AM201524 Corp"  # a 1010 bank bond, switching to floating in 2047
#: The bond fields only a fixed-to-floating bond answers.
SWITCH_FIELDS = ("switch_date", "floating_index", "floating_margin")
EQUITY = "AAPL US"


def previous_weekday(day):
    day -= datetime.timedelta(days=1)
    while day.weekday() >= 5:
        day -= datetime.timedelta(days=1)
    return day


@pytest.fixture(autouse=True)
def no_default_source():
    yield
    hlx.set_data_source(None)


@pytest.fixture(scope="module")
def carrying(tmp_path_factory):
    """The shipped mapping with deposit prints carried up to three business
    days: a market dated the previous business day builds its USD curve
    before that day's SOFR is published, the next New York morning."""
    overlay = tmp_path_factory.mktemp("overlay") / "carry.toml"
    overlay.write_text("[rules]\ndeposit_carry_days = 3\n", encoding="utf-8")
    return Mapping.load(overlay)


def test_live_every_recorded_bond_field_returns_a_value_for_a_government_bond():
    mapping = Mapping.load()
    fields = {k: v for k, v in mapping.table("bond_fields").items() if k not in SWITCH_FIELDS}
    rows = XbbgTransport().reference([f"/isin/{UST}"], list(fields.values()))
    answered = {r.field for r in rows}
    assert {name for name, mnemonic in fields.items() if mnemonic not in answered} == set()


def test_live_a_fixed_to_floating_bond_answers_its_switch_fields():
    fields = Mapping.load().table("bond_fields")
    rows = XbbgTransport().reference([FIX_TO_FLOAT], [fields[name] for name in SWITCH_FIELDS])
    answered = {r.field for r in rows}
    assert {name for name in SWITCH_FIELDS if fields[name] not in answered} == set()


def test_live_every_equity_reference_column_returns_a_value():
    mapping = Mapping.load()
    columns = mapping.table("equity_reference")
    security = mapping.equity(EQUITY).security
    rows = XbbgTransport().reference([security], list(columns.values()))
    answered = {r.field for r in rows}
    assert {name for name, mnemonic in columns.items() if mnemonic not in answered} == set()


def test_live_an_isin_a_figi_and_a_ticker_reach_the_same_bond():
    src = BloombergSource()
    by_isin = hlx.MarketContext().with_securities_from([UST], src).security(UST)
    assert by_isin.identifier == UST and by_isin.currency == "USD"
    assert by_isin.coupon == pytest.approx(0.045)
    figi = next(a for a in by_isin.aliases if a.startswith("BBG"))
    for asked in (figi, "T 4.5 11/15/33"):
        spec = hlx.MarketContext().with_securities_from([asked], src).security(asked)
        assert spec.identifier == UST, asked


def test_live_an_equity_option_book_values_for_the_previous_business_day(carrying):
    as_of = previous_weekday(datetime.date.today())
    market = (
        hlx.MarketContext(as_of)
        .with_equity_vols(EQUITY, hlx.vols.FutureOptionVolSurface.flat(as_of, 0.25))
        .with_data_source(BloombergSource(carrying))
    )
    (close,) = XbbgTransport().history([f"{EQUITY} Equity"], ["PX_LAST"], as_of, as_of)
    option = hlx.products.equity_option(
        EQUITY,
        "USD",
        strike=round(close.value),
        expiry=as_of + datetime.timedelta(days=182),
        kind="call",
        quantity=1.0,
    )
    book = hlx.Book().add("OPT-1", option, 1.0)
    book.attach_market(market)
    assert 0.0 < book.npv() < close.value
    report = book.last_fetch().to_dict()
    assert set(report["status"]) == {"answered"}
    assert ("equity_spot", EQUITY) in set(zip(report["family"], report["key"], strict=True))
    assert book.market_context().equity_spot(EQUITY) == close.value


def test_live_a_one_bond_book_values_to_its_quote_for_the_previous_business_day(carrying):
    as_of = previous_weekday(datetime.date.today())
    src = BloombergSource(carrying)
    built = (
        hlx.MarketContext(as_of)
        .with_data_source(src)
        .fetch([("bond_quote", UST), ("discount", "USD")])
    )
    assert built.has("security", UST) and built.has("security-spread", UST)
    assert set(built.last_fetch()["status"]) == {"answered"}
    clean, measure = built.bond_quote(UST)
    (close,) = XbbgTransport().history([f"/isin/{UST}"], ["PX_LAST"], as_of, as_of)
    assert (clean, measure) == (close.value, "clean")

    bond = built.security(UST).to_bond()
    on_quote = hlx.products.callable_bond(bond, [], security_spread=UST)
    book = hlx.Book().add("BOND-1", on_quote, 1.0).attach_market(built)
    dirty = clean + bond.accrued(bond.settlement_date(as_of))
    assert book.npv() == pytest.approx(dirty, abs=1e-6)


def test_live_filling_a_security_today_brings_its_quote_in_one_request():
    today = datetime.date.today()
    src = BloombergSource()
    with_curve = hlx.MarketContext(today).with_data_source(src).fetch([("discount", "USD")])
    filled = with_curve.with_securities_from([UST])
    assert filled.has("security", UST) and filled.has("security-spread", UST)
    value, measure = filled.bond_quote(UST)
    assert measure == "clean" and 50.0 < value < 150.0


def test_live_a_listed_future_price_is_fetched():
    as_of = previous_weekday(datetime.date.today())
    contract = upcoming_contracts("CBOT-ZN", as_of)[0]
    built = (
        hlx.MarketContext(as_of)
        .with_data_source(BloombergSource())
        .fetch([("future_price", contract)])
    )
    assert built.has("future_price", contract)


def test_live_a_floating_rate_note_is_refused(caplog):
    # US Treasury floating-rate notes: found through Bloomberg's own floater flag.
    transport = XbbgTransport()
    rows = transport.reference(["TF 0 10/31/27 Govt", "TF 0 01/31/28 Govt"], ["ID_ISIN", "FLOATER"])
    floaters = {r.security for r in rows if r.field == "FLOATER" and r.value}
    isins = [r.value for r in rows if r.field == "ID_ISIN" and r.security in floaters]
    if not isins:
        pytest.skip("no US Treasury floater found under the tickers tried")
    with caplog.at_level("WARNING"), pytest.raises(hlx.SnapshotError):
        hlx.MarketContext().with_securities_from(isins[:1], BloombergSource())
    assert "is floating-rate" in caplog.text


# Two EUR bullets, one EUR par call and three USD make-whole bonds with par calls.
SAMPLE_BONDS = {
    "XS1992927902": None,  # BP 1.231 2031, EUR bullet
    "XS3386742285": None,  # VW 4 2030, EUR bullet
    "XS1203860934": datetime.date(2044, 12, 13),  # BAT 2 2045, EUR par call
    "US037833EQ92": datetime.date(2052, 2, 8),  # AAPL 3.95 2052
    "US00206RNB41": datetime.date(2032, 9, 1),  # AT&T 4.55 2032
    "US037833CR93": datetime.date(2027, 2, 11),  # AAPL 3.2 2027
}


def test_live_every_sample_bond_reads_from_its_bloomberg_price_alone(carrying):
    import math

    as_of = previous_weekday(datetime.date.today())
    market = hlx.MarketContext(as_of).with_data_source(BloombergSource(carrying))
    bonds = market.bonds(list(SAMPLE_BONDS))
    for bond, (isin, call) in zip(bonds, SAMPLE_BONDS.items(), strict=True):
        assert bond.identifier == isin
        assert bond.call_date == call, isin
        readings = [bond.clean, bond.dirty, bond.yield_(), bond.z_spread(), bond.dv01()]
        assert all(math.isfinite(r) for r in readings), (isin, readings)
        assert 20.0 < bond.clean < 150.0 and bond.dv01() > 0.0, isin
        worst_date, worst = bond.yield_to_worst()
        assert worst <= bond.yield_() + 1e-12, isin
        if call is not None:
            assert math.isfinite(bond.yield_to_call()), isin
    table = hlx.bonds.readings(bonds)
    assert table.to_dict()["id"] == list(SAMPLE_BONDS)


# The test requests spreads for comparison. Production uses the price alone.
SWAP_SPREAD_FIELDS = {"i_spread": "YAS_ISPREAD", "asset_swap_spread": "ASSET_SWAP_SPD_MID"}
SWAP_SPREAD_TOLERANCE_BP = 1.5
# A bond in its final coupon period: Bloomberg's yield there was 2.3bp above
# helixio's at the same price (its money-market convention for the last
# period, by our reading), and its six-month swap rate 1.4bp below; the
# I-spread residual was -3.6bp.
FINAL_PERIOD_TOLERANCE_BP = {"US037833CR93": 5.0}


def test_live_swap_spreads_agree_with_bloombergs_at_the_same_price():
    # Today, not the previous close: Bloomberg's YAS spreads are on its live
    # swap curve, and a day's move in swap rates is several basis points.
    market = hlx.MarketContext(datetime.date.today()).with_data_source(BloombergSource())
    bonds = market.bonds(list(SAMPLE_BONDS))
    fields = ["PX_MID", *SWAP_SPREAD_FIELDS.values()]
    quoted: dict[str, dict] = {}
    for row in XbbgTransport().reference([f"/isin/{i}" for i in SAMPLE_BONDS], fields):
        quoted.setdefault(row.security, {})[row.field] = row.value
    residuals = {}
    for bond, isin in zip(bonds, SAMPLE_BONDS, strict=True):
        theirs = quoted[f"/isin/{isin}"]
        at_mid = bond.with_price(theirs["PX_MID"])
        for reading, field in SWAP_SPREAD_FIELDS.items():
            ours = getattr(at_mid, reading)() * 10_000.0
            residuals[(isin, reading)] = ours - float(theirs[field])
    print({k: round(v, 2) for k, v in residuals.items()})
    outside = {
        key: residual
        for key, residual in residuals.items()
        if abs(residual) > FINAL_PERIOD_TOLERANCE_BP.get(key[0], SWAP_SPREAD_TOLERANCE_BP)
    }
    assert not outside, outside


# --- emerging-market sovereigns ------------------------------------------------


def _verify_mapping():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "verify_mapping.py"
    spec = importlib.util.spec_from_file_location("verify_mapping", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_live_every_em_sovereign_reprices_bloombergs_yield():
    """One of each convention the EM tables translate: TURKGB in TRY and USD,
    TURKEY, EGYPT and SOAF eurobonds, SAGBs (one in its final coupon period,
    R2048 dated from its cash flows), an EGYTB and an NGOMOB bill. A bond
    Bloomberg holds no price for today is unpriced, not failed."""
    verify = _verify_mapping()
    isins = [isin for isin, _ in verify.EM_BONDS]
    results = dict(verify.check_bonds(Mapping.load(), XbbgTransport(), isins))
    failed = {i: s for i, s in results.items() if s not in (verify.OK, verify.UNPRICED)}
    assert not failed, failed


def test_live_a_turkish_floater_is_still_refused(caplog):
    with caplog.at_level("WARNING"):
        specs = BloombergSource(Mapping.load(), transport=XbbgTransport()).securities(
            type("Ask", (), {"ids": ["TRT090130T12"], "quotes_as_of": None})()
        )
    assert specs == {}
    assert "is floating-rate" in caplog.text
