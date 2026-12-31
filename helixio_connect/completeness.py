"""What a fetch left out or substituted, for the caller to check.

helixio marks a strip `answered` when it holds any pillar, and its
`MarketData` has nowhere to say that one is missing. A live source therefore
keeps a `FetchReport` of its last fetch, and by default refuses an answer in
which a strip, credit curve or vol surface is incomplete. It also reports a
quote older than its age limit, and refuses one where it is set to.

A report names keys, securities, dates and reasons, never a quote's value.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

log = logging.getLogger(__name__)

#: What a source does with an incomplete answer: refuse it, or return it.
Incomplete = Literal["raise", "warn"]
INCOMPLETE: tuple[Incomplete, ...] = ("raise", "warn")

#: What a source does with a quote past its age limit: report it, or refuse it.
OldQuotes = Literal["warn", "raise"]
OLD_QUOTES: tuple[OldQuotes, ...] = ("warn", "raise")

#: The most business days old a quote may be before it is reported. A week, so
#: a run of holidays is not taken for a quote that stopped updating.
MAX_QUOTE_AGE = 5


@dataclass(frozen=True)
class QuoteIssue:
    """One quote that was left out, answered with a substitute, or old.

    `family` is `strip`, `fx_vol`, `credit`, `fx`, `equity_spot`,
    `future_price`, `bond_quote` or `fixing`. `key` is a pillar as
    `USD-SOFR-OIS:5Y` (a generic one by its ordinal, `...:#2`), a credit tenor
    as `<identity>:5Y`, a fixing as `USD-SOFR@2026-11-17`, or a whole strip or
    curve by its name. `security` is the provider's identifier, or `None` where the issue has none.
    """

    family: str
    key: str
    security: str | None
    kind: Literal["omitted", "substituted", "old"]
    reason: str

    def __str__(self) -> str:
        named = "" if self.security is None else f" ({self.security})"
        return f"{self.key}{named} {self.reason}"


@dataclass(frozen=True)
class FetchReport:
    """What a source's fetch for `as_of` left out or substituted, and the quotes
    it answered that are past the source's age limit."""

    as_of: datetime.date
    issues: tuple[QuoteIssue, ...] = ()

    @property
    def omitted(self) -> tuple[QuoteIssue, ...]:
        return tuple(issue for issue in self.issues if issue.kind == "omitted")

    @property
    def substituted(self) -> tuple[QuoteIssue, ...]:
        return tuple(issue for issue in self.issues if issue.kind == "substituted")

    @property
    def old(self) -> tuple[QuoteIssue, ...]:
        """The quotes answered although they are past the age limit."""
        return tuple(issue for issue in self.issues if issue.kind == "old")

    @property
    def complete(self) -> bool:
        """Whether nothing was left out. A substituted or old quote is still answered."""
        return not self.omitted


class IncompleteMarketData(Exception):
    """A strip, credit curve or vol surface was only partly answered.

    helixio raises it as the `__cause__` of a `SourceError`. `report` lists
    everything the fetch left out or substituted.
    """

    def __init__(self, report: FetchReport) -> None:
        super().__init__(report)
        self.report = report

    def __str__(self) -> str:
        return (
            f"incomplete market data for {self.report.as_of}: {_listed(self.report.omitted)}. "
            'Set incomplete="warn" on the source to accept partial answers'
        )


class OldMarketData(Exception):
    """A quote was older than the source's `max_quote_age`, and the source was
    built with `old_quotes="raise"`.

    helixio raises it as the `__cause__` of a `SourceError`. `report` lists
    every old quote with the date it was last updated.
    """

    def __init__(self, report: FetchReport) -> None:
        super().__init__(report)
        self.report = report

    def __str__(self) -> str:
        return (
            f"old market data for {self.report.as_of}: {_listed(self.report.old)}. "
            'Raise max_quote_age or set old_quotes="warn" on the source to accept old quotes'
        )


#: How many issues an error's message lists; its `report` holds them all.
_LISTED = 10


def _listed(issues: Sequence[QuoteIssue]) -> str:
    listed = "; ".join(str(issue) for issue in issues[:_LISTED])
    more = len(issues) - _LISTED
    return listed + (f"; and {more} more in the report" if more > 0 else "")


def business_days_before(day: datetime.date, count: int) -> datetime.date:
    """The date `count` business days before `day`, Monday to Friday; no
    holiday calendar is applied."""
    while count > 0:
        day -= datetime.timedelta(days=1)
        if day.weekday() < 5:
            count -= 1
    return day


class Notes:
    """The issues of one fetch, collected while it is assembled. A quote more
    than `max_age` business days old is one; `None` sets no limit."""

    def __init__(self, max_age: int | None = None) -> None:
        self.max_age = max_age
        self.issues: list[QuoteIssue] = []
        #: Whether a strip, curve or surface was answered in part.
        self.partial = False

    def omit(self, family: str, key: str, security: str | None, reason: str) -> None:
        self.issues.append(QuoteIssue(family, key, security, "omitted", reason))

    def substitute(self, family: str, key: str, security: str | None, reason: str) -> None:
        self.issues.append(QuoteIssue(family, key, security, "substituted", reason))

    def observed(
        self, family: str, key: str, security: str, date: datetime.date, today: datetime.date
    ) -> None:
        """Notes a quote answered today and last updated on `date`, where that
        is past the age limit."""
        if self.max_age is None or date >= business_days_before(today, self.max_age):
            return
        self.issues.append(QuoteIssue(family, key, security, "old", f"was last updated on {date}"))
        log.warning(
            "security %s was last updated on %s; %s is answered with an old quote",
            security,
            date,
            key,
        )

    def answered(self, count: int, expected: int) -> None:
        """Notes a strip, curve or surface answered with `count` quotes."""
        if 0 < count < expected:
            self.partial = True
