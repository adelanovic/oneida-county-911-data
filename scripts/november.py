"""Small, resumable batches for the November 2026 county archive."""
import csv
from datetime import date, datetime
import json
from pathlib import Path
import sys
import time
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backfill
import daily

LEDGER = daily.ROOT / "sources/november_recovery.json"


def recover(covered, ledger, fetch=daily.fetch, pause=time.sleep):
    found = {}
    # Start with dates the first attempt never reached.
    days = [date(2026, 11, n) for n in [*range(12, 31), *range(5, 12)]]
    pending = [d for d in days if d.isoformat() not in covered and
               ledger.get(d.isoformat(), {}).get("status") not in ("not_found", "validated")]
    pending.sort(key=lambda d: ledger.get(d.isoformat(), {}).get("attempts", 0))
    for d in pending[:3]:
        key = d.isoformat()
        record = {"attempts": ledger.get(key, {}).get("attempts", 0) + 1, "results": {}}
        ledger[key] = record
        for url in backfill.candidates(d):
            pause(20)
            try:
                body = fetch(url)
            except HTTPError as exc:
                exc.close()
                record["results"][url] = exc.code
                if exc.code == 404:
                    continue
                record["status"] = "retry"
                return found
            except (URLError, TimeoutError, ConnectionError):
                record["results"][url] = "connection_error"
                record["status"] = "retry"
                return found
            if not body.startswith(b"%PDF-"):
                raise ValueError(f"Unexpected county response for {key}")
            record["results"][url] = 200
            found[url] = (key, body)
            record["status"] = "downloaded"
            break
        else:
            record["status"] = "not_found"
    return found


def main():
    ledger = json.loads(LEDGER.read_text()) if LEDGER.exists() else {}
    with (daily.ROOT / "output/raw_records.csv").open(encoding="utf8", newline="") as f:
        dates = {row["datetime"].split()[0] for row in csv.DictReader(f)}
    covered = {datetime.strptime(d, "%m/%d/%Y").date().isoformat() for d in dates}
    found = recover(covered, ledger)
    if found:
        def download(url):
            return found[url][1]

        with daily.MANIFEST.open(encoding="utf8", newline="") as f:
            additions = daily.collect(list(csv.DictReader(f)), found, download)
        if len(additions) != len(found):
            raise ValueError("Unexpected duplicate county report")
        for meta, _ in additions:
            if meta["report_date"] != found[meta["source_url"]][0]:
                raise ValueError("County filename and dispatch date differ")
            ledger[meta["report_date"]]["status"] = "validated"
        daily.ingest(found, download)
    print({key: value["status"] for key, value in ledger.items()})
    LEDGER.write_text(json.dumps(ledger, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
