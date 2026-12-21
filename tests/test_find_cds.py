"""`scripts/find_cds.py` on the fake transport, and the name files it wrote.

The fake transport supplies synthetic quotes.
"""

import datetime
import importlib.util
import sys
from pathlib import Path

import pytest

from helixio_connect import FakeTransport, Mapping

D = datetime.date
TODAY = D(2026, 11, 20)
STANDARD = ("6M", "1Y", "2Y", "3Y", "4Y", "5Y", "7Y", "10Y")


@pytest.fixture(scope="module")
def script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "find_cds.py"
    spec = importlib.util.spec_from_file_location("find_cds", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass looks its module up by name
    spec.loader.exec_module(module)
    return module


def name(
    fake,
    five,
    short,
    *,
    tier="SR",
    currency="USD",
    entity,
    restructuring="Full Restructuring",
    description=None,
    coupon=100.0,
    quotes=None,
    dates=None,
):
    """Give `fake` a name: its five-year security `five`, and a security for
    each standard tenor that its description resolves to."""
    stated = description or f"{short} CDS {currency} {tier} 5Y D14"
    for field, value in {
        "SECURITY_DES": stated,
        "CDS_CORP_TKR": entity,
        "CRNCY": currency,
        "CDS_RESTRUCTURING_TYPE": restructuring,
        "LONG_COMP_NAME": f"{entity} full name",
    }.items():
        if value is not None:
            fake.set_reference(five, field, value)
    for tenor in STANDARD:
        asked = f"{short} CDS {currency} {tier} {tenor} D14 Corp"
        security = five if tenor == "5Y" else f"{five.split()[0]}-{tenor} Curncy"
        # Bloomberg pads a short ticker to eight characters.
        fake.set_reference(asked, "PARSEKYABLE_DES", security.replace(" ", "  "))
        fake.set_reference(asked, "PX_LAST", (quotes or {}).get(tenor, 150.0))
        fake.set_reference(asked, "LAST_UPDATE_DT", (dates or {}).get(tenor, TODAY))
        fake.set_reference(asked, "SW_SPREAD", coupon)


def test_a_name_is_spelled_from_what_bloomberg_reports(script):
    fake = FakeTransport()
    name(fake, "CBRZ1U5 Curncy", "BRAZIL", entity="BRAZIL")
    names, left_out = script.find(fake, ["CBRZ1U5  Curncy"], TODAY)
    assert left_out == []
    (brazil,) = names
    assert brazil.identity == "BRAZIL/SeniorUnSec/CR14/USD"
    assert [tenor for tenor, _ in brazil.pillars] == list(STANDARD)
    assert dict(brazil.pillars)["5Y"] == "CBRZ1U5 Curncy", "the padding is taken off"
    assert brazil.coupon is None, "a 100-coupon name states no coupon"
    assert brazil.toml().splitlines()[:2] == [
        "# BRAZIL full name",
        '[credit."BRAZIL/SeniorUnSec/CR14/USD".pillars]',
    ]


@pytest.mark.parametrize(
    ("restructuring", "tier", "identity"),
    [
        ("No Restructuring", "SR", "ACME/SeniorUnSec/XR14/USD"),
        ("Modified-Modified Restructurin", "SLA", "ACME/SeniorLossAbsorbingCapacity/MM14/USD"),
        ("Modified Restructuring", "SUB", "ACME/SubLowerTier2/MR14/USD"),
    ],
)
def test_the_tier_and_the_clause_are_bloombergs(script, restructuring, tier, identity):
    fake = FakeTransport()
    name(fake, "CT1 Curncy", "ACME", tier=tier, entity="ACME", restructuring=restructuring)
    names, _ = script.find(fake, ["CT1 Curncy"], TODAY)
    assert [n.identity for n in names] == [identity]


def test_a_500_coupon_name_states_its_coupon(script):
    fake = FakeTransport()
    name(fake, "CT1 Curncy", "ACME", entity="ACME", restructuring="No Restructuring", coupon=500.0)
    (acme,) = script.find(fake, ["CT1 Curncy"], TODAY)[0]
    assert (acme.coupon, acme.fixed_coupon) == (0.05, False)
    assert "coupon = 0.05" in acme.toml() and "unset" not in acme.toml()


def test_a_coupon_that_differs_by_tenor_is_stated_as_the_five_years(script):
    """Bloomberg reports 25 on a bank's short tenors and 100 from four years:
    the contract trades at the five-year coupon, so that is stated and no
    coupon is read."""
    fake = FakeTransport()
    name(fake, "CT1 Curncy", "BANK", tier="SLA", currency="EUR", entity="BANK")
    for tenor in ("6M", "1Y", "2Y", "3Y"):
        fake.set_reference(f"BANK CDS EUR SLA {tenor} D14 Corp", "SW_SPREAD", 25.0)
    (bank,) = script.find(fake, ["CT1 Curncy"], TODAY)[0]
    assert (bank.coupon, bank.fixed_coupon) == (0.01, True)
    assert 'unset = ["coupon_field"]' in bank.toml()
    assert Mapping.from_toml(DEFAULTS + bank.toml()).credit(bank.identity).coupon_field is None


def test_a_description_cut_short_is_tried_at_each_tier(script):
    """Bloomberg cuts a description at thirty characters. The tier that names
    the five-year security back is the name's."""
    fake = FakeTransport()
    name(
        fake,
        "CY1 Curncy",
        "ALBIONFINANCING1SARL",
        tier="SUB",
        currency="EUR",
        entity="ALBION",
        description="ALBIONFINANCING1SARL CDS EUR S",
    )
    (albion,) = script.find(fake, ["CY1 Curncy"], TODAY)[0]
    assert albion.identity == "ALBION/SubLowerTier2/CR14/EUR"


def test_a_name_whose_description_names_another_security_is_left_out(script):
    fake = FakeTransport()
    name(fake, "CWFT1U5 Curncy", "WFT", entity="WFRD")
    fake.set_reference("WFT CDS USD SR 5Y D14 Corp", "PARSEKYABLE_DES", "CX356739 Curncy")
    names, left_out = script.find(fake, ["CWFT1U5 Curncy"], TODAY)
    assert names == []
    assert left_out == [("CWFT1U5 Curncy", "its description does not resolve back to it")]


def test_a_name_quoted_at_zero_or_long_ago_is_left_out(script):
    fake = FakeTransport()
    name(fake, "CT1 Curncy", "ZERO", entity="ZERO", quotes={"5Y": 0.0})
    name(fake, "CT2 Curncy", "OLD", entity="OLD", dates={"5Y": D(2026, 9, 1)})
    names, left_out = script.find(fake, ["CT1 Curncy", "CT2 Curncy"], TODAY)
    assert names == []
    assert {why for _, why in left_out} == {"no recent five-year quote"}


def test_a_tenor_staler_than_the_five_year_is_left_out(script):
    fake = FakeTransport()
    stale = {"7Y": D(2026, 11, 13), "10Y": D(2026, 11, 13), "4Y": D(2026, 11, 18)}
    name(fake, "CT1 Curncy", "ACME", entity="ACME", dates=stale, quotes={"6M": 0.0})
    (acme,) = script.find(fake, ["CT1 Curncy"], TODAY)[0]
    assert [tenor for tenor, _ in acme.pillars] == ["1Y", "2Y", "3Y", "4Y", "5Y"]


def test_an_entity_bloomberg_does_not_name_takes_the_one_listed(script):
    fake = FakeTransport()
    name(fake, "CT975717 Curncy", "KUWAIT ST", entity=None)
    name(fake, "CT1 Curncy", "NOBODY", entity=None)
    names, left_out = script.find(fake, ["CT975717 Curncy", "CT1 Curncy"], TODAY)
    assert [n.identity for n in names] == ["KUWIB/SeniorUnSec/CR14/USD"]
    assert left_out == [("CT1 Curncy", "no entity ticker or no restructuring type")]


def test_an_indexs_members_are_its_five_year_securities(script):
    fake = FakeTransport()
    rows = [
        {"Member Ticker and Exchange Code": "Honeywell", "c1": 0.8, "c2": "USD", "c3": "Senior"}
        | {"c4": "CHON1U5", "c5": "SPET0L8H"},
        {"Member Ticker and Exchange Code": "AMD", "c1": 0.8, "c2": "USD", "c3": "Senior"}
        | {"c4": "CT355268", "c5": "SPEL0LCE"},
    ]
    fake.set_bulk("CDX IG CDSI GEN 5Y Corp", "INDX_MEMBERS", rows)
    assert script.members(fake, "CDX.NA.IG") == ["CHON1U5 Curncy", "CT355268 Curncy"]
    with pytest.raises(SystemExit, match="CDX.NA.XO is not an index read here"):
        script.members(fake, "CDX.NA.XO")


# --- the files it wrote ---------------------------------------------------------------

DEFAULTS = """\
[defaults.credit]
quote = "quoted"
scale = 0.0001
coupon_field = "SW_SPREAD"
recovery_field = "CDS_RR"

"""


def shipped_names():
    return [entry for entry in Mapping.load().credit_entries() if entry.kind == "credit"]


def test_the_shipped_names_are_sovereigns_investment_grade_and_high_yield():
    by_file = {}
    for entry in shipped_names():
        by_file.setdefault(entry.source, []).append(entry.key)
    assert set(by_file) == {
        "credit/sovereigns.toml",
        "credit/investment_grade.toml",
        "credit/high_yield.toml",
    }
    assert len(by_file["credit/sovereigns.toml"]) == 50
    assert len(by_file["credit/investment_grade.toml"]) > 200
    assert len(by_file["credit/high_yield.toml"]) > 150
    # Every sovereign is the standard emerging-market contract.
    assert all(key.endswith("/SeniorUnSec/CR14/USD") for key in by_file["credit/sovereigns.toml"])
    for key in ("BRAZIL", "MEX", "REPSOU", "TURKEY", "INDON", "KSA", "POLAND", "KOREA"):
        assert f"{key}/SeniorUnSec/CR14/USD" in by_file["credit/sovereigns.toml"], key
    assert "IBM/SeniorUnSec/XR14/USD" in by_file["credit/investment_grade.toml"]
    assert "VW/SeniorUnSec/MM14/EUR" in by_file["credit/investment_grade.toml"]
    assert "DB/SeniorLossAbsorbingCapacity/MM14/EUR" in by_file["credit/investment_grade.toml"]
    assert "AAL/SeniorUnSec/XR14/USD" in by_file["credit/high_yield.toml"]


def test_every_shipped_name_is_a_ladder_of_standard_tenors_with_its_five_year():
    seen = {}
    for entry in shipped_names():
        tenors = [tenor for tenor, _ in entry.pillars]
        assert set(tenors) <= set(STANDARD), entry.key
        assert "5Y" in tenors, entry.key
        for _, security in entry.pillars:
            assert security.endswith(" Curncy") and "  " not in security, entry.key
            assert seen.setdefault(security, entry.key) == entry.key, "one name per security"
        assert (entry.quote, entry.field, entry.recovery_field) == ("quoted", "PX_LAST", "CDS_RR")
        # A coupon is stated for a 500 name, or where it is stated and not read.
        assert entry.coupon in (None, 0.05) or entry.coupon_field is None, entry.key


def test_a_shipped_name_is_answered_through_the_source():
    import helixio as hlx

    import helixio_connect.bloomberg.source as source_module
    from helixio_connect import BloombergSource
    from helixio_connect.bloomberg.fake import synthetic_transport

    mapping = Mapping.load()
    source = BloombergSource(mapping, transport=synthetic_transport(TODAY, mapping))
    clock = source_module._today
    source_module._today = lambda: TODAY
    try:
        for identity in ("BRAZIL/SeniorUnSec/CR14/USD", "DB/SeniorLossAbsorbingCapacity/MM14/EUR"):
            market = hlx.MarketContext(TODAY).with_data_source(source).fetch([("credit", identity)])
            assert market.credit_curve(identity)[1] == 0.4, "the synthetic recovery"
    finally:
        source_module._today = clock
