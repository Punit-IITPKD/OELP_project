import pytest

from api.platform import phase10_result_service as result_service
from api.platform.phase10_result_routes import _without_internal_references
from src.phase10.ingestion import EngineError


def test_private_result_storage_is_scoped_and_content_immutable(monkeypatch):
    objects: dict[str, bytes] = {}

    class FakeClient:
        def exists(self, key: str) -> bool:
            return key in objects

    monkeypatch.setattr(result_service, "_client", FakeClient)
    monkeypatch.setattr(result_service, "upload_private", lambda key, payload: objects.__setitem__(key, payload))
    monkeypatch.setattr(result_service, "download_private", lambda key: objects[key])
    monkeypatch.setattr(result_service, "delete_private", lambda key: objects.pop(key, None))

    workspace_id = "37ad4b15-a87b-47cb-af81-503f202b1a30"
    artifact_id = "a" * 64
    callbacks: list[str] = []
    storage = result_service.ReplitPrivateResultStorage(workspace_id, on_write=callbacks.append)
    payload = b"synthetic signed result payload"

    storage.write(artifact_id, payload)
    storage.write(artifact_id, payload)

    key = f"oelp-platform/phase10-results/{workspace_id}/{artifact_id}"
    assert storage.read(artifact_id) == payload
    assert list(objects) == [key]
    assert callbacks == [key]
    assert result_service.ReplitPrivateResultStorage(
        "a71067fb-7648-480c-b655-2a75e4c3a838"
    ).object_key(artifact_id) != key

    objects[key] = b"different bytes"
    with pytest.raises(EngineError, match="immutable"):
        storage.write(artifact_id, payload)
    with pytest.raises(EngineError, match="address"):
        storage.read("../outside")


def test_customer_lookup_digest_is_secret_keyed_and_result_scoped(monkeypatch):
    monkeypatch.setenv("OELP_ANALYTICAL_CURRENT_KEY_VERSION", "v1")
    monkeypatch.setenv("OELP_ANALYTICAL_SIGNING_KEY_V1", "synthetic-analytical-key-with-at-least-32-characters")
    monkeypatch.setenv("SESSION_SECRET", "different-session-cookie-key-with-at-least-32-characters")
    workspace_id = "37ad4b15-a87b-47cb-af81-503f202b1a30"
    first_result = "f8b4f894-4abd-42a0-a02c-011b1f59e437"
    second_result = "f3f5bf4e-b6a7-4fa1-b3c3-0215f82c1092"
    customer = "synthetic-customer-41"

    first = result_service.customer_lookup_digest(workspace_id, first_result, customer)
    assert len(first) == 64
    assert first != result_service.customer_lookup_digest(workspace_id, second_result, customer)
    assert first != result_service.customer_lookup_digest(
        "a71067fb-7648-480c-b655-2a75e4c3a838", first_result, customer
    )


def test_analytical_signatures_survive_session_key_rotation_and_keep_old_key_versions(monkeypatch):
    workspace_id = "37ad4b15-a87b-47cb-af81-503f202b1a30"
    monkeypatch.setenv("OELP_ANALYTICAL_CURRENT_KEY_VERSION", "v1")
    monkeypatch.setenv("OELP_ANALYTICAL_SIGNING_KEY_V1", "synthetic-analytical-key-v1-with-at-least-32-characters")
    monkeypatch.setenv("SESSION_SECRET", "session-key-before-rotation-with-at-least-32-characters")
    original = result_service.production_context(workspace_id, analysis_id="analysis-1")

    monkeypatch.setenv("SESSION_SECRET", "session-key-after-rotation-with-at-least-32-characters")
    restored = result_service.production_context(workspace_id, analysis_id="analysis-1")
    assert restored.secret == original.secret

    monkeypatch.setenv("OELP_ANALYTICAL_SIGNING_KEY_V2", "synthetic-analytical-key-v2-with-at-least-32-characters")
    monkeypatch.setenv("OELP_ANALYTICAL_CURRENT_KEY_VERSION", "v2")
    current = result_service.production_context(workspace_id, analysis_id="analysis-1")
    assert current.secret != original.secret
    assert result_service.production_context(
        workspace_id, analysis_id="analysis-1", signing_key_version="v1"
    ).secret == original.secret


def test_public_result_projection_hides_internal_object_references():
    projected = _without_internal_references({
        "section_artifact_counts": {"forecasts": 2},
        "artifact": {"artifact_id": "private-reference"},
        "rows": [{"artifact_id": "private-reference", "customer_id": "synthetic-1"}],
        "object_key": "oelp-platform/private",
        "nested": {"value": 0.42},
    })

    assert projected == {
        "section_artifact_counts": {"forecasts": 2},
        "rows": [{"customer_id": "synthetic-1"}],
        "nested": {"value": 0.42},
    }
