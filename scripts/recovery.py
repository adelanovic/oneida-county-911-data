"""Small, resumable batches for the county archive across calendar years."""
from datetime import date, timedelta
from http.client import HTTPException
import json
import os
from pathlib import Path
import sys
import time
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backfill
import daily

LEDGER = daily.ROOT / "sources/recovery.json"


def recover(covered, ledger, fetch=daily.fetch, pause=time.sleep, today=None, reviewed=()):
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
        return day not in reviewed, attempts, not sample, day.day, day.month

    pending.sort(key=priority)
    for d in pending[:3]:
        key = d.isoformat()
        # Only a report that passes every check changes this to validated.
        record = {"checked": today.isoformat(), "attempts": ledger.get(key, {}).get("attempts", 0) + 1,
                  "results": {}, "status": "retry"}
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
                return found
            except (OSError, HTTPException):
                record["results"][url] = "connection_error"
                return found
            except ValueError:
                record["results"][url] = "rejected"
                print(f"::warning::Redirected or oversized response for {key}. Deferred for retry.")
                continue
            if not body.startswith(b"%PDF-"):
                record["results"][url] = "not_pdf"
                print(f"::warning::Non-PDF response for {key}. Deferred for retry.")
                continue
            record["results"][url] = 200
            found[url] = (key, body)
            break
        else:
            if set(record["results"].values()) == {404}:
                record["status"] = "not_found"
    return found


def main():
    ledger = json.loads(LEDGER.read_text()) if LEDGER.exists() else {}
    reviewed = daily.intake.reviewed_dates(os.environ.get("REVIEWED_DATES"))
    try:
        found = recover(daily.covered_dates(), ledger, reviewed=reviewed)
        if found:
            expected = {url: key for url, (key, _) in found.items()}
            for meta, _ in daily.ingest(found, lambda url: found[url][1], expected):
                ledger[meta["report_date"]]["status"] = "validated"
    finally:
        print({key: value["status"] for key, value in ledger.items()})
        LEDGER.write_text(json.dumps(ledger, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
