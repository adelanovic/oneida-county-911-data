import sys
import unittest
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
