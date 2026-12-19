#!/usr/bin/env python3
"""DirectoryMetrics: audit a folder for large, old, and duplicate files.

Read-only by design.

Nothing is moved or deleted. The tool only reports, so it is safe to point
at ~/Downloads (or anywhere else) on your Mac.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class FileInfo:
    path: str
    size_bytes: int
    modified_epoch: float

    @property
    def age_days(self) -> float:
        return (time.time() - self.modified_epoch) / 86400


def scan(root: Path) -> list[FileInfo]:
    """Return info for every regular file under root (symlinks skipped)."""
    found: list[FileInfo] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if name.startswith("."):
                continue
            path = Path(dirpath) / name
            if path.is_symlink():
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            found.append(
                FileInfo(
                    path=str(path),
                    size_bytes=stat.st_size,
                    modified_epoch=stat.st_mtime,
                )
            )
    return found


def find_duplicates(files: list[FileInfo]) -> list[list[FileInfo]]:
    """Group files with identical contents.

    Files are first grouped by size (cheap); only same-size files are hashed,
    so a big folder does not mean hashing everything.
    """
    by_size: dict[int, list[FileInfo]] = defaultdict(list)
    for f in files:
        if f.size_bytes > 0:
            by_size[f.size_bytes].append(f)

    groups: list[list[FileInfo]] = []
    for same_size in by_size.values():
        if len(same_size) < 2:
            continue
        by_hash: dict[str, list[FileInfo]] = defaultdict(list)
        for f in same_size:
            digest = hashlib.sha256()
            try:
                with open(f.path, "rb") as handle:
                    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                        digest.update(chunk)
            except OSError:
                continue
            by_hash[digest.hexdigest()].append(f)
        groups.extend(g for g in by_hash.values() if len(g) > 1)
    return sorted(groups, key=lambda g: -g[0].size_bytes * (len(g) - 1))


def human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} TB"  # pragma: no cover


def build_report(
    files: list[FileInfo], *, top: int = 10, older_than_days: float = 90
) -> dict:
    duplicates = find_duplicates(files)
    reclaimable = sum(g[0].size_bytes * (len(g) - 1) for g in duplicates)
    return {
        "file_count": len(files),
        "total_bytes": sum(f.size_bytes for f in files),
        "largest": sorted(files, key=lambda f: -f.size_bytes)[:top],
        "oldest": sorted(
            (f for f in files if f.age_days >= older_than_days),
            key=lambda f: f.modified_epoch,
        )[:top],
        "duplicate_groups": duplicates,
        "reclaimable_bytes": reclaimable,
    }


def print_report(report: dict, root: Path) -> None:
    print(f"Audit of {root}")
    print(
        f"{report['file_count']} files, "
        f"{human_size(report['total_bytes'])} total\n"
    )

    print("Largest files:")
    for f in report["largest"]:
        print(f"  {human_size(f.size_bytes):>10}  {f.path}")

    if report["oldest"]:
        print("\nOldest files (untouched a while):")
        for f in report["oldest"]:
            print(f"  {f.age_days:6.0f} days  {f.path}")

    if report["duplicate_groups"]:
        print(
            f"\nDuplicate groups "
            f"({human_size(report['reclaimable_bytes'])} reclaimable):"
        )
        for group in report["duplicate_groups"]:
            print(f"  {human_size(group[0].size_bytes)} x {len(group)}")
            for f in group:
                print(f"    {f.path}")
    else:
        print("\nNo exact duplicates found.")

    print("\nRead-only: nothing was moved or deleted.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Report large, old, and duplicate files. Never deletes."
    )
    parser.add_argument(
        "folder",
        nargs="?",
        default=str(Path.home() / "Downloads"),
        help="Folder to audit (default: ~/Downloads)",
    )
    parser.add_argument("--top", type=int, default=10, help="Rows per section")
    parser.add_argument(
        "--older-than-days", type=float, default=90,
        help="Age threshold for the oldest-files section",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    args = parser.parse_args(argv)

    root = Path(args.folder).expanduser()
    if not root.is_dir():
        print(f"Not a folder: {root}", file=sys.stderr)
        return 2

    report = build_report(
        scan(root), top=args.top, older_than_days=args.older_than_days
    )
    if args.json:
        serialisable = {
            **report,
            "largest": [asdict(f) for f in report["largest"]],
            "oldest": [asdict(f) for f in report["oldest"]],
            "duplicate_groups": [
                [asdict(f) for f in group]
                for group in report["duplicate_groups"]
            ],
        }
        print(json.dumps(serialisable, indent=2))
    else:
        print_report(report, root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
