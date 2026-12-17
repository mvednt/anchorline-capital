#!/usr/bin/env python3
"""Did the snapshot's data change, ignoring the time it was generated?

Exit 0 when it did (so: commit), 1 when the only difference is the
timestamp or there is no difference at all.

The monitor runs eight times a weekday and every run rewrites
generatedAt, so comparing the file as it stands would produce a commit
per run whatever happened. Over a pilot that is some eighty commits that
say nothing, with the handful that record a real trade buried among them
-- in a repository whose whole point is that someone can check what the
system did and why.

The dashboard does not lose its freshness by this. The deploy step
publishes the working tree, which always holds the new timestamp,
whether or not anything was committed.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

SNAPSHOT = pathlib.Path(__file__).resolve().parent.parent / "web/data/snapshot.json"
VOLATILE = ("generatedAt",)


def _without_volatile(doc: dict) -> dict:
    return {k: v for k, v in doc.items() if k not in VOLATILE}


def main() -> int:
    if not SNAPSHOT.exists():
        print("no snapshot on disk")
        return 0

    new = json.loads(SNAPSHOT.read_text(encoding="utf-8"))

    committed = subprocess.run(
        ["git", "show", f"HEAD:web/data/snapshot.json"],
        capture_output=True, text=True,
        cwd=SNAPSHOT.parent.parent.parent,
    )
    if committed.returncode != 0:
        print("no committed snapshot to compare against")
        return 0

    try:
        old = json.loads(committed.stdout)
    except json.JSONDecodeError:
        print("committed snapshot is not valid JSON; treating as changed")
        return 0

    if _without_volatile(new) == _without_volatile(old):
        print("snapshot unchanged apart from generatedAt")
        return 1

    print("snapshot data changed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
