"""Add one made-up January 1 report to the extracted rows, so verify mode can test the next year early.

It copies the newest daily report and changes only its dates. Runs after the real data is packed,
on a disposable runner. Nothing it produces is uploaded or published.
"""
import csv
from datetime import date
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def rehearse(output):
    raw, log = output / "raw_records.csv", output / "extraction_log.csv"
    with log.open(encoding="utf8", newline="") as stream:
        entries = list(csv.DictReader(stream))
    newest = max((e for e in entries if e["report_format"] == "B" and int(e["parsed_rows"])),
                 key=lambda e: e["report_date"])
    day = date(int(newest["report_date"][:4]) + 1, 1, 1)
    name = f"reports/{day:%Y/%m}/January-1-{day.year}.pdf"
    with raw.open(encoding="utf8", newline="") as stream:
        rows = [row for row in csv.DictReader(stream) if row["source_file"] == newest["source_file"]]
    for row in rows:
        time = row["datetime"].split()[1]
        row.update(source_file=name, report_date=day.isoformat(), datetime=f"{day:%m/%d/%Y} {time}")
    for path, added in ((raw, rows), (log, [{**newest, "source_file": name, "report_date": day.isoformat()}])):
        with path.open("a", encoding="utf8", newline="") as stream:
            csv.DictWriter(stream, fieldnames=list(added[0])).writerows(added)
    return day, len(rows)


if __name__ == "__main__":
    if os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("This changes the extracted rows, so it runs only on a disposable Actions runner.")
    print("Added {1} made-up dispatches for {0}".format(*rehearse(ROOT / "output")))
