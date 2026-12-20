import sys
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from november import recover


class RecoveryTests(unittest.TestCase):
    def test_not_found_and_batch_bound(self):
        ledger = {}
        def miss(url):
            raise HTTPError(url, 404, "missing", {}, None)
        waits = []
        self.assertFalse(recover(set(), ledger, miss, waits.append))
        self.assertEqual(waits, [20]*6)
        self.assertEqual(len(ledger), 3)
        self.assertTrue(all(r["status"] == "not_found" for r in ledger.values()))
        recover(set(), ledger, miss, waits.append)
        self.assertEqual(len(ledger), 6)

    def test_timeout_keeps_earlier_success_and_stops(self):
        ledger = {}
        def fetch(url):
            if "November-12-" in url:
                return b"%PDF-"
            raise URLError("timeout")
        found = recover(set(), ledger, fetch, lambda _: None)
        self.assertEqual(len(found), 1)
        self.assertEqual(ledger["2026-11-13"]["status"], "retry")
        self.assertEqual(len(ledger), 2)
