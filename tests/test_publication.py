from pathlib import Path
import importlib.util
import tempfile
import hashlib
import shutil
import unittest

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("publication", root / "scripts/publication.py")
pub = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pub)


class Publication(unittest.TestCase):
    def test_only_ledger_is_transferred(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp).resolve()
            (source / "sources").mkdir()
            (source / pub.LEDGER).write_text("{}")
            target = source / "transfer"
            pub.transfer(source, target, "ledger", True)
            pub.transfer(source, target, "ledger", False)
            (target / "unexpected.py").write_text("unexpected")
            with self.assertRaises(ValueError):
                pub.transfer(source, target, "ledger", False)

    def test_unexpected_page_and_bad_hash(self):
        for name in ("secret.env", "assets/records.bin-0000000000000000.gz"):
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp).resolve()
                (folder / "assets").mkdir()
                (folder / name).write_text("test")
                with self.assertRaisesRegex(ValueError, "Unexpected or corrupted"):
                    pub.check_pages(folder)

    def test_existing_pages(self):
        pub.check_pages(root / "docs")

    def test_prune_preserves_active_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp).resolve() / "docs"
            shutil.copytree(root / "docs", docs)
            old = docs / "assets" / ("records.bin-" + hashlib.sha256(b"old").hexdigest()[:16] + ".gz")
            old.write_bytes(b"old")
            pub.prune_assets(docs)
            pub.check_pages(docs)
            self.assertFalse(old.exists())
            self.assertEqual(len(list((docs / "assets").glob("*.gz"))), 2)
