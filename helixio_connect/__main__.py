"""Explain mappings and check API servers."""

from __future__ import annotations

import argparse
import datetime
import sys
from collections.abc import Sequence

from .bloomberg.mapping import Mapping, MappingError
from .bloomberg.transport import TransportError
from .customapi.conformance import check


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="helixio-connect",
        description=__doc__,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    date = datetime.date.fromisoformat

    explain = commands.add_parser(
        "explain",
        help="Say where each setting of a mapped key came from.",
        description="Print each setting of one mapped key with its value, the level that "
        "stated it (pillar, template, a [defaults] table or built-in) and the file.",
    )
    explain.add_argument(
        "key",
        help="a pillar (USD-SOFR-OIS:5Y), a generic strip's template, a fixing series, "
        "a pair, a futures family, or a credit name or index family",
    )
    explain.add_argument("--kind", help="the kind of entry, where two kinds hold the key")
    explain.add_argument("--mapping", action="append", metavar="FILE", help="a mapping overlay")
    api = commands.add_parser(
        "check-api",
        help="Check a market data API server against the contract.",
        description="Ask a server of the helixio market data API what the contract says it "
        "must answer, and say check by check whether it did. Exits 1 if any check fails.",
    )
    api.add_argument("base_url", metavar="URL", help="the server's base URL")
    api.add_argument("--id", required=True, help="an id the server holds today")
    api.add_argument("--field", required=True, help="a field of that id the server holds")
    api.add_argument("--date", type=date, metavar="DATE", help="a date it holds a print on")
    api.add_argument(
        "--token-env", metavar="NAME", help="the environment variable holding a bearer token"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "explain":
            return _explain(args)
        return _check_api(args)
    except (TransportError, MappingError, ValueError) as failure:
        print(f"helixio-connect: {failure}", file=sys.stderr)
        return 1


def _explain(args: argparse.Namespace) -> int:
    for line in Mapping.load(args.mapping).explain(args.key, args.kind):
        print(line)
    return 0


def _check_api(args: argparse.Namespace) -> int:
    results = check(
        args.base_url,
        known_id=args.id,
        known_field=args.field,
        known_date=args.date,
        token_env=args.token_env,
    )
    for result in results:
        print(result)
    counts = {verdict: sum(r.passed is verdict for r in results) for verdict in (True, False, None)}
    print(f"{counts[True]} passed, {counts[False]} failed, {counts[None]} skipped")
    return 1 if counts[False] else 0


if __name__ == "__main__":
    sys.exit(main())
