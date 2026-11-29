"""Keep the immutable preservation baseline available in shallow CI checkouts."""

import json
import os
import subprocess
from pathlib import Path

import pytest


def pytest_configure():
    os.environ.setdefault("OELP_ANALYTICAL_CURRENT_KEY_VERSION", "v1")
    os.environ.setdefault(
        "OELP_ANALYTICAL_SIGNING_KEY_V1",
        "oelp-local-test-only-key-do-not-use-outside-automated-tests",
    )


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
