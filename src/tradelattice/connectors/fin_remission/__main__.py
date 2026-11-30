import argparse
import sys
from collections import Counter
from pathlib import Path

from tradelattice.connectors import _base
from tradelattice.connectors.fin_remission import NAME, fetch


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=f"python -m tradelattice.connectors.{NAME}")
    parser.add_argument("--out", required=True, type=Path, help="output JSONL file")
    parser.add_argument("--live", action="store_true", help="fetch the Remission List page (opt-in)")
    parser.add_argument("--list-id", default=None, help="registered Remission List version id")
    parser.add_argument("--since", default=None, help="accepted for CLI parity (full snapshot, ignored)")
    parser.add_argument("--report", action="store_true", help="print counts by schedule to stderr")
    args = parser.parse_args(argv)
    recs = list(fetch(live=args.live, list_id=args.list_id))
    n = _base.write_jsonl(recs, args.out)
    print(f"{NAME}: wrote {n} records to {args.out}")
    if args.report:
        by = Counter((r["attributes"]["kind"], r["attributes"]["schedule"]) for r in recs)
        print("by kind and schedule:", {f"{k}:{s}": v for (k, s), v in sorted(by.items())}, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
