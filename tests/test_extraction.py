"""Regression for the recovered report with a headerless continuation page."""
import importlib.util
from pathlib import Path
import unittest
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "Oneida_County_911_Reports/reports/2025/01/3067152492444976115_Oneida-County-web-daily-blotter_867.pdf"
spec = importlib.util.spec_from_file_location("extract_raw", ROOT / "extract_raw.py")
extract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(extract)


class ExtractionRegressionTests(unittest.TestCase):
    def test_manifest_mismatch_fails_before_replacing_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data, out = root / "inputs", root / "output"
            data.mkdir()
            out.mkdir()
            (root / "sources").mkdir()
            header = "file,sha256\n"
            (data / "manifest.csv").write_text(header + "daily.pdf,abc\n", encoding="utf-8")
            (root / "sources/report_manifest.csv").write_text(header + "daily.pdf,abc\nmonthly.pdf,def\n", encoding="utf-8")
            artifact = out / "raw_records.csv"
            artifact.write_text("existing output", encoding="utf-8")
            with patch.multiple(extract, ROOT=root, DATA=data, OUT=out):
                with self.assertRaisesRegex(ValueError, "manifests differ"):
                    extract.main()
            self.assertEqual(artifact.read_text(encoding="utf-8"), "existing output")

    def test_generated_headerless_continuation(self):
        """Exercise the parser without the county PDF, which archive jobs never restore."""
        def line(page, y, *cells):
            for x, value in zip((20, 110, 228, 334, 494), cells):
                page.insert_text((x, y), value, fontsize=7)

        with tempfile.TemporaryDirectory() as directory, extract.pymupdf.open() as doc:
            first = doc.new_page()
            line(first, 40, "Media Summary Report")
            line(first, 60, "Number of Responses: 3")
            line(first, 90, "Date/Time", "Agency", "Response Type", "Location", "City")
            line(first, 120, "01/05/2025 04:59:00", "TEST FD", "TEST", "TEST ST", "UTICA")
            second = doc.new_page()
            line(second, 40, "01/05/2025 05:00:02", "TEST PD", "TEST", "TEST ST", "UTICA")
            line(second, 60, "01/05/2025 05:01:00", "TEST PD", "TEST", "TEST ST", "ROME")
            path = Path(directory) / "generated.pdf"
            doc.save(path)
            fmt, rows, total, issues = extract.parse_file(path)
        self.assertEqual((fmt, total, issues), ("A", 3, []))
        self.assertEqual([(r["page"], r["city"]) for r in rows], [(1, "UTICA"), (2, "UTICA"), (2, "ROME")])

    def parse(self, *pages):
        """Draw current-layout pages from (y, cells) lines and parse them."""
        with tempfile.TemporaryDirectory() as directory, extract.pymupdf.open() as doc:
            for lines in pages:
                page = doc.new_page()
                for y, *cells in lines:
                    for x, value in zip((20, 108, 182, 254, 326), cells):
                        page.insert_text((x, y), value, fontsize=6)
            path = Path(directory) / "generated.pdf"
            doc.save(path)
            return extract.parse_file(path)

    title = (30, "Oneida County Media Report")
    header = (70, "Date/Time", "Agency", "Incident Type", "Location", "Venue")

    def row(self, y, clock, kind="TEST"):
        return y, f"12/04/2026 {clock}", "TEST FD", kind, "TEST ST", "UTICA"

    def test_row_continuing_over_a_page_break_keeps_its_text_and_needs_review(self):
        fmt, rows, total, issues = self.parse(
            [self.title, (42, "Total Records : 3"), self.header, (100, "Agency: TEST FD (3)"),
             self.row(115, "01:00"), self.row(700, "02:00", "TRAFFIC")],
            [self.header, (90, "", "", "ACCIDENT", "EXTENSION"), self.row(110, "03:00")])
        self.assertEqual((fmt, total, len(rows)), ("B", 3, 3))
        self.assertEqual(rows[1], dict(datetime="12/04/2026 02:00", agency="TEST FD", response_type="TRAFFIC\nACCIDENT",
                                       location="TEST ST\nEXTENSION", city="UTICA", page=1, agency_group="TEST FD"))
        self.assertEqual((rows[2]["page"], rows[2]["response_type"]), (2, "TEST"))
        self.assertEqual(issues, ["page 2: 2 words continued from previous page"])
        *_, issues = self.parse([self.title, (42, "Total Records : 1"), self.header, (90, "", "", "STRAY"), self.row(110, "03:00")])
        self.assertEqual(issues, ["page 1: 1 orphan words before first row"])

    def test_agency_count_mismatch_is_reported(self):
        page = [self.title, (42, "Total Records : 3"), self.header, (100, "Agency: TEST FD (1)"), self.row(115, "01:00"),
                (130, "Agency: TEST PD (3)"), self.row(145, "02:00"), self.row(160, "03:00")]
        fmt, rows, total, issues = self.parse(page)
        self.assertEqual([r["agency_group"] for r in rows], ["TEST FD", "TEST PD", "TEST PD"])
        self.assertEqual((total, issues), (3, ["agency group TEST PD: stated 3 parsed 2"]))

    def test_missing_grand_total_requires_the_last_page(self):
        lines = [self.title, self.header, (100, "Agency: TEST FD (1)"), self.row(115, "01:00")]
        total = (42, "Total Records : 1")
        # A report without a total can end with a page that has only the footer.
        *_, count, issues = self.parse([*lines, (750, "Page 1 of 1")])
        self.assertEqual((count, issues), (1, []))
        *_, issues = self.parse([*lines, (750, "Page 1 of 2")], [(750, "Page 2 of 2")])
        self.assertEqual(issues, ["page 2: no table header"])
        for pages in ([[*lines, (750, "Page 1 of 2")]], [lines], [[*lines, (750, "Page 1 of 2")], [self.header, (750, "Page 2 of 3")]]):
            *_, issues = self.parse(*pages)
            self.assertEqual(len(issues), 1)
            self.assertIn("no grand total", issues[0])
            # The total already proves completeness. The county sometimes omits the last page.
            *_, issues = self.parse([*pages[0], total], *pages[1:])
            self.assertEqual(issues, [])

    @unittest.skipUnless(REPORT.is_file(), "public test report not present; see ARCHIVE.md")
    def test_headerless_continuation_preserves_all_dispatches(self):
        path = REPORT
        fmt, rows, total, issues = extract.parse_file(path)
        self.assertEqual(fmt, "A")
        self.assertEqual(total, 576)
        self.assertEqual(len(rows), total)
        page = [r for r in rows if r["page"] == 3]
        self.assertEqual(len(page), 38)
        self.assertEqual(page[0]["datetime"], "01/05/2025 05:00:02")
        self.assertEqual(page[0]["response_type"], "MVA-PD")
        self.assertEqual(page[0]["city"], "UTICA")
        self.assertEqual(issues, [])


if __name__ == "__main__":
    unittest.main()
