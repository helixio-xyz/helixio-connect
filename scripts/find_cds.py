"""Find the Bloomberg securities of single-name CDS ladders, as mapping entries.

Run on a machine with a logged-in Terminal:

    python scripts/find_cds.py --index CDX.NA.IG          # an index's constituents
    python scripts/find_cds.py --ticker "CBRZ1U5 Curncy"  # one name, from its 5Y security
    python scripts/find_cds.py --shipped                  # rewrite the shipped name files

It prints `[credit."<identity>"]` tables to paste into an overlay file (see
docs/mapping.md). With `--shipped` it writes the three name files of the
shipped mapping instead: `credit/sovereigns.toml`, `credit/investment_grade.toml`
and `credit/high_yield.toml`.

A name starts from its five-year security: an index's members (the bulk field
`INDX_MEMBERS` of the index's generic five-year security) or a ticker given.
Bloomberg describes that security as `BRAZIL CDS USD SR 5Y D14`: the short
name, the currency, the tier and the definitions. The same description with
another tenor names that tenor's security, and Bloomberg answers each with its
ticker (`PARSEKYABLE_DES`). A name is written only where the five-year
description resolves back to the security it started from, so a ladder is
never another entity's or another tier's.

The identity is spelled from what Bloomberg reports for the five-year
security: the entity is its bond ticker (`CDS_CORP_TKR`), the seniority the
tier of its description, the clause its restructuring type under the 2014
definitions, and the currency its own.

The standard tenors are 6M, 1Y, 2Y, 3Y, 4Y, 5Y, 7Y and 10Y. A name is left
out where its five-year security has no quote above zero in the last month: a
distressed name trades on its upfront and Bloomberg shows a spread of zero. A
tenor is left out where it has no such quote, or one more than three days
older than the five-year's: a stale long end beside a fresh five-year point
does not solve to a curve.
"""

from __future__ import annotations

import argparse
import datetime
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from helixio_connect.bloomberg import XbbgTransport
from helixio_connect.bloomberg.transport import Transport

#: The tenors of a standard single-name ladder.
TENORS = ("6M", "1Y", "2Y", "3Y", "4Y", "5Y", "7Y", "10Y")

#: The generic five-year security of each index whose members are read.
INDEX_SECURITIES = {
    "CDX.EM": "CDX EM CDSI GEN 5Y Corp",
    "CDX.NA.IG": "CDX IG CDSI GEN 5Y Corp",
    "CDX.NA.HY": "CDX HY CDSI GEN 5Y Corp",
    "ITRAXX.EUROPE": "ITRX EUR CDSI GEN 5Y Corp",
    "ITRAXX.XOVER": "ITRX XOVER CDSI GEN 5Y Corp",
}

#: What an index is called in a file's text.
INDEX_TITLES = {
    "CDX.EM": "CDX Emerging Markets",
    "CDX.NA.IG": "CDX North America Investment Grade",
    "CDX.NA.HY": "CDX North America High Yield",
    "ITRAXX.EUROPE": "iTraxx Europe",
    "ITRAXX.XOVER": "iTraxx Crossover",
}

#: Five-year CDS identifiers for sovereigns outside CDX Emerging Markets.
SOVEREIGNS = (
    "CX855707 Curncy",  # Emirate of Abu Dhabi
    "CBULG1U5 Curncy",  # Republic of Bulgaria
    "CCROA1U5 Curncy",  # Republic of Croatia
    "CT349923 Curncy",  # Czech Republic
    "CT421069 Curncy",  # Emirate of Dubai
    "CY012360 Curncy",  # Gabonese Republic
    "CY012328 Curncy",  # Republic of Ghana
    "CHUN1U5 Curncy",  # Hungary
    "CIGB1U5 Curncy",  # Republic of India
    "CT394067 Curncy",  # Republic of Iraq
    "CISR1U5 Curncy",  # State of Israel
    "CKREA1U5 Curncy",  # Republic of Korea
    "CT975717 Curncy",  # State of Kuwait
    "CPOLD1U5 Curncy",  # Republic of Poland
    "CQTA1U5 Curncy",  # State of Qatar
    "CROA1U5 Curncy",  # Romania
    "CT355197 Curncy",  # Republic of Serbia
    "CTHAI1U5 Curncy",  # Kingdom of Thailand
    "CT370472 Curncy",  # Tunisian Republic
    "CX355151 Curncy",  # Socialist Republic of Vietnam
)

#: The entity of a security for which Bloomberg reports no `CDS_CORP_TKR`: the
#: issuer's bond ticker.
ENTITIES = {
    "CX855707 Curncy": "ADGB",
    "CT975717 Curncy": "KUWIB",
}

#: Bloomberg's tier, as its description spells it, and helixio's seniority.
TIERS = {
    "SR": "SeniorUnSec",
    "SLA": "SeniorLossAbsorbingCapacity",
    "SUB": "SubLowerTier2",
}

#: Bloomberg's restructuring type, by how it starts, and the 2014 clause. The
#: longer spelling is listed first: the field is cut at thirty characters.
CLAUSES = (
    ("Modified-Modified", "MM14"),
    ("Modified", "MR14"),
    ("Full", "CR14"),
    ("No ", "XR14"),
)

#: How old a quote may be for its tenor to be written, in days.
RECENT = 30

#: How much older than the five-year quote a tenor's may be, in days.
STALE = 3

SEED_FIELDS = (
    "SECURITY_DES",
    "CDS_CORP_TKR",
    "CRNCY",
    "CDS_RESTRUCTURING_TYPE",
    "LONG_COMP_NAME",
)
PILLAR_FIELDS = ("PARSEKYABLE_DES", "PX_LAST", "LAST_UPDATE_DT", "SW_SPREAD")

_DESCRIPTION = re.compile(r"(?P<short>.+?) CDS (?P<currency>[A-Z]{3}) (?P<tier>[A-Z]+)\b")


@dataclass(frozen=True)
class Name:
    """One single name's ladder, as it is written to a mapping file."""

    identity: str
    """`ENTITY/SENIORITY/CLAUSE/CCY`, as helixio spells it."""
    title: str
    """The entity's full name, for the comment above the entry."""
    pillars: tuple[tuple[str, str], ...]
    """`(tenor, security)`, shortest first."""
    coupon: float | None
    """The running coupon to state, as a decimal: 0.05 for a 500-coupon name,
    so a missing `SW_SPREAD` does not fall back to 100 basis points."""
    fixed_coupon: bool
    """Whether the coupon is stated and not read: Bloomberg reports another
    coupon on the name's short tenors than on its five-year contract."""

    def toml(self) -> str:
        """The entry as TOML text."""
        lines = [f"# {self.title}"]
        if self.coupon is not None:
            lines += [f'[credit."{self.identity}"]', f"coupon = {self.coupon:g}"]
            if self.fixed_coupon:
                lines.append('unset = ["coupon_field"]')
            lines.append("")
        lines.append(f'[credit."{self.identity}".pillars]')
        lines += [f'{tenor} = "{security}"' for tenor, security in self.pillars]
        return "\n".join(lines) + "\n"


def ticker(security: object) -> str:
    """A security as the mapping spells it: Bloomberg pads a short ticker."""
    return " ".join(str(security).split())


def _reference(
    transport: Transport, securities: Sequence[str], fields: Sequence[str]
) -> dict[str, dict[str, object]]:
    """Each security's reference values, by field, asked 300 at a time."""
    out: dict[str, dict[str, object]] = {}
    for start in range(0, len(securities), 300):
        for row in transport.reference(securities[start : start + 300], fields):
            out.setdefault(row.security, {})[row.field] = row.value
    return out


def members(transport: Transport, index: str) -> list[str]:
    """The five-year securities of an index's constituents."""
    if index not in INDEX_SECURITIES:
        raise SystemExit(f"{index} is not an index read here: {', '.join(INDEX_SECURITIES)}")
    out = []
    for row in transport.bulk(INDEX_SECURITIES[index], "INDX_MEMBERS"):
        # The fifth column is the member's five-year CDS ticker, with no yellow key.
        values = list(row.value.values())  # type: ignore[union-attr]
        if len(values) >= 5 and values[4]:
            out.append(f"{values[4]} Curncy")
    return out


def _candidates(description: str, currency: str) -> list[tuple[str, str]]:
    """The `(tier, pattern)` a description may be read as, most likely first.
    `pattern` carries `{tenor}`. A description is cut at thirty characters, so
    one that lost its tier is tried at each."""
    read = _DESCRIPTION.match(description)
    if read is not None and read["tier"] in TIERS:
        short, currency, tiers = read["short"], read["currency"], [read["tier"]]
    else:
        short, tiers = description.split(" CDS ")[0], list(TIERS)
    return [(tier, f"{short} CDS {currency} {tier} {{tenor}} D14 Corp") for tier in tiers]


def find(
    transport: Transport, seeds: Iterable[str], today: datetime.date
) -> tuple[list[Name], list[tuple[str, str]]]:
    """The ladder of each name in `seeds`, its five-year securities, and each
    seed left out with the reason."""
    seeds = list(dict.fromkeys(ticker(seed) for seed in seeds))
    stated = _reference(transport, seeds, SEED_FIELDS)
    asked: dict[str, list[tuple[str, str]]] = {}
    for seed in seeds:
        fields = stated.get(seed, {})
        if "SECURITY_DES" in fields and "CRNCY" in fields:
            asked[seed] = _candidates(str(fields["SECURITY_DES"]), str(fields["CRNCY"]))
    securities = [
        pattern.format(tenor=tenor)
        for candidates in asked.values()
        for _, pattern in candidates
        for tenor in TENORS
    ]
    answers = _reference(transport, securities, PILLAR_FIELDS)

    names: list[Name] = []
    left_out: list[tuple[str, str]] = []
    for seed in seeds:
        fields = stated.get(seed, {})
        if seed not in asked:
            left_out.append((seed, "Bloomberg does not describe it"))
            continue
        chosen = next(
            (
                (tier, pattern)
                for tier, pattern in asked[seed]
                if ticker(answers.get(pattern.format(tenor="5Y"), {}).get("PARSEKYABLE_DES", ""))
                == seed
            ),
            None,
        )
        if chosen is None:
            left_out.append((seed, "its description does not resolve back to it"))
            continue
        tier, pattern = chosen
        entity = fields.get("CDS_CORP_TKR") or ENTITIES.get(seed)
        restructuring = str(fields.get("CDS_RESTRUCTURING_TYPE", ""))
        clause = next((c for start, c in CLAUSES if restructuring.startswith(start)), None)
        if not entity or clause is None:
            left_out.append((seed, "no entity ticker or no restructuring type"))
            continue
        ladder = {tenor: answers.get(pattern.format(tenor=tenor), {}) for tenor in TENORS}
        live = {tenor: answer for tenor, answer in ladder.items() if _recent(answer, today)}
        if "5Y" not in live:
            left_out.append((seed, "no recent five-year quote"))
            continue
        quoted = _updated(live["5Y"])
        live = {t: a for t, a in live.items() if (quoted - _updated(a)).days <= STALE}
        coupons = {answer.get("SW_SPREAD") for answer in live.values()}
        five = live["5Y"].get("SW_SPREAD")
        varies = len(coupons) > 1 and isinstance(five, (int, float))
        coupon = None
        if isinstance(five, (int, float)) and (varies or five != 100.0):
            coupon = float(five) / 10_000
        names.append(
            Name(
                identity=f"{entity}/{TIERS[tier]}/{clause}/{fields['CRNCY']}",
                title=str(fields.get("LONG_COMP_NAME") or entity),
                pillars=tuple(
                    (tenor, ticker(answer["PARSEKYABLE_DES"])) for tenor, answer in live.items()
                ),
                coupon=coupon,
                fixed_coupon=varies,
            )
        )
    names.sort(key=lambda name: name.identity)
    return names, left_out


def _recent(answer: dict[str, object], today: datetime.date) -> bool:
    """Whether a tenor's security answered with a quote above zero dated in the
    last month."""
    quote, updated = answer.get("PX_LAST"), answer.get("LAST_UPDATE_DT")
    return (
        "PARSEKYABLE_DES" in answer
        and isinstance(quote, (int, float))
        and quote > 0
        and isinstance(updated, datetime.date)
        and (today - updated).days <= RECENT
    )


def _updated(answer: dict[str, object]) -> datetime.date:
    """The date of a quote `_recent` accepted."""
    updated = answer["LAST_UPDATE_DT"]
    assert isinstance(updated, datetime.date)
    return updated


# --- the shipped files --------------------------------------------------------------

_HEAD = """\
# {title}
#
# Generated by scripts/find_cds.py. Index membership can change.
# Use a local overlay to override entries by key. See docs/mapping.md.
#
{text}
#
# Each key is the identity in full: the entity is Bloomberg's bond ticker for
# it, and the seniority, the documentation clause and the currency are those
# Bloomberg reports for the five-year security. The comment above an entry is
# the entity's name. What an entry does not state comes from
# [defaults.credit] in credit/cds.toml: a quoted spread in basis points, with
# the coupon and the recovery read from Bloomberg. An entry that states a
# coupon trades at 500 basis points.
"""

_SOVEREIGNS = """\
# Every name is senior debt in USD with full restructuring (CR14), the
# standard emerging-market sovereign contract: the constituents of CDX
# Emerging Markets, then the other emerging-market sovereigns Bloomberg quotes
# a curve for."""

_CORPORATES = """\
# The names are the constituents of the on-the-run series of two indices:
# {first} and
# {second}.
# Nearly all are senior debt on their region's standard contract: USD with no
# restructuring (XR14) for the first, EUR with modified-modified restructuring
# (MM14) for the second. A key states where a name differs: a subordinated or
# loss-absorbing tier, or another clause. Index membership changes with each
# series; a name that has left an index keeps its entry until this file is
# written again."""


def _section(title: str, names: list[Name]) -> str:
    rule = "# " + "-" * 76
    return "\n".join([rule, f"# {title}: {len(names)} names", rule, "", ""]) + "\n".join(
        name.toml() for name in names
    )


def write_shipped(transport: Transport, today: datetime.date, folder: Path) -> list[str]:
    """Writes the three name files of the shipped mapping into `folder`, and
    returns what was left out, a line each."""
    notes: list[str] = []
    seen: set[str] = set()

    def section(title: str, seeds: Iterable[str]) -> str:
        names, left_out = find(transport, seeds, today)
        notes.extend(f"{title}: {seed} left out: {why}" for seed, why in left_out)
        fresh = [name for name in names if name.identity not in seen]
        seen.update(name.identity for name in fresh)
        return _section(title, fresh)

    files: dict[str, tuple[str, str, list[tuple[str, Sequence[str]]]]] = {
        "sovereigns.toml": (
            "Credit curves: emerging-market sovereign CDS ladders",
            _SOVEREIGNS,
            [
                (f"{INDEX_TITLES['CDX.EM']} constituents", members(transport, "CDX.EM")),
                ("Other emerging-market sovereigns", SOVEREIGNS),
            ],
        ),
        "investment_grade.toml": (
            "Credit curves: investment-grade single-name CDS ladders",
            _CORPORATES.format(
                first=INDEX_TITLES["CDX.NA.IG"], second=INDEX_TITLES["ITRAXX.EUROPE"]
            ),
            [
                (f"{INDEX_TITLES[index]} constituents", members(transport, index))
                for index in ("CDX.NA.IG", "ITRAXX.EUROPE")
            ],
        ),
        "high_yield.toml": (
            "Credit curves: high-yield single-name CDS ladders",
            _CORPORATES.format(
                first=INDEX_TITLES["CDX.NA.HY"], second=INDEX_TITLES["ITRAXX.XOVER"]
            ),
            [
                (f"{INDEX_TITLES[index]} constituents", members(transport, index))
                for index in ("CDX.NA.HY", "ITRAXX.XOVER")
            ],
        ),
    }
    for file, (title, text, sections) in files.items():
        body = "\n".join(section(heading, seeds) for heading, seeds in sections)
        head = _HEAD.format(title=title, text=text)
        (folder / file).write_text(f"{head}\n{body}", encoding="utf-8", newline="\n")
    return notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--index", action="append", default=[], help=f"one of {', '.join(INDEX_SECURITIES)}"
    )
    parser.add_argument(
        "--ticker", action="append", default=[], help='a five-year security, as "CBRZ1U5 Curncy"'
    )
    parser.add_argument("--shipped", action="store_true", help="rewrite the shipped name files")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8194)
    args = parser.parse_args(argv)
    if not (args.index or args.ticker or args.shipped):
        parser.error("name an --index, a --ticker, or --shipped")

    transport = XbbgTransport(args.host, args.port)
    today = datetime.date.today()
    if args.shipped:
        folder = Path(__file__).resolve().parents[1] / "helixio_connect/bloomberg/mappings/credit"
        for note in write_shipped(transport, today, folder):
            print(note, file=sys.stderr)
        return 0
    seeds = [seed for index in args.index for seed in members(transport, index)] + args.ticker
    names, left_out = find(transport, seeds, today)
    print("\n".join(name.toml() for name in names), end="")
    for seed, why in left_out:
        print(f"{seed} left out: {why}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
