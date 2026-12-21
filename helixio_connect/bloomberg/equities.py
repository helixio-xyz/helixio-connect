"""Equity reference data, as a table.

helixio has no equity reference type to fill, so this is read on its own and
not through the source port: `equity_reference(names)` returns a helixio
`Records` table of what Bloomberg holds for each name.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from .source import BloombergSource

log = logging.getLogger(__name__)


def equity_reference(names: Iterable[str], source: BloombergSource | None = None) -> Any:
    """Reference data for each equity in `names`, as a helixio `Records` table.

    One row per name, in the order given: `name`, then the columns the
    mapping's `[equity_reference]` table states (as shipped: `security`,
    `currency`, `exchange`, `country`, `sector`). A name resolves to its
    security as an equity spot does: by its `[[equity]]` row, or else with the
    equity yellow key appended.

    A name Bloomberg does not know is left out of the table and named in a
    logged warning. A field Bloomberg does not hold for a known equity is an
    absent cell. The whole table costs one reference request, sent through
    `source` (a `BloombergSource()` on the local Terminal where none is given);
    a failed request raises `BloombergError`.
    """
    import helixio as hlx

    if isinstance(names, str):
        raise TypeError(f"names must be a list of equity names, not the string {names!r}")
    source = source if source is not None else BloombergSource()
    mapping = source.mapping
    columns = mapping.table("equity_reference")
    if not columns:
        raise ValueError("the mapping states no [equity_reference] columns to read")

    wanted = list(dict.fromkeys(names))
    securities = {name: mapping.equity(name).security for name in wanted}
    cells: dict[tuple[str, str], Any] = {}
    if wanted:
        answer = source.transport.reference(
            list(dict.fromkeys(securities.values())), list(dict.fromkeys(columns.values()))
        )
        cells = {(r.security, r.field): r.value for r in answer}
    known = {security for security, _ in cells}

    table: dict[str, list[Any]] = {"name": [], **{column: [] for column in columns}}
    for name in wanted:
        security = securities[name]
        if security not in known:
            log.warning(
                "Bloomberg does not know %s (asked as %s); "
                "it is left out of the equity reference table",
                name,
                security,
            )
            continue
        table["name"].append(name)
        for column, field in columns.items():
            table[column].append(cells.get((security, field)))
    # A column with no value to read a kind from is declared as text.
    kinds: dict[str, hlx.ColumnKind | str] = {
        column: "text" for column, values in table.items() if all(v is None for v in values)
    }
    return hlx.Records(table, kinds)
