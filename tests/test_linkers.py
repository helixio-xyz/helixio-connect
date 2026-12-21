"""Inflation-linked bonds through the source, on the fake transport. Synthetic inputs."""

import datetime

import helixio as hlx
import pytest
from test_em_sovereigns import base, book, shipped

D = datetime.date

TIPS = base(
    ID_ISIN="XS0000000008",
    SECURITY_DES="Synthetic bond",
    CRNCY="USD",
    CPN=2.0,
    CPN_FREQ=2,
    CPN_TYP="FIXED",
    DAY_CNT_DES="ACT/ACT",
    INT_ACC_DT=D(2016, 2, 15),
    ISSUE_DT=D(2016, 2, 29),
    FIRST_CPN_DT=D(2016, 8, 15),
    MATURITY=D(2046, 2, 15),
    CALC_TYP=621,
    CALC_TYP_DES="U.S. I/L REAL YLD",
    INFLATION_LINKED_INDICATOR=True,
    REFERENCE_INDEX="CPURNSA Index",
    BASE_CPI=200.0,
)


def test_a_tips_is_booked_with_its_indexation():
    spec, _ = book(TIPS)
    assert spec is not None
    assert spec.linker == {
        "index": "US-CPI-U",
        "base_index": pytest.approx(200.0),
        "lag_months": 3,
        "index_interpolation": "interpolated",
        "redemption_floor": True,
    }
    bond = spec.to_bond()
    assert bond.accrued(D(2026, 11, 23)) == pytest.approx(100 / 184, abs=1e-6)
    price = bond.price(0.03, D(2026, 11, 23))
    assert bond.yield_(price, D(2026, 11, 23)) == pytest.approx(0.03, abs=1e-8)
    assert spec.to_linker() is not None


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"REFERENCE_INDEX": "XXCPI Index"}, "is inflation-linked on 'XXCPI Index'"),
        ({"REFERENCE_INDEX": None}, "is inflation-linked on None"),
        ({"CALC_TYP": 1, "CALC_TYP_DES": "STREET CONVENTION"}, "which has no linker terms"),
        ({"BASE_CPI": None}, "is inflation-linked with no base index"),
    ],
)
def test_a_linker_that_cannot_be_stated_is_refused_with_its_reason(change, reason, caplog):
    with caplog.at_level("WARNING"):
        spec, _ = book({**TIPS, **change})
    assert spec is None
    assert reason in caplog.text


def test_every_linker_calc_type_is_translated_and_has_terms():
    mapping = shipped()
    for code in (621, 1216, 864, 1103, 1143, 1561, 1203, 1025, 1350):
        assert mapping.linker_terms(code) is not None, code
    assert mapping.linker_terms(1025)[0] == 4
    for name in (
        "CPURNSA Index",
        "UKRPI Index",
        "CPTFEMU Index",
        "FRCPXTOB Index",
        "ITCPIUNR Index",
        "POCPILB Index",
        "SACPI Index",
        "TUCPI Index",
    ):
        assert mapping.inflation_index(name) is not None, name


def test_a_linkers_handle_fetches_its_cpi_prints_from_the_source(monkeypatch):
    """The handle asks the source for the two prints its index ratio reads,
    through the shipped inflation fixings, and names a missing one. A print
    published since is found the next day."""
    from test_securities import ask, flat_usd, list_bond

    import helixio_connect.bloomberg.source as source_module
    from helixio_connect import BloombergSource, FakeTransport, Mapping

    as_of = D(2026, 11, 20)
    route = "/isin/XS0000000008"
    fake = list_bond(FakeTransport(), TIPS, routes=(route,))
    fake.set_history("CPURNSA Index", "PX_LAST", D(2026, 8, 31), 250.0)
    src = BloombergSource(Mapping.load(), transport=fake)
    spec = src.securities(ask(["XS0000000008"]))["XS0000000008"]

    def market():
        curve = flat_usd(as_of)
        return (
            hlx.MarketContext(as_of)
            .with_discount("USD", curve)
            .with_projection("USD-SOFR", curve)
            .with_securities([spec])
            .with_bond_quote("XS0000000008", 95.0, "clean")
            .with_data_source(src)
        )

    # Settling Monday 23 November: August's print, and 22 days of 30 to
    # September's, which the source does not have yet.
    with pytest.raises(hlx.SnapshotError) as caught:
        market().bond("XS0000000008")
    assert caught.value.gaps.to_dict() == {"family": ["fixing"], "key": ["US-CPI-U 2026-09-01"]}

    fake.set_history("CPURNSA Index", "PX_LAST", D(2026, 9, 30), 252.0)
    # The missing print is remembered for the day it was asked.
    with pytest.raises(hlx.SnapshotError):
        market().bond("XS0000000008")
    tomorrow = source_module._today() + datetime.timedelta(days=1)
    monkeypatch.setattr(source_module, "_today", lambda: tomorrow)
    bond = market().bond("XS0000000008")
    reference = 250.0 + (22 / 30) * (252.0 - 250.0)
    assert bond.settlement == D(2026, 11, 23)
    assert bond.index_ratio() == pytest.approx(reference / 200.0, abs=1e-12)
