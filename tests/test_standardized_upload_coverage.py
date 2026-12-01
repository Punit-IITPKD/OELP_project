from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from api.platform.standardized_upload import _confirmed_purchase_coverage


@pytest.mark.parametrize("adjustment_date, covered", [
    ("2025-01-10", True), ("2025-01-31", True), ("2025-02-01", False), ("2024-12-31", False),
])
def test_standardized_confirmed_purchase_coverage_with_adjustments(adjustment_date, covered):
    table = SimpleNamespace(records=lambda: iter([
        {"PurchaseDate": "2025-01-01", "TransactionType": "Purchase"},
        {"PurchaseDate": "2025-01-31", "TransactionType": "Purchase"},
        {"PurchaseDate": adjustment_date, "TransactionType": "Cancellation"},
    ]))
    policy = SimpleNamespace(source_timezone="UTC", field_map={
        "occurred_at": "PurchaseDate", "event_kind": "TransactionType",
    })
    coverage = _confirmed_purchase_coverage(table, policy)
    if not covered:
        assert coverage is None
        return
    assert coverage.boundary_source == "user_confirmed"
    assert coverage.observed.start == datetime(2025, 1, 1, tzinfo=timezone.utc)
    assert coverage.observed.end_exclusive == datetime(2025, 2, 1, tzinfo=timezone.utc)
