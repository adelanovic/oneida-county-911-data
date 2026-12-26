import csv
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import rehearse_new_year


class RehearseNewYear(unittest.TestCase):
    def test_newest_report_is_copied_to_january_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "extraction_log.csv").write_text(
                "source_file,report_date,report_format,pages,stated_total,parsed_rows,count_match,issues\n"
                "reports/old.pdf,2026-12-22,B,1,1,1,True,\nreports/new.pdf,2026-12-23,B,1,2,2,True,\n"
                "reports/empty.pdf,2026-12-24,B,1,0,0,True,\n")
            (folder / "raw_records.csv").write_text(
                "source_file,report_date,report_format,page,row_in_file,agency_group,datetime,agency,response_type,location,city\n"
                "reports/old.pdf,2026-12-22,B,1,1,,12/22/2026 01:00,A,T,,\n"
                'reports/new.pdf,2026-12-23,B,1,1,,"12/23/2026\n00:05",A,T,MAIN ST,ROME\n'
                "reports/new.pdf,2026-12-23,B,1,2,,12/23/2026 23:59,A,T,,\n")
            day, count = rehearse_new_year.rehearse(folder)
            self.assertEqual((day.isoformat(), count), ("2027-01-01", 2))
            with (folder / "raw_records.csv").open(newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual([r["datetime"] for r in rows[-2:]], ["01/01/2027 00:05", "01/01/2027 23:59"])
            self.assertEqual({r["source_file"] for r in rows[-2:]}, {"reports/2027/01/January-1-2027.pdf"})
            self.assertEqual((len(rows), rows[-2]["location"]), (5, "MAIN ST"))


if __name__ == "__main__":
    unittest.main()
