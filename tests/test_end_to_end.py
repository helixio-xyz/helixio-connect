"""End to end: `hlx.set_data_source(source)`, then a book values.

The offline tests use the shipped mapping over a transport filled with
invented numbers, and need no network. The `live` tests need a Terminal.
"""

import datetime

import helixio as hlx
import pytest

import helixio_connect.bloomberg.source as source_module
from helixio_connect import BloombergSource, Mapping, XbbgTransport, synthetic_transport
from helixio_connect.bloomberg.transport import HistoryRequest, ReferenceRequest

D = datetime.date
AS_OF = D(2026, 11, 13)
SEASONED = D(2026, 6, 1)
NOTIONAL = 10_000_000


@pytest.fixture(autouse=True)
def no_default_source():
    yield
    hlx.set_data_source(None)


@pytest.fixture
def source():
    src = BloombergSource(transport=synthetic_transport(AS_OF))
    hlx.set_data_source(src)
    return src


def swap(code, rate, start=AS_OF):
    return hlx.templates.get(code).swap(start).with_fixed_rate(rate).build()


def book(*trades):
    b = hlx.Book()
    for i, trade in enumerate(trades):
        b = b.add(f"T{i}", trade, 1.0)
    return b


def answered(b):
    report = b.last_fetch().to_dict()
    assert len(report["status"]) > 0
    assert set(report["status"]) == {"answered"}, list(
        zip(report["key"], report["status"], strict=True)
    )
    return set(zip(report["family"], report["key"], strict=True))


#: The four strips the shipped USD curve is built from, as a fetch report lists them.
USD_STRIPS = {
    ("strip", f"USD:{template}")
    for template in ("USD-SOFR-DEPO", "USD-SOFR-MeetingOIS", "USD-SOFR-3M-FUT", "USD-SOFR-OIS")
}
#: The same for the shipped GBP and EUR curves.
GBP_STRIPS = {
    ("strip", f"GBP:{template}")
    for template in ("GBP-SONIA-DEPO", "GBP-SONIA-MeetingOIS", "GBP-SONIA-3M-FUT", "GBP-SONIA-OIS")
}
EUR_STRIPS = {
    ("strip", f"EUR:{template}")
    for template in ("EUR-ESTR-DEPO", "EUR-ESTR-MeetingOIS", "EUR-ESTR-3M-FUT", "EUR-ESTR-OIS")
}


def requests(source, kind):
    return [r for r in source.transport.requests if isinstance(r, kind)]


def synthetic_rate(template, locator):
    """The invented par rate `synthetic_transport` gives a pillar, as a decimal."""
    rows = Mapping.load().pillars(template)
    return (3.0 + 0.03 * [r.locator for r in rows].index(locator)) * 0.01


def test_a_usd_swap_book_values_with_every_key_answered(source):
    b = book(swap("USD-SOFR-OIS", 0.03), swap("USD-SOFR-OIS", 0.031, SEASONED))
    value = b.npv(as_of=AS_OF)
    assert value != 0.0
    rows = answered(b)
    assert rows >= USD_STRIPS
    assert sum(family == "fixing" for family, _ in rows) > 100, "the seasoned swap's prints"
    # A past date: one history request for the fixed pillars and one for the
    # fixings, then one for each of the two generic strips' prints.
    assert len(requests(source, HistoryRequest)) == 4
    # What each generic is now is not in history: one reference request for
    # the meetings' dates, one for the contracts, one for their adjustments.
    assert len(requests(source, ReferenceRequest)) == 3
    assert len(source.transport.requests) == 7


def test_a_swap_struck_at_the_quoted_rate_is_worth_nothing(source):
    """Units, pillars and conventions line up: a par quote reprices to par."""
    for template in ("USD-SOFR-OIS", "EUR-ESTR-OIS", "GBP-SONIA-OIS", "EUR-EURIBOR-3M-IRS"):
        par = book(swap(template, synthetic_rate(template, "10Y")))  # the default swap is 10Y
        assert abs(par.npv(as_of=AS_OF)) < 1e-6 * NOTIONAL, template
        off = book(swap(template, synthetic_rate(template, "10Y") + 0.0001))
        assert 5_000 < abs(off.npv(as_of=AS_OF)) < 12_000, "one basis point on 10Y"


def test_a_eur_book_with_euribor_values_with_every_key_answered(source):
    b = book(
        swap("EUR-ESTR-OIS", 0.03),
        swap("EUR-EURIBOR-3M-IRS", 0.03),
        swap("EUR-EURIBOR-3M-IRS", 0.03, SEASONED),
    )
    assert b.npv(as_of=AS_OF) != 0.0
    rows = answered(b)
    assert {*EUR_STRIPS, ("strip", "EUR:EUR-EURIBOR-3M-IRS")} <= rows
    assert any(family == "fixing" and key.startswith("EUR-EURIBOR-3M") for family, key in rows)


# --- 6M EURIBOR, projected off its own strip (eur-euribor-6m-curve 2.3) -------------

SIX = "EUR-EURIBOR-6M-IRS"


def test_a_6m_euribor_swap_values_with_every_key_answered(source):
    six = hlx.templates.get(SIX).swap(D(2026, 11, 20))
    trade = six.with_maturity("5Y").with_fixed_rate(0.03).build()
    asked = demanded(source, trade)
    assert len(asked.unresolved) == 0
    assert SIX in asked.strips.to_dict()["template"]
    b = book(trade)
    assert b.npv(as_of=AS_OF) != 0.0
    assert {*EUR_STRIPS, ("strip", f"EUR:{SIX}")} <= answered(b)
    eur = b.market_context().recipe("EUR")
    assert eur.own_strip("EUR-EURIBOR-6M") == SIX, "the market holds the mapping's recipe"


def test_a_6m_euribor_swap_struck_at_the_quoted_rate_is_worth_nothing(source):
    par = book(swap(SIX, synthetic_rate(SIX, "10Y")))  # the default swap is 10Y
    assert abs(par.npv(as_of=AS_OF)) < 1e-6 * NOTIONAL
    off = book(swap(SIX, synthetic_rate(SIX, "10Y") + 0.0001))
    assert 5_000 < abs(off.npv(as_of=AS_OF)) < 12_000, "one basis point on 10Y"


def test_a_seasoned_6m_euribor_swap_reads_the_6m_fixing(source):
    b = book(swap(SIX, 0.03, SEASONED))
    assert b.npv(as_of=AS_OF) != 0.0
    rows = answered(b)
    assert ("strip", f"EUR:{SIX}") in rows
    fixings = [key for family, key in rows if family == "fixing"]
    assert any(key.startswith("EUR-EURIBOR-6M") for key in fixings)
    assert not any(key.startswith("EUR-EURIBOR-3M") for key in fixings)


def test_a_book_without_6m_euribor_asks_for_no_6m_security(source):
    b = book(swap("EUR-ESTR-OIS", 0.03), swap("EUR-EURIBOR-3M-IRS", 0.03))
    assert b.npv(as_of=AS_OF) != 0.0
    asked = {
        s
        for kind in (ReferenceRequest, HistoryRequest)
        for r in requests(source, kind)
        for s in r.securities
    }
    assert any(s.startswith("EUSW") for s in asked)
    assert not any(s.startswith("EUSA") for s in asked)


def test_a_book_of_3m_and_6m_euribor_answers_both_strips(source):
    three = swap("EUR-EURIBOR-3M-IRS", synthetic_rate("EUR-EURIBOR-3M-IRS", "10Y"))
    six = swap(SIX, synthetic_rate(SIX, "10Y"))
    b = book(three, six)
    assert abs(b.npv(as_of=AS_OF)) < 2e-6 * NOTIONAL, "each at its own par"
    rows = answered(b)
    assert {("strip", "EUR:EUR-EURIBOR-3M-IRS"), ("strip", f"EUR:{SIX}")} <= rows


# --- 6M EURIBOR off 3M EURIBOR and the 3s6s basis (tenor-basis-projections 6.4) -----

BASIS = "EUR-EURIBOR-3M-6M-BASIS"


def asked_securities(source):
    return {
        s
        for kind in (ReferenceRequest, HistoryRequest)
        for r in requests(source, kind)
        for s in r.securities
    }


def basis_overlay(tmp_path):
    """The documented overlay of docs/mapping.md that builds 6M off the basis."""
    from pathlib import Path

    text = (Path(__file__).parents[1] / "docs" / "mapping.md").read_text(encoding="utf-8")
    blocks = text.split("```toml\n")[1:]
    (sample,) = [
        b.split("```")[0] for b in blocks if b.startswith("# over the shipped mapping: 6M EURIBOR")
    ]
    path = tmp_path / "eur-6m-off-basis.toml"
    path.write_text(sample, encoding="utf-8")
    return path


def test_the_shipped_mapping_asks_no_3s6s_basis_for_a_6m_swap(source):
    assert book(swap(SIX, 0.03)).npv(as_of=AS_OF) != 0.0
    asked = asked_securities(source)
    assert any(s.startswith("EUSA") for s in asked)
    assert not any(s.startswith("EUBSV") for s in asked)


def test_the_documented_overlay_projects_6m_off_the_basis(tmp_path):
    mapping = Mapping.load(basis_overlay(tmp_path))
    (eur,) = [r for r in mapping.answerable_recipes() if r.key == "EUR"]
    assert ("EUR-EURIBOR-6M", BASIS) in eur.projection
    shipped = {r.key: r for r in Mapping.load().answerable_recipes()}["EUR"]
    assert eur.discount == shipped.discount
    assert {p for p in eur.projection if p[0] != "EUR-EURIBOR-6M"} == {
        p for p in shipped.projection if p[0] != "EUR-EURIBOR-6M"
    }
    src = BloombergSource(mapping, transport=synthetic_transport(AS_OF, mapping))
    hlx.set_data_source(src)
    six = hlx.templates.get(SIX).swap(D(2026, 11, 20))
    b = book(six.with_maturity("5Y").with_fixed_rate(0.03).build())
    assert len(hlx.MarketContext(AS_OF).with_recipes_from(b, src).demand(b).unresolved) == 0
    assert b.npv(as_of=AS_OF) != 0.0
    rows = answered(b)
    assert {("strip", "EUR:EUR-EURIBOR-3M-IRS"), ("strip", f"EUR:{BASIS}")} <= rows
    assert ("strip", f"EUR:{SIX}") not in rows
    asked = asked_securities(src)
    assert any(s.startswith("EUBSV") for s in asked)
    assert not any(s.startswith("EUSA") for s in asked)


# --- KRW: KOFR swaps and the 91-day CD off its NDS strip (helixio 0.0.9) -----------


def test_a_krw_cd_nds_values_with_every_key_answered(source):
    nds = hlx.templates.get("KRW-CD-NDS").nds(
        AS_OF, "2Y", side="payer", notional=1e10, fixed_rate=0.03
    )
    b = book(nds)
    assert b.npv(as_of=AS_OF) != 0.0
    rows = answered(b)
    assert {("strip", "KRW:KRW-KOFR-OIS"), ("strip", "KRW:KRW-CD-NDS")} <= rows


def test_a_kofr_swap_asks_for_no_nds_security(source):
    b = book(swap("KRW-KOFR-OIS", 0.03))
    assert b.npv(as_of=AS_OF) != 0.0
    asked = asked_securities(source)
    assert any(s.startswith("KWKON") for s in asked)
    assert not any(s.startswith("KWSWNI") for s in asked)


def test_an_overlay_restating_eur_without_6m_leaves_6m_unresolved(tmp_path):
    overlay = tmp_path / "swaps-only-eur.toml"
    overlay.write_text(
        """
[[recipe]]
key = "EUR"
currency = "EUR"
discount = [["swaps", "EUR-ESTR-OIS"]]
projection = { ESTR = "telescoping", EURIBOR = "EUR-EURIBOR-3M-IRS" }
""",
        encoding="utf-8",
    )
    mapping = Mapping.load(overlay)
    src = BloombergSource(mapping, transport=synthetic_transport(AS_OF, mapping))
    b = book(swap(SIX, 0.03))
    asked = hlx.MarketContext(AS_OF).with_recipes_from(b, src).demand(b)
    assert "EUR-EURIBOR-6M" in str(asked.unresolved.to_dict())
    shipped = BloombergSource(transport=synthetic_transport(AS_OF))
    assert len(hlx.MarketContext(AS_OF).with_recipes_from(b, shipped).demand(b).unresolved) == 0


def test_a_usd_swap_under_a_eur_csa_values_with_every_key_answered(source):
    trade = (
        hlx.templates.get("USD-SOFR-OIS").swap(AS_OF).with_fixed_rate(0.03).with_csa("EUR").build()
    )
    b = book(trade)
    under_eur = b.npv(as_of=AS_OF)
    rows = answered(b)
    assert {
        *EUR_STRIPS,
        *USD_STRIPS,
        ("strip", "EUR-CSA-USD:EUR-USD-FXSWAP"),
        ("strip", "EUR-CSA-USD:EUR-USD-ESTR-SOFR-BASIS"),
        ("fx", "EUR/USD"),
    } == rows
    plain = book(swap("USD-SOFR-OIS", 0.03)).npv(as_of=AS_OF)
    assert under_eur != plain, "the collateral currency changes the discounting"
    assert under_eur == pytest.approx(plain, rel=0.05)


def test_a_book_values_for_today_from_reference_data(monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: AS_OF)
    src = BloombergSource(transport=synthetic_transport(AS_OF))
    hlx.set_data_source(src)
    b = book(swap("USD-SOFR-OIS", 0.03), swap("GBP-SONIA-OIS", 0.03)).reporting_in("USD")
    assert b.npv(as_of=AS_OF) != 0.0
    assert ("fx", "GBP/USD") in answered(b)
    # Today: the fixed marks, then for each of USD and GBP the meeting
    # generics, the futures generics, and the adjustments of the contracts
    # those name.
    assert [type(r) for r in src.transport.requests] == [ReferenceRequest] * 7


def test_a_book_reporting_in_a_currency_it_holds_no_trade_in_values(source):
    """A sterling book reported in dollars: the dollar curve it converts on is
    fetched with the sterling curve and the spot, in the same fetch."""
    sterling = book(swap("GBP-SONIA-OIS", 0.03))
    in_usd = book(swap("GBP-SONIA-OIS", 0.03)).reporting_in("USD")
    value = in_usd.npv(as_of=AS_OF)
    assert answered(in_usd) == {
        *GBP_STRIPS,
        *USD_STRIPS,
        ("fx", "GBP/USD"),
    }
    # One request for every fixed mark; the two generic strips of each of USD
    # and GBP add their prints (history) and what each generic is now
    # (reference: meetings, contracts, adjustments).
    assert len(requests(source, HistoryRequest)) == 5
    assert len(source.transport.requests) == 11
    spot = in_usd.market_context().fx_rate("GBP", "USD")
    local = sterling.attach_market(in_usd.market_context()).npv()
    # Converted at today's rate: the quoted spot carried back two days.
    assert value == pytest.approx(local * spot, rel=1e-3)


def test_a_date_with_no_data_is_a_snapshot_error_naming_the_gaps(source):
    b = book(swap("USD-SOFR-OIS", 0.03, D(2026, 11, 12)))
    with pytest.raises(hlx.SnapshotError) as caught:
        b.npv(as_of=D(2026, 11, 12))  # the fake printed on the 13th only
    assert "strip" in caught.value.gaps.to_dict()["family"]


def test_a_market_fetches_explicit_keys_from_the_source(source):
    built = hlx.MarketContext(AS_OF).fetch(
        [("discount", "USD"), ("discount", "GBP"), ("fx", "GBP/USD"), ("fx", "USD/JPY")]
    )
    assert built.has("discount", "USD") and built.has("discount", "GBP")
    assert built.has("fx", "GBP/USD") and built.has("fx", "USD/JPY")
    assert set(built.last_fetch()["status"]) == {"answered"}


# --- the shipped GBP and EUR curves (gbp-eur-default-curves 3.5) --------------------


@pytest.mark.parametrize(
    ("key", "counts"),
    [
        ("GBP", {"GBP-SONIA-DEPO": 1, "GBP-SONIA-MeetingOIS": 6, "GBP-SONIA-3M-FUT": 9,
                 "GBP-SONIA-OIS": 16}),
        ("EUR", {"EUR-ESTR-DEPO": 1, "EUR-ESTR-MeetingOIS": 6, "EUR-ESTR-3M-FUT": 9,
                 "EUR-ESTR-OIS": 17}),
    ],
)  # fmt: skip
def test_the_synthetic_gbp_and_eur_curves_are_answered_whole_and_build(monkeypatch, key, counts):
    from collections import Counter

    monkeypatch.setattr(source_module, "_today", lambda: AS_OF)
    src = BloombergSource(transport=synthetic_transport(AS_OF))
    demand = hlx.MarketContext(AS_OF).demand_of([("discount", key)])
    strips = src.fetch(demand, AS_OF).strips.to_dict()
    assert {t: n for t, n in Counter(strips["template"]).items() if t in counts} == counts
    built = hlx.MarketContext(AS_OF).with_data_source(src).fetch([("discount", key)])
    assert built.has("discount", key)
    assert set(built.last_fetch()["status"]) == {"answered"}


def test_the_synthetic_ecb_windows_open_on_the_wednesdays_decisions_take_effect(monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: AS_OF)
    src = BloombergSource(transport=synthetic_transport(AS_OF))
    demand = hlx.MarketContext(AS_OF).demand_of([("discount", "EUR")])
    strips = src.fetch(demand, AS_OF).strips.to_dict()
    windows = [
        locator
        for template, locator in zip(strips["template"], strips["locator"], strict=True)
        if template == "EUR-ESTR-MeetingOIS"
    ]
    assert windows[0] == "2026-12-23..2027-02-10"  # helixio writes a window as start..end
    starts = [D.fromisoformat(w.split("..")[0]) for w in windows]
    assert all(day.weekday() == 2 for day in starts), windows


# --- the swaps-only curves helixio ships recipes for --------------------------

#: The currencies whose curve helixio's own recipe builds from OIS swaps alone.
OIS_ONLY = {
    "JPY": "JPY-TONA-OIS",
    "CHF": "CHF-SARON-OIS",
    "CAD": "CAD-CORRA-OIS",
    "AUD": "AUD-AONIA-OIS",
    "SEK": "SEK-SWESTR-OIS",
    "NOK": "NOK-NOWA-OIS",
    "NZD": "NZD-NZIONA-OIS",
}


@pytest.mark.parametrize("ccy", list(OIS_ONLY))
def test_a_swaps_only_curve_is_answered_from_helixios_own_recipe(source, ccy):
    template = OIS_ONLY[ccy]
    trade = swap(template, 0.03)
    asked = demanded(source, trade)
    assert len(asked.unresolved) == 0
    assert template in asked.strips.to_dict()["template"]
    assert Mapping.load().recipe(ccy) is None, "helixio's recipe, not the mapping's"
    b = book(trade)
    assert b.npv(as_of=AS_OF) != 0.0
    assert answered(b) == {("strip", f"{ccy}:{template}")}


@pytest.mark.parametrize("ccy", list(OIS_ONLY))
def test_a_swaps_only_swap_struck_at_the_quoted_rate_is_worth_nothing(source, ccy):
    template = OIS_ONLY[ccy]
    par = book(swap(template, synthetic_rate(template, "10Y")))  # the default swap is 10Y
    assert abs(par.npv(as_of=AS_OF)) < 1e-6 * NOTIONAL, template


def test_a_seasoned_chf_swap_reads_its_past_saron_fixings(source):
    started = D(2026, 8, 13)  # three months before the as-of date
    b = book(swap("CHF-SARON-OIS", 0.003, started))
    assert b.npv(as_of=AS_OF) != 0.0
    rows = answered(b)
    assert ("strip", "CHF:CHF-SARON-OIS") in rows
    prints = [key for family, key in rows if family == "fixing"]
    assert len(prints) > 50 and all(key.startswith("CHF-SARON:") for key in prints)


#: The emerging-market currencies whose curve helixio's own recipe builds from
#: OIS swaps alone.
EM_OIS = {
    "DKK": "DKK-DESTR-OIS",
    "ZAR": "ZAR-ZARONIA-OIS",
    "ILS": "ILS-SHIR-OIS",
    "SGD": "SGD-SORA-OIS",
    "THB": "THB-THOR-OIS",
    "INR": "INR-MIBOR-OIS",
    "TRY": "TRY-TLREF-OIS",
}


@pytest.mark.parametrize("ccy", list(EM_OIS))
def test_an_emerging_market_curve_is_answered_from_helixios_own_recipe(source, ccy):
    template = EM_OIS[ccy]
    trade = swap(template, 0.05)
    asked = demanded(source, trade)
    assert len(asked.unresolved) == 0
    assert template in asked.strips.to_dict()["template"]
    # ZAR's recipe is the mapping's, which states the same discount and adds
    # the JIBAR projection; an OIS book still asks for the OIS strip alone.
    assert (Mapping.load().recipe(ccy) is None) == (ccy != "ZAR")
    b = book(trade)
    assert b.npv(as_of=AS_OF) != 0.0
    assert answered(b) == {("strip", f"{ccy}:{template}")}


@pytest.mark.parametrize("ccy", list(EM_OIS))
def test_an_emerging_market_swap_struck_at_the_quoted_rate_is_worth_nothing(source, ccy):
    template = EM_OIS[ccy]
    par = book(swap(template, synthetic_rate(template, "10Y")))  # the default swap is 10Y
    assert abs(par.npv(as_of=AS_OF)) < 1e-6 * NOTIONAL, template


# --- ZAR: 3M JIBAR projected off the SASW swaps over the ZARONIA discount ------

JIBAR = "ZAR-JIBAR-3M-IRS"


def test_a_jibar_swap_values_on_the_shipped_zar_recipe(source):
    b = book(swap(JIBAR, 0.05))
    assert b.npv(as_of=AS_OF) != 0.0
    assert answered(b) == {("strip", f"ZAR:{JIBAR}"), ("strip", "ZAR:ZAR-ZARONIA-OIS")}


def test_a_jibar_swap_struck_at_the_quoted_rate_is_worth_nothing(source):
    par = book(swap(JIBAR, synthetic_rate(JIBAR, "10Y")))  # the default swap is 10Y
    assert abs(par.npv(as_of=AS_OF)) < 1e-6 * NOTIONAL


def test_a_seasoned_jibar_swap_reads_its_past_jibar_fixings(source):
    b = book(swap(JIBAR, 0.05, SEASONED))
    assert b.npv(as_of=AS_OF) != 0.0
    prints = [key for family, key in answered(b) if family == "fixing"]
    assert prints and all(key.startswith("ZAR-JIBAR-3M:") for key in prints)


def test_a_seasoned_sgd_swap_reads_its_past_sora_fixings(source):
    started = D(2026, 8, 13)  # three months before the as-of date
    b = book(swap("SGD-SORA-OIS", 0.017, started))
    assert b.npv(as_of=AS_OF) != 0.0
    rows = answered(b)
    assert ("strip", "SGD:SGD-SORA-OIS") in rows
    prints = [key for family, key in rows if family == "fixing"]
    assert len(prints) > 50 and all(key.startswith("SGD-SORA:") for key in prints)


# --- non-deliverable forwards -------------------------------------------------

NDF_CURRENCIES = (
    "KRW", "INR", "TWD", "BRL", "CNY", "IDR", "EGP", "CLP", "COP", "MYR", "PHP", "PEN",
    "ARS", "KZT", "VND", "NGN", "UAH", "KES",
)  # fmt: skip
#: The NDF currencies whose recipe the mapping states, helixio having none.
STATED = ["EGP", "PEN", "ARS", "KZT", "VND", "NGN", "UAH", "KES"]


def ndf(ccy, tenor, rate, as_of=AS_OF):
    return hlx.templates.get(f"{ccy}-USD-NDF").ndf(as_of, tenor, notional=1e6, forward_rate=rate)


def synthetic_outright(ccy, locator):
    """The invented outright `synthetic_transport` gives an NDF pillar."""
    rows = Mapping.load().pillars(f"{ccy}-USD-NDF")
    return 1.0 + 0.001 * ([r.locator for r in rows].index(locator) + 1)


@pytest.mark.parametrize("ccy", ["TWD", "CLP", "COP", "MYR", "PHP", *STATED])
def test_a_non_deliverable_forward_values_with_every_key_answered(source, ccy):
    b = book(ndf(ccy, "3M", 1.0))
    assert b.npv(as_of=AS_OF) != 0.0
    assert answered(b) == {
        *USD_STRIPS,
        ("strip", f"{ccy}-CSA-USD:{ccy}-USD-NDF"),
        ("fx", f"USD/{ccy}"),
    }


@pytest.mark.parametrize("ccy", NDF_CURRENCIES)
def test_a_forward_struck_at_the_quoted_outright_is_worth_nothing(source, ccy):
    """Every shipped tenor is a pillar helixio places where the forward pays."""
    for row in Mapping.load().pillars(f"{ccy}-USD-NDF"):
        struck = book(ndf(ccy, row.locator, synthetic_outright(ccy, row.locator)))
        assert abs(struck.npv(as_of=AS_OF)) < 1e-6, (ccy, row.locator)


# --- FX forwards under USD collateral (fx-forward-points 4.4) -------------------

#: The shipped forward pairs: the currency under USD and the pair as quoted.
FORWARD_PAIRS = {
    "EUR": "EUR/USD",
    "GBP": "GBP/USD",
    "JPY": "USD/JPY",
    "ZAR": "USD/ZAR",
    "TRY": "USD/TRY",
}


def synthetic_forward(ccy, locator):
    """The outright `synthetic_transport` gives a forward pillar, in helixio's
    unit: every spot is 1.0 and the i-th pillar's points are 0.05% of it, so
    the market outright is 1 + 0.0005 i; a USD-first pair is turned round."""
    rows = Mapping.load().pillars(f"{ccy}-USD-FXSWAP")
    market = 1.0 + 0.0005 * ([r.locator for r in rows].index(locator) + 1)
    return 1.0 / market if FORWARD_PAIRS[ccy].startswith("USD/") else market


def fx_forward(ccy, tenor, outright):
    """A forward under USD collateral, struck at `outright`: the FX swap of
    helixio's own pillar, whose near leg is today's exchange at spot."""
    from helixio.calibration import helpers

    calibration_instrument = helpers.fx_swap(
        f"{ccy}-USD-FXSWAP", AS_OF, tenor, spot=1.0, outright=outright
    )
    return calibration_instrument.instrument()


@pytest.mark.parametrize("ccy", list(FORWARD_PAIRS))
def test_a_forward_under_usd_collateral_values_with_every_key_answered(source, ccy):
    b = book(fx_forward(ccy, "3M", synthetic_forward(ccy, "3M") * 1.01))
    assert b.npv(as_of=AS_OF) != 0.0
    keys = answered(b)
    assert ("strip", f"{ccy}-CSA-USD:{ccy}-USD-FXSWAP") in keys
    assert ("fx", FORWARD_PAIRS[ccy]) in keys
    assert keys >= USD_STRIPS


@pytest.mark.parametrize("ccy", list(FORWARD_PAIRS))
def test_a_forward_struck_at_the_returned_outright_is_worth_nothing(source, ccy):
    for row in Mapping.load().pillars(f"{ccy}-USD-FXSWAP"):
        struck = book(fx_forward(ccy, row.locator, synthetic_forward(ccy, row.locator)))
        assert abs(struck.npv(as_of=AS_OF)) < 1e-6, (ccy, row.locator)


def demanded(src, trade):
    seen = []

    class Recording:
        def recipes(self, ask):
            return src.recipes(ask)

        def fetch(self, demand, as_of):
            seen.append(demand)
            return src.fetch(demand, as_of)

    hlx.MarketContext(AS_OF).with_data_source(Recording()).fetch(book(trade))
    return seen[0]


@pytest.mark.parametrize("ccy", STATED)
def test_the_curve_is_demanded_from_the_mappings_recipe(source, ccy):
    asked = demanded(source, ndf(ccy, "3M", 1.0))
    assert len(asked.unresolved) == 0
    strips = asked.strips.to_dict()
    assert f"{ccy}-USD-NDF" in strips["template"]
    assert f"{ccy}-CSA-USD" in [r.key for r in source.recipes(asked.recipe_ask())]


def test_the_twd_curve_is_demanded_from_helixios_own_recipe(source):
    asked = demanded(source, ndf("TWD", "3M", 1.0))
    assert len(asked.unresolved) == 0
    assert "TWD-USD-NDF" in asked.strips.to_dict()["template"]
    assert Mapping.load().recipe("TWD-CSA-USD") is None


@pytest.mark.parametrize("ccy", STATED)
def test_an_unmapped_recipe_leaves_the_curve_unresolved(ccy):
    """What the mapping's stated NDF recipes are for: helixio has none of its own."""
    hlx.set_data_source(None)
    asked = hlx.MarketContext(AS_OF).demand(book(ndf(ccy, "3M", 1.0)))
    assert f"{ccy}-CSA-USD" in str(asked.unresolved.to_dict())


# --- credit ---------------------------------------------------------------------

TURKEY = "TURKEY/SeniorUnSec/CR14/USD"


def turkey(years=5, coupon=0.01, as_of=AS_OF, upfront=None):
    return hlx.products.credit_default_swap(
        as_of,
        "TURKEY/SeniorUnSec/CR14",
        "USD",
        f"{years}Y",
        notional=NOTIONAL,
        coupon=coupon,
        upfront=upfront,
    )


def index_swap(family, series, years=5, upfront=None, as_of=AS_OF, version=1):
    return hlx.products.index_credit_default_swap(
        family, as_of, series, f"{years}Y", notional=NOTIONAL, upfront=upfront, version=version
    )


def fake_spread(coupon, years):
    """The quoted spread the synthetic transport gives a tenor."""
    return coupon + 0.005 + 0.0002 * years


def test_a_book_holding_a_turkey_swap_values_with_every_key_answered(source):
    b = book(turkey())
    assert b.npv(as_of=AS_OF) > 0.0, "protection bought at 100bp on a name quoted wider"
    assert answered(b) == {*USD_STRIPS, ("credit", TURKEY)}
    market = b.market_context()
    assert market.credit_curve(TURKEY)[1] == 0.4
    # Units, tenors, coupon and contracts line up: each tenor's contract at the
    # 100bp coupon carries the upfront its quoted spread converts to.
    for tenor, _ in Mapping.load().credit(TURKEY).pillars:
        if tenor.endswith("M"):
            continue  # the contract builder takes whole years
        years = int(tenor[:-1])
        upfront = market.quoted_to_upfront(
            TURKEY, tenor, fake_spread(0.01, years), coupon=0.01, recovery=0.4
        )
        assert upfront > 0.0, tenor
        assert abs(turkey(years, upfront=upfront).npv(market)) < 1e-6 * NOTIONAL, tenor


@pytest.mark.parametrize(
    ("family", "curve", "coupon"),
    [
        ("CDX.NA.IG", "USD", 0.01),
        ("ITRAXX.EUROPE", "EUR", 0.01),
        ("ITRAXX.XOVER", "EUR", 0.05),
    ],
)
def test_a_book_holding_an_index_swap_values_with_every_key_answered(source, family, curve, coupon):
    """A family quoted as spreads, at the coupon read for it: 100 or 500."""
    series = hlx.credit.on_the_run(family, AS_OF) - 2
    identity = f"{family}.{series}v1"
    b = book(index_swap(family, series))
    assert b.npv(as_of=AS_OF) != 0.0
    strips = USD_STRIPS if curve == "USD" else EUR_STRIPS
    assert answered(b) == {*strips, ("credit", identity)}
    market = b.market_context()
    upfront = market.quoted_to_upfront(
        identity, "5Y", fake_spread(coupon, 5), coupon=coupon, recovery=0.4
    )
    assert abs(index_swap(family, series, upfront=upfront).npv(market)) < 1e-6 * NOTIONAL


def test_a_book_holding_a_high_yield_swap_values_from_its_price(source):
    """High Yield is quoted as a price: 102 at five years is an upfront of -2%."""
    series = hlx.credit.on_the_run("CDX.NA.HY", AS_OF)
    b = book(index_swap("CDX.NA.HY", series))
    assert b.npv(as_of=AS_OF) != 0.0
    assert answered(b) == {*USD_STRIPS, ("credit", f"CDX.NA.HY.{series}v1")}
    paid = index_swap("CDX.NA.HY", series, upfront=-0.004 * 5)
    assert abs(paid.npv(b.market_context())) < 1e-6 * NOTIONAL


def test_a_series_past_a_credit_event_is_answered_at_its_version_only(source):
    """The synthetic series before the on-the-run one is on version 3."""
    series = hlx.credit.on_the_run("CDX.NA.HY", AS_OF) - 1
    current = book(index_swap("CDX.NA.HY", series, version=3))
    assert current.npv(as_of=AS_OF) != 0.0
    assert ("credit", f"CDX.NA.HY.{series}v3") in answered(current)
    with pytest.raises(hlx.SnapshotError) as caught:
        book(index_swap("CDX.NA.HY", series)).npv(as_of=AS_OF)
    gaps = caught.value.gaps.to_dict()
    assert ("credit", f"CDX.NA.HY.{series}v1") in set(zip(gaps["family"], gaps["key"], strict=True))


def test_a_credit_quote_scenario_works_on_a_fetched_curve(source):
    b = book(turkey())
    base = b.npv(as_of=AS_OF)
    # The curve was fetched from quoted spreads, so its quotes are the
    # upfronts they converted to: a point of notional dearer.
    dearer = b.under(hlx.Scenario("+1pt").shift(f"credit_quotes({TURKEY})", 0.01), as_of=AS_OF)
    assert dearer.npv() > base


def test_a_version_bloomberg_does_not_report_is_a_gap_named_by_its_identity(source):
    series = hlx.credit.on_the_run("CDX.NA.IG", AS_OF)
    swap_v2 = index_swap("CDX.NA.IG", series, version=2)
    with pytest.raises(hlx.SnapshotError) as caught:
        book(swap_v2).npv(as_of=AS_OF)
    gaps = caught.value.gaps.to_dict()
    assert ("credit", f"CDX.NA.IG.{series}v2") in set(zip(gaps["family"], gaps["key"], strict=True))


# --- live -----------------------------------------------------------------------


def previous_weekday(day):
    day -= datetime.timedelta(days=1)
    while day.weekday() >= 5:
        day -= datetime.timedelta(days=1)
    return day


def quoted(security, as_of, today):
    """Bloomberg's own number for `security`, the way the source reads it."""
    transport = XbbgTransport()
    if as_of >= today:
        rows = transport.reference([security], ["PX_LAST"])
    else:
        rows = [r for r in transport.history([security], ["PX_LAST"], as_of, as_of)]
    (row,) = rows
    return row.value


@pytest.mark.live
@pytest.mark.parametrize("which", ["today", "previous business day"])
def test_live_a_usd_swap_book_values(which):
    today = datetime.date.today()
    as_of = today if which == "today" else previous_weekday(today)
    hlx.set_data_source(BloombergSource())

    trades = [swap("USD-SOFR-OIS", 0.035, as_of)]
    if which != "today":
        # A seasoned swap reads SOFR prints; today's last print may not be out yet.
        trades.append(swap("USD-SOFR-OIS", 0.035, as_of - datetime.timedelta(days=180)))
    b = book(*trades)
    assert b.npv(as_of=as_of) != 0.0
    rows = answered(b)
    assert rows >= USD_STRIPS
    assert b.market_context().as_of() == as_of

    # The mapping, the units and the conventions agree with Bloomberg: a 10Y
    # swap struck at Bloomberg's own 10Y quote is worth nothing, to under half
    # a basis point of running rate.
    par_rate = quoted(Mapping.load().pillar("USD-SOFR-OIS", "10Y").security, as_of, today) * 0.01
    par = book(swap("USD-SOFR-OIS", par_rate, as_of))
    assert abs(par.npv(as_of=as_of)) < 4_500, "about half a basis point on 10Y, 10mm"


@pytest.mark.live
def test_live_eur_and_cross_collateral_books_value():
    as_of = previous_weekday(datetime.date.today())
    hlx.set_data_source(BloombergSource())
    eur = book(swap("EUR-ESTR-OIS", 0.025, as_of), swap("EUR-EURIBOR-3M-IRS", 0.025, as_of))
    assert eur.npv(as_of=as_of) != 0.0
    answered(eur)
    gbp = book(swap("GBP-SONIA-OIS", 0.035, as_of))
    assert gbp.npv(as_of=as_of) != 0.0
    answered(gbp)
    csa = book(
        hlx.templates.get("USD-SOFR-OIS").swap(as_of).with_fixed_rate(0.035).with_csa("EUR").build()
    )
    under_eur = csa.npv(as_of=as_of)
    answered(csa)
    plain = book(swap("USD-SOFR-OIS", 0.035, as_of)).npv(as_of=as_of)
    assert under_eur == pytest.approx(plain, rel=0.10, abs=20_000)


@pytest.mark.live
def test_live_a_6m_swap_at_3m_plus_basis_values_near_zero_off_the_basis(tmp_path):
    """Under the documented overlay, 6M EURIBOR built from the 3M swaps and the
    quoted 3s6s basis prices a 5Y swap struck at the 3M swap plus the basis,
    `EUSW5V3` + `EUBSV5`, within what half a basis point on its fixed rate is
    worth. Not at `EUSA5`: Bloomberg's three quotes need not agree with each
    other."""
    today = datetime.date.today()
    as_of = previous_weekday(today)
    hlx.set_data_source(BloombergSource(Mapping.load(basis_overlay(tmp_path))))
    three = quoted("EUSW5V3 Curncy", as_of, today) * 0.01
    spread = quoted("EUBSV5 Curncy", as_of, today) * 0.0001
    rate = three + spread
    eusa = quoted("EUSA5 Curncy", as_of, today) * 0.01
    print(f"EUSA5 {eusa:.5%}; EUSW5V3 + EUBSV5 {rate:.5%}; apart {(eusa - rate) * 1e4:+.2f}bp")

    def five_year(fixed):
        return book(
            hlx.templates.get(SIX).swap(as_of).with_maturity("5Y").with_fixed_rate(fixed).build()
        )

    at_quote = five_year(rate)
    value = at_quote.npv(as_of=as_of)
    rows = answered(at_quote)
    assert ("strip", f"EUR:{BASIS}") in rows and ("strip", f"EUR:{SIX}") not in rows
    half_bp = abs(five_year(rate + 0.00005).npv(as_of=as_of) - value)
    assert abs(value) < half_bp, f"{value:,.0f} against half a basis point, {half_bp:,.0f}"


# The tenor each live check strikes at: three months, but for a currency whose
# strip maps no three-month pillar. CLP's outright prices only at 1M, 2M and
# 12M (see fx/ndf.toml), and its 2M is missing on some days.
LIVE_NDF_TENOR = {"CLP": "1M"}


@pytest.mark.parametrize("ccy", NDF_CURRENCIES)
def test_each_ndf_strip_maps_the_tenor_its_live_check_strikes(ccy):
    tenor = LIVE_NDF_TENOR.get(ccy, "3M")
    assert Mapping.load().pillar(f"{ccy}-USD-NDF", tenor) is not None, tenor


@pytest.mark.live
@pytest.mark.parametrize("ccy", NDF_CURRENCIES)
def test_live_a_forward_struck_at_bloombergs_outright_is_worth_nothing(ccy):
    """The outright ticker, the spot and helixio's dates agree: a forward
    struck at Bloomberg's own outright for a mapped tenor, three months where
    the strip has it, is worth nothing."""
    today = datetime.date.today()
    as_of = previous_weekday(today)
    hlx.set_data_source(BloombergSource())
    tenor = LIVE_NDF_TENOR.get(ccy, "3M")
    outright = quoted(Mapping.load().pillar(f"{ccy}-USD-NDF", tenor).security, as_of, today)
    struck = book(ndf(ccy, tenor, outright, as_of))
    assert abs(struck.npv(as_of=as_of)) < 1.0, "a dollar on a million"
    answered(struck)
    off = book(ndf(ccy, tenor, outright * 1.01, as_of))
    assert 5_000 < abs(off.npv(as_of=as_of)) < 15_000, "one percent of a million"


FAMILIES = ("CDX.NA.IG", "CDX.NA.HY", "ITRAXX.EUROPE", "ITRAXX.XOVER")


@pytest.mark.live
def test_live_credit_books_value_for_today():
    """A name and all four index families fetch, solve and value from
    Bloomberg's quotes, and a Turkey swap at 100bp carrying the upfront
    Bloomberg's own five-year spread converts to is worth nothing."""
    today = datetime.date.today()
    hlx.set_data_source(BloombergSource())
    name = book(turkey(as_of=today))
    assert name.npv(as_of=today) != 0.0
    assert ("credit", TURKEY) in answered(name)
    for family in FAMILIES:
        series = hlx.credit.on_the_run(family, today)
        index = book(index_swap(family, series, as_of=today))
        assert index.npv(as_of=today) != 0.0
        assert ("credit", f"{family}.{series}v1") in answered(index)
    market = name.market_context()
    _, recovery = market.credit_curve(TURKEY)
    spread = quoted(Mapping.load().credit(TURKEY).pillars[3][1], today, today) * 1e-4
    upfront = market.quoted_to_upfront(TURKEY, "5Y", spread, coupon=0.01, recovery=recovery)
    assert abs(turkey(5, as_of=today, upfront=upfront).npv(market)) < 1e-6 * NOTIONAL


@pytest.mark.live
def test_live_a_name_and_an_index_value_for_a_past_date():
    """Every shipped entry reads PX_LAST, which has a history, so a name and
    an index both value for a past date."""
    as_of = previous_weekday(datetime.date.today())
    hlx.set_data_source(BloombergSource())
    name = book(turkey(as_of=as_of))
    assert name.npv(as_of=as_of) != 0.0
    assert ("credit", TURKEY) in answered(name)
    for family in FAMILIES:
        series = hlx.credit.on_the_run(family, as_of)
        index = book(index_swap(family, series, as_of=as_of))
        assert index.npv(as_of=as_of) != 0.0
        assert ("credit", f"{family}.{series}v1") in answered(index)


def test_the_shipped_usd_curve_is_a_deposit_six_meetings_nine_futures_and_swaps(source):
    """The four-instrument SOFR curve, from the shipped mapping alone."""
    answers = []

    class Recording:
        """The source, keeping what it answered."""

        def recipes(self, ask):
            return source.recipes(ask)

        def fetch(self, demand, as_of):
            answers.append(source.fetch(demand, as_of))
            return answers[-1]

    hlx.set_data_source(Recording())
    b = book(swap("USD-SOFR-OIS", 0.03))
    assert b.npv(as_of=AS_OF) != 0.0
    assert answered(b) == USD_STRIPS
    market = b.market_context()
    curve = market.curve("discount(USD)")
    assert curve.parameter_count() == 1 + 6 + 9 + 17
    # One curve under both roles, its meeting pillars named by their decision.
    assert market.curve("projection(USD-SOFR)").discount(D(2031, 11, 13)) == curve.discount(
        D(2031, 11, 13)
    )
    assert curve.knot_tags()[:7] == ["anon", *["meeting:FED"] * 6]
    (answer,) = answers
    table = answer.strips.to_dict()
    by_template: dict = {}
    for template, locator, convexity in zip(
        table["template"], table["locator"], table["convexity"], strict=True
    ):
        by_template.setdefault(template, []).append((locator, convexity))
    assert [len(by_template[t]) for t in sorted(by_template)] == [9, 1, 6, 17]
    # Each future was answered with a convexity adjustment, which the synthetic
    # data reports as zero, and nothing else was.
    assert all(c == 0.0 for _, c in by_template["USD-SOFR-3M-FUT"])
    assert all(c != c for t in by_template if t != "USD-SOFR-3M-FUT" for _, c in by_template[t])
    # The futures take over where the meetings end, and helixio drops none.
    last_window = by_template["USD-SOFR-MeetingOIS"][-1][0]
    assert last_window == "2027-07-29..2027-09-16"
    assert by_template["USD-SOFR-3M-FUT"][0][0] == "2027-12"
    assert market.dropped_quotes().to_rows() == []


@pytest.mark.live
def test_live_the_five_forward_strips_answer_for_the_second_of_november():
    """Check historical coverage without embedding downloaded prices."""
    as_of = D(2026, 11, 2)
    src, answers = BloombergSource(), []

    class Keeping:
        def recipes(self, ask):
            return src.recipes(ask)

        def fetch(self, demand, on):
            data = src.fetch(demand, on)
            answers.append(data)
            return data

    keys = []
    for ccy, pair in FORWARD_PAIRS.items():
        keys += [("discount", f"{ccy}-CSA-USD"), ("fx", pair)]
    built = hlx.MarketContext(as_of).with_data_source(Keeping()).fetch(keys)
    report = built.last_fetch().to_dict()
    assert set(report["status"]) == {"answered"}, report
    for ccy in FORWARD_PAIRS:
        assert built.has("discount", f"{ccy}-CSA-USD"), ccy
    (data,) = answers
    strips = data.strips.to_dict()
    three_month = [
        value
        for template, locator, value in zip(
            strips["template"], strips["locator"], strips["value"], strict=True
        )
        if template == "TRY-USD-FXSWAP" and str(locator) == "3M"
    ]
    assert len(three_month) == 1 and three_month[0] > 0
    fx = data.fx.to_dict()
    assert dict(zip(fx["pair"], fx["rate"], strict=True))["USD/TRY"] > 0
