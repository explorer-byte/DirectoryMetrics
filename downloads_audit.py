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
import tempfile
import time
import webbrowser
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

    Three views of the same data, no external assets, safe to open from
    disk:

    - Treemap (default): nested rectangles whose area is proportional to
      size — better than a pie chart for a hierarchy, because it shows
      every folder and file at once. Click a folder to zoom into it,
      and use the breadcrumb trail to come back up.
    - Tree: folders expand and collapse on click, all the way down to
      leaf folders and their files, with a bar showing each folder's
      share of the root total.
    - File types: a donut chart of space by extension, where a pie-style
      view does work, because the categories are flat.
    """
    data = json.dumps(tree).replace("</", "<\\/")
    title = html.escape(f"DirectoryMetrics — {root}")
    page = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>__TITLE__</title>
<style>
  body { font-family: system-ui, sans-serif; margin: 2rem auto;
         max-width: 64rem; padding: 0 1rem; line-height: 1.45; }
  .controls { margin: 1rem 0; display: flex; gap: .5rem; flex-wrap: wrap;
              align-items: center; }
  button { font: inherit; padding: .35rem .8rem; cursor: pointer; }
  button[aria-pressed="true"] { font-weight: 700; }
  #breadcrumb { margin: .5rem 0; }
  #breadcrumb button { padding: .15rem .45rem; }
  #treemap { position: relative; height: 70vh; min-height: 22rem;
             border: 1px solid rgba(128,128,128,.5); overflow: hidden; }
  .tile { position: absolute; box-sizing: border-box; overflow: hidden;
          border: 1px solid rgba(255,255,255,.65); color: #fff;
          font-size: .8rem; padding: .2rem .35rem; }
  .tile.folder { cursor: zoom-in; }
  .tile .tile-label { font-weight: 600; white-space: nowrap;
                      text-shadow: 0 1px 2px rgba(0,0,0,.45); }
  .tile .tile-meta { display: block; opacity: .92; white-space: nowrap;
                     text-shadow: 0 1px 2px rgba(0,0,0,.45); }
  details { margin-left: 1.1rem; }
  details.root { margin-left: 0; }
  summary { cursor: pointer; padding: .18rem 0; }
  .bar { display: inline-block; height: .55em; min-width: 1px;
         background: #4a7dd4; border-radius: 2px; vertical-align: middle;
         margin: 0 .5rem; }
  .meta { opacity: .72; font-size: .92em; }
  .file { margin-left: 2.2rem; padding: .12rem 0; }
  .donut-wrap { display: flex; gap: 2rem; flex-wrap: wrap;
                align-items: center; }
  .legend { list-style: none; padding: 0; }
  .swatch { display: inline-block; width: .9em; height: .9em;
            margin-right: .5em; border-radius: 2px; }
</style>
</head>
<body>
<h1>__TITLE__</h1>
<p>Read-only report — nothing was moved or deleted. In the treemap,
rectangle area is proportional to size; click a folder to drill down
into it, and use the breadcrumb trail to come back up.</p>
<div class="controls" role="group" aria-label="View">
  <button id="view-treemap" type="button" aria-pressed="true">Treemap</button>
  <button id="view-tree" type="button" aria-pressed="false">Tree</button>
  <button id="view-types" type="button" aria-pressed="false">File types</button>
</div>
<section id="panel-treemap">
  <nav id="breadcrumb" aria-label="Breadcrumb"></nav>
  <div id="treemap"></div>
</section>
<section id="panel-tree" hidden>
  <div class="controls">
    <button id="expand" type="button">Expand all</button>
    <button id="collapse" type="button">Collapse all</button>
  </div>
  <div id="tree"></div>
</section>
<section id="panel-types" hidden>
  <div class="donut-wrap">
    <svg id="donut" width="320" height="320" viewBox="0 0 320 320"
         role="img" aria-label="Donut chart of space by file type"></svg>
    <ul class="legend" id="donut-legend"></ul>
  </div>
</section>
<script>
const tree = __DATA__;
const rootTotal = tree.total_bytes || 0;
const palette = ["#4a7dd4", "#e07b39", "#3aa655", "#c94f6d", "#7d5ba6",
                 "#2a9d8f", "#d4a017", "#5b8e7d", "#bc4749", "#4361ee"];
function human(bytes) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let size = bytes, i = 0;
  while (size >= 1024 && i < units.length - 1) { size /= 1024; i++; }
  return (i === 0 ? size : size.toFixed(1)) + " " + units[i];
}
function share(bytes) {
  return rootTotal ? (100 * bytes / rootTotal).toFixed(1) : "0.0";
}
function meta(bytes, count) {
  const files = count === undefined ? "" :
    " · " + count + (count === 1 ? " file" : " files");
  return human(bytes) + " · " + share(bytes) + "%" + files;
}

/* ---------- view switching ---------- */
const views = ["treemap", "tree", "types"];
for (const view of views) {
  document.getElementById("view-" + view).onclick = () => {
    for (const other of views) {
      document.getElementById("panel-" + other).hidden = other !== view;
      document.getElementById("view-" + other)
        .setAttribute("aria-pressed", String(other === view));
    }
    if (view === "treemap") drawTreemap();
  };
}

/* ---------- treemap (squarified) ---------- */
let zoomPath = [tree];
function tileItems(node) {
  const folders = node.children
    .filter(c => c.total_bytes > 0)
    .map(c => ({node: c, name: c.name + "/", bytes: c.total_bytes,
                count: c.file_count, folder: true}));
  const files = node.files
    .filter(f => f.size_bytes > 0)
    .map(f => ({node: null, name: f.name, bytes: f.size_bytes,
                count: undefined, folder: false}));
  return folders.concat(files).sort((a, b) => b.bytes - a.bytes);
}
function worst(row, side) {
  const sum = row.reduce((s, item) => s + item.area, 0);
  return Math.max(
    side * side * Math.max(...row.map(i => i.area)) / (sum * sum),
    (sum * sum) / (side * side * Math.min(...row.map(i => i.area)))
  );
}
function squarify(items, x, y, width, height) {
  // Returns items annotated with x, y, width, height (pixels).
  const total = items.reduce((s, i) => s + i.bytes, 0);
  if (!total || width <= 0 || height <= 0) return [];
  const scale = width * height / total;
  let remaining = items.map(i => ({...i, area: i.bytes * scale}));
  const placed = [];
  let rect = {x, y, width, height};
  while (remaining.length) {
    const side = Math.min(rect.width, rect.height);
    let row = [remaining[0]];
    let i = 1;
    while (i < remaining.length &&
           worst(row, side) >= worst(row.concat(remaining[i]), side)) {
      row.push(remaining[i]); i++;
    }
    const rowArea = row.reduce((s, item) => s + item.area, 0);
    if (rect.width >= rect.height) {
      const rowWidth = rowArea / rect.height;
      let cy = rect.y;
      for (const item of row) {
        const h = item.area / rowWidth;
        placed.push({...item, x: rect.x, y: cy, width: rowWidth, height: h});
        cy += h;
      }
      rect = {x: rect.x + rowWidth, y: rect.y,
              width: rect.width - rowWidth, height: rect.height};
    } else {
      const rowHeight = rowArea / rect.width;
      let cx = rect.x;
      for (const item of row) {
        const w = item.area / rowHeight;
        placed.push({...item, x: cx, y: rect.y, width: w, height: rowHeight});
        cx += w;
      }
      rect = {x: rect.x, y: rect.y + rowHeight,
              width: rect.width, height: rect.height - rowHeight};
    }
    remaining = remaining.slice(row.length);
  }
  return placed;
}
function shade(hex, depth) {
  const n = parseInt(hex.slice(1), 16);
  const factor = Math.max(0.45, 1 - depth * 0.14);
  const channel = shift =>
    Math.round(((n >> shift) & 255) * factor + 255 * (1 - factor) * 0.25);
  return "rgb(" + channel(16) + "," + channel(8) + "," + channel(0) + ")";
}
function drawTiles(container, node, x, y, width, height, colour, depth) {
  const items = squarify(tileItems(node), x, y, width, height);
  items.forEach((item, index) => {
    const tile = document.createElement("div");
    tile.className = "tile" + (item.folder ? " folder" : "");
    tile.style.left = item.x + "px";
    tile.style.top = item.y + "px";
    tile.style.width = item.width + "px";
    tile.style.height = item.height + "px";
    const base = depth === 0 ? palette[index % palette.length] : colour;
    tile.style.background = shade(base, depth + (item.folder ? 0 : 1));
    tile.title = item.name + " — " + meta(item.bytes, item.count) +
      (item.folder ? " (click to drill down)" : "");
    if (item.width > 64 && item.height > 30) {
      const label = document.createElement("span");
      label.className = "tile-label";
      label.textContent = item.name;
      tile.appendChild(label);
      const info = document.createElement("span");
      info.className = "tile-meta";
      info.textContent = meta(item.bytes, item.count);
      tile.appendChild(info);
    }
    if (item.folder) {
      tile.onclick = event => {
        event.stopPropagation();
        zoomPath.push(item.node);
        drawTreemap();
      };
      container.appendChild(tile);
      const header = item.height > 64 ? 34 : 0;
      if (item.width > 90 && item.height - header > 44) {
        drawTiles(container, item.node, item.x + 2, item.y + header,
                  item.width - 4, item.height - header - 2,
                  base, depth + 1);
      }
    } else {
      container.appendChild(tile);
    }
  });
}
function drawBreadcrumb() {
  const nav = document.getElementById("breadcrumb");
  nav.textContent = "";
  zoomPath.forEach((node, index) => {
    if (index) nav.appendChild(document.createTextNode(" / "));
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = node.name + "/";
    button.disabled = index === zoomPath.length - 1;
    button.onclick = () => {
      zoomPath = zoomPath.slice(0, index + 1);
      drawTreemap();
    };
    nav.appendChild(button);
  });
  const current = zoomPath[zoomPath.length - 1];
  const info = document.createElement("span");
  info.className = "meta";
  info.textContent = "  " + meta(current.total_bytes, current.file_count);
  nav.appendChild(info);
}
function drawTreemap() {
  const container = document.getElementById("treemap");
  container.textContent = "";
  drawBreadcrumb();
  const current = zoomPath[zoomPath.length - 1];
  if (!tileItems(current).length) {
    container.textContent = "Nothing with any size in here.";
    return;
  }
  drawTiles(container, current, 0, 0,
            container.clientWidth, container.clientHeight, palette[0], 0);
}
window.addEventListener("resize", () => {
  if (!document.getElementById("panel-treemap").hidden) drawTreemap();
});

/* ---------- expandable tree ---------- */
function renderTree(node, isRoot) {
  const details = document.createElement("details");
  if (isRoot) { details.className = "root"; details.open = true; }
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
  for (const child of node.children) details.appendChild(renderTree(child, false));
  for (const file of node.files) {
    const row = document.createElement("div");
    row.className = "file";
    row.textContent = file.name + "  ";
    const info = document.createElement("span");
    info.className = "meta";
    info.textContent = meta(file.size_bytes);
    row.appendChild(info);
    details.appendChild(row);
  }
  return details;
}
document.getElementById("tree").appendChild(renderTree(tree, true));
document.getElementById("expand").onclick = () =>
  document.querySelectorAll("details").forEach(d => d.open = true);
document.getElementById("collapse").onclick = () =>
  document.querySelectorAll("details:not(.root)").forEach(d => d.open = false);

/* ---------- donut: space by file type ---------- */
function fileTypeTotals(node, totals) {
  for (const file of node.files) {
    const dot = file.name.lastIndexOf(".");
    const ext = dot > 0 ? file.name.slice(dot).toLowerCase()
                        : "(no extension)";
    const entry = totals.get(ext) || {bytes: 0, count: 0};
    entry.bytes += file.size_bytes;
    entry.count += 1;
    totals.set(ext, entry);
  }
  for (const child of node.children) fileTypeTotals(child, totals);
  return totals;
}
function drawDonut() {
  const ranked = [...fileTypeTotals(tree, new Map()).entries()]
    .map(([ext, e]) => ({ext, ...e}))
    .sort((a, b) => b.bytes - a.bytes);
  const top = ranked.slice(0, 8);
  const rest = ranked.slice(8);
  if (rest.length) {
    top.push({ext: "other",
              bytes: rest.reduce((s, e) => s + e.bytes, 0),
              count: rest.reduce((s, e) => s + e.count, 0)});
  }
  const svg = document.getElementById("donut");
  const legend = document.getElementById("donut-legend");
  const circumference = 2 * Math.PI * 120;
  let offset = 0;
  top.forEach((entry, index) => {
    const fraction = rootTotal ? entry.bytes / rootTotal : 0;
    const circle = document.createElementNS(
      "http://www.w3.org/2000/svg", "circle");
    circle.setAttribute("cx", 160);
    circle.setAttribute("cy", 160);
    circle.setAttribute("r", 120);
    circle.setAttribute("fill", "none");
    circle.setAttribute("stroke", palette[index % palette.length]);
    circle.setAttribute("stroke-width", 52);
    circle.setAttribute("stroke-dasharray",
      (fraction * circumference) + " " + circumference);
    circle.setAttribute("stroke-dashoffset", -offset * circumference);
    circle.setAttribute("transform", "rotate(-90 160 160)");
    const title = document.createElementNS(
      "http://www.w3.org/2000/svg", "title");
    title.textContent = entry.ext + " — " + meta(entry.bytes, entry.count);
    circle.appendChild(title);
    svg.appendChild(circle);
    offset += fraction;
    const item = document.createElement("li");
    const swatch = document.createElement("span");
    swatch.className = "swatch";
    swatch.style.background = palette[index % palette.length];
    item.appendChild(swatch);
    item.appendChild(document.createTextNode(
      entry.ext + " — " + meta(entry.bytes, entry.count)));
    legend.appendChild(item);
  });
}
drawDonut();
drawTreemap();
</script>
</body>
</html>
"""
    return page.replace("__TITLE__", title).replace("__DATA__", data)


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
    parser.add_argument(
        "--open", action="store_true",
        help="Open the interactive HTML report in your browser "
             "(with --html PATH, opens that file; alone, uses a temp file)",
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
    if args.html or args.open:
        if args.html:
            output = Path(args.html).expanduser()
        else:
            handle, name = tempfile.mkstemp(
                prefix="directorymetrics-", suffix=".html"
            )
            os.close(handle)
            output = Path(name)
        output.write_text(render_tree_html(report["tree"], root))
        print(f"Wrote {output}")
        if args.open:
            webbrowser.open(output.resolve().as_uri())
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
    elif not args.html and not args.open:
        print_report(report, root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
