"""Check seed and incremental restoration with disposable data and key."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("snapshot", Path(__file__).resolve().parents[1] / "scripts/snapshot.py")
snapshot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snapshot)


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
