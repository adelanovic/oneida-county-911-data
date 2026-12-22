import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

report = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/storage.py"))["report"]


class Storage(unittest.TestCase):
    def test_repository_warning_and_skipped_build(self):
        with tempfile.TemporaryDirectory() as tmp, patch("builtins.print") as log:
            root = Path(tmp)
            self.assertNotIn("Pages", report(root, ""))
            log.assert_not_called()
            (root / "docs").mkdir()
            (root / "docs/index.html").write_bytes(bytes(10000))
            self.assertIn("Pages uses 0.01 MB", report(root, "250000"))
            log.assert_called_once()
            self.assertIn("::warning::GitHub repository", log.call_args.args[0])
