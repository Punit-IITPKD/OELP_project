from __future__ import annotations

from functools import lru_cache
import hashlib

from sqlalchemy import text


class PlatformStorageUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _client():
    try:
        from replit.object_storage import Client

        return Client()
    except Exception as error:
        raise PlatformStorageUnavailable("Private file storage is unavailable.") from error


def upload_private(object_key: str, data: bytes) -> None:
    try:
        _client().upload_from_bytes(object_key, data)
    except PlatformStorageUnavailable:
        raise
    except Exception as error:
        raise PlatformStorageUnavailable("Private file storage is unavailable.") from error


def download_private(object_key: str) -> bytes:
    try:
        return _client().download_as_bytes(object_key)
    except PlatformStorageUnavailable:
        raise
    except Exception as error:
        raise PlatformStorageUnavailable("Private file storage is unavailable.") from error


def delete_private(object_key: str) -> None:
    try:
        _client().delete(object_key, ignore_not_found=True)
    except PlatformStorageUnavailable:
        raise
    except Exception as error:
        raise PlatformStorageUnavailable("Private file storage is unavailable.") from error

def lock_private_address(session, key: str) -> None:
    """Serialize private object creation and verified reconciliation until metadata commits."""
    lock = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)
    session.execute(text("SELECT pg_advisory_xact_lock(:lock_key)"), {"lock_key": lock})
