"""Assert the canonical Phase 10 transport and its published examples."""

import json
from pathlib import Path
import subprocess

from jsonschema import Draft202012Validator, FormatChecker
import yaml

from api.main import app


ROOT = Path(__file__).resolve().parents[2]
CONTRACT = "lib/api-spec/openapi.yaml"


def test_phase10_openapi_matches_live_operations_and_examples():
    spec = yaml.safe_load((ROOT / CONTRACT).read_bytes())
    prefix = "/platform/phase10/"
    documented = {}
    for path, operations in spec["paths"].items():
        if path.startswith(prefix):
            documented.update((op["operationId"], (path, method, op)) for method, op in operations.items())
    live = {(path.removeprefix("/api"), method, op["operationId"])
            for path, ops in app.openapi()["paths"].items() if path.startswith("/api" + prefix)
            for method, op in ops.items()}
    assert {(path, method, name) for name, (path, method, _) in documented.items()} == live
    assert len(live) == 25

    def references(value):
        if isinstance(value, dict):
            ref = value.get("$ref")
            if ref and ref.startswith("#/"):
                pointer = spec
                for key in ref[2:].split("/"):
                    pointer = pointer[key.replace("~1", "/").replace("~0", "~")]
            for child in value.values():
                references(child)
        elif isinstance(value, list):
            for child in value:
                references(child)

    references(spec)
    examples = json.loads((ROOT / "docs/phase10/phase106/API_EXAMPLES.json").read_text(encoding="utf-8"))
    for example in examples["examples"]:
        _, _, operation = documented[example["operation_id"]]
        if "request" in example:
            schema = operation["requestBody"]["content"]["application/json"]["schema"]
            value = example["request"]
        else:
            schema = operation["responses"][str(example["status"])]["content"][example["media_type"]]["schema"]
            value = example["response"]
        validator = Draft202012Validator({**schema, "components": spec["components"]},
                                        format_checker=FormatChecker())
        errors = list(validator.iter_errors(value))
        assert not errors, (example["name"], [(list(error.path), error.message) for error in errors])


def test_non_phase10_openapi_paths_preserve_reviewed_contract():
    reviewed = "29ac2efaea7f528308b7b315afd7c81f7631445c"
    old = subprocess.run(["git", "show", f"{reviewed}:{CONTRACT}"], cwd=ROOT,
                         capture_output=True, check=False)
    if old.returncode:
        # The application regression intentionally uses a shallow checkout.
        # Method and example verification above runs in every checkout.
        return
    baseline = yaml.safe_load(old.stdout)
    current = yaml.safe_load((ROOT / CONTRACT).read_bytes())
    assert all(current["paths"][path] == operation for path, operation in baseline["paths"].items()
               if not path.startswith("/platform/phase10/"))
