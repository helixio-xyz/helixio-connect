"""Chinese government bonds through the source, on the fake transport. Synthetic inputs."""

import datetime

import pytest
from test_em_sovereigns import base, book, shipped

D = datetime.date

CGB_2036 = base(
    ID_ISIN="XS0000000001",
    ID_BB_GLOBAL="BBGTEST00500",
    SECURITY_DES="Synthetic bond",
    CRNCY="CNY",
    CPN=3.0,
    CPN_FREQ=2,
    DAY_CNT_DES="ACT/ACT",
    INT_ACC_DT=D(2026, 8, 15),
    ISSUE_DT=D(2026, 8, 15),
    FIRST_CPN_DT=D(2027, 2, 15),
    MATURITY=D(2036, 8, 15),
    DAYS_TO_SETTLE=1,
    CALC_TYP=852,
    CALC_TYP_DES="CHINESE GOVT BONDS",
)

# A one-year CGB paying its coupon once, at maturity: no coupon frequency.
CGB_1Y = base(
    ID_ISIN="XS0000000002",
    ID_BB_GLOBAL="BBGTEST00501",
    SECURITY_DES="Synthetic bond",
    CRNCY="CNY",
    CPN=3.0,
    CPN_FREQ=0,
    DAY_CNT_DES="ACT/ACT",
    INT_ACC_DT=D(2026, 10, 15),
    ISSUE_DT=D(2026, 10, 15),
    FIRST_CPN_DT=D(2027, 10, 15),
    MATURITY=D(2027, 10, 15),
    DAYS_TO_SETTLE=1,
    CALC_TYP=990,
    CALC_TYP_DES="INTEREST AT MTY",
)


def test_onshore_cgbs_translate_as_street_convention():
    assert shipped().calc_type(852) == 852


def test_an_onshore_cgb_reprices_synthetic_yield_and_accrued():
    spec, _ = book(CGB_2036)
    bond = spec.to_bond()
    settles = D(2026, 11, 23)
    assert bond.accrued(settles) == pytest.approx(1.5 * 100 / 184, abs=1e-9)
    price = bond.price(0.03, settles)
    assert bond.yield_(price, settles) == pytest.approx(0.03, abs=1e-8)


def test_a_one_year_cgb_paying_at_maturity_is_one_period():
    spec, _ = book(CGB_1Y)
    bond = spec.to_bond()
    settles = D(2026, 11, 23)
    flows = bond.flows(settles)
    assert list(flows["accrual_end"]) == [D(2027, 10, 15)]
    assert bond.accrued(settles) == pytest.approx(3 * 39 / 365, abs=1e-9)
    price = bond.price(0.03, settles)
    assert bond.yield_(price, settles) == pytest.approx(0.03, abs=1e-8)


def test_a_coupon_paid_at_maturity_over_more_than_a_year_is_refused(caplog):
    longer = {**CGB_1Y, "MATURITY": D(2029, 10, 15), "FIRST_CPN_DT": D(2029, 10, 15)}
    with caplog.at_level("WARNING"):
        spec, _ = book(longer)
    assert spec is None
    assert "pays its coupon once at maturity over more than a year" in caplog.text


# An offshore CGB whose coupon dates roll modified-following on Hong Kong's
# calendar: Sunday 22 November 2026 paid, and accrues from, Monday the 23rd.
CGB_OFFSHORE = base(
    ID_ISIN="XS0000000003",
    SECURITY_DES="Synthetic bond",
    CRNCY="CNY",
    CPN=3.0,
    CPN_FREQ=2,
    DAY_CNT_DES="ACT/365",
    INT_ACC_DT=D(2014, 5, 22),
    ISSUE_DT=D(2014, 5, 22),
    FIRST_CPN_DT=D(2014, 11, 22),
    PREV_CPN_DT=D(2026, 11, 23),
    MATURITY=D(2029, 5, 22),
    DAYS_TO_SETTLE=3,
    CALC_TYP=1385,
    CALC_TYP_DES="PAY ADJ MOD FOLLOW",
)


def test_an_offshore_cgb_accrues_from_its_rolled_coupon_date():
    spec, _ = book(CGB_OFFSHORE)
    bond = spec.to_bond()
    settles = D(2026, 11, 25)
    assert bond.accrued(settles) == pytest.approx(3 * 2 / 365, abs=1e-12)
    price = bond.price(0.03, settles)
    assert bond.yield_(price, settles) == pytest.approx(0.03, abs=1e-8)


# The test bond pays on the 27th, rolled: its maturity, Saturday 27 June
# 2043, is reported rolled to Monday the 29th, and its previous coupon,
# Saturday 27 June 2026, as Monday the 29th.
CGB_ROLLED_MATURITY = base(
    ID_ISIN="XS0000000004",
    SECURITY_DES="Synthetic bond",
    CRNCY="CNY",
    CPN=3.0,
    CPN_FREQ=2,
    DAY_CNT_DES="ACT/365",
    INT_ACC_DT=D(2013, 6, 27),
    ISSUE_DT=D(2013, 6, 27),
    FIRST_CPN_DT=D(2013, 12, 27),
    PREV_CPN_DT=D(2026, 6, 29),
    MATURITY=D(2043, 6, 29),
    DAYS_TO_SETTLE=3,
    CALC_TYP=1385,
    CALC_TYP_DES="PAY ADJ MOD FOLLOW",
)


def test_a_rolled_maturity_is_read_back_to_the_coupon_day():
    spec, _ = book(CGB_ROLLED_MATURITY)
    assert spec.maturity == D(2043, 6, 27)
    bond = spec.to_bond()
    settles = D(2026, 11, 25)
    # 149 days from Monday 29 June 2026.
    assert bond.accrued(settles) == pytest.approx(3 * 149 / 365, abs=1e-12)
    ends = list(bond.flows(settles)["accrual_end"])
    assert ends[0] == D(2026, 12, 28) and ends[-1] == D(2043, 6, 29)
    price = bond.price(0.03, settles)
    assert bond.yield_(price, settles) == pytest.approx(0.03, abs=1e-8)


# The test bond pays on the 28th in February only because February has no
# 29th, and its maturity, Sunday 29 August 2027, was never rolled.
CGB_NON_EOM = base(
    ID_ISIN="XS0000000005",
    SECURITY_DES="Synthetic bond",
    CRNCY="CNY",
    CPN=3.0,
    CPN_FREQ=2,
    DAY_CNT_DES="ACT/ACT NON-EOM",
    INT_ACC_DT=D(2017, 8, 29),
    ISSUE_DT=D(2017, 8, 29),
    FIRST_CPN_DT=D(2018, 2, 28),
    MATURITY=D(2027, 8, 29),
    CALC_TYP=852,
    CALC_TYP_DES="CHINESE GOVT BONDS",
)


def test_an_unrolled_maturity_on_a_weekend_is_kept():
    spec, _ = book(CGB_NON_EOM)
    assert spec.maturity == D(2027, 8, 29)
    bond = spec.to_bond()
    settles = D(2026, 11, 23)
    assert bond.accrued(settles) == pytest.approx(1.5 * 86 / 183, abs=1e-9)
    price = bond.price(0.03, settles)
    assert bond.yield_(price, settles) == pytest.approx(0.03, abs=1e-8)
