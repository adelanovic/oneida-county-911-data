"""Validate current county listings and append only new daily reports.

With ONEIDA_TRANSFER set, new rows are sealed for the archive job instead of appended here.
"""
import csv
from datetime import datetime
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import sys
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import extract_raw as extract
import intake

HOST = intake.HOST
INDEX = HOST + "/departments/emergency-services/911-summary-report/"
MANIFEST = ROOT / "sources/report_manifest.csv"


class Listing(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = set()

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        href = dict(attrs).get("href") or ""
        if ".." in unquote(href).split("/"):
            return
        url = urlsplit(urljoin(INDEX, href))
        path = unquote(url.path)
        if (url.scheme == "https" and url.netloc == "oneidacountyny.gov"
                and re.fullmatch(r"/assets/911SummaryReports/\d{4}/\d{2}/[\w ,().-]+\.pdf", path, re.I)):
            self.urls.add(HOST + quote(path, safe="/,"))


def fetch(url):
    with urlopen(Request(url, headers={"User-Agent": "Oneida911Dataset/1.0"}), timeout=45) as response:
        if not response.geturl().startswith(HOST + "/"):
            raise ValueError("Unexpected redirect")
        body = response.read(20_000_001)
        if len(body) > 20_000_000:
            raise ValueError("Oversized county response")
        return body


def validate(rows, total, issues):
    if not rows or len(rows) != total or issues:
        raise ValueError(f"Review required: {len(rows)} rows, total {total}, {len(issues)} issues")
    days = {datetime.strptime(" ".join(r["datetime"].split()), "%m/%d/%Y %H:%M").date()
            for r in rows}
    if len(days) != 1 or any(not r["agency"] or not r["response_type"] for r in rows):
        raise ValueError("Expected one complete daily report")
    return days.pop().isoformat()


def covered_dates():
    """Dates with dispatches. The workflow passes them in because its report job cannot read the archive."""
    if "ONEIDA_COVERED" in os.environ:
        return {intake.iso(d).isoformat() for d in json.loads(os.environ["ONEIDA_COVERED"])}
    return set(intake.coverage(extract.OUT / "raw_records.csv"))


def collect(manifest, urls, download=None, covered=()):
    known = {unquote(m["source_url"]): m["sha256"] for m in manifest}
    hashes = {m["sha256"] for m in manifest}
    dates = {m["report_date"] for m in manifest} | set(covered)
    additions = []
    for url in sorted(urls):
        body = (download or fetch)(url)
        digest = hashlib.sha256(body).hexdigest()
        if unquote(url) in known and known[unquote(url)] != digest:
            raise ValueError(f"Published report changed: {url}")
        if digest in hashes:
            continue
        if not body.startswith(b"%PDF-"):
            raise ValueError(f"Expected PDF: {url}")
        name = "reports/" + unquote(url).split("/911SummaryReports/")[1]
        path = extract.DATA / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.read_bytes() != body:
            raise ValueError(f"Local conflict: {name}")
        path.write_bytes(body)
        fmt, rows, total, issues = extract.parse_file(path)
        with extract.pymupdf.open(path) as doc:
            pages = len(doc)
            footer = f"Results Oneida County Media Report Page {pages} of {pages}"
            if " ".join(doc[-1].get_text().split()) == footer:
                issues = [i for i in issues if i != f"page {pages}: no table header"]
        day = validate(rows, total, issues)
        if day in dates or fmt != "B":
            raise ValueError(f"Review overlapping date or format: {day}")
        meta = dict(report_date=day, file=name, source_url=url, bytes=len(body),
                    sha256=digest, pages=pages, date_method="all parsed dispatch timestamps",
                    response_count=total, report_status="contains dispatch records")
        additions.append((meta, rows))
        dates.add(day)
        hashes.add(digest)
    return sorted(additions, key=lambda pair: pair[0]["report_date"])


def main():
    listing = Listing()
    listing.feed(fetch(INDEX).decode("utf8"))
    if not listing.urls:
        raise ValueError("No report links found. Check the county listing.")
    ingest(listing.urls)


def ingest(urls, download=None):
    with MANIFEST.open(encoding="utf8", newline="") as f:
        manifest = list(csv.DictReader(f))
    folder = os.environ.get("ONEIDA_TRANSFER")
    raw, log = extract.OUT / "raw_records.csv", extract.OUT / "extraction_log.csv"
    for m in ([] if folder else manifest):
        path = extract.DATA / m["file"]
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != m["sha256"]:
            raise ValueError(f"Missing or changed archive input: {m['file']}")
    additions = collect(manifest, urls, download, covered_dates() if folder or raw.exists() else ())
    summary = {m["report_date"]: len(rows) for m, rows in additions}
    if folder:
        # The archive job validates these rows again before adding them.
        import transfer
        transfer.send(Path(folder), additions)
    elif additions:
        cached = intake.append_cache(raw, log, manifest, additions)
        intake.append_manifest(MANIFEST, additions)
        shutil.copyfile(MANIFEST, extract.DATA / "manifest.csv")
        if not cached:
            extract.main()
    print(json.dumps({"listed": len(urls), "new_dispatches_by_date": summary}))


if __name__ == "__main__":
    main()
