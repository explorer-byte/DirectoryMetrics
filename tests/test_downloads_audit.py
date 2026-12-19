import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from downloads_audit import build_report, find_duplicates, human_size, scan


class DownloadsAuditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, content, age_days=0):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        if age_days:
            old = time.time() - age_days * 86400
            os.utime(path, (old, old))
        return path

    def test_scan_skips_hidden_files(self):
        self.write("visible.txt", b"hello")
        self.write(".hidden", b"secret")
        names = {Path(f.path).name for f in scan(self.root)}
        self.assertEqual(names, {"visible.txt"})

    def test_duplicates_need_same_content_not_just_same_size(self):
        self.write("a.bin", b"same-content")
        self.write("sub/b.bin", b"same-content")
        self.write("c.bin", b"diff-content")  # same length, different bytes
        groups = find_duplicates(scan(self.root))
        self.assertEqual(len(groups), 1)
        self.assertEqual(
            {Path(f.path).name for f in groups[0]}, {"a.bin", "b.bin"}
        )

    def test_report_counts_reclaimable_and_old_files(self):
        self.write("big.bin", b"x" * 2048)
        self.write("copy.bin", b"x" * 2048)
        self.write("ancient.txt", b"old", age_days=200)
        report = build_report(scan(self.root), older_than_days=90)
        self.assertEqual(report["file_count"], 3)
        self.assertEqual(report["reclaimable_bytes"], 2048)
        self.assertEqual(
            [Path(f.path).name for f in report["oldest"]], ["ancient.txt"]
        )
        self.assertEqual(report["largest"][0].size_bytes, 2048)

    def test_human_size(self):
        self.assertEqual(human_size(512), "512 B")
        self.assertEqual(human_size(2048), "2.0 KB")
        self.assertEqual(human_size(5 * 1024**3), "5.0 GB")


if __name__ == "__main__":
    unittest.main()
