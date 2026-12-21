# Data access and use

Helixio Connect is independent of Bloomberg. Bloomberg does not sponsor,
endorse or support this project. Bloomberg and Bloomberg Terminal are
trademarks of their respective owners.

The Apache License 2.0 covers the software only. It grants no rights to Bloomberg,
exchange or other third-party data. You must obtain your own authorized
access and any required entitlements. The connector provides no account,
credentials or redistribution rights.

## Cached data

The in-memory cache can include raw quotes, identifiers, reference data
and mapping text. Connect writes none of it to a file.

Check applicable agreements before retrieving, retaining, transferring
or redistributing observations. Keep data in authorized environments.
Copying observations to another machine, even one you own, requires
permission under the applicable agreements. Never include vendor data in public
code, issues, logs, screenshots or test fixtures.

## Historical downloads

Bloomberg may impose daily, monthly or other download limits. A single
operation may issue multiple requests. By default, `record()` can fetch a year of
market data for one valuation date. Review the date range,
series and fields first. The connector cannot determine your remaining
allowance. Contact Bloomberg Support about applicable limits or rejections.

## Reliability

Synthetic examples use invented numbers. Live or cached inputs may be
missing, delayed or incorrect. Verify inputs and results independently.
The software provides no investment advice or guarantee of accuracy.
