"""Validate current county listings and append only new daily reports."""
import csv
from datetime import datetime
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import sys
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import extract_raw as extract

HOST = "https://oneidacountyny.gov"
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


def collect(manifest, urls, download=None):
    known = {unquote(m["source_url"]): m["sha256"] for m in manifest}
    hashes = {m["sha256"] for m in manifest}
    dates = {m["report_date"] for m in manifest}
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


def append_cache(manifest, additions):
    raw = extract.OUT / "raw_records.csv"
    log = extract.OUT / "extraction_log.csv"
    if not raw.exists() or not log.exists():
        return False
    with log.open(encoding="utf8", newline="") as stream:
        previous = list(csv.DictReader(stream))
    if [r["source_file"] for r in previous] != [m["file"] for m in manifest]:
        return False
    from collections import Counter
    with raw.open(encoding="utf8", newline="") as stream:
        counts = Counter(row["source_file"] for row in csv.DictReader(stream))
    if counts != Counter({r["source_file"]: int(r["parsed_rows"]) for r in previous}):
        return False
    with raw.open("a", newline="", encoding="utf8") as records, log.open("a", newline="", encoding="utf8") as audit:
        for m, rows in additions:
            for i, r in enumerate(rows, 1):
                csv.writer(records).writerow([m["file"], m["report_date"], "B", r["page"], i,
                                              r["agency_group"], *[r[k] for k in extract.FIELDS]])
            csv.writer(audit).writerow([m["file"], m["report_date"], "B", m["pages"],
                                        len(rows), len(rows), True, ""])
    return True


def main():
    listing = Listing()
    listing.feed(fetch(INDEX).decode("utf8"))
    if not listing.urls:
        raise ValueError("No report links found. Check the county listing.")
    ingest(listing.urls)


def ingest(urls, download=None):
    with MANIFEST.open(encoding="utf8", newline="") as f:
        manifest = list(csv.DictReader(f))
    import os
    restored = os.environ.get("ONEIDA_RESTORED") == "1"
    if restored:
        from scripts import snapshot
        if not snapshot.STATE.is_file():
            raise ValueError("Expected a verified snapshot")
    for m in ([] if restored else manifest):
        path = extract.DATA / m["file"]
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != m["sha256"]:
            raise ValueError(f"Missing or changed archive input: {m['file']}")
    additions = collect(manifest, urls, download)
    summary = {m["report_date"]: len(rows) for m, rows in additions}
    if additions:
        cached = append_cache(manifest, additions)
        if restored and not cached:
            raise ValueError("Restored cache did not reconcile")
        with MANIFEST.open("a", encoding="utf8", newline="") as f:
            csv.DictWriter(f, fieldnames=list(manifest[0])).writerows(m for m, _ in additions)
        shutil.copyfile(MANIFEST, extract.DATA / "manifest.csv")
        if not cached:
            extract.main()
    print(json.dumps({"listed": len(urls), "new_dispatches_by_date": summary}))


if __name__ == "__main__":
    main()
