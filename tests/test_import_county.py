"""Import a made-up encrypted county batch into a disposable extraction."""
import contextlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import import_county
import intake
import snapshot


def report(day, count=2):
    """One county-supplied report without a public URL. day is MM/DD/YYYY."""
    month, number, year = day.split("/")
    meta = dict(report_date=f"{year}-{month}-{number}", file=f"reports/{year}/{month}/sample-{number}.pdf", source_url="",
                bytes=1000, sha256=f"{int(number):064x}", pages=1, date_method="test", response_count=count,
                report_status="contains dispatch records")
    row = dict(agency="Sample Agency", response_type="FIGHT", location="SAMPLE ST", city="UTICA", page=1,
               agency_group="Sample Agency")
    return [meta, [dict(row, datetime=f"{day}\n10:{i:02d}") for i in range(count)]]


def contents(paths):
    return {k: p.read_bytes() for k, p in paths.items()}


@contextlib.contextmanager
def extraction(additions, key=None):
    """A folder holding one imported report and an encrypted batch waiting to be imported."""
    secret = os.urandom(32)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        paths = {k: root / getattr(snapshot, k).name for k in ("RAW", "LOG", "MANIFEST")}
        for name, header in [("RAW", ["source_file", "report_date", "report_format", "page", "row_in_file", "agency_group", *intake.FIELDS]),
                             ("LOG", ["source_file", "report_date", "report_format", "pages", "stated_total", "parsed_rows",
                                      "count_match", "issues"]), ("MANIFEST", intake.META)]:
            paths[name].write_text(",".join(header) + "\n", newline="")
        intake.append_cache(paths["RAW"], paths["LOG"], [], [report("03/01/2024")])
        intake.append_manifest(paths["MANIFEST"], [report("03/01/2024")])
        nonce = os.urandom(12)
        (root / "county-update.bin").write_bytes(nonce + AESGCM(secret).encrypt(
            nonce, zlib.compress(json.dumps(additions).encode()), b"oneida-supplement"))
        with patch.multiple(snapshot, ARCHIVE=root, **paths), patch("builtins.print"), \
                patch.dict(os.environ, SUPPLEMENT_KEY=(key or secret).hex()):
            yield paths


class ImportCountyTests(unittest.TestCase):
    def assert_rejected(self, paths, error, message=""):
        before = contents(paths)
        with self.assertRaisesRegex(error, message):
            import_county.main()
        self.assertEqual(contents(paths), before)

    def test_batch_joins_extraction_log_and_manifest_once(self):
        batch = [report("03/02/2024"), report("03/03/2024", 3)]
        with extraction(batch) as paths:
            before = contents(paths)
            import_county.main()
            for name, data in contents(paths).items():
                self.assertTrue(data.startswith(before[name]), name)
            raw = snapshot.rows(paths["RAW"])
            self.assertEqual([r["datetime"] for r in raw[2:]], [r["datetime"] for _, rows in batch for r in rows])
            self.assertEqual([r["row_in_file"] for r in raw[2:]], ["1", "2", "1", "2", "3"])
            self.assertEqual({r["report_format"] for r in raw}, {"B"})
            files = [report("03/01/2024")[0]["file"], *(m["file"] for m, _ in batch)]
            self.assertEqual([r["source_file"] for r in snapshot.rows(paths["LOG"])], files)
            self.assertEqual([r["file"] for r in snapshot.rows(paths["MANIFEST"])], files)
            self.assert_rejected(paths, ValueError, "already imported")

    def test_unsafe_batches_leave_every_file_unchanged(self):
        good, overlap, existing, short = (report(d) for d in ["03/02/2024", "03/02/2024", "03/04/2024", "03/03/2024"])
        overlap[0].update(file="reports/2024/03/other.pdf", sha256="f" * 64)
        existing[1][0]["datetime"] = "03/01/2024\n10:00"
        short[1].pop()
        for batch, message in [([good, overlap], "Overlapping"), ([good, existing], "Overlapping"),
                               ([good, short], "Incomplete"), ([good, good], "already imported")]:
            with extraction(batch) as paths:
                self.assert_rejected(paths, ValueError, message)
        with extraction([good], key=os.urandom(32)) as paths:
            self.assert_rejected(paths, InvalidTag)

    def test_historical_cache_mismatch_is_rejected(self):
        with extraction([report("03/02/2024")]) as paths:
            lines = paths["RAW"].read_bytes().splitlines(keepends=True)
            paths["RAW"].write_bytes(b"".join(lines[:-2]))  # one dispatch spans two lines
            self.assert_rejected(paths, ValueError, "cache mismatch")


if __name__ == "__main__":
    unittest.main()
