# downloads-audit

A small, read-only tool that audits a folder (your `~/Downloads` by default)
and reports:

- the largest files
- the oldest files you have not touched in a while
- exact duplicates, and how much space removing the extra copies would reclaim

It never moves or deletes anything. It just shows you where the space went,
so you can decide.

Built by Muse as a proof of concept: scoped, written, tested, and committed
in Muse's own workspace, then handed over as a git repo.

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
