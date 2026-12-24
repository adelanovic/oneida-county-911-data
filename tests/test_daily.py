"""Daily ingest fail-closed checks using synthetic examples."""
from datetime import date
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("daily", Path(__file__).resolve().parents[1] / "scripts/daily.py")
daily = importlib.util.module_from_spec(spec)
spec.loader.exec_module(daily)
import transfer  # daily adds the scripts folder to the path


def report(day, count):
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
            line(115 + 14 * i, f"{day} {i:02d}:00", "TEST FD", "TEST", "12 PRIVATE ST", "UTICA")
        return doc.tobytes()


class DailyTests(unittest.TestCase):
    def test_generated_report_reaches_the_archive_job_sealed(self):
        key, context = bytes(range(32)), dict(GITHUB_REPOSITORY="sample/repo", GITHUB_RUN_ID="7")
        body = report("12/04/2026", 24)
        url = daily.HOST + "/assets/911SummaryReports/2026/12/December-4-2026.pdf"
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", context), \
             patch.object(daily.extract, "DATA", Path(tmp) / "reports"), patch("builtins.print"), \
             patch.object(daily, "MANIFEST", Path(tmp) / "manifest.csv"):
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
            self.assertEqual(len(daily.intake.check_additions([[meta, rows]], [], {}, date(2026, 12, 5))), 1)
            with patch.dict("os.environ", GITHUB_RUN_ID="8"), self.assertRaisesRegex(ValueError, "authentication"):
                transfer.receive(folder, key)
            with self.assertRaisesRegex(ValueError, "authentication"):
                transfer.receive(folder, bytes(32))

    def test_date_inside_a_combined_report_is_not_added_twice(self):
        url = daily.HOST + "/assets/911SummaryReports/2026/12/December-4-2026.pdf"
        with tempfile.TemporaryDirectory() as tmp, patch.object(daily.extract, "DATA", Path(tmp)):
            with self.assertRaisesRegex(ValueError, "overlapping date"):
                daily.collect([], [url], lambda _: report("12/04/2026", 2), {"2026-12-04"})

    def test_listing_only_keeps_county_reports(self):
        listing = daily.Listing()
        path = "/assets/911SummaryReports/2026/12/December 4, 2026.pdf"
        for url in [path, path, "https://example.org" + path, "/unrelated.pdf", path + "/../x.pdf"]:
            listing.feed(f'<a href="{url}">PDF</a>')
        self.assertEqual(listing.urls, {daily.HOST + path.replace(" ", "%20")})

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
        self.assertEqual(daily.collect([entry], ["test", "alias"]), [])
        fetch.return_value = b"%PDF-b"
        with self.assertRaisesRegex(ValueError, "changed"):
            daily.collect([entry], ["test"])
