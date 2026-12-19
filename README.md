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
```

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
