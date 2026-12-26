import contextlib
from datetime import date, timedelta
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import backfill
import recovery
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

    @patch("builtins.print")
    def test_bad_first_response_goes_on_to_the_next_filename(self, _):
        covered = {"2026-01-01", "2026-01-04"}
        for first, result in [(b"html", "not_pdf"), (ValueError("Unexpected redirect"), "rejected"),
                              (ValueError("Oversized county response"), "rejected")]:
            for second in (b"%PDF-", None):
                def fetch(url):
                    body = first if "-2-" in url or "-3-" in url else second
                    if body is None:
                        raise HTTPError(url, 404, "missing", {}, None)
                    if isinstance(body, Exception):
                        raise body
                    return body

                ledger = {}
                found = recover(covered, ledger, fetch, lambda _: None)
                self.assertEqual([day for day, _ in found.values()], ["2026-01-02", "2026-01-03"] if second else [])
                for day, record in ledger.items():
                    self.assertEqual((record["status"], list(record["results"].values())), ("retry", [result, 200 if second else 404]))
                recovery.daily.intake.check_ledger({}, ledger, set())

    def test_month_end_reports_can_be_in_the_next_folder(self):
        def folders(day):
            return [url.split("/911SummaryReports/")[1][:7] for url in backfill.candidates(day)]

        for day, own, following in [(date(2026, 2, 28), "2026/02", "2026/03"), (date(2026, 2, 27), "2026/02", "2026/03"),
                                    (date(2026, 2, 26), "2026/02", "2026/03"), (date(2028, 2, 29), "2028/02", "2028/03"),
                                    (date(2026, 12, 31), "2026/12", "2027/01")]:
            self.assertEqual(folders(day), [own] * 2 + [following] * 2)
        for day in (date(2026, 2, 25), date(2026, 12, 28), date(2027, 1, 1)):
            self.assertEqual(folders(day), [f"{day:%Y/%m}"] * 2)
        covered = {(date(2026, 12, 1) + timedelta(days=i)).isoformat() for i in range(-334, 40)} - {"2026-12-31"}

        def fetch(url):
            if "/2027/01/December-31-2026.pdf" in url:
                return b"%PDF-"
            raise HTTPError(url, 404, "missing", {}, None)

        ledger, waits = {}, []
        found = recover(covered, ledger, fetch, waits.append)
        self.assertEqual([day for day, _ in found.values()], ["2026-12-31"])
        self.assertEqual(waits, [20] * 3)
        recovery.daily.intake.check_ledger({}, ledger, set())

    def test_reviewed_dates_are_checked_first(self):
        ledger = {"2026-03-09": dict(status="retry", attempts=9, checked="2026-12-01", results={})}
        found = recover({"2026-12-17"}, ledger, lambda url: b"%PDF-", lambda _: None, reviewed={date(2026, 3, 9)})
        self.assertEqual([day for day, _ in found.values()][0], "2026-03-09")
        self.assertEqual(ledger["2026-03-09"]["attempts"], 10)


class RecoveryJobTests(unittest.TestCase):
    """Run the whole script, with generated reports in place of the county site."""

    def run_job(self, fetch, ledger):
        from test_daily import checkout, sent
        with checkout() as (root, shown), patch.object(recovery, "LEDGER", root / "recovery.json"), \
             patch.object(recovery.daily.extract, "DATA", root / "reports"), \
             patch.object(recovery.daily, "MANIFEST", root / "manifest.csv"), \
             patch.object(recovery.daily, "covered_dates", lambda: {"2026-01-01", "2026-01-05"}), \
             patch.object(recover, "__defaults__", (fetch, lambda _: None, *recover.__defaults__[2:])):
            recovery.LEDGER.write_text(json.dumps(ledger))
            with contextlib.suppress(OSError):
                recovery.main()
            return (json.loads(recovery.LEDGER.read_text()), shown.getvalue(),
                    sent(root) if (root / "transfer").exists() else None,
                    (root / "result.txt").read_text() if (root / "result.txt").exists() else "")

    def test_good_report_survives_bad_ones_and_every_attempt_is_saved(self):
        from test_daily import report
        ledger = {"2026-01-02": dict(status="retry", attempts=4, checked="2026-01-05", results={})}
        # January 2 is damaged, January 3 is valid and January 4 contains January 3.
        bodies = {"2-2026": b"%PDF-damaged", "3-2026": report("01/03/2026", 3), "4-2026": report("01/03/2026", 4)}
        result, shown, dates, flag = self.run_job(lambda url: bodies[url.split("January-")[1][:6]], ledger)
        self.assertEqual(dates, ["2026-01-03"])
        self.assertEqual({day: (r["status"], r["attempts"]) for day, r in result.items()},
                         {"2026-01-02": ("retry", 5), "2026-01-03": ("validated", 1), "2026-01-04": ("retry", 1)})
        self.assertEqual(flag, "set_aside=2\n")
        self.assertEqual(shown.count("::warning::Set aside 2026/01/January-"), 2)
        recovery.daily.intake.check_ledger(ledger, result, {"2026-01-03"})

    def test_identical_guesses_are_not_silently_dropped(self):
        from test_daily import report
        result, _, dates, flag = self.run_job(lambda url: report("01/03/2026", 3), {})
        self.assertEqual((dates, flag), (["2026-01-03"], "set_aside=2\n"))
        self.assertEqual([r["status"] for r in result.values()], ["retry", "validated", "retry"])

    def test_ledger_is_saved_when_the_job_fails(self):
        with patch.object(recovery.daily, "ingest", side_effect=OSError("disk")):
            result, *_ = self.run_job(lambda url: b"%PDF-", {})
        recovery.daily.intake.check_ledger({}, result, set())
        self.assertEqual({r["status"] for r in result.values()}, {"retry"})
