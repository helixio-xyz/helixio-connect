"""Government benchmarks by issuer and tenor, on the fake transport. Synthetic inputs."""

import datetime
import logging

import pytest
from test_em_sovereigns import base
from test_securities import ask, source

import helixio_connect.bloomberg.source as source_module
from helixio_connect import FakeTransport, MappingError
from helixio_connect.bloomberg.transport import BulkRequest

D = datetime.date
FRIDAY = D(2026, 11, 20)
CURVE, FIELD = "YCGT0090 Index", "CURVE_TENOR_RATES"

MEMBERS = {
    D(2026, 11, 20): {
        "1Y": "TEST0 Corp",
        "5Y": "TEST1 Corp",
        "10Y": "TEST4 Corp",
        "15Y": "TEST12 Corp",
    },
    D(2026, 5, 15): {"2Y": "TEST6 Corp", "10Y": "TEST10 Corp", "15Y": "TEST11 Corp"},
    D(2026, 5, 20): {"2Y": "TEST6 Corp", "10Y": "TEST10 Corp", "15Y": "TEST11 Corp"},
    D(2025, 5, 20): {
        "2Y": "TEST5 Corp",
        "5Y": "TEST7 Corp",
        "10Y": "TEST8 Corp",
        "15Y": "TEST9 Corp",
    },
}

BENCHMARK = base(
    ID_ISIN="XS0000000020",
    SECURITY_DES="Synthetic bond",
    CRNCY="ZAR",
    CPN=5.0,
    CPN_FREQ=2,
    DAY_CNT_DES="ACT/365",
    INT_ACC_DT=D(2013, 7, 31),
    ISSUE_DT=D(2013, 9, 20),
    FIRST_CPN_DT=D(2014, 1, 31),
    MATURITY=D(2037, 1, 31),
    DAYS_TO_SETTLE=3,
    CALC_TYP=368,
    CALC_TYP_DES="S AFRICA EX-DIV BD",
)


def curve(fake: FakeTransport) -> FakeTransport:
    """`fake` answering the curve's members on each date of `MEMBERS`."""
    for day, held in MEMBERS.items():
        rows = [{"Tenor": tenor, "Tenor Ticker": ticker} for tenor, ticker in held.items()]
        fake.set_bulk(CURVE, FIELD, rows, {"CURVE_DATE": day.strftime("%Y%m%d")})
    return fake


@pytest.fixture
def today(monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: FRIDAY)


def test_the_10y_sagb_today_is_r2037_under_its_isin(today):
    fake = curve(FakeTransport())
    for field, value in BENCHMARK.items():
        fake.set_reference("TEST4 Corp", field, value)
    specs = source(fake).securities(ask(["ZAR-GOVT-10Y"]))
    assert specs["ZAR-GOVT-10Y"].identifier == "XS0000000020"


def test_a_benchmark_resolves_on_the_curve_of_its_own_date(today):
    src = source(curve(FakeTransport()))
    assert src.benchmark_members("ZAR", D(2025, 5, 20))[1]["10Y"] == "TEST8 Corp"
    assert src.benchmark_members("ZAR", D(2026, 5, 20))[1]["10Y"] == "TEST10 Corp"
    assert src.benchmark_members("ZAR")[1]["10Y"] == "TEST4 Corp"
    assert src.benchmark_members("ZAR", D(2026, 5, 20))[1]["2Y"] == "TEST6 Corp"


def test_a_tenor_the_curve_does_not_hold_is_refused_listing_the_ones_it_does(today, caplog):
    src = source(curve(FakeTransport()))
    with caplog.at_level(logging.WARNING):
        assert "ZAR-GOVT-2Y" not in src.securities(ask(["ZAR-GOVT-2Y"]))
    warned = caplog.text
    assert "ZAR-GOVT-2Y on 2026-11-20" in warned
    assert "1Y, 5Y, 10Y, 15Y" in warned
    assert "not answered with the nearest tenor" in warned


def test_a_weekend_is_read_on_the_business_day_before(today):
    fake = curve(FakeTransport())
    day, held = source(fake).benchmark_members("ZAR", D(2026, 5, 17))
    assert day == D(2026, 5, 15)
    assert held["10Y"] == "TEST10 Corp"
    asked = [r for r in fake.requests if isinstance(r, BulkRequest)]
    assert asked[-1].overrides == (("CURVE_DATE", "20260515"),)


def test_a_member_the_mapping_cannot_book_is_a_named_gap(today, caplog):
    fake = curve(FakeTransport())
    for field, value in {**BENCHMARK, "CALC_TYP": 9999, "CALC_TYP_DES": "UNHEARD OF"}.items():
        fake.set_reference("TEST4 Corp", field, value)
    with caplog.at_level(logging.WARNING):
        assert "ZAR-GOVT-10Y" not in source(fake).securities(ask(["ZAR-GOVT-10Y"]))
    assert "ZAR-GOVT-10Y" in caplog.text and "TEST4 Corp" in caplog.text


def test_an_issuer_with_no_benchmark_table_is_refused_by_name(today, caplog):
    src = source(curve(FakeTransport()))
    with caplog.at_level(logging.WARNING):
        assert src.securities(ask(["TRY-GOVT-10Y"])) == {}
    assert "no [benchmarks.TRY] table" in caplog.text
    with pytest.raises(MappingError, match="the issuers with one are ZAR"):
        src.benchmark_members("TRY")


def test_the_cache_reuses_the_resolution_with_no_terminal(today):
    live = source(curve(FakeTransport()))
    _, held = live.benchmark_members("ZAR", FRIDAY)
    live.transport.requests.clear()
    assert live.benchmark_members("ZAR", FRIDAY) == (FRIDAY, held)
    assert not live.transport.requests


class dated_ask(ask):  # noqa: N801 - reads as a call
    """The ask helixio makes for reference data alone on a dated market: no
    quotes wanted, and the market's date for a name that moves."""

    def __init__(self, ids, names_as_of):
        super().__init__(ids)
        self.names_as_of = names_as_of


def bulk_dates(fake: FakeTransport) -> list[str]:
    return [dict(r.overrides)["CURVE_DATE"] for r in fake.requests if isinstance(r, BulkRequest)]


def test_a_name_asked_with_no_quotes_is_read_on_the_markets_date(today):
    """`market.bond("ZAR-GOVT-10Y")` asks for reference data alone. The 10Y of
    The earlier curve has a different member."""
    fake = curve(FakeTransport())
    for field, value in BENCHMARK.items():
        fake.set_reference("TEST8 Corp", field, value)
    specs = source(fake).securities(dated_ask(["ZAR-GOVT-10Y"], D(2025, 5, 20)))
    assert bulk_dates(fake) == ["20250520"]
    assert list(specs) == ["ZAR-GOVT-10Y"]


def test_an_ask_that_states_no_date_reads_the_name_today(today):
    """A helixio before `names_as_of` states no date with reference data."""
    fake = curve(FakeTransport())
    source(fake).securities(ask(["ZAR-GOVT-10Y"]))
    assert bulk_dates(fake) == ["20261120"]


def test_the_cache_reuses_a_name_asked_with_no_quotes(today):
    fake = curve(FakeTransport())
    for field, value in BENCHMARK.items():
        fake.set_reference("TEST4 Corp", field, value)
    live = source(fake)
    asked = dated_ask(["ZAR-GOVT-10Y"], FRIDAY)
    answered = live.securities(asked)
    live.transport.requests.clear()
    again = live.securities(asked)
    assert not fake.requests
    assert again["ZAR-GOVT-10Y"].identifier == answered["ZAR-GOVT-10Y"].identifier == "XS0000000020"


def test_a_recording_keeps_the_members_the_terminal_stamps_with_a_time_zone(today, caplog):
    """A recording cannot store a time zone in the UTC Last Update column. It leaves
    that column out, says so once, and still caches the members."""
    stamp = datetime.datetime(2026, 11, 20, 15, 0, tzinfo=datetime.UTC)
    fake = FakeTransport()
    rows = [
        {"Tenor": tenor, "Tenor Ticker": ticker, "Mid Yield": 9.0, "Last Update": stamp}
        for tenor, ticker in MEMBERS[FRIDAY].items()
    ]
    fake.set_bulk(CURVE, FIELD, rows, {"CURVE_DATE": "20261120"})
    live = source(fake)
    with caplog.at_level(logging.WARNING):
        _, held = live.benchmark_members("ZAR", FRIDAY)
    assert caplog.text.count("a time with a time zone under Last Update") == 1
    live.transport.requests.clear()
    assert live.benchmark_members("ZAR", FRIDAY) == (FRIDAY, held)
    assert not live.transport.requests
    assert held["10Y"] == "TEST4 Corp"


@pytest.mark.parametrize(
    ("overlay", "names"),
    [
        ('[benchmarks.ZAR]\nfield = "X"\n', "names no curve"),
        ('[benchmarks.za]\ncurve = "X Index"\n', "three-letter currency code"),
        ('[benchmarks.ZAR]\ncurve = "X Index"\ncolour = "blue"\n', "unknown entry 'colour'"),
        ('[benchmarks.ZAR]\ncurve = "X Index"\ngeneric = "GTZAR10Y Govt"\n', "{tenor}"),
        ('[benchmarks.ZAR]\ncurve = "X Index"\ncalendar = "NOWHERE"\n', "not a calendar"),
    ],
)
def test_a_benchmark_table_helixio_cannot_read_is_refused(overlay, names):
    with pytest.raises(MappingError, match=names):
        source(FakeTransport(), overlay)
