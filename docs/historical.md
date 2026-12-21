# Fetch a historical close

Choose a provider and set the valuation date on `MarketContext`. A request for
a past date uses the close for that date. Today's values can still change.
Live providers can charge for historical requests or limit their volume.
Check permissions and download limits before requesting a range.

**Data permissions.** Applicable vendor and third-party agreements govern
retrieval, retention, transfer and redistribution. Fetching a value grants no
permission to copy it to another machine. Keep vendor data in authorized
environments and never include it in public contributions.

## Check a past date offline

This example uses an invented exchange rate. It makes no network requests.
Each market has its own valuation date. The source keeps prior responses
in memory, including gaps.

```python
from datetime import date
import helixio as hlx
from helixio_connect import BloombergSource, FakeTransport, Mapping

day = date(2026, 11, 13)
mapping = Mapping.from_toml('[fx]\n"EUR/USD" = "EURUSD Curncy"', "demo.toml")
feed = FakeTransport().quote("EURUSD Curncy", 1.10, day)
source = BloombergSource(mapping, transport=feed)


def close(as_of):
    market = hlx.MarketContext(as_of).with_data_source(source)
    return market.fetch([("fx", "EUR/USD")]).fx_rate("EUR", "USD")


print(close(day))
feed.requests.clear()
assert close(day) == 1.10
assert not feed.requests
```

A cache miss can contact the provider. The fake feed has no quote for the
previous day, so the next request reports a gap.

```python
try:
    close(date(2026, 11, 12))
except hlx.SnapshotError as exc:
    print(exc.gaps.to_rows())
else:
    raise AssertionError("Expected the previous close to be missing")

# The provider publishes the missing close. Fetch only that quote.
from helixio_connect import record

previous = date(2026, 11, 12)
feed.quote("EURUSD Curncy", 1.09, previous)
report = record(source, previous, keys=[("fx", "EUR/USD")], fixings=())
assert not report.dates[0].gaps
assert close(previous) == 1.09
```

## Read the result

The first request prints `1.1` USD per EUR. The second creates a fresh
market with the same source. The empty request log shows that the source
cache supplied the quote. The first request for the previous day prints a gap for `EUR/USD`
on 12 November. Repeating the same request can reuse that gap.

After the fake feed publishes the missing value, [`record()`](recording.md#recording-a-set-of-dates)
requests the pair again and replaces the gap. The fresh market now receives
`1.09` USD per EUR. Passing `fixings=()` avoids the separate request for
USD-SOFR history. A real request can count toward your download allowance.

## Use a provider

Use `BloombergSource()` with an authorized Terminal or configure
[`CustomApiSource`](customapi.md) with your service and mapping. Check
the requested date, calendar, field and quote units before using a value.
A provider failure raises `SourceError`. A successful request without a
required quote leaves a gap. Never substitute the previous close.

See [caching and refresh](recording.md) for corrections to published values.
The cache belongs to the source and lives in memory only.
