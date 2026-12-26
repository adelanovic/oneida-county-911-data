"""Recover missing daily PDFs using the county's published filename conventions."""
import argparse
import calendar
from datetime import date, timedelta
from http.client import HTTPException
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
    for folder in daily.intake.folders(day):
        base = f"{daily.intake.FOLDER}{folder}/"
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
            raise ValueError("Expected PDF")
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
    days = daily.covered_dates()
    found, aside, day = {}, [], args.start
    try:
        while day <= args.end:
            if day.isoformat() not in days:
                problem = ""
                for url in candidates(day):
                    try:
                        body = retrieve(url)
                    except HTTPError as error:
                        error.close()
                        problem = f"Download failed ({error.code})"
                    except ValueError as error:
                        problem = str(error)
                    else:
                        if body:
                            found[url] = day.isoformat()
                            print(day, "downloaded", flush=True)
                            break
                else:
                    print(day, "unresolved", flush=True)
                    if problem:
                        aside.append((day.isoformat(), problem))
            day += timedelta(days=1)
    except (OSError, HTTPException) as error:
        aside.append((day.isoformat(), f"Stopped checking here ({type(error).__name__})"))
    if args.apply:
        daily.ingest(found, retrieve, found, aside)
    else:
        daily.intake.set_aside(aside)


if __name__ == "__main__":
    main()
