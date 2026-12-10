#!/usr/bin/env python3
"""Rerunnable compressed-KP1 (C record) acceptance for rackcache.

Runs the full duty scenario described in the task brief against a fresh
temporary SQLite database by default.  Standard library + the project source
tree only; no network and no third-party packages.

Examples
--------
    python3 scripts/verify_c_tape.py
    python3 scripts/verify_c_tape.py --db /tmp/rackcache-c.db --json
    PYTHONPATH=src python3 -m rackcache verify-c
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

from rackcache.cverify import main  # noqa: E402

if __name__ == '__main__':
    raise SystemExit(main())
