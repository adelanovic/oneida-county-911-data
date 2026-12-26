"""Daily ingest fail-closed checks using synthetic examples."""
import contextlib
from datetime import date
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

spec = importlib.util.spec_from_file_location("daily", Path(__file__).resolve().parents[1] / "scripts/daily.py")
daily = importlib.util.module_from_spec(spec)
spec.loader.exec_module(daily)
import backfill  # daily adds the scripts folder to the path
import transfer


FOLDER = daily.intake.FOLDER


def report(day, count, street="12 PRIVATE ST"):
    """Draw a small report in the current county layout."""
    with daily.extract.pymupdf.open() as doc:
        page = doc.new_page()

        def line(y, *cells):
            for x, value in zip((20, 108, 182, 254, 326), cells):
                page.insert_text((x, y), value, fontsize=6)

        line(30, "Oneida County Media Report")
        line(42, f"Total Records : {count}")
        line(70, "Date/Time", "Agency", "Incident Type", "Location", "Venue")
        line(100, f"Agency: TEST FD ({count})")
        for i in range(count):
            line(115 + 14 * i, f"{day} {i:02d}:00", "TEST FD", "TEST", street, "UTICA")
        return doc.tobytes()


@contextlib.contextmanager
def checkout(*entries, today=date(2027, 1, 2), reviewed=""):
    """Run the report job in a disposable folder and collect its output."""
    with tempfile.TemporaryDirectory() as tmp:
        root, shown = Path(tmp), io.StringIO()
        env = dict(GITHUB_REPOSITORY="sample/repo", GITHUB_RUN_ID="7", GITHUB_OUTPUT=str(root / "result.txt"),
                   ONEIDA_COVERED='["2026-12-01"]', ONEIDA_TRANSFER=str(root / "transfer"), REVIEWED_DATES=reviewed)
        with patch.dict("os.environ", env), patch.object(daily.extract, "DATA", root / "reports"), \
             patch.object(daily, "MANIFEST", root / "manifest.csv"), contextlib.redirect_stdout(shown), \
             patch.object(daily.intake, "utc_today", lambda: today):
            daily.MANIFEST.write_text(",".join(daily.intake.META) + "\n")
            os.environ["ONEIDA_TRANSFER_KEY"] = transfer.public_key(bytes(32), transfer.run_context())
            yield root, shown


def sent(root):
    data = (root / "transfer" / transfer.SEALED).read_bytes()
    return [meta["report_date"] for meta, _ in transfer.unseal(data, bytes(32), transfer.run_context())]


def published(name, day, sha256="0" * 64):
    return dict(report_date=day, file="reports/" + name, source_url=FOLDER + name, sha256=sha256)


class DailyTests(unittest.TestCase):
    def check(self, manifest, reports, covered=(), reviewed=(), expected=None):
        """Collect {name: body or error} and return the accepted names and the reasons for the rest."""
        def download(url):
            body = reports[daily.unquote(url).removeprefix(FOLDER)]
            if isinstance(body, Exception):
                raise body
            return body

        with checkout():
            additions, aside = daily.collect(manifest, [FOLDER + daily.quote(name) for name in reports], download,
                                             covered, reviewed, expected)
        return [m["file"].removeprefix("reports/") for m, _ in additions], dict(aside)

    def test_one_problem_report_does_not_block_the_others(self):
        good = "2026/12/December-9-2026.pdf"
        reports = {
            "2026/12/December-2-2026.pdf": report("12/02/2026", 3),   # published with other bytes
            "2026/12/December-3-2026.pdf": report("12/03/2026", 3),   # inside a combined report
            "2026/12/December-4-2026.pdf": b"%PDF-1.4 damaged",
            "2026/12/December-5-2026.pdf": b"<html>",
            "2026/12/December-6-2026.pdf": ValueError("Unexpected redirect"),
            "2026/12/December-7-2026.pdf": HTTPError("x", 503, "busy", {}, None),
            "2026/12/December-8-2026.pdf": report("12/08/2027", 3),   # county typing error, in the future
            good: report("12/09/2026", 3),
            "2026/12/December-10-2026.pdf": report("12/10/2026", 3).replace(b"%PDF-", b"%PDF_", 1),
            "2026/12/December-11-2026.pdf": report("12/11/2026", 3, "." * 201)}
        accepted, aside = self.check([published("2026/12/December-2-2026.pdf", "2026-12-02")], reports, {"2026-12-03"})
        self.assertEqual(accepted, [good])
        self.assertEqual(set(aside), set(reports) - {good})
        for day, reason in [(2, "report changed"), (3, "overlapping"), (4, "Unreadable"), (5, "Expected PDF"),
                            (6, "redirect"), (7, "503"), (8, "outside the archive"), (11, "Unexpected text")]:
            self.assertIn(reason, aside[f"2026/12/December-{day}-2026.pdf"])

    def test_repeated_connection_errors_stop_the_downloads(self):
        calls = []

        def download(url):
            calls.append(url)
            if len(calls) == 1:
                return report("12/02/2026", 3)
            raise URLError("timeout")

        with checkout():
            additions, aside = daily.collect([], [f"{FOLDER}2026/12/December-{d}-2026.pdf" for d in range(2, 10)], download)
        self.assertEqual((len(additions), len(aside), len(calls)), (1, 7, 4))

    def test_warnings_and_flag_accompany_the_sealed_reports(self):
        link = "/assets/911SummaryReports/2026/12/Dec%0A::error::%3Cx%3E.pdf"
        page = "".join(f'<a href="{x}">PDF</a>' for x in [link, f"{FOLDER}2026/12/December-4-2026.pdf",
                                                         f"{FOLDER}2026/12/December-5-2026.pdf"])
        bodies = {daily.INDEX: page.encode(), f"{FOLDER}2026/12/December-4-2026.pdf": report("12/04/2026", 3),
                  f"{FOLDER}2026/12/December-5-2026.pdf": report("99/99/2026", 3)}
        with checkout() as (root, shown), patch.object(daily, "fetch", bodies.__getitem__):
            daily.main()
            self.assertEqual(sent(root), ["2026-12-04"])
            self.assertEqual((root / "result.txt").read_text(), "set_aside=2\n")
        warnings = [line for line in shown.getvalue().splitlines() if "::" in line]
        self.assertEqual(len(warnings), 2)
        self.assertTrue(all(line.startswith("::warning::Set aside ") for line in warnings))
        self.assertIn("2026/12/December-5-2026.pdf: Unexpected dispatch timestamp", shown.getvalue())
        self.assertNotRegex(shown.getvalue(), "PRIVATE|99/99")

    def test_unusable_listing_still_fails(self):
        for body in (b"", b'<a href="/assets/911SummaryReports/2026/12/b%C3%A9.pdf">PDF</a>'):
            with checkout() as (root, _), patch.object(daily, "fetch", return_value=body), \
                 self.assertRaisesRegex(ValueError, "No report links"):
                daily.main()
        with checkout(), patch.object(daily, "fetch", side_effect=URLError("offline")), self.assertRaises(URLError):
            daily.main()

    def test_revision_replaces_a_report_only_after_review(self):
        name, day = "2026/12/December-4-2026-v2.pdf", date(2026, 12, 4)
        first, second = (published(f"2026/12/December-4-2026{v}.pdf", "2026-12-04", "1" * 64) for v in ("", "-v2"))
        body = report("12/04/2026", 4)
        accepted, aside = self.check([first], {name: body}, {"2026-12-04"})
        self.assertEqual(accepted, [])
        self.assertIn("reviewed_dates", aside[name])
        self.assertEqual(self.check([first], {name: body}, {"2026-12-04"}, {day}), ([name], {}))
        # Not a later revision of the only report for that date.
        for manifest, new, text in [
                ([second], name.replace("v2", "v1"), body), ([first], "2026/12/Dec-4-2026-v2.pdf", body),
                ([first], name.replace("/12/", "/11/"), body), ([first], name.replace("v2", "V2"), body),
                ([first, published("2026/12/December-4-2026-copy.pdf", "2026-12-04")], name, body),
                ([first], name, report("12/05/2026", 4))]:
            with self.subTest(new=new):
                accepted, aside = self.check(manifest, {new: text}, {"2026-12-04"}, {day, date(2026, 12, 5)})
                self.assertEqual(accepted, [])
                self.assertNotIn("reviewed_dates", "".join(aside.values()))
        # The dataset would drop an older revision, so listing one later needs no review.
        self.assertEqual(self.check([second], {"2026/12/December-4-2026.pdf": body}, {"2026-12-04"}), ([], {}))

    def test_original_is_read_before_its_revision(self):
        names = ["2026/12/December-4-2026-v2.pdf", "2026/12/December-4-2026.pdf"]
        reports = {name: report("12/04/2026", 3 + i) for i, name in enumerate(names)}
        accepted, aside = self.check([], reports)
        self.assertEqual((accepted, list(aside)), (names[1:], names[:1]))
        self.assertEqual(self.check([], reports, (), {date(2026, 12, 4)}), (names[::-1], {}))

    def test_reviewed_dates_reach_the_report_job(self):
        name = "2026/12/December-4-2026-v2.pdf"
        for reviewed, dates in [("", []), ("2026-12-04", ["2026-12-04"])]:
            with checkout(reviewed=reviewed) as (root, _):
                with daily.MANIFEST.open("a") as stream:
                    stream.write(f"2026-12-04,reports/{name.replace('-v2', '')},,1,{'1' * 64},1,test,1,contains dispatch records\n")
                daily.ingest([FOLDER + name], lambda _: report("12/04/2026", 3))
                self.assertEqual(sent(root), dates)

    def test_guessed_filename_must_match_its_date(self):
        # The wrong first report must not take the date of the right second one.
        names = ["2026/07/July-15-2026.pdf", "2026/12/December-4-2026.pdf"]
        expected = {FOLDER + n: d for n, d in zip(names, ["2026-07-15", "2026-12-04"])}
        accepted, aside = self.check([], {names[0]: report("12/04/2026", 3), names[1]: report("12/04/2026", 4)}, expected=expected)
        self.assertEqual((accepted, list(aside)), (names[1:], names[:1]))

    def test_new_year_reports_are_added_together(self):
        names = ["2027/01/December-31-2026.pdf", "2027/01/January-1-2027.pdf"]
        reports = dict(zip(names, [report("12/31/2026", 3), report("01/01/2027", 3)]))
        self.assertEqual(self.check([], reports), (names, {}))

    def test_backfill_continues_after_one_bad_date(self):
        bodies = {"2026/10/October-1-2026.pdf": b"<html>", "2026/10/October-2-2026.pdf": report("10/02/2026", 3),
                  "2026/11/October-31-2026.pdf": report("10/31/2026", 3)}

        def fetch(url):
            name = daily.unquote(url).removeprefix(FOLDER)
            if name not in bodies:
                raise HTTPError(url, 404, "missing", {}, None)
            return bodies[name]

        with checkout() as (root, shown), patch.object(backfill, "daily", daily), patch.object(daily, "fetch", fetch), \
             patch.object(backfill, "CACHE", root / "cache"), patch.object(backfill.time, "sleep"), \
             patch.object(backfill.sys, "argv", ["backfill.py", "2026-10-01", "2026-10-31", "--apply"]):
            backfill.main()
            self.assertEqual(sent(root), ["2026-10-02", "2026-10-31"])
            self.assertEqual((root / "result.txt").read_text(), "set_aside=1\n")
        self.assertIn("::warning::Set aside 2026-10-01: Expected PDF", shown.getvalue())

    def test_generated_report_reaches_the_archive_job_sealed(self):
        key, context = bytes(range(32)), dict(GITHUB_REPOSITORY="sample/repo", GITHUB_RUN_ID="7")
        body = report("12/04/2026", 24)
        url = daily.HOST + "/assets/911SummaryReports/2026/12/December-4-2026.pdf"
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", context), \
             patch.object(daily.extract, "DATA", Path(tmp) / "reports"), patch("builtins.print"), \
             patch.object(daily, "MANIFEST", Path(tmp) / "manifest.csv"), \
             patch.object(daily.intake, "utc_today", lambda: date(2026, 12, 5)):
            daily.MANIFEST.write_text(",".join(daily.intake.META) + "\n")
            folder = Path(tmp) / "transfer"
            with patch.dict("os.environ", ONEIDA_COVERED='["2026-12-03"]', ONEIDA_TRANSFER=str(folder),
                            ONEIDA_TRANSFER_KEY=transfer.public_key(key, transfer.run_context())):
                before = daily.MANIFEST.read_bytes()
                daily.ingest([url], lambda _: body)
                transfer.finish(folder)
                self.assertEqual(daily.MANIFEST.read_bytes(), before)
            for path in folder.iterdir():
                self.assertNotIn(b"PRIVATE", path.read_bytes())
            [[meta, rows]], _ = transfer.receive(folder, key)
            self.assertEqual((meta["report_date"], meta["response_count"]), ("2026-12-04", 24))
            self.assertEqual(rows[5], dict(datetime="12/04/2026 05:00", agency="TEST FD", response_type="TEST",
                                           location="12 PRIVATE ST", city="UTICA", page=1, agency_group="TEST FD"))
            self.assertEqual(len(daily.intake.check_additions([[meta, rows]], [], {}, date(2026, 12, 5))[0]), 1)
            with patch.dict("os.environ", GITHUB_RUN_ID="8"), self.assertRaisesRegex(ValueError, "authentication"):
                transfer.receive(folder, key)
            with self.assertRaisesRegex(ValueError, "authentication"):
                transfer.receive(folder, bytes(32))

    def test_date_inside_a_combined_report_is_not_added_twice(self):
        name = "2026/12/December-4-2026.pdf"
        accepted, aside = self.check([], {name: report("12/04/2026", 2)}, {"2026-12-04"}, {date(2026, 12, 4)})
        self.assertEqual(accepted, [])
        self.assertIn("overlapping", aside[name])

    def test_listing_only_keeps_county_reports(self):
        listing = daily.Listing()
        path = "/assets/911SummaryReports/2026/12/December 4, 2026.pdf"
        for url in [path, path, "https://example.org" + path, "/unrelated.pdf", path + "/../x.pdf"]:
            listing.feed(f'<a href="{url}">PDF</a>')
        self.assertEqual(listing.urls, {daily.HOST + path.replace(" ", "%20")})

    def test_listing_normalizes_the_host_and_flags_other_report_links(self):
        path = "/assets/911SummaryReports/2026/12/December-4-2026.pdf"
        listing = daily.Listing()
        for host in ("http://oneidacountyny.gov", "https://www.oneidacountyny.gov", "http://WWW.oneidacountyny.gov"):
            listing.feed(f'<a href="{host + path}">PDF</a><a href="{host + path}?v=2">PDF</a>')
        self.assertEqual((listing.urls, listing.rejected), ({daily.HOST + path}, set()))
        rejected = ["https://example.org" + path, "https://oneidacountyny.gov.example.org" + path,
                    "https://oneidacountyny.gov:8443" + path, "https://user@oneidacountyny.gov" + path,
                    "ftp://oneidacountyny.gov" + path, "https://[bad" + path, path + "/../x.pdf",
                    path.replace("/12/", "/December/"), path.replace("December", "D\u00e9cembre"), path.replace(".pdf", "&amp;.PDF")]
        for url in [*rejected, "/unrelated.pdf", "/assets/911SummaryReports/", "https://[bad"]:
            listing.feed(f'<a href="{url}">PDF</a>')
        self.assertEqual(listing.urls, {daily.HOST + path})
        self.assertEqual(listing.rejected, {url.replace("&amp;", "&") for url in rejected})

    def test_new_year_listing_and_dispatch(self):
        listing = daily.Listing()
        path = "/assets/911SummaryReports/2027/01/January-1-2027.pdf"
        listing.feed(f'<a href="{path}">PDF</a>')
        self.assertEqual(listing.urls, {daily.HOST + path})
        row = dict(datetime="01/01/2027 00:01", agency="TEST", response_type="TEST")
        self.assertEqual(daily.validate([row], 1, []), "2027-01-01")

    def test_content_date_and_validation(self):
        row = dict(datetime="12/04/2026 14:50", response_type="TEST", agency="TEST")
        self.assertEqual(daily.validate([row], 1, []), "2026-12-04")
        for rows, total, issues in [([], 0, []), ([row], 2, []), ([row], 1, ["bad"]),
                                    ([row, dict(row, datetime="12/05/2026 01:30")], 2, []),
                                    ([dict(row, agency="")], 1, [])]:
            with self.assertRaises(ValueError):
                daily.validate(rows, total, issues)

    @patch.object(daily, "fetch", return_value=b"%PDF-a")
    def test_hash_deduplication_and_revisions(self, fetch):
        entry = {"source_url": "test", "sha256": daily.hashlib.sha256(b"%PDF-a").hexdigest(),
                 "report_date": "2026-12-04"}
        entry["file"] = "test"
        self.assertEqual(daily.collect([entry], ["test", "alias"]), ([], []))
        fetch.return_value = b"%PDF-b"
        self.assertEqual(daily.collect([entry], ["test"], reviewed={date(2026, 12, 4)}),
                         ([], [("test", "Published report changed")]))
