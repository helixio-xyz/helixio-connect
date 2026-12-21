# Fetch one synthetic FX close

Run this after [installing Connect](../README.md#install). The dummy source
works offline and generates invented observations. This example requests
one currency pair and skips the default year of USD-SOFR fixings.

```python
from datetime import date

import helixio as hlx
from helixio_connect import BloombergDummySource, record

day = date(2026, 11, 17)
keys = [("fx", "EUR/USD")]
source = BloombergDummySource(seed=42)
report = record(source, day, keys=keys, fixings=())
print(report.dates[0].answered)
assert not report.dates[0].gaps
assert not report.fixings

market = hlx.MarketContext(day).with_data_source(source).fetch(keys)
print(market.fx_rate("EUR", "USD"))
```

The first line identifies the answered key. The second gives the number of
USD per EUR. Keep the source alive to reuse its cache. Calling `record()`
again requests fresh answers, even for a date already in memory.

For a USD curve and the default fixing history, use `record(source, day)`.
Inspect `report.dates` for missing keys and `report.fixings` for the requested
windows and print counts. See [historical closes](../docs/historical.md) for
a missing observation and [cache behavior](../docs/recording.md) for corrections.
