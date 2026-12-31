# Helixio Connect guide

Helixio Connect is the market data link for [Helixio](https://github.com/helixio-xyz/helixio). It fetches the quotes, fixings and security details a valuation needs from the provider you choose: your own internal market data API, a Bloomberg Terminal, or built-in synthetic data. **Bloomberg is optional.** Start with synthetic data and inspect the inputs before you connect a provider.

| What you have | Source | Start here |
| --- | --- | --- |
| No data provider | `BloombergDummySource` | [Price a swap offline](#try-it-without-a-terminal) |
| Quotes in a CSV file, pandas or polars | `TableSource` | [Price from a table](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/table.md) |
| An internal HTTP service | `CustomApiSource` | [Map your fields](#your-own-market-data-server) |
| A signed-in Terminal on Windows | `BloombergSource` | [Connect to Bloomberg](#optional-bloomberg-integration) |

## Install

Use Python 3.12 or later on Windows, macOS or Linux. The base package requires helixio 0.2.0 or later.

To install or upgrade to the latest stable release from PyPI, run

```sh
python -m pip install --upgrade helixio-connect
```

pip installs Helixio automatically. To install Connect from source, run these commands from the root of your checkout.

```sh
python -m pip install .
python -c "import helixio_connect; print(helixio_connect.__version__)"
```

For an offline installation, put both compatible wheels in `wheels` and run `python -m pip install --no-index --find-links wheels helixio-connect`.

## Try it without a Terminal

Price a USD SOFR swap at a fixed date. The example uses invented observations and makes no network requests.

```python
import datetime
import helixio as hlx
from helixio_connect import BloombergDummySource

day = datetime.date(2026, 11, 13)
hlx.set_data_source(BloombergDummySource(seed=42))
swap = hlx.templates.get("USD-SOFR-OIS").swap(day).with_fixed_rate(0.035).build()
book = hlx.Book().add("SWAP-1", swap, 1.0)
print(book.npv(as_of=day))
print(book.last_fetch().to_rows())
```

The first line is the net present value. The next line lists the inputs Helixio requested. Look for `answered` in the report. Keep the seed, mapping, package versions and date fixed when comparing runs. Synthetic quotes and schedules are for testing only.

## Your own market data server

Use `CustomApiSource` when your service implements the [Helixio market data API](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/customapi.md). Your TOML file defines the entire mapping. For example, a five-year swap quote might come from your service's `usd_ois_5y` identifier and `close` field. If the service returns `3.71` percent, set `scale = 0.01` so Helixio receives `0.0371`.

Supply a complete [mapping and curve recipe](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/customapi.md#the-mapping), replace the example URL and set the token in the named environment variable.

```python
import helixio as hlx
from helixio_connect import CustomApiSource

source = CustomApiSource(
    "https://md.desk.example",
    mapping="desk-api.toml",
    token_env="DESK_MD_TOKEN",
)
hlx.set_data_source(source)
```

Check the service with an identifier and field it serves today.

```sh
helixio-connect check-api https://md.desk.example --id usd_ois_5y --field close --token-env DESK_MD_TOKEN
```

The API supports current and historical observations. The custom source does not retrieve bond reference data.

## Historical closes

Set the valuation date on `MarketContext` and fetch from the same provider
you use for current quotes. A past date asks for that day's close. Reusing
the source lets subsequent requests use its in-memory cache. A cache miss
can still reach the provider.

For offline tests, use `BloombergDummySource` or `FakeTransport`. Connect
keeps fetched observations in memory and writes no files. See
[historical requests](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/historical.md).

### Choose how to fetch data

| Goal | Action |
| --- | --- |
| Inspect the mapping offline | Run `helixio-connect explain USD-SOFR-OIS:5Y` |
| Reuse answers across markets | Attach the same source instance to each market |
| Check a corrected close | Assign `updated = market.refresh()` |
| Fetch several dates into memory | Use [`record()`](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/recording.md#recording-a-set-of-dates) with explicit keys and fixing series |

See the [offline example](https://github.com/helixio-xyz/helixio-connect/blob/main/examples/README.md) for a single FX quote with
no fixing history. For an HTTP provider, use the
[Custom API contract](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/customapi.md) to check the server and mapping.

## Optional Bloomberg integration

### Requirements

Direct requests require authorized Bloomberg access, a signed-in Terminal on the same Windows workstation and 64-bit Python. To install or upgrade to the latest stable release with the optional [xbbg](https://github.com/alpha-xone/xbbg) dependency, run

```sh
python -m pip install --upgrade "helixio-connect[bloomberg]"
```

From a source checkout, run

```sh
python -m pip install ".[bloomberg]"
```

Connect reaches the Desktop API through `bbcomm` on `localhost:8194`. The Terminal supplies the runtime under `C:\blp\DAPI`.

**Before fetching data**, check your entitlements and allowance. Bloomberg may impose daily, monthly or other download limits. One valuation may request many instruments. By default, `record()` can request a year of USD-SOFR fixings for a single date.

Bloomberg does not sponsor, endorse or support Helixio Connect. All trademarks belong to their respective owners. The [Apache License 2.0](https://github.com/helixio-xyz/helixio-connect/blob/main/LICENSE.md) covers the software and grants no data access or redistribution rights. Results are not investment advice. Read the [disclaimer](https://github.com/helixio-xyz/helixio-connect/blob/main/DISCLAIMER.md).

### Live example

This example requests real observations. Use a past valuation date for a historical close.

```python
import datetime
import helixio as hlx
from helixio_connect import BloombergSource

hlx.set_data_source(BloombergSource())
today = datetime.date.today()
swap = hlx.templates.get("USD-SOFR-OIS").swap(today).with_fixed_rate(0.035).build()
book = hlx.Book().add("SWAP-1", swap, 1.0)
print(book.npv(as_of=today))
```

### Bloomberg coverage

| Market | Inputs | Details |
| --- | --- | --- |
| Rates | Deposits, meeting dates, futures, OIS, swap rates and fixings | [Curve recipes](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/mapping.md#what-ships) |
| FX | Spot, forward points, non-deliverable forwards, fixings and EUR/USD volatility | [FX conventions](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/mapping.md#fx-swap-strips) |
| Credit | Credit curves, built from CDS quotes for single names and indices | [Coupons, recovery and quote types](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/mapping.md#credit-curves) |
| Securities | Equity spots, US Treasury futures, government benchmarks, bond terms and clean prices | [Security mappings](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/mapping.md#securities-equities-futures-and-bonds) |

Check the [full mapping inventory](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/mapping.md#what-ships) for currencies, tenors and identifiers. Confirm that a [fixing](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/mapping.md#the-shipped-fixings) matches your contract. The EUR/USD [volatility wings](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/mapping.md#fx-vol-strips) remain unverified.

## How it behaves

| Symptom | What to check |
| --- | --- |
| `SnapshotError` | Inspect missing keys and observation dates. Connect leaves gaps open and never substitutes an earlier close. |
| `SourceError` caused by `IncompleteMarketData` | A curve, credit curve or volatility surface has quotes missing. The message names them. See [incomplete market data](#incomplete-market-data). |
| `SourceError` caused by `OldMarketData` | A quote is older than the limit you set. See [old quotes](#old-quotes). |
| Any other `SourceError` | Inspect `__cause__` for a provider error, timeout or rejected request. |
| A curve segment is missing | Read the mapping warnings. A recipe can omit a segment when its strip is unmapped. |
| A repeated fetch returns the same value | Sources reuse prior answers, including gaps. Use `cache=False` on a new source to bypass caching. A market also retains inputs it already fetched. |

`market.refresh()` returns a new market with fresh inputs. Use `book.refresh_market_data(day)` to update a book. See [refresh examples](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/recording.md#refreshing).

### Incomplete market data

A curve can still be built when some of its points are missing, and its prices can then be materially wrong. Connect refuses such an answer. The error names each missing quote, even one beyond your trade's maturity, because the source cannot tell which points a trade needs.

```python
import datetime
import helixio as hlx
from helixio_connect import BloombergSource, IncompleteMarketData, synthetic_transport

day = datetime.date(2026, 11, 13)
terminal = synthetic_transport(day)
source = BloombergSource(transport=terminal)
try:
    hlx.MarketContext(day).with_data_source(source).fetch([("discount", "USD")])
except hlx.SourceError as error:
    if not isinstance(error.__cause__, IncompleteMarketData):
        raise
    for issue in error.__cause__.report.omitted:
        print(issue.key, issue.security, issue.reason)
```

To accept partial answers, create the source with `incomplete="warn"` and check `source.last_report` after each fetch:

- `omitted` lists the quotes that were left out, and `complete` is true when there are none.
- `substituted` lists quotes answered another way: an earlier deposit print, a modelled or zero convexity adjustment, or an assumed credit coupon. These never cause a refusal.

### Old quotes

A provider can keep returning a quote that stopped updating. A quote for today that was last updated more than five business days ago is still used, and Connect logs a warning and lists it in `source.last_report.old` with its date. Business days are Monday to Friday, with no holiday calendar.

Two settings on the source control this, as in `BloombergSource(max_quote_age=2, old_quotes="raise")`:

- `max_quote_age` sets the limit in business days. `None` turns the check off.
- `old_quotes="raise"` refuses the fetch with a `SourceError` caused by `OldMarketData`, which names each old quote. Some instruments trade rarely, so choose a limit that suits everything you fetch.

A bond price fetched with its security details is checked too, but appears only in the log or the error. Past dates need no check, because Connect reads each one from that day's own prints. The only exception is the earlier deposit print that `deposit_carry_days` allows, which `substituted` lists.

### Reading the report

The report covers the source's last `fetch` or `refresh`. It holds no quote values, and pickling a source drops it.

**Upgrading from 0.2.0:** earlier versions returned partial curves and only logged a warning. Code that relies on that now gets a `SourceError`. Fix the missing data, or set `incomplete="warn"`.

## Your own mapping

To change the five-year SOFR quote, save the [desk.toml example](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/mapping.md#overriding-and-extending) locally. A Bloomberg overlay changes the entries you specify and keeps the rest of the shipped mapping.

```python
from helixio_connect import BloombergSource

source = BloombergSource(mapping="desk.toml")
```

Check which security, field and scale a key uses before making a request.

```sh
helixio-connect explain USD-SOFR-OIS:5Y --mapping desk.toml
```

For FX forwards, specify the quote format explicitly. This overlay requests EUR/USD points and gives the divisor used to convert them.

```toml
[strip."EUR-USD-FXSWAP"]
quote = "points"
divisor = 10000.0
overrides = { FWD_CURVE_QUOTE_FORMAT = "POINTS" }
```

The default USD curve combines the overnight deposit, meeting dates, futures and swaps. To use a swaps-only curve, import `CURVE_490` from `helixio_connect` and pass `mapping=[CURVE_490, "desk.toml"]`. See [curve 490](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/mapping.md#profiles-swpms-curve-490).

## Equities, futures and bonds

The next two examples use a live Terminal. Choose a listed contract that is active on the valuation date. The bond example prints the clean quote per 100 face and then the value including accrued interest.

```python
import datetime
import helixio as hlx
from helixio_connect import BloombergSource

today = datetime.date.today()
market = hlx.MarketContext(today).with_data_source(BloombergSource())

# Equity spots and listed-future prices are fetched like any other key.
market = market.fetch([("equity_spot", "AAPL US"), ("future_price", "CBOT-ZN-2027-03")])
print(market.equity_spot("AAPL US"))

# A bond is booked from its ISIN: reference data, clean price and spread together.
market = market.fetch([("discount", "USD")]).with_securities_from(["US91282CJJ18"])
bond = market.security("US91282CJJ18").to_bond()
print(market.bond_quote("US91282CJJ18"))

# Declare the ISIN as the bond's spread key and it values to its quote.
trade = hlx.products.callable_bond(bond, [], security_spread="US91282CJJ18")
print(hlx.Book().add("BOND-1", trade, 1.0).attach_market(market).npv())
```

Connect appends the equity yellow key to tickers such as `AAPL US`. Use `equity_reference` to confirm the currency, exchange and other reference fields.

```python
from helixio_connect import equity_reference

table = equity_reference(["AAPL US", "VOD LN"])
print(table)  # name, security, currency, exchange, country, sector
```

**Prefer an ISIN or a FIGI.** Connect tries bond identifiers in this order.

1. as an ISIN
2. as a FIGI
3. as a ticker, optionally including its yellow key

Verify the resolved ISIN in `market.contents()`. A ticker can identify a different issue than the one you intended.

## Out of scope

Connect logs unsupported bond terms and leaves the identifier unanswered. Examples include floating-rate notes, inflation-linked bonds without a supported index translation and callable bonds whose calls cannot be stated. See [bond conventions](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/mapping.md#securities-equities-futures-and-bonds) for supported structures.

Connect does not supply streaming prices, intraday history, equity corporate actions or historical credit index membership. Live Bloomberg access uses the Desktop API only.

## Data use

Follow your provider and exchange agreements for retrieval, retention and redistribution. Fetching a value grants no permission to copy it to another machine. Keep vendor observations, credentials and private mappings out of public contributions.

## Development

Start in a fresh Python 3.12+ environment. The development requirements
install Helixio 0.2.0 from PyPI and Connect in editable mode.

```text
python -m pip install -r requirements-dev.txt
python -m pytest -m "not live"
ruff check . && mypy
```

## Contact

For general questions, email [info@helixio.xyz](mailto:info@helixio.xyz).
Report security concerns privately to [security@helixio.xyz](mailto:security@helixio.xyz).
See the [security policy](https://github.com/helixio-xyz/helixio-connect/blob/main/SECURITY.md) for what to include.

## Project guides

- [Mapping reference](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/mapping.md) and [Terminal verification](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/mapping.md#verifying-against-a-terminal)
- [Quotes from a CSV file or a DataFrame](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/table.md)
- [Custom API contract](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/customapi.md) and [transport examples](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/transport.md)
- [Caching and refresh](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/recording.md) and [historical requests](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/historical.md)
- [Contributing](https://github.com/helixio-xyz/helixio-connect/blob/main/CONTRIBUTING.md)

## AI skills

The optional Helixio AI package provides skills for Codex and Claude Code.
With Helixio AI installed, run `helixio-ai skills install`. To install only
the Connect skill, add `--skill helixio-connect`.

Restart the client and invoke `$helixio-connect` in Codex or `/helixio-connect` in Claude Code.
Installing skills leaves your Python packages unchanged.
