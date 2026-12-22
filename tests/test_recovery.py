from datetime import date, timedelta
import sys
import unittest
from unittest.mock import patch
from pathlib import Path
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from recovery import recover


class RecoveryTests(unittest.TestCase):
    def test_not_found_and_batch_bound(self):
        ledger = {}
        def miss(url):
            raise HTTPError(url, 404, "missing", {}, None)
        waits = []
        self.assertFalse(recover({"2026-12-17"}, ledger, miss, waits.append))
        self.assertEqual(waits, [20]*6)
        self.assertEqual(len(ledger), 3)
        self.assertTrue(all(r["status"] == "not_found" for r in ledger.values()))
        recover({"2026-12-17"}, ledger, miss, waits.append)
        self.assertEqual(len(ledger), 6)

    def test_covered_and_unpublished_dates_are_skipped(self):
        ledger = {}
        recover({"2026-01-01", "2026-01-03"}, ledger, lambda url: b"%PDF-", lambda _: None)
        self.assertEqual(list(ledger), ["2026-01-02"])

    def test_unchecked_months_and_previous_results(self):
        ledger = {"2026-05-15": {"status": "not_found"}}
        found = recover({"2026-06-15", "2026-12-17"}, ledger, lambda url: b"%PDF-", lambda _: None)
        self.assertEqual([d for d, _ in found.values()], ["2026-07-15", "2026-01-01", "2026-02-01"])

    def test_timeout_keeps_earlier_success_and_stops(self):
        ledger = {}
        def fetch(url):
            if "May-15-" in url:
                return b"%PDF-"
            raise URLError("timeout")
        found = recover({"2026-12-17"}, ledger, fetch, lambda _: None)
        self.assertEqual(len(found), 1)
        self.assertEqual(ledger["2026-06-15"]["status"], "retry")
        self.assertEqual(len(ledger), 2)

    def test_new_year_and_leap_day_preserve_prior_history(self):
        start = date(2026, 1, 1)
        end = date(2028, 3, 1)
        covered = {(start + timedelta(days=i)).isoformat()
                   for i in range((end - start).days + 1)}
        covered -= {"2026-12-31", "2027-01-01", "2028-02-29"}
        ledger = {"2026-12-31": {"status": "not_found"}}
        result = recover(covered, ledger, lambda url: b"%PDF-", lambda _: None)
        self.assertEqual({day for day, _ in result.values()}, {"2027-01-01", "2028-02-29"})
        self.assertTrue(any("/2027/01/January-1-2027.pdf" in url for url in result))
        self.assertEqual(ledger["2026-12-31"]["status"], "not_found")

    @patch("builtins.print")
    def test_temporary_missing_report_and_invalid_body(self, warning):
        ledger = {"2026-01-02": {"status":"not_found", "checked":"2026-01-01"}}
        covered = {"2026-01-01","2026-01-04"}
        result = recover(covered, ledger, lambda _: b"html", lambda _: None, date(2026,1,30))
        self.assertFalse(result)
        self.assertEqual(ledger["2026-01-03"]["status"], "retry")
        self.assertEqual(ledger["2026-01-02"]["status"], "not_found")
        result = recover(covered, ledger, lambda url: b"%PDF-" if "-2-" in url else b"html",
                         lambda _: None, date(2026,1,31))
        self.assertEqual([day for day, _ in result.values()], ["2026-01-02"])
        self.assertEqual(ledger["2026-01-03"]["attempts"], 2)
        self.assertIn("::warning::Non-PDF response", warning.call_args.args[0])
