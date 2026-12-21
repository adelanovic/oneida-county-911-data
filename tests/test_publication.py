from pathlib import Path
import importlib.util
import tempfile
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
