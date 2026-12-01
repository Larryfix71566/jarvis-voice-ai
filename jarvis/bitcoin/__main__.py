"""Write the replay report for a local snapshot to stdout; no network calls."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from .daily import calculate
from .report import historical
from .snapshot import load_verified


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    closes, metadata = load_verified(args.snapshot, args.manifest)
    latest = calculate(closes)
    print(json.dumps({
        "latest_daily_state": asdict(latest) | {"fix_utc": latest.close.fix.isoformat()},
        "history": historical(closes, snapshot_sha256=metadata["sha256"]),
    }, default=str, indent=2))


if __name__ == "__main__":
    main()
