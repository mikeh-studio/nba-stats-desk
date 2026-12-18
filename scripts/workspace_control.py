"""Local-only emergency controls for a configured single-host pilot."""

import argparse
import json
from pathlib import Path

from app import workspace_db as db


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["status", "readonly", "quarantine", "open"])
    parser.add_argument("--epoch", type=int)
    parser.add_argument("--operator")
    parser.add_argument("--sha256")
    parser.add_argument("--clearance", type=Path)
    args = parser.parse_args()
    if args.mode == "status":
        with db.transaction() as conn:
            state = db.pilot_state(conn)
    else:
        if (
            args.epoch is None
            or not args.operator
            or not args.sha256
            or (args.mode == "open") != bool(args.clearance)
        ):
            parser.error(
                "Provide epoch, operator and digest. Only reopening requires a clearance file."
            )
        state = db.transition(
            args.mode,
            args.epoch,
            args.operator,
            args.sha256,
            args.clearance.read_bytes() if args.clearance else None,
        )
    print(json.dumps(state, sort_keys=True))


if __name__ == "__main__":
    main()
