# In-memory caching and refresh

**Historical downloads.** Recording even one date can request a year of
USD-SOFR fixings by default. One operation may send multiple requests.
Bloomberg may impose daily, monthly or other download limits.
Use `fixings_from` with `record()` to set the start.

**Data permissions.** Applicable vendor and third-party agreements govern
retrieval, retention, transfer and redistribution. Fetching a value grants no
permission to copy it to another machine. Keep vendor data in authorized
environments and never include it in public contributions.

## Two places hold data

1. A Helixio market keeps the inputs it has already fetched. Asking that
   market for the same keys can return without calling the source.
2. A Connect source keeps raw responses and gaps in an in-memory
   `Recording`. A new market attached to the same source can reuse those
   responses. An uncached request can reach the provider.

This applies to `BloombergSource`, `BloombergDummySource` and `CustomApiSource`.
Run the Python blocks in order. This example uses a synthetic transport
and makes no network requests.

```python
import datetime

import helixio as hlx
from helixio_connect import BloombergSource, synthetic_transport

day = datetime.date(2026, 11, 13)
keys = [("discount", "USD"), ("fx", "EUR/USD")]
source = BloombergSource(transport=synthetic_transport(day))
market = hlx.MarketContext(day).with_data_source(source).fetch(keys)
```

## What a fetch reads from the cache

| Request | What the source does |
| --- | --- |
| A historical close already fetched | Returns the cached value. Use refresh to pick up a correction. |
| Additional keys or a wider date range | Requests only the missing inputs or dates. |
| A field the provider previously left empty | Reuses the gap while the entry is valid. |
| A date first fetched on the day itself | Reuses the intraday values that day. A later fetch replaces them with closing observations. |
| A fixing after the last available print | Checks again on a later day because publication may be delayed. |
| The same identifier with a different field or override | Treats it as a separate request. |

A successful response may contain gaps. A failed fetch leaves the source
cache unchanged. The [historical close example](historical.md) demonstrates
how to distinguish a cached response from a new request.

## Refreshing

Market and book refresh are available in Helixio 0.2.0.

For a corrected quote, use `updated = market.refresh()`. The returned market
contains the refreshed inputs. The original market retains its earlier values.
For a book with an attached market, use `book.refresh_market_data(day)`.

At the source level, `source.refresh(demand, as_of)` bypasses cached responses
and replaces the answers for the requested inputs. Only refresh when you
intend to contact the provider. [Fetching a set of dates](#recording-a-set-of-dates)
also bypasses cached answers.

## What is kept

The cache stores raw observations, the fields and date ranges requested,
and the mapping documents used by the source. For example, a quote of
`3.85` percent stays in the cache as `3.85`. The mapping applies the scale
when Helixio reads it. Changing the scale can reuse the same raw quote.
Changing the security requires a different lookup.

Dated history is indexed by observation date. Reference and bulk responses
can be specific to a valuation date, while static security details can
serve requests across dates.

```python
for held in source.cache.recorded():
    print(held.as_of, held.recorded_on, held.intraday)
```

The first date is the valuation date. The second is the day of retrieval.
An intraday entry is replaced as a unit when a later request fetches the
close. Ask for every key you need at the close, even if you requested it
intraday. A date in this listing does not guarantee complete coverage.

### Switching it off

```python
quiet = BloombergSource(transport=synthetic_transport(day), cache=False)
assert quiet.cache is None

source.cache.clear()  # forget what was fetched so far
```

The `cache` argument accepts only `True` or `False`. Setting it to `False`
disables source caching and makes `record()` unavailable. Neither disabling
the cache nor clearing it removes values from an existing market.

A pickled live source omits its cache. Each worker has its own cache.

## Recording a set of dates

`record()` fetches each distinct date in chronological order and returns a
`RecordReport`. The responses stay in the source cache. No file is created.
The [single-quote example](../examples/README.md) limits the request.
The following example uses the full default set.

```python
from helixio_connect import record

source = BloombergSource(transport=synthetic_transport(day))
report = record(source, [day])
for held in report.dates:
    print(held.as_of, len(held.answered), "answered", len(held.gaps), "gaps")
for series in report.fixings:
    print(series.series, series.start, series.end, series.prints)
```

- `keys` is what `MarketContext.fetch` takes: a list of `(kind, key)` pairs,
  or a `Book`. The separate `fixings` argument also applies when passing a book.
- With no keys it fetches the default set: every mapped FX spot between two
  G10 currencies, the USD discount curve, and the discount curve of every
  recipe built on a G10 FX-forward strip.
- `fixings` names the fixing series to keep (`("USD-SOFR",)` unless you say),
  from `fixings_from` (a year before the earliest date unless you say) to the
  latest date or yesterday, whichever comes first.
- Pass `fixings=()` to skip the additional fixing series. Check each date’s
  `answered` and `gaps` and each series’ `start`, `end` and `prints`.
- An FX volatility surface is reported quote by quote, as
  `("fx_vol", "EUR-USD-FXVOL:3M:ATM")`.
- A missing key appears in the report, and a curve with missing points does not
  stop the recording. Pricing from that date later is refused unless the source
  accepts [incomplete market data](guide.md#incomplete-market-data). A failed request raises an error.
  Previously completed dates stay cached. Connect rejects future dates
  before sending requests.

## When a request is rejected

An explicit historical usage limit stops the request without an automatic
retry. Check your allowance with Bloomberg Support. An empty response
alone indicates a gap and gives no information about your remaining allowance.

## Keep synthetic data separate

`BloombergDummySource` labels its cache `bloomberg-dummy`. Combining caches
from different providers raises `RecordingError`. The label identifies the
provider, not the seed. Keep each scenario in a separate source instance.
