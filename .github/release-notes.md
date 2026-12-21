# Helixio Connect 0.2.0

This first public release connects the [Helixio](https://github.com/helixio-xyz/helixio) fixed income library to three market data sources. You can start offline and switch providers without changing the trade.

## Install

Use Python 3.12 or later. The base package installs Helixio automatically.

```sh
python -m pip install helixio-connect==0.2.0
```

## Choose a source

- **Synthetic data** — Run the [offline swap example](https://github.com/helixio-xyz/helixio-connect/blob/v0.2.0/README.md#quickstart) with `BloombergDummySource`. A fixed seed and valuation date make the inputs reproducible.
- **Your own API** — Connect `CustomApiSource` to an HTTP service implementing the [market data contract](https://github.com/helixio-xyz/helixio-connect/blob/v0.2.0/docs/customapi.md).
- **Bloomberg** — Install `python -m pip install "helixio-connect[bloomberg]==0.2.0"` for `BloombergSource`. Live access requires a signed-in Terminal on Windows and your own entitlements.

## Compatibility and data access

The offline test suite uses Helixio 0.2.0 on Python 3.12, 3.13 and 3.14. Pin versions and test upgrades while the API is under active development.

Synthetic observations are for testing. Check your provider’s download limits before requesting historical data. See [data access and use](https://github.com/helixio-xyz/helixio-connect/blob/v0.2.0/DISCLAIMER.md).
