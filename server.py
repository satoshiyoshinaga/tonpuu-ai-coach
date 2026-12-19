#!/usr/bin/env python3
"""Compatibility CLI entry point for coach.server (use `tonpuu-server` or `python3 server.py`)."""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from coach.server import *  # noqa: F401,F403
from coach.server import main

if __name__ == "__main__":
    main()
