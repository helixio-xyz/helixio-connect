# CustomApi: market data from a server of your own

`CustomApiSource` answers helixio from a server that implements the **helixio
market data API**, a small HTTP contract this package defines. A desk that
keeps its market data in its own systems puts a thin server in front of them,
maps helixio's keys to the server's ids, and values books from it as it would
from a Terminal.

```text
  helixio demand
       |
       v
  CustomApiSource ---- the engine BloombergSource runs: the same contract
       |               (gaps, failures, stamps, only mapped keys asked)
       |   your mapping: helixio key -> id, field
       v
  GET /v1/reference, /v1/history   --->   your server   --->   your data
```

## Quick start

```python
import datetime
import helixio as hlx
from helixio_connect import CustomApiSource

hlx.set_data_source(CustomApiSource("http://localhost:8000", mapping="desk-api.toml"))
today = datetime.date.today()
swap = hlx.templates.get("USD-SOFR-OIS").swap(today).with_fixed_rate(0.035).build()
print(hlx.Book().add("SWAP-1", swap, 1.0).npv(as_of=today))
```

The source makes no request until the first fetch, and pickles as its
configuration, as `BloombergSource` does.

## The mapping

The mapping format is the one [mapping.md](mapping.md) describes. What differs:

- **Nothing is shipped beneath it.** The shipped rows name Bloomberg
  securities, so a CustomApi mapping is your files alone. A key you do not map
  sends no request, and helixio reports it as a gap.
- **A security is the server's id, and a field is a name the server answers.**
  The API does not define field names; you and your server agree on them.
  State them once under `[defaults]`; the built-in `PX_LAST` and
  `LAST_UPDATE_DT` are Bloomberg's and are rarely what your server calls them.
- **`date_field` is required in practice.** Today's value is stamped with the
  date the server reports in `date_field`; a value with no such date is left
  out as a gap, never stamped with today.
- **An equity is asked only where you map it.** The rule that appends
  Bloomberg's `Equity` yellow key does not apply.

```toml
# desk-api.toml
[defaults."OIS"]
scale = 0.01            # the server quotes percent
field = "close"
date_field = "asof"

[strip."USD-SOFR-OIS".pillars]
1W = "usd_sofr_ois_1w"
1M = "usd_sofr_ois_1m"
3M = "usd_sofr_ois_3m"
6M = "usd_sofr_ois_6m"
1Y = "usd_sofr_ois_1y"
2Y = "usd_sofr_ois_2y"
5Y = "usd_sofr_ois_5y"
10Y = "usd_sofr_ois_10y"
30Y = "usd_sofr_ois_30y"

[[recipe]]
key = "USD"
currency = "USD"
discount = [["swaps", "USD-SOFR-OIS"]]
projection = { SOFR = "telescoping" }

[[fixing]]
series = "USD-SOFR"
security = "sofr"
field = "rate"
scale = 0.01

[[fx]]
pair = "EUR/USD"
security = "eurusd"
field = "close"
date_field = "asof"
```

### Recipes

No shipped recipe lies beneath a CustomApi mapping either. A curve whose key
your mapping gives a `[[recipe]]` is built as you state it; any other is built
with helixio's own recipe, which asks for helixio's own strips.

helixio's own USD, EUR and GBP recipes ask for four strips: the overnight
deposit, the central bank's next meetings, 3M futures on the overnight rate,
and OIS swaps. Your server answers them where it serves **generic ids** for the
meetings and the futures (below); then those curves need no recipe of yours.
Where it serves swaps alone, state a recipe of your own, as the USD one above
does. helixio's own recipes for JPY, CHF, CAD, AUD, SEK, NOK and the other
swaps-only curves need only the OIS strip.

A recipe naming a template you have not mapped is served without it, with a
warning naming what was dropped; see
[mapping.md](mapping.md#recipe-how-a-curve-is-built).

### Generic pillars: meetings and futures

Which meeting is the next one, and which futures contract is the front one,
changes as time passes. A mapping does not name them; it names **generic
ids**, the n-th meeting and the n-th contract, which your server keeps rolling
(see [Generic ids](#generic-ids) for what it must answer). The mapping states
the generics as a Bloomberg mapping does, with your field names:

```toml
# desk-api-generics.toml
[strip."USD-SOFR-DEPO"]
scale = 0.01
field = "rate"
date_field = "asof"
[strip."USD-SOFR-DEPO".pillars]
1D = "sofr"

[strip."USD-SOFR-MeetingOIS"]
bank = "FED"              # whose rule moves a decision to the day it takes effect
start_field = "start"     # the meeting's decision date
end_field = "end"         # the next meeting's
scale = 0.01
field = "close"
date_field = "asof"
[strip."USD-SOFR-MeetingOIS".generics]
1 = "fomc_1"
2 = "fomc_2"
3 = "fomc_3"
4 = "fomc_4"
5 = "fomc_5"
6 = "fomc_6"

[strip."USD-SOFR-3M-FUT"]
contract_field = "contract"   # the contract's own id
start_field = "start"         # its accrual period
end_field = "end"
count = 9
follows = "USD-SOFR-MeetingOIS"
convexity_field = "convexity" # read on the contract's own id
scale = 1.0
field = "close"
date_field = "asof"
[strip."USD-SOFR-3M-FUT".generics]
1 = "sofr_fut_1"
2 = "sofr_fut_2"
3 = "sofr_fut_3"
4 = "sofr_fut_4"
5 = "sofr_fut_5"
6 = "sofr_fut_6"
7 = "sofr_fut_7"
8 = "sofr_fut_8"
9 = "sofr_fut_9"
10 = "sofr_fut_10"
11 = "sofr_fut_11"
12 = "sofr_fut_12"
13 = "sofr_fut_13"
14 = "sofr_fut_14"
15 = "sofr_fut_15"
16 = "sofr_fut_16"

[defaults."OIS"]
scale = 0.01
field = "close"
date_field = "asof"
[strip."USD-SOFR-OIS".pillars]
4Y = "usd_sofr_ois_4y"
5Y = "usd_sofr_ois_5y"
10Y = "usd_sofr_ois_10y"
30Y = "usd_sofr_ois_30y"
```

It states no recipe: helixio's own USD recipe asks for exactly these four
strips. [mapping.md](mapping.md#generic-strips-the-n-th-meeting-the-n-th-contract)
describes each setting; what differs from a Bloomberg mapping is only the ids
and field names. Use ids without spaces: an id with one is read as a Bloomberg
ticker, and its contract's id is built by appending the generic's last word.

Map more futures than `count`, as above. The strip starts where the meetings
end, so the first few contracts are skipped, and a strip with fewer than
`count` left is refused as [incomplete](guide.md#incomplete-market-data).

Each future's convexity adjustment is the server's figure for the contract,
where it gives one, else an optional Hull-White model you supply, logged each
time. With neither the future is left out; see
[mapping.md](mapping.md#the-convexity-adjustment).

**A past date.** Each generic's value is that date's print in its history.
Which meeting or contract the generic was on that date is not asked of the
server: it is placed from helixio's own schedule for the bank, the strip's
`roll_days`, and the dates the server reports today, as it is for Bloomberg.
A date that schedule does not reach back to leaves the meeting strip out, with
a warning that its meetings cannot be established.

**Fixed pillars instead.** A server that keys each meeting or contract by its
own id may map them as fixed pillars, a window (`"2026-12-10 - 2027-01-28"`, as effective dates)
or a contract month (`"2027-06"`, `"JUN27"`) each. The mapping must then be
edited as meetings pass and contracts expire. A fixed futures pillar takes
`convexity_field` (read on its own id) and `convexity_model` too; with
neither it is answered at its price alone, an adjustment of zero, and a
warning says so.

### What this version does not read

Building the source fails, naming the file and the entry, where the mapping
states:

| Entry | Why |
| --- | --- |
| a `bond_*` rule, or a `[bond_fields]`, `[day_count]`, `[frequency]`, `[calc_type]`, `[fixed_to_floating_calc_type]` or `[floating_index]` table | bonds need reference data and call schedules the API does not define yet |
| an id holding a comma | the API lists ids separated by commas |

Strips of fixed and of generic pillars, fixings (price indices matched by month), FX spots
and forward points, NDF outrights, equity spots, futures prices, FX vol
quotes and credit ladders are all read.

## The token

```python
source = CustomApiSource(
    "https://md.desk.example", mapping="desk-api.toml", token_env="DESK_MD_TOKEN"
)
```

`token_env` names the environment variable that holds a bearer token. The
token is read from it on the first fetch and sent as
`Authorization: Bearer <token>`. It is never held by a pickled source, and
never written to a mapping, the quote cache, a log or an error. An unset variable
fails the first fetch, naming it.

A token is sent only over `https`, or to this machine (`localhost`,
`127.0.0.1`, `::1`): building a source with a token and a plain `http` URL to
another host fails. A redirect to another scheme, host or port is refused
without sending the token there. Set the base URL to the address it redirects
to instead.

## Failures and gaps

The source keeps the contract `BloombergSource` keeps:

- A value the server leaves out, or answers `null`, is a **gap**: it is left
  out and logged, never filled. A strip, credit curve or vol surface with only
  some of its quotes is refused: helixio reports a `SourceError` whose cause,
  `IncompleteMarketData`, names the missing ones. `incomplete="warn"` accepts
  it, as [the guide](guide.md#incomplete-market-data) explains. A strip with no
  pillar at all is a gap helixio's `SnapshotError` lists.
- Every outcome the contract calls a failure (below) raises `CustomApiError`,
  and helixio reports a `SourceError` with it as the cause. It is never a gap.
  `CustomApiError` and `BloombergError` are both a `TransportError`.

## Caching and refresh

`CustomApiSource` caches responses and gaps in memory. Reuse the same
instance across markets to avoid repeating requests. A cache miss can
contact the server. Set `cache=False` to bypass this cache on source
requests. An existing market still holds the inputs it fetched earlier.
To pick up a corrected value, [refresh the market](recording.md#refreshing).
For a [historical close](historical.md), set the valuation date on the
market. If you use `record()` with a custom mapping that lacks USD-SOFR,
pass `fixings=()` or name the fixing series your service supports.

## Checking a server

`check-api` asks a server what the contract says it must answer and says,
check by check, whether it did. Give it an id and field the server holds, and
a date it holds a print on:

```text
helixio-connect check-api https://md.desk.example --id usd_sofr_ois_5y --field close \
    --date 2026-11-13 --token-env DESK_MD_TOKEN
```

```text
PASS  health reports the API, its version and its capabilities: max_ids 100, overrides False, bulk False
PASS  reference answers a known id's field: usd_sofr_ois_5y.close = 3.71
PASS  reference leaves out an unknown id: left out
...
9 passed, 0 failed, 0 skipped
```

It exits 1 if any check fails. `helixio_connect.customapi.conformance.check`
is the same suite, from Python.

## The helixio market data API, version 1

### Requests

Every endpoint is a `GET` under the server's base URL, prefixed `/v1`.
Parameters are query parameters; answers are JSON in UTF-8.

| Endpoint | Parameters | Answers |
| --- | --- | --- |
| `/v1/health` | none | what the server is and can do |
| `/v1/reference` | `ids`, `fields`, optional `override.<NAME>` | today's value of each field of each id |
| `/v1/history` | `ids`, `fields`, `start`, `end`, optional `override.<NAME>` | each print from `start` to `end`, inclusive |
| `/v1/bulk` | `id`, `field` | reserved; 404 where health reports `bulk` false |

`ids` and `fields` are comma-separated; a request names at most `max_ids` ids.
Dates are ISO 8601 calendar dates, `YYYY-MM-DD`.

### Answers

```json
{"api": "helixio-market-data", "version": 1, "max_ids": 100, "overrides": false, "bulk": false}
```

`/v1/health`. The client checks `api` and `version`, splits its requests by
`max_ids`, and refuses to send an override where `overrides` is false.

```json
{"data": {"usd_sofr_ois_5y": {"close": 3.71, "asof": "2026-11-13"},
          "eurusd": {"close": 1.0841, "asof": "2026-11-13"}}}
```

`/v1/reference?ids=usd_sofr_ois_5y,eurusd&fields=close,asof`.

```json
{"data": {"sofr": {"rate": [{"date": "2026-11-12", "value": 3.66},
                            {"date": "2026-11-13", "value": 3.65}]}}}
```

`/v1/history?ids=sofr&fields=rate&start=2026-11-12&end=2026-11-13`. Prints
are listed in date order, once each.

A value is a number, a string or a boolean. A date-valued field is an ISO date
string.

### What the server leaves out

An id the server does not know, a field an id does not carry, and a date with
no print are **left out** of `data`. The server never fills, carries forward
or interpolates, and never answers an unknown id with an error status: one
bad id must not fail a batch. `null` means the same as left out.

### Outcomes

| Outcome | The client |
| --- | --- |
| 200 with the endpoint's `data` shape | reads rows from it |
| an id, field or date left out, or `null` | leaves it out: a gap |
| 400: a bad query, a reversed range, too many ids, an unsupported override | fails |
| 401 or 403 | fails |
| 404 on health, reference or history | fails |
| any 5xx | fails |
| a timeout, a refused connection | fails |
| a body that is not JSON, or lacks `data` | fails |

A failure raises `CustomApiError`, naming the path and the status or cause,
and quoting up to 500 characters of an error body. It never quotes the token.

### Generic ids

A server may serve generic ids, through the same `/v1/reference` and
`/v1/history` calls. The field names are yours; the mapping names them.

**A meeting generic** (`fomc_1`, `fomc_2`, ...) is the n-th central-bank
meeting it still refers to. It refers to a meeting from before the decision
until `roll_days` business days after it, then moves to the next: the Fed's
and the BoE's on the business day after the decision (`roll_days = 0`), the
ECB's on the second (`roll_days = 1`). Besides its value it answers:

| Field | Value |
| --- | --- |
| start | the meeting's date |
| end | the next meeting's date |

Both are decision dates, or both the days the decisions take effect, where
the strip states `dates = "effective"`.

```json
{"data": {"fomc_1": {"close": 3.60, "asof": "2026-11-16",
                     "start": "2026-12-09", "end": "2027-01-27"}}}
```

**A futures generic** (`sofr_fut_1`, ...) is the n-th contract not yet past its
last trading day. Besides its price it answers:

| Field | Value |
| --- | --- |
| contract | the contract's own id, which the server also answers |
| start | the contract's first accrual date |
| end | its last |

The contract's own id may carry the convexity adjustment, in the units the
strip's `convexity_scale` reads (basis points by default).

**A generic's history is the rolling series**: on each date, the value of the
meeting or contract the generic referred to on that date, not the history of
the one it refers to today.

### Overrides

A mapping row may state `overrides`, as Bloomberg rows do. They are sent as
`override.<NAME>=<VALUE>` parameters, and a row that states some is asked in a
request of its own. A server whose health reports `overrides` true computes
its values under them and answers 400 to one it does not support; one that
reports false answers 400 to any. The client refuses to send a request
without the overrides its row states, since that would return a different
quantity.

### Authentication

A server may require `Authorization: Bearer <token>`. A request it does not
authorise is answered 401 or 403, never with an empty `data`.
