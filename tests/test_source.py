"""`BloombergSource` on the fake transport: fetch, recipes, errors and pickling."""

import contextlib
import datetime
import pickle

import helixio as hlx
import pytest

import helixio_connect.bloomberg.source as source_module
from helixio_connect import BloombergError, BloombergSource, FakeTransport, Mapping
from helixio_connect.bloomberg.transport import HistoryRequest, ReferenceRequest

D = datetime.date
FRI, MON, TUE = D(2026, 11, 13), D(2026, 11, 16), D(2026, 11, 17)

MAPPING = Mapping.from_toml(
    """
    [[strip]]
    template = "USD-SOFR-OIS"
    locator = "1Y"
    security = "US1 Curncy"
    scale = 0.01

    [[strip]]
    template = "USD-SOFR-OIS"
    locator = "5Y"
    security = "US5 Curncy"
    scale = 0.01

    [[strip]]
    template = "USD-SOFR-OIS"
    locator = "10Y"
    security = "US10 Curncy"
    scale = 0.01

    [[strip]]
    template = "EUR-ESTR-OIS"
    locator = "5Y"
    security = "EU5 Curncy"
    scale = 0.01

    [[strip]]
    template = "EUR-USD-FXSWAP"
    locator = "1M"
    security = "EUR1M Curncy"
    scale = 1.0
    quote = "points"
    divisor = 10000.0
    pair = "EUR/USD"

    [[strip]]
    template = "EUR-USD-ESTR-SOFR-BASIS"
    locator = "5Y"
    security = "EUBS5 Curncy"
    scale = 0.0001

    [[fixing]]
    series = "USD-SOFR"
    security = "SOFR Index"
    scale = 0.01

    [[fx]]
    pair = "EUR/USD"
    security = "EURUSD Curncy"

    [[recipe]]
    key = "USD"
    currency = "USD"
    discount = [["deposit", "USD-SOFR-DEPO"], ["swaps", "USD-SOFR-OIS"]]
    projection = { SOFR = "telescoping" }

    [[recipe]]
    key = "EUR"
    currency = "EUR"
    discount = [["swaps", "EUR-ESTR-OIS"]]
    projection = { ESTR = "telescoping", EURIBOR = "EUR-EURIBOR-3M-IRS" }

    [[recipe]]
    key = "EUR-CSA-USD"
    currency = "EUR"
    discount = [["fx_swaps", "EUR-USD-FXSWAP"], ["basis", "EUR-USD-ESTR-SOFR-BASIS"]]

    [[recipe]]
    key = "GBP"
    currency = "GBP"
    discount = [["swaps", "GBP-SONIA-OIS"]]
    """,
    "test.toml",
)


def filled(day=MON):
    return (
        FakeTransport()
        .quote("US1 Curncy", 3.80, day)
        .quote("US5 Curncy", 3.95, day)
        .quote("US10 Curncy", 4.10, day)
        .quote("EU5 Curncy", 2.50, day)
        .quote("EUR1M Curncy", 42.0, day)
        .quote("EUBS5 Curncy", -12.0, day)
        .quote("EURUSD Curncy", 1.1000, day)
    )


def source(fake, **settings):
    return BloombergSource(MAPPING, transport=fake, **settings)


def market(src, as_of=MON):
    return hlx.MarketContext(as_of).with_data_source(src)


def demand(src, keys, as_of=MON):
    """The demand a market states for `keys` once it holds the source's recipes."""
    seen = []

    class Recording:
        def recipes(self, ask):
            return src.recipes(ask)

        def fetch(self, demand, as_of):
            seen.append(demand)
            return src.fetch(demand, as_of)

    with contextlib.suppress(hlx.SnapshotError):
        market(Recording(), as_of).fetch(keys)
    # Stating the demand fetched it: forget that, so the fetch a test goes on
    # to make asks the vendor as a first fetch does.
    if src.cache is not None:
        src.cache.clear()
    return seen[0]


def strips(data):
    table = data.strips.to_dict()
    out = {}
    for template, observed, locator, value in zip(
        table["template"], table["observed"], table["locator"], table["value"], strict=True
    ):
        out.setdefault(template, {"observed": observed, "entries": {}})["entries"][locator] = value
    return out


@pytest.fixture
def today(monkeypatch):
    """Pin the source's idea of today to TUE."""
    monkeypatch.setattr(source_module, "_today", lambda: TUE)
    return TUE


# fetch: units, stamps, gaps


def test_rates_are_returned_as_decimals():
    src = source(filled())
    data = src.fetch(demand(src, [("discount", "USD")]), MON)
    entries = strips(data)["USD-SOFR-OIS"]["entries"]
    assert entries == pytest.approx({"1Y": 0.0380, "5Y": 0.0395, "10Y": 0.0410}, abs=1e-12)


def test_a_past_date_is_read_from_its_own_history_and_stamped_with_itself():
    fake = filled()
    src = source(fake)
    data = src.fetch(demand(src, [("discount", "USD"), ("fx", "EUR/USD")]), MON)
    assert strips(data)["USD-SOFR-OIS"]["observed"] == MON
    assert data.fx.to_dict() == {"pair": ["EUR/USD"], "rate": [1.1], "observed": [MON]}
    marks = fake.requests[-1]
    assert isinstance(marks, HistoryRequest) and (marks.start, marks.end) == (MON, MON)
    assert not any(isinstance(r, ReferenceRequest) for r in fake.requests)


def test_today_is_read_from_reference_data_and_stamped_from_the_last_update(today):
    fake = filled(today).quote("EURUSD Curncy", 1.1, MON)  # last updated the day before
    src = source(fake)
    asked = demand(src, [("discount", "USD"), ("fx", "EUR/USD")], today)
    fake.requests.clear()
    data = src.fetch(asked, today)
    assert strips(data)["USD-SOFR-OIS"]["observed"] == today
    assert data.fx.to_dict()["observed"] == [MON]
    (request,) = [r for r in fake.requests if isinstance(r, ReferenceRequest)]
    assert request.fields == ("PX_LAST", "LAST_UPDATE_DT")
    assert not any(isinstance(r, HistoryRequest) for r in fake.requests)


def test_a_strip_is_stamped_with_its_latest_pillar(today):
    fake = filled(MON).quote("US10 Curncy", 4.10, today)
    src = source(fake)
    data = src.fetch(demand(src, [("discount", "USD")], today), today)
    assert strips(data)["USD-SOFR-OIS"]["observed"] == today
    assert set(strips(data)["USD-SOFR-OIS"]["entries"]) == {"1Y", "5Y", "10Y"}


def test_a_value_with_no_last_update_date_is_left_out(today, caplog):
    fake = filled(today).set_reference("US5 Curncy", "LAST_UPDATE_DT", "")
    del fake._reference[("US5 Curncy", "LAST_UPDATE_DT")]
    src = source(fake, incomplete="warn")
    with caplog.at_level("WARNING"):
        data = src.fetch(demand(src, [("discount", "USD")], today), today)
    assert set(strips(data)["USD-SOFR-OIS"]["entries"]) == {"1Y", "10Y"}
    assert "US5 Curncy" in caplog.text and "LAST_UPDATE_DT" in caplog.text


def test_a_pillar_with_no_print_on_a_past_date_is_omitted_not_filled(caplog):
    fake = filled(MON)
    fake._history[("US5 Curncy", "PX_LAST")] = {FRI: 3.90, TUE: 3.99}  # around MON, not on it
    src = source(fake, incomplete="warn")
    with caplog.at_level("WARNING"):
        data = src.fetch(demand(src, [("discount", "USD")]), MON)
    assert set(strips(data)["USD-SOFR-OIS"]["entries"]) == {"1Y", "10Y"}
    assert "US5 Curncy" in caplog.text and "USD-SOFR-OIS:5Y" in caplog.text


def test_a_strip_with_no_data_is_absent_and_helixio_reports_the_gap():
    fake = FakeTransport().quote("EU5 Curncy", 2.5, MON)
    src = source(fake)
    asked = demand(src, [("discount", "USD")])
    assert "USD-SOFR-OIS" not in strips(src.fetch(asked, MON))
    with pytest.raises(hlx.SnapshotError) as caught:
        market(src).fetch([("discount", "USD")])
    gaps = caught.value.gaps.to_dict()
    assert gaps["family"] == ["strip"] and "USD-SOFR-OIS" in gaps["key"][0]


def test_only_demanded_templates_are_answered_and_asked():
    fake = filled()
    src = source(fake)
    data = src.fetch(demand(src, [("discount", "USD")]), MON)
    assert set(strips(data)) == {"USD-SOFR-OIS"}
    assert len(data.fx) == 0 and len(data.fixings) == 0
    assert fake.requests[-1].securities == ("US1 Curncy", "US5 Curncy", "US10 Curncy")


def test_an_unmapped_template_sends_no_request():
    fake = filled()
    src = source(fake)
    # helixio's own GBP recipe is demanded; the mapping has no GBP rows at all.
    asked = demand(src, [("discount", "GBP")])
    assert len(asked.strips) > 0
    fake.requests.clear()
    data = src.fetch(asked, MON)
    assert fake.requests == [] and len(data.strips) == 0


def test_an_unmapped_pair_and_series_send_no_request():
    fake = filled()
    src = source(fake)
    asked = market(src).demand_of([("fx", "GBP/USD"), ("fixing", "EUR-ESTR@2026-11-12")])
    data = src.fetch(asked, MON)
    assert fake.requests == []
    assert len(data.fx) == 0 and len(data.fixings) == 0


def test_the_whole_demand_is_one_request_for_marks_and_one_for_fixings():
    fake = filled()
    for day in (D(2026, 11, 10), D(2026, 11, 11), D(2026, 11, 12)):
        fake.set_history("SOFR Index", "PX_LAST", day, 4.31)
    src = source(fake)
    asked = market(src).demand_of(
        [("discount", "EUR"), ("fx", "EUR/USD")]
        + [("fixing", f"USD-SOFR@2026-11-{d}") for d in (10, 12)]
    )
    fake.requests.clear()
    data = src.fetch(asked, MON)
    assert len(fake.requests) == 2
    fixings = data.fixings.to_dict()
    assert fixings["date"] == [D(2026, 11, 10), D(2026, 11, 12)], "only the demanded prints"
    assert fixings["value"] == pytest.approx([0.0431, 0.0431])


def test_a_fixing_with_no_print_is_a_gap(caplog):
    fake = filled().set_history("SOFR Index", "PX_LAST", D(2026, 11, 10), 4.31)
    src = source(fake)
    asked = market(src).demand_of(
        [("fixing", "USD-SOFR@2026-11-10"), ("fixing", "USD-SOFR@2026-11-11")]
    )
    with caplog.at_level("WARNING"):
        data = src.fetch(asked, MON)
    assert data.fixings.to_dict()["date"] == [D(2026, 11, 10)]
    assert "SOFR Index" in caplog.text and "2026-11-11" in caplog.text


def test_an_fx_fixing_is_served_from_its_own_date_unscaled(caplog):
    mapping = Mapping.from_toml(
        '[fixing]\n"FX-USDKRW" = { security = "KRWFIX Index", scale = 1 }\n', "test.toml"
    )
    fake = FakeTransport().set_history("KRWFIX Index", "PX_LAST", D(2026, 11, 10), 1432.5)
    src = BloombergSource(mapping, transport=fake)
    asked = market(src).demand_of(
        [("fixing", "FX-USDKRW@2026-11-10"), ("fixing", "FX-USDKRW@2026-11-11")]
    )
    with caplog.at_level("WARNING"):
        data = src.fetch(asked, MON)
    fixings = data.fixings.to_dict()
    assert fixings["series"] == ["FX-USDKRW"] and fixings["date"] == [D(2026, 11, 10)]
    assert fixings["value"] == pytest.approx([1432.5])
    assert "KRWFIX Index" in caplog.text and "2026-11-11" in caplog.text


def test_a_price_index_print_is_matched_by_its_month():
    """helixio keys a CPI print by the first of its month; Bloomberg dates it
    at the month's end."""
    mapping = Mapping.from_toml(
        '[fixing]\n"US-CPI-U" = { security = "CPURNSA Index", scale = 1 }\n', "test.toml"
    )
    fake = (
        FakeTransport()
        .set_history("CPURNSA Index", "PX_LAST", D(2026, 8, 31), 322.1)
        .set_history("CPURNSA Index", "PX_LAST", D(2026, 9, 30), 323.4)
    )
    src = BloombergSource(mapping, transport=fake)
    asked = market(src).demand_of(
        [("fixing", "US-CPI-U@2026-08-01"), ("fixing", "US-CPI-U@2026-09-01")]
    )
    fixings = src.fetch(asked, MON).fixings.to_dict()
    assert fixings["date"] == [D(2026, 8, 1), D(2026, 9, 1)]
    assert fixings["value"] == pytest.approx([322.1, 323.4])
    assert (fake.requests[-1].start, fake.requests[-1].end) == (D(2026, 8, 1), D(2026, 9, 30))


# FX-swap points and the hidden spot


def test_points_become_the_far_outright_with_a_spot_the_demand_did_not_name():
    fake = filled()
    src = source(fake)
    # A market that already holds the spot does not demand it again.
    holding = market(src).with_fx_rates({"EUR/USD": 1.25})
    seen = []

    class Recording:
        recipes = src.recipes

        def fetch(self, demand, as_of):
            seen.append(demand)
            return src.fetch(demand, as_of)

    holding.with_data_source(Recording()).fetch([("discount", "EUR-CSA-USD")])
    (asked,) = seen
    assert asked.fx == [], "the demand names no spot"
    src.cache.clear()
    fake.requests.clear()
    data = src.fetch(asked, MON)
    assert strips(data)["EUR-USD-FXSWAP"]["entries"] == pytest.approx({"1M": 1.1042}, abs=1e-12)
    assert strips(data)["EUR-USD-ESTR-SOFR-BASIS"]["entries"] == pytest.approx({"5Y": -0.0012})
    assert len(data.fx) == 0, "the spot is fetched, not answered"
    (request,) = fake.requests
    assert "EURUSD Curncy" in request.securities, "in the same request as the points"


def test_a_demanded_spot_is_answered_and_used_for_the_points():
    src = source(filled())
    asked = demand(src, [("discount", "EUR-CSA-USD"), ("fx", "EUR/USD")])
    data = src.fetch(asked, MON)
    assert data.fx.to_dict()["pair"] == ["EUR/USD"]
    assert strips(data)["EUR-USD-FXSWAP"]["entries"] == pytest.approx({"1M": 1.1042}, abs=1e-12)


def test_points_with_no_spot_are_left_out(caplog):
    fake = filled()
    del fake._history[("EURUSD Curncy", "PX_LAST")]
    src = source(fake)
    with caplog.at_level("WARNING"):
        data = src.fetch(demand(src, [("discount", "EUR-CSA-USD")]), MON)
    assert "EUR-USD-FXSWAP" not in strips(data)
    assert "EUR1M Curncy" in caplog.text and "EUR/USD" in caplog.text


# recipes


def served(src, as_of=MON):
    ask = market(src, as_of).demand_of([("discount", "USD")]).recipe_ask()
    return {spec.key: spec for spec in src.recipes(ask)}


def test_a_configured_key_gets_a_recipe_naming_only_mapped_templates():
    recipes = served(source(filled()))
    usd = recipes["USD"].to_recipe().discount_segments().to_dict()
    assert usd["template"] == ["USD-SOFR-OIS"], "the unmapped deposit segment is dropped"
    eur = recipes["EUR"].to_recipe()
    assert eur.discount_segments().to_dict()["template"] == ["EUR-ESTR-OIS"]
    assert "EUR-EURIBOR-3M-IRS" not in str(eur), "an unmapped own-strip projection is dropped"


def test_an_unconfigured_key_and_an_unanswerable_recipe_get_none():
    recipes = served(source(filled()))
    assert "JPY" not in recipes, "never configured"
    assert "GBP" not in recipes, "configured, but none of its templates has rows"
    assert set(recipes) == {"USD", "EUR", "EUR-CSA-USD"}


def test_helixio_accepts_every_recipe_the_source_serves():
    src = source(filled())
    for spec in served(src).values():
        assert isinstance(spec, hlx.curves.RecipeSpec)
        spec.to_recipe()
    built = market(src).fetch([("discount", "USD")])
    assert built.recipe("USD").discount_segments().to_dict()["template"] == ["USD-SOFR-OIS"]
    assert built.has("discount", "USD")


def test_the_shipped_recipes_are_all_accepted():
    for spec in served(BloombergSource(transport=FakeTransport())).values():
        spec.to_recipe()


# errors


def test_a_transport_failure_reaches_helixio_as_a_source_error_with_its_cause():
    src = source(filled().fail("cannot connect to Bloomberg at localhost:8194"))
    with pytest.raises(hlx.SourceError, match="BloombergSource") as caught:
        market(src).fetch([("discount", "USD")])
    assert isinstance(caught.value.__cause__, BloombergError)
    assert "localhost:8194" in str(caught.value.__cause__)
    assert not hasattr(caught.value, "gaps"), "a failure is not a gap"


def test_a_failure_returns_no_partial_answer():
    src = source(filled().fail("timed out after 30s"))
    with pytest.raises(BloombergError, match="timed out"):
        src.fetch(demand(source(filled()), [("discount", "USD")]), MON)


def test_an_unknown_security_is_a_gap_and_a_warning_and_raises_nothing(caplog):
    fake = filled()
    for table in (fake._reference, fake._history):
        for key in [k for k in table if k[0] == "US5 Curncy"]:
            del table[key]
    src = source(fake, incomplete="warn")
    with caplog.at_level("WARNING"):
        built = market(src).fetch([("discount", "USD")])
    assert built.has("discount", "USD"), "the other pillars still build the curve"
    assert "US5 Curncy" in caplog.text and "USD-SOFR-OIS:5Y" in caplog.text

    del fake._history[("EURUSD Curncy", "PX_LAST")]
    with pytest.raises(hlx.SnapshotError) as caught:
        market(src).fetch([("fx", "EUR/USD")])
    assert caught.value.gaps.to_dict() == {"family": ["fx"], "key": ["EUR/USD"]}


# pickling and lazy connection


def test_the_source_builds_no_transport_until_it_fetches():
    src = BloombergSource(MAPPING, host="bbg-host", port=8195, timeout=5.0)
    assert not src.transport_built
    src.recipes(None)
    assert not src.transport_built, "recipes come from the mapping alone"
    transport = src.transport
    assert src.transport_built and not transport.connected
    assert (transport.host, transport.port, transport.timeout) == ("bbg-host", 8195, 5.0)


def test_a_market_carrying_the_source_pickles_without_building_a_transport():
    src = BloombergSource(MAPPING, host="bbg-host", port=8195)
    sourced = hlx.MarketContext(MON).with_data_source(src)
    back = pickle.loads(pickle.dumps(sourced))
    restored = back.data_source()
    assert restored == src and restored is not src
    assert not src.transport_built and not restored.transport_built


def test_a_pickle_drops_a_transport_the_source_built_itself():
    src = BloombergSource(MAPPING)
    _ = src.transport
    back = pickle.loads(pickle.dumps(src))
    assert src.transport_built and not back.transport_built and back == src


def test_a_given_transport_is_kept_as_given_through_a_pickle():
    fake = filled()
    src = source(fake)
    assert src.transport is fake
    built = market(src).fetch([("discount", "USD")])
    back = pickle.loads(pickle.dumps(built))
    assert back.data_source() == src
    assert back.contents() == built.contents()


def test_sources_differing_in_configuration_are_not_equal():
    assert BloombergSource(MAPPING) == BloombergSource(MAPPING)
    assert BloombergSource(MAPPING) != BloombergSource(MAPPING, port=8195)
    assert BloombergSource(MAPPING) != source(FakeTransport())
    assert BloombergSource(MAPPING) != BloombergSource(MAPPING, incomplete="warn")


# --- credit curves --------------------------------------------------------------

TURKEY = "TURKEY/SeniorUnSec/CR14/USD"
CDX_45 = "CDX.NA.IG.45v1"
TURKEY_TENORS = ("1Y", "2Y", "3Y", "5Y", "7Y", "10Y")

CREDIT_MAPPING = Mapping.from_toml(
    """
    [strip."USD-SOFR-OIS"]
    scale = 0.01
    pillars = { 1Y = "US1 Curncy", 5Y = "US5 Curncy", 10Y = "US10 Curncy" }

    [fx]
    "EUR/USD" = "EURUSD Curncy"

    [[recipe]]
    key = "USD"
    currency = "USD"
    discount = [["swaps", "USD-SOFR-OIS"]]
    projection = { SOFR = "telescoping" }

    [credit."TURKEY/SeniorUnSec/CR14/USD"]
    quote = "upfront"
    field = "UPFRONT_LAST"
    scale = 0.01
    coupon = 0.01
    recovery_field = "CDS_RECOVERY_RT"

    [credit."TURKEY/SeniorUnSec/CR14/USD".pillars]
    1Y = "TURK1 Curncy"
    2Y = "TURK2 Curncy"
    3Y = "TURK3 Curncy"
    5Y = "TURK5 Curncy"
    7Y = "TURK7 Curncy"
    10Y = "TURK10 Curncy"

    [credit_index."CDX.NA.IG"]
    quote = "spread"
    scale = 0.0001
    recovery_field = "CDS_RECOVERY_RT"
    security = "CDX S{series} {tenor} Corp"
    tenors = ["3Y", "5Y"]
    """,
    "credit.toml",
)


def with_credit(day=MON):
    fake = filled(day)
    for tenor in TURKEY_TENORS:
        years = int(tenor[:-1])
        fake.quote(f"TURK{years} Curncy", 0.5 * years, day, "UPFRONT_LAST")
    fake.set_reference("TURK1 Curncy", "CDS_RECOVERY_RT", 0.25)
    fake.quote("CDX S45 3Y Corp", 40.0, day).quote("CDX S45 5Y Corp", 60.0, day)
    fake.set_reference("CDX S45 3Y Corp", "CDS_RECOVERY_RT", 0.4)
    return fake


def credit_source(fake, **settings):
    return BloombergSource(CREDIT_MAPPING, transport=fake, **settings)


def ladders(data):
    table = data.credit.to_dict()
    out = {}
    for i, identity in enumerate(table["credit"]):
        curve = out.setdefault(
            identity,
            {
                "observed": table["observed"][i],
                "recovery": table["recovery"][i],
                "coupon": table["coupon"][i],
                "quotes": {},
                "kinds": set(),
            },
        )
        curve["quotes"][table["tenor"][i]] = table["quote"][i]
        curve["kinds"].add(table["kind"][i])
    return out


CREDIT_KEYS = [("credit", TURKEY), ("credit", CDX_45), ("fx", "EUR/USD")]


def test_a_mapped_name_is_answered_with_its_recovery_and_todays_date(today):
    src = credit_source(with_credit(today))
    asked = demand(src, [("credit", TURKEY)], today)
    assert asked.credit == [TURKEY]
    curve = ladders(src.fetch(asked, today))[TURKEY]
    assert curve["quotes"] == pytest.approx(
        {"1Y": 0.005, "2Y": 0.010, "3Y": 0.015, "5Y": 0.025, "7Y": 0.035, "10Y": 0.050}
    )
    assert curve["kinds"] == {"upfront"}
    assert (curve["recovery"], curve["coupon"], curve["observed"]) == (0.25, 0.01, today)


def test_an_index_is_answered_from_its_familys_entry(today):
    src = credit_source(with_credit(today))
    curve = ladders(src.fetch(demand(src, [("credit", CDX_45)], today), today))[CDX_45]
    assert curve["quotes"] == pytest.approx({"3Y": 0.0040, "5Y": 0.0060})
    assert curve["kinds"] == {"spread"} and curve["recovery"] == 0.4


def test_credit_is_asked_with_the_marks_and_not_curve_by_curve(today):
    fake = with_credit(today)
    src = credit_source(fake)
    asked = demand(src, CREDIT_KEYS, today)
    fake.requests.clear()
    data = src.fetch(asked, today)
    assert set(ladders(data)) == {TURKEY, CDX_45}
    assert all(isinstance(r, ReferenceRequest) for r in fake.requests)
    by_fields = {r.fields: r.securities for r in fake.requests}
    assert set(by_fields) == {
        ("PX_LAST", "LAST_UPDATE_DT", "CDS_RECOVERY_RT"),
        ("UPFRONT_LAST", "LAST_UPDATE_DT", "CDS_RECOVERY_RT"),
    }, "one request a field, the recovery riding with its curve's quotes"
    assert len(fake.requests) == 2
    shared = by_fields[("PX_LAST", "LAST_UPDATE_DT", "CDS_RECOVERY_RT")]
    assert {"US5 Curncy", "EURUSD Curncy", "CDX S45 5Y Corp"} <= set(shared)

    one_curve = demand(src, [("credit", TURKEY), ("fx", "EUR/USD")], today)
    fake.requests.clear()
    src.fetch(one_curve, today)
    assert len(fake.requests) == 2, "a second curve added no request"


def test_a_tenor_with_no_value_is_left_out_and_logged(today, caplog):
    fake = with_credit(today)
    del fake._reference[("TURK7 Curncy", "UPFRONT_LAST")]
    src = credit_source(fake, incomplete="warn")
    with caplog.at_level("WARNING"):
        curve = ladders(src.fetch(demand(src, [("credit", TURKEY)], today), today))[TURKEY]
    assert list(curve["quotes"]) == ["1Y", "2Y", "3Y", "5Y", "10Y"]
    assert "TURK7 Curncy" in caplog.text and f"{TURKEY}:7Y" in caplog.text


def test_a_curve_with_no_recovery_is_left_out_and_logged(today, caplog):
    fake = with_credit(today)
    del fake._reference[("TURK1 Curncy", "CDS_RECOVERY_RT")]
    src = credit_source(fake)
    with caplog.at_level("WARNING"):
        data = src.fetch(demand(src, CREDIT_KEYS, today), today)
    assert set(ladders(data)) == {CDX_45}
    assert TURKEY in caplog.text and "CDS_RECOVERY_RT" in caplog.text


@pytest.mark.parametrize("recovery", [1.0, 25.0, -0.1, "0.25"])
def test_a_recovery_that_is_not_a_fraction_leaves_the_curve_out(today, recovery):
    fake = with_credit(today).set_reference("TURK1 Curncy", "CDS_RECOVERY_RT", recovery)
    src = credit_source(fake)
    assert ladders(src.fetch(demand(src, [("credit", TURKEY)], today), today)) == {}


def test_a_curve_with_no_values_at_all_is_left_out(today, caplog):
    fake = with_credit(today)
    for years in (1, 2, 3, 5, 7, 10):
        del fake._reference[(f"TURK{years} Curncy", "UPFRONT_LAST")]
    src = credit_source(fake)
    with caplog.at_level("WARNING"):
        data = src.fetch(demand(src, [("credit", TURKEY)], today), today)
    assert len(data.credit) == 0
    assert f"no tenor of {TURKEY} has a value" in caplog.text


def test_a_past_date_answers_credit_from_that_dates_history():
    fake = with_credit(MON)
    del fake._history[("TURK7 Curncy", "UPFRONT_LAST")]
    fake.set_history("TURK5 Curncy", "UPFRONT_LAST", FRI, 9.9)
    src = credit_source(fake, incomplete="warn")
    asked = demand(src, CREDIT_KEYS)
    fake.requests.clear()
    curves = ladders(src.fetch(asked, MON))
    assert list(curves[TURKEY]["quotes"]) == ["1Y", "2Y", "3Y", "5Y", "10Y"]
    assert curves[TURKEY]["quotes"]["5Y"] == pytest.approx(0.025), "Monday's print, not Friday's"
    assert curves[TURKEY]["observed"] == MON and curves[CDX_45]["observed"] == MON
    assert curves[TURKEY]["recovery"] == 0.25, "the recovery Bloomberg reports today"
    history = [r for r in fake.requests if isinstance(r, HistoryRequest)]
    assert {r.fields for r in history} == {("PX_LAST",), ("UPFRONT_LAST",)}
    assert all((r.start, r.end) == (MON, MON) for r in history)
    (recoveries,) = [r for r in fake.requests if isinstance(r, ReferenceRequest)]
    assert recoveries.fields == ("CDS_RECOVERY_RT",)
    assert set(recoveries.securities) == {"TURK1 Curncy", "CDX S45 3Y Corp"}


def test_an_unmapped_credit_curve_sends_no_request_and_is_a_gap(today, caplog):
    fake = with_credit(today)
    src = credit_source(fake)
    acme = "ACME/SeniorUnSec/XR14/USD"
    asked = demand(src, [("credit", acme), ("credit", "CDX.NA.IG.45v2")], today)
    fake.requests.clear()
    with caplog.at_level("INFO"):
        data = src.fetch(asked, today)
    assert len(data.credit) == 0
    assert not any("TURK" in s or "CDX" in s for r in fake.requests for s in r.securities)
    assert acme in caplog.text and "CDX.NA.IG.45v2" in caplog.text
    with pytest.raises(hlx.SnapshotError) as caught:
        market(src, today).fetch([("credit", acme)])
    gaps = caught.value.gaps.to_dict()
    assert ("credit", acme) in set(zip(gaps["family"], gaps["key"], strict=True))


# --- credit: the coupon, a price and the version -------------------------------

HY_46 = "CDX.NA.HY.46v3"
XOVER_46 = "ITRAXX.XOVER.46v1"

READ_MAPPING = Mapping.from_toml(
    """
    [strip."USD-SOFR-OIS"]
    scale = 0.01
    pillars = { 1Y = "US1 Curncy", 5Y = "US5 Curncy", 10Y = "US10 Curncy" }

    [fx]
    "EUR/USD" = "EURUSD Curncy"

    [credit."TURKEY/SeniorUnSec/CR14/USD"]
    quote = "quoted"
    scale = 0.0001
    coupon_field = "SW_SPREAD"
    recovery_field = "CDS_RECOVERY_RT"
    pillars = { 1Y = "TURK1 Curncy", 5Y = "TURK5 Curncy" }

    [credit_index."CDX.NA.HY"]
    quote = "price"
    scale = 0.01
    coupon = 0.05
    coupon_field = "SW_SPREAD"
    recovery_field = "CDS_RECOVERY_RT"
    version_field = "VERSION"
    security = "HY S{series} {tenor} Corp"
    tenors = ["3Y", "5Y"]

    [credit_index."ITRAXX.XOVER"]
    quote = "quoted"
    scale = 0.0001
    coupon = 0.05
    recovery_field = "CDS_RECOVERY_RT"
    security = "XO S{series} {tenor} Corp"
    tenors = ["5Y"]
    """,
    "read.toml",
)


def reading(day=MON):
    """Turkey at 100, High Yield series 46 on version 3 at 500, Crossover with
    its coupon stated and nothing read for it."""
    fake = filled(day)
    fake.quote("TURK1 Curncy", 100.6, day).quote("TURK5 Curncy", 238.5, day)
    fake.set_reference("TURK1 Curncy", "CDS_RECOVERY_RT", 0.25)
    fake.set_reference("TURK1 Curncy", "SW_SPREAD", 100.0)
    fake.quote("HY S46 3Y Corp", 103.84, day).quote("HY S46 5Y Corp", 105.39, day)
    fake.set_reference("HY S46 3Y Corp", "CDS_RECOVERY_RT", 0.3)
    fake.set_reference("HY S46 3Y Corp", "SW_SPREAD", 500.0)
    fake.set_reference("HY S46 3Y Corp", "VERSION", 3)
    fake.quote("XO S46 5Y Corp", 301.1, day)
    fake.set_reference("XO S46 5Y Corp", "CDS_RECOVERY_RT", 0.4)
    return fake


def reader(fake, **settings):
    return BloombergSource(READ_MAPPING, transport=fake, **settings)


READ_KEYS = [("credit", TURKEY), ("credit", HY_46), ("credit", XOVER_46), ("fx", "EUR/USD")]


def test_the_running_coupon_is_read_with_the_recovery(today):
    src = reader(reading(today))
    curves = ladders(src.fetch(demand(src, READ_KEYS, today), today))
    assert curves[TURKEY]["coupon"] == pytest.approx(0.01)
    assert curves[TURKEY]["kinds"] == {"quoted"}
    assert curves[TURKEY]["quotes"] == pytest.approx({"1Y": 0.01006, "5Y": 0.02385})
    assert curves[HY_46]["coupon"] == pytest.approx(0.05), "Bloomberg's 500, in basis points"
    assert curves[HY_46]["recovery"] == 0.3
    # An entry with no coupon field is answered with its stated coupon.
    assert curves[XOVER_46]["coupon"] == 0.05 and curves[XOVER_46]["kinds"] == {"quoted"}


def test_a_missing_coupon_falls_back_to_the_entrys_and_is_logged(today, caplog):
    fake = reading(today)
    del fake._reference[("HY S46 3Y Corp", "SW_SPREAD")]
    src = reader(fake)
    with caplog.at_level("WARNING"):
        curve = ladders(src.fetch(demand(src, [("credit", HY_46)], today), today))[HY_46]
    assert curve["coupon"] == 0.05
    assert HY_46 in caplog.text and "SW_SPREAD" in caplog.text
    assert "its entry's coupon, 500bp" in caplog.text


@pytest.mark.parametrize("returned", [None, 0.0, -100.0, "100"])
def test_a_missing_coupon_with_none_stated_falls_back_to_100bp(today, caplog, returned):
    fake = reading(today)
    if returned is None:
        del fake._reference[("TURK1 Curncy", "SW_SPREAD")]
    else:
        fake.set_reference("TURK1 Curncy", "SW_SPREAD", returned)
    src = reader(fake)
    with caplog.at_level("WARNING"):
        curve = ladders(src.fetch(demand(src, [("credit", TURKEY)], today), today))[TURKEY]
    assert curve["coupon"] == 0.01
    assert TURKEY in caplog.text and "the default coupon, 100bp" in caplog.text


def test_reading_the_coupon_and_the_version_adds_no_request(today):
    fake = reading(today)
    src = reader(fake)
    asked = demand(src, READ_KEYS, today)
    fake.requests.clear()
    assert set(ladders(src.fetch(asked, today))) == {TURKEY, HY_46, XOVER_46}
    (request,) = fake.requests
    assert isinstance(request, ReferenceRequest)
    assert request.fields == (
        "PX_LAST",
        "LAST_UPDATE_DT",
        "CDS_RECOVERY_RT",
        "SW_SPREAD",
        "VERSION",
    ), "the statics ride in the request that carries the quotes"

    # For a past date: one history request for the quotes, one reference
    # request for every static of every curve.
    fake = reading(MON)
    src = reader(fake)
    asked = demand(src, READ_KEYS)
    fake.requests.clear()
    curves = ladders(src.fetch(asked, MON))
    assert set(curves) == {TURKEY, HY_46, XOVER_46}
    (statics,) = [r for r in fake.requests if isinstance(r, ReferenceRequest)]
    assert statics.fields == ("CDS_RECOVERY_RT", "SW_SPREAD", "VERSION")
    assert set(statics.securities) == {"TURK1 Curncy", "HY S46 3Y Corp", "XO S46 5Y Corp"}
    (history,) = [r for r in fake.requests if isinstance(r, HistoryRequest)]
    assert history.fields == ("PX_LAST",)


def test_a_price_is_answered_as_the_upfront_it_implies(today):
    fake = reading(today)
    fake.quote("HY S46 3Y Corp", 97.25, today)
    src = reader(fake)
    curve = ladders(src.fetch(demand(src, [("credit", HY_46)], today), today))[HY_46]
    assert curve["kinds"] == {"upfront"}
    assert curve["quotes"] == pytest.approx({"3Y": 0.0275, "5Y": -0.0539})


def test_an_index_is_answered_only_at_bloombergs_version(today, caplog):
    src = reader(reading(today))
    assert set(ladders(src.fetch(demand(src, [("credit", HY_46)], today), today))) == {HY_46}

    stale = "CDX.NA.HY.46v1"
    with caplog.at_level("WARNING"):
        data = src.fetch(demand(src, [("credit", stale)], today), today)
    assert len(data.credit) == 0
    assert stale in caplog.text
    assert "names version 1 and the source reports version 3" in caplog.text
    with pytest.raises(hlx.SnapshotError) as caught:
        market(src, today).fetch([("credit", stale)])
    gaps = caught.value.gaps.to_dict()
    assert ("credit", stale) in set(zip(gaps["family"], gaps["key"], strict=True))


@pytest.mark.parametrize("returned", [None, "three", 2.5])
def test_an_index_with_no_version_reported_is_left_out(today, caplog, returned):
    fake = reading(today)
    if returned is None:
        del fake._reference[("HY S46 3Y Corp", "VERSION")]
    else:
        fake.set_reference("HY S46 3Y Corp", "VERSION", returned)
    src = reader(fake)
    with caplog.at_level("WARNING"):
        data = src.fetch(demand(src, [("credit", HY_46)], today), today)
    assert len(data.credit) == 0
    assert HY_46 in caplog.text and "VERSION" in caplog.text


def test_an_index_curve_is_answered_for_a_past_date():
    fake = reading(MON)
    fake.set_history("HY S46 5Y Corp", "PX_LAST", FRI, 99.0)
    del fake._history[("HY S46 3Y Corp", "PX_LAST")]
    src = reader(fake, incomplete="warn")
    curves = ladders(src.fetch(demand(src, [("credit", HY_46), ("credit", XOVER_46)]), MON))
    assert curves[HY_46]["quotes"] == pytest.approx({"5Y": -0.0539}), (
        "Monday's print, as an upfront"
    )
    assert curves[HY_46]["observed"] == MON
    assert (curves[HY_46]["coupon"], curves[HY_46]["recovery"]) == (pytest.approx(0.05), 0.3)
    assert curves[XOVER_46]["quotes"] == pytest.approx({"5Y": 0.03011})
    assert curves[XOVER_46]["kinds"] == {"quoted"}


# --- generic pillars through the source -------------------------------------------

GENERIC_MAPPING = Mapping.from_toml(
    """
    [strip."USD-SOFR-MeetingOIS"]
    scale = 0.01
    bank = "FED"
    start_field = "SW_EFF_DT"
    end_field = "MATURITY"

    [strip."USD-SOFR-MeetingOIS".generics]
    1 = "USSOSR1 Curncy"
    2 = "USSOSR2 Curncy"

    [strip."USD-SOFR-3M-FUT"]
    scale = 1
    contract_field = "FUT_CUR_GEN_TICKER"
    start_field = "INT_RATE_FUT_START_DT"
    end_field = "INT_RATE_FUT_END_DT"
    count = 2
    follows = "USD-SOFR-MeetingOIS"
    convexity_field = "CONVEXITY_BIAS_BASIS_POINTS"

    [strip."USD-SOFR-3M-FUT".generics]
    1 = "SFR1 Comdty"
    2 = "SFR2 Comdty"
    3 = "SFR3 Comdty"

    [strip."USD-SOFR-OIS"]
    scale = 0.01

    [strip."USD-SOFR-OIS".pillars]
    4Y = "US4 Curncy"
    10Y = "US10 Curncy"

    [[recipe]]
    key = "USD"
    currency = "USD"
    discount = [
        ["policy", "USD-SOFR-MeetingOIS"],
        ["futures", "USD-SOFR-3M-FUT"],
        ["swaps", "USD-SOFR-OIS"],
    ]
    projection = { SOFR = "telescoping" }
    """,
    "generic.toml",
)
WED = D(2026, 11, 18)


def generic_terminal(day=WED):
    fake = FakeTransport().quote("US4 Curncy", 4.62, day).quote("US10 Curncy", 4.70, day)
    meetings = [(D(2026, 12, 9), D(2027, 1, 27), 4.1822), (D(2027, 1, 27), D(2027, 3, 17), 4.3562)]
    for n, (decision, following, rate) in enumerate(meetings, start=1):
        fake.quote(f"USSOSR{n} Curncy", rate, day)
        fake.set_reference(f"USSOSR{n} Curncy", "SW_EFF_DT", decision)
        fake.set_reference(f"USSOSR{n} Curncy", "MATURITY", following)
    contracts = [
        ("SFRH7", D(2027, 3, 17), D(2027, 6, 16), 95.44, 0.167),
        ("SFRM7", D(2027, 6, 16), D(2027, 9, 15), 95.31, 0.385),
        ("SFRU7", D(2027, 9, 15), D(2027, 12, 15), 95.275, 0.677),
    ]
    for n, (ticker, start, end, price, bias) in enumerate(contracts, start=1):
        fake.quote(f"SFR{n} Comdty", price, day)
        fake.set_reference(f"SFR{n} Comdty", "FUT_CUR_GEN_TICKER", ticker)
        fake.set_reference(f"SFR{n} Comdty", "INT_RATE_FUT_START_DT", start)
        fake.set_reference(f"SFR{n} Comdty", "INT_RATE_FUT_END_DT", end)
        fake.set_reference(f"{ticker} Comdty", "CONVEXITY_BIAS_BASIS_POINTS", bias)
    return fake


def _helixio_reads_a_futures_adjustment() -> bool:
    """Whether the installed helixio takes a convexity adjustment on a strip pillar."""
    try:
        hlx.MarketData(strips=[("USD-SOFR-3M-FUT", WED, [("SEP27", 95.0, 0.0001)])])
    except (TypeError, ValueError):
        return False
    return True


needs_convexity = pytest.mark.skipif(
    not _helixio_reads_a_futures_adjustment(),
    reason="the installed helixio does not take a convexity adjustment on a strip pillar",
)


def test_a_recipe_naming_generic_strips_is_served_whole():
    (usd,) = BloombergSource(GENERIC_MAPPING, transport=FakeTransport()).recipes(None)
    assert usd.to_recipe().discount_segments().to_dict()["template"] == [
        "USD-SOFR-MeetingOIS",
        "USD-SOFR-3M-FUT",
        "USD-SOFR-OIS",
    ]


def test_a_generic_meeting_strip_is_answered_as_dated_windows(monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: WED)
    mapping = Mapping.from_toml(
        """
        [strip."USD-SOFR-MeetingOIS"]
        scale = 0.01
        bank = "FED"
        start_field = "SW_EFF_DT"
        end_field = "MATURITY"

        [strip."USD-SOFR-MeetingOIS".generics]
        1 = "USSOSR1 Curncy"
        2 = "USSOSR2 Curncy"

        [strip."USD-SOFR-OIS"]
        scale = 0.01

        [strip."USD-SOFR-OIS".pillars]
        4Y = "US4 Curncy"
        10Y = "US10 Curncy"

        [[recipe]]
        key = "USD"
        currency = "USD"
        discount = [["policy", "USD-SOFR-MeetingOIS"], ["swaps", "USD-SOFR-OIS"]]
        projection = { SOFR = "telescoping" }
        """,
        "meetings.toml",
    )
    src = BloombergSource(mapping, transport=generic_terminal())
    data = src.fetch(demand(src, [("discount", "USD")], WED), WED)
    held = strips(data)
    assert held["USD-SOFR-MeetingOIS"]["observed"] == WED
    assert held["USD-SOFR-MeetingOIS"]["entries"] == pytest.approx(
        {"2026-12-10..2027-01-28": 0.041822, "2027-01-28..2027-03-18": 0.043562}, abs=1e-12
    )
    assert set(held["USD-SOFR-OIS"]["entries"]) == {"4Y", "10Y"}
    # The market helixio builds from it names each pillar by its FOMC decision.
    built = market(src, WED).fetch([("discount", "USD")])
    tags = built.curve("discount(USD)").knot_tags()
    assert tags == ["meeting:FED", "meeting:FED", "anon", "anon"]
    for window, rate in (
        ("2026-12-10 - 2027-01-28", 0.041822),
        ("2027-01-28 - 2027-03-18", 0.043562),
    ):
        start, end = (D.fromisoformat(d) for d in window.split(" - "))
        calibration_instrument = hlx.calibration.helpers.meeting(
            "USD-SOFR-MeetingOIS", WED, (start, end), rate
        )
        assert abs(calibration_instrument.instrument().npv(built)) < 1e-7


@needs_convexity
def test_a_generic_futures_strip_is_answered_by_contract_with_its_adjustment(monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: WED)
    src = BloombergSource(GENERIC_MAPPING, transport=generic_terminal())
    data = src.fetch(demand(src, [("discount", "USD")], WED), WED)
    table = data.strips.to_dict()
    futures = [
        (locator, value, convexity)
        for template, locator, value, convexity in zip(
            table["template"], table["locator"], table["value"], table["convexity"], strict=True
        )
        if template == "USD-SOFR-3M-FUT"
    ]
    # Two windows end on 2027-03-18. MAR27 starts the day before, so JUN27 is
    # the first contract starting on or after the handover.
    assert [locator for locator, _, _ in futures] == ["2027-06", "2027-09"]
    assert futures[0][1:] == pytest.approx((95.31, 0.0000385), abs=1e-12)
    built = market(src, WED).fetch([("discount", "USD")])
    curve = built.curve("discount(USD)")
    start, end = D(2027, 6, 16), D(2027, 9, 15)
    tau = hlx.dates.DayCountFraction("ACT/360").year_fraction(start, end)
    forward = (curve.discount(start) / curve.discount(end) - 1.0) / tau
    assert forward == pytest.approx((100.0 - 95.31) / 100.0 - 0.0000385, abs=1e-9)


# --- overrides and USD-base forwards (fx-forward-points 2.3, 3.1) -----------------

FX_MAPPING = Mapping.from_toml(
    """
    [strip."USD-SOFR-OIS"]
    scale = 0.01

    [strip."USD-SOFR-OIS".pillars]
    1Y = "US1 Curncy"
    5Y = "US5 Curncy"

    [strip."TRY-USD-FXSWAP"]
    quote = "points"
    divisor = 10000.0
    pair = "USD/TRY"
    scale = 1.0
    overrides = { FWD_CURVE_QUOTE_FORMAT = "POINTS" }

    [strip."TRY-USD-FXSWAP".pillars]
    3M = "TRY3M BGN Curncy"

    [fx]
    "USD/TRY" = "USDTRY BGN Curncy"

    [[recipe]]
    key = "USD"
    currency = "USD"
    discount = [["swaps", "USD-SOFR-OIS"]]
    projection = { SOFR = "telescoping" }

    [[recipe]]
    key = "TRY-CSA-USD"
    currency = "TRY"
    discount = [["fx_swaps", "TRY-USD-FXSWAP"]]
    """,
    "fx.toml",
)
POINTS = (("FWD_CURVE_QUOTE_FORMAT", "POINTS"),)
LIRA = [("discount", "TRY-CSA-USD")]


def lira_terminal(day=MON):
    return (
        FakeTransport()
        .quote("US1 Curncy", 3.80, day)
        .quote("US5 Curncy", 3.95, day)
        .quote("TRY3M BGN Curncy", 30000.0, day)
        .quote("USDTRY BGN Curncy", 40.0, day)
    )


def test_a_usd_base_forward_is_answered_in_helixios_unit():
    src = BloombergSource(FX_MAPPING, transport=lira_terminal())
    data = src.fetch(demand(src, LIRA), MON)
    entries = strips(data)["TRY-USD-FXSWAP"]["entries"]
    assert entries == pytest.approx({"3M": 1 / 43.0}, rel=1e-12)
    # The curve solves: helixio accepts the value as an outright in USD per TRY.
    built = market(src).fetch(LIRA)
    assert 0.0 < built.curve("discount(TRY-CSA-USD)").discount(D(2027, 2, 16)) < 1.0


def test_a_past_date_is_asked_with_the_strips_overrides():
    fake = lira_terminal()
    src = BloombergSource(FX_MAPPING, transport=fake)
    asked = demand(src, LIRA)
    fake.requests.clear()
    src.fetch(asked, MON)
    assert all(isinstance(r, HistoryRequest) for r in fake.requests)
    by_overrides = {r.overrides: r.securities for r in fake.requests}
    assert by_overrides[POINTS] == ("TRY3M BGN Curncy",)
    # The swap strip and the spot share a request that carries none.
    assert set(by_overrides[()]) == {"US1 Curncy", "US5 Curncy", "USDTRY BGN Curncy"}
    assert len(fake.requests) == 2


def test_today_is_asked_with_the_strips_overrides(today):
    fake = lira_terminal(today)
    src = BloombergSource(FX_MAPPING, transport=fake)
    asked = demand(src, LIRA, today)
    fake.requests.clear()
    data = src.fetch(asked, today)
    assert strips(data)["TRY-USD-FXSWAP"]["entries"] == pytest.approx({"3M": 1 / 43.0})
    by_overrides = {r.overrides: r.securities for r in fake.requests}
    assert all(isinstance(r, ReferenceRequest) for r in fake.requests)
    assert by_overrides[POINTS] == ("TRY3M BGN Curncy",)
    assert "TRY3M BGN Curncy" not in by_overrides[()]


class BeforeOverrides:
    """A transport whose `history` was written before it took overrides."""

    def __init__(self, inner):
        self.inner = inner

    def reference(self, securities, fields, overrides=None):
        return self.inner.reference(securities, fields, overrides)

    def history(self, securities, fields, start, end):
        return self.inner.history(securities, fields, start, end)

    def bulk(self, security, field, overrides=None):
        return self.inner.bulk(security, field, overrides)


def test_a_transport_written_before_overrides_serves_rows_that_state_none():
    src = BloombergSource(FX_MAPPING, transport=BeforeOverrides(lira_terminal()))
    data = src.fetch(demand(src, [("discount", "USD")]), MON)
    assert strips(data)["USD-SOFR-OIS"]["entries"] == pytest.approx({"1Y": 0.038, "5Y": 0.0395})


def test_a_transport_that_cannot_carry_overrides_is_refused_by_name():
    fake = lira_terminal()
    full = BloombergSource(FX_MAPPING, transport=fake)
    asked = demand(full, LIRA)
    old = BloombergSource(FX_MAPPING, transport=BeforeOverrides(fake))
    with pytest.raises(BloombergError) as caught:
        old.fetch(asked, MON)
    message = str(caught.value)
    assert "BeforeOverrides" in message and "FWD_CURVE_QUOTE_FORMAT=POINTS" in message
    assert "TRY3M BGN Curncy" in message


# --- carrying a deposit print to a past date -------------------------------------

WED = D(2026, 11, 18)


def carrying(days=None):
    """A USD mapping with the SOFR deposit at the front, and the carry window
    set to `days` business days, or unset."""
    rules = "" if days is None else f"[rules]\ndeposit_carry_days = {days}\n"
    return Mapping.from_toml(
        rules
        + """
        [[strip]]
        template = "USD-SOFR-DEPO"
        locator = "1D"
        security = "SOFRRATE Index"
        scale = 0.01

        [[strip]]
        template = "USD-SOFR-OIS"
        locator = "1Y"
        security = "US1 Curncy"
        scale = 0.01

        [[strip]]
        template = "USD-SOFR-OIS"
        locator = "5Y"
        security = "US5 Curncy"
        scale = 0.01

        [[strip]]
        template = "USD-SOFR-OIS"
        locator = "10Y"
        security = "US10 Curncy"
        scale = 0.01

        [[recipe]]
        key = "USD"
        currency = "USD"
        discount = [["deposit", "USD-SOFR-DEPO"], ["swaps", "USD-SOFR-OIS"]]
        projection = { SOFR = "telescoping" }
        """,
        "carry.toml",
    )


def swaps_on(day):
    return (
        FakeTransport()
        .quote("US1 Curncy", 3.80, day)
        .quote("US5 Curncy", 3.95, day)
        .quote("US10 Curncy", 4.10, day)
    )


def carried(fake, days, as_of, **settings):
    src = BloombergSource(carrying(days), transport=fake, **settings)
    return strips(src.fetch(demand(src, [("discount", "USD")], as_of), as_of))


def test_a_deposit_with_no_print_yet_carries_the_business_day_befores(caplog):
    fake = swaps_on(TUE).set_history("SOFRRATE Index", "PX_LAST", MON, 4.31)
    with caplog.at_level("WARNING"):
        served = carried(fake, 3, TUE)
    assert served["USD-SOFR-DEPO"] == {"observed": MON, "entries": {"1D": pytest.approx(0.0431)}}
    assert served["USD-SOFR-OIS"]["observed"] == TUE
    assert "SOFRRATE Index has no print on 2026-11-17" in caplog.text
    assert "carries its print of 2026-11-16" in caplog.text
    assert "is left out" not in caplog.text


def test_a_deposit_printed_on_the_date_is_not_replaced_and_asks_nothing_more():
    fake = (
        swaps_on(TUE)
        .set_history("SOFRRATE Index", "PX_LAST", MON, 4.31)
        .set_history("SOFRRATE Index", "PX_LAST", TUE, 4.33)
    )
    served = carried(fake, 3, TUE)
    assert served["USD-SOFR-DEPO"] == {"observed": TUE, "entries": {"1D": pytest.approx(0.0433)}}
    windows = {(r.start, r.end) for r in fake.requests if isinstance(r, HistoryRequest)}
    assert windows == {(TUE, TUE)}


def test_a_deposit_print_older_than_the_window_is_a_gap(caplog):
    fake = swaps_on(TUE).set_history("SOFRRATE Index", "PX_LAST", FRI, 4.30)
    with caplog.at_level("WARNING"):
        served = carried(fake, 1, TUE)
    assert "USD-SOFR-DEPO" not in served
    assert "USD-SOFR-DEPO:1D is left out" in caplog.text


@pytest.mark.parametrize("days", [None, 0])
def test_without_a_window_a_deposit_is_not_carried(days):
    fake = swaps_on(TUE).set_history("SOFRRATE Index", "PX_LAST", MON, 4.31)
    assert "USD-SOFR-DEPO" not in carried(fake, days, TUE)
    assert all(
        (r.start, r.end) == (TUE, TUE) for r in fake.requests if isinstance(r, HistoryRequest)
    )


def test_only_a_deposit_is_carried():
    fake = swaps_on(TUE).set_history("SOFRRATE Index", "PX_LAST", MON, 4.31)
    fake._history[("US5 Curncy", "PX_LAST")] = {MON: 3.90}  # printed the day before only
    served = carried(fake, 3, TUE, incomplete="warn")
    assert set(served["USD-SOFR-OIS"]["entries"]) == {"1Y", "10Y"}
    assert served["USD-SOFR-DEPO"]["observed"] == MON


def test_a_one_day_window_carries_fridays_print_to_monday():
    fake = swaps_on(MON).set_history("SOFRRATE Index", "PX_LAST", FRI, 4.30)
    assert carried(fake, 1, MON)["USD-SOFR-DEPO"]["observed"] == FRI


def test_a_carried_deposit_lets_a_past_dated_usd_curve_build():
    fake = swaps_on(WED).set_history("SOFRRATE Index", "PX_LAST", TUE, 4.31)
    built = market(BloombergSource(carrying(3), transport=fake), WED).fetch([("discount", "USD")])
    report = built.last_fetch().to_dict()
    rows = dict(zip(report["key"], report["status"], strict=True))
    (deposit,) = [k for k in rows if "USD-SOFR-DEPO" in k]
    assert rows[deposit] == "answered"
    with pytest.raises(hlx.SnapshotError) as caught:
        market(BloombergSource(carrying(), transport=fake), WED).fetch([("discount", "USD")])
    assert "USD-SOFR-DEPO" in str(caught.value)
