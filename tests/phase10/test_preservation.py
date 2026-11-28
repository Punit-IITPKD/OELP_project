import hashlib
import json
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
MANIFEST = json.loads((ROOT / "docs/phase10/preservation.json").read_text(encoding="utf-8"))


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT).decode("utf-8")


def test_protected_baseline_inventory():
    tree = {}
    for row in git("ls-tree", "-rz", MANIFEST["baseline"]).rstrip("\0").split("\0"):
        metadata, path = row.split("\t")
        tree[path] = metadata.split()[2]
    protected = MANIFEST["tracked_protected"]
    assert set(tree) == set(protected) | set(MANIFEST["other_baseline_paths"])
    assert set(protected).isdisjoint(MANIFEST["other_baseline_paths"])
    assert all(tree[path] == record["git_blob"] for path, record in protected.items())
    assert git("diff", "--name-only", MANIFEST["baseline"], "--", *protected) == ""


@pytest.mark.parametrize("path", MANIFEST["local_ignored_protected"])
def test_local_research_backups_when_present(path):
    file = ROOT / path
    if not file.is_file():
        pytest.skip("Local ignored research backup is not distributed in Git")
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    assert digest == MANIFEST["local_ignored_protected"][path]
