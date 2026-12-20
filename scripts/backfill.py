"""Recover missing daily PDFs using the county's published filename conventions."""
import argparse
import calendar
import csv
from datetime import date, timedelta
from pathlib import Path
import sys
import time
from urllib.error import HTTPError
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import daily

CACHE = daily.ROOT / "output/backfill"


def candidates(day):
    month = calendar.month_name[day.month]
    base = f"{daily.HOST}/assets/911SummaryReports/{day:%Y/%m}/"
    yield base + f"{month}-{day.day}-{day.year}.pdf"
    yield base + quote(f"{month} {day.day}, {day.year}.pdf", safe=",")


def retrieve(url):
    path = CACHE / url.split("/911SummaryReports/")[1]
    if not path.exists():
        time.sleep(1.5)
        try:
            data = daily.fetch(url)
        except HTTPError as error:
            if error.code == 404:
                return None
            raise
        if not data.startswith(b"%PDF-"):
            raise ValueError(f"Unexpected response for {url}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path.read_bytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not 0 <= (args.end - args.start).days <= 92:
        parser.error("Choose up to 93 days in chronological order")
    from datetime import datetime
    with (daily.ROOT / "output/raw_records.csv").open(encoding="utf8", newline="") as f:
        dates = {row["datetime"].split()[0] for row in csv.DictReader(f)}
    days = {datetime.strptime(d, "%m/%d/%Y").date().isoformat() for d in dates}
    found = {}
    day = args.start
    while day <= args.end:
        if day.isoformat() not in days:
            for url in candidates(day):
                if retrieve(url):
                    found[url] = day.isoformat()
                    print(day, "downloaded", flush=True)
                    break
            else:
                print(day, "unresolved", flush=True)
        day += timedelta(days=1)
    if args.apply:
        with daily.MANIFEST.open(encoding="utf8", newline="") as f:
            checked = daily.collect(list(csv.DictReader(f)), found, retrieve)
        for meta, _ in checked:
            if meta["report_date"] != found[meta["source_url"]]:
                raise ValueError(f"Filename differs from content for {meta['file']}")
        daily.ingest(found, retrieve)


if __name__ == "__main__":
    main()
