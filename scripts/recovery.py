"""Small, resumable batches for the county archive across calendar years."""
import csv
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sys
import time
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backfill
import daily

LEDGER = daily.ROOT / "sources/recovery.json"


def recover(covered, ledger, fetch=daily.fetch, pause=time.sleep, today=None):
    today = today or date.today()
    found = {}
    # Probe one mid-month report per missing summer month first. Then
    # interleave months so one long gap cannot delay checks elsewhere.
    if not covered:
        raise ValueError("Missing coverage baseline")
    last = date.fromisoformat(max(covered))
    start = date.fromisoformat(min(covered)).replace(month=1, day=1)
    dates = (start + timedelta(days=i) for i in range((last - start).days + 1))
    def eligible(day):
        record = ledger.get(day.isoformat(), {})
        if day.isoformat() in covered or record.get("status") == "validated":
            return False
        if record.get("status") == "not_found":
            # Legacy entries lacked timestamps. Start their cooldown on migration.
            checked = record.setdefault("checked", today.isoformat())
            return today - date.fromisoformat(checked) >= timedelta(days=30)
        return True

    pending = [d for d in dates if eligible(d)]

    def priority(day):
        attempts = ledger.get(day.isoformat(), {}).get("attempts", 0)
        sample = day.day == 15 and day.month in (5, 6, 7)
        return attempts, not sample, day.day, day.month

    pending.sort(key=priority)
    for d in pending[:3]:
        key = d.isoformat()
        record = {"checked": today.isoformat(), "attempts": ledger.get(key, {}).get("attempts", 0) + 1, "results": {}}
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
                record["results"][url] = "not_pdf"
                record["status"] = "retry"
                print(f"::warning::Non-PDF response for {key}. Deferred for retry.")
                break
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
