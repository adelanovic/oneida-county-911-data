"""Produce aggregate coverage and recent activity from the rebuilt dispatch table."""
from collections import Counter
import csv
from datetime import date, timedelta
import json
from pathlib import Path
import re
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def summary():
    table = pd.read_csv(ROOT / "output/oneida_911_records.csv", keep_default_na=False,
                        usecols=["call_datetime", "category", "geo_precision"])
    days = table.call_datetime.str[:10]
    counts = Counter(days)
    latest = date.fromisoformat(max(counts))
    week = [(latest - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    recent = table[days.isin(week)]
    missing = [(latest - timedelta(days=i)).isoformat()
               for i in range((latest - date.fromisoformat(min(counts))).days + 1)
               if (latest - timedelta(days=i)).isoformat() not in counts]
    with (ROOT / "output/extraction_log.csv").open(encoding="utf8", newline="") as stream:
        log = list(csv.DictReader(stream))
    return dict(reports=len(log), raw_rows=sum(int(row["parsed_rows"]) for row in log),
                dispatches=len(table), days=len(counts), years=dict(Counter(d[:4] for d in counts)),
                missing_dates=sorted(missing), latest=latest.isoformat(),
                week={d: counts.get(d) for d in week},
                weekly_categories=recent.category.value_counts().to_dict(),
                weekly_without_location=int((recent.geo_precision == "none").sum()))


def update_docs(stats):
    years = ", ".join(f"{v} in {k}" for k, v in sorted(stats["years"].items()))
    for path in [ROOT / "README.md", ROOT / "output/README.md"]:
        text = path.read_text(encoding="utf8")
        text = re.sub(r"\d+ PDFs", f"{stats['reports']} PDFs", text)
        text = re.sub(r"All \d+ reconcile", f"All {stats['reports']} reconcile", text)
        text = re.sub(r"[\d,]+ dispatches across \d+ days with records \([^)]+\)",
                      f"{stats['dispatches']:,} dispatches across {stats['days']} days with records ({years})", text)
        text = re.sub(r"covers \d+ days: [^.]+", f"covers {stats['days']} days: {years}", text)
        text = re.sub(r"Coverage has gaps:\*\* [^.]+", f"Coverage has gaps:** {years}", text)
        text = re.sub(r"[\d,]+ rows, one per agency", f"{stats['dispatches']:,} rows, one per agency", text)
        text = re.sub(r"[\d,]+ rows including superseded", f"{stats['raw_rows']:,} rows including superseded", text)
        path.write_text(text, encoding="utf8")


if __name__ == "__main__":
    stats = summary()
    if "--read-only" not in sys.argv:
        update_docs(stats)
    print(json.dumps(stats))
