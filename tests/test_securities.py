"""Equities, listed futures and bonds through the source, on the fake transport."""

import datetime
import math

import helixio as hlx
import pytest

import helixio_connect.bloomberg.source as source_module
from helixio_connect import BloombergSource, FakeTransport, Mapping, MappingError
from helixio_connect.bloomberg.transport import BulkRequest, HistoryRequest, ReferenceRequest

D = datetime.date
FRI, MON, TUE = D(2026, 11, 13), D(2026, 11, 16), D(2026, 11, 17)

ISIN, FIGI, TICKER = "US91282CJJ18", "BBG01JZY4GQ6", "T 4.5 11/15/33"
ZN = "CBOT-ZN-2027-03"

UST = {
    "ID_ISIN": ISIN,
    "ID_BB_GLOBAL": FIGI,
    "SECURITY_DES": "T 4 1/2 11/15/33",
    "CRNCY": "USD",
    "CPN": 4.5,
    "CPN_FREQ": 2,
    "DAY_CNT_DES": "ACT/ACT",
    "INT_ACC_DT": D(2023, 11, 15),
    "ISSUE_DT": D(2023, 11, 15),
    "FIRST_CPN_DT": D(2024, 5, 15),
    "MATURITY": D(2033, 11, 15),
    "DAYS_TO_SETTLE": 1,
    "CALC_TYP": 1,
    "CALC_TYP_DES": "STREET CONVENTION",
    "REDEMP_VAL": 100.0,
    "CALLABLE": False,
    "FLOATER": False,
    "INFLATION_LINKED_INDICATOR": False,
    "SINKABLE": False,
}


def list_bond(fake, fields=UST, routes=(f"/isin/{ISIN}", f"/bbgid/{FIGI}", f"{TICKER} Govt")):
    """`fake` knowing one bond under each of `routes`."""
    for route in routes:
        for field, value in fields.items():
            fake.set_reference(route, field, value)
    return fake


def price_bond(fake, clean, day, routes=(f"/isin/{ISIN}", f"/bbgid/{FIGI}", f"{TICKER} Govt")):
    for route in routes:
        fake.quote(route, clean, day)
    return fake


def source(fake, overlay=""):
    """A source on the shipped securities mapping, with `overlay` laid over it."""
    from helixio_connect.bloomberg.mapping import combine, parse, shipped_files

    shipped = "".join(text for name, text in shipped_files() if name == "securities.toml")
    mapping = Mapping(*combine([parse(shipped, "securities.toml"), parse(overlay, "desk.toml")]))
    return BloombergSource(mapping, transport=fake)


def flat_usd(on, rate=0.04):
    pillars = [
        (D(on.year + years, 1, 1), math.exp(-rate * ((D(on.year + years, 1, 1) - on).days / 365.0)))
        for years in (2, 10, 30)
    ]
    return hlx.curves.DiscountCurve(on, pillars)


def with_curve(src, on=MON):
    return hlx.MarketContext(on).with_discount("USD", flat_usd(on)).with_data_source(src)


@pytest.fixture
def today(monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: TUE)
    return TUE


# mapping: the equity rule and futures families


def test_an_equity_name_resolves_by_the_default_ticker_rule():
    row = Mapping.load().equity("AAPL US")
    assert (row.security, row.field, row.scale) == ("AAPL US Equity", "PX_LAST", 1.0)
    assert "default equity rule" in row.source


def test_an_equity_row_overrides_the_rule():
    mapping = Mapping.from_toml(
        """
        [[equity]]
        name = "ACME"
        security = "ACME LN Equity"
        scale = 0.01
        """
    )
    row = mapping.equity("ACME")
    assert (row.security, row.scale) == ("ACME LN Equity", 0.01)
    assert mapping.equity("OTHER US").security == "OTHER US Equity"


def test_the_equity_yellow_key_is_a_rule_an_overlay_can_change():
    mapping = Mapping.from_toml('[rules]\nequity_yellow_key = "Index"\n')
    assert mapping.equity("SPX").security == "SPX Index"


def test_a_mapped_future_family_resolves_its_contract():
    mapping = Mapping.load()
    row = mapping.future(ZN)
    assert (row.key, row.security) == (ZN, "TYH7 Comdty")
    assert mapping.future("CBOT-ZN-2026-12").security == "TYZ6 Comdty"
    assert mapping.future("CBOT-ZB-2031-06").security == "USM1 Comdty"


def test_a_two_digit_year_placeholder_is_filled():
    mapping = Mapping.from_toml(
        '[[future]]\nfamily = "CBOT-ZN"\nsecurity = "TY{month}{year2} Comdty"\n'
    )
    assert mapping.future(ZN).security == "TYH27 Comdty"


def test_an_unmapped_future_family_resolves_to_nothing():
    mapping = Mapping.load()
    assert mapping.future("EUREX-CONF-2027-03") is None
    assert mapping.future("not a contract") is None


def test_a_future_row_is_validated_when_loaded():
    with pytest.raises(MappingError, match="future row 1.*NOPE-XX"):
        Mapping.from_toml('[[future]]\nfamily = "NOPE-XX"\nsecurity = "X{month}{year} Comdty"\n')
    with pytest.raises(MappingError, match="placeholders"):
        Mapping.from_toml('[[future]]\nfamily = "CBOT-ZN"\nsecurity = "TYH7 Comdty"\n')


# mapping: translation tables


def test_a_translation_table_hit():
    mapping = Mapping.load()
    assert mapping.day_count("ACT/ACT") == "ACT/ACT.ICMA"
    assert mapping.frequency(2) == "6M" and mapping.frequency(2.0) == "6M"
    assert mapping.calc_type(26) == 26


def test_a_translation_table_miss_is_none():
    mapping = Mapping.load()
    assert mapping.day_count("ACT/364") is None
    assert mapping.frequency(52) is None
    assert mapping.calc_type(9_999) is None


@pytest.mark.parametrize(
    ("entry", "names"),
    [
        ('[day_count]\n"ACT/ACT" = "ACT/SOMETIMES"\n', ("[day_count] ACT/ACT", "ACT/SOMETIMES")),
        ('[frequency]\n2 = "fortnightly"\n', ("[frequency] 2", "fortnightly")),
        ("[calc_type]\n1 = 9999\n", ("[calc_type] 1", "9999")),
        ('[bond_fields]\ncolour = "COLOUR"\n', ("[bond_fields] colour",)),
        ("[rules]\nequity_yellow_key = 7\n", ("[rules] equity_yellow_key",)),
    ],
)
def test_a_table_entry_helixio_does_not_accept_is_refused_naming_it(entry, names):
    with pytest.raises(MappingError) as caught:
        Mapping.from_toml(entry, "desk.toml")
    assert "desk.toml" in str(caught.value)
    for name in names:
        assert name in str(caught.value)


@pytest.mark.parametrize(
    "description, day_count",
    [
        ("ACT/ACT", "ACT/ACT.ICMA"),
        ("30/360", "30U/360"),
        ("30/360 NON-EOM", "30/360"),
        ("ISMA-30/360", "30E/360"),
        ("ISMA-30/360 NONEOM", "30E/360"),
        ("ACT/365", "ACT/365.FIXED"),
    ],
)
def test_the_shipped_day_counts_translate_corporates(description, day_count):
    assert Mapping.load().day_count(description) == day_count


@pytest.mark.parametrize("description", ["ISDA SWAPS:30/360", "ISDA ACT/ACT"])
def test_a_day_count_no_bond_was_checked_on_is_not_translated(description):
    assert Mapping.load().day_count(description) is None


def test_an_overlay_adds_a_translation_and_keeps_the_rest(tmp_path):
    overlay = tmp_path / "desk.toml"
    overlay.write_text('[day_count]\n"30E/360" = "30E/360"\n', encoding="utf-8")
    mapping = Mapping.load(overlay)
    assert (
        mapping.day_count("30E/360") == "30E/360" and mapping.day_count("ACT/ACT") == "ACT/ACT.ICMA"
    )
    assert Mapping.load().day_count("30E/360") is None


# marks: equity spots and future prices


def marks_demand(src, keys, on=MON):
    return hlx.MarketContext(on).with_data_source(src).demand_of(keys)


def test_an_equity_spot_is_answered_under_its_name_with_its_observed_date():
    fake = FakeTransport().quote("AAPL US Equity", 231.5, MON)
    src = source(fake)
    data = src.fetch(marks_demand(src, [("equity_spot", "AAPL US")]), MON)
    assert data.equity_spots.to_dict() == {"name": ["AAPL US"], "price": [231.5], "observed": [MON]}
    (request,) = fake.requests
    assert isinstance(request, HistoryRequest) and request.securities == ("AAPL US Equity",)


def test_an_equity_override_row_is_asked_and_answered_under_the_helixio_name():
    fake = FakeTransport().quote("ACME LN Equity", 1250.0, MON)
    src = source(fake, '\n[[equity]]\nname = "ACME"\nsecurity = "ACME LN Equity"\nscale = 0.01\n')
    built = hlx.MarketContext(MON).with_data_source(src).fetch([("equity_spot", "ACME")])
    assert built.equity_spot("ACME") == pytest.approx(12.50)


def test_an_unknown_equity_is_a_gap(caplog):
    src = source(FakeTransport())
    with caplog.at_level("WARNING"), pytest.raises(hlx.SnapshotError) as caught:
        hlx.MarketContext(MON).with_data_source(src).fetch([("equity_spot", "NOSUCH US")])
    assert caught.value.gaps.to_dict() == {"family": ["equity_spot"], "key": ["NOSUCH US"]}
    assert "NOSUCH US Equity" in caplog.text


def test_a_configured_future_contract_is_answered():
    fake = FakeTransport().quote("TYH7 Comdty", 111.25, MON)
    src = source(fake)
    built = hlx.MarketContext(MON).with_data_source(src).fetch([("future_price", ZN)])
    assert built.has("future_price", ZN)
    data = src.fetch(marks_demand(src, [("future_price", ZN)]), MON)
    assert data.future_prices.to_dict() == {"contract": [ZN], "price": [111.25], "observed": [MON]}


def test_an_unconfigured_future_family_is_not_asked():
    fake = FakeTransport()
    src = source(fake)
    data = src.fetch(marks_demand(src, [("future_price", "EUREX-CONF-2027-03")]), MON)
    assert fake.requests == [] and len(data.future_prices) == 0


def test_marks_for_today_come_from_reference_data_stamped_by_last_update(today):
    fake = FakeTransport().quote("AAPL US Equity", 231.5, MON).quote("TYH7 Comdty", 111.25, today)
    src = source(fake)
    demand = marks_demand(src, [("equity_spot", "AAPL US"), ("future_price", ZN)], today)
    data = src.fetch(demand, today)
    assert data.equity_spots.to_dict()["observed"] == [MON], "last updated the day before"
    assert data.future_prices.to_dict()["observed"] == [today]
    (request,) = fake.requests
    assert isinstance(request, ReferenceRequest), "one request for both marks"


# bond reference data


def test_a_government_bond_is_booked_from_its_isin():
    fake = list_bond(FakeTransport())
    market = hlx.MarketContext(MON).with_securities_from([ISIN], source(fake), quotes=False)
    spec = market.security(ISIN)
    assert spec.identifier == ISIN and spec.currency == "USD"
    assert spec.coupon == pytest.approx(0.045)
    assert spec.frequency == hlx.dates.Frequency.SemiAnnual
    assert spec.day_count == hlx.dates.DayCountFraction.ActActIcma
    assert (spec.issue, spec.maturity) == (D(2023, 11, 15), D(2033, 11, 15))
    by_hand = hlx.bonds.BondSpec(
        ISIN,
        "USD",
        "2023-11-15",
        "2033-11-15",
        coupon=0.045,
        frequency="6M",
        day_count="ACT/ACT.ICMA",
        settlement_days=1,
        calc_method=1,
    ).to_bond()
    bond = spec.to_bond()
    settles = D(2026, 11, 18)
    assert bond.accrued(settles) == by_hand.accrued(settles)
    assert bond.yield_(98.5, settles) == by_hand.yield_(98.5, settles)
    assert bond.settlement_date(MON) == by_hand.settlement_date(MON)


def test_an_odd_first_coupon_is_stated_as_a_schedule():
    bund = {
        **UST,
        "ID_ISIN": "DE000BU2Z015",
        "ID_BB_GLOBAL": "BBG01HB5J1S4",
        "CRNCY": "EUR",
        "CPN": 2.6,
        "CPN_FREQ": 1,
        "INT_ACC_DT": D(2023, 7, 14),
        "ISSUE_DT": D(2023, 7, 14),
        "FIRST_CPN_DT": D(2024, 8, 15),
        "MATURITY": D(2033, 8, 15),
        "DAYS_TO_SETTLE": 2,
        "CALC_TYP": 60,
        "SECURITY_DES": "DBR 2.6 08/15/33",
    }
    fake = list_bond(FakeTransport(), bund, routes=("/isin/DE000BU2Z015",))
    market = hlx.MarketContext(MON).with_securities_from(
        ["DE000BU2Z015"], source(fake), quotes=False
    )
    # Its long first coupon was paid in 2024. Every flow still to come is regular.
    flows = market.security("DE000BU2Z015").to_bond().flows(MON)
    assert flows["accrual_end"][0] == D(2027, 8, 15)
    assert set(flows["amount"][:-1]) == {2.6}


def test_a_long_first_coupon_not_yet_paid_is_booked(monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: D(2024, 3, 1))
    bund = {
        **UST,
        "ID_ISIN": "DE000BU2Z015",
        "CRNCY": "EUR",
        "CPN": 2.6,
        "CPN_FREQ": 1,
        "INT_ACC_DT": D(2023, 7, 14),
        "FIRST_CPN_DT": D(2024, 8, 15),
        "MATURITY": D(2033, 8, 15),
        "CALC_TYP": 60,
    }
    fake = list_bond(FakeTransport(), bund, routes=("/isin/DE000BU2Z015",))
    specs = source(fake).securities(ask(["DE000BU2Z015"]))
    spec = specs["DE000BU2Z015"]
    assert spec.first_coupon == D(2024, 8, 15)
    flows = spec.to_bond().flows(D(2024, 3, 1))
    assert flows["accrual_end"][0] == D(2024, 8, 15)
    # A full year's coupon and the 32 days from 14 July to 15 August 2023
    # before it, over that notional year's 365: not one regular 2.6.
    assert flows["amount"][0] == pytest.approx(2.6 * (1 + 32 / 365), abs=1e-12)
    assert set(flows["amount"][1:-1]) == {2.6}


def test_a_bond_with_a_regular_first_coupon_states_none():
    spec = source(list_bond(FakeTransport())).securities(ask([ISIN]))[ISIN]
    assert spec.first_coupon is None


def test_a_first_coupon_off_the_regular_schedule_is_refused(caplog):
    odd = {**UST, "FIRST_CPN_DT": D(2024, 6, 3)}
    fake = list_bond(FakeTransport(), odd)
    with caplog.at_level("WARNING"):
        assert source(fake).securities(ask([ISIN])) == {}
    assert "first coupon 2024-06-03 is not on its regular schedule" in caplog.text


# identifier resolution


class ask:  # noqa: N801 - reads as a call
    """What helixio asks a security source."""

    def __init__(self, ids, quotes_as_of=None):
        self.ids, self.quotes_as_of = list(ids), quotes_as_of


def test_an_isin_a_figi_and_a_ticker_reach_the_same_security():
    fake = list_bond(FakeTransport())
    src = source(fake)
    for asked in (ISIN, FIGI, TICKER):
        market = hlx.MarketContext(MON).with_securities_from([asked], src, quotes=False)
        spec = market.security(asked)
        assert spec.identifier == ISIN, asked
        assert FIGI in spec.aliases and "T 4 1/2 11/15/33" in spec.aliases
        assert market.security(ISIN) == spec
    answered = src.securities(ask([TICKER]))
    assert list(answered) == [TICKER], "answered under the identifier as asked"


def test_a_list_of_isins_costs_one_request():
    other = "DE000BU2Z015"
    fake = list_bond(FakeTransport())
    list_bond(
        fake, {**UST, "ID_ISIN": other, "ID_BB_GLOBAL": "BBG01HB5J1S4"}, routes=(f"/isin/{other}",)
    )
    assert set(source(fake).securities(ask([ISIN, other]))) == {ISIN, other}
    (request,) = fake.requests
    assert request.securities == (f"/isin/{ISIN}", f"/isin/{other}")


def test_each_pass_asks_only_what_is_still_unresolved():
    fake = list_bond(FakeTransport())
    source(fake).securities(ask([ISIN, FIGI, TICKER]))
    asked = [r.securities for r in fake.requests]
    assert asked == [
        (f"/isin/{ISIN}", f"/isin/{FIGI}", f"/isin/{TICKER}"),
        (f"/bbgid/{FIGI}", f"/bbgid/{TICKER}"),
        (f"{TICKER} Govt", f"{TICKER} Corp"),
    ]


def test_a_ticker_carrying_its_yellow_key_is_sent_as_written():
    fake = list_bond(FakeTransport(), routes=(f"{TICKER} Govt",))
    assert list(source(fake).securities(ask([f"{TICKER} Govt"]))) == [f"{TICKER} Govt"]
    assert fake.requests[-1].securities == (f"{TICKER} Govt",)


def test_an_identifier_unknown_every_way_is_logged_and_unanswered(caplog):
    fake = list_bond(FakeTransport())
    src = source(fake)
    with caplog.at_level("WARNING"):
        assert list(src.securities(ask([ISIN, "XS0000000000"]))) == [ISIN]
    for attempt in ("/isin/XS0000000000", "/bbgid/XS0000000000", "XS0000000000 Govt", "an ISIN"):
        assert attempt in caplog.text
    assert len(fake.requests) == 3
    with pytest.raises(hlx.SnapshotError) as caught:
        hlx.MarketContext(MON).with_securities_from([ISIN, "XS0000000000"], src, quotes=False)
    assert caught.value.gaps.to_dict() == {"family": ["security"], "key": ["XS0000000000"]}


# static and price together


def test_today_one_request_serves_static_and_price(today):
    fake = price_bond(list_bond(FakeTransport()), 98.5, today)
    filled = with_curve(source(fake), today).with_securities_from([ISIN])
    (request,) = fake.requests
    assert isinstance(request, ReferenceRequest)
    assert {"CPN", "PX_LAST", "LAST_UPDATE_DT"} <= set(request.fields)
    assert filled.has("security", ISIN)
    assert filled.bond_quote(ISIN) == (98.5, hlx.bonds.BondMeasure.CleanPrice)
    assert filled.has("security-spread", ISIN)
    assert set(filled.last_fetch()["status"]) == {"answered"}


def test_a_past_date_adds_one_historical_request():
    fake = price_bond(list_bond(FakeTransport()), 97.25, MON)
    filled = with_curve(source(fake), MON).with_securities_from([ISIN])
    assert [type(r) for r in fake.requests] == [ReferenceRequest, HistoryRequest]
    reference, history = fake.requests
    assert "PX_LAST" not in reference.fields, "the static has no date and no price"
    assert (history.start, history.end) == (MON, MON)
    assert filled.has("security", ISIN) and filled.bond_quote(ISIN) == (
        97.25,
        hlx.bonds.BondMeasure.CleanPrice,
    )
    assert filled.has("security-spread", ISIN)


def test_a_past_date_with_no_print_keeps_the_static_and_reports_the_quote(caplog):
    fake = price_bond(list_bond(FakeTransport()), 97.25, FRI)  # printed Friday, asked Monday
    with caplog.at_level("WARNING"):
        filled = with_curve(source(fake), MON).with_securities_from([ISIN])
    assert filled.has("security", ISIN) and filled.try_bond_quote(ISIN) is None
    report = filled.last_fetch().to_dict()
    assert (report["family"], report["status"]) == (["bond_quote"], ["missing"])


def test_quotes_declined_ask_for_statics_alone():
    fake = price_bond(list_bond(FakeTransport()), 98.5, MON)
    filled = with_curve(source(fake)).with_securities_from([ISIN], quotes=False)
    assert filled.has("security", ISIN) and filled.try_bond_quote(ISIN) is None
    (request,) = fake.requests
    assert "PX_LAST" not in request.fields


def test_a_pricing_source_prices_the_bond_from_that_source(today):
    fake = list_bond(FakeTransport()).quote(f"/isin/{ISIN}@BGN", 98.75, today)
    src = source(fake, '\n[rules]\nbond_pricing_source = "BGN"\n')
    filled = with_curve(src, today).with_securities_from([ISIN])
    assert filled.bond_quote(ISIN) == (98.75, hlx.bonds.BondMeasure.CleanPrice)
    assert fake.requests[-1].securities == (f"/isin/{ISIN}@BGN",)


# refusals


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"FLOATER": True}, "is floating-rate"),
        ({"INFLATION_LINKED_INDICATOR": True}, "is inflation-linked"),
        ({"SINKABLE": True}, "is sinkable"),
        ({"CALLABLE": True}, "is callable"),
        ({"CALLABLE": "Y"}, "is callable"),
        ({"DAY_CNT_DES": "ACT/364"}, "day count 'ACT/364' has no translation"),
        ({"CPN_FREQ": 52}, "coupon frequency 52 has no translation"),
        ({"CALC_TYP": 9_999}, "calculation type 9999 (STREET CONVENTION) has no translation"),
        ({"REDEMP_VAL": 105.0}, "redeems at 105.0, not at par"),
    ],
)
def test_a_bond_the_adapter_cannot_state_is_refused_with_its_reason(change, reason, caplog):
    fake = list_bond(FakeTransport(), {**UST, **change})
    src = source(fake)
    with caplog.at_level("WARNING"):
        assert src.securities(ask([ISIN])) == {}, "no specification, and none approximated"
    assert reason in caplog.text and ISIN in caplog.text
    with pytest.raises(hlx.SnapshotError) as caught:
        hlx.MarketContext(MON).with_securities_from([ISIN], src, quotes=False)
    assert caught.value.gaps.to_dict() == {"family": ["security"], "key": [ISIN]}


# --- a callable bond's call schedule ----------------------------------------------------

CALLABLE_FIXED = {**UST, "CALLABLE": True, "CPN_TYP": "FIXED", "IS_PERPETUAL": False}


def callable_bond(fake, schedule, fields=CALLABLE_FIXED):
    """`fake` knowing a callable UST-shaped bond whose call schedule is `schedule`."""
    list_bond(fake, fields)
    rows = [{"Call Date": date, "Call Price": price} for date, price in schedule]
    for route in (f"/isin/{ISIN}", f"/bbgid/{FIGI}", f"{TICKER} Govt"):
        fake.set_bulk(route, "CALL_SCHEDULE", rows)
    return fake


def bulk_requests(fake):
    return [r for r in fake.requests if isinstance(r, BulkRequest)]


def test_the_mapping_records_the_call_fields_and_rules():
    mapping = Mapping.load()
    assert mapping.bond_field("perpetual") == "IS_PERPETUAL"
    assert mapping.bond_field("coupon_type") == "CPN_TYP"
    assert mapping.rule("bond_answer_callables") is True
    assert mapping.rule("bond_call_schedule_field") == "CALL_SCHEDULE"


@pytest.mark.parametrize("value", ["1", '"yes"', "6"])
def test_an_answer_callables_rule_that_is_not_a_bool_is_refused(value):
    with pytest.raises(MappingError, match="bond_answer_callables"):
        source(FakeTransport(), f"[rules]\nbond_answer_callables = {value}\n")


def test_the_retired_window_rule_is_refused_by_name():
    with pytest.raises(MappingError, match="bond_par_call_window_months: unknown rule"):
        source(FakeTransport(), "[rules]\nbond_par_call_window_months = 6\n")


def test_a_make_whole_bond_with_a_par_call_is_answered_as_the_bullet_with_that_call():
    fake = callable_bond(
        FakeTransport(), [(D(2033, 5, 15), 100.0)], {**CALLABLE_FIXED, "MAKE_WHOLE_CALL": True}
    )
    spec = source(fake).securities(ask([ISIN]))[ISIN]
    assert spec.calls == [(D(2033, 5, 15), 100.0)]
    bullet = source(list_bond(FakeTransport())).securities(ask([ISIN]))[ISIN]
    of = hlx.bonds.BondSpec.of
    assert of(ISIN, spec.to_bond()) == of(ISIN, bullet.to_bond())
    assert len(bulk_requests(fake)) == 1


def test_a_par_call_without_a_make_whole_flag_is_answered():
    fake = callable_bond(FakeTransport(), [(D(2033, 8, 15), 100.0)])
    spec = source(fake).securities(ask([ISIN]))[ISIN]
    assert spec.calls == [(D(2033, 8, 15), 100.0)]


def test_bullets_ask_for_no_call_schedule():
    fake = list_bond(FakeTransport())
    assert ISIN in source(fake).securities(ask([ISIN]))
    assert bulk_requests(fake) == []


def test_an_early_par_call_is_answered():
    early = [(D(2031, 11, 15), 100.0)]
    spec = source(callable_bond(FakeTransport(), early)).securities(ask([ISIN]))[ISIN]
    assert spec.calls == early


def test_a_call_ladder_is_answered_in_date_order():
    ladder = [(D(2032, 11, 15), 100.0), (D(2030, 11, 15), 102.0), (D(2031, 11, 15), 101.0)]
    fake = callable_bond(FakeTransport(), ladder)
    spec = source(fake).securities(ask([ISIN]))[ISIN]
    assert spec.calls == sorted(ladder)
    assert len(bulk_requests(fake)) == 1


def test_a_premium_ladder_is_worst_to_a_call():
    ladder = [(D(2028, 11, 15), 102.0), (D(2030, 11, 15), 101.0), (D(2032, 11, 15), 100.0)]
    src = source(callable_bond(FakeTransport(), ladder))
    spec = src.securities(ask([ISIN]))[ISIN]
    market = hlx.MarketContext(MON).with_discount("USD", flat_usd(MON)).with_securities([spec])
    bond = market.with_bond_quote(ISIN, 106.0, "clean").bond(ISIN)
    date, _ = bond.yield_to_worst()
    assert date in [d for d, _ in ladder]


def test_answer_callables_false_refuses_every_callable(caplog):
    fake = callable_bond(FakeTransport(), [(D(2033, 8, 15), 100.0)])
    with caplog.at_level("WARNING"):
        refused = source(fake, "[rules]\nbond_answer_callables = false\n")
        assert refused.securities(ask([ISIN])) == {}
    assert "is callable" in caplog.text
    assert bulk_requests(fake) == []


@pytest.mark.parametrize(
    ("schedule", "change", "reason"),
    [
        ([], {}, "is callable with an empty call schedule"),
        ([(None, 100.0)], {}, "did not date or price"),
        ([(D(2031, 11, 15), 101.0), (D(2032, 11, 15), None)], {}, "did not date or price"),
        # A step-up is answered with its steps; with no step schedule to read, refused.
        ([(D(2033, 8, 15), 100.0)], {"CPN_TYP": "STEP CPN"}, "has a stepped coupon"),
        ([(D(2033, 8, 15), 100.0)], {"CPN_TYP": "FLOATING"}, "is callable with a FLOATING coupon"),
        ([(D(2033, 8, 15), 100.0)], {"IS_PERPETUAL": True}, "is perpetual"),
    ],
)
def test_a_call_schedule_of_another_shape_is_refused(schedule, change, reason, caplog):
    fake = callable_bond(FakeTransport(), schedule, {**CALLABLE_FIXED, **change})
    with caplog.at_level("WARNING"):
        assert source(fake).securities(ask([ISIN])) == {}
    assert reason in caplog.text and ISIN in caplog.text


def test_a_refused_bond_asks_for_no_call_schedule_it_cannot_use():
    fake = callable_bond(
        FakeTransport(), [(D(2033, 8, 15), 100.0)], {**CALLABLE_FIXED, "FLOATER": True}
    )
    assert source(fake).securities(ask([ISIN])) == {}
    assert bulk_requests(fake) == []


# --- a fixed-to-floating bond, read to its switch ---------------------------------------

SWITCH = D(2032, 11, 15)
BANK = {
    **UST,
    "CALC_TYP": 1010,
    "CALC_TYP_DES": "FIX-TO-FLOAT BONDS",
    "CALLABLE": True,
    "CPN_TYP": "VARIABLE",
    "IS_PERPETUAL": False,
    "COUPON_TYPE_RESET_DATE": SWITCH,
    "RESET_IDX": "SOFRRATE",
    "FLT_SPREAD": 128.0,
}


def bank_bond(schedule=((SWITCH, 100.0),), change=None):
    """`fake` knowing a UST-shaped bank bond fixed until a year before
    maturity, then SOFR + 1.28%, callable from its switch."""
    return callable_bond(FakeTransport(), list(schedule), {**BANK, **(change or {})})


def test_a_fixed_to_floating_bond_is_answered_with_its_switch():
    spec = source(bank_bond()).securities(ask([ISIN]))[ISIN]
    assert spec.switch == {"date": SWITCH, "index": "USD-SOFR", "margin": pytest.approx(0.0128)}
    assert spec.maturity == D(2033, 11, 15)
    assert spec.coupon == pytest.approx(0.045)
    assert spec.calls == []
    assert spec.to_bond().maturity() == SWITCH


def test_calls_on_or_after_the_switch_are_not_stated():
    later = [(SWITCH, 100.0), (D(2033, 5, 15), 100.0)]
    spec = source(bank_bond(later)).securities(ask([ISIN]))[ISIN]
    assert spec.switch["date"] == SWITCH and spec.calls == []


def test_a_fixed_to_floating_bond_is_read_to_its_switch():
    spec = source(bank_bond()).securities(ask([ISIN]))[ISIN]
    market = hlx.MarketContext(MON).with_discount("USD", flat_usd(MON)).with_securities([spec])
    bond = market.with_bond_quote(ISIN, 100.75, "clean").bond(ISIN)
    assert bond.call_date == SWITCH
    assert bond.yield_to_maturity() == bond.yield_to_call()


@pytest.mark.parametrize(
    ("schedule", "change", "reason"),
    [
        (
            [(D(2031, 11, 15), 100.0)],
            {},
            "is callable on 2031-11-15, before its switch to floating on 2032-11-15",
        ),
        (
            [(SWITCH, 100.0)],
            {"RESET_IDX": "US0003M"},
            "floating index 'US0003M' has no translation",
        ),
        (
            [(D(2032, 12, 1), 100.0)],
            {"COUPON_TYPE_RESET_DATE": D(2032, 12, 1)},
            "switches to floating on 2032-12-01, which is not one of its regular coupon dates",
        ),
        (
            [(SWITCH, 100.0)],
            {"COUPON_TYPE_RESET_DATE": None},
            "is fixed-to-floating with no switch date",
        ),
        ([(SWITCH, 100.0)], {"FLT_SPREAD": None}, "is fixed-to-floating with no floating margin"),
        ([(SWITCH, 100.0)], {"IS_PERPETUAL": True}, "is perpetual"),
    ],
)
def test_a_fixed_to_floating_bond_that_cannot_be_stated_is_refused(
    schedule, change, reason, caplog
):
    with caplog.at_level("WARNING"):
        assert source(bank_bond(schedule, change)).securities(ask([ISIN])) == {}
    assert reason in caplog.text and ISIN in caplog.text


def test_an_unlisted_fixed_to_floating_type_stays_untranslated(caplog):
    fake = bank_bond(change={"CALC_TYP": 1469, "CALC_TYP_DES": "FIX-TO-VARIABLE BD"})
    with caplog.at_level("WARNING"):
        assert source(fake).securities(ask([ISIN])) == {}
    assert "calculation type 1469 (FIX-TO-VARIABLE BD) has no translation" in caplog.text


def test_the_mapping_records_the_switch_fields_and_tables():
    mapping = Mapping.load()
    assert mapping.bond_field("switch_date") == "COUPON_TYPE_RESET_DATE"
    assert mapping.bond_field("floating_index") == "RESET_IDX"
    assert mapping.bond_field("floating_margin") == "FLT_SPREAD"
    assert mapping.fixed_to_floating_calc_type(1010) == 1
    assert mapping.fixed_to_floating_calc_type(1) is None
    assert mapping.floating_index("SOFRRATE") == "USD-SOFR"


@pytest.mark.parametrize(
    ("overlay", "match"),
    [
        ('[floating_index]\n"LIBOR" = "USD-LIBOR-3M"\n', "not a rate index helixio registers"),
        (
            "[fixed_to_floating_calc_type]\n1010 = 9999\n",
            "not a calculation type helixio registers",
        ),
        ("[fixed_to_floating_calc_type]\nabc = 1\n", "calculation-type code"),
    ],
)
def test_a_switch_table_entry_helixio_cannot_use_is_refused(overlay, match):
    with pytest.raises(MappingError, match=match):
        source(FakeTransport(), overlay)


# bond quotes through fetch


def held(src, on=MON):
    spec = src.securities(ask([ISIN]))[ISIN]
    return with_curve(src, on).with_securities([spec])


def test_a_demanded_bond_quote_is_answered_as_a_clean_price_with_its_observed_date():
    fake = price_bond(list_bond(FakeTransport()), 97.25, MON)
    src = source(fake)
    market = held(src)
    data = src.fetch(market.demand_of([("bond_quote", ISIN)]), MON)
    assert data.bond_quotes.to_dict() == {
        "id": [ISIN],
        "value": [97.25],
        "measure": ["clean"],
        "observed": [MON],
    }
    built = market.fetch([("bond_quote", ISIN)])
    assert built.bond_quote(ISIN) == (97.25, hlx.bonds.BondMeasure.CleanPrice) and built.has(
        "security-spread", ISIN
    )


def test_todays_bond_quote_is_stamped_from_its_last_update(today):
    fake = price_bond(list_bond(FakeTransport()), 98.5, MON)  # last updated yesterday
    src = source(fake)
    data = src.fetch(held(src, today).demand_of([("bond_quote", ISIN)]), today)
    assert data.bond_quotes.to_dict()["observed"] == [MON]


def test_a_bond_with_no_price_that_day_is_a_gap(caplog):
    fake = price_bond(list_bond(FakeTransport()), 97.25, FRI)
    src = source(fake)
    with caplog.at_level("WARNING"), pytest.raises(hlx.SnapshotError) as caught:
        held(src).fetch([("bond_quote", ISIN)])
    assert caught.value.gaps.to_dict() == {"family": ["bond_quote"], "key": [ISIN]}
    assert ISIN in caplog.text and "2026-11-16" in caplog.text


# end to end


def test_a_keyed_fetch_of_a_quote_and_its_curve_builds_the_market_the_bond_values_on():
    from helixio_connect import synthetic_transport

    fake = price_bond(list_bond(synthetic_transport(MON)), 97.25, MON)
    src = BloombergSource(transport=fake)
    built = (
        hlx.MarketContext(MON)
        .with_data_source(src)
        .fetch([("bond_quote", ISIN), ("discount", "USD")])
    )
    assert built.has("security", ISIN), "the security is fetched first"
    assert built.has("discount", "USD")
    assert built.bond_quote(ISIN) == (97.25, hlx.bonds.BondMeasure.CleanPrice)
    assert built.has("security-spread", ISIN)
    assert set(built.last_fetch()["status"]) == {"answered"}

    bond = built.security(ISIN).to_bond()
    on_quote = hlx.products.callable_bond(bond, [], security_spread=ISIN)
    book = hlx.Book().add("BOND-1", on_quote, 1.0).attach_market(built)
    # The quote is the value at settlement, T+1: the book on Monday is that
    # dirty price discounted back from Tuesday, at the curve and the spread
    # (its time here on ACT/365, not quite the flat spread's own measure).
    settles = bond.settlement_date(MON)
    assert settles == TUE
    dirty = 97.25 + bond.accrued(settles)
    spread = built.bond(ISIN).z_spread()
    back = built.discount_factor("USD", settles) * math.exp(-spread * (settles - MON).days / 365)
    assert book.npv() == pytest.approx(dirty * back, rel=1e-7)


def test_a_security_the_source_cannot_serve_stops_the_fetch():
    from helixio_connect import synthetic_transport

    fake = synthetic_transport(MON)
    src = BloombergSource(transport=fake)
    before = len(fake.requests)
    with pytest.raises(hlx.SnapshotError, match="XS0000000000"):
        hlx.MarketContext(MON).with_data_source(src).fetch(
            [("bond_quote", "XS0000000000"), ("discount", "USD")]
        )
    assert all(isinstance(r, ReferenceRequest) for r in fake.requests[before:]), (
        "no market data asked"
    )


# the equity reference table

AAPL = {
    "PARSEKYABLE_DES": "AAPL US Equity",
    "CRNCY": "USD",
    "EXCH_CODE": "US",
    "COUNTRY_ISO": "US",
    "GICS_SECTOR_NAME": "Information Technology",
}
VOD = {
    "PARSEKYABLE_DES": "VOD LN Equity",
    "CRNCY": "GBp",
    "EXCH_CODE": "LN",
    "COUNTRY_ISO": "GB",
    "GICS_SECTOR_NAME": "Communication Services",
}


def list_equity(fake, security, fields):
    for field, value in fields.items():
        fake.set_reference(security, field, value)
    return fake


def test_the_equity_reference_table_has_one_row_per_name_and_the_stated_columns():
    from helixio_connect import equity_reference

    fake = list_equity(list_equity(FakeTransport(), "AAPL US Equity", AAPL), "VOD LN Equity", VOD)
    table = equity_reference(["AAPL US", "VOD LN"], source(fake))
    assert isinstance(table, hlx.Records)
    assert table.to_dict() == {
        "name": ["AAPL US", "VOD LN"],
        "security": ["AAPL US Equity", "VOD LN Equity"],
        "currency": ["USD", "GBp"],
        "exchange": ["US", "LN"],
        "country": ["US", "GB"],
        "sector": ["Information Technology", "Communication Services"],
    }
    assert table.column_kinds == [hlx.ColumnKind.Text] * 6
    (request,) = fake.requests
    assert isinstance(request, ReferenceRequest), "the whole table is one reference request"
    assert request.securities == ("AAPL US Equity", "VOD LN Equity")


def test_an_unknown_equity_name_is_left_out_of_the_table_and_named_in_a_warning(caplog):
    from helixio_connect import equity_reference

    fake = list_equity(FakeTransport(), "AAPL US Equity", AAPL)
    with caplog.at_level("WARNING"):
        table = equity_reference(["AAPL US", "NOSUCH US"], source(fake))
    assert table["name"] == ["AAPL US"]
    assert "NOSUCH US" in caplog.text and "NOSUCH US Equity" in caplog.text
    assert "AAPL US" not in caplog.text


def test_an_equity_reference_name_resolves_through_its_mapping_row():
    from helixio_connect import equity_reference

    fake = list_equity(FakeTransport(), "VOD LN Equity", VOD)
    src = source(fake, '\n[[equity]]\nname = "VODAFONE"\nsecurity = "VOD LN Equity"\n')
    table = equity_reference(["VODAFONE"], src)
    assert (table["name"], table["security"]) == (["VODAFONE"], ["VOD LN Equity"])


def test_a_field_bloomberg_does_not_hold_for_a_known_equity_is_an_absent_cell():
    from helixio_connect import equity_reference

    fund = {k: v for k, v in AAPL.items() if k != "GICS_SECTOR_NAME"}
    table = equity_reference(
        ["SPY US"], source(list_equity(FakeTransport(), "SPY US Equity", fund))
    )
    assert (table["name"], table["sector"]) == (["SPY US"], [""])


def test_an_equity_reference_table_of_no_known_name_keeps_its_columns(caplog):
    from helixio_connect import equity_reference

    with caplog.at_level("WARNING"):
        table = equity_reference(["NOSUCH US"], source(FakeTransport()))
    assert len(table) == 0
    assert table.columns == ["name", "security", "currency", "exchange", "country", "sector"]


def test_an_overlay_adds_an_equity_reference_column_but_not_one_called_name():
    from helixio_connect import equity_reference

    fake = list_equity(FakeTransport(), "AAPL US Equity", {**AAPL, "ID_ISIN": "US0378331005"})
    table = equity_reference(["AAPL US"], source(fake, '\n[equity_reference]\nisin = "ID_ISIN"\n'))
    assert table["isin"] == ["US0378331005"]
    with pytest.raises(MappingError, match="name column"):
        Mapping.from_toml('[equity_reference]\nname = "NAME"\n')
