# How Connect requests data

A source maps Helixio keys to identifiers and fields. Its transport sends
the request and returns rows. Choose the source according to where the
observations should come from.

| Source | Transport | When to use it |
| --- | --- | --- |
| `BloombergDummySource` | Seeded synthetic data | Exercise the shipped mapping offline |
| `BloombergSource(transport=FakeTransport())` | In-memory rows you supply | Test exact values, gaps and corrections |
| `BloombergSource()` | `XbbgTransport` | Query a signed-in Terminal through `bbcomm` |
| `CustomApiSource` | `HttpTransport` or an injected fake | Use [your own mapping and service](customapi.md) |

With caching enabled, `CachingTransport` checks the [source cache](recording.md)
before forwarding requests. Calling `source.transport` methods directly
bypasses that cache. To guarantee offline execution, choose a dummy source
or inject a fake transport.

## The three requests

A transport is any object with these three methods. There is no base class to
inherit from.

```python
import datetime
from collections.abc import Mapping, Sequence

from helixio_connect import Row


class Transport:
    def reference(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        overrides: Mapping[str, str] | None = None,
    ) -> list[Row]:
        """The current value of each field of each security."""

    def history(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        start: datetime.date,
        end: datetime.date,
        overrides: Mapping[str, str] | None = None,
    ) -> list[Row]:
        """Each field's daily prints dated from start to end, inclusive."""

    def bulk(
        self,
        security: str,
        field: str,
        overrides: Mapping[str, str] | None = None,
    ) -> list[Row]:
        """One row per row of a bulk field."""
```

`overrides` are Bloomberg field overrides, as `{"FWD_CURVE_QUOTE_FORMAT": "POINTS"}`.
The source passes them to `reference` and `history` only for mapping rows that
state some (see "Overrides" in [mapping.md](mapping.md)), and such rows are
asked in a request of their own. A transport whose `history` takes no
`overrides` argument still serves every row that states none. Asked for a row
that does, it is refused with a `BloombergError` naming the transport and the
override: the request without the override would return a different quantity.

Each returns a list of `Row(security, field, date, value)`:

- `date` is the print's date in a history answer. It is `None` in a reference
  or bulk answer.
- `value` is a number, a string, a date, or, for a bulk row, a mapping of the
  row's sub-fields.

The source uses `reference` for today's values and `history` for a past date
and for fixings. `bulk` is part of the seam for callers that need it; the
source does not call it yet.

A strip of generic pillars (the n-th meeting, the n-th contract; see
`docs/mapping.md`) adds requests of its own. For each such strip the source
makes one `reference` request for what each generic is now: a meeting's two
dates, or a contract's name and accrual dates, with today's value in the same
request. A futures strip that reads a convexity adjustment makes one more
`reference` request, on the contracts the generics name. For a past date the
values come from one `history` request per strip, and the dates and contract
names are still read by `reference`, since Bloomberg reports only what a
generic is today.

A meeting's two dates are used as the strip's `dates` setting says. With
`decision`, the default, they are the days decisions are announced, and the
source moves each to the day it takes effect by helixio's rule for the bank.
With `effective`, as on the shipped ECB strip, they are already the days
decisions take effect, and the window is answered from them as they stand. A
transport, the fake included, returns whichever kind the security holds; it
does not convert. `synthetic_transport` gives an `effective` strip helixio's
seeded decisions moved to the days they take effect, and any other strip the
decisions themselves.

## The contract

A transport must keep three rules. The source relies on each.

1. **What Bloomberg does not hold is left out.** An unknown security, a field
   that does not apply, a date with no print: none of these is an exception,
   and none is a placeholder row. The source turns a missing row into a gap
   that helixio reports.
2. **Nothing is filled.** A history answer holds only the dates Bloomberg
   printed. No fill option is sent and no value is carried forward.
3. **A failure of the whole request raises `BloombergError`.** No connection,
   a timeout, a refused request. helixio wraps it in a `SourceError` with the
   `BloombergError` as its cause, so a failure is never mistaken for a gap.
   `BloombergError` is a `TransportError`, the base every transport's failure
   shares: the CustomApi transport raises `CustomApiError`, another
   `TransportError`. Catch `TransportError` to catch the failure of any vendor.

## Using the fake

`FakeTransport` keeps the same contract from memory. `quote` records that a
security printed a value on a date; a reference request then returns the value
with that date as its last update, and a history request returns it on that
date only.

```python
import datetime

import helixio as hlx
from helixio_connect import BloombergSource, FakeTransport, Mapping

day = datetime.date(2026, 11, 13)

mapping = Mapping.from_toml(
    """
    [[strip]]
    template = "USD-SOFR-OIS"
    locator = "5Y"
    security = "USOSFR5 Curncy"
    scale = 0.01

    [[strip]]
    template = "USD-SOFR-OIS"
    locator = "10Y"
    security = "USOSFR10 Curncy"
    scale = 0.01

    [[recipe]]
    key = "USD"
    currency = "USD"
    discount = [["swaps", "USD-SOFR-OIS"]]
    projection = { SOFR = "telescoping" }
    """
)

fake = FakeTransport()
fake.quote("USOSFR5 Curncy", 3.95, day)
fake.quote("USOSFR10 Curncy", 4.10, day)

source = BloombergSource(mapping, transport=fake)
market = hlx.MarketContext(day).with_data_source(source).fetch([("discount", "USD")])

assert market.has("discount", "USD")
assert len(fake.requests) == 1  # the whole demand crossed in one request
```

`fake.requests` lists every request received, so a test can count round
trips. `fake.fail("...")` makes every later request raise `BloombergError`,
and `fake.recover()` undoes it.

`synthetic_transport(day)` returns a `FakeTransport` already holding an
invented value for every security in the shipped mapping. The numbers are made
up; use it to try the package with no Terminal. A vol strip gets an invented
smile (an ATM near 7%, euro puts over calls, wings over ATM), so an EUR/USD
option fetches and values on it.

## Writing another transport

To reach Bloomberg another way (raw `blpapi` or B-PIPE), write
a class with the three methods and the contract above, and pass an instance to
the source:

```python
import datetime

from helixio_connect import BloombergError, BloombergSource, Row, Transport


class ExampleTransport:
    """Answers from invented closes: {(security, field, date): value}."""

    def __init__(self, closes):
        self.closes = closes

    def reference(self, securities, fields, overrides=None):
        raise BloombergError("this example only handles past dates")

    def history(self, securities, fields, start, end, overrides=None):
        return [
            Row(security, field, date, value)
            for (security, field, date), value in self.closes.items()
            if security in securities and field in fields and start <= date <= end
        ]

    def bulk(self, security, field, overrides=None):
        return []


feed = ExampleTransport({("USOSFR5 Curncy", "PX_LAST", datetime.date(2026, 11, 13)): 3.95})
assert isinstance(feed, Transport)

source = BloombergSource(transport=feed)
```

Two things to get right:

- **Pickling.** A source is pickled beside the market that carries it, and so
  is a transport passed to it. Hold settings, not an open connection: open the
  connection on the first request and drop it in `__getstate__`, as
  `XbbgTransport` does.
- **Security-level errors.** Bloomberg reports an unknown security inside a
  successful response. Leave that security out and log it; do not raise.

## The xbbg transport

`XbbgTransport(host="localhost", port=8194, timeout=30.0)` connects on its
first request. It needs Bloomberg's runtime library, which a Terminal installs
under `C:\blp\DAPI`; xbbg finds it there, and the `blpapi` Python package is
not needed.

## Historical usage

The built-in Bloomberg transport logs a warning before its first live
historical request per connection, including requests for fixings. Bloomberg
may impose daily, monthly or other download limits. One operation can make
several requests. The connector cannot see your remaining allowance.
Reference-only calls, synthetic transports and custom APIs do
not trigger this warning.

## Synthetic observation dates

Dummy history includes both endpoints when eligible. Registered rate fixings
use the Helixio index fixing calendar. Other series use weekdays. Missing
days stay empty. The generator makes no claim about actual publication
times, exchange closures or vendor coverage.

## Offline xbbg requests

`BloombergDummySource(seed=42)` supplies a private in-process client to
`XbbgTransport`. The adapter converts the same typed rows as in live mode.
The dummy never opens a session or falls back to Bloomberg. Its simulation
covers the following calls used by the connector.

- `bdp` supplies mapped quotes and observation dates using the source clock,
  plus generic contract and meeting metadata.
- `bdh` supplies dated quotes, including FX spots, swap points, rate strips,
  generic rate futures and fixings. Use the mapping's exact field overrides,
  including `FWD_CURVE_QUOTE_FORMAT=POINTS` for points.
- `bds` supplies an invented 2Y, 5Y and 10Y membership list for mapped
  benchmark curves with their date override, such as ZAR with
  `CURVE_DATE=20261117`. The dummy identifiers represent membership only.

Unknown fields and unsupported quote overrides return no observation.
The client implements just this subset for offline tests. It does not
simulate vendor permissions, quotas or the full xbbg API.
