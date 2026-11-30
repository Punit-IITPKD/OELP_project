"""Versioned signing keys for durable Phase 10 analytical evidence."""
from __future__ import annotations

import os
import re

from src.phase10.ingestion import EngineError


LEGACY_SESSION_KEY_VERSION = "legacy-session-secret"
_VERSION = re.compile(r"^v([1-9][0-9]*)$")


def active_key_version() -> str:
    version = os.getenv("OELP_ANALYTICAL_CURRENT_KEY_VERSION", "").strip().lower()
    if not _VERSION.fullmatch(version):
        raise EngineError("The analytical signing key version is unavailable.", code="invalid_transition")
    signing_key(version)
    return version


def signing_key(version: str) -> bytes:
    if version == LEGACY_SESSION_KEY_VERSION:
        value = os.getenv("SESSION_SECRET", "")
    else:
        match = _VERSION.fullmatch(version)
        if not match:
            raise EngineError("The analytical signing key version is unsupported.", code="invalid_transition")
        value = os.getenv(f"OELP_ANALYTICAL_SIGNING_KEY_V{match.group(1)}", "")
    key = value.encode("utf-8")
    if len(key) < 32:
        raise EngineError("The configured analytical signing key is unavailable.", code="invalid_transition")
    return key
