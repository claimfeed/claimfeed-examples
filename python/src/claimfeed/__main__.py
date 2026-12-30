"""The claimfeed command: your claims in the terminal."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys

from ._client import SAMPLE_KEY, ClaimFeed, ClaimFeedError, __version__

COLUMNS = ["id", "service_date", "patient", "provider", "insurer", "status",
           "billed", "allowed", "plan_paid", "patient_responsibility"]


def _money(value: float | None) -> str:
    return "-" if value is None else f"{value:,.2f}"


def _table(rows: list[list[str]], right: int) -> None:
    """Print rows in columns; the last ``right`` columns are aligned right."""
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    left = len(widths) - right
    for row in rows:
        cells = [c.ljust(w) if i < left else c.rjust(w) for i, (c, w) in enumerate(zip(row, widths))]
        print("  ".join(cells).rstrip())


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="claimfeed", description="Read your own health insurance claims from ClaimFeed.",
        epilog="Set CLAIMFEED_KEY to read your own claims. Without it, you see invented sample claims.")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("connections", help="list your insurer connections")
    claims = commands.add_parser("claims", help="list claims")
    claims.add_argument("--format", choices=["table", "csv", "json"], default="table",
                        help="json prints one claim per line, line items included")
    spending = commands.add_parser("spending", help="show totals")
    spending.add_argument("--by", choices=["year", "patient", "provider"], default="year")
    for command in (claims, spending):
        command.add_argument("--from", dest="from_date", metavar="YYYY-MM-DD")
        command.add_argument("--to", dest="to_date", metavar="YYYY-MM-DD")
    return parser


def _run(args: argparse.Namespace, client: ClaimFeed) -> None:
    if args.command == "connections":
        rows = [[c["insurer"], c["status_label"], c["last_successful_sync"] or "never"]
                for c in client.connections()]
        _table([["INSURER", "STATUS", "LAST READ"], *rows], right=0)
    elif args.command == "spending":
        answer = client.spending(args.by, from_date=args.from_date, to_date=args.to_date)
        rows = [[g["key"], str(g["claims"]), _money(g["billed"]), _money(g["plan_paid"]),
                 _money(g["patient_responsibility"])] for g in [*answer["groups"], answer["totals"]]]
        _table([[args.by.upper(), "CLAIMS", "BILLED", "PLAN PAID", "YOU OWE"], *rows], right=4)
    else:
        claims = list(client.claims(from_date=args.from_date, to_date=args.to_date))
        if args.format == "json":
            for claim in claims:
                print(json.dumps(claim))
        elif args.format == "csv":
            writer = csv.writer(sys.stdout, lineterminator="\n")
            writer.writerow(COLUMNS)
            writer.writerows([claim[column] for column in COLUMNS] for claim in claims)
        else:
            rows = [[c["service_date"] or "-", c["patient"], c["provider"] or "-", c["status"] or "-",
                     _money(c["billed"]), _money(c["plan_paid"]), _money(c["patient_responsibility"])]
                    for c in claims]
            _table([["DATE", "PATIENT", "PROVIDER", "STATUS", "BILLED", "PLAN PAID", "YOU OWE"], *rows], right=3)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    key = os.environ.get("CLAIMFEED_KEY", "").strip()
    if not key:
        print("CLAIMFEED_KEY is not set: these are invented sample claims.", file=sys.stderr)
    try:
        _run(args, ClaimFeed(key or SAMPLE_KEY))
        sys.stdout.flush()
    except BrokenPipeError:  # for example, piped into head
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except (ClaimFeedError, ValueError) as error:
        print(f"claimfeed: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
