"""Validate current county listings and append only new daily reports.

A report that fails a check is set aside with a warning and the others continue.
With ONEIDA_TRANSFER set, new rows are sealed for the archive job instead of appended here.
"""
import csv
import hashlib
from html.parser import HTMLParser
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import sys
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import extract_raw as extract
import intake

HOST = intake.HOST
REPORTS = intake.FOLDER.removeprefix(HOST)
INDEX = HOST + "/departments/emergency-services/911-summary-report/"
MANIFEST = ROOT / "sources/report_manifest.csv"


class Listing(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls, self.rejected = set(), set()

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        href = (dict(attrs).get("href") or "").strip()
        try:
            url = urlsplit(urljoin(INDEX, href))
        except ValueError:
            url = urlsplit("")
        path = unquote(url.path)
        # http and www lead to the same county site. Requests always use the canonical address.
        if (url.scheme in ("https", "http") and url.netloc.lower() in ("oneidacountyny.gov", "www.oneidacountyny.gov")
                and ".." not in unquote(href).split("/") and path.startswith(REPORTS)
                and intake.REPORT.fullmatch(path.removeprefix(REPORTS))):
            self.urls.add(HOST + quote(path, safe="/,"))
        elif re.search(r"911SummaryReports/.*\.pdf", unquote(href), re.I | re.S):
            self.rejected.add(unquote(href))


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
    days = {intake.dispatch_time(r)[0] for r in rows}
    if len(days) != 1 or any(not r["agency"] or not r["response_type"] for r in rows):
        raise ValueError("Expected one complete daily report")
    return days.pop().isoformat()


def covered_dates():
    """Dates with dispatches. The workflow passes them in because its report job cannot read the archive."""
    if "ONEIDA_COVERED" in os.environ:
        return {intake.iso(d).isoformat() for d in json.loads(os.environ["ONEIDA_COVERED"])}
    return set(intake.coverage(extract.OUT / "raw_records.csv"))


def read_report(url, name, body):
    """Parse one PDF and return its manifest entry and rows."""
    if not body.startswith(b"%PDF-"):
        raise ValueError("Expected PDF")
    with extract.pymupdf.open(stream=body, filetype="pdf") as doc:
        fmt, rows, total, issues = extract.parse_document(doc)
        pages = len(doc)
        footer = f"Results Oneida County Media Report Page {pages} of {pages}"
        if " ".join(doc[-1].get_text().split()) == footer:
            issues = [i for i in issues if i != f"page {pages}: no table header"]
    if fmt != "B":
        raise ValueError("Unexpected report format")
    return dict(report_date=validate(rows, total, issues), file=name, source_url=url, bytes=len(body),
                sha256=hashlib.sha256(body).hexdigest(), pages=pages, date_method="all parsed dispatch timestamps",
                response_count=total, report_status="contains dispatch records"), rows


def collect(manifest, urls, download=None, covered=(), reviewed=(), expected=None):
    """Return valid new reports, and the ones that need review as (name, reason).

    expected maps guessed URLs to the date in their filename.
    """
    known = {unquote(m["source_url"]): m["sha256"] for m in manifest}
    hashes = {m["sha256"] for m in manifest}
    published = intake.published_days(manifest, covered)
    additions, aside, unreachable = [], [], 0
    # Read an original before its -vN revision, whatever order the listing uses.
    for url in sorted(urls, key=lambda u: intake.version(unquote(u))):
        source = unquote(url)
        short = source.removeprefix(intake.FOLDER)
        name = "reports/" + short
        if source not in known and intake.superseded(name, published):
            print(f"Skipped {short}: a later revision is published")
            continue
        try:
            if unreachable == 3:
                raise ValueError("Not downloaded after repeated connection errors")
            try:
                body = (download or fetch)(url)
                unreachable = 0
            except HTTPError as error:
                error.close()
                raise ValueError(f"Download failed ({error.code})") from None
            except (OSError, HTTPException) as error:
                unreachable += 1
                raise ValueError(f"Download failed ({type(error).__name__})") from None
            digest = hashlib.sha256(body).hexdigest()
            if known.get(source, digest) != digest:
                raise ValueError("Published report changed")
            if digest in hashes:
                if expected:
                    raise ValueError("Identical to another report")
                continue
            meta, rows = read_report(url, name, body)
            day, _ = intake.check_report(meta, rows, intake.utc_today())
            if expected and meta["report_date"] != expected[url]:
                raise ValueError(f"The filename does not match its dispatch date, {day}")
            intake.check_overlap(name, day, published, reviewed)
            path = extract.DATA / name
            if path.exists() and path.read_bytes() != body:
                raise ValueError("Local conflict")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        except ValueError as error:
            # Messages from these checks never quote a row.
            aside.append((short, str(error)))
        except Exception as error:
            aside.append((short, f"Unreadable report ({type(error).__name__})"))
        else:
            additions.append((meta, rows))
            published[name] = {day}
            hashes.add(digest)
    return sorted(additions, key=lambda pair: pair[0]["report_date"]), aside


def main():
    listing = Listing()
    listing.feed(fetch(INDEX).decode("utf8"))
    rejected = [(link, "Unexpected report link, not downloaded") for link in sorted(listing.rejected)]
    if not listing.urls:
        intake.set_aside(rejected)
        raise ValueError("No report links found. Check the county listing.")
    ingest(listing.urls, aside=rejected)


def ingest(urls, download=None, expected=None, aside=()):
    """Add valid reports and flag the rest, including any the caller already set aside."""
    with MANIFEST.open(encoding="utf8", newline="") as f:
        manifest = list(csv.DictReader(f))
    folder = os.environ.get("ONEIDA_TRANSFER")
    raw, log = extract.OUT / "raw_records.csv", extract.OUT / "extraction_log.csv"
    for m in ([] if folder else manifest):
        path = extract.DATA / m["file"]
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != m["sha256"]:
            raise ValueError(f"Missing or changed archive input: {m['file']}")
    additions, problems = collect(manifest, urls, download, covered_dates() if folder or raw.exists() else (),
                                  intake.reviewed_dates(os.environ.get("REVIEWED_DATES")), expected)
    problems = [*aside, *problems]
    intake.set_aside(problems)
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
    print(json.dumps({"listed": len(urls), "new_dispatches_by_date": summary, "set_aside": len(problems)}))
    return additions


if __name__ == "__main__":
    main()
