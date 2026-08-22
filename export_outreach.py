#!/usr/bin/env python3
"""Create a manager-ready approval queue from the final discovery CSV."""
import argparse
import csv
from pathlib import Path

FIELDS = ["profile_url", "handle", "full_name", "followers", "fit_score", "confidence", "nearest_reference", "why_fits", "median_engagement_pct", "risks_and_checks", "offer_draft", "contact_channel", "contact_value", "offer_status", "approved_by", "approved_at", "sent_at", "manager_note"]

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="output/final-auto/results.csv")
    parser.add_argument("--output", default="output/final-auto/outreach_approval.csv")
    args = parser.parse_args()
    with Path(args.input).open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            row.update({"contact_channel": "Instagram manual", "contact_value": row.get("handle", ""), "offer_status": "draft", "approved_by": "", "approved_at": "", "sent_at": "", "manager_note": "Проверить географию, медиакит и последние интеграции перед отправкой."})
            writer.writerow(row)
    print(f"Approval queue: {target}")

if __name__ == "__main__":
    main()
