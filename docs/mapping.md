# The instrument mapping

Keep private overlays and verification reports outside version control. The
in-memory cache can contain mapping text. Review [data access and use](../DISCLAIMER.md)
before connecting to a provider or sharing a mapping.

helixio names market inputs its own way: a quote strip is a **template** and a
list of **locators** (`USD-SOFR-OIS` at `5Y`), a fixing is a **series**
(`USD-SOFR`), a spot is a **pair** (`EUR/USD`), a credit curve is an
**identity** (`TURKEY/SeniorUnSec/CR14/USD`). Bloomberg names securities and
fields. The mapping is the translation between the two.

The mapping is data. It lives in TOML files you can read, and you correct or
extend it by adding a file of your own. No ticker exists only in code.

## What ships

| File | Covers |
| --- | --- |
| `credit/cds.toml` | what every credit entry reads, and the CDX North America Investment Grade and High Yield, iTraxx Europe and iTraxx Crossover index families, any series |
| `credit/sovereigns.toml` | the CDS ladders of 50 emerging-market sovereigns: the constituents of CDX Emerging Markets and 20 more |
| `credit/investment_grade.toml` | the CDS ladders of the constituents of CDX North America Investment Grade and iTraxx Europe |
| `credit/high_yield.toml` | the CDS ladders of the constituents of CDX North America High Yield and iTraxx Crossover |
| `curves/recipes.toml` | the recipes: USD, EUR, GBP and ZAR on their own collateral, and EUR, GBP, JPY, ZAR, TRY, EGP, PEN, ARS, KZT, VND, NGN, UAH and KES discounted under USD collateral |
| `curves/deposits.toml` | the deposit strips: the overnight SOFR, SONIA and euro short-term rates |
| `curves/meetings.toml` | the meeting strips: the 1st to 6th FOMC, MPC and ECB meeting, as generics |
| `curves/futures.toml` | the futures strips: 3M SOFR, SONIA and euro short-term rate futures, as generics, with their convexity adjustment; and, for a recipe of your own, 3M SARON, CORRA and EURIBOR futures, and 1M SOFR and Fed funds futures |
| `curves/ois.toml` | the OIS strips: SOFR, ESTR and SONIA, each from 4Y to 50Y (SONIA without 45Y); TONA, SARON, CORRA, AONIA, SWESTR and NOWA from 1W; and DESTR, ZARONIA, SHIR, SORA, THOR, MIBOR and TLREF from 1W or 1M; the strips helixio's own recipes build the JPY, CHF, CAD, AUD, SEK, NOK, DKK, ZAR, ILS, SGD, THB, INR and TRY curves from; KOFR, 1W to 30Y, for the KRW curve; and effective Fed funds, 1W to 50Y, which no shipped recipe reads |
| `curves/irs.toml` | the IRS strips: 3M and 6M EURIBOR, each from 1Y to 50Y; 3M JIBAR, 1Y to 30Y, which the ZAR recipe projects JIBAR from; and, for a recipe of your own, 6M BBSW, 3M STIBOR, 3M HIBOR, 3M CNH HIBOR, 3M SHIBOR and 3M SAIBOR |
| `curves/fras.toml` | the FRA strips, for a recipe of your own: 3M EURIBOR, 1x4 to 12x15, and 6M EURIBOR, 1x7 to 12x18 |
| `curves/nds.toml` | the NDS strips: the KRW CD NDS, from which helixio's KRW recipe projects 91-day CD; and, for a recipe of your own, the other emerging-market NDS |
| `curves/basis.toml` | the basis strips: the ESTR/SOFR cross-currency basis; and, for a recipe of your own, the SONIA/SOFR and CORRA/SOFR cross-currency basis, the ESTR/3M EURIBOR tenor basis and the EUR 3s6s basis |
| `fixings/rates.toml` | the fixings of 17 G10 rate indices, from SOFR to NOWA, and of the seven overnight indices the emerging-market curves telescope on: DESTR, ZARONIA, SHIR, SORA, THOR, MIBOR and TLREF; KRW's KOFR and 91-day CD; the 3M HIBOR, JIBAR and CNH HIBOR; and the indices the NDS strips float on |
| `fixings/inflation.toml` | the unadjusted levels of US CPI-U, UK RPI, euro-area HICP ex tobacco, French CPI ex tobacco, Italian FOI ex tobacco and Polish, South African and Turkish CPI, matched by month: helixio keys a print by the first of its month, Bloomberg dates it within that month |
| `fixings/fx.toml` | London closes for 11 pairs and NDF fixings for KRW, INR, TWD, BRL, CNY, IDR and EGP |
| `fixings/fx-listed.toml` | Bloomberg's listed fixing for 44 more currency pairs, not compared with a contract source |
| `fx/spot.toml` | the 45 spots among USD, EUR, JPY, GBP, CHF, AUD, NZD, CAD, SEK and NOK, and USD against KRW, INR, TWD, BRL, CNY, IDR, EGP, CLP, COP, MYR, PHP, PEN, ARS, KZT, VND, NGN, UAH, KES, ZAR and TRY; EUR/USD, GBP/USD, USD/JPY, USD/ZAR and USD/TRY read the BGN spot |
| `fx/forwards.toml` | forward points for EUR/USD, GBP/USD, USD/JPY, USD/ZAR and USD/TRY, the strips EUR, GBP, JPY, ZAR and TRY under USD collateral are built from |
| `fx/ndf.toml` | the NDF outrights of KRW, INR, TWD, BRL, CNY, IDR, EGP, CLP, COP, MYR, PHP, PEN, ARS, KZT, VND, NGN, UAH and KES against USD, one week to two years (CLP at 1M, 2M and 1Y only) |
| `fx/vols.toml` | the EUR/USD vol surface, one week to one year: the ATM vol and the 25- and 10-delta risk reversals and butterflies |
| `securities.toml` | the equity rule, six US Treasury futures families, the Eurex Schatz, Bobl, Bund, Buxl, OAT and BTP and the ICE Long Gilt futures families, the bond reference fields, the bond translation tables and the ZAR government benchmark curve |

They are in `helixio_connect/bloomberg/mappings/`. `curves/` holds the curve strips, one
file per kind of quote, and one file with every recipe. A strip is filed by
the family helixio gives its template: an OIS strip in `ois.toml`, an IRS strip
in `irs.toml`, a cross-currency or tenor basis strip in `basis.toml`. A deposit
strip goes in `curves/deposits.toml`, a meeting strip in `curves/meetings.toml`,
a futures strip in `curves/futures.toml` and an FRA strip in `curves/fras.toml`. `fixings/` holds every fixing. `fx/` holds every FX spot, every FX-swap
strip, every NDF outright strip and every FX vol strip. `credit/` holds every credit curve: the
index families in `cds.toml` and the single names in three files beside it. The folders are for the reader: the loader
reads any section from any file, and a recipe names its strips by template,
wherever they are.

[Verify your mapping](#verifying-against-a-terminal) against your own Terminal. Coverage depends on the date and your entitlements.

To see what is in force, with the file each row came from:

```python
from helixio_connect import Mapping

for row in Mapping.load().rows()[:3]:
    print(row.kind, row.key, row.security, row.field, row.scale, row.source)
```

## The file format

### `[strip."<template>"]`: a quote strip

```toml
[strip."USD-SOFR-OIS"]            # a template helixio registers
scale = 0.01                      # Bloomberg's number times this is helixio's number

[strip."USD-SOFR-OIS".pillars]    # locator = the Bloomberg security
1Y = "USOSFR1 Curncy"
5Y = "USOSFR5 Curncy"
10Y = { security = "USOSFR10 Curncy", field = "PX_MID" }   # a pillar may state its own
```

The table states what the strip's pillars share. Under `pillars`, each line is
one pillar: where the quote sits (a tenor, a contract code or a date) and its
security. A pillar that differs from the rest is written as a table with its
own settings.

helixio does not name the pillars it wants. It names the template, and the
source answers with every pillar the mapping has for it. The pillars of a
template are therefore its grid.

`scale` is required, for the template or for the pillar. helixio rates are
decimals, so a percent quote takes `0.01` and a basis-point quote takes
`0.0001`. A price takes `1`.

### `[fixing]`: fixing series

```toml
[fixing]
"USD-SOFR" = { security = "SOFRRATE Index", scale = 0.01 }
```

The security is the one whose history holds the prints. `scale` is required.
The key is the series as helixio asks for it, which is one of two things:

- a rate index helixio registers (`USD-SOFR`, `EUR-EURIBOR-3M`), or
- an FX fixing series: `FX-` and two different currency codes in upper case.
  A non-deliverable forward on the Korean won reads `FX-USDKRW`; a resetting
  EUR/USD swap reads `FX-EURUSD`.

```toml
[fixing]
"FX-USDKRW" = { security = "KOBRUSD Index", scale = 1 }
```

The two currencies are kept in the order written. helixio asks for
`FX-CADUSD` and for `FX-USDCAD`, and they are different series, so the entry
must be spelled the way helixio asks. Any three letters are a currency code:
an entry for a currency helixio has no template for loads, and is served once
helixio asks for it.

### `[fx]`: spots

```toml
[fx]
"EUR/USD" = "EURUSD Curncy"
"GBP/USD" = { security = "GBPUSD Curncy", field = "PX_MID" }
```

`scale` defaults to 1 here. The pair must be spelled as helixio quotes it
(`EUR/USD`, `USD/JPY`), because that is the only spelling it ever asks for; an
entry for `USD/EUR` is refused, naming the spelling to use.

### `[[recipe]]`: how a curve is built

```toml
[[recipe]]
key = "USD"                               # the collateral key
currency = "USD"
discount = [["swaps", "USD-SOFR-OIS"]]    # [role, template], in order
projection = { SOFR = "telescoping" }     # per index: "telescoping" or a template
```

A recipe may name a deposit, a policy path, futures and swaps, in that order;
the shipped USD recipe names all four. A source that cannot answer a strip
would leave a gap, so before a recipe is served it is cut down to the
templates that have pillars. A key with no recipe row is left to helixio's own
recipe.

What is cut is said, once for each mapping a source is built on, as a logged
warning naming the recipe, the file it came from, and each discount segment or
projection dropped with its template:

```text
recipe USD (desk.toml) is served without its futures discount segment: template USD-SOFR-3M-FUT has no mapping rows
```

A recipe cut down to no discount segment, and with no `via`, is not served at
all, and the warning says helixio's own recipe is used for its key. A curve
that loses its front end this way is easy to miss, so read the warning as an
instruction: map the template, or state a recipe of your own that leaves it
out. The shipped mapping alone cuts nothing.

### Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| `security` | required | the Bloomberg security |
| `field` | `PX_LAST` | the field the value is read from |
| `date_field` | `LAST_UPDATE_DT` | the field today's value is stamped from |
| `scale` | required (1 for a spot) | a positive number |
| `quote`, `divisor`, `pair` | none | FX-swap strips only; see below |
| `overrides` | none | strips only: Bloomberg field overrides, as a table of names to text values |

A strip's template may state any of these but `security`, for all its pillars,
and so may the `[defaults]` table of its family. [Levels and defaults](#levels-and-defaults)
says how the levels are read and lists every setting.

### Overrides

A strip may state Bloomberg field overrides. They are sent with the request
that reads the strip's securities, for today and for a past date alike:

```toml
[strip."EUR-USD-FXSWAP"]
overrides = { FWD_CURVE_QUOTE_FORMAT = "POINTS" }
```

A pillar may state its own, which replace its template's whole table. An empty
table, `overrides = {}`, states that there are none; that is how an overlay
removes an override a shipped strip states. Securities that state different
overrides are never asked in one request, so an override reaches only the rows
that state it. The [source cache](recording.md) distinguishes requests by
security, field and overrides.

### One row per key

Strips, fixings and spots can also be written one row per key. A file uses one
form or the other for each of the three:

```toml
[[strip]]
template = "USD-SOFR-OIS"
locator = "5Y"
security = "USOSFR5 Curncy"
scale = 0.01

[[fixing]]
series = "USD-SOFR"
security = "SOFRRATE Index"
scale = 0.01

[[fx]]
pair = "EUR/USD"
security = "EURUSD Curncy"
```

A `[[strip]]` row is a pillar that states its own settings. What it leaves out
it takes from its template, like any other pillar.

## Levels and defaults

Every setting of a key is decided on its own, by the nearest level that
states it:

| Level | For a strip | For a fixing, spot, equity or future | For a credit curve |
| --- | --- | --- | --- |
| nearest | the pillar | the row | the entry |
| | the strip's template | | |
| | `[defaults."<family>"]` | `[defaults.<kind>]` | `[defaults.credit]` or `[defaults.credit_index]` |
| farthest | the built-in default | the built-in default | the built-in default |

**The level comes first, the file second.** A nearer level wins whichever file
states it; within one level, the file loaded later wins. So a default in your
overlay replaces a shipped default, and does not replace what a shipped strip
states for itself.

### `[defaults]`: settings stated once

A default is stated for a template family, by helixio's name for it, and
applies to every strip on a template of that family:

```toml
[defaults."OIS"]
scale = 0.01                      # every OIS strip is quoted in percent

[strip."USD-SOFR-OIS".pillars]    # so a strip states only its pillars
1Y = "USOSFR1 Curncy"
5Y = "USOSFR5 Curncy"

[strip."EUR-ESTR-OIS".pillars]
1Y = "EESWE1 Curncy"
```

or for a kind of entry (`fixing`, `fx`, `equity`, `future`, `credit`,
`credit_index`):

```toml
[defaults.fixing]
scale = 0.01

[fixing]
"USD-SOFR" = "SOFRRATE Index"
"EUR-ESTR" = "ESTRON Index"
```

The families are helixio's: `OIS`, `IRS`, `deposit`, `meeting-date OIS`,
`rate future`, `cross-currency swap`, `FX swap`, `NDF` and the rest of
`helixio.templates.catalogue()`. A default takes the settings its family or
kind takes; a name that is neither a kind nor a family, or a setting the
family does not take, is refused when the file is loaded.

The shipped files state this way everything a family shares: the scale of
each family of strips, how FX forwards are read, and what a credit entry reads
its coupon, recovery and version from. A strip states for itself only what is
its own, such as an FX-forward strip's divisor and pair.

### `unset`: no value at this level

A level may say that it has no value for a setting, so that nothing from a
farther level reaches it. Where the setting has a built-in default, that
applies; where it has none, the setting is absent.

```toml
[defaults."OIS"]
scale = 0.01
field = "PX_MID"

[strip."USD-SOFR-OIS"]
unset = ["field"]                 # this strip reads the built-in PX_LAST

[strip."USD-SOFR-OIS".pillars]
1Y = "USOSFR1 Curncy"
```

`unset` is accepted wherever settings are: a `[defaults]` table, a strip's
table, a credit entry, and a pillar or row written as a table. Naming a
setting the same table also states is refused.

It differs from `overrides = {}`. That is a value: the strip states that it
sends no overrides. `unset = ["overrides"]` states nothing, and the strip
falls back to the built-in default, which is also to send none.

### Replacing a strip whole

Layering adds pillars and never removes one, so an overlay that wants a
strip's grid to be exactly its own states `replace = true` for the template.
Every pillar and every template setting the files beneath state for that
template is dropped, and the strip is what this file states. A later file lays
over it as usual.

```toml
# over the shipped mapping: only these three USD swaps, whatever its strip quotes
[strip."USD-SOFR-OIS"]
replace = true

[strip."USD-SOFR-OIS".pillars]
2Y = "USOSFR2 Curncy"
5Y = "USOSFR5 Curncy"
10Y = "USOSFR10 Curncy"
```

The family's default still applies to a replaced strip: it is stated for every
strip of the family, not for this one, so the strip above reads the shipped
`[defaults."OIS"]` scale of 0.01. To drop a default setting too, name it under
`unset` beside `replace`.

`replace` is `true` or `false`, and a strip that states `replace = true` must
state its pillars or generics: replacing a strip with nothing is refused.
`explain` shows which file replaced a strip.

### Where a value came from

`Mapping.explain` lists each setting of one key with its value, the level
that set it and the file:

```python
from helixio_connect import Mapping

for line in Mapping.load().explain("EUR-USD-FXSWAP:1M"):
    print(line)
```

```text
security = 'EUR1M Curncy'  <- pillar EUR-USD-FXSWAP:1M (fx/forwards.toml)
field = 'PX_LAST'  <- built-in
date_field = 'LAST_UPDATE_DT'  <- built-in
scale = 1.0  <- default defaults."FX swap" (fx/forwards.toml)
quote = 'points'  <- default defaults."FX swap" (fx/forwards.toml)
divisor = 10000.0  <- template EUR-USD-FXSWAP (fx/forwards.toml)
pair = 'EUR/USD'  <- template EUR-USD-FXSWAP (fx/forwards.toml)
overrides = (('FWD_CURVE_QUOTE_FORMAT', 'POINTS'),)  <- default defaults."FX swap" (fx/forwards.toml)
```

The key is a pillar (`USD-SOFR-OIS:5Y`), the template of a strip of generic
pillars, a fixing series, a pair, a futures family, or a credit name or index
family. From the command line, with your overlays:

```text
helixio-connect explain USD-SOFR-OIS:5Y --mapping desk.toml
```

### Every setting

What takes each setting, the levels it may be stated at, and what it is where
nothing states it. For a credit curve the entry is the `template` level.

| Setting | Taken by | Stated at | Built-in default |
| --- | --- | --- | --- |
| `field` | any strip; fixing; fx; equity; future; credit; credit_index | pillar, template, default | PX_LAST |
| `date_field` | any strip; fixing; fx; equity; future; credit; credit_index | pillar, template, default | LAST_UPDATE_DT |
| `scale` | any strip; fixing; fx; equity; future; credit; credit_index | pillar, template, default | 1.0 (fx); 1.0 (equity); 1.0 (future); required: strip, fixing, credit, credit_index |
| `quote` | strip: FX swap; credit; credit_index | pillar, template, default | required: credit, credit_index |
| `divisor` | strip: FX swap | pillar, template, default | none |
| `pair` | strip: FX swap, NDF | pillar, template, default | none |
| `overrides` | any strip | pillar, template, default | none sent |
| `start_field` | strip: meeting-date OIS, rate future | template, default | none |
| `end_field` | strip: meeting-date OIS, rate future | template, default | none |
| `contract_field` | strip: rate future | template, default | none |
| `convexity_field` | strip: rate future | template, default | none |
| `bank` | strip: meeting-date OIS | template, default | none |
| `dates` | strip: meeting-date OIS | template, default | decision |
| `roll_days` | strip: meeting-date OIS | template, default | 0 |
| `count` | strip: rate future | template, default | none |
| `follows` | strip: rate future | template, default | none |
| `convexity_scale` | strip: rate future | template, default | 0.0001 |
| `convexity_model` | strip: rate future | template, default | none |
| `coupon` | credit; credit_index | template, default | none |
| `coupon_field` | credit; credit_index | template, default | none |
| `coupon_scale` | credit; credit_index | template, default | 0.0001 |
| `recovery_field` | credit; credit_index | template, default | required: credit, credit_index |
| `version_field` | credit_index | template, default | none |

A setting marked required has no built-in default for those kinds: a key that
no level gives one is refused when the files are loaded, and the message names
the levels at which it may be stated.

## Generic strips: the n-th meeting, the n-th contract

A pillar under `pillars` sits at a fixed place: a tenor, a date, a contract.
Some quotes are not like that. Bloomberg quotes the overnight rate between
central-bank meetings as "the 1st meeting", "the 2nd meeting", and a futures
strip as "the 1st contract", "the 2nd contract". Which meeting or contract
each one is changes as time passes.

A strip on a meeting-OIS or rate-future template may state such pillars under
`generics`, keyed by ordinal. The source reads what each one is now with its
value, and answers helixio an ordinary locator.

```toml
[strip."USD-SOFR-MeetingOIS"]
scale = 0.01
bank = "FED"                    # whose rule dates the windows
start_field = "SW_EFF_DT"       # the meeting's decision date
end_field = "MATURITY"          # the next meeting's decision date

[strip."USD-SOFR-MeetingOIS".generics]   # ordinal = the Bloomberg security
1 = "USSOSR1 Curncy"
2 = "USSOSR2 Curncy"

[strip."EUR-ESTR-MeetingOIS"]
scale = 0.01
bank = "ECB"
dates = "effective"             # these fields hold the day a decision takes effect
roll_days = 1                   # the 1st generic moves on two business days after a decision
start_field = "SW_EFF_DT"
end_field = "MATURITY"

[strip."EUR-ESTR-MeetingOIS".generics]
1 = "EESF1A Curncy"
2 = "EESF2A Curncy"

[strip."USD-SOFR-3M-FUT"]
scale = 1
contract_field = "FUT_CUR_GEN_TICKER"    # the contract a generic is now
start_field = "INT_RATE_FUT_START_DT"    # its first accrual date
end_field = "INT_RATE_FUT_END_DT"        # its last accrual date
count = 2                                # how many contracts the strip answers
follows = "USD-SOFR-MeetingOIS"          # start where this strip's windows end
convexity_field = "CONVEXITY_BIAS_BASIS_POINTS"

[strip."USD-SOFR-3M-FUT".generics]
1 = "SFR1 Comdty"
2 = "SFR2 Comdty"
3 = "SFR3 Comdty"
```

A strip states `pillars` or `generics`, never both. A generic takes `scale`,
`field` and `date_field` from its template like any pillar, and an overlay
replaces one generic by its ordinal.

| Setting | For | Meaning |
| --- | --- | --- |
| `start_field`, `end_field` | both, required | a meeting's date and the next meeting's; or a contract's first and last accrual dates |
| `bank` | meetings, required | the central bank whose rule gives the date a decision takes effect: `FED`, `ECB` or `BOE` |
| `dates` | meetings | `decision` (the default) where the date fields hold the day a decision is announced, `effective` where they hold the day it takes effect |
| `roll_days` | meetings | how many business days after a decision the generics still refer to that meeting; `0` where not stated. Used for a past date only |
| `count` | futures, required | how many consecutive contracts the strip answers |
| `follows` | futures | a meeting strip; the first contract answered is the first whose accrual starts on or after that strip's last window ends |
| `contract_field` | futures | the field naming the contract a generic is now; required where `convexity_field` is stated |
| `convexity_field` | futures | the field holding a contract's convexity adjustment, read from the named contract; on a strip of fixed pillars, from each pillar's own security |
| `convexity_scale` | futures | what that field's value is multiplied by; `0.0001`, for basis points, where not stated |
| `convexity_model` | futures | a Hull-White volatility and mean reversion, used where the field gives no adjustment |

### How a meeting generic is answered

Bloomberg reports the meeting's decision date and the next meeting's. The
source answers the window from the day the first decision takes effect to the
day the next one does, by helixio's rule for the bank: for the Fed, the
business day after the decision. For the Bank of England a decision
takes effect the day it is announced.

**Not every Bloomberg series reports decisions.** The ECB generics
(`EESF{n}A Curncy`) report the days decisions take effect. A strip whose fields hold effective dates says `dates =
"effective"`, and the source answers its window from Bloomberg's two dates as
they stand. `dates` is `decision` where it is not stated.

**The meeting dates are always Bloomberg's.** helixio carries a schedule of
its own, and the two can differ: the source follows the dates returned by the provider. helixio names a curve pillar by its meeting
(`FED 2026-12-09`) only where its own schedule holds the decision that opens
the window; a window Bloomberg dates otherwise is labelled by its dates. The
verification script lists every date the two disagree on.

Six generics ship for each bank: `USSOSR{n} Curncy` for the FOMC,
`GPSF{n}A Curncy` for the MPC and `EESF{n}A Curncy` for the ECB. When
provider dates differ from the Helixio schedule, the source uses the dates
returned with the quotes.

A generic that returns no value, no meeting date or no next meeting date is
left out and logged. Its date is not taken from the generic beside it.

No pillar covers the meeting period in progress. From the deposit to the end
of the first window the curve holds one forward, set by the 1st meeting's
rate.

### How a futures strip is answered

Each generic names its current contract and reports its accrual dates. The
strip answers `count` consecutive contracts, each under its contract month.
Where it follows a meeting strip, it starts at the first contract whose
accrual starts on or after the last window answered ends, so the futures take
over where the meetings stop. That is the handover helixio's recipe keeps: a
future starting before it overlaps the last window, and helixio would drop it.
Where the meeting strip answers
nothing, the futures strip starts at its first generic.

Map more generics than `count`: the start moves back as meetings pass. Sixteen
ship for a count of nine.

### The convexity adjustment

A future's price implies the futures rate, which sits above the forward rate
the curve should hold. The difference is the convexity adjustment.

Each future is answered with its adjustment, in this order:

1. Bloomberg's figure for the contract the generic names, where
   `convexity_field` is stated and returns one. The field is empty on a
   generic security, which is why the contract is read first.
2. The Hull-White adjustment for the contract's accrual period, where
   `convexity_model` is stated. Each use is logged.
3. Otherwise the future is left out, and the short strip is refused unless the
   source accepts [incomplete market data](guide.md#incomplete-market-data). It is never answered at an adjustment of
   zero, which would say the future and the forward coincide.

The shipped strips have no fitted parameters. To opt into the Hull-White
fallback, supply your own `sigma` and `mean_reversion` in a local
`convexity_model` table for the strip.

#### On a strip of fixed pillars

A futures strip may also be written as fixed pillars, each a contract month
(`"2027-06"` or `"JUN27"`) and its security. `convexity_field`,
`convexity_scale` and `convexity_model` apply to it too (the generic-only
settings, `contract_field`, `count` and `follows`, are refused there):

```toml
[strip."USD-SOFR-3M-FUT"]
scale = 1.0
convexity_field = "CONVEXITY_BIAS_BASIS_POINTS"

[strip."USD-SOFR-3M-FUT".pillars]
JUN27 = "SFRM7 Comdty"
SEP27 = "SFRU7 Comdty"
```

Each pillar's adjustment is the field read on the pillar's own security,
else the model's over the accrual period the template gives that contract
month. One difference from a generic strip: a fixed pillar with neither is
still answered, at its price alone, which helixio reads as an adjustment of
zero. That is how fixed futures pillars have always been answered, and a
mapping that relies on it keeps working; a warning names the strip and its
pillars once for each mapping a source is built on, so the zero is never
silent. State a model to correct it.

### A past date

For a past date each generic's value is that date's print, placed on the
meeting or contract the generic was on that date:

- a meeting generic was the n-th meeting the generics still referred to on
  that date. A generic refers to a meeting through its decision day and
  `roll_days` business days after it. Bloomberg's FOMC and MPC generics move
  on the day after the decision (`roll_days = 0`), so on a decision day the
  1st generic is still that day's meeting. Its ECB generics move on the second
  business day after (`roll_days = 1`): after a Thursday decision, the Friday
  is still that meeting and the Monday is the next, though the rate changes
  only on the Wednesday. The meetings the generics refer to today are
  Bloomberg's; those they have moved off since come from helixio's schedule
  for the bank, as decisions or, on a strip of effective dates, as the days
  they took effect. A date that schedule does not reach back to leaves the
  strip out. On an MPC decision day the first BoE generic can roll ahead
  of the second. A historical GBP curve may then assign the first quote
  to the preceding meeting;
- a futures generic was the n-th contract whose last trading day was on or
  after the date.

For historical dates the connector requests the current adjustment for the
named contract. If that value is missing, as can happen after expiry, the
generic is omitted unless your overlay supplies a model. Fixed pillars read
the same field but retain the price-only behavior described above.
A futures generic's history follows the Terminal's own futures
roll setting. The mapping assumes contracts roll at expiry.

## Swaps-only curves on helixio's own recipes

helixio ships a recipe for the JPY, CHF, CAD, AUD, SEK and NOK curves on
their own collateral: OIS par swaps on the overnight index, with that index
telescoping. There is no deposit, meeting or futures segment. The mapping
states none of these recipes. It ships the strip each one reads, and helixio's
recipe builds the curve. A change to helixio's recipe for one of these
currencies reaches you with no change here.

| Curve | Template | Bloomberg root | Pillars | Left out |
| --- | --- | --- | --- | --- |
| JPY | `JPY-TONA-OIS` | `JYSO` | 1W to 40Y | 50Y: no price |
| CHF | `CHF-SARON-OIS` | `SFSNT` | 1W to 50Y | none |
| CAD | `CAD-CORRA-OIS` | `CDSO` | 1W to 40Y | 50Y: no price |
| AUD | `AUD-AONIA-OIS` | `ADSO` | 1W to 40Y | 50Y: no price |
| SEK | `SEK-SWESTR-OIS` | `SKSWS` | 1W, 2W, then 3M to 40Y | 1M and 2M (see below); 50Y: no price |
| NOK | `NOK-NOWA-OIS` | `NKS` | 1W to 30Y | 40Y and 50Y: no price |

Where quotes are available, each strip covers 1W, 2W, 1M to 6M, 9M, 1Y, 18M, then
every year to 10Y, 12Y, 15Y, 20Y, 25Y, 30Y, 40Y and 50Y.
Each strip floats on its overnight index. The SEK strip has two exceptions.

- **SEK reads `SKSWS`**, Bloomberg's SWESTR curve. `SKSWTN` is on Bloomberg's
  other SEK OIS curve, not on the SWESTR one, and is not used.
- The SEK strip omits 1M and 2M.

To put the SEK 1M and 2M pillars back, map them in your file:

```toml
# over the shipped mapping
[strip."SEK-SWESTR-OIS".pillars]
1M = "SKSWSA Curncy"
2M = "SKSWSB Curncy"
```

The fixing each curve telescopes on is in `fixings/rates.toml`. NZD ships on
the `NDSO` root, 1W to 25Y (`NDSO30` does not price), with no fixing:
Bloomberg carries no NZIONA print, only fallback rates compounded from it
(`XNZIONA1 Index` and on) and the official cash rate (`NZOCR Index`), which is
another series. A swap already started needs its NZIONA prints from an overlay.

### Emerging-market swaps-only curves

helixio ships the same kind of recipe for DKK, ZAR, ILS, SGD, THB, INR and
TRY, and the mapping again states none, but for ZAR: its recipe is stated
with the same ZARONIA discount so that it can also project JIBAR (see
[ZAR: JIBAR over the ZARONIA discount](#zar-jibar-over-the-zaronia-discount)).
The configured tenors vary by currency.

| Curve | Template | Bloomberg curve | Root | Pillars | Left out |
| --- | --- | --- | --- | --- | --- |
| DKK | `DKK-DESTR-OIS` | YCSW0554 | `DKSWD` | 1M to 30Y | none |
| ZAR | `ZAR-ZARONIA-OIS` | YCSW0584 | `SAOIAA` | 1M to 30Y | the curve's 1D member, ZARONIA itself, which is not a swap |
| ILS | `ILS-SHIR-OIS` | YCSW0585 | `ISOIS` | 1W to 20Y | none |
| SGD | `SGD-SORA-OIS` | YCSW0527 | `SDSOA` | 1M to 30Y | none |
| THB | `THB-THOR-OIS` | YCSW0146, onshore | `TBSWI` | 1W to 20Y | none |
| INR | `INR-MIBOR-OIS` | YCSW0046, onshore | `IRSWO` | 1M to 10Y | none |
| TRY | `TRY-TLREF-OIS` | YCSW0522 | `TYSO` | 1M to 10Y | 1W and 2W |

- **DKK, ZAR, SGD, INR and TRY start at 1M.** Before the first pillar the
  curve rests on helixio's own extrapolation, and a swap already started on
  the published fixing.
- **INR and THB are the onshore swaps.** The offshore OIS (`IRSWNI`, `TBSWH`)
  settles in USD and belongs with the curves under USD collateral that the
  NDF strips build. It is not used here.
- **The ladders stop where the market does:** 10Y for INR and TRY, 20Y for ILS
  and THB. Longer trades are valued past the last pillar.
- **The short end can sit well above the fixing.**

KRW ships too, with a second strip: helixio's KRW recipe telescopes KOFR on
the KOFR swaps and projects 91-day CD off a CD NDS strip, solved against the
offshore KRW curve the NDF strip builds and the dollar curve.

| Curve | Template | Bloomberg curve | Root | Pillars |
| --- | --- | --- | --- | --- |
| KRW | `KRW-KOFR-OIS` | | `KWKON` | 1W to 30Y |
| KRW 3M CD | `KRW-CD-NDS` (`curves/nds.toml`) | YCSW0205, offshore | `KWSWNI` | 6M to 30Y; the curve's 3M member is the CD fixing |

The fixings are `KRW-KOFR` (`KRFRRATE Index`) and `KRW-CD-3M`
(`KWCDC Index`). The CD projection requires the NDS strip.

The MXN and HKD curves on helixio's recipes are not shipped yet, each for its own reason:

- MXN's F-TIIE swaps run in 28-day periods.
- Bloomberg's HKD OIS stops at 1Y and continues on HIBOR swaps. The HIBOR swaps ship as `HKD-HIBOR-3M-IRS`, with the `HKD-HIBOR-3M` fixing, for a recipe of your own. Bloomberg prices no HKD/USD HIBOR/SOFR basis, so `HKD-USD-HIBOR-SOFR-BASIS` is not mapped.

## EURIBOR projection curves

The shipped EUR recipe in `curves/recipes.toml` projects two EURIBOR tenors,
each off its own IRS strip and over the €STR discount curve: `EURIBOR` off
`EUR-EURIBOR-3M-IRS` and `EUR-EURIBOR-6M` off `EUR-EURIBOR-6M-IRS`.

| Curve | Template | Securities | Pillars |
| --- | --- | --- | --- |
| 3M EURIBOR | `EUR-EURIBOR-3M-IRS` | `EUSW{n}V3 Curncy` | 1Y to 10Y, 12Y, 15Y, 20Y, 25Y, 30Y, 40Y, 50Y |
| 6M EURIBOR | `EUR-EURIBOR-6M-IRS` | `EUSA{n} Curncy`, "EUR SWAP ANN (VS 6M)" | the same 17 tenors |

- **The label names nothing but the entry.** helixio files a projection
  curve under the index its strip's swaps float on (`EUR-EURIBOR-3M`,
  `EUR-EURIBOR-6M`), whatever the recipe calls it. The 6M entry is labelled
  with its index code; the 3M one keeps `EURIBOR`, the label in helixio's own
  EUR recipe. A 6M strip is asked for only when a book needs 6M EURIBOR.
- **Both curves start at the 1Y swap.** A strip holds swaps only, so the
  FRAs and the fixing Bloomberg's own 6M curve (YCSW0045) starts from are not
  used; before 1Y the curve rests on the first swap. A swap already started
  reads its current fixing, `EUR003M Index` or `EUR006M Index`.
- **The two strips share their tenors,** so the 3s6s basis they imply is read
  at the same points. `EUSA` also prices 18M, 11Y, 35Y and 45Y; they are not
  shipped.
- **The basis is implied, not fitted.** Both legs of a 3s6s project an index
  named `EURIBOR`, but helixio keys each curve by its index code
  (`EUR-EURIBOR-3M`, `EUR-EURIBOR-6M`), so the two never collide.

### 6M EURIBOR from 3M EURIBOR and the 3s6s basis

The 3s6s basis ships in `curves/basis.toml`, on `EUR-EURIBOR-3M-6M-BASIS`:
3M EURIBOR plus the quoted spread, quarterly, against 6M EURIBOR flat,
semi-annually, the way the market and Bloomberg quote it ("EUR BS (3M VS
6M)"). It has the 17 tenors of the swap strips and is in basis points.

| Template | Securities | Pillars |
| --- | --- | --- |
| `EUR-EURIBOR-3M-6M-BASIS` | `EUBSV{n} Curncy` | 1Y to 10Y, 12Y, 15Y, 20Y, 25Y, 30Y, 40Y, 50Y |

The shipped recipe does not read it. To build 6M EURIBOR from the 3M curve
and the basis instead of from the 6M swaps, restate the EUR recipe with the
basis as the 6M projection's source:

```toml
# over the shipped mapping: 6M EURIBOR off 3M EURIBOR and the 3s6s basis
[[recipe]]
key = "EUR"
currency = "EUR"
discount = [
    ["deposit", "EUR-ESTR-DEPO"],
    ["policy", "EUR-ESTR-MeetingOIS"],
    ["futures", "EUR-ESTR-3M-FUT"],
    ["swaps", "EUR-ESTR-OIS"],
]
projection = { ESTR = "telescoping", EURIBOR = "EUR-EURIBOR-3M-IRS", "EUR-EURIBOR-6M" = "EUR-EURIBOR-3M-6M-BASIS" }
```

- **The 6M curve is solved after the 3M one, over it.** A book that holds
  only 6M EURIBOR asks for the 3M swaps and the basis, and not the `EUSA`
  swaps.
- **The basis projection is named by its index code,** `EUR-EURIBOR-6M`.
  A label both legs share, such as `EURIBOR`, is refused by helixio, as is
  a basis whose other leg the recipe does not project.
- **The front rests on the first pillar,** as the swap-built curve does:
  both strips start at 1Y.

## ZAR: JIBAR over the ZARONIA discount

The South African swap market floats on 3M JIBAR, and a SAGB's swap spread is
quoted against a JIBAR swap. helixio's own ZAR recipe builds the ZARONIA
curve and projects nothing else, so the mapping states the ZAR recipe:

```toml
[[recipe]]
key = "ZAR"
currency = "ZAR"
discount = [["swaps", "ZAR-ZARONIA-OIS"]]
projection = { ZARONIA = "telescoping", JIBAR = "ZAR-JIBAR-3M-IRS" }
```

- **The discount is the one helixio's recipe builds:** ZARONIA swaps alone,
  ZARONIA telescoping. A ZARONIA book values as before and asks for the
  ZARONIA strip only.
- **JIBAR is projected off `ZAR-JIBAR-3M-IRS`,** Bloomberg's `SASW` ladder
  (curve YCSW0018), 1Y to 30Y: quarterly ACT/365 fixed against 3M JIBAR. A
  JIBAR swap asks for both strips, and one already started reads its past
  prints from `ZAR-JIBAR-3M` (`JIBA3M Index`).
- **The front rests on the first pillar,** 1Y: no JIBAR deposit or FRA is
  mapped.

## Strips no shipped recipe reads

Some strips ship for a recipe of your own: helixio's recipes do not name
them, so they build no curve until a recipe in your file does.

| Template | Bloomberg root | Pillars | Notes |
| --- | --- | --- | --- |
| `USD-EFFR-OIS` | `USSO` (YCSW0042) | 1W to 50Y | effective federal funds rate (`USD-EFFR`) |
| `CHF-SARON-3M-FUT` | `SSY` (ICE) | 8 contracts, generics `SSY2` to `SSY16` | starts after the quarter now accruing; Bloomberg's convexity for each contract, no model |
| `CAD-CORRA-3M-FUT` | `COR` (Montréal) | 8 contracts, generics `COR2` to `COR12` | as SARON |
| `USD-SOFR-1M-FUT` | `SER` (CME) | 12 months, generics `SER2` to `SER13` | starts after the month now accruing; Bloomberg's convexity for each month, no model |
| `USD-EFFR-1M-FUT` | `FF` (CBOT) | 12 months, generics `FF2` to `FF13` | as 1M SOFR |
| `EUR-EURIBOR-3M-FUT` | `ER` (ICE) | 12 contracts, generics `ER1` to `ER12` | a term rate fixed before its quarter starts, so the first generic is taken; Bloomberg's convexity for each contract, no model |
| `EUR-EURIBOR-3M-FRA` | `EUFR0` | 1x4 to 12x15, keyed by forward start (`3M` is the 3x6) | the 0x3 is the fixing and is left out |
| `EUR-EURIBOR-6M-FRA` | `EUFR0` | 1x7 to 12x18, keyed by forward start | the 0x6 is the fixing and is left out |
| `EUR-ESTR-EURIBOR-BASIS` | `EEOBVC` | 6M to 50Y, in basis points | the spread on the ESTR leg |
| `CAD-USD-CORRA-SOFR-BASIS` | `CDXOQQ` | 1Y to 30Y, in basis points | mark-to-market, the spread on the CAD leg; the 40Y is left out |
| `GBP-USD-SONIA-SOFR-BASIS` | `BPXOQQ` | 1Y to 50Y, in basis points | mark-to-market, the spread on the GBP leg; the shipped GBP-CSA-USD recipe reads FX swaps instead |
| `EUR-EURIBOR-3M-6M-BASIS` | `EUBSV` | 1Y to 50Y, in basis points | the 3s6s, the spread on the 3M leg; see [6M EURIBOR from 3M EURIBOR and the 3s6s basis](#6m-euribor-from-3m-euribor-and-the-3s6s-basis) |
| `AUD-BBSW-6M-IRS` | `ADSWAP` | 1Y to 30Y | semi-annual against 6M BBSW throughout, 1Y to 3Y included |
| `SEK-STIBOR-3M-IRS` | `SKSW` | 1Y to 40Y | 50Y: no price |
| `HKD-HIBOR-3M-IRS` | `HDSW` | 6M to 20Y | no 8Y or 9Y: no price; no HKD discount ships, so a recipe of your own can take these swaps as its discount too |
| `CNH-HIBOR-3M-IRS` | `CGSWH` (YCSW0368) | 1Y to 5Y, 7Y, 10Y | quarterly against 3M CNH HIBOR, fixing `CNH-HIBOR-3M` (`HICNH3M Index`); no CNH discount ships, so a recipe of your own supplies one |
| `INR-MIBOR-NDS` | `IRSWNI` (offshore) | 6M to 5Y, 7Y, 10Y | semi-annual against compounded MIBOR, settled in USD; projects `INR-MIBOR` over helixio's NDF-built INR curve |
| `CNY-REPO-NDS` | `CCSWNI` (offshore) | 6M to 5Y, 7Y, 10Y | quarterly against compounded FR007, settled in USD; fixing `CNY-FR007-1W` (`CNRR007 Index`) |
| `TWD-TAIBOR-NDS` | `TDSWNI` (YCSW0203, offshore) | 6M, 1Y to 5Y, 7Y, 10Y; no 9M prices | quarterly against 3M TAIBOR, settled in USD; fixing `TWD-TAIBOR-3M` (`TAIBOR3M Index`) |
| `CLP-ICP-NDS` | `CHSWP` | 6M to 5Y, 7Y, 10Y | semi-annual against compounded ICP, settled in USD, a single period to 18M; fixing `CLP-ICP` (`CLICP Index`) |
| `COP-IBR-NDS` | `CLSWIB` | 6M to 5Y, 7Y, 10Y | quarterly against compounded overnight IBR, settled in USD, a single period to 18M; fixing `COP-IBR` (`COOVIBR Index`) |
| `MYR-KLIBOR-NDS` | `MRSWNI` (offshore) | 6M to 5Y, 7Y, 10Y | quarterly against 3M KLIBOR, settled in USD; fixing `MYR-KLIBOR-3M` (`KLIB3M Index`) |
| `THB-THOR-NDS` | `TBSWH` (YCSW0552, offshore THOR OIS) | 6M to 5Y, 7Y, 10Y | semi-annual against compounded THOR, settled in USD on THB01; helixio has no THB NDF curve, so name the THB discount in your recipe |
| `TRY-USD-CCS` | `TRYSAQ` (YCSW0533) | 1Y to 5Y, 7Y, 10Y | fixed lira against USD SOFR, in percent (`scale = 0.01`); helixio's own TRY recipe reads it, but the shipped `TRY-CSA-USD` recipe builds from forwards: restate it with `discount = [["fixed_float_xccy", "TRY-USD-CCS"]]` to use the swaps |
| `CNY-SHIBOR-3M-IRS` | `CCSHO` (YCSW0200) | 6M to 5Y, 7Y, 10Y | onshore, quarterly against 3M SHIBOR; fixing `CNY-SHIBOR-3M` (`SHIF3M Index`) |
| `SAR-SAIBOR-3M-IRS` | `SRSW` | 1Y to 5Y, 7Y, 10Y | annual against 3M SAIBOR; fixing `SAR-SAIBOR-3M` (`SAIB3M Index`); helixio ships no SAR curve |

No strip ships for helixio's `USD-SOFR-TERM-3M-IRS`, `BRL-CDI-NDS`,
`IDR-JIBOR-NDS` or `PHP-BVAL-NDS`. Bloomberg's 3M term SOFR curve (YCSW0559)
lists no swap tickers, and its only offshore BRL curve is cross-currency. The
IDR and PHP offshore ladders return no data: 3M JIBOR last printed on
2025-12-31, and no PHIREF or BVAL 3M series prints. The BRL CDI fixing ships
all the same.

## FX-swap strips

An FX-swap strip must say how its securities quote, because helixio wants the
**far outright** and Bloomberg may give either form.

### What ships

| Pair | Template | Pillars | Divisor | Spot |
| --- | --- | --- | --- | --- |
| EUR/USD | `EUR-USD-FXSWAP` | 1W to 1Y | 10000 | `EURUSD BGN Curncy` |
| GBP/USD | `GBP-USD-FXSWAP` | 1W to 5Y | 10000 | `GBPUSD BGN Curncy` |
| USD/JPY | `JPY-USD-FXSWAP` | 1W to 5Y | 100 | `USDJPY BGN Curncy` |
| USD/ZAR | `ZAR-USD-FXSWAP` | 1W to 5Y | 10000 | `USDZAR BGN Curncy` |
| USD/TRY | `TRY-USD-FXSWAP` | 1W to 3Y | 10000 | `USDTRY BGN Curncy` |

Every shipped strip is points, asked for with
`FWD_CURVE_QUOTE_FORMAT = "POINTS"` (see [Overrides](#overrides)), so it reads
the same on every Terminal. The spot is the BGN one because Bloomberg quotes
the points against it. The divisor is ten to the power of the `FWD_SCALE` Bloomberg
reports for the pair.

The recipes for GBP, JPY, ZAR and TRY under USD collateral are built from these
strips alone. The EUR one adds the ESTR/SOFR basis beyond a year. The lira
strip stops at three years: Bloomberg quotes it to five, but from four years
the outright is more than three times spot, which helixio refuses as not an
outright. helixio's own TRY-under-USD recipe uses fixed-float cross-currency
swaps; a market fed by this source builds the lira from forwards instead.

**Spot settlement.** Bloomberg's spot and points are for the pair's spot date,
two business days after trade, one for USD/TRY. helixio holds the spot as the
rate for that spot date and dates each pillar from it, so the two agree. A
pillar still treats the near leg as today's exchange at that spot, which is
one or two days of carry off.

### The forms

```toml
[strip."EUR-USD-FXSWAP"]
quote = "outright"            # the securities return the outright itself
pair = "EUR/USD"              # optional here; lets verification compare it with the spot
scale = 1.0

[strip."EUR-USD-FXSWAP".pillars]
1M = "EUR1M Curncy"
```

```toml
[strip."EUR-USD-FXSWAP"]
quote = "points"              # the securities return forward points
divisor = 10000.0             # required: outright = spot + points / divisor
pair = "EUR/USD"              # required: the spot the points are added to
scale = 1.0

[strip."EUR-USD-FXSWAP".pillars]
1M = "EUR1M Curncy"
```

With points of 42.0, a divisor of 10000 and a spot of 1.1000, helixio receives
1.1042. The source fetches the spot with the strip if the market did not ask
for it, and does not add it to the answer.

To go back to the composite spots and the Terminal's own forward-quote form,
as 0.2.0 shipped them, state it in your overlay:

```toml
[fx]
"EUR/USD" = "EURUSD Curncy"
"GBP/USD" = "GBPUSD Curncy"
"USD/JPY" = "USDJPY Curncy"

[strip."EUR-USD-FXSWAP"]
quote = "outright"
overrides = {}
```

### A pair quoted with USD first

helixio takes an FX-swap outright in units of the collateral currency per one
unit of the foreign currency: USD per EUR on `EUR-USD-FXSWAP`, USD per TRY on
`TRY-USD-FXSWAP`. The market quotes USD/TRY the other way round, in TRY per
USD. State the pair as the market quotes it and the source turns the outright
round; there is nothing to set:

```toml
[strip."TRY-USD-FXSWAP"]
quote = "points"
divisor = 10000.0
pair = "USD/TRY"              # the base is the template's collateral currency
scale = 1.0

[strip."TRY-USD-FXSWAP".pillars]
3M = "TRY3M BGN Curncy"
```

With points of 30000.0 and a USD/TRY spot of 40.0, the outright the market
quotes is 40.0 + 30000.0 / 10000 = 43.0 TRY per USD, and helixio
receives 1 / 43.0. An outright row on such a pair is delivered as one over
Bloomberg's value in the same way.

A strip's pair must be the template's two currencies. An outright strip may
leave its pair out only where the market quotes the pair foreign currency
first, as it does EUR/USD; on a USD-first pair it must state it.

**Which form a ticker returns is a Terminal setting unless you ask.** The same
`EUR1M Curncy` returns points on one Terminal and an outright on another,
following the user's forward-quote default. An override fixes it: every
shipped strip states `FWD_CURVE_QUOTE_FORMAT = "POINTS"`, and a strip of your
own should state the form it says it is. A setting stated for a template in
your overlay reaches every shipped pillar of the strip, so one table switches
a shipped strip to outrights:

```toml
[strip."EUR-USD-FXSWAP"]
quote = "outright"
overrides = { FWD_CURVE_QUOTE_FORMAT = "OUTRIGHT" }
```

The shipped strips take their quote form from `[defaults."FX swap"]`, so to
read **every** shipped forward strip as the Terminal's own default returns it,
restate that one table in your overlay:

```toml
[defaults."FX swap"]
quote = "outright"
overrides = {}
```

## NDF strips

A non-deliverable forward values on its currency's discount curve under USD
collateral, and helixio builds that curve from NDF outrights. The strip is on
helixio's `<CCY>-USD-NDF` template:

```toml
[strip."TWD-USD-NDF"]
pair = "USD/TWD"              # optional; lets verification compare it with the spot
scale = 1.0

[strip."TWD-USD-NDF".pillars]
1M = "NTN+1M Curncy"
3M = "NTN+3M Curncy"
```

An NDF strip is outrights and nothing else. It takes no `quote` and no
`divisor`, and a file that states one is refused. Map Bloomberg's outright
ticker, the one with the plus sign (`NTN+1M Curncy`). The ticker without it
(`NTN1M Curncy`) returns points or an outright according to the Terminal's
forward-quote setting, so a row on it would mean different things on different
Terminals.

The strips for KRW, INR, TWD, BRL, CNY, IDR, EGP, COP, MYR and PHP cover
1W, 1M, 2M, 3M, 6M, 9M, 1Y and 2Y, except that BRL omits 1W. PEN omits 2Y.

**CLP** uses `CHN+` outright quotes at 1M, 2M and 1Y. If the 2M price is
missing, the curve interpolates between 1M and 1Y. Tickers without the plus
sign follow the Terminal's forward quote setting. Check that setting before
using them in an overlay.

**COP** uses outright forwards. The two-year rate differential can move
the outright away from spot. Do not interpret that difference as a change
in quote convention.

helixio also asks for the pair's spot, so `fx/spot.toml` has USD against each
of the eighteen. This is the onshore spot (`USDTWD Curncy`). If you mark the
curve against another spot series, map it in your overlay.

**ARS, KZT, VND, NGN, UAH and KES are thin.** Their strips run 1M, 2M, 3M,
6M, 9M and 1Y, with no 1W or 2Y.

helixio ships the recipe that builds the curve for ten of these currencies, so
the mapping states none for them. It has none for EGP, PEN, ARS, KZT, VND,
NGN, UAH or KES, so `curves/recipes.toml` states them, each in the same form
(EGP and PEN shown):

```toml
[[recipe]]
key = "EGP-CSA-USD"
currency = "EGP"
discount = [["ndf", "EGP-USD-NDF"]]

[[recipe]]
key = "PEN-CSA-USD"
currency = "PEN"
discount = [["ndf", "PEN-USD-NDF"]]
```

A forward past its fixing date also reads its fixing; see the next section.
For KRW, INR, TWD, BRL, CNY, IDR and EGP, see `fixings/fx.toml`.
For CLP, COP, MYR, PHP and PEN, see `fixings/fx-listed.toml`.
Confirm the source and quote direction against your trade terms.

## FX vol strips

An FX option prices on its pair's vol surface, and helixio asks for one by
its pair (`EUR/USD`). The surface is built from the numbers the interbank
market quotes per tenor: the ATM vol, and a risk reversal and a butterfly at
each quoted delta. What those numbers mean (which delta, which ATM, which
butterfly, how a tenor becomes an expiry and a delivery date, how option time
is counted) is stated by helixio's FX vol template for the pair,
`EUR-USD-FXVOL`. The strip states only where each number is.

A pillar is located `<tenor>:<quote>`, the quote one the template takes
(`ATM`, `25RR`, `25BF`, `10RR`, `10BF`). The strip is usually written as one
pattern over its tenors:

```toml
[strip."EUR-USD-FXVOL"]
scale = 0.01                                  # Bloomberg quotes vol points
security = "EURUSD{quote}{tenor} BGN Curncy"  # asked as "EURUSD25R3M BGN Curncy"
tenors = ["1M", "3M", "6M", "1Y"]
```

The pattern is expanded into one pillar per tenor and per quote the template
takes. `{tenor}` becomes the tenor as listed and `{quote}` Bloomberg's code
for the quote:

| Quote | Code | 3M ticker |
| --- | --- | --- |
| `ATM` | `V` | `EURUSDV3M BGN Curncy` |
| `25RR` | `25R` | `EURUSD25R3M BGN Curncy` |
| `25BF` | `25B` | `EURUSD25B3M BGN Curncy` |
| `10RR` | `10R` | `EURUSD10R3M BGN Curncy` |
| `10BF` | `10B` | `EURUSD10B3M BGN Curncy` |

The pillars are ordinary pillars once expanded: an overlay replaces one by its
locator, and `explain` shows it. Pillars may also be written one by one,
without a pattern:

```toml
[strip."EUR-USD-FXVOL"]
scale = 0.01

[strip."EUR-USD-FXVOL".pillars]
"3M:ATM" = "EURUSDV3M BGN Curncy"
"3M:25RR" = "EURUSD25R3M BGN Curncy"
"3M:25BF" = "EURUSD25B3M BGN Curncy"
```

A strip states a pattern or pillars, never both. A tenor beyond the
template's reach is refused: `EUR-USD-FXVOL` stops at one year, because
beyond it EUR/USD quotes forward delta.

**What ships.** `fx/vols.toml` maps `EUR-USD-FXVOL` at 1W, 2W, 1M, 2M, 3M,
6M, 9M and 1Y, every quote, from Bloomberg's BGN tickers. The one-year pillar
is the `1Y` ticker (`EURUSDV1Y BGN Curncy`), not `12M` as for the forwards.
Historical surfaces depend on the quotes available for the requested date.

**The butterflies are unverified.** `EUR-USD-FXVOL` states smile
butterflies (the wings' average over ATM). Whether Bloomberg's BGN
butterflies are smile or broker (market-strangle) butterflies is not
confirmed. The two agree near the money and differ at the wings, so until it
is, the 25- and 10-delta wing vols may be misplaced by a few tenths of a vol
point.

**What the source answers.** Each quote Bloomberg holds for the date, scaled,
under its locator. A quote with no value is left out and logged. helixio then
builds the surface from the tenors that carry the ATM vol and the 25-delta
risk reversal and butterfly, with the 10-delta wings only where every such
tenor has both, and says in its fetch report what it left out.

## Credit curves

helixio asks for a credit curve by its identity and builds it from a ladder of
CDS quotes: one quote per tenor, with the recovery the quotes assume. A credit
entry states the securities of that ladder.

### `[credit."<identity>"]`: a single name

```toml
[credit."TURKEY/SeniorUnSec/CR14/USD"]   # the identity, in full
quote = "quoted"                         # what the securities quote: a quoted spread
scale = 0.0001                           # basis points to a decimal
coupon_field = "SW_SPREAD"               # the field the running coupon is read from
recovery_field = "CDS_RR"                # the field the recovery is read from

[credit."TURKEY/SeniorUnSec/CR14/USD".pillars]   # tenor = the Bloomberg security
1Y = "CTURK1U1 Curncy"
5Y = "CTURK1U5 Curncy"
10Y = "CTUR1U10 Curncy"
```

The key is the identity as helixio spells it: entity, seniority, documentation
clause and currency. **The key states the seniority and the clause because the
ticker does not.** `CTURK1U5 Curncy` says Turkey, USD and five years; that it
is senior debt with full restructuring under the 2014 definitions is something
you know about the contract, and you say so in the key. A swap on another tier
or clause asks for another identity, and gets no curve from this entry.

A tenor is whole months or years (`6M`, `5Y`). The source answers every tenor
Bloomberg has a value for, shortest first, and leaves out one that has none.

### `[credit_index."<family>"]`: an index family, any series

```toml
[credit_index."CDX.NA.IG"]                        # a family helixio registers
quote = "quoted"                                  # the securities quote a spread
scale = 0.0001
coupon_field = "SW_SPREAD"
recovery_field = "CDS_RECOVERY_RT"
version_field = "VERSION"                         # the field the series' version is read from
security = "CDX IG CDSI S{series} {tenor} Corp"   # asked as "CDX IG CDSI S45 5Y Corp"
tenors = ["3Y", "5Y", "7Y", "10Y"]
```

One entry answers every series of the family: helixio asks for
`CDX.NA.IG.45v1`, and `{series}` becomes `45` and `{tenor}` each tenor in turn.
The families helixio registers are `CDX.NA.IG`, `CDX.NA.HY`, `ITRAXX.EUROPE`
and `ITRAXX.XOVER`.

**An index is answered only at Bloomberg's current version.** After a credit
event a series trades as version 2, and Bloomberg's security names the series
and not the version. An entry with a `version_field` reads the version
Bloomberg reports and answers an identity only where it names that version:
with series 46 on version 3, `CDX.NA.HY.46v3` is answered and `CDX.NA.HY.46v1`
is a gap, named by its identity. The version read is today's, for a past date
too, so a date before a credit event is answered under the later version. An
entry with no `version_field` serves version 1 only.

The quotes of a series past version 1 are for the names that remain. The index
factor is the trade's to state (`index_factor=` on
`helixio.products.index_credit_default_swap`); it is not read from Bloomberg.

### Credit settings

| Setting | Default | Meaning |
| --- | --- | --- |
| `quote` | required | `"spread"`, `"quoted"`, `"upfront"` or `"price"`; see below |
| `scale` | required | `0.0001` for a spread in basis points, `0.01` for an upfront in percent or a price per 100 |
| `coupon` | see below | the running coupon the quotes are against, as a decimal (`0.01` for 100bp) |
| `coupon_field` | none | the field the running coupon is read from |
| `coupon_scale` | `0.0001` | what the coupon field's value is multiplied by: Bloomberg reports basis points |
| `recovery_field` | required | the field holding the recovery, as a fraction (`0.4`) |
| `version_field` | none | index entries only: the field holding the series' current version |
| `field` | `PX_LAST` | the field the quote is read from |
| `date_field` | `LAST_UPDATE_DT` | the field today's quote is stamped from |

**What a quote is.**

| `quote` | What the field holds | How it is solved |
| --- | --- | --- |
| `"spread"` | a par spread | the swap struck at it is worth nothing |
| `"quoted"` | a quoted, or conventional, spread: the flat spread the market quotes the standard contract at | converted to that contract's upfront at the running coupon, on the one flat hazard that prices a swap struck at the quote to nothing |
| `"upfront"` | an upfront, positive where the protection buyer pays | the standard contract at the running coupon carries it |
| `"price"` | a price, where par is the contract with no upfront | answered as the upfront it implies, par less the price: `105.55` at a scale of `0.01` is an upfront of `-0.0555` |

A quoted spread is what Bloomberg shows for a CDS. It is not a par spread: on a
sloped curve the two differ by a basis point or more, so state `"spread"` only
for quotes you know to be par spreads.

**The running coupon.** A standard contract trades at a fixed coupon, 100 or
500 basis points, and a quoted spread, an upfront and a price each mean
something only against it. Every `quote` but `"spread"` must state a `coupon`,
a `coupon_field`, or both:

- `coupon_field` alone: the coupon is Bloomberg's. Where Bloomberg returns
  none, 100 basis points is used.
- `coupon` and `coupon_field`: the coupon is Bloomberg's. Where Bloomberg
  returns none, the stated `coupon` is used. State it for a 500-coupon curve.
- `coupon` alone: the stated coupon is used and nothing is read.

A fallback is logged as a warning naming the curve. The coupon is the one the
quotes are in, not a trade's: a swap states its own coupon and values off the
same curve at 100 or 500.

The recovery, the coupon and the version are read from the shortest tenor's
security, in the request that already carries its quote. A curve with no
recovery, or with one that is not a fraction below 1, is left out whole.
Bloomberg keeps no history of any of the three, so for a past date each is the
one it reports today.

### What the shipped entries read, and why

**Every entry reads `PX_LAST`**, Bloomberg's mid, with its coupon from
`SW_SPREAD`. `PX_LAST` has a history, so **a credit curve answers a past
date**.

**The single names, CDX Investment Grade, iTraxx Europe and iTraxx Crossover
read quoted spreads**, in basis points. The two investment-grade indices trade
at 100 basis points and Crossover at 500; a name trades at the one Bloomberg
reports for it.

**CDX High Yield reads a price.** It is quoted as a price per 100 and trades
at 500 basis points.

**`UPFRONT_LAST` and `CDS_FLAT_SPREAD` are not read.** They have no history,
and for a single name and a 500-coupon index they are the ask side, not the
mid. The verification script uses them as a check, because they are a pair
Bloomberg reports together on the same side.

**Crossover trades mostly at five years.** Bloomberg may not have updated its
other tenors today, and each tenor carries its own observed date.

### The shipped single names

Some 470 names ship, in three files:

| File | Names | Contract |
| --- | --- | --- |
| `credit/sovereigns.toml` | 50 emerging-market sovereigns: the constituents of CDX Emerging Markets, and 20 more that Bloomberg quotes a curve for | senior, `CR14`, USD |
| `credit/investment_grade.toml` | the constituents of CDX North America Investment Grade and of iTraxx Europe | senior, `XR14`, USD; senior, `MM14`, EUR |
| `credit/high_yield.toml` | the constituents of CDX North America High Yield and of iTraxx Crossover | senior, `XR14`, USD; senior, `MM14`, EUR |

**Standard tenors** are 6M, 1Y, 2Y, 3Y, 4Y, 5Y, 7Y and 10Y. The generator
skips zero quotes and quotes more than three days older than the five-year quote.

**The entity of a key is Bloomberg's bond ticker for it** (`CDS_CORP_TKR`):
`BRAZIL`, `MEX`, `IBM`, `VW`, and `REPSOU` for South Africa. The comment above
each entry is the entity's full name, so search the file for "South Africa" to
find its key. The seniority, the clause and the currency of a key are those
Bloomberg reports for the five-year security, not assumed from the index: 14
banks of iTraxx Europe trade on their loss-absorbing tier
(`DB/SeniorLossAbsorbingCapacity/MM14/EUR`), three high-yield names on their
subordinated tier, and two iTraxx Europe names on another clause than `MM14`.

```python
from helixio_connect import Mapping

names = [e for e in Mapping.load().credit_entries() if e.kind == "credit"]
print(len(names) > 400, [e.key for e in names if e.key.startswith("BRAZIL/")])
# True ['BRAZIL/SeniorUnSec/CR14/USD']
```

**A name's recovery is read from `CDS_RR`**, the recovery Bloomberg converts
the name's spread to an upfront with. Index families use `CDS_RECOVERY_RT`.

Set a fallback coupon explicitly when needed. If a spread does not solve to
a curve, the fetch raises `CalibrationError` naming the curve and pillar.

**Index membership changes with each series.** The files hold the
constituents of the series on the run on 2026-11-21. `scripts/find_cds.py`
writes them again from a Terminal, and finds the ladder of a name of your own
from its five-year security:

```text
python scripts/find_cds.py --ticker "CBRZ1U5 Curncy"    # prints a [credit."..."] table for an overlay
python scripts/find_cds.py --index CDX.NA.IG            # the constituents of an index
python scripts/find_cds.py --shipped                    # rewrite the three shipped files
```

It starts from the five-year security, reads Bloomberg's description of it
(`BRAZIL CDS USD SR 5Y D14`), asks the same description at each standard tenor,
and writes a name only where the five-year description names the security it
started from.

To see the credit entries in force, with the file each came from:

```python
from helixio_connect import Mapping

mapping = Mapping.load()
for entry in mapping.credit_entries():
    print(entry.kind, entry.key, entry.quote, entry.field, entry.source)
print(mapping.credit("CDX.NA.IG.45v1").pillars[1])  # ('5Y', 'CDX IG CDSI S45 5Y Corp')
```

## The shipped fixings

Every shipped fixing is in `fixings/`, in three files.

**`fixings/rates.toml`** holds the rate indices helixio registers that are shipped. Four are
the indices the shipped curves are built on: `USD-SOFR`, `EUR-ESTR`,
`EUR-EURIBOR-3M` and `GBP-SONIA`. Six more are the overnight indices the
swaps-only curves telescope on: `JPY-TONA`, `CHF-SARON`, `CAD-CORRA`,
`AUD-AONIA`, `SEK-SWESTR` and `NOK-NOWA`. The others no shipped curve reads:
`USD-EFFR`, `USD-SOFR-TERM-3M`, `EUR-EURIBOR-1M`, `EUR-EURIBOR-6M`,
`JPY-TIBOR-6M`, `AUD-BBSW-6M` and `SEK-STIBOR-3M`.
After the G10 indices come the seven overnight indices the emerging-market
curves telescope on, each the official print: `DKK-DESTR` (`DESTR Index`),
`ZAR-ZARONIA` (`ZARONIA Index`), `ILS-SHIR` (`SHIRON Index`), `SGD-SORA`
(`SIBCSORA Index`, the rate MAS publishes, not the compounded `SORAINDX`),
`THB-THOR` (`TTHORON Index`), `INR-MIBOR` (`IN00O/N Index`, FBIL's overnight
MIBOR, not the `MBORON` or `CCILMBOR` series) and `TRY-TLREF`
(`BISTTREF Index`, not the participation rate `BISTREFK`).

**`fixings/fx.toml`** maps the following FX fixing sources.

- The G10 pairs against USD, with `FX-USDDKK` and `FX-EURCZK`, read the
  WM/Refinitiv London 4pm closing rate (`EURUSD WMCO Curncy`). That is the
  rate helixio's resetting cross-currency swaps fix on.
- Seven non-deliverable forward fixings read the source their EMTA template
  names: KRW (KFTC18), INR (the FBIL reference rate), TWD (TAIFX1), BRL (the
  PTAX offered rate), CNY (the PBoC central parity), IDR (JISDOR) and EGP (the
  central bank's 12:00 weighted average).

**`fixings/fx-listed.toml`** maps 44 additional NDF pairs. Check the source
against your trade confirmation. For example, the GHS and KES series use
central bank rates, while their EMTA templates specify WM/Refinitiv rates.

Use the `source` field to identify the file that supplied a fixing.

```python
from helixio_connect import Mapping

mapping = Mapping.load()
print(mapping.fixing("FX-USDKRW").source)  # fixings/fx.toml
print(mapping.fixing("FX-USDGHS").source)  # fixings/fx-listed.toml
```

**One pair has one shipped print.** helixio names an FX fixing by its pair and
nothing else, so a EUR/USD reset and the EUR leg of a non-deliverable trade
settled in euros both read `FX-EURUSD` and both get the London close. If your
contract fixes on another source, state it in your overlay; your entry
replaces the shipped one for that pair:

```toml
[fixing]
"FX-EURUSD" = { security = "EURUSD BFIX Curncy", scale = 1 }
```

That ticker is an illustration and has not been verified.

A series Bloomberg carries only the other way round is not shipped, because
the mapping does not invert a quote. helixio's CAD/USD reset asks for
`FX-CADUSD`; only `FX-USDCAD` is shipped.

## Profiles: SWPM's curve 490

The shipped USD curve is helixio's desk curve: the deposit, the FOMC meetings,
futures and swaps. Bloomberg's SWPM prices USD SOFR swaps on curve 490
(`USD SOFR (ICVS)`), which is par OIS swaps alone, from one week to fifty
years. The package carries that curve as an opt-in overlay, `CURVE_490`: a USD
recipe of swaps alone and a `USD-SOFR-OIS` strip of curve 490's 32 members,
stated with `replace = true` and naming their BGN securities as the curve does.
Every other key is the shipped mapping's. It ships inside the package and is
never loaded unless you name it.

```python
from helixio_connect import CURVE_490, BloombergSource

source = BloombergSource(mapping=CURVE_490)  # USD as SWPM builds it
source = BloombergSource(mapping=[CURVE_490, "desk.toml"])  # your overlay on top
```

A 1Y SOFR OIS on this curve prices at curve 490's 12M quote, the par coupon
SWPM shows.



## Securities: equities, futures and bonds

`securities.toml` holds the rows and tables for equity spots, listed-future
prices and bonds. The same layering applies: an entry in your file replaces
the shipped entry of the same name and adds a new one.

### Equities: a rule, with `[[equity]]` rows to override it

helixio names an equity by a free-form name. With no row, the source appends
the equity yellow key to the name, so a book that names an equity by its
Bloomberg ticker needs nothing: `AAPL US` is asked as `AAPL US Equity`.

A name that is not a ticker takes a row:

```toml
[[equity]]
name = "ACME"                 # the name the book uses
security = "ACME LN Equity"   # what to ask Bloomberg
scale = 0.01                  # optional: this one is quoted in pence
```

If Bloomberg does not know the security, the spot is left out and helixio
reports a gap. It never comes back as another security's price.

### `[equity_reference]`: the columns of the equity reference table

`helixio_connect.equity_reference(names)` returns a table with one row per equity:
its `name`, then one column per entry of this table, each read from the
Bloomberg field it names. A name resolves to its security by the rule and rows
above.

```toml
[equity_reference]
security = "PARSEKYABLE_DES"   # column = the Bloomberg field it is read from
currency = "CRNCY"
isin = "ID_ISIN"               # an entry in your overlay adds a column
```

The shipped columns are `security`, `currency`, `exchange`, `country` and
`sector`. A name Bloomberg does not know is left out of the table and named in
a logged warning.

### Listed futures: `[[future]]` family rows

Futures have no universal ticker rule, so each contract family is a row. The
family is helixio's contract code without its year and month.

```toml
[[future]]
family = "CBOT-ZN"                    # CBOT-ZN-2027-03 belongs to this family
security = "TY{month}{year} Comdty"   # asked as "TYH7 Comdty"
```

`{month}` becomes the month letter (`H` for March), `{year}` the last digit of
the year, and `{year2}` its last two digits. A contract whose family has no row
sends no request and is reported as a gap.

### Bonds: found by identifier, translated through tables

A bond needs no row. The source finds it by trying the identifier three ways,
each one batched request over the identifiers still unresolved:

1. as an ISIN,
2. as a FIGI,
3. as a ticker, with the yellow key the identifier already ends in, or else
   each key of `bond_yellow_keys` in turn.

The first hit wins. Nothing is guessed from the identifier's shape. The bond is
then held under its ISIN (its FIGI where it has none), with its other
identifiers as aliases. Prefer an ISIN or a FIGI: a ticker can name a different
bond than you meant, and the ISIN in the market's contents is how you would
notice.

The bond's terms are read field by field. `[bond_fields]` records which
Bloomberg field each comes from, and three tables translate Bloomberg's
vocabulary to helixio's:

```toml
[day_count]
"ACT/ACT" = "ACT/ACT.ICMA"    # Bloomberg's description = helixio's day count

[frequency]
2 = "6M"                      # Bloomberg's coupons per year = helixio's frequency

[calc_type]
26 = 26                       # Bloomberg's calculation type = helixio's
```

**A bond with a description that has no table entry is refused, with the
reason logged. It is never approximated.** helixio then reports that
identifier as unanswered. Add an overlay to support another convention.
Extend them the same way: add the entry to your overlay, then run the
verification script with that bond's ISIN (`--bond`).

Also refused, each with its reason: floating-rate and perpetual bonds, an
inflation-linked bond whose reference index or calculation type has no
linker translation (below), a callable bond whose calls cannot be stated (below), a bond
that does not redeem at par, and a bond with a coupon but no coupon frequency.
A bond with a long first coupon is booked with that date stated, paid or not. A
bond whose first coupon is off its regular schedule takes its coupon dates from
Bloomberg (below).

### Emerging-market conventions: bills, stepped coupons, listed dates

Four more tables, and two more ways a bond's dates are found, cover the
sovereigns that the three tables above cannot state.

```toml
[calc_type_day_count]
368 = { "ACT/365" = "ACT/ACT.ICMA" }        # read before [day_count], for that type only
51 = { "NL/365" = "ACT/ACT.ICMA" }
5 = { "ACT/360" = "ACT/360" }
1280 = { "ISDA ACT/ACT" = "ACT/365.FIXED" }

[coupon_step_days]
1014 = { 1 = 364, 2 = 182, 4 = 91 }          # coupons per year = days between coupons

[discount_quoted_calc_type]
1280 = 365                                   # quoted as a discount rate on this year
5 = 360
```

- **A day count that means something else on one calculation type.** A SAGB
  (368) states "ACT/365", which is its accrued basis: it pays a fixed half of
  its coupon each period and accrues `c · days/365`. `[calc_type_day_count]`
  books its coupons on ICMA, and helixio's 368 counts its accrued on ACT/365.
  The table is read before `[day_count]`, and only for the type it names. A
  JGB (51) is the same shape: "NL/365" is its accrued basis, its coupons are a
  fixed half, and helixio's 51 counts its accrued on NL/365 and quotes the
  Japanese simple yield, Bloomberg's `YLD_CNV_MID` for a JGB.
- **A day count marked NONEOM** ("ISMA-30/360 NONEOM") books with the
  end-of-month rule off, whatever the maturity: SOAF 4.85 09/30/29 pays on 30
  March, not 31 March.
- **Bills.** A zero-coupon bill, which Bloomberg gives no coupon frequency, is
  booked as a zero-coupon specification of its calculation type. 990 (EGYTB)
  and 1280 (NGOMOB) quote a simple yield on ACT/365, which helixio reads from
  the calculation type. A bond with a coupon and no frequency is still refused.
- **US Treasury bills (5)** are quoted as a discount rate on ACT/360, and
  their yield is the Treasury's bond-equivalent yield, which helixio's 5 reads:
  simple interest up to half a year to maturity, the Treasury's quadratic
  beyond. Treasuries of calculation type 102 (post-auction street convention)
  book as type 1 does.
- **Discount-rate quotes.** A bill of a type listed under
  `[discount_quoted_calc_type]` is quoted as a discount rate `d` in percent.
  The source answers the clean price `100 · (1 − d/100 · days/basis)`, with
  `days` from the quote's settlement to maturity, today and on a past date.
  Settlement is `DAYS_TO_SETTLE` business days after the quote's date, on the
  calendar of the bond's currency, as helixio settles the booked bond.
- **Coupons stepped in days.** Turkish government bonds (1014) pay every 182
  days, counted from maturity, not on calendar months. A bond of a type listed
  under `[coupon_step_days]` states the step and its first coupon, and helixio
  lays the dates. One whose first coupon is off the chain takes Bloomberg's
  dates instead.
- **Coupon dates from Bloomberg.** A stepped bond off its chain, or a bond
  whose first coupon is off the schedule generated back from maturity (R2048
  pays on 28 February even in a leap year), is booked on the dates Bloomberg's
  cash-flow field (`bond_cash_flow_field`, `DES_CASH_FLOW`) lists. That field
  lists only the dates still to come, so they are extended back to the accrual
  start by the bond's own roll, on the month's last day where the first listed
  date is one. The extension must land on `PREV_CPN_DT`, or the bond is refused.
  The dates before that are generated, not Bloomberg's: R2048 is booked paying
  on 29 February 2024. It is one bulk request per such bond. Every other bond is
  never asked for it.

TURKGB floaters (1018) stay refused as floating-rate; TIPS (621) and
TURKGB CPI linkers (1350) are booked as inflation-linked bonds (below).

### Government benchmarks: `[benchmarks.<ISSUER>]`

A benchmark name, `<ISSUER>-GOVT-<TENOR>` such as `ZAR-GOVT-10Y`, is the bond
the issuer's sovereign curve holds at that tenor on the market's date.
`MarketContext(day).bond("ZAR-GOVT-10Y")` books it under its ISIN, with the
name kept as an alias, and prices it like any other bond of its kind.

The members are read from the curve with one bulk request per issuer and
date: the members field under the date override. Today and past dates are
read the same way, so the requested date determines the benchmark bond.

```toml
[benchmarks.ZAR]
curve = "YCGT0090 Index"          # the ZAR South African Sovereign Curve
field = "CURVE_TENOR_RATES"       # the members field (the default)
date_override = "CURVE_DATE"      # the date it is read on (the default)
tenor_column = "Tenor"            # the members' tenor column (the default)
ticker_column = "Tenor Ticker"    # the members' security column (the default)
calendar = "ZAJO"                 # a date that is no business day reads the one before
generic = "GTZAR{tenor} Govt"     # what verification checks each member against
```

- **The tenors are the curve's tenors that day**, not a fixed list. A tenor
  with no member is refused, never answered with the nearest: the warning
  names the benchmark and the day and lists the tenors held.
  `BloombergSource.benchmark_members("ZAR", day)` returns them, to offer
  instead.
- **The member is the curve's choice.** Membership can change on each date.
- **A weekend reads the Friday.** A weekend `CURVE_DATE` answers, but with
  that weekend's bills, so the date is first rolled back on `calendar`.
- **A member the mapping cannot book is left out, by name.** The ZAR 1Y member
  is a SATB bill; any member whose terms the bond tables cannot state is
  refused as any bond is, its warning naming the benchmark and the security.
- **The generics are a check, not the source.** `GTZAR10Y Govt` answers
  `ID_ISIN` as the current bond itself, but has no history, so it cannot
  answer a past date. `scripts/verify_mapping.py` checks each member against
  its generic today.

### Callable bonds: the call schedule

A bond Bloomberg flags `CALLABLE` is answered with its calls when:

- it has a fixed coupon (`CPN_TYP` is `FIXED`) and is not perpetual
  (`IS_PERPETUAL`),
- its `CALL_SCHEDULE` has at least one row, and every row has a date and a
  price.

The calls are stated in date order (`BondSpec.calls`) on the bullet to
maturity: the par call a few months before maturity that follows a make-whole
on most investment-grade corporates, an early par call, or a ladder of calls at
stepped prices. The bond's price, z-spread, DV01 and swap spreads are the
bullet's. Its yield, `MarketBond.yield_()`, is the yield to worst over the calls
and maturity, as Bloomberg quotes it; helixio releases before the quoted yield
read `yield_()` to maturity, and `yield_to_worst()` on any release. The
make-whole is not read, whatever `MAKE_WHOLE_CALL` says. A schedule that is
empty, or has a row with no date or no price, is refused naming that. A bank's
6NC5 or 11NC10, which floats after its call, is read to its switch instead
(below).

The schedule is one bulk request per callable bond, made only when the rest of
the bond can be stated. Bullets are never asked for it.

To refuse every callable bond, set `bond_answer_callables = false` under
`[rules]` in your overlay. The `bond_par_call_window_months` rule is retired:
a mapping stating it is refused as naming an unknown rule.

### Fixed-to-floating bonds: read to the switch

A bank's 6NC5 or 11NC10 pays a fixed coupon until a par call a year before
maturity, then floats. The street quotes it to that call. A bond whose
calculation type is listed under `[fixed_to_floating_calc_type]` is answered
with its switch (`BondSpec.switch`): the date its fixed coupon ends, the
floating index after it, and the margin over that index. helixio reads it to
the switch: the fixed bullet to the switch date, and its yield is the yield to
the switch. The specification keeps the real maturity.

```toml
[bond_fields]
switch_date = "COUPON_TYPE_RESET_DATE"  # the date the fixed coupon ends
floating_index = "RESET_IDX"     # the index it floats on, translated below
floating_margin = "FLT_SPREAD"   # the margin over that index, in basis points

[fixed_to_floating_calc_type]
1010 = 1                         # Bloomberg's fixed-to-floating type = helixio's for the fixed period

[floating_index]
"SOFRRATE" = "USD-SOFR"          # Bloomberg's index name = helixio's rate-index code
"TSFR3M" = "USD-SOFR-TERM-3M"    # ex-LIBOR US bank bonds
"EUR003M" = "EUR-EURIBOR-3M"     # European insurers' and banks' bonds
```

The call schedule is read only to refuse a call before the switch. Calls on or
after the switch are the issuer's option in the floating period, which reading
to the switch assumes is used, so none is stated. Also refused, each with its
reason: a switch date that is not one of the bond's regular coupon dates, a
missing switch date or margin, and a floating index with no translation.
Calculation type 1469 (FIX-TO-VARIABLE BD) is not listed, so its bonds stay
refused as untranslated: they are fixed-reset hybrids that reset to a 5-year
or longer swap rate (`EUSA5`, `USSW5`), not a rate index the switch floats on.
`US0003M` (ceased USD LIBOR) is not translated either: its fallback adds a
spread adjustment the bond's stated margin does not hold.

### European governments, CGBs and corporate structures

- **European governments.** Spain (1029), Italy (523), Austria (71),
  Portugal (335), Greece (356), Sweden (364), Denmark (439), the Czech
  Republic (113), Norway (183), Switzerland (129, "GERMAN:30/360" read as
  30E/360), Poland (760) and Hungary (662) are translated, alongside the
  German, French, Dutch, Belgian, Irish and Finnish bonds. Helixio quotes BTPs on an annual yield,
  rounds Polish and Hungarian accrued as published, and pays a Norwegian
  bond a fixed annual coupon accrued on ACT/365.
- **Chinese government bonds.** Onshore (852) are street convention; a
  one-year bond paying its coupon once at maturity (990, coupon frequency 0)
  books as one period, and one paying so over more than a year is refused.
  Offshore (1385) roll their coupon dates modified-following on Hong Kong's
  calendar, which helixio's 1385 states. Bloomberg reports such a bond's
  first coupon unrolled and its maturity rolled: a weekend first coupon
  matches its rolled date, and a weekday maturity a few days after a weekend
  coupon day is read back to that day.
- **Step-up coupons.** A bond whose coupon type is "STEP CPN", or whose
  calculation type is under `bond_step_calc_types` (1311, whose coupon type
  Bloomberg reports as FIXED), is booked with its steps from
  `bond_step_schedule_field` (`MULTI_CPN_SCHEDULE`): each row's rate applies
  to the periods ending on or before its date. One bulk request per step-up.
- **Sinking funds.** A sinkable bond is booked with its sinking payments from
  `bond_sink_schedule_field` (`SINK_SCHEDULE`), one bulk request each. A
  sovereign lists amounts per 100 of original face, a corporate in currency
  of the whole issue; amounts above 100 are read per 100 of `AMT_ISSUED`.
- **Odd last periods.** A bond of calculation type 373 states its last
  regular coupon, `PENULTIMATE_CPN_DT`, and its final period runs long to
  maturity.
- **Callable at any time.** A callable bond whose next call (`NXT_CALL_DT`)
  falls after every date in its call schedule can be called on any day after
  its last listed call, after notice. That next call, at `NXT_CALL_PX`, is
  stated as one more call, as Bloomberg works out its yield to worst: NEENST
  9 3/4 2028, above par, is worst to it. **A market dated in the past still
  reads today's next call**, which is later than the next call it had then.
- **Distressed bonds.** helixio solves yields up to 1000%, so a bond priced at
  a few percent of par reads its yield.

### Inflation-linked bonds

An inflation-linked bond is booked with its indexation: the index from
`[inflation_index]` by Bloomberg's `REFERENCE_INDEX`, the base from
`BASE_CPI`, and the lag, interpolation and par floor from `[linker_calc_type]`
by calculation type. Its coupon, face and dates are the real bond's, so its
price, accrued and yield are real, as Bloomberg quotes them; a bond handle
reads its index ratio, nominal dirty price and nominal accrued from the
market's prints of its index, which the source fetches from
`fixings/inflation.toml`. `REDEMP_VAL` is not checked against par for a
linker: Bloomberg states the indexed redemption.

**Still refused:** old-style UK index-linked gilts (44), whose reference is
RPI eight months before the next coupon, read flat, and whose yield is a
money yield on projected flows; a lag counted from settlement cannot state
them. The Polish, South African and Turkish floors are stated unfloored until
checked.

### `[rules]`

```toml
[rules]
equity_yellow_key = "Equity"         # appended to an equity name with no row
bond_yellow_keys = ["Govt", "Corp"]  # tried in turn for a bond ticker with no yellow key
bond_quote_field = "PX_LAST"         # a bond's clean price per 100 face
bond_pricing_source = "BGN"          # optional: price every bond from one source
bond_answer_callables = true         # false refuses every callable bond
bond_call_schedule_field = "CALL_SCHEDULE"  # the bulk field a callable bond's calls are read from
bond_cash_flow_field = "DES_CASH_FLOW"       # the bulk field coupon dates are read from where no rule gives them
bond_step_schedule_field = "MULTI_CPN_SCHEDULE"  # a step-up bond's coupon schedule
bond_step_calc_types = ["1311"]                 # calculation types read as step-ups
bond_sink_schedule_field = "SINK_SCHEDULE"      # a sinking-fund bond's schedule
deposit_carry_days = 3               # optional: carry a deposit's last print to a past date
```

With no `bond_pricing_source`, each bond is priced from Bloomberg's default
source for it, and its static and today's price arrive in one request.

**`deposit_carry_days`** lets a past-dated market build before its overnight
print is published. The deposit strips in `curves/deposits.toml` read SOFR,
SONIA and the euro short-term rate, and each is published the next business
morning: SOFR for a date arrives around 08:00 New York the day after. Until
then a market dated on that day has no deposit, and helixio refuses to build
the curve.

With the rule set, a deposit pillar with no print on a past date takes the
latest print in that many business days before it. The value keeps the date it
was printed on, never the market's date, and the source logs a warning naming
the security and both dates. The source's `last_report` lists it as
substituted. A print older than the window is still a gap. The
window counts Monday to Friday and knows no holidays, so 3 covers a Monday
after a long weekend. Only deposit pillars carry: a swap, a future, a fixing or
a spot with no print on the date stays a gap. The shipped mapping leaves the
rule unset, which carries nothing. Today's date is unaffected: it already reads
each deposit's last print, stamped with its own date.

## Overriding and extending

Write your own file and pass it to the source. Your entries are laid over the
shipped ones:

- an entry with the **same key** as a shipped entry replaces it,
- an entry with a **new key** is added,
- a setting stated for a **template** applies to every pillar of it, shipped
  ones included, that does not state that setting itself,
- a setting stated as a **default** applies to every strip of the family, or
  every entry of the kind, that does not state it nearer.

The key is the template and locator for a pillar, the series for a fixing, the
pair for a spot, the collateral key for a recipe, and the identity or the
family for a credit entry.

Each setting is decided on its own, by the nearest level that states it, as
[Levels and defaults](#levels-and-defaults) describes. So an overlay that
names only a pillar's security keeps the scale and field beneath it, and one
that states a single setting of a credit entry keeps the rest:

```toml
# over the shipped mapping
[credit_index."CDX.NA.IG"]
recovery_field = "CDS_RECOVERY_RT_OVERRIDE"
```

A credit entry's ladder (a name's `pillars`; a family's `security`, and its
`tenors`) is replaced whole where your file states it and kept where it does
not. A fixing, spot, equity or future row is replaced whole by yours.

A credit entry in an overlay merges with the shipped entry; it does not
replace it whole. An overlay that restates an entry and leaves out an optional
setting keeps the shipped value; say `unset` to drop it:

```toml
# over the shipped mapping
[credit_index."CDX.NA.IG"]
coupon = 0.01
unset = ["coupon_field"]          # use the stated coupon, read none from Bloomberg
```

This overlay corrects one ticker and adds a currency the starter set lacks:

```toml
# desk.toml

# Replace the shipped 5Y USD pillar with the desk's preferred security.
[strip."USD-SOFR-OIS".pillars]
5Y = "USOSFR5 BGN Curncy"

# Add CNY on its own collateral: a strip, and the recipe that builds the
# curve from it. helixio ships no such recipe, so the file states one.
[strip."CNY-SHIFON-OIS"]
scale = 0.01

[strip."CNY-SHIFON-OIS".pillars]
1Y = "CCSWO1 Curncy"
5Y = "CCSWO5 Curncy"

[[recipe]]
key = "CNY"
currency = "CNY"
discount = [["swaps", "CNY-SHIFON-OIS"]]
projection = { SHIFON = "telescoping" }
```

The tickers in this example are illustrations and have not been verified.
Check your own entries with the verification script before relying on them.

### Configuring swaps-only curves

The shipped USD, GBP and EUR curves are built from a deposit, the central
bank's meetings, futures and swaps. This overlay builds the USD curve
from par swaps alone.

```toml
# swaps-only.toml

[[recipe]]
key = "USD"
currency = "USD"
discount = [["swaps", "USD-SOFR-OIS"]]
projection = { SOFR = "telescoping" }

# The shipped strip starts at 4Y; add the short end.
[strip."USD-SOFR-OIS"]
scale = 0.01

[strip."USD-SOFR-OIS".pillars]
1Y = "USOSFR1 Curncy"
2Y = "USOSFR2 Curncy"
3Y = "USOSFR3 Curncy"
```

Use the same approach for GBP and EUR. EUR keeps 3M and 6M
EURIBOR projected off their IRS strips. A recipe in an overlay replaces the
shipped one whole, so a restated EUR recipe that leaves out the
`EUR-EURIBOR-6M` entry leaves a 6M EURIBOR trade's projection unresolved:

```toml
# swaps-only-gbp-eur.toml

[[recipe]]
key = "GBP"
currency = "GBP"
discount = [["swaps", "GBP-SONIA-OIS"]]
projection = { SONIA = "telescoping" }

[[recipe]]
key = "EUR"
currency = "EUR"
discount = [["swaps", "EUR-ESTR-OIS"]]
projection = { ESTR = "telescoping", EURIBOR = "EUR-EURIBOR-3M-IRS", "EUR-EURIBOR-6M" = "EUR-EURIBOR-6M-IRS" }

# The shipped strips start at 4Y; add the short end.
[strip."GBP-SONIA-OIS"]
scale = 0.01

[strip."GBP-SONIA-OIS".pillars]
1W = "BPSWS1Z Curncy"
1M = "BPSWSA Curncy"
3M = "BPSWSC Curncy"
6M = "BPSWSF Curncy"
1Y = "BPSWS1 Curncy"
2Y = "BPSWS2 Curncy"
3Y = "BPSWS3 Curncy"

[strip."EUR-ESTR-OIS"]
scale = 0.01

[strip."EUR-ESTR-OIS".pillars]
1W = "EESWE1Z Curncy"
1M = "EESWEA Curncy"
3M = "EESWEC Curncy"
6M = "EESWEF Curncy"
1Y = "EESWE1 Curncy"
2Y = "EESWE2 Curncy"
3Y = "EESWE3 Curncy"
```

```python
from helixio_connect import BloombergSource

source = BloombergSource(mapping="desk.toml")  # one overlay
source = BloombergSource(mapping=["desk.toml"])  # or several, later ones on top
```

Within one file a key may appear once. The same key in a shipped file and in
your file is layering. The shipped files themselves state each key, each
template setting and each default in one file only; a second is refused,
naming both files.

## What is refused when a file is loaded

Every file is checked against the installed helixio as it is loaded. A refused
entry raises `MappingError`, and the message names the file and the entry: a
pillar by its template and locator, a row by its number.

```text
desk.toml, strip USD-NOPE-OIS: USD-NOPE-OIS is not a template helixio registers
```

```text
desk.toml, strip row 3 (USD-NOPE-OIS:5Y): USD-NOPE-OIS is not a template helixio registers
```

| Refused | Why |
| --- | --- |
| a template helixio does not register | the pillar could never be asked for |
| a locator helixio cannot read | the pillar could not be placed |
| a scale that is not a positive number | a wrong scale prices wrong, silently |
| a pillar with no scale from any file, or a fixing with none | the same |
| two rows with one key in one file | one of them is a mistake |
| a key or a template setting in two shipped files | which file wins would depend on its name |
| an FX-swap pillar with no `quote` from any file, or points with no `divisor` or `pair` | the outright cannot be formed |
| an FX-swap pair that is not the template's two currencies, or an outright with no `pair` on a USD-first pair | the outright could not be turned into helixio's unit |
| `overrides` that are not a table of names to text values | Bloomberg takes an override as a name and a text value |
| `generics` on a template that is not a meeting-OIS or rate-future template, or beside `pillars` | a strip is fixed pillars or generic ones |
| a generic keyed by anything but a positive whole number | the ordinal says which generic it is |
| a generic strip with no `start_field` or `end_field`, a meeting strip with no `bank`, a futures strip with no `count` | the pillar could not be dated or the strip sized |
| a `bank` helixio dates no decisions for, a `follows` that is not a meeting-OIS template, a `convexity_field` with no `contract_field` | the setting has nothing to apply to |
| a `dates` other than `decision` or `effective`, or `dates` on a futures strip | the meeting dates could not be read |
| a `roll_days` that is not a whole number of 0 or more, or `roll_days` on a futures strip | the past-date rule would mean nothing |
| a `count`, a volatility or a mean reversion that is not positive | the strip or the model would mean nothing |
| a `quote` or `divisor` on an NDF strip | an NDF strip is outrights; a points ticker depends on the Terminal |
| an FX vol locator the template does not read: not `<tenor>:<quote>`, a tenor beyond its reach, a quote it does not take | the pillar could never be asked for |
| an FX vol pattern without `{tenor}` or `{quote}`, a pattern with no `tenors` or tenors with no pattern, or a pattern beside `pillars` | the pillars could not be named |
| a fixing series that is neither a rate index helixio registers nor `FX-` and two different currency codes | the entry could never be asked for |
| a pair not in helixio's quotation | the entry could never be asked for |
| a credit key that is not a full identity helixio reads | a bare `TURKEY` names no curve: a name is spelled entity, seniority, clause and currency |
| an index family helixio does not register, or a pattern without `{series}` or `{tenor}` | the entry could never be asked for |
| a credit tenor that is not whole months or years, or an unknown `quote` | the ladder could not be solved |
| a quoted-spread, upfront or price entry with neither a `coupon` nor a `coupon_field` | the quotes mean nothing without the coupon they are against |
| a `version_field` on a single name, or a `coupon_scale` with no `coupon_field` | the setting has nothing to apply to |
| an entry name the section does not take | usually a typing mistake |
| a `range` | ranges were removed from the mapping; delete the entry |
| a recipe helixio refuses | it would fail at the first fetch |

A pillar's settings can come from several files, so a pillar is judged complete
only once every file is read. That refusal names the pillar's own file.

## Verifying against a Terminal

An incorrect ticker can still return a price. Check each mapping against the
intended instrument. The following commands make live requests and can consume
your download allowance. Review the [data notice](../DISCLAIMER.md) first.

```text
python scripts/verify_mapping.py                      # the shipped mapping
python scripts/verify_mapping.py --overlay desk.toml  # with your overlay on top
```

For each row it makes the two requests the source makes (today's reference
data, and the previous business day's history) and reports any row that
returns no data, has no last-update date, is an FX forward that disagrees
with its stated quote form, or is an NDF outright that is not of its spot's
size. For a points pillar it also reads Bloomberg's `FWD_SCALE` and the
outright Bloomberg reports for the same security, and reports a divisor that
is not ten to that scale, or a spot plus points that does not give that
outright to within one spot tick: the mark of a spot from another pricing
source. It then books a short list of government bonds
from their ISINs and checks that each reprices its own Bloomberg yield from
its Bloomberg clean price to within half a basis point, which is the test that
the bond translation tables are right. Pass `--bond <ISIN>` (repeatable) to
check your own bonds instead. Last, it checks each credit curve at five years,
three ways. It converts Bloomberg's flat spread (`CDS_FLAT_SPREAD`) to an
upfront through helixio, at the coupon and recovery read, and compares it with
the upfront Bloomberg reports beside it (`UPFRONT_LAST`) to 0.05 percent of
notional, about one basis point of spread; the two are the same side of the
market, so this tests the coupon, the recovery, the contract's dates and the
conversion. It fetches and solves the curve as the source does and confirms the
five-year contract carries the upfront its own quote converts to. For an index
it compares the maturity Bloomberg reports with helixio's. An index family is
checked on the series on the run and the one before it, at whatever version
Bloomberg reports. The shipped names are some 470 curves, each a few requests:
pass `--credit <entry>` (repeatable) to check the entries you name instead of
every one, a name by its identity and an index by its family. The report also says whether each curve's quote has a
history, which is whether it can be fetched for a past date. It writes
a local report to `docs/verification.md` by default. Use `--out PATH` to choose
another location. The report includes identifiers and row statuses. Keep it
private. The script exits with status 1 if a check fails.

The script does not judge a value's size. A scale that is wrong by a factor of
100 passes it, and shows later as a curve that does not calibrate or a value
that is plainly wrong. Check the scale of a new strip by eye against the
Terminal.
