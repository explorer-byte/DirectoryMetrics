# DirectoryMetrics

See where the space in a folder actually went. DirectoryMetrics is a
read-only Python tool that audits a directory (your `~/Downloads` by
default) and reports its largest files, oldest files, exact duplicates,
space by file type and largest subdirectories, with a terminal tree view
and an interactive HTML report. It never moves or deletes anything.

**What it does**

- Largest and oldest files, so the obvious space hogs are easy to spot
- Space by file type and largest subdirectories, nested folders rolled up
- Exact duplicate detection (SHA-256) with reclaimable-space totals
- Recursive directory tree in the terminal (`--tree`)
- Interactive HTML report (`--html`, or `--open` to view it in one step)
  with a drill-down treemap, expandable tree and file-type donut chart
- Machine-readable output with `--json`

**Run it** (Python 3.10+, no dependencies)

```sh
python3 downloads_audit.py ~/Downloads --open
```

---

# DirectoryMetrics

Read-only tools for understanding what is in a directory — where the space
went, what is old, and what is duplicated — so you can decide what to do
about it. Nothing is ever moved or deleted.

The first tool, `downloads_audit.py`, audits a folder (your `~/Downloads`
by default) and reports:

- the largest files
- space by file type, so you can see whether it is videos, disk images,
  PDFs or something else taking the room
- the largest subdirectories, with nested folders rolled up into their
  parents
- a full drill-down tree of every folder, recursively down to the leaf
  folders and their files — in the terminal, or as an interactive HTML
  page you can expand and collapse in a browser
- the oldest files you have not touched in a while
- exact duplicates, and how much space removing the extra copies would reclaim

It never moves or deletes anything. It just shows you where the space went,
so you can decide.


## Run it

Requires Python 3.10+. No dependencies.

```sh
python3 downloads_audit.py                 # audits ~/Downloads
python3 downloads_audit.py ~/Documents     # or any folder
python3 downloads_audit.py --top 20 --older-than-days 180
python3 downloads_audit.py --json          # machine-readable output
python3 downloads_audit.py --tree          # full folder tree, to the leaves
python3 downloads_audit.py --tree --tree-depth 2   # limit the depth
python3 downloads_audit.py --html tree.html        # interactive HTML tree
python3 downloads_audit.py ~/Downloads --open      # generate it and open it in your browser
```

The HTML page is a single self-contained file with no external assets,
with three views of the same data:

- **Treemap** (the default): nested rectangles whose area is
  proportional to size. This is the graphical view that suits a folder
  hierarchy — a pie chart can only show one level, while a treemap
  shows every folder and file at once, nested inside its parent.
  Click a folder to zoom into it and drill down; the breadcrumb trail
  takes you back up.
- **Tree**: the expandable folder tree, with bars showing each
  folder's share of the total and Expand all / Collapse all buttons.
- **File types**: a donut chart of space by extension, where a
  pie-style view does work because the categories are flat.

## Test it

```sh
python3 -m unittest discover -s tests -v
```

## How duplicates work

Files are grouped by size first; only same-size files are hashed (SHA-256),
so auditing a large folder stays fast. Two files count as duplicates only
when their contents are byte-for-byte identical.

## Possible future metrics

The audit above is a starting point. Other read-only views that would fit
under DirectoryMetrics:

- file age distribution over time
- growth snapshots, comparing a directory now with an earlier scan
- empty folders and unusually deep nesting
