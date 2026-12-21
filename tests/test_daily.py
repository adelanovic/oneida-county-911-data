"""Daily ingest fail-closed checks using synthetic examples."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("daily", Path(__file__).resolve().parents[1] / "scripts/daily.py")
daily = importlib.util.module_from_spec(spec)
spec.loader.exec_module(daily)


class DailyTests(unittest.TestCase):
    @patch.dict("os.environ", ONEIDA_RESTORED="1")
    def test_restored_daily_import(self):
        from scripts import snapshot
        with patch.object(snapshot, "STATE") as state:
            state.is_file.return_value = False
            with self.assertRaisesRegex(ValueError, "verified snapshot"):
                daily.ingest([])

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
