import os
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from downloads_audit import (
    build_report,
    build_tree,
    find_duplicates,
    human_size,
    largest_subdirectories,
    main,
    render_tree,
    render_tree_html,
    scan,
    space_by_file_type,
)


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

    def test_space_by_file_type_groups_case_insensitively(self):
        self.write("photo.JPG", b"x" * 300)
        self.write("other.jpg", b"x" * 100)
        self.write("notes.txt", b"x" * 100)
        self.write("README", b"x" * 100)
        by_type = space_by_file_type(scan(self.root))
        self.assertEqual(
            [(e["extension"], e["file_count"], e["total_bytes"])
             for e in by_type],
            [(".jpg", 2, 400), ("(no extension)", 1, 100), (".txt", 1, 100)],
        )
        self.assertEqual(by_type[0]["share_percent"], 66.7)

    def test_largest_subdirectories_roll_up_and_exclude_root(self):
        self.write("top.bin", b"x" * 50)
        self.write("media/movie.bin", b"x" * 400)
        self.write("media/clips/short.bin", b"x" * 100)
        self.write("docs/notes.txt", b"x" * 100)
        subdirs = largest_subdirectories(scan(self.root), self.root)
        self.assertEqual(
            [(e["path"], e["file_count"], e["total_bytes"]) for e in subdirs],
            [("media", 2, 500), ("docs", 1, 100), ("media/clips", 1, 100)],
        )
        self.assertEqual(subdirs[0]["share_percent"], 76.9)

    def test_report_includes_new_metrics(self):
        self.write("media/movie.bin", b"x" * 400)
        self.write("notes.txt", b"x" * 100)
        report = build_report(scan(self.root), self.root)
        self.assertEqual(report["space_by_file_type"][0]["extension"], ".bin")
        self.assertEqual(
            report["largest_subdirectories"][0]["path"], "media"
        )

    def test_build_tree_rolls_up_to_leaf_folders(self):
        self.write("top.bin", b"x" * 50)
        self.write("media/movie.bin", b"x" * 400)
        self.write("media/clips/short.bin", b"x" * 100)
        self.write("docs/notes.txt", b"x" * 100)
        tree = build_tree(scan(self.root), self.root)
        self.assertEqual(tree["total_bytes"], 650)
        self.assertEqual(tree["file_count"], 4)
        self.assertEqual(
            [c["name"] for c in tree["children"]], ["media", "docs"]
        )
        media = tree["children"][0]
        self.assertEqual(media["total_bytes"], 500)
        self.assertEqual(media["path"], "media")
        clips = media["children"][0]
        self.assertEqual(clips["path"], "media/clips")
        self.assertEqual(clips["children"], [])  # leaf folder
        self.assertEqual(clips["files"][0]["name"], "short.bin")
        self.assertEqual(tree["files"][0]["name"], "top.bin")

    def test_render_tree_shows_full_drill_down(self):
        self.write("media/clips/short.bin", b"x" * 100)
        self.write("docs/notes.txt", b"x" * 100)
        text = render_tree(build_tree(scan(self.root), self.root))
        self.assertIn("media/", text)
        self.assertIn("clips/", text)
        self.assertIn("short.bin", text)
        self.assertIn("└──", text)
        shallow = render_tree(
            build_tree(scan(self.root), self.root), max_depth=1
        )
        self.assertIn("…", shallow)
        self.assertNotIn("short.bin", shallow)

    def test_render_tree_html_is_standalone_and_escaped(self):
        self.write("media/</script><b>movie</b>.bin", b"x" * 100)
        page = render_tree_html(
            build_tree(scan(self.root), self.root), self.root
        )
        self.assertIn("<!DOCTYPE html>", page)
        self.assertIn("Expand all", page)
        self.assertIn("media", page)
        # Graphical views: a drill-down treemap and a file-type donut.
        self.assertIn("Treemap", page)
        self.assertIn("squarify", page)
        self.assertIn("breadcrumb", page)
        self.assertIn("File types", page)
        self.assertIn("drawDonut", page)
        # File names reach the page as JSON data rendered with
        # textContent, and cannot break out of the script block.
        self.assertNotIn("</script><b>", page)
        self.assertIn("textContent", page)

    def test_human_size(self):
        self.assertEqual(human_size(512), "512 B")
        self.assertEqual(human_size(2048), "2.0 KB")
        self.assertEqual(human_size(5 * 1024**3), "5.0 GB")


    def test_open_flag_writes_and_opens_html_report(self):
        self.write("a.txt", b"hello")
        output = self.root / "report.html"
        with mock.patch("downloads_audit.webbrowser.open") as open_browser:
            self.assertEqual(main([str(self.root), "--html", str(output), "--open"]), 0)
        self.assertIn("<!DOCTYPE html>", output.read_text())
        open_browser.assert_called_once_with(output.resolve().as_uri())


if __name__ == "__main__":
    unittest.main()
