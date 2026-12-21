"""Emerging-market sovereigns through the source, on the fake transport. Synthetic inputs."""

import datetime

import helixio as hlx
import pytest
from test_securities import ask, flat_usd, list_bond, source

import helixio_connect.bloomberg.source as source_module
from helixio_connect import FakeTransport, Mapping, MappingError
from helixio_connect.bloomberg.transport import BulkRequest

D = datetime.date
FRIDAY = D(2026, 11, 20)


def book(fields, identifier=None, bulk=None):
    """The specification the shipped mapping states for `fields`, or `None`."""
    identifier = identifier or fields["ID_ISIN"]
    route = f"/isin/{identifier}"
    fake = list_bond(FakeTransport(), fields, routes=(route,))
    for field, rows in (bulk or {}).items():
        fake.set_bulk(route, field, rows)
    return source(fake).securities(ask([identifier])).get(identifier), fake


def base(**fields):
    return {
        "ID_BB_GLOBAL": "BBG000000000",
        "REDEMP_VAL": 100.0,
        "CALLABLE": False,
        "FLOATER": False,
        "INFLATION_LINKED_INDICATOR": False,
        "SINKABLE": False,
        "DAYS_TO_SETTLE": 1,
        **fields,
    }


# translation tables


def shipped():
    from helixio_connect.bloomberg.mapping import combine, parse, shipped_files

    text = "".join(t for name, t in shipped_files() if name == "securities.toml")
    return Mapping(*combine([parse(text, "securities.toml")]))


def test_the_em_calc_types_and_day_counts_translate():
    mapping = shipped()
    for code in (368, 990, 1014, 1280):
        assert mapping.calc_type(code) == code
    assert mapping.day_count("ISMA-30/360 NONEOM") == "30E/360"
    assert mapping.day_count("ACT/365") == "ACT/365.FIXED"
    # A SAGB's "ACT/365" is its accrued basis; its coupons are ICMA.
    assert mapping.calc_type_day_count(368, "ACT/365") == "ACT/ACT.ICMA"
    assert mapping.calc_type_day_count(1280, "ISDA ACT/ACT") == "ACT/365.FIXED"
    # A type with no entry falls back to [day_count].
    assert mapping.calc_type_day_count(1, "ACT/365") is None
    assert mapping.coupon_step_days(1014, 2) == 182
    assert mapping.coupon_step_days(1014, 4) == 91
    assert mapping.coupon_step_days(1, 2) is None
    assert mapping.discount_quote_basis(1280) == 365
    assert mapping.discount_quote_basis(990) is None


@pytest.mark.parametrize(
    "overlay, names",
    [
        ('[calc_type_day_count]\n368 = { "ACT/365" = "WHENEVER" }\n', "not a day count"),
        ('[calc_type_day_count]\n368 = "ACT/365"\n', "must be a table"),
        ("[coupon_step_days]\n1014 = { 2 = 0 }\n", "not a number of days"),
        ("[discount_quoted_calc_type]\n1280 = 300\n", "must be 360 or 365"),
    ],
)
def test_a_new_table_entry_helixio_cannot_read_is_refused(overlay, names):
    from helixio_connect.bloomberg.mapping import parse

    with pytest.raises(MappingError, match=names):
        parse(overlay, "desk.toml")


R2030 = base(
    ID_ISIN="XS0000000011",
    SECURITY_DES="Synthetic bond",
    CRNCY="ZAR",
    CPN=6.0,
    CPN_FREQ=2,
    DAY_CNT_DES="ACT/365",
    INT_ACC_DT=D(2013, 7, 31),
    ISSUE_DT=D(2013, 10, 4),
    FIRST_CPN_DT=D(2014, 1, 31),
    MATURITY=D(2030, 1, 31),
    DAYS_TO_SETTLE=3,
    CALC_TYP=368,
    CALC_TYP_DES="S AFRICA EX-DIV BD",
)


def test_a_sagb_pays_a_fixed_half_coupon_and_accrues_on_act_365():
    spec, _ = book(R2030)
    assert spec.day_count == hlx.dates.DayCountFraction.ActActIcma
    bond = spec.to_bond()
    settles = D(2026, 11, 25)
    assert bond.accrued(settles) == pytest.approx(6 * 117 / 365, abs=5e-6)
    price = bond.price(0.03, settles)
    assert bond.yield_(price, settles) == pytest.approx(0.03, abs=1e-8)
    flows = bond.flows(settles)
    assert set(flows["amount"][:-1]) == {3.0}


# end of month


SOAF_2029 = base(
    ID_ISIN="XS0000000012",
    SECURITY_DES="Synthetic bond",
    CRNCY="USD",
    CPN=5.0,
    CPN_FREQ=2,
    DAY_CNT_DES="ISMA-30/360 NONEOM",
    INT_ACC_DT=D(2019, 9, 30),
    ISSUE_DT=D(2019, 9, 30),
    FIRST_CPN_DT=D(2020, 3, 30),
    MATURITY=D(2029, 9, 30),
    CALC_TYP=1,
    CALC_TYP_DES="STREET CONVENTION",
)


def test_a_noneom_bond_pays_on_its_maturitys_day():
    spec, _ = book(SOAF_2029)
    assert spec is not None
    ends = list(spec.to_bond().flows(D(2026, 11, 20))["accrual_end"])
    assert ends[:3] == [D(2027, 3, 30), D(2027, 9, 30), D(2028, 3, 30)]
    bond = spec.to_bond()
    price = bond.price(0.03, D(2026, 11, 23))
    assert bond.yield_(price, D(2026, 11, 23)) == pytest.approx(0.03, abs=1e-8)


# bills


EGYTB = base(
    ID_ISIN="XS0000000013",
    SECURITY_DES="Synthetic bond",
    CRNCY="EGP",
    CPN=0.0,
    DAY_CNT_DES="ACT/365",
    ISSUE_DT=D(2026, 10, 13),
    MATURITY=D(2027, 10, 12),
    CALC_TYP=990,
    CALC_TYP_DES="INTEREST AT MTY",
)

NGOMOB = base(
    ID_ISIN="XS0000000014",
    SECURITY_DES="Synthetic bond",
    CRNCY="NGN",
    CPN=0.0,
    DAY_CNT_DES="ISDA ACT/ACT",
    ISSUE_DT=D(2026, 11, 6),
    MATURITY=D(2027, 8, 3),
    DAYS_TO_SETTLE=2,
    CALC_TYP=1280,
    CALC_TYP_DES="DISC/CD YLD",
)


def test_an_egyptian_bill_is_booked_and_quotes_its_simple_yield():
    spec, _ = book(EGYTB)
    assert spec is not None and spec.coupon == 0.0
    bond = spec.to_bond()
    price = bond.price(0.03, D(2026, 11, 22))
    assert bond.yield_(price, D(2026, 11, 22)) == pytest.approx(0.03, abs=1e-8)


def test_a_nigerian_bill_is_booked_on_act_365():
    spec, _ = book(NGOMOB)
    assert spec.day_count == hlx.dates.DayCountFraction.Act365Fixed
    bond = spec.to_bond()
    price = bond.price(0.03, D(2026, 11, 24))
    assert bond.yield_(price, D(2026, 11, 24)) == pytest.approx(0.03, abs=1e-8)


def test_a_coupon_bond_with_no_frequency_is_still_refused(caplog):
    no_frequency = {**EGYTB, "CPN": 5.0}
    with caplog.at_level("WARNING"):
        spec, _ = book(no_frequency)
    assert spec is None
    assert "coupon frequency None has no translation" in caplog.text


# discount-rate quotes


def quoted_market(on, quote_day, value, monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: FRIDAY)
    fake = list_bond(FakeTransport(), NGOMOB, routes=("/isin/XS0000000014",))
    fake.quote("/isin/XS0000000014", value, quote_day)
    market = hlx.MarketContext(on).with_discount("NGN", flat_usd(on)).with_data_source(source(fake))
    return market.with_securities_from(["XS0000000014"])


def test_todays_discount_rate_is_answered_as_a_clean_price(monkeypatch):
    filled = quoted_market(FRIDAY, FRIDAY, 10.0, monkeypatch)
    value, measure = filled.bond_quote("XS0000000014")
    assert measure == hlx.bonds.BondMeasure.CleanPrice
    assert value == pytest.approx(100 * (1 - 0.1 * 252 / 365), abs=5e-5)


def test_a_past_dates_discount_rate_is_answered_as_a_clean_price(monkeypatch):
    thursday = D(2026, 11, 19)
    filled = quoted_market(thursday, thursday, 11.0, monkeypatch)
    value, _ = filled.bond_quote("XS0000000014")
    assert value == pytest.approx(100 * (1 - 0.11 * 253 / 365), abs=1e-9)


# --- coupon dates (3.1, 3.2) ---------------------------------------------------


def turkgb(**fields):
    return base(
        CRNCY="TRY",
        CPN_FREQ=2,
        DAY_CNT_DES="ACT/ACT",
        CALC_TYP=1014,
        CALC_TYP_DES="TURKEY:FIXED BONDS",
        **fields,
    )


TURKGB_2028 = turkgb(
    ID_ISIN="XS0000000015",
    SECURITY_DES="Synthetic bond",
    CPN=18.0,
    INT_ACC_DT=D(2026, 9, 16),
    ISSUE_DT=D(2026, 9, 16),
    FIRST_CPN_DT=D(2027, 3, 17),
    MATURITY=D(2028, 9, 13),
)
TURKGB_2031 = turkgb(
    ID_ISIN="XS0000000016",
    SECURITY_DES="Synthetic bond",
    CPN=10.0,
    INT_ACC_DT=D(2026, 4, 22),
    ISSUE_DT=D(2026, 4, 22),
    FIRST_CPN_DT=D(2026, 10, 21),
    MATURITY=D(2031, 4, 16),
)


def test_a_turkish_bond_is_booked_on_its_182_day_chain():
    spec, fake = book(TURKGB_2028)
    assert spec is not None
    ends = list(spec.to_bond().flows(D(2026, 9, 16))["accrual_end"])
    assert ends == [D(2027, 3, 17), D(2027, 9, 15), D(2028, 3, 15), D(2028, 9, 13)]
    assert not [r for r in fake.requests if isinstance(r, BulkRequest)]


def test_a_turkish_bond_reprices_synthetic_accrued_and_yield():
    spec, _ = book(TURKGB_2031)
    bond = spec.to_bond()
    settles = D(2026, 11, 23)
    assert bond.flows(settles)["accrual_end"][0] == D(2027, 4, 21)
    assert bond.accrued(settles) == pytest.approx(5 * 33 / 182, abs=5e-7)
    price = bond.price(0.03, settles)
    assert bond.yield_(price, settles) == pytest.approx(0.03, abs=1e-8)


R2048 = base(
    ID_ISIN="XS0000000017",
    SECURITY_DES="Synthetic bond",
    CRNCY="ZAR",
    CPN=6.0,
    CPN_FREQ=2,
    DAY_CNT_DES="ACT/365",
    INT_ACC_DT=D(2012, 2, 29),
    ISSUE_DT=D(2012, 3, 15),
    FIRST_CPN_DT=D(2012, 8, 31),
    PREV_CPN_DT=D(2026, 8, 31),
    MATURITY=D(2048, 2, 28),
    DAYS_TO_SETTLE=3,
    CALC_TYP=368,
    CALC_TYP_DES="S AFRICA EX-DIV BD",
)


def r2048_flows():
    """Synthetic cash flows: 28 February and 31 August."""
    dates = []
    for year in range(2027, 2049):
        dates.append(D(year, 2, 28))
        if year < 2048:
            dates.append(D(year, 8, 31))
    return [{"Payment Date": date, "Coupon Amount": 30000.0} for date in dates]


def test_a_bond_paying_on_28_february_in_a_leap_year_takes_bloombergs_dates():
    spec, fake = book(R2048, bulk={"DES_CASH_FLOW": r2048_flows()})
    assert spec is not None
    ends = list(spec.to_bond().flows(D(2026, 11, 20))["accrual_end"])
    assert D(2048, 2, 28) == ends[-1]
    assert D(2044, 2, 28) in ends and D(2044, 2, 29) not in ends
    assert [r.field for r in fake.requests if isinstance(r, BulkRequest)] == ["DES_CASH_FLOW"]


def test_a_penultimate_coupon_off_the_grid_does_not_block_bloombergs_dates():
    """R2048 also reports its last 31 August coupon, which the generated grid
    does not hold; the listed dates are the whole schedule, stated alone."""
    fields = {**R2048, "PENULTIMATE_CPN_DT": D(2047, 8, 31)}
    spec, _ = book(fields, bulk={"DES_CASH_FLOW": r2048_flows()})
    assert spec is not None
    ends = list(spec.to_bond().flows(D(2026, 11, 20))["accrual_end"])
    assert ends[-2:] == [D(2047, 8, 31), D(2048, 2, 28)]


def test_cash_flows_that_do_not_roll_back_to_the_previous_coupon_are_refused(caplog):
    wrong = {**R2048, "PREV_CPN_DT": D(2026, 8, 28)}
    with caplog.at_level("WARNING"):
        spec, _ = book(wrong, bulk={"DES_CASH_FLOW": r2048_flows()})
    assert spec is None
    assert "do not roll back to its previous coupon 2026-08-28" in caplog.text


def test_a_bond_bloomberg_lists_no_cash_flows_for_is_refused(caplog):
    with caplog.at_level("WARNING"):
        spec, _ = book(R2048, bulk={"DES_CASH_FLOW": []})
    assert spec is None
    assert "cash flows do not list its coupon dates to maturity" in caplog.text


# --- Japanese government bonds ---------------------------------------------------

JGB_2036 = base(
    ID_ISIN="XS0000000018",
    ID_BB_GLOBAL="BBGTEST01900",
    SECURITY_DES="Synthetic bond",
    CRNCY="JPY",
    CPN=4.0,
    CPN_FREQ=2,
    DAY_CNT_DES="NL/365",
    INT_ACC_DT=D(2026, 9, 20),
    ISSUE_DT=D(2026, 10, 7),
    FIRST_CPN_DT=D(2027, 3, 20),
    MATURITY=D(2036, 9, 20),
    DAYS_TO_SETTLE=1,
    CALC_TYP=51,
    CALC_TYP_DES="JAPAN:SIMPLE YIELD",
)


def test_a_jgb_pays_half_its_coupon_and_quotes_its_simple_yield():
    spec, _ = book(JGB_2036)
    assert spec.day_count == hlx.dates.DayCountFraction.ActActIcma
    bond = spec.to_bond()
    settles = D(2026, 11, 25)
    assert bond.accrued(settles) == pytest.approx(4 * 66 / 365, abs=5e-7)
    price = bond.price(0.03, settles)
    assert bond.yield_(price, settles) == pytest.approx(0.03, abs=1e-8)
    assert all(a == pytest.approx(2.0, abs=1e-12) for a in bond.flows(settles)["amount"][:-1])


def test_a_jgb_settles_past_a_japanese_holiday():
    # T+1 from Friday 2026-11-20 skips the weekend and Labor Thanksgiving Day.
    spec, _ = book(JGB_2036)
    assert spec.to_bond().settlement_date(FRIDAY) == D(2026, 11, 24)


# --- US Treasury bills -----------------------------------------------------------

TBILL = base(
    ID_ISIN="XS0000000019",
    SECURITY_DES="Synthetic bond",
    CRNCY="USD",
    CPN=0.0,
    DAY_CNT_DES="ACT/360",
    ISSUE_DT=D(2026, 6, 11),
    MATURITY=D(2027, 6, 10),
    CALC_TYP=5,
    CALC_TYP_DES="DISCOUNT",
)


def test_a_treasury_bills_discount_rate_is_its_price_and_its_bond_equivalent_yield(monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: FRIDAY)
    fake = list_bond(FakeTransport(), TBILL, routes=("/isin/XS0000000019",))
    fake.quote("/isin/XS0000000019", 5.0, FRIDAY)
    market = (
        hlx.MarketContext(FRIDAY)
        .with_discount("USD", flat_usd(FRIDAY))
        .with_data_source(source(fake))
        .with_securities_from(["XS0000000019"])
    )
    value, measure = market.bond_quote("XS0000000019")
    assert measure == hlx.bonds.BondMeasure.CleanPrice
    assert value == pytest.approx(100 * (1 - 0.05 * 199 / 360), abs=1e-9)
    bond = market.security("XS0000000019").to_bond()
    assert bond.settlement_date(FRIDAY) == D(2026, 11, 23)
    # Longer than six months, so compound the stub with one half year.
    rate = bond.yield_(value, D(2026, 11, 23))
    growth = (1 + rate / 2) * (1 + rate * (199 / 365 - 0.5))
    assert value * growth == pytest.approx(100, abs=1e-8)
