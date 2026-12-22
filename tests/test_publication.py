from pathlib import Path
import importlib.util
import tempfile
import hashlib
import json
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
        for name in ("secret.env", "assets/records-2024.bin-0000000000000000.gz"):
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp).resolve()
                (folder / "assets").mkdir()
                (folder / name).write_text("test")
                with self.assertRaisesRegex(ValueError, "Unexpected or corrupted"):
                    pub.check_pages(folder)

    def test_only_current_assets_are_published(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp).resolve()
            (docs / "assets").mkdir()

            def asset(stem):
                data = stem.encode()
                name = f"assets/{stem}-{hashlib.sha256(data).hexdigest()[:16]}.gz"
                (docs / name).write_bytes(data)
                return name

            config = dict(formatVersion=2, metadataUrl=asset("metadata.json"),
                          recordsUrls=[asset("records-2024.bin"), asset("records-2025.bin")])
            (docs / "index.html").write_text('<script id="data" type="application/json">'
                                             + json.dumps(config) + '</script>')
            pub.check_pages(docs)
            extra = asset("records-2023.bin")
            with self.assertRaises(ValueError):
                pub.check_pages(docs)
            (docs / extra).unlink()
            (docs / config["recordsUrls"][0]).unlink()
            with self.assertRaises(ValueError):
                pub.check_pages(docs)
