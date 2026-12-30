#!/usr/bin/env python3

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

try:
    from mp3player.__main__ import entry
except ModuleNotFoundError as exc:
    if exc.name != "mp3player":
        raise
    print(
        f"Could not find the 'mp3player' folder next to run.py in:\n  {HERE}\n\n"
        "Download the whole project again, for example as a zip from its GitHub page,\n"
        "and keep its folders as they are.",
        file=sys.stderr,
    )
    raise SystemExit(2)

if __name__ == "__main__":
    raise SystemExit(entry())
