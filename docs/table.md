# Quotes from a CSV file or a DataFrame

`TableSource` prices from quotes you already have, in a CSV file, a pandas DataFrame or a polars DataFrame. It needs no server and no mapping file.

## Price a swap

```python
import datetime
import helixio as hlx
import pandas as pd
from helixio_connect import TableSource

day = datetime.date(2026, 9, 25)
quotes = pd.DataFrame(
    {
        "key": ["USD-SOFR-OIS:1Y", "USD-SOFR-OIS:2Y", "USD-SOFR-OIS:5Y", "USD-SOFR-OIS:10Y"],
        "value": [3.80, 3.65, 3.60, 3.75],
        "scale": 0.01,
    }
)

hlx.set_data_source(TableSource(quotes, date=day))
swap = hlx.templates.get("USD-SOFR-OIS").vanilla_swap(
    day, "5Y", fixed_rate=0.04, notional=100_000_000, side=hlx.products.Side.Receiver
)
print(hlx.Book().add("SWAP-1", swap, 1.0).npv(as_of=day))
```

A polars DataFrame with the same columns works the same way. So does a CSV file, with `TableSource("quotes.csv", date=day)`:

```csv
key,value,scale
USD-SOFR-OIS:1Y,3.80,0.01
USD-SOFR-OIS:2Y,3.65,0.01
USD-SOFR-OIS:5Y,3.60,0.01
USD-SOFR-OIS:10Y,3.75,0.01
```

Connect does not install pandas or polars. Install the one you use.

## Columns

| Column | What it holds |
| --- | --- |
| `key` | Helixio's name for the quote, from the table below. |
| `value` | The number. An empty cell or NaN means there is no quote. |
| `date` | Optional. The day the quote was observed, written as `2026-09-25` in a CSV file. |
| `scale` | Optional. The value is multiplied by it, so use `0.01` for percent and `0.0001` for basis points. An empty cell means 1. |

Other columns are ignored. If your keys or dates are in a DataFrame's index, call `reset_index()` first. Two rows with the same key and date are refused.

## Dates

Connect needs to know the day each quote was observed, so that it never prices from an old one unnoticed. There are two ways to say it.

- **One day of quotes:** leave out the `date` column and give the date once, as in `TableSource("quotes.csv", date=day)`.
- **Several days, or fixings:** add a `date` column. You can then price as of any date in the table.

You can combine them: `date=` fills the empty cells of a `date` column. A row with no date from either is refused.

## Keys and units

**Rates, spreads and volatilities are decimals after scaling.** A rate of 3.60% is `0.036`, or `3.60` with a scale of `0.01`.

| Quote | Key | Unit |
| --- | --- | --- |
| Curve point | `USD-SOFR-OIS:5Y`, a Helixio template and a tenor | Decimal rate, or a price for a future |
| Central bank meeting | `USD-SOFR-MeetingOIS:2026-10-29 - 2026-12-10`, the dates between which the rate applies | Decimal rate |
| Rate future | `USD-SOFR-3M-FUT:2026-12` | Price, such as `96.40` |
| FX forward | `EUR-USD-FXSWAP:3M` | Outright, in USD per EUR. Convert points first. |
| FX volatility | `EUR-USD-FXVOL:3M:ATM`, and `25RR`, `25BF`, `10RR`, `10BF` | Decimal volatility |
| FX spot | `EUR/USD` | Rate |
| Fixing | `USD-SOFR`, on the date of the fixing | Decimal rate |
| Equity spot | The name you booked, such as `AAPL US` | Price |
| Listed future | `CBOT-ZN-2027-03` | Price |
| Bond | The identifier you booked, such as an ISIN | Clean price per 100 |

A price index such as `US-CPI-U` is a fixing dated the first day of its reference month.

A key whose template Helixio does not know is refused when the source is built. Connect cannot tell whether any other unused key is misspelled, so check `book.last_fetch()` for gaps.

## How curves are built

Helixio normally builds a USD curve from a deposit, meetings, futures and swaps. With a table, a curve is built from whichever of those your table holds, on any date. The example above uses swaps alone. A strip your table holds on other dates and not on the one you price is still a gap.

## Missing quotes

- **Dates must match.** A quote is used only on its own date. Nothing is filled in or carried forward, so price as of a date in your table.
- **Partial curves are refused.** If your table has a 5Y point on some dates and not on the one you price, the error is `IncompleteMarketData` and names it. The same goes for a volatility surface. Set `incomplete="warn"` on the source to accept it, and read `source.last_report`.
- Meeting dates and contract months come and go, so one that is absent on a date is not reported.

See [incomplete market data](guide.md#incomplete-market-data) for the report.

## Updating the quotes

The table is read once, when you create the source. `market.refresh()` and `book.refresh_market_data(day)` read a CSV file again, with the same `date=` if you gave one. For a DataFrame, create a new `TableSource`.

A pickled source carries its quotes with it. Check that you are allowed to copy them before sending one to another machine.

## What a table cannot hold

- Credit curves.
- Bond terms. Give Helixio the bond as an `hlx.bonds.BondSpec` with `market.with_securities([spec])`. The table can then quote it by its identifier.
- Convexity adjustments for rate futures. They are taken as zero, and `last_report.substituted` says so. Leave futures out if that matters to you.
- Points on an FX forward, and other quotes that need a second number to convert.
