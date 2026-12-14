"""Read one account's internal model usage over a UTC calendar-date range."""

import argparse
import json
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta

from app.accounts import account_firestore
from app.saved_library import owner_document


def summarize(rows):
    counts = Counter()
    for item in rows:
        counts["attempts"] += 1
        counts[item["usage_status"]] += 1
        for key in ("input_tokens", "output_tokens", "total_tokens"):
            if item.get(key) is not None:
                counts[f"known_{key}"] += item[key]
    return {
        "attempts": counts["attempts"],
        "reported": counts["reported"],
        "partial": counts["partial"],
        "missing": counts["missing"],
        **{
            key: counts[key]
            for key in (
                "known_input_tokens",
                "known_output_tokens",
                "known_total_tokens",
            )
        },
    }


def main():
    from google.cloud.firestore_v1.base_query import FieldFilter

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uid", required=True, help="Firebase account UID")
    parser.add_argument(
        "--start",
        type=date.fromisoformat,
        required=True,
        help="First UTC date, inclusive",
    )
    parser.add_argument(
        "--end", type=date.fromisoformat, required=True, help="Last UTC date, inclusive"
    )
    args = parser.parse_args()
    if args.end < args.start:
        parser.error("--end must be on or after --start")
    start = datetime.combine(args.start, time.min, UTC)
    end = datetime.combine(args.end + timedelta(days=1), time.min, UTC)
    attempts = owner_document(account_firestore(), args.uid).collection(
        "usage_attempts"
    )
    query = attempts.where(filter=FieldFilter("occurred_at", ">=", start)).where(
        filter=FieldFilter("occurred_at", "<", end)
    )
    print(
        json.dumps(summarize(row.to_dict() for row in query.stream()), sort_keys=True)
    )


if __name__ == "__main__":
    main()
