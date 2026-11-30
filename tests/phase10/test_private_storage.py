from hashlib import sha256
import io
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from botocore.response import StreamingBody
from botocore.stub import Stubber
import httpx
import pytest

from api.platform import readiness, storage


PROJECT = "abcdefghijklmnopqrst"
PREFIX = "oelp-platform/phase10-results/genuine-synthetic-workspace/"
DIAGNOSTIC_KEY = PREFIX + "probe"


@pytest.fixture
def local_storage(monkeypatch):
    parent = os.environ.get("LOCALAPPDATA") if os.name == "nt" else None
    with TemporaryDirectory(prefix="oelp-storage-test-", dir=parent) as tmp:
        folder = Path(tmp).resolve()
        monkeypatch.setenv("OELP_STORAGE_PROVIDER", "filesystem")
        monkeypatch.setenv("OELP_STORAGE_DIRECTORY", str(folder))
        monkeypatch.setenv("PLATFORM_TEST_DATABASE", "1")
        storage._client.cache_clear()
        try:
            yield storage._client()
        finally:
            storage._client.cache_clear()


def test_filesystem_storage_roundtrip_process_restart_and_bounded_inventory(local_storage):
    payload = b"synthetic-private-object"
    keys = [PREFIX + item for item in ("a/w", "a-b", "b", "c", "d")]
    for key in keys:
        storage.upload_private(key, payload)
    storage.upload_private("oelp-platform/phase10-results/other-workspace/a", b"other")
    assert [entry.name for entry in local_storage.list(prefix=PREFIX, max_results=2)] == [
        PREFIX + "a-b", PREFIX + "a/w",
    ]
    assert [entry.name for entry in local_storage.list(
        prefix=PREFIX, start_offset=PREFIX + "a/w", max_results=3,
    )] == [PREFIX + "a/w", PREFIX + "b", PREFIX + "c"]
    script = (
        "from hashlib import sha256; from api.platform.storage import download_private; "
        "import sys; print(sha256(download_private(sys.argv[1])).hexdigest())"
    )
    restarted = subprocess.run([sys.executable, "-c", script, keys[0]], capture_output=True, text=True, check=True)
    assert restarted.stdout.strip() == sha256(payload).hexdigest()
    assert local_storage.exists(keys[0])
    storage.delete_private(keys[0])
    storage.delete_private(keys[0])
    assert not local_storage.exists(keys[0])
    assert readiness.storage_smoke() == {
        "status": readiness.READY, "write": True, "read": True, "digest": True,
        "exists": True, "bounded_listing": True, "delete": True, "public_access": readiness.UNKNOWN,
    }
    assert local_storage.list(prefix=readiness.DIAGNOSTIC_PREFIX, max_results=1) == []


@pytest.mark.parametrize("key", [
    "other-namespace/probe", "oelp-platform/../outside", "oelp-platform//empty",
    "oelp-platform/abs\\path", "oelp-platform/device/aux.txt", "oelp-platform/drive:c",
    "oelp-platform/percent%2e", "oelp-platform/trailing-dot.",
])
def test_filesystem_rejects_invalid_object_path(local_storage, key):
    with pytest.raises(storage.PlatformStorageUnavailable, match="Invalid private object address"):
        local_storage.upload_from_bytes(key, b"cannot-escape")


def test_filesystem_rejects_links_and_unbounded_or_cross_prefix_listing(local_storage):
    with pytest.raises(storage.PlatformStorageUnavailable):
        local_storage.list(prefix=PREFIX, max_results=5000)
    with pytest.raises(storage.PlatformStorageUnavailable):
        local_storage.list(prefix=PREFIX, start_offset="oelp-platform/other/secret", max_results=1)
    if os.name == "posix":
        (local_storage.root / "oelp-platform").mkdir(exist_ok=True)
        (local_storage.root / "oelp-platform" / "unsafe").symlink_to(local_storage.root)
        with pytest.raises(storage.PlatformStorageUnavailable, match="cannot follow"):
            local_storage.upload_from_bytes("oelp-platform/unsafe/test", b"cannot-escape")


def test_inventory_can_advance_past_an_unsupported_object_name(local_storage):
    conventional = PREFIX + "valid"
    unsupported = PREFIX + "Unexpected"
    storage.upload_private(conventional, b"valid")
    (local_storage.root / unsupported).write_bytes(b"unsupported external object")
    assert local_storage.list(prefix=PREFIX, max_results=1) == [storage.PrivateObject(unsupported)]
    assert local_storage.list(prefix=PREFIX, start_offset=unsupported, max_results=2) == [
        storage.PrivateObject(unsupported), storage.PrivateObject(conventional),
    ]
    with pytest.raises(storage.PlatformStorageUnavailable, match="Invalid private object address"):
        local_storage.download_as_bytes(unsupported)


def test_filesystem_preserves_long_artifact_addresses(local_storage):
    key = PREFIX + "/".join(["a" * 64, "b" * 64, "c" * 64, "d" * 64])
    native_path = local_storage._filesystem_root / key
    try:
        local_storage.upload_from_bytes(key, b"long immutable object")
        assert local_storage.download_as_bytes(key) == b"long immutable object"
        assert local_storage.list(prefix=PREFIX, max_results=1) == [storage.PrivateObject(key)]
        local_storage.delete(key)
        assert not local_storage.exists(key)
    finally:
        local_storage.delete(key, ignore_not_found=True)
        # Windows' tempfile cleanup uses a legacy path without the native prefix.
        for parent in native_path.parents[:3]:
            if parent.exists():
                parent.rmdir()


def test_filesystem_rejected_in_unscoped_runtime(local_storage, monkeypatch):
    monkeypatch.delenv("PLATFORM_TEST_DATABASE")
    monkeypatch.setenv("OELP_PRIVATE_STAGING", "1")
    monkeypatch.setenv("OELP_BIND_HOST", "0.0.0.0")
    storage._client.cache_clear()
    with pytest.raises(storage.PlatformStorageUnavailable, match="isolated test or loopback staging"):
        storage._client()


def _supabase(**kwargs):
    return storage.SupabasePrivateStorage(
        kwargs.get("endpoint", f"https://{PROJECT}.storage.supabase.co/storage/v1/s3"),
        "oelp-private", "ap-southeast-2", "controlled-test-id", "controlled-test-key",
        project=kwargs.get("project", PROJECT),
    )


def test_supabase_storage_uses_signed_bounded_bucket_operations_and_reports_missing():
    client = _supabase()
    payload = b"synthetic-private-object"
    object_args = {"Bucket": "oelp-private", "Key": DIAGNOSTIC_KEY}
    assert client.s3.meta.config.s3["addressing_style"] == "path"
    assert client.s3.meta.config.signature_version == "s3v4"
    with Stubber(client.s3) as server:
        server.add_response("put_object", {}, {**object_args, "Body": payload, "ContentType": "application/octet-stream"})
        server.add_response("get_object", {"Body": StreamingBody(io.BytesIO(payload), len(payload))}, object_args)
        server.add_response("head_object", {}, object_args)
        server.add_response("list_objects_v2", {"Contents": [{"Key": DIAGNOSTIC_KEY}]}, {
            "Bucket": "oelp-private", "Prefix": PREFIX, "MaxKeys": 2, "StartAfter": PREFIX + "a",
        })
        server.add_response("delete_object", {}, object_args)
        server.add_client_error("head_object", service_error_code="404", http_status_code=404, expected_params=object_args)
        client.upload_from_bytes(DIAGNOSTIC_KEY, payload)
        assert client.download_as_bytes(DIAGNOSTIC_KEY) == payload
        assert client.exists(DIAGNOSTIC_KEY)
        assert client.list(prefix=PREFIX, start_offset=PREFIX + "a", max_results=2) == [storage.PrivateObject(DIAGNOSTIC_KEY)]
        client.delete(DIAGNOSTIC_KEY, ignore_not_found=True)
        assert not client.exists(DIAGNOSTIC_KEY)
        server.assert_no_pending_responses()


@pytest.mark.parametrize("endpoint,project", [
    (f"http://{PROJECT}.supabase.co/storage/v1/s3", PROJECT),
    (f"https://{PROJECT}.supabase.co@other.example/storage/v1/s3", PROJECT),
    (f"https://{PROJECT}.supabase.co/storage/v1/s3", "otherproject01234567"),
    (f"https://{PROJECT}.supabase.co/storage/v1/s3?parameter=value", PROJECT),
])
def test_supabase_rejects_mismatched_project_or_untrusted_endpoint(endpoint, project):
    with pytest.raises(storage.PlatformStorageUnavailable, match="configuration is invalid"):
        _supabase(endpoint=endpoint, project=project)


@pytest.mark.parametrize("status,body,denied", [
    (200, b"", False), (302, b"", False), (404, b"", True), (503, b"", False),
    (400, b'{"statusCode":"404","code":"NoSuchBucket"}', True),
    (400, b'{"statusCode":"400","code":"BadRequest"}', False), (400, b"invalid JSON", False),
])
def test_supabase_privacy_probe_has_no_credentials_or_redirect(monkeypatch, status, body, denied):
    import contextlib

    @contextlib.contextmanager
    def stream(method, url, **options):
        assert method == "GET"
        assert url == f"https://{PROJECT}.supabase.co/storage/v1/object/public/oelp-private/{DIAGNOSTIC_KEY}"
        assert options == {"timeout": 8, "follow_redirects": False, "trust_env": False}
        yield httpx.Response(status, content=body)

    monkeypatch.setattr(storage.httpx, "stream", stream)
    assert _supabase().public_access_denied(DIAGNOSTIC_KEY) is denied

def test_storage_failure_diagnostics_keep_paths_and_provider_messages_private(monkeypatch, caplog):
    import errno

    from api.platform import storage

    class UnavailableStore:
        def download_as_bytes(self, key):
            raise FileNotFoundError(errno.ENOENT, "private provider message", key)

    monkeypatch.setenv("OELP_STORAGE_PROVIDER", "filesystem")
    monkeypatch.setattr(storage, "_client", lambda: UnavailableStore())
    with pytest.raises(storage.PlatformStorageUnavailable):
        storage.download_private("private-object-key")
    assert "operation=download provider=filesystem causes=FileNotFoundError[errno=2]" in caplog.text
    assert "private provider message" not in caplog.text
    assert "private-object-key" not in caplog.text
