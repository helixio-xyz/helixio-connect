"""What a fetch left out or substituted, for the caller to check.

helixio marks a strip `answered` when it holds any pillar, and its
`MarketData` has nowhere to say that one is missing. A live source therefore
keeps a `FetchReport` of its last fetch, and by default refuses an answer in
which a strip, credit curve or vol surface is incomplete.

A report names keys, securities, dates and reasons, never a quote's value.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Literal

#: What a source does with an incomplete answer: refuse it, or return it.
Incomplete = Literal["raise", "warn"]
INCOMPLETE: tuple[Incomplete, ...] = ("raise", "warn")


@dataclass(frozen=True)
class QuoteIssue:
    """One quote that was left out, or answered with a substitute.

    `family` is `strip`, `fx_vol`, `credit`, `fx`, `equity_spot`,
    `future_price`, `bond_quote` or `fixing`. `key` is a pillar as
    `USD-SOFR-OIS:5Y` (a generic one by its ordinal, `...:#2`), a credit tenor
    as `<identity>:5Y`, a fixing as `USD-SOFR@2026-11-17`, or a whole strip or
    curve by its name. `security` is the provider's identifier, or `None` where the issue has none.
    """

    family: str
    key: str
    security: str | None
    kind: Literal["omitted", "substituted"]
    reason: str

    def __str__(self) -> str:
        named = "" if self.security is None else f" ({self.security})"
        return f"{self.key}{named} {self.reason}"


@dataclass(frozen=True)
class FetchReport:
    """What a source's fetch for `as_of` left out or substituted."""

    as_of: datetime.date
    issues: tuple[QuoteIssue, ...] = ()

    @property
    def omitted(self) -> tuple[QuoteIssue, ...]:
        return tuple(issue for issue in self.issues if issue.kind == "omitted")

    @property
    def substituted(self) -> tuple[QuoteIssue, ...]:
        return tuple(issue for issue in self.issues if issue.kind == "substituted")

    @property
    def complete(self) -> bool:
        """Whether nothing was left out. A substituted quote is still answered."""
        return not self.omitted


class IncompleteMarketData(Exception):
    """A strip, credit curve or vol surface was only partly answered.

    helixio raises it as the `__cause__` of a `SourceError`. `report` lists
    everything the fetch left out or substituted.
    """

    #: How many omissions the message lists; `report` holds them all.
    LISTED = 10

    def __init__(self, report: FetchReport) -> None:
        super().__init__(report)
        self.report = report

    def __str__(self) -> str:
        omitted = self.report.omitted
        listed = "; ".join(str(issue) for issue in omitted[: self.LISTED])
        more = len(omitted) - self.LISTED
        rest = f"; and {more} more in the report" if more > 0 else ""
        return (
            f"incomplete market data for {self.report.as_of}: {listed}{rest}. "
            'Set incomplete="warn" on the source to accept partial answers'
        )


class Notes:
    """The issues of one fetch, collected while it is assembled."""

    def __init__(self) -> None:
        self.issues: list[QuoteIssue] = []
        #: Whether a strip, curve or surface was answered in part.
        self.partial = False

    def omit(self, family: str, key: str, security: str | None, reason: str) -> None:
        self.issues.append(QuoteIssue(family, key, security, "omitted", reason))

    def substitute(self, family: str, key: str, security: str | None, reason: str) -> None:
        self.issues.append(QuoteIssue(family, key, security, "substituted", reason))

    def answered(self, count: int, expected: int) -> None:
        """Notes a strip, curve or surface answered with `count` quotes."""
        if 0 < count < expected:
            self.partial = True
