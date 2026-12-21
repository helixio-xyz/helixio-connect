"""Curves with a deposit build on a weekend or holiday month-end.

helixio before 0.0.12 matured a 1D deposit on the valuation date itself on
the last business day of a month ending on a weekend or holiday, and refused
the curve. These are dates it refused, through the shipped mapping.
"""

import datetime

import helixio as hlx
import pytest

import helixio_connect.bloomberg.source as source_module
from helixio_connect import BloombergSource, synthetic_transport

D = datetime.date


@pytest.mark.parametrize(
    "key, day",
    [
        ("USD", D(2026, 10, 30)),
        ("EUR", D(2026, 10, 30)),
        ("GBP", D(2026, 10, 30)),
        ("GBP", D(2026, 8, 28)),  # before the UK bank holiday on 31 August
        ("USD", D(2026, 5, 29)),
        ("EUR", D(2027, 7, 30)),
    ],
)
def test_the_shipped_curve_builds_on_a_weekend_month_end(key, day, monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: day)
    source = BloombergSource(transport=synthetic_transport(day))
    market = hlx.MarketContext(day).with_data_source(source).fetch([("discount", key)])
    assert 0.0 < market.discount_factor(key, day.replace(year=day.year + 5)) < 1.0
