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
            self.assertEqual(outputs(root), dict(package="append", rebuild="true", publish="true", set_aside="0",
                                                 segment=hashlib.sha256(segment.read_bytes()).hexdigest()))
            self.assertEqual((snapshot.ARCHIVE / "00000.enc").read_bytes(), first)
            merged = snapshot.RAW.read_bytes()
            self.assertTrue(merged.startswith(before) and len(merged) > len(before))
            self.assertEqual(json.loads(pipeline.LEDGER.read_text()), ledger)
            snapshot.RAW.unlink()
            snapshot.restore()
            self.assertEqual(snapshot.RAW.read_bytes(), merged)

    def test_unusual_report_is_set_aside_and_retried_while_the_rest_is_published(self):
        def entry(day):
            url = f"{intake.FOLDER}2026/12/December-{day}-2026.pdf"
            return dict(attempts=2, checked="2026-12-13", status="validated", results={url: 200})

        good, partial = daily_report(date(2026, 12, 11)), daily_report(date(2026, 12, 12), 10)
        ledger = {"2026-12-11": entry(11), "2026-12-12": entry(12)}
        with archive() as root:
            pipeline.merge(send(root, [partial, good], ledger), "recovery", today=date(2026, 12, 13))
            self.assertEqual((outputs(root)["package"], outputs(root)["set_aside"]), ("append", "1"))
            self.assertEqual(len(snapshot.rows(snapshot.MANIFEST)), 11)
            saved = json.loads(pipeline.LEDGER.read_text())
            self.assertEqual([(r["status"], r["attempts"]) for r in saved.values()], [("validated", 2), ("retry", 2)])
        with archive() as root:
            pipeline.merge(send(root, [partial], {"2026-12-12": entry(12)}), "recovery", today=date(2026, 12, 13))
            self.assertEqual((outputs(root)["package"], outputs(root)["set_aside"]), ("ledger", "1"))
            self.assertEqual(json.loads(pipeline.LEDGER.read_text())["2026-12-12"]["status"], "retry")
        # A result with no matching report is still a damaged transfer.
        with archive() as root, self.assertRaisesRegex(ValueError, "missing from the manifest"):
            pipeline.merge(send(root, [good], ledger), "recovery", today=date(2026, 12, 13))

    def test_reviewed_revision_is_added_beside_the_original(self):
        day = date(2026, 12, 10)
        name = "2026/12/December-10-2026-v2.pdf"
        revision = daily_report(day, 49, file="reports/" + name, source_url=intake.FOLDER + name, sha256="f" * 64)
        with archive() as root:
            before = snapshot.MANIFEST.read_bytes()
            pipeline.merge(send(root, [revision]), "daily", today=date(2026, 12, 11))
            self.assertEqual((outputs(root)["package"], outputs(root)["set_aside"]), ("", "1"))
            self.assertEqual(snapshot.MANIFEST.read_bytes(), before)
        with archive() as root:
            pipeline.merge(send(root, [revision]), "daily", reviewed="2026-12-10", today=date(2026, 12, 11))
            self.assertEqual((outputs(root)["package"], outputs(root)["set_aside"]), ("append", "0"))
            intake.check_manifest(before, snapshot.MANIFEST.read_bytes(), append=True)
            self.assertEqual(intake.report_days(snapshot.RAW)["reports/" + name], {day})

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


@patch("builtins.print")
class IntakeTests(unittest.TestCase):
    day, today = date(2026, 12, 20), date(2026, 12, 21)
    covered = {(date(2026, 12, 1) + timedelta(days=i)).isoformat(): {"B": 48} for i in range(10)}

    def check(self, *items, manifest=(), reviewed=(), contents=()):
        return intake.check_additions(list(items), list(manifest), self.covered, self.today, reviewed, contents)

    def test_dates_volumes_and_review(self, _):
        good = daily_report(date(2026, 12, 19))
        self.assertEqual(self.check(good), ([tuple(good)], []))
        for item, message in [(daily_report(date(2026, 12, 5)), "overlapping"),
                              (daily_report(self.day, 23), "typical"), (daily_report(self.day, 121), "typical"),
                              (daily_report(self.day, 19), "only 19 hours")]:
            with self.subTest(message=message):
                accepted, [(meta, reason)] = self.check(item, good)
                self.assertEqual((accepted, meta), ([tuple(good)], item[0]))
                self.assertIn(message, reason)
        for item in (daily_report(date(2026, 12, 22)), daily_report(date(2023, 12, 31))):
            with self.assertRaisesRegex(ValueError, "outside the archive"):
                self.check(good, item)
        reviewed = intake.reviewed_dates("2026-12-20, 2026-12-19")
        self.assertEqual(len(self.check(daily_report(self.day, 19), reviewed=reviewed)[0]), 1)
        self.assertEqual(self.check(daily_report(date(2026, 12, 5)), reviewed={date(2026, 12, 5)})[0], [])
        for count in (48, 10):
            with self.assertRaisesRegex(ValueError, "Repeated"):
                self.check(daily_report(self.day, count), daily_report(self.day, count))
        with self.assertRaises(ValueError):
            intake.reviewed_dates("2026-12-20; rm")

    def test_revision_must_replace_every_report_for_its_date(self, _):
        day = date(2026, 12, 5)

        def item(suffix, count=48):
            name = f"2026/12/December-5-2026{suffix}.pdf"
            return daily_report(day, count, file="reports/" + name, source_url=intake.FOLDER + name,
                                sha256=hashlib.sha256(name.encode()).hexdigest())

        original, second, third = (item(s) for s in ("", "-v2", "-v3"))
        name = original[0]["file"]
        for manifest, new, contents, reviewed, accepted, message in [
                ([original], second, {name: {day}}, {day}, 1, ""),
                ([original], second, {name: {day}}, {date(2026, 12, 4)}, 0, "add 2026-12-05 to reviewed_dates"),
                ([original, second], third, {name: {day}}, {day}, 1, ""),
                ([original, third], second, {name: {day}}, {day}, 0, "overlapping"),
                ([second], original, {}, {day}, 0, "overlapping"),
                # The published file covers more than this day, or another file covers it too.
                ([original], second, {name: {day, date(2026, 12, 6)}}, {day}, 0, "overlapping"),
                ([original, daily_report(date(2026, 12, 4))], second,
                 {daily_report(date(2026, 12, 4))[0]["file"]: {date(2026, 12, 4), day}}, {day}, 0, "overlapping")]:
            with self.subTest(new=new[0]["file"], message=message):
                result, aside = self.check(new, manifest=[m for m, _ in manifest], contents=contents, reviewed=reviewed)
                self.assertEqual((len(result), len(aside)), (accepted, 1 - accepted))
                self.assertIn(message, "".join(reason for _, reason in aside))
        # A new date does not make a revision safe: the dataset would drop the published one.
        moved = daily_report(self.day, file=second[0]["file"], source_url=second[0]["source_url"])
        self.assertEqual(self.check(moved, manifest=[original[0]], reviewed={day, self.day})[0], [])

    def test_revision_rule_matches_the_dataset(self, _):
        source = (ROOT / "build_dataset.py").read_text(encoding="utf8")
        self.assertIn('.str.replace(r"-v\\d+\\.pdf$", ".pdf", regex=True)', source)
        for name, parts in [("a/b-v2.pdf", ("a/b.pdf", 2)), ("a/b.pdf", ("a/b.pdf", 1)), ("a/b-v2.PDF", ("a/b-v2.PDF", 1)),
                            ("a/b-v12-v3.pdf", ("a/b-v12.pdf", 3)), ("a/b v2.pdf", ("a/b v2.pdf", 1))]:
            self.assertEqual(intake.version(name), parts)

    def test_metadata_and_row_schema(self, _):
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

    def test_ledger_keeps_history(self, _):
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

        # Only the last days of a month may use the next folder, and only that one.
        for key, folder, allowed in [
                ("2026-02-28", "2026/03", True), ("2026-02-26", "2026/03", True), ("2026-02-25", "2026/03", False),
                ("2026-12-31", "2027/01", True), ("2026-12-31", "2026/01", False), ("2026-12-31", "2027/02", False),
                ("2027-01-01", "2026/12", False), ("2026-02-28", "2026/04", False)]:
            record = entry(results={f"{intake.FOLDER}{folder}/x.pdf": "rejected"})
            with contextlib.nullcontext() if allowed else self.assertRaisesRegex(ValueError, "recovery URL"):
                intake.check_ledger({}, {key: record}, set())

    def test_published_ledger_and_manifest_pass(self, _):
        ledger = json.loads((ROOT / "sources/recovery.json").read_text(encoding="utf8"))
        manifest = (ROOT / "sources/report_manifest.csv").read_bytes()
        dates = {line.split(b",")[0].decode() for line in manifest.splitlines()}
        intake.check_ledger({}, {k: v for k, v in ledger.items() if "checked" in v}, dates)
        intake.check_manifest(manifest, manifest, append=False)
