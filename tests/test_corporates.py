"""Corporate bond structures through the source, on the fake transport. Synthetic inputs."""

import datetime

import pytest
from test_em_sovereigns import base, book

D = datetime.date

STEP_BOND = base(
    ID_ISIN="XS0000000009",
    ID_BB_GLOBAL="BBGTEST01000",
    SECURITY_DES="Synthetic bond",
    CRNCY="USD",
    CPN=4.5,
    CPN_FREQ=2,
    CPN_TYP="FIXED",
    DAY_CNT_DES="30/360",
    INT_ACC_DT=D(2020, 6, 19),
    ISSUE_DT=D(2020, 6, 19),
    FIRST_CPN_DT=D(2020, 12, 15),
    MATURITY=D(2030, 6, 15),
    DAYS_TO_SETTLE=1,
    CALC_TYP=1311,
    CALC_TYP_DES="MULTI-STEP CPN BND",
)

STEP_BOND_STEPS = [
    {"Period End Date": D(2021, 12, 15), "Coupon": 2.0},
    {"Period End Date": D(2022, 6, 15), "Coupon": 2.5},
    {"Period End Date": D(2023, 6, 15), "Coupon": 3.0},
    {"Period End Date": D(2024, 6, 15), "Coupon": 3.5},
    {"Period End Date": D(2025, 12, 15), "Coupon": 4.0},
    {"Period End Date": D(2030, 6, 15), "Coupon": 4.5},
]


def test_a_step_up_bond_states_its_steps():
    spec, fake = book(STEP_BOND, bulk={"MULTI_CPN_SCHEDULE": STEP_BOND_STEPS})
    assert spec.coupon == pytest.approx(0.02)
    assert spec.coupon_steps == [
        (D(2021, 12, 15), pytest.approx(0.025)),
        (D(2022, 6, 15), pytest.approx(0.03)),
        (D(2023, 6, 15), pytest.approx(0.035)),
        (D(2024, 6, 15), pytest.approx(0.04)),
        (D(2025, 12, 15), pytest.approx(0.045)),
    ]
    bond = spec.to_bond()
    assert bond.accrued(D(2026, 11, 23)) == pytest.approx(4.5 * 158 / 360, abs=1e-9)
    flows = bond.flows(D(2020, 6, 19))
    by_end = dict(zip(flows["accrual_end"], flows["amount"], strict=True))
    assert by_end[D(2021, 6, 15)] == pytest.approx(1.0)
    assert by_end[D(2022, 6, 15)] == pytest.approx(1.25)
    assert by_end[D(2026, 12, 15)] == pytest.approx(2.25)


def test_a_step_up_bond_with_no_schedule_is_refused(caplog):
    with caplog.at_level("WARNING"):
        spec, _ = book(STEP_BOND, bulk={"MULTI_CPN_SCHEDULE": []})
    assert spec is None
    assert "stepped coupon" in caplog.text


SINKER = base(
    ID_ISIN="XS0000000010",
    ID_BB_GLOBAL="BBGTEST01001",
    SECURITY_DES="Synthetic bond",
    CRNCY="USD",
    CPN=4.0,
    CPN_FREQ=2,
    CPN_TYP="FIXED",
    DAY_CNT_DES="30/360",
    INT_ACC_DT=D(2017, 4, 18),
    ISSUE_DT=D(2017, 4, 18),
    FIRST_CPN_DT=D(2017, 10, 1),
    MATURITY=D(2047, 10, 1),
    DAYS_TO_SETTLE=1,
    CALC_TYP=77,
    CALC_TYP_DES="PRO-RATA:PAR SINKS",
    SINKABLE=True,
    AMT_ISSUED=100_000_000.0,
)

SINKS_IN_CURRENCY = [
    {"Sink Date": D(2045, 10, 1), "Sink Price": 20_000_000.0},
    {"Sink Date": D(2046, 10, 1), "Sink Price": 30_000_000.0},
]


def test_a_sinkers_currency_amounts_are_read_per_100_of_the_issue():
    spec, _ = book(SINKER, bulk={"SINK_SCHEDULE": SINKS_IN_CURRENCY})
    assert spec.sinking == [
        (D(2045, 10, 1), pytest.approx(20_000_000 / 100_000_000 * 100)),
        (D(2046, 10, 1), pytest.approx(30_000_000 / 100_000_000 * 100)),
    ]
    assert spec.to_bond().accrued(D(2026, 11, 23)) == pytest.approx(4 * 52 / 360, abs=1e-9)


def test_a_sinkers_amounts_per_100_are_read_as_they_are():
    per_100 = [{"Sink Date": D(2045, 10, 1), "Sink Price": 32.0}]
    spec, _ = book(SINKER, bulk={"SINK_SCHEDULE": per_100})
    assert spec.sinking == [(D(2045, 10, 1), pytest.approx(32.0))]


def test_a_sinker_in_currency_with_no_amount_issued_is_refused(caplog):
    unsized = {k: v for k, v in SINKER.items() if k != "AMT_ISSUED"}
    with caplog.at_level("WARNING"):
        spec, _ = book(unsized, bulk={"SINK_SCHEDULE": SINKS_IN_CURRENCY})
    assert spec is None
    assert "no amount issued" in caplog.text
