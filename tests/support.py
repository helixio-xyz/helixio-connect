"""Helpers the recording and historical tests share."""

import contextlib
import datetime

import helixio as hlx
from golden_build import _comparable

from helixio_connect import BloombergSource, FakeTransport, synthetic_transport

D = datetime.date
FRI = D(2026, 11, 13)
MON = D(2026, 11, 16)
TUE = D(2026, 11, 17)
WED = D(2026, 11, 18)

USD_AND_SPOT = [("discount", "USD"), ("fx", "EUR/USD")]

#: A fixed-coupon Treasury as Bloomberg describes one, with invented terms.
BOND = {
    "ID_ISIN": "US91282CJJ18",
    "ID_BB_GLOBAL": "BBG01JZY4GQ6",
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
ISIN = "US91282CJJ18"


def terminal(*days, mapping=None):
    """Invented numbers for every mapped security, printed on each of `days`."""
    fake = synthetic_transport(days[-1], mapping)
    for day in days[:-1]:
        for cell, prints in synthetic_transport(day, mapping, fixing_days=0)._history.items():
            fake._history.setdefault(cell, {}).update(prints)
    return fake


def with_bond(fake, day):
    for field, value in BOND.items():
        fake.set_reference(f"/isin/{ISIN}", field, value)
    fake.quote(f"/isin/{ISIN}", 98.5, day)
    return fake


def fetch(source, as_of, keys=USD_AND_SPOT):
    return hlx.MarketContext(as_of).with_data_source(source).fetch(keys)


def answers(source, as_of, keys=USD_AND_SPOT):
    """What `source` answered helixio for `keys`, table by table, comparable
    between two sources."""
    seen = []

    class Seen:
        def recipes(self, ask):
            return source.recipes(ask)

        def fetch(self, demand, as_of):
            answer = source.fetch(demand, as_of)
            seen.append(answer)
            return answer

    with contextlib.suppress(hlx.SnapshotError):
        hlx.MarketContext(as_of).with_data_source(Seen()).fetch(keys)
    assert seen, "helixio asked the source"
    families = ("strips", "fixings", "fx", "equity_spots", "future_prices", "bond_quotes", "credit")
    return _comparable(
        [{family: getattr(answer, family).to_dict() for family in families} for answer in seen]
    )


def usd_swap_book(day):
    swap = hlx.templates.get("USD-SOFR-OIS").swap(day).with_fixed_rate(0.035).build()
    return hlx.Book().add("SWAP-1", swap, 1.0)


class Flaky(FakeTransport):
    """A fake that fails from its `after`-th request on."""

    def __init__(self, after):
        super().__init__()
        self.after = after

    def _receive(self, request):
        if len(self.requests) >= self.after:
            self.fail("the link dropped")
        super()._receive(request)


def recorded(day, today, keys=USD_AND_SPOT, monkeypatch=None, source_module=None, **kwargs):
    """A source that has fetched `keys` at `day`, with its clock at `today`."""
    monkeypatch.setattr(source_module, "_today", lambda: today)
    source = BloombergSource(transport=terminal(day), **kwargs)
    fetch(source, day, keys)
    return source
