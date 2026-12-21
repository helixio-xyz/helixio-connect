"""European government bonds through the source, on the fake transport. Synthetic inputs."""

import datetime

import pytest
from test_em_sovereigns import base, book, shipped

D = datetime.date


@pytest.mark.parametrize(
    "code, helixio",
    [
        (523, 523),  # Italy
        (1029, 1),  # Spain
        (71, 71),  # Austria
        (335, 335),  # Portugal
        (356, 356),  # Greece
        (364, 364),  # Sweden
        (439, 1),  # Denmark
        (113, 113),  # Czech Republic
        (183, 183),  # Norway
        (129, 129),  # Switzerland
        (760, 760),  # Poland
        (662, 662),  # Hungary
    ],
)
def test_each_european_calc_type_translates(code, helixio):
    assert shipped().calc_type(code) == helixio


@pytest.mark.parametrize(
    "description, day_count",
    [
        ("GERMAN:30/360", "30E/360"),
        ("GER:30/360 NON-EOM", "30E/360"),
        ("ACT/ACT NON-EOM", "ACT/ACT.ICMA"),
    ],
)
def test_the_european_day_counts_translate(description, day_count):
    assert shipped().day_count(description) == day_count


SPGB_2036 = base(
    ID_ISIN="XS0000000006",
    ID_BB_GLOBAL="BBGTEST00700",
    SECURITY_DES="Synthetic bond",
    CRNCY="EUR",
    CPN=3.0,
    CPN_FREQ=1,
    DAY_CNT_DES="ACT/ACT",
    INT_ACC_DT=D(2026, 6, 3),
    ISSUE_DT=D(2026, 6, 3),
    FIRST_CPN_DT=D(2026, 10, 31),
    MATURITY=D(2036, 10, 31),
    DAYS_TO_SETTLE=2,
    CALC_TYP=1029,
    CALC_TYP_DES="SPAIN:GOVT BONDS",
)

SWISS_2036 = base(
    ID_ISIN="XS0000000007",
    ID_BB_GLOBAL="BBGTEST00701",
    SECURITY_DES="Synthetic bond",
    CRNCY="CHF",
    CPN=3.0,
    CPN_FREQ=1,
    DAY_CNT_DES="GERMAN:30/360",
    INT_ACC_DT=D(2006, 3, 8),
    ISSUE_DT=D(2006, 3, 8),
    FIRST_CPN_DT=D(2007, 3, 8),
    MATURITY=D(2036, 3, 8),
    DAYS_TO_SETTLE=2,
    CALC_TYP=129,
    CALC_TYP_DES="ISMA CONVENTION",
)


def test_a_spanish_bond_reprices_synthetic_yield_and_accrued():
    spec, _ = book(SPGB_2036)
    bond = spec.to_bond()
    settles = D(2026, 11, 24)
    assert bond.accrued(settles) == pytest.approx(3 * 24 / 365, abs=1e-9)
    price = bond.price(0.03, settles)
    assert bond.yield_(price, settles) == pytest.approx(0.03, abs=1e-8)


def test_a_swiss_bond_on_german_30_360_reprices():
    spec, _ = book(SWISS_2036)
    bond = spec.to_bond()
    settles = D(2026, 11, 24)
    assert bond.accrued(settles) == pytest.approx(3 * 256 / 360, abs=1e-9)
    price = bond.price(0.03, settles)
    assert bond.yield_(price, settles) == pytest.approx(0.03, abs=1e-8)
