"""Archive-side steps of the publication workflow. These use the key and never open a PDF."""
import hashlib
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import intake
import snapshot
import transfer

LEDGER = snapshot.ROOT / "sources/recovery.json"
COLLECTING = {"daily", "recovery", "october-november"}


def output(**values):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as stream:
        for name, value in values.items():
            stream.write(f"{name}={value}\n")


def context():
    """Share only covered dates, already visible on the map, and a public key for this run."""
    dates = sorted(intake.coverage(snapshot.RAW))
    output(covered=json.dumps(dates, separators=(",", ":")),
           transfer_key=transfer.public_key(snapshot.archive_key(), transfer.run_context()))
    print(f"{len(dates)} covered dates, latest {dates[-1]}")


def merge(folder, mode, republish=False, reviewed="", today=None):
    """Validate the report job's output, extend the archive and read it back."""
    payload, ledger = transfer.receive(folder, snapshot.archive_key())
    previous = json.loads(LEDGER.read_bytes())
    if mode not in COLLECTING and (payload or ledger != previous):
        raise ValueError(f"Mode {mode} cannot add reports")
    manifest = snapshot.rows(snapshot.MANIFEST)
    additions, aside = intake.check_additions(payload, manifest, intake.coverage(snapshot.RAW),
                                              today or intake.utc_today(), intake.reviewed_dates(reviewed),
                                              intake.report_days(snapshot.RAW))
    intake.set_aside([(m["file"].removeprefix("reports/"), reason) for m, reason in aside])
    published = {m["report_date"] for m in manifest} | {m["report_date"] for m, _ in additions}
    for day in {m["report_date"] for m, _ in aside} - published:
        if ledger.get(day, {}).get("status") == "validated":
            ledger[day]["status"] = "retry"
    intake.check_ledger(previous, ledger, published)
    if additions:
        if not intake.append_cache(snapshot.RAW, snapshot.LOG, manifest, additions):
            raise ValueError("Restored cache did not reconcile")
        intake.append_manifest(snapshot.MANIFEST, additions)
    if ledger != previous:
        LEDGER.write_text(json.dumps(ledger, indent=2, sort_keys=True) + "\n", encoding="utf8", newline="\n")
    print(json.dumps({"new_dispatches_by_date": {m["report_date"]: m["response_count"] for m, _ in additions}}))

    # A county import earlier in the job also grows the cache beyond its restored size.
    package = segment = ""
    if snapshot.RAW.stat().st_size > json.loads(snapshot.STATE.read_text())[snapshot.RAW.name]:
        path = snapshot.save()
        snapshot.verify(compare=True)
        package, segment = "append", hashlib.sha256(path.read_bytes()).hexdigest()
    elif mode == "verify":
        package = "verify"
    elif mode in ("refresh", "redeploy") or republish:
        package = "refresh"
    elif ledger != previous:
        package = "ledger"
    output(package=package, segment=segment,
           rebuild=str(package in ("append", "refresh", "verify")).lower(),
           publish=str(package in ("append", "refresh")).lower())


if __name__ == "__main__":
    if sys.argv[1:] == ["context"]:
        context()
    elif len(sys.argv) == 3 and sys.argv[1] == "merge":
        merge(Path(sys.argv[2]).resolve(), os.environ["MODE"], os.environ.get("REPUBLISH") == "true",
              os.environ.get("REVIEWED_DATES", ""))
    else:
        raise SystemExit("Use: context | merge FOLDER")
