#!/usr/bin/env python3
"""Wrapper para `uv run cli.py`."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from meshbaker.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
