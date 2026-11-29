#!/usr/bin/env python3
"""Production-only PostgreSQL operator entry point."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.platform.provisioning import cli

if __name__ == "__main__":
    raise SystemExit(cli())

