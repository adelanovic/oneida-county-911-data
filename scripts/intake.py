"""Validate parsed county reports before they join the archive. Standard library only; never opens a PDF."""
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timedelta, timezone
import os
import re
from statistics import median
from urllib.parse import unquote

HOST = "https://oneidacountyny.gov"
FOLDER = HOST + "/assets/911SummaryReports/"
REPORT = re.compile(r"[0-9]{4}/[0-9]{2}/[\w ,().-]+\.pdf", re.I | re.A)
FIELDS = ["datetime", "agency", "response_type", "location", "city"]
ROW = {*FIELDS, "page", "agency_group"}
META = ["report_date", "file", "source_url", "bytes", "sha256", "pages", "date_method",
        "response_count", "report_status"]
COUNTS = ("bytes", "pages", "response_count")
FIRST_DAY = date(2024, 1, 1)
MAX_REPORTS, MAX_ROWS, MAX_CELL = 100, 5000, 200
# Complete new-format days have ranged from 0.70 to 1.38 times the recent median and
# filled at least 23 hours. The limits leave room for storms and catch partial reports.
LOW, HIGH, MIN_HOURS, WINDOW, MIN_BASELINE = 0.5, 2.5, 20, 28, 7


class SetAside(ValueError):
    """One valid report needs review. The rest of the batch can continue."""


def set_aside(items):
    """Warn about each report that needs review and give the last workflow job their number."""
    for name, reason in items:
        # Link text comes from the county page, so keep it from forming another workflow command.
        print("::warning::" + re.sub(r"[^\w ,().:;/'-]", "?", f"Set aside {name}: {reason}", flags=re.A)[:400])
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as stream:
            stream.write(f"set_aside={len(items)}\n")


def iso(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Expected an ISO date")
    return date.fromisoformat(value)


def whole(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Number outside the accepted range")
    return value


def text(value, limit=MAX_CELL):
    """Accept printable text and the line breaks used to mark wrapped cells."""
    if not isinstance(value, str) or len(value) > limit or not all(c == "\n" or c.isprintable() for c in value):
        raise ValueError("Unexpected text in a report field")
    return value


def dispatch_time(row):
    """Return the date and hour without echoing the source value if it is malformed."""
    stamp = " ".join(row["datetime"].split())
    try:
        if not re.fullmatch(r"[0-9]{2}/[0-9]{2}/[0-9]{4} [0-9]{2}:[0-9]{2}", stamp):
            raise ValueError
        parsed = datetime.strptime(stamp, "%m/%d/%Y %H:%M")
    except ValueError:
        raise ValueError("Unexpected dispatch timestamp") from None
    return parsed.date(), parsed.hour


def check_meta(meta):
    """Check one manifest entry with typed values. County-supplied files may lack a URL."""
    if not isinstance(meta, dict) or set(meta) != set(META):
        raise ValueError("Unexpected report metadata")
    iso(meta["report_date"])
    name = text(meta["file"], 300)
    if not name.startswith("reports/") or not REPORT.fullmatch(name.removeprefix("reports/")):
        raise ValueError("Unexpected report path")
    url = text(meta["source_url"], 500)
    if url and (not url.startswith(FOLDER) or unquote(url.removeprefix(FOLDER)) != name.removeprefix("reports/")):
        raise ValueError("Report path and county URL differ")
    if not isinstance(meta["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", meta["sha256"]):
        raise ValueError("Unexpected report hash")
    whole(meta["bytes"], 1, 100_000_000)
    whole(meta["pages"], 1, 5000)
    whole(meta["response_count"], 1, 200_000)
    if "\n" in text(meta["date_method"], 300) or meta["report_status"] != "contains dispatch records":
        raise ValueError("Unexpected report metadata")


def check_rows(meta, rows, today):
    """Check the exact row schema and return {date: Counter(hour)}."""
    if not isinstance(rows, list) or len(rows) != meta["response_count"]:
        raise ValueError(f"Incomplete report: {meta['report_date']}")
    days = defaultdict(Counter)
    for row in rows:
        if not isinstance(row, dict) or set(row) != ROW:
            raise ValueError("Unexpected dispatch fields")
        for key in ROW - {"page"}:
            text(row[key])
        whole(row["page"], 1, meta["pages"])
        if not row["agency"].strip() or not row["response_type"].strip():
            raise ValueError("Dispatch without an agency or call type")
        day, hour = dispatch_time(row)
        if not FIRST_DAY <= day <= today:
            raise ValueError(f"Dispatch date outside the archive period: {day}")
        days[day][hour] += 1
    return days


def coverage(raw):
    """Return {ISO date: {report format: dispatches}} from the restored extraction.

    Aliases and revisions repeat a day, so its largest single report is counted.
    """
    counts = Counter()
    with raw.open(encoding="utf8", newline="") as stream:
        for row in csv.DictReader(stream):
            counts[row["datetime"].split()[0], row["report_format"], row["source_file"]] += 1
    result = {}
    for (day, fmt, _), count in counts.items():
        month, number, year = day.split("/")
        entry = result.setdefault(date(int(year), int(month), int(number)).isoformat(), {})
        entry[fmt] = max(entry.get(fmt, 0), count)
    return result


def report_days(raw):
    """Return {report file: its dispatch dates} from the restored extraction."""
    stamps = defaultdict(set)
    with raw.open(encoding="utf8", newline="") as stream:
        for row in csv.DictReader(stream):
            stamps[row["source_file"]].add(row["datetime"].split()[0])
    return {name: {datetime.strptime(day, "%m/%d/%Y").date() for day in days} for name, days in stamps.items()}


def published_days(manifest, covered, contents=()):
    """Map published reports to their dates. Covered dates without a known report stay taken."""
    contents = dict(contents)
    published = {m["file"]: {iso(m["report_date"])} | contents.get(m["file"], set()) for m in manifest}
    published[""] = {iso(d) for d in covered} - set().union(*published.values())
    return published


def version(name):
    """Split a filename into its stem and revision, exactly as build_dataset.py does."""
    match = re.search(r"-v([0-9]+)\.pdf$", name)
    return (name[:match.start()] + ".pdf", int(match[1])) if match else (name, 1)


def superseded(name, published):
    stem, number = version(name)
    return any(version(other)[0] == stem and version(other)[1] > number for other in published)


def check_overlap(name, day, published, reviewed):
    """Allow a repeated date only for a reviewed -vN replacement of every report that covers it.

    The dataset keeps only the highest revision of a stem, so one with other dates would erase them.
    """
    stem, number = version(name)
    prior = {other: days for other, days in published.items() if day in days or version(other)[0] == stem}
    if any(version(other)[0] != stem or version(other)[1] >= number or days != {day} for other, days in prior.items()):
        raise SetAside(f"Review overlapping report: {day}")
    if prior and day not in reviewed:
        raise SetAside(f"Review {day}: this revision replaces a published report. "
                       f"If it is complete, add {day} to reviewed_dates")


def check_volume(day, hours, volumes):
    """Compare a daily report with the closest published days in the same format."""
    if len(hours) < MIN_HOURS:
        raise SetAside(f"Review {day}: dispatches fall in only {len(hours)} hours, so the report may be partial")
    nearest = sorted(volumes, key=lambda other: (abs(other - day), other))[:WINDOW]
    if len(nearest) >= MIN_BASELINE:
        usual, count = median(volumes[d] for d in nearest), sum(hours.values())
        if not LOW * usual <= count <= HIGH * usual:
            raise SetAside(f"Review {day}: {count} dispatches against a typical {usual:g}")


def reviewed_dates(value):
    return {iso(part) for part in re.split(r"[\s,]+", value or "") if part}


def check_report(meta, rows, today):
    """Check one public daily report and return its date and Counter(hour)."""
    check_meta(meta)
    if not meta["source_url"] or meta["response_count"] > MAX_ROWS or meta["bytes"] > 20_000_000:
        raise ValueError("Expected a public daily report")
    days = check_rows(meta, rows, today)
    day = iso(meta["report_date"])
    if set(days) != {day}:
        raise ValueError(f"Expected one day of dispatches: {day}")
    return day, days[day]


def check_additions(payload, manifest, covered, today, reviewed=(), contents=()):
    """Return complete single-day reports, and those set aside as (metadata, reason).

    collect already drops malformed reports, so one here means a damaged transfer and stops the batch.
    """
    if not isinstance(payload, list) or len(payload) > MAX_REPORTS:
        raise ValueError("Unexpected report batch")
    known = {key: {m[key] for m in manifest} for key in ("file", "sha256")}
    urls = {unquote(m["source_url"]) for m in manifest if m["source_url"]}
    published = published_days(manifest, covered, contents)
    volumes = {iso(d): entry["B"] for d, entry in covered.items() if "B" in entry}
    accepted, aside = [], []
    for item in payload:
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError("Unexpected report entry")
        meta, rows = item
        day, hours = check_report(meta, rows, today)
        url = unquote(meta["source_url"])
        if url in urls or any(meta[key] in known[key] for key in known):
            raise ValueError(f"Repeated report: {day}")
        urls.add(url)
        for key in known:
            known[key].add(meta[key])
        try:
            check_overlap(meta["file"], day, published, reviewed)
            if day not in reviewed:
                check_volume(day, hours, volumes)
        except SetAside as error:
            aside.append((meta, str(error)))
            continue
        published[meta["file"]] = {day}
        accepted.append((meta, rows))
    return sorted(accepted, key=lambda pair: pair[0]["report_date"]), aside


def folders(day):
    """The county files a report by upload month, so the last three days can be in the next month."""
    ahead = day + timedelta(days=3)
    return [f"{day:%Y/%m}"] + ([f"{ahead:%Y/%m}"] if ahead.month != day.month else [])


def check_ledger(before, after, published):
    """Allow retries and new results, but never lost history or unsupported successes."""
    if not isinstance(after, dict) or len(after) > 20_000 or not set(before) <= set(after):
        raise ValueError("Recovery history is incomplete")
    for key, record in after.items():
        if before.get(key) == record:
            continue
        day = iso(key)
        if (not isinstance(record, dict) or set(record) != {"attempts", "checked", "results", "status"}
                or record["status"] not in ("not_found", "retry", "validated")
                or not isinstance(record["results"], dict) or len(record["results"]) > 10):
            raise ValueError(f"Unexpected recovery entry: {key}")
        iso(record["checked"])
        whole(record["attempts"], 1, 100_000)
        for url, result in record["results"].items():
            if (not url.startswith(tuple(f"{FOLDER}{folder}/" for folder in folders(day))) or len(url) > 300
                    or not REPORT.fullmatch(unquote(url.removeprefix(FOLDER)))):
                raise ValueError(f"Unexpected recovery URL: {key}")
            if result not in ("connection_error", "not_pdf", "rejected"):
                whole(result, 100, 599)
        if before.get(key, {}).get("status") == "validated":
            raise ValueError(f"Validated recovery entry changed: {key}")
        if record["status"] == "validated" and key not in published:
            raise ValueError(f"Recovered report is missing from the manifest: {key}")


def check_manifest(before, after, append):
    """Compare manifest bytes, so published entries cannot be edited, dropped or reordered."""
    if not after.startswith(before) or (not append and after != before):
        raise ValueError("Report manifest is append only")
    if append and after == before:
        raise ValueError("New archive segment without a new report")
    lines = before.decode("utf8").splitlines()
    if not lines or lines[0].split(",") != META or not before.endswith(b"\n"):
        raise ValueError("Unexpected manifest layout")
    known = {row["file"] for row in csv.DictReader(lines)}
    for row in csv.DictReader(after[len(before):].decode("utf8").splitlines(), fieldnames=META):
        if None in row or None in row.values() or not all(re.fullmatch(r"[0-9]{1,10}", row[k]) for k in COUNTS):
            raise ValueError("Unexpected manifest entry")
        check_meta({**row, **{k: int(row[k]) for k in COUNTS}})
        if row["file"] in known:
            raise ValueError("Repeated manifest entry")
        known.add(row["file"])


def append_cache(raw, log, manifest, additions):
    if not raw.exists() or not log.exists():
        return False
    with log.open(encoding="utf8", newline="") as stream:
        previous = list(csv.DictReader(stream))
    if [r["source_file"] for r in previous] != [m["file"] for m in manifest]:
        return False
    with raw.open(encoding="utf8", newline="") as stream:
        counts = Counter(row["source_file"] for row in csv.DictReader(stream))
    if counts != Counter({r["source_file"]: int(r["parsed_rows"]) for r in previous}):
        return False
    with raw.open("a", newline="", encoding="utf8") as records, log.open("a", newline="", encoding="utf8") as audit:
        for m, rows in additions:
            for i, r in enumerate(rows, 1):
                csv.writer(records).writerow([m["file"], m["report_date"], "B", r["page"], i,
                                              r["agency_group"], *[r[k] for k in FIELDS]])
            csv.writer(audit).writerow([m["file"], m["report_date"], "B", m["pages"],
                                        len(rows), len(rows), True, ""])
    return True


def append_manifest(path, additions):
    with path.open("a", encoding="utf8", newline="") as stream:
        csv.DictWriter(stream, fieldnames=META).writerows(m for m, _ in additions)


def utc_today():
    # UTC never trails the county's local date, so a published day is never rejected as early.
    return datetime.now(timezone.utc).date()
