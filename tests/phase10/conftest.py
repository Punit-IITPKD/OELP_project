"""Keep the immutable preservation baseline available in shallow CI checkouts."""

import json
import subprocess
from pathlib import Path

import pytest


@pytest.fixture(scope="session", autouse=True)
def preservation_baseline():
    root = Path(__file__).resolve().parents[2]
    manifest = json.loads((root / "docs/phase10/preservation.json").read_text(encoding="utf-8"))
    baseline = manifest["baseline"]
    available = subprocess.run(
        ["git", "cat-file", "-e", f"{baseline}^{{commit}}"],
        cwd=root, capture_output=True, check=False,
    )
    if available.returncode:
        subprocess.run(
            ["git", "fetch", "--no-tags", "--depth=1", "origin", baseline],
            cwd=root, check=True, timeout=60,
        )
