# Account histories from a venue

`VenueHistory` reads what a trading venue recorded for your account: fills,
funding, trading settlements, interest, transfers, fees and option settlements.
It removes repeats, keeps every version of a corrected record, and lists what
is missing.

You supply the records, from an export or a read-only API you call yourself.
Connect sends no request here, takes no API key and places no orders. Account
records are private: never put them in an issue, a test or a pull request.

## Read an export

`EventFields` says which source field fills each event field. The records below
are invented, and so are their field names. Run the blocks in order.

```python
import datetime

from helixio_connect import EventFields, HistoryPage, HistoryRead, VenueHistory

fills = EventFields(
    kind="fill",
    columns={
        "id": "trade_id",
        "time": "timestamp",
        "instrument": "symbol",
        "side": "side",
        "quantity": "size",
        "price": "price",
        "fee": "fee",
        "status": "state",
        "sequence": "n",
    },
    constants={"subaccount": "main", "asset": "USD"},
    time_format="ms",
    statuses={"settled": "final", "queued": "pending", "failed": "reversed"},
)


def fill(n, side, size, price, state="settled"):
    return {
        "trade_id": f"t{n}",
        "timestamp": 1798016400000 + n * 60_000,
        "symbol": "SYN-PERP",
        "side": side,
        "size": size,
        "price": price,
        "fee": "0.5",
        "state": state,
        "n": n,
    }


one = [fill(1, "buy", "2", "100"), fill(2, "buy", "1", "101")]
two = [fill(2, "buy", "1", "101"), fill(4, "sell", "3", "104", "queued")]
start = datetime.datetime(2026, 12, 23, tzinfo=datetime.UTC)
day = datetime.timedelta(days=1)

read = HistoryRead(
    kind="fill",
    start=start,
    end=start + day,
    retrieved=start + day,
    pages=[
        HistoryPage([fills.read(r) for r in two], cursor="b"),
        HistoryPage([fills.read(r) for r in one], next_cursor="b"),
    ],
)
history, report = VenueHistory().add(read)
print(len(report.added), "added,", report.repeated, "repeated")
for issue in history.issues():
    print(issue)
```

```text
3 added, 1 repeated
fill in main: the venue's sequence skips 3
```

Pages may overlap and come in any order. `add` gives a new history and leaves
the old one as it is, so a read that is refused changes nothing.

## Read it again

A later read supplies the missing record and the final version of the queued
one. The gap goes, and both versions are kept.

```python
later = [fill(3, "sell", "1", "103"), fill(4, "sell", "2", "104")]
history, report = history.add(
    HistoryRead(
        kind="fill",
        start=start,
        end=start + day,
        retrieved=start + 2 * day,
        pages=[HistoryPage([fills.read(r) for r in one + later])],
    )
)
print("late:", [event.id for event in report.late])
print("revised:", [(r.before.status, r.after.status) for r in report.revised])
print("issues:", history.issues())
print("held:", sum(event.quantity for event in history.events()))
```

```text
late: ['t3']
revised: [('pending', 'final')]
issues: ()
held: 0
```

`events()` gives the current version of each final event. Ask for
`events("pending")`, `events("reversed")` or `events(None)` for the others, and
`versions(event.key)` for one event's history.

## What each event states

| Field | Meaning |
| --- | --- |
| `quantity` | signed size, positive for a buy or a size received |
| `amount` | cash in `asset`, positive when received, before any `fee` |
| `fee` | positive when paid; a rebate is negative |
| `batch` | the venue's name for the group the record settled in |
| `revision` | the venue's version number, where it has one |
| `sequence` | the venue's counter, where it has one |
| `source` | the record as you gave it |

| Kind | Needs |
| --- | --- |
| `fill` | `instrument`, `quantity`, `price` |
| `funding`, `settlement`, `option_settlement` | `instrument`, `amount` |
| `interest` | `asset`, `amount` |
| `transfer` | `amount` or `quantity` |
| `fee` | `fee` |

`settlement` is trading P&L the venue paid into cash. Where one record states
both P&L and funding, read it twice, once as each kind. Numbers are kept as
decimals, so an exported `0.1` stays `0.1`.

Venues differ in sign. List a number in `negate` where the source's sign is the
opposite of the table's. A status, side, number or time that cannot be read is
refused, naming the record and field and never its value.

## What counts as missing

| Issue | Meaning |
| --- | --- |
| `missing_page` | a page points to another that the read does not hold |
| `missing_records` | the read has fewer records than the total the venue stated |
| `sequence_gap` | the venue's counter skips a number between two records |
| `withdrawn` | a later complete read of the same time no longer holds the event |

Map `sequence` only where the venue numbers each kind of record in a subaccount
by itself and without gaps. A venue that gives no totals, cursors or counters
leaves nothing to check a read against, and a time you never asked about is not
reported.

An event is identified by its subaccount, kind and `id`. Where two versions
carry no `revision`, the one retrieved later stands. Two different versions
retrieved at the same time are refused; give each `HistoryPage` its own
`retrieved` if records change while you fetch.

## Your own trades

An event is the venue's record and is never split. Say which of your trades it
belongs to with an `Allocation`, and `unallocated` gives what is left over.

```python
from decimal import Decimal

from helixio_connect import Allocation

sale = history.events()[-1]
mine = [
    Allocation(event=sale.key, trade="A", quantity=Decimal("-1"), fee=Decimal("0.25")),
    Allocation(event=sale.key, trade="B", quantity=Decimal("-0.5"), fee=Decimal("0.25")),
]
(rest,) = [left for left in history.unallocated(mine) if left.event.key == sale.key]
print(rest.quantity, rest.fee)
```

```text
-0.5 0.00
```
