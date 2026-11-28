#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

export PYTHONPATH="$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"
export OELP_HOSTED_MODE=1

exec uv run --no-project --python 3.11 --with-requirements requirements-ci.txt \
  python -m api.platform.worker
