"""CURVE_490 against a live Terminal. Skipped unless HELIXIO_CONNECT_LIVE=1."""

import datetime

import helixio as hlx
import pytest

from helixio_connect import CURVE_490, BloombergSource, Mapping, XbbgTransport

pytestmark = pytest.mark.live


def test_live_the_profile_is_curve_490s_members():
    """Fails when Bloomberg changes curve 490: re-read its members and update the file."""
    rows = XbbgTransport().bulk("YCSW0490 Index", "CURVE_TENOR_RATES")
    members = {row.value["Tenor"]: row.value["Tenor Ticker"] for row in rows}
    stated = {r.locator: r.security for r in Mapping.load(CURVE_490).pillars("USD-SOFR-OIS")}
    assert stated == members


def test_live_a_one_year_swap_prices_at_curve_490s_one_year_quote():
    """A 1Y SOFR OIS matures on the curve's 12M pillar, so its par rate is that quote:
    what SWPM shows as the par coupon on curve 490."""
    today = datetime.date.today()
    swap = (
        hlx.templates.get("USD-SOFR-OIS")
        .swap(today)
        .with_maturity("1Y")
        .with_fixed_rate(0.046)
        .build()
    )
    book = hlx.Book().add("SWPM", swap, 1.0)
    source = BloombergSource(mapping=CURVE_490)
    market = hlx.MarketContext(today).with_recipes_from(book, source)
    demand = market.demand(book)
    data = source.fetch(demand, today)
    market = market.with_market_data(demand, data)
    strips = data.strips.to_dict()
    (twelve,) = [
        v
        for t, loc, v in zip(strips["template"], strips["locator"], strips["value"], strict=True)
        if t == "USD-SOFR-OIS" and loc == "12M"
    ]
    assert market.curve("discount(USD)").parameter_count() == len(strips["locator"])
    assert swap.par_rate(market) == pytest.approx(twelve, abs=1e-10)
