# Helixio Connect

Open source · Apache 2.0

**Your market data, your choice of provider.** Connect supplies the [Helixio](https://github.com/helixio-xyz/helixio) quantitative fixed income library with quotes, fixings and security details for fixed income analytics. Start with synthetic data, load a CSV file or DataFrame, connect your own API or use a Bloomberg Terminal.

## Install

Use Python 3.12 or later. To install or upgrade to the latest stable release from PyPI, run

```sh
python -m pip install --upgrade helixio-connect
```

From a source checkout, run `python -m pip install .` instead. Both commands install [Helixio](https://pypi.org/project/helixio/) automatically. The synthetic, table and custom API sources work with the base package.

For the optional coding assistant integration, see [AI skills](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/guide.md#ai-skills).

## Quickstart

Price the same forward-starting swap as in the [Helixio quickstart](https://github.com/helixio-xyz/helixio#quickstart). Connect generates the market data offline, so you can inspect what the valuation requested without a Terminal or an API key.

### LLM with Codex or Claude Code

> Use Helixio Connect with synthetic data and seed 42. As of 25 September 2026, price a 2Y2Y USD SOFR swap receiving 4.8% fixed on $100 million. Show the NPV and which market data requests were answered.

The assistant writes and runs Python like the script below, then answers from its output, for example:

> The NPV is USD 3,940,322.97. Connect answered all four market data requests: SOFR deposits, three-month SOFR futures, meeting-date OIS and SOFR swaps. The quotes are synthetic.

### Python

```python
from datetime import date
import helixio as hlx
from helixio_connect import BloombergDummySource

day = date(2026, 9, 25)
hlx.set_data_source(BloombergDummySource(seed=42))
swap = hlx.templates.get("USD-SOFR-OIS").vanilla_swap(
    day, "2Y2Y", fixed_rate=0.048, notional=100_000_000, side=hlx.products.Side.Receiver
)
book = hlx.Book().add("SWAP-001", swap, 1.0)

print(book.npv(as_of=day))
print(book.last_fetch().to_rows())
```

With Helixio 0.3.0, the NPV is USD 3,940,322.97. All four requests show `answered`. The NPV differs from Helixio’s example because Connect generates a full set of synthetic quotes in place of the six hand-picked rates. Synthetic futures have a convexity adjustment of zero.

## Market data sources

| Source | Python class | What you need |
|---|---|---|
| [Synthetic data](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/guide.md#try-it-without-a-terminal) | `BloombergDummySource` | A seed and a valuation date. Runs offline. |
| [CSV file or DataFrame](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/table.md) | `TableSource` | Your quotes in a CSV file, pandas or polars. No mapping file. |
| [Your own API](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/customapi.md) | `CustomApiSource` | An HTTP service and a mapping file for your identifiers. |
| [Bloomberg](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/guide.md#optional-bloomberg-integration) | `BloombergSource` | The `bloomberg` extra and a signed-in Terminal on Windows. |

Connect includes instrument mappings and generates synthetic observations for testing. Live and historical data require your own access and entitlements. See [Data access and use](https://github.com/helixio-xyz/helixio-connect/blob/main/DISCLAIMER.md).

## Links

[helixio.xyz](https://helixio.xyz) · [Docs](https://helixio.xyz/docs/) · [Connect guide](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/guide.md) · [Historical closes](https://github.com/helixio-xyz/helixio-connect/blob/main/docs/historical.md) · [Examples](https://github.com/helixio-xyz/helixio-connect/blob/main/examples/README.md) · [Contributing](https://github.com/helixio-xyz/helixio-connect/blob/main/CONTRIBUTING.md) · [License](https://github.com/helixio-xyz/helixio-connect/blob/main/LICENSE.md)

> [!WARNING]
> **Under active development.** Expect breaking API changes between releases. Verify results independently.
