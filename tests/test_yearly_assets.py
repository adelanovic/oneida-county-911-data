import base64
import runpy
import unittest
from pathlib import Path

builder = runpy.run_path(str(Path(__file__).resolve().parents[1] / "geo/make_map_page.py"))


def encode(days, ids, hours):
    records = {}
    for key, width in builder["WIDTHS"].items():
        values = ids if key in "tacu" else days if key == "d" else hours if key == "h" else [0] * len(days)
        records[key] = base64.b64encode(b"".join(v.to_bytes(width, "little") for v in values))
    data = dict(records=records, total=len(days), dates=["2026-12-31", "2027-01-01"])
    return list(builder["yearly_records"](data))


class YearlyAssets(unittest.TestCase):
    def test_frequency_changes_and_rollover_keep_previous_bytes(self):
        before = encode([0, 0], [1, 0], [5, 6])
        after = encode([0, 0, 1], [0, 1, 1], [5, 6, 7])
        self.assertEqual([p[0] for p in after], [2026, 2027])
        self.assertEqual(before[0][1], after[0][1])
        self.assertNotEqual(before[0][2], after[0][2])
        corrected = encode([0, 0, 1], [0, 1, 1], [5, 6, 8])
        self.assertEqual(after[0], corrected[0])
        self.assertNotEqual(after[1][1], corrected[1][1])
