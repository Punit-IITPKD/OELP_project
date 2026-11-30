from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import logging
from itertools import islice
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile
from urllib.parse import quote, urlsplit

import httpx

from sqlalchemy import text


class PlatformStorageUnavailable(RuntimeError):
    pass


OBJECT_NAMESPACE = "oelp-platform/"
MAX_LIST_RESULTS = 1000
LOOPBACK_HOSTS = {"127.0.0.1", "::1"}
STORAGE_CREDENTIAL_ENV = {"OELP_STORAGE_S3_ACCESS_KEY_ID", "OELP_STORAGE_S3_SECRET_ACCESS_KEY"}
_NAME = re.compile(r"[a-z0-9_-][a-z0-9._-]{0,127}")
_WINDOWS_DEVICES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                    *(f"lpt{i}" for i in range(1, 10))}


@dataclass(frozen=True)
class PrivateObject:
    name: str


def _address(key, *, prefix=False):
    if not isinstance(key, str) or not key.startswith(OBJECT_NAMESPACE) or len(key) > 512:
        raise PlatformStorageUnavailable("Invalid private object address.")
    names = (key.removesuffix("/") if prefix else key).split("/")
    if (len(names) < 2 and not prefix) or any(
        not _NAME.fullmatch(name) or name.endswith(".") or name.partition(".")[0] in _WINDOWS_DEVICES
        for name in names
    ):
        raise PlatformStorageUnavailable("Invalid private object address.")
    if prefix and not key.endswith("/"):
        raise PlatformStorageUnavailable("Private listing requires a directory prefix.")
    return names


def _listing(prefix, start_offset, max_results):
    _address(prefix, prefix=True)
    if type(max_results) is not int or not 1 <= max_results <= MAX_LIST_RESULTS:
        raise PlatformStorageUnavailable("Private listing limit is invalid.")
    if start_offset is not None and (
        not isinstance(start_offset, str) or len(start_offset) > 512 or not start_offset.startswith(prefix)
    ):
        raise PlatformStorageUnavailable("Private listing offset is outside the prefix.")


def _is_link(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


class FilesystemPrivateStorage:
    """Single-host private storage for isolated test or loopback staging."""

    def __init__(self, directory):
        root = Path(directory)
        repository = Path(__file__).resolve().parents[2]
        if (not directory or not root.is_absolute() or not root.is_dir() or root != root.resolve()
            or root.is_relative_to(repository) or _is_link(root)):
            raise PlatformStorageUnavailable("A dedicated private storage directory outside the checkout is required.")
        if os.name == "posix":
            info = root.stat()
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise PlatformStorageUnavailable("Private storage directory must be owned by this user and mode 0700.")
        elif os.name == "nt":
            profile_data = os.getenv("LOCALAPPDATA")
            if not profile_data or root == Path(profile_data).resolve() or not root.is_relative_to(Path(profile_data).resolve()):
                raise PlatformStorageUnavailable("Private storage directory must be inside this user's Local AppData.")
        else:
            raise PlatformStorageUnavailable("Filesystem storage is unsupported on this host.")
        self.root = root
        if os.name == "nt":
            # Native paths avoid Windows' legacy 260-character limit for artifact keys.
            native = str(root)
            if native.startswith("\\\\"):
                native = "\\\\?\\UNC" + native[1:]
            else:
                native = "\\\\?\\" + native
            self._filesystem_root = Path(native)
        else:
            self._filesystem_root = root

    def _path(self, names, *, create_parents=False):
        path = self._filesystem_root
        for index, name in enumerate(names):
            path = path / name
            if create_parents and index < len(names) - 1:
                path.mkdir(mode=0o700, exist_ok=True)
            try:
                if _is_link(path):
                    raise PlatformStorageUnavailable("Private object address cannot follow filesystem links.")
            except FileNotFoundError:
                pass
        return path

    def upload_from_bytes(self, key, data):
        path = self._path(_address(key), create_parents=True)
        with NamedTemporaryFile(dir=self._filesystem_root, delete=False) as handle:
            temporary = Path(handle.name)
            try:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            except BaseException:
                handle.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def download_as_bytes(self, key):
        path = self._path(_address(key))
        if not path.is_file():
            raise FileNotFoundError
        return path.read_bytes()

    def exists(self, key):
        return self._path(_address(key)).is_file()

    def delete(self, key, *, ignore_not_found=False):
        self._path(_address(key)).unlink(missing_ok=ignore_not_found)

    def list(self, *, prefix, start_offset=None, max_results):
        _listing(prefix, start_offset, max_results)
        path = self._path(_address(prefix, prefix=True))
        offset = start_offset or ""

        def walk(directory, base):
            try:
                with os.scandir(directory) as entries:
                    ordered = sorted(
                        (entry.name + ("/" if entry.is_dir(follow_symlinks=False) else ""), entry.path)
                        for entry in entries if not entry.is_symlink()
                    )
            except FileNotFoundError:
                return
            for name, item in ordered:
                key = base + name
                if _is_link(Path(item)):
                    continue
                if name.endswith("/"):
                    if key >= offset or offset.startswith(key):
                        yield from walk(item, key)
                elif key >= offset and Path(item).is_file():
                    yield PrivateObject(key)

        return list(islice(walk(path, prefix), max_results))


class SupabasePrivateStorage:
    """Signed, bucket- and prefix-bound requests using Supabase's S3 API."""

    def __init__(self, endpoint, bucket, region, access_key, secret_key, *, project):
        from boto3.session import Session
        from botocore.config import Config

        parsed = urlsplit(endpoint)
        hostname = parsed.hostname or ""
        match = re.fullmatch(r"([a-z0-9]{20})(?:\.storage)?\.supabase\.co", hostname)
        if (not match or project != match[1] or parsed.netloc != hostname or parsed.scheme != "https"
            or parsed.path.rstrip("/") != "/storage/v1/s3" or parsed.query or parsed.fragment
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", bucket)
            or not re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]+)+-[0-9]", region)
            or not access_key or not secret_key):
            raise PlatformStorageUnavailable("Supabase private storage configuration is invalid.")
        self.project = project
        self.bucket = bucket
        self.s3 = Session(aws_access_key_id=access_key, aws_secret_access_key=secret_key,
                          region_name=region).client(
            "s3", endpoint_url=endpoint.rstrip("/"),
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                          connect_timeout=5, read_timeout=60,
                          retries={"mode": "standard", "total_max_attempts": 3},
                          request_checksum_calculation="when_required",
                          response_checksum_validation="when_required"),
        )

    def upload_from_bytes(self, key, data):
        _address(key)
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType="application/octet-stream")

    def download_as_bytes(self, key):
        _address(key)
        with self.s3.get_object(Bucket=self.bucket, Key=key)["Body"] as body:
            return body.read()

    def exists(self, key):
        from botocore.exceptions import ClientError

        _address(key)
        try:
            self.s3.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise
        return True

    def delete(self, key, *, ignore_not_found=False):
        _address(key)
        if not ignore_not_found and not self.exists(key):
            raise FileNotFoundError
        self.s3.delete_object(Bucket=self.bucket, Key=key)

    def list(self, *, prefix, start_offset=None, max_results):
        _listing(prefix, start_offset, max_results)
        args = {"Bucket": self.bucket, "Prefix": prefix, "MaxKeys": max_results}
        if start_offset is not None:
            args["StartAfter"] = start_offset
        page = self.s3.list_objects_v2(**args)
        entries = page.get("Contents", ())
        if len(entries) > max_results or any(not entry["Key"].startswith(prefix) for entry in entries):
            raise PlatformStorageUnavailable("Supabase returned an out-of-scope storage listing.")
        return [PrivateObject(entry["Key"]) for entry in entries]

    def public_access_denied(self, key):
        _address(key)
        url = f"https://{self.project}.supabase.co/storage/v1/object/public/{self.bucket}/{quote(key)}"
        with httpx.stream("GET", url, timeout=8, follow_redirects=False, trust_env=False) as response:
            if response.status_code in {401, 403, 404}:
                return True
            if response.status_code != 400:
                return False
            # Supabase's legacy API wraps some storage errors in HTTP 400.
            try:
                error = json.loads(next(response.iter_bytes(2048), b""))
            except ValueError:
                return False
            return isinstance(error, dict) and (
                str(error.get("statusCode")), error.get("code")
            ) in {("404", "NoSuchBucket"), ("404", "NoSuchKey"), ("403", "AccessDenied")}


@lru_cache(maxsize=1)
def _client():
    try:
        provider = os.getenv("OELP_STORAGE_PROVIDER", "replit")
        if provider == "filesystem":
            if (os.getenv("PLATFORM_TEST_DATABASE") != "1"
                and (os.getenv("OELP_PRIVATE_STAGING") != "1"
                     or os.getenv("OELP_BIND_HOST") not in LOOPBACK_HOSTS)):
                raise PlatformStorageUnavailable("Filesystem storage requires isolated test or loopback staging mode.")
            return FilesystemPrivateStorage(os.getenv("OELP_STORAGE_DIRECTORY", ""))
        if provider == "supabase-s3":
            return SupabasePrivateStorage(
                os.getenv("OELP_STORAGE_S3_ENDPOINT", ""), os.getenv("OELP_STORAGE_S3_BUCKET", ""),
                os.getenv("OELP_STORAGE_S3_REGION", ""), os.getenv("OELP_STORAGE_S3_ACCESS_KEY_ID", ""),
                os.getenv("OELP_STORAGE_S3_SECRET_ACCESS_KEY", ""),
                project=os.getenv("OELP_SUPABASE_PROJECT_REF", ""),
            )
        if provider == "replit":
            from replit.object_storage import Client

            return Client()
        raise PlatformStorageUnavailable("Unknown private storage provider.")
    except PlatformStorageUnavailable:
        raise
    except Exception as error:
        raise PlatformStorageUnavailable("Private file storage is unavailable.") from error


def _log_storage_failure(operation: str, error: Exception) -> None:
    # Provider exceptions can contain signed URLs, private object addresses, or credentials.
    provider = os.getenv("OELP_STORAGE_PROVIDER", "replit")
    failures = []
    for _ in range(4):
        code = getattr(error, "errno", None)
        failures.append(f"{type(error).__name__}[errno={code}]" if type(code) is int else type(error).__name__)
        error = error.__cause__
        if error is None:
            break
    logging.getLogger(__name__).warning(
        "Private storage failed: operation=%s provider=%s causes=%s", operation,
        provider if provider in {"filesystem", "supabase-s3", "replit"} else "unknown",
        " -> ".join(failures),
    )


def upload_private(object_key: str, data: bytes) -> None:
    try:
        _client().upload_from_bytes(object_key, data)
    except PlatformStorageUnavailable as error:
        _log_storage_failure("upload", error)
        raise
    except Exception as error:
        _log_storage_failure("upload", error)
        raise PlatformStorageUnavailable("Private file storage is unavailable.") from error


def download_private(object_key: str) -> bytes:
    try:
        return _client().download_as_bytes(object_key)
    except PlatformStorageUnavailable as error:
        _log_storage_failure("download", error)
        raise
    except Exception as error:
        _log_storage_failure("download", error)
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
