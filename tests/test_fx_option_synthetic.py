"""Synthetic flat smile and an independent Black forward-price check."""

import datetime as dt
import math
from statistics import NormalDist

import helixio as hlx
import pytest

import helixio_connect.bloomberg.source as source_module
from helixio_connect import BloombergSource, FakeTransport, Mapping

SPOT, POINTS, VOL, SIZE = 1.2, 25.0, 0.10, 100_000
MARKET_DATE = dt.date(2026, 11, 19)
OBSERVED = MARKET_DATE
EXPIRY = dt.date(2027, 2, 19)
DELIVERY = dt.date(2027, 2, 23)
CODES = {"ATM": "V", "25RR": "25R", "25BF": "25B", "10RR": "10R", "10BF": "10B"}

MAPPING = Mapping.from_toml(
    """
    [strip."USD-SOFR-OIS"]
    scale = 0.01

    [strip."USD-SOFR-OIS".pillars]
    3M = "USOSFRC Curncy"

    [strip."EUR-USD-FXSWAP"]
    quote = "points"
    divisor = 10000.0
    pair = "EUR/USD"
    scale = 1.0

    [strip."EUR-USD-FXSWAP".pillars]
    3M = "EUR3M Curncy"

    [fx]
    "EUR/USD" = "EURUSD BGN Curncy"

    [strip."EUR-USD-FXVOL"]
    scale = 0.01
    security = "EURUSD{quote}{tenor} BGN Curncy"
    tenors = ["3M"]

    [[recipe]]
    key = "USD"
    currency = "USD"
    discount = [["swaps", "USD-SOFR-OIS"]]
    projection = { SOFR = "telescoping" }

    [[recipe]]
    key = "EUR-CSA-USD"
    currency = "EUR"
    discount = [["fx_swaps", "EUR-USD-FXSWAP"]]
    """,
    "synthetic.toml",
)


def terminal():
    fake = (
        FakeTransport()
        .quote("EURUSD BGN Curncy", SPOT, OBSERVED)
        .quote("EUR3M Curncy", POINTS, OBSERVED)
        .quote("USOSFRC Curncy", 4.0, OBSERVED)
    )
    for quote, code in CODES.items():
        fake.quote(f"EURUSD{code}3M BGN Curncy", VOL * 100 if quote == "ATM" else 0.0, OBSERVED)
    return fake


def call(strike):
    return hlx.products.fx_option(
        "EUR", "USD", base_amount=SIZE, kind="call",
        expiry=EXPIRY, value_date=DELIVERY, strike=strike, collateral="USD",
    )  # fmt: skip


@pytest.fixture(scope="module")
def priced():
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(source_module, "_today", lambda: MARKET_DATE)
        source = BloombergSource(MAPPING, transport=terminal())
        market = hlx.MarketContext(MARKET_DATE).with_data_source(source)
        held = hlx.Book().add("ATMF", call(1.10), 1.0)
        market = market.fetch(held).with_data_source(None)
    forward = call(1.10).diagnostics(market).forward
    option = call(forward)
    return market, option, option.diagnostics(market)


def test_forward_and_flat_vol(priced):
    _, _, result = priced
    assert result.forward == pytest.approx(SPOT + POINTS / 10000, abs=1e-9)
    assert result.strike == pytest.approx(result.forward, abs=1e-12)
    assert result.vol == pytest.approx(VOL, abs=1e-9)


def test_at_forward_black_price_and_spot_delta(priced):
    market, option, result = priced
    fwd = SPOT + POINTS / 10000
    discount = market.discount_factor("USD", DELIVERY)
    # At the forward, d2 = -d1. Use an independent normal CDF.
    d1 = VOL * math.sqrt((EXPIRY - MARKET_DATE).days / 365) / 2
    n = NormalDist().cdf(d1)
    assert option.npv(market) == pytest.approx(SIZE * discount * fwd * (2 * n - 1), rel=5e-4)
    assert result.delta == pytest.approx(discount * fwd / SPOT * n, abs=2e-4)
