"""Fail when a built wheel does not contain the web console.

    uv build --wheel && python scripts/check_wheel_ui.py dist/*.whl

The console's files are git-ignored build output that Hatch includes through its ``artifacts``
setting. A wheel built before ``npm --prefix web run build`` silently has no console; release
builds run this check so that cannot ship.
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

INDEX = "rag_engine/api/ui_static/index.html"
ASSETS = "rag_engine/api/ui_static/assets/"


def missing_ui(wheel: Path) -> list[str]:
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
    problems: list[str] = []
    if INDEX not in names:
        problems.append(f"{INDEX} is missing")
    if not any(name.startswith(ASSETS) and name.endswith(".js") for name in names):
        problems.append(f"no JavaScript bundle under {ASSETS}")
    return problems


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: check_wheel_ui.py WHEEL [WHEEL ...]", file=sys.stderr)
        return 2
    failed = False
    for arg in argv:
        for problem in missing_ui(Path(arg)):
            print(f"{arg}: {problem}", file=sys.stderr)
            failed = True
    if not failed:
        print("web console present in", ", ".join(argv))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
