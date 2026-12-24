"""Check seed and incremental restoration with disposable data and key."""
import contextlib
from datetime import date, timedelta
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import intake
import pipeline
import snapshot
import transfer


def daily_report(day, count=48, **changes):
    name = f"{day:%Y/%m}/{day:%B}-{day.day}-{day.year}.pdf"
    meta = dict(report_date=day.isoformat(), file="reports/" + name, source_url=intake.FOLDER + name, bytes=1000,
                sha256=hashlib.sha256(name.encode()).hexdigest(), pages=2, date_method="test",
                response_count=count, report_status="contains dispatch records")
    rows = [dict(datetime=f"{day:%m/%d/%Y}\n{i % 24:02d}:{i % 60:02d}", agency="TEST", response_type="TEST",
                 location="12 PRIVATE ST", city="UTICA", page=1, agency_group="TEST") for i in range(count)]
    return [{**meta, **changes}, rows]


@contextlib.contextmanager
def archive(days=10):
    """Create a disposable encrypted archive with consecutive daily reports."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        paths = {k: root / getattr(snapshot, k).relative_to(snapshot.ROOT)
                 for k in ("ARCHIVE", "LOG", "RAW", "STATE", "MANIFEST")}
        ledger = root / "sources/recovery.json"
        env = dict(ARCHIVE_KEY=os.urandom(32).hex(), GITHUB_REPOSITORY="sample/repo", GITHUB_RUN_ID="1",
                   GITHUB_OUTPUT=str(root / "result.txt"))
        with patch.multiple(snapshot, ROOT=root, **paths), patch.object(pipeline, "LEDGER", ledger), \
             patch.dict(os.environ, env), patch("builtins.print"):
            for name in (snapshot.FIXTURE, "geo/census/sub-est.csv", "geo/tiger/sample.shp", "archive/x", "output/x", "sources/x"):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_bytes(b"fixture")
            ledger.write_text("{}")
            snapshot.MANIFEST.write_text(",".join(intake.META) + "\n", newline="\n")
            snapshot.LOG.write_text("source_file,report_date,report_format,pages,stated_total,parsed_rows,count_match,issues\n")
            snapshot.RAW.write_text("source_file,report_date,report_format,page,row_in_file,agency_group,"
                                    + ",".join(intake.FIELDS) + "\n")
            history = [daily_report(date(2026, 12, 1) + timedelta(days=i)) for i in range(days)]
            assert intake.append_cache(snapshot.RAW, snapshot.LOG, [], history)
            intake.append_manifest(snapshot.MANIFEST, history)
            snapshot.save(seed=True)
            snapshot.restore()
            yield root


def send(root, additions, ledger=None):
    folder = root / "transfer"
    folder.mkdir()
    key = transfer.public_key(snapshot.archive_key(), transfer.run_context())
    (folder / transfer.SEALED).write_bytes(transfer.seal(additions, key, transfer.run_context()))
    (folder / transfer.LEDGER).write_text(json.dumps(ledger or {}))
    return folder


def outputs(root):
    return dict(line.split("=", 1) for line in (root / "result.txt").read_text().splitlines())


class SnapshotTests(unittest.TestCase):
    def test_seed_append_restore(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, ARCHIVE_KEY=os.urandom(32).hex()):
            root = Path(tmp)
            paths = {k: root / getattr(snapshot, k).relative_to(snapshot.ROOT)
                     for k in ("ARCHIVE", "LOG", "RAW", "STATE", "MANIFEST")}
            with patch.multiple(snapshot, ROOT=root, **paths):
                snapshot.ARCHIVE.mkdir()
                for name in (snapshot.FIXTURE, "geo/census/sub-est.csv", "geo/tiger/sample.shp"):
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"fixture")
                for path, title in [(snapshot.LOG,"source_file"), (snapshot.RAW,"row"), (snapshot.MANIFEST,"file")]:
                    path.parent.mkdir(exist_ok=True)
                    path.write_bytes((title+"\nfirst\n").encode())
                snapshot.save(seed=True)
                snapshot.restore()
                for path in [snapshot.LOG, snapshot.RAW, snapshot.MANIFEST]:
                    with path.open("ab") as stream:
                        stream.write(b"second\n")
                snapshot.save()
                snapshot.RAW.unlink()
                snapshot.LOG.unlink()
                snapshot.restore()
                self.assertEqual(snapshot.RAW.read_bytes(), b"row\nfirst\nsecond\n")
                self.assertEqual(snapshot.rows(snapshot.LOG), [{"source_file":"first"},{"source_file":"second"}])

    def test_restore_is_all_or_nothing_and_leaves_the_pdf_encrypted(self):
        with archive() as root:
            (root / snapshot.FIXTURE).unlink()
            snapshot.restore()
            self.assertFalse((root / snapshot.FIXTURE).exists())
            snapshot.restore(fixture=True)
            self.assertTrue((root / snapshot.FIXTURE).is_file())
            snapshot.RAW.write_bytes(b"local work")
            segment = snapshot.ARCHIVE / "00000.enc"
            original = segment.read_bytes()
            segment.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
            with self.assertRaisesRegex(ValueError, "00000.enc was altered"):
                snapshot.restore()
            self.assertEqual(snapshot.RAW.read_bytes(), b"local work")
            segment.write_bytes(original)
            snapshot.verify()
            self.assertEqual(snapshot.RAW.read_bytes(), b"local work")
            with self.assertRaisesRegex(ValueError, "readback differs"):
                snapshot.verify(compare=True)
            for value in ("", "not-a-key", "ab" * 31):
                with patch.dict(os.environ, ARCHIVE_KEY=value), self.assertRaisesRegex(ValueError, "missing or is not") as error:
                    snapshot.verify()
                if value:
                    self.assertNotIn(value, str(error.exception))

    def test_merge_appends_one_readable_segment(self):
        with archive() as root:
            before = snapshot.RAW.read_bytes()
            first = (snapshot.ARCHIVE / "00000.enc").read_bytes()
            day = date(2026, 12, 11)
            ledger = {"2026-12-11": dict(attempts=1, checked="2026-12-12", status="validated",
                                         results={intake.FOLDER + "2026/12/December-11-2026.pdf": 200})}
            pipeline.merge(send(root, [daily_report(day)], ledger), "recovery", today=date(2026, 12, 12))
            segment = snapshot.ARCHIVE / "00001.enc"
            self.assertEqual(outputs(root), dict(package="append", rebuild="true", publish="true",
                                                 segment=hashlib.sha256(segment.read_bytes()).hexdigest()))
            self.assertEqual((snapshot.ARCHIVE / "00000.enc").read_bytes(), first)
            merged = snapshot.RAW.read_bytes()
            self.assertTrue(merged.startswith(before) and len(merged) > len(before))
            self.assertEqual(json.loads(pipeline.LEDGER.read_text()), ledger)
            snapshot.RAW.unlink()
            snapshot.restore()
            self.assertEqual(snapshot.RAW.read_bytes(), merged)

    def test_modes_without_reports(self):
        for mode, republish, package, publish in [
                ("daily", False, "", "false"), ("daily", True, "refresh", "true"), ("refresh", False, "refresh", "true"),
                ("redeploy", False, "refresh", "true"), ("verify", True, "verify", "false")]:
            with self.subTest(mode=mode, republish=republish), archive() as root:
                pipeline.merge(send(root, []), mode, republish)
                self.assertEqual((outputs(root)["package"], outputs(root)["publish"]), (package, publish))
                self.assertEqual(len(list(snapshot.ARCHIVE.glob("*.enc"))), 1)
        with archive() as root, self.assertRaisesRegex(ValueError, "cannot add"):
            pipeline.merge(send(root, [daily_report(date(2026, 12, 11))]), "verify")
        ledger = {"2026-12-11": dict(attempts=1, checked="2026-12-12", status="not_found", results={})}
        with archive() as root:
            pipeline.merge(send(root, [], ledger), "recovery")
            self.assertEqual((outputs(root)["package"], outputs(root)["rebuild"]), ("ledger", "false"))

    def test_context_shares_only_dates_and_a_public_key(self):
        with archive() as root:
            pipeline.context()
            result = outputs(root)
            self.assertEqual(set(result), {"covered", "transfer_key"})
            self.assertEqual(json.loads(result["covered"])[0], "2026-12-01")
            self.assertNotIn(os.environ["ARCHIVE_KEY"], json.dumps(result))
            self.assertTrue(re.fullmatch(r"[0-9a-f]{64}", result["transfer_key"]))

    def test_unexpected_transfer_leaves_the_archive_alone(self):
        with archive() as root:
            before = snapshot.RAW.read_bytes(), snapshot.MANIFEST.read_bytes()
            folder = send(root, [daily_report(date(2026, 12, 11))])
            (folder / "extra.py").write_text("")
            with self.assertRaisesRegex(ValueError, "Unexpected or missing"):
                pipeline.merge(folder, "daily")
            (folder / "extra.py").unlink()
            (folder / transfer.SEALED).write_bytes(b"x" * 100)
            with self.assertRaises(ValueError):
                pipeline.merge(folder, "daily")
            self.assertEqual((snapshot.RAW.read_bytes(), snapshot.MANIFEST.read_bytes()), before)
            self.assertEqual(len(list(snapshot.ARCHIVE.glob("*.enc"))), 1)


class IntakeTests(unittest.TestCase):
    day, today = date(2026, 12, 20), date(2026, 12, 21)
    covered = {(date(2026, 12, 1) + timedelta(days=i)).isoformat(): {"B": 48} for i in range(10)}

    def check(self, *items, manifest=(), reviewed=()):
        return intake.check_additions(list(items), list(manifest), self.covered, self.today, reviewed)

    def test_dates_volumes_and_review(self):
        self.assertEqual(len(self.check(daily_report(self.day))), 1)
        for item, message in [(daily_report(date(2026, 12, 22)), "outside the archive"),
                              (daily_report(date(2023, 12, 31)), "outside the archive"),
                              (daily_report(date(2026, 12, 5)), "overlapping"),
                              (daily_report(self.day, 23), "typical"), (daily_report(self.day, 121), "typical"),
                              (daily_report(self.day, 19), "only 19 hours")]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.check(item)
        reviewed = intake.reviewed_dates("2026-12-20, 2026-12-19")
        self.assertEqual(len(self.check(daily_report(self.day, 19), reviewed=reviewed)), 1)
        with self.assertRaisesRegex(ValueError, "overlapping"):
            self.check(daily_report(date(2026, 12, 5)), reviewed={date(2026, 12, 5)})
        with self.assertRaisesRegex(ValueError, "overlapping"):
            self.check(daily_report(self.day), daily_report(self.day))
        with self.assertRaises(ValueError):
            intake.reviewed_dates("2026-12-20; rm")

    def test_metadata_and_row_schema(self):
        for changes in [dict(file="reports/2026/12/../../x.pdf"), dict(file="/etc/passwd"), dict(sha256="x"),
                        dict(source_url="https://example.org/x.pdf"), dict(source_url=""), dict(pages=True),
                        dict(response_count=47), dict(report_status="other"), dict(extra=1), dict(report_date="2026-12-19")]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.check(daily_report(self.day, **changes))
        for field, value in [("datetime", "PRIVATE"), ("datetime", "13/40/2026 10:00"), ("agency", " "), ("city", None),
                             ("location", "A\x00B"), ("location", "A" * 201), ("page", "1"), ("page", 3),
                             ("location", "A\u202eB"), ("extra", "x")]:
            meta, rows = daily_report(self.day)
            rows[0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError) as error:
                self.check([meta, rows])
            self.assertNotIn("PRIVATE", str(error.exception))

    def test_ledger_keeps_history(self):
        def entry(status="not_found", **changes):
            return dict(dict(attempts=1, checked="2026-12-20", status=status,
                             results={intake.FOLDER + "2026/12/December-1-2026.pdf": 404}), **changes)

        before = {"2026-12-01": entry("validated"), "2026-12-02": {"attempts": 1, "results": {}, "status": "not_found"}}
        intake.check_ledger(before, {**before, "2026-12-03": entry("retry")}, set())
        intake.check_ledger(before, {**before, "2026-12-03": entry("validated")}, {"2026-12-03"})
        for after in [{}, {**before, "2026-12-01": entry()}, {**before, "2026-12-03": entry("validated")},
                      {**before, "2026-12-03": entry("downloaded")}, {**before, "../x": entry()},
                      {**before, "2026-12-03": entry(results={"https://example.org/x.pdf": 200})},
                      {**before, "2026-12-03": entry(note="text")}]:
            with self.assertRaises(ValueError):
                intake.check_ledger(before, after, set())

    def test_published_ledger_and_manifest_pass(self):
        ledger = json.loads((ROOT / "sources/recovery.json").read_text(encoding="utf8"))
        manifest = (ROOT / "sources/report_manifest.csv").read_bytes()
        dates = {line.split(b",")[0].decode() for line in manifest.splitlines()}
        intake.check_ledger({}, {k: v for k, v in ledger.items() if "checked" in v}, dates)
        intake.check_manifest(manifest, manifest, append=False)
