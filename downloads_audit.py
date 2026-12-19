#!/usr/bin/env python3
"""DirectoryMetrics: audit a folder for large, old, and duplicate files.

Read-only by design.

Nothing is moved or deleted. The tool only reports, so it is safe to point
at ~/Downloads (or anywhere else) on your Mac.
"""

from __future__ import annotations

import argparse
import hashlib
import html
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


def space_by_file_type(files: list[FileInfo], *, top: int = 10) -> list[dict]:
    """Total space and file count grouped by extension, largest first.

    Extensions are lower-cased, so ``.JPG`` and ``.jpg`` count together.
    Files with no extension are grouped under ``(no extension)``. Only the
    final suffix counts, so ``archive.tar.gz`` is a ``.gz`` file.
    """
    total = sum(f.size_bytes for f in files)
    grouped: dict[str, dict] = {}
    for f in files:
        extension = Path(f.path).suffix.lower() or "(no extension)"
        entry = grouped.setdefault(
            extension,
            {"extension": extension, "file_count": 0, "total_bytes": 0},
        )
        entry["file_count"] += 1
        entry["total_bytes"] += f.size_bytes
    ranked = sorted(
        grouped.values(),
        key=lambda e: (-e["total_bytes"], e["extension"]),
    )[:top]
    for entry in ranked:
        entry["share_percent"] = (
            round(100 * entry["total_bytes"] / total, 1) if total else 0.0
        )
    return ranked


def largest_subdirectories(
    files: list[FileInfo], root: Path, *, top: int = 10
) -> list[dict]:
    """Largest subdirectories under root, largest first.

    Sizes roll up: a directory's total includes everything nested inside
    it, so a parent always counts at least as much as its children. The
    root itself is excluded — its total is the report total. Paths are
    relative to root.
    """
    total = sum(f.size_bytes for f in files)
    grouped: dict[str, dict] = {}
    for f in files:
        try:
            relative = Path(f.path).relative_to(root)
        except ValueError:
            continue
        # Every ancestor directory of the file, nearest root first.
        for depth in range(1, len(relative.parts)):
            directory = str(Path(*relative.parts[:depth]))
            entry = grouped.setdefault(
                directory,
                {"path": directory, "file_count": 0, "total_bytes": 0},
            )
            entry["file_count"] += 1
            entry["total_bytes"] += f.size_bytes
    ranked = sorted(
        grouped.values(), key=lambda e: (-e["total_bytes"], e["path"])
    )[:top]
    for entry in ranked:
        entry["share_percent"] = (
            round(100 * entry["total_bytes"] / total, 1) if total else 0.0
        )
    return ranked


def build_tree(files: list[FileInfo], root: Path) -> dict:
    """Build the full directory tree under root, down to leaf folders.

    Every folder node carries its rolled-up ``total_bytes`` and
    ``file_count`` (including everything nested inside it), its child
    folders sorted largest first, and the files directly inside it,
    also largest first. Paths are relative to root; the root's own
    path is ``"."``.
    """

    def new_node(name: str, path: str) -> dict:
        return {
            "name": name,
            "path": path,
            "total_bytes": 0,
            "file_count": 0,
            "children": {},
            "files": [],
        }

    tree = new_node(root.resolve().name or str(root), ".")
    for f in files:
        try:
            relative = Path(f.path).relative_to(root)
        except ValueError:
            continue
        node = tree
        node["total_bytes"] += f.size_bytes
        node["file_count"] += 1
        for depth, part in enumerate(relative.parts[:-1], start=1):
            path = str(Path(*relative.parts[:depth]))
            node = node["children"].setdefault(part, new_node(part, path))
            node["total_bytes"] += f.size_bytes
            node["file_count"] += 1
        node["files"].append(
            {
                "name": relative.name,
                "path": str(relative),
                "size_bytes": f.size_bytes,
            }
        )

    def finalise(node: dict) -> dict:
        children = sorted(
            node["children"].values(),
            key=lambda c: (-c["total_bytes"], c["name"]),
        )
        return {
            "name": node["name"],
            "path": node["path"],
            "total_bytes": node["total_bytes"],
            "file_count": node["file_count"],
            "children": [finalise(child) for child in children],
            "files": sorted(
                node["files"], key=lambda f: (-f["size_bytes"], f["name"])
            ),
        }

    return finalise(tree)


def render_tree(tree: dict, *, max_depth: int | None = None) -> str:
    """Render a build_tree() tree as an indented text tree.

    Folders show their rolled-up size, share of the root total, and file
    count; files are leaves showing just their size. ``max_depth`` limits
    how many folder levels below the root are shown (``None`` = all the
    way down to the leaf folders).
    """
    root_total = tree["total_bytes"]

    def share(num_bytes: int) -> str:
        percent = 100 * num_bytes / root_total if root_total else 0.0
        return f"{percent:.1f}%"

    def folder_label(node: dict) -> str:
        count = node["file_count"]
        return (
            f"{node['name']}/  {human_size(node['total_bytes'])}  "
            f"{share(node['total_bytes'])}  "
            f"({count} file{'s' if count != 1 else ''})"
        )

    lines = [folder_label(tree)]

    def walk(node: dict, prefix: str, depth: int) -> None:
        entries = [("folder", child) for child in node["children"]]
        entries += [("file", f) for f in node["files"]]
        for index, (kind, entry) in enumerate(entries):
            last = index == len(entries) - 1
            branch = "└── " if last else "├── "
            if kind == "file":
                lines.append(
                    f"{prefix}{branch}{entry['name']}  "
                    f"{human_size(entry['size_bytes'])}  "
                    f"{share(entry['size_bytes'])}"
                )
                continue
            lines.append(f"{prefix}{branch}{folder_label(entry)}")
            child_prefix = prefix + ("    " if last else "│   ")
            if max_depth is not None and depth >= max_depth:
                if entry["children"] or entry["files"]:
                    lines.append(f"{child_prefix}└── …")
            else:
                walk(entry, child_prefix, depth + 1)

    if max_depth is None or max_depth > 0:
        walk(tree, "", 1)
    elif tree["children"] or tree["files"]:
        lines.append("└── …")
    return "\n".join(lines)


def render_tree_html(tree: dict, root: Path) -> str:
    """Render a build_tree() tree as a standalone interactive HTML page.

    Folders expand and collapse on click, all the way down to leaf
    folders and their files, with a bar showing each folder's share of
    the root total. No external assets; safe to open from disk.
    """
    data = json.dumps(tree).replace("</", "<\\/")
    title = html.escape(f"DirectoryMetrics — {root}")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>{title}</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 2rem auto;
         max-width: 56rem; padding: 0 1rem; line-height: 1.45; }}
  .controls {{ margin: 1rem 0; display: flex; gap: .5rem; }}
  button {{ font: inherit; padding: .35rem .8rem; cursor: pointer; }}
  details {{ margin-left: 1.1rem; }}
  details.root {{ margin-left: 0; }}
  summary {{ cursor: pointer; padding: .18rem 0; list-style-position: outside; }}
  .bar {{ display: inline-block; height: .55em; min-width: 1px;
          background: #4a7dd4; border-radius: 2px; vertical-align: middle;
          margin: 0 .5rem; }}
  .meta {{ opacity: .72; font-size: .92em; }}
  .file {{ margin-left: 2.2rem; padding: .12rem 0; }}
</style>
</head>
<body>
<h1>{title}</h1>
<p>Click a folder to drill down. Bars show each folder's share of the
total. Read-only report — nothing was moved or deleted.</p>
<div class="controls">
  <button id="expand" type="button">Expand all</button>
  <button id="collapse" type="button">Collapse all</button>
</div>
<div id="tree"></div>
<script>
const tree = {data};
const rootTotal = tree.total_bytes || 0;
function human(bytes) {{
  const units = ["B", "KB", "MB", "GB", "TB"];
  let size = bytes, i = 0;
  while (size >= 1024 && i < units.length - 1) {{ size /= 1024; i++; }}
  return (i === 0 ? size : size.toFixed(1)) + " " + units[i];
}}
function meta(bytes, count) {{
  const share = rootTotal ? (100 * bytes / rootTotal).toFixed(1) : "0.0";
  const files = count === undefined ? "" :
    " · " + count + (count === 1 ? " file" : " files");
  return human(bytes) + " · " + share + "%" + files;
}}
function render(node, isRoot) {{
  const details = document.createElement("details");
  if (isRoot) {{ details.className = "root"; details.open = true; }}
  const summary = document.createElement("summary");
  const label = document.createElement("strong");
  label.textContent = node.name + "/";
  summary.appendChild(label);
  const bar = document.createElement("span");
  bar.className = "bar";
  bar.style.width = (rootTotal ? 12 * node.total_bytes / rootTotal : 0) + "rem";
  summary.appendChild(bar);
  const info = document.createElement("span");
  info.className = "meta";
  info.textContent = meta(node.total_bytes, node.file_count);
  summary.appendChild(info);
  details.appendChild(summary);
  for (const child of node.children) details.appendChild(render(child, false));
  for (const file of node.files) {{
    const row = document.createElement("div");
    row.className = "file";
    row.textContent = file.name + "  ";
    const info = document.createElement("span");
    info.className = "meta";
    info.textContent = meta(file.size_bytes);
    row.appendChild(info);
    details.appendChild(row);
  }}
  return details;
}}
document.getElementById("tree").appendChild(render(tree, true));
document.getElementById("expand").onclick = () =>
  document.querySelectorAll("details").forEach(d => d.open = true);
document.getElementById("collapse").onclick = () =>
  document.querySelectorAll("details:not(.root)").forEach(d => d.open = false);
</script>
</body>
</html>
"""


def human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} TB"  # pragma: no cover


def build_report(
    files: list[FileInfo],
    root: Path | None = None,
    *,
    top: int = 10,
    older_than_days: float = 90,
) -> dict:
    duplicates = find_duplicates(files)
    reclaimable = sum(g[0].size_bytes * (len(g) - 1) for g in duplicates)
    return {
        "file_count": len(files),
        "total_bytes": sum(f.size_bytes for f in files),
        "largest": sorted(files, key=lambda f: -f.size_bytes)[:top],
        "space_by_file_type": space_by_file_type(files, top=top),
        "largest_subdirectories": (
            largest_subdirectories(files, root, top=top)
            if root is not None
            else []
        ),
        "tree": build_tree(files, root) if root is not None else None,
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

    if report["space_by_file_type"]:
        print("\nSpace by file type:")
        for entry in report["space_by_file_type"]:
            print(
                f"  {human_size(entry['total_bytes']):>10}  "
                f"{entry['share_percent']:5.1f}%  "
                f"{entry['extension']} ({entry['file_count']} "
                f"file{'s' if entry['file_count'] != 1 else ''})"
            )

    if report["largest_subdirectories"]:
        print("\nLargest subdirectories:")
        for entry in report["largest_subdirectories"]:
            print(
                f"  {human_size(entry['total_bytes']):>10}  "
                f"{entry['share_percent']:5.1f}%  "
                f"{entry['path']}/ ({entry['file_count']} "
                f"file{'s' if entry['file_count'] != 1 else ''})"
            )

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
        description=(
            "Report large, old, and duplicate files, space by file type, "
            "and largest subdirectories. Never deletes."
        )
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
    parser.add_argument(
        "--tree", action="store_true",
        help="Print the full directory tree, down to leaf folders",
    )
    parser.add_argument(
        "--tree-depth", type=int, default=None, metavar="N",
        help="With --tree, show at most N folder levels below the root",
    )
    parser.add_argument(
        "--html", metavar="PATH",
        help="Write an interactive HTML tree you can drill down in a browser",
    )
    args = parser.parse_args(argv)

    if args.tree_depth is not None and args.tree_depth < 0:
        parser.error("--tree-depth must be 0 or more")

    root = Path(args.folder).expanduser()
    if not root.is_dir():
        print(f"Not a folder: {root}", file=sys.stderr)
        return 2

    report = build_report(
        scan(root), root, top=args.top, older_than_days=args.older_than_days
    )
    if args.html:
        output = Path(args.html).expanduser()
        output.write_text(render_tree_html(report["tree"], root))
        print(f"Wrote {output}")
    if args.tree:
        print(render_tree(report["tree"], max_depth=args.tree_depth))
        print("\nRead-only: nothing was moved or deleted.")
    elif args.json:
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
    elif not args.html:
        print_report(report, root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
