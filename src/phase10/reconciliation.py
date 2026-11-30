"""Scoped reconciliation and deterministic canonical event normalization."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
from statistics import quantiles
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, ValidationError

from .common import Artifact, Contract, Currency, Digest, Limitation, Money, NonnegativeInt, TimeRange, Token, UtcTime
from .data import CanonicalDataset, CanonicalTransaction, Coverage, QualityIssue, QualityReport, Transformation
from .ingestion import (
    EMAIL, LEAKAGE, PHONE, SENSITIVE, AnalysisContext, ConfirmedMapping, EngineError,
    Table, key, parse_number, parse_time, stable_hash,
)


class MergePlan(Contract):
    source_ids: list[Token] = Field(min_length=1)
    customer_namespace: Token
    event_namespace: Token
    business_scope: Token
    compatibility_confirmed: bool
    coverage: Coverage | None = None
    monetary_semantics_confirmed: bool = False


class JoinRule(Contract):
    left_source: Token
    right_source: Token
    left_keys: list[Token] = Field(min_length=1)
    right_keys: list[Token] = Field(min_length=1)
    right_fields: list[Token] = Field(min_length=1)
    cardinality: Literal["many_to_one", "one_to_one"]
    semantics: Literal["order_header", "point_in_time"]
    namespace_confirmed: bool
    right_available_at: Token | None = None
    right_effective_at: Token | None = None
    source_timezone: Token = "UTC"


class JoinReport(Contract):
    left_source: Token
    right_source: Token
    right_input_rows: NonnegativeInt
    input_rows: NonnegativeInt
    output_rows: NonnegativeInt
    unmatched_rows: NonnegativeInt
    cardinality: Literal["many_to_one", "one_to_one"]


def join_tables(left: Table, right: Table, plan: JoinRule, *, cutoff: datetime | None = None) -> tuple[Table, JoinReport]:
    """Join safe order attributes, or materialize a metadata view at one explicit cutoff."""
    if (left.source.source_id, right.source.source_id) != (plan.left_source, plan.right_source) or not plan.namespace_confirmed:
        raise EngineError("Join requires the confirmed source and namespace pairing")
    if len(plan.left_keys) != len(plan.right_keys) or not set(plan.left_keys) <= set(left.columns):
        raise EngineError("Join keys are missing or incompatible")
    if not set([*plan.right_keys, *plan.right_fields]) <= set(right.columns) or set(plan.right_fields) & set(left.columns):
        raise EngineError("Join fields are missing or collide with the left schema")
    if len(set(plan.right_fields)) != len(plan.right_fields) or any(
        SENSITIVE.search(key(name)) or LEAKAGE.search(key(name)) for name in plan.right_fields
    ):
        raise EngineError("Join fields must be unique and pass data minimization")
    if plan.semantics == "order_header" and (
        left.source.role != "order_lines" or right.source.role != "order_headers"
    ):
        raise EngineError("A static order join requires line and header source roles")
    if plan.semantics == "point_in_time" and (
        not cutoff or cutoff.utcoffset() != timedelta(0) or plan.right_available_at not in right.columns
    ):
        raise EngineError("Historical metadata joins require a UTC cutoff and availability column")
    index = {}
    times = set()
    for row in right.records():
        identity = tuple(row[k] for k in plan.right_keys)
        if None in identity:
            continue
        for name in plan.right_fields:
            value = row[name]
            if value is not None and (EMAIL.fullmatch(value) or PHONE.fullmatch(value)):
                raise EngineError("An approved join field contains a direct identifier")
        ordering = ()
        if plan.semantics == "point_in_time":
            try:
                original, precision = parse_time(row[plan.right_available_at], None, plan.source_timezone)
                zone = ZoneInfo(plan.source_timezone)
                available = ((original.astimezone(zone) + timedelta(days=1)).astimezone(original.tzinfo)
                             if precision == "date" else original)
                effective = parse_time(row[plan.right_effective_at], None, plan.source_timezone)[0] if plan.right_effective_at else original
            except (ValueError, KeyError, ZoneInfoNotFoundError):
                raise EngineError("Metadata timestamps are missing or invalid") from None
            if available > cutoff or effective >= cutoff:
                continue
            ordering = (effective, available)
        stamp = (identity, ordering)
        if stamp in times:
            raise EngineError("Join is ambiguous at the declared cardinality")
        times.add(stamp)
        if identity not in index or ordering > index[identity][0]:
            index[identity] = (ordering, row)
    out, seen, unmatched = [], set(), 0
    for row in left.records():
        identity = tuple(row[k] for k in plan.left_keys)
        if plan.cardinality == "one_to_one" and None not in identity and identity in seen:
            raise EngineError("Left keys violate one-to-one join cardinality")
        seen.add(identity)
        match = index.get(identity)
        unmatched += match is None
        out.append(tuple(row[name] for name in left.columns) + tuple(match[1][name] if match else None for name in plan.right_fields))
    # A historical metadata view must be created separately at each snapshot cutoff.
    out = tuple(out)
    digest = stable_hash([left.fingerprint, right.fingerprint, plan.model_dump(mode="json"), cutoff.isoformat() if cutoff else None])
    sources = tuple(dict.fromkeys([
        *left.upstream, (left.source.source_id, left.fingerprint),
        *right.upstream, (right.source.source_id, right.fingerprint),
    ]))
    metadata_fields = (*left.metadata_fields, *plan.right_fields) if plan.semantics == "point_in_time" else left.metadata_fields
    if any(name in right.metadata_fields for name in plan.right_fields):
        metadata_fields = tuple(dict.fromkeys([*metadata_fields, *(name for name in plan.right_fields if name in right.metadata_fields)]))
    return (Table(left.source, digest, (*left.columns, *plan.right_fields), out, sources, metadata_fields),
            JoinReport(left_source=left.source.source_id, right_source=right.source.source_id,
                       right_input_rows=len(right.rows), input_rows=len(left.rows),
                       output_rows=len(out), unmatched_rows=unmatched, cardinality=plan.cardinality))


class SourceLineage(Contract):
    source_id: Token
    fingerprint: Digest
    mapping_digest: Digest
    input_rows: NonnegativeInt
    upstream_sources: list[tuple[Token, Digest]]


class DatasetVersionManifest(Contract):
    dataset_version: Digest
    scope_id: Digest
    source_manifest: list[SourceLineage]
    merge_policy_digest: Digest
    preprocessing_version: Token
    code_revision: Token
    contract_version: Literal["1.0.0"]
    coverage: Coverage | None


class ReconciliationReport(Contract):
    input_source_count: NonnegativeInt
    input_rows: NonnegativeInt
    input_rows_per_source: dict[Token, NonnegativeInt]
    accepted_rows: NonnegativeInt
    rejected_rows: NonnegativeInt
    quarantined_rows: NonnegativeInt
    duplicate_rows_removed: NonnegativeInt
    conflicting_records: NonnegativeInt
    canonical_records: NonnegativeInt
    unique_purchase_events: NonnegativeInt
    money_by_currency_and_basis: dict[Token, Token]
    coverage: Coverage | None
    warnings: list[Limitation]
    quality: QualityReport
    missing_policies: list[Token]
    monetary_outliers_by_currency: dict[Token, NonnegativeInt]


@dataclass(frozen=True)
class Event:
    transaction: CanonicalTransaction
    precision: Literal["date", "timestamp"]
    business_key: tuple[str, str] | None
    lineage: tuple[tuple[str, int], ...]
    local_zone: str
    is_keyed: bool


@dataclass(frozen=True)
class ReconciliationResult:
    version: DatasetVersionManifest
    report: ReconciliationReport
    events: tuple[Event, ...] = field(repr=False)
    mapped_fields: frozenset[str]
    adjustments_complete: bool
    _seal: str = field(repr=False)
    _source_events: tuple[tuple[Event, str], ...] = field(repr=False)
    _unique_sources: int = field(repr=False)
    authorized_modules: frozenset[str]
    semantic_digest: str | None = None


def _event_fingerprint(event: Event):
    return stable_hash([event.transaction.model_dump(mode="json"), event.precision,
                        event.local_zone if event.precision == "date" else None, event.is_keyed])


def _seal(context, version, report, events, fields, adjustments_complete, source_events, unique_sources, modules, semantic_digest=None):
    fingerprints = {}
    def fingerprint(event):
        identity = id(event)
        if identity not in fingerprints:
            fingerprints[identity] = _event_fingerprint(event)
        return fingerprints[identity]
    digest = stable_hash([
        [[fingerprint(e), e.lineage, e.business_key] for e in events],
        [[fingerprint(e), e.lineage, mode] for e, mode in source_events],
        unique_sources,
    ])
    policy = stable_hash([sorted(fields), adjustments_complete, sorted(modules)])
    if semantic_digest is not None:
        policy = stable_hash([policy, semantic_digest])
    return context.version(
        "canonical-content", version.dataset_version, version.scope_id, digest,
        stable_hash(report.model_dump(mode="json")), policy,
    )


def verify_dataset(dataset, context):
    if dataset.version.scope_id != context.version("dataset-scope") or dataset._seal != _seal(
        context, dataset.version, dataset.report, dataset.events, dataset.mapped_fields,
        dataset.adjustments_complete, dataset._source_events, dataset._unique_sources, dataset.authorized_modules, dataset.semantic_digest
    ):
        raise EngineError("Canonical dataset is stale or belongs to another analysis scope", code="invalid_transition")


def _amount_string(value):
    if value == 0:
        return "0"
    result = format(value, "f")
    return result.rstrip("0").rstrip(".") if "." in result else result


def _normalize(row, mapping, context, plan, source, ordinal, *, standardized):
    cfg, fields = mapping.policy, mapping.policy.field_map
    issues = set()

    def optional_number(value):
        try:
            return parse_number(value, cfg.decimal_mark)
        except ValueError:
            issues.add("invalid_optional_number")
            return None
    val = lambda role: row[fields[role]] if role in fields else None

    def id_value(role, namespace):
        value = val(role)
        return context.bind(namespace, value) if value else None

    customer_value = val("customer_id")
    if not customer_value or len(customer_value) > 128:
        raise ValueError("identity")
    if (EMAIL.fullmatch(customer_value) or PHONE.fullmatch(customer_value)) and not cfg.direct_customer_id_approved:
        raise ValueError("identity")
    occurred_value, available = val("occurred_at"), val("available_at")
    if standardized and any("/" in value for value in (occurred_value, available) if value):
        raise ValueError("standardized dates must use ISO format")
    occurred, precision = parse_time(occurred_value, cfg.date_order, cfg.source_timezone)
    if available:
        available, avail_precision = parse_time(available, cfg.date_order, cfg.source_timezone)
        if avail_precision == "date":
            available = (available.astimezone(ZoneInfo(cfg.source_timezone)) + timedelta(days=1)).astimezone(occurred.tzinfo)
    elif cfg.immediate_availability_confirmed:
        available = (occurred.astimezone(ZoneInfo(cfg.source_timezone)) + timedelta(days=1)).astimezone(occurred.tzinfo) if precision == "date" else occurred
    else:
        available = None
    # Standardized datasets are single-source and private to the workspace.
    # Keep the business identifier intact; event keys and access digests remain scoped.
    customer_id = customer_value if standardized else id_value("customer_id", plan.customer_namespace)
    if standardized:
        raw_event_id = val("event_id")
        if not raw_event_id or len(raw_event_id) > 128:
            raise ValueError("event identity")
    event_id = id_value("event_id", plan.event_namespace)
    line_id = id_value("line_id", plan.event_namespace + ":line")
    event_kind = cfg.event_values.get(key(val("event_kind")), "unknown") if val("event_kind") is not None else cfg.default_kind
    currency = val("currency")
    if currency:
        currency = currency.upper()
        if not re.fullmatch("[A-Z]{3}", currency) or (cfg.currency and currency != cfg.currency):
            issues.add("invalid_optional_currency")
            currency = None
    else:
        currency = cfg.currency
    quantity = optional_number(val("quantity"))
    unit_price = optional_number(val("unit_price"))
    if unit_price is not None and unit_price < 0:
        issues.add("invalid_optional_number")
        unit_price = None
    if cfg.amount_mode == "quantity_times_price":
        with localcontext() as arithmetic:
            arithmetic.prec = 80
            amount = quantity * unit_price if quantity is not None and unit_price is not None else None
    elif cfg.amount_mode == "none":
        if standardized:
            optional_number(val("monetary"))
        amount = None
    else:
        amount = optional_number(val("monetary"))
    if event_kind == "return" and amount is not None and cfg.refunds_unsigned:
        amount = -abs(amount)
    if event_kind == "cancellation" and not cfg.cancel_value_known:
        amount = None
    monetary = None
    if currency and amount is not None:
        basis = {"purchase": cfg.purchase_amount_basis, "return": "refund", "cancellation": "net_after_adjustments"}.get(event_kind)
        if (basis == "gross_purchase" and amount < 0) or (basis == "refund" and amount > 0):
            issues.add("invalid_optional_amount_semantics")
        elif basis:
            monetary = Money(amount=_amount_string(amount), currency=currency, basis=basis)
    safe = {}
    for role in ("category", "region", "channel"):
        value = val(role)
        if value and len(value) <= 64 and not EMAIL.fullmatch(value) and not PHONE.fullmatch(value):
            safe[role] = value
    transaction = CanonicalTransaction(
        customer_id=customer_id, occurred_at=occurred, available_at=available, event_id=event_id,
        line_id=line_id, related_event_id=id_value("related_event_id", plan.event_namespace),
        event_kind=event_kind, granularity=cfg.grain, monetary=monetary,
        product_id=id_value("product_id", plan.event_namespace + ":product"),
        quantity=_amount_string(quantity) if quantity is not None else None,
        unit_price=Money(amount=_amount_string(unit_price), currency=currency, basis="unit_price") if unit_price is not None and currency else None,
        **safe,
    )
    identity = (customer_id, event_id) if event_id else None
    return Event(transaction, precision, identity, ((source, ordinal),), cfg.source_timezone, identity is not None), issues


def money_totals(events):
    totals = defaultdict(Decimal)
    with localcontext() as arithmetic:
        arithmetic.prec = 100
        for event in events:
            amount = event.transaction.monetary
            if amount:
                totals[(amount.currency, amount.basis)] += Decimal(amount.amount)
    return {f"{currency}:{basis}": format(amount, "f") for (currency, basis), amount in sorted(totals.items())}


def _aggregate(lines, mode):
    first = lines[0]
    transactions = [e.transaction for e in lines]
    kinds = {tx.event_kind for tx in transactions}
    clocks = {(tx.occurred_at, event.precision, event.local_zone if event.precision == "date" else None) for tx, event in zip(transactions, lines, strict=True)}
    related = {tx.related_event_id for tx in transactions if tx.related_event_id}
    if len(kinds) != 1 or len(clocks) != 1 or len(related) > 1:
        raise ValueError("inconsistent event semantics")
    amounts = [tx.monetary for tx in transactions]
    present = [m for m in amounts if m is not None]
    if len({(m.currency, m.basis) for m in present}) > 1:
        raise ValueError("inconsistent event currencies")
    combined = None
    if present and len(present) == len(amounts):
        if mode == "repeated_event_total":
            if len({Decimal(m.amount) for m in present}) != 1:
                raise ValueError("inconsistent repeated event totals")
            combined = present[0]
        else:
            with localcontext() as arithmetic:
                arithmetic.prec = 100
                combined = Money(amount=format(sum(Decimal(m.amount) for m in present), "f"), currency=present[0].currency, basis=present[0].basis)
    known = [t.available_at for t in transactions if t.available_at is not None]
    transaction = CanonicalTransaction.model_validate({
        **first.transaction.model_dump(), "line_id": None, "granularity": "event", "monetary": combined,
        "available_at": max(known) if len(known) == len(transactions) else None,
        "product_id": None, "quantity": None, "unit_price": None, "category": None,
        "related_event_id": next(iter(related), None),
    })
    return Event(transaction, first.precision, first.business_key, tuple(item for e in lines for item in e.lineage), first.local_zone, True)


def _merge_duplicate(left, right):
    a, b = left.transaction, right.transaction
    core = ("customer_id", "occurred_at", "event_id", "line_id", "event_kind", "granularity")
    if (any(getattr(a, name) != getattr(b, name) for name in core)
        or left.precision != right.precision or (left.precision == "date" and left.local_zone != right.local_zone)):
        return None
    lineage = (*left.lineage, *right.lineage)
    if a.available_at != b.available_at:
        if a.available_at is not None and b.available_at is not None:
            return None
        return replace(left if a.available_at is not None else right, lineage=lineage)
    optional = ("related_event_id", "monetary", "product_id", "quantity", "unit_price", "category", "region", "channel")
    values = {}
    for name in optional:
        x, y = getattr(a, name), getattr(b, name)
        if x is not None and y is not None and x != y:
            return None
        values[name] = x if x is not None else y
    try:
        combined = CanonicalTransaction.model_validate({**a.model_dump(), **values})
    except ValidationError:
        return None
    return replace(left, transaction=combined, lineage=lineage)


def _reconcile_rows(records, unique_sources):
    kept, duplicate, quarantined, conflicts = [], 0, 0, 0
    problems = Counter()
    event_groups = defaultdict(list)
    unkeyed = defaultdict(list)
    bounds = {}
    if unique_sources > 1:
        for event, _ in records:
            time = event.transaction.occurred_at
            source = event.lineage[0][0]
            start, end = bounds.get(source, (time, time))
            bounds[source] = min(start, time), max(end, time)
    for event, mode in records:
        if event.business_key is None:
            time = event.transaction.occurred_at
            source = event.lineage[0][0]
            overlaps = any(other != source and start <= time <= end for other, (start, end) in bounds.items())
            if event.transaction.granularity == "event" and not overlaps:
                unkeyed[_event_fingerprint(event)].append(event)
            else:
                quarantined += 1
                problems["unresolved_event_identity"] += 1
        else:
            event_groups[event.business_key].append((event, mode))
    for matches in unkeyed.values():
        if len(matches) == 1:
            kept.extend(matches)
        else:
            quarantined += len(matches)
            problems["unresolved_identical_unkeyed_rows"] += len(matches)
    for items in event_groups.values():
        modes = {mode for _, mode in items}
        grains = {e.transaction.granularity for e, _ in items}
        choices, bad = {}, len(grains) != 1 or "unknown" in grains
        if grains == {"line"} and len(modes) != 1:
            bad = True
        if grains == {"line"} and len({event.transaction.available_at for event, _ in items}) > 1:
            bad = True
        different_exports = len({event.lineage[0][0] for event, _ in items}) > 1
        for event, mode in items:
            tx = event.transaction
            if tx.granularity == "line" and tx.line_id is None:
                line_key = event.lineage[0]
                if different_exports:
                    bad = True
            else:
                line_key = tx.line_id
            if line_key in choices:
                merged = _merge_duplicate(choices[line_key], event)
                if merged is None:
                    bad = True
                else:
                    choices[line_key] = merged
            else:
                choices[line_key] = event
        chosen = list(choices.values())
        if not bad:
            try:
                final = _aggregate(chosen, next(iter(modes))) if grains == {"line"} else chosen[0]
                kept.append(final)
                duplicate += len(items) - len(chosen)
                continue
            except ValueError:
                bad = True
        quarantined += len(items)
        conflicts += 1
        problems["conflicting_event_identity"] += len(items)
    return kept, duplicate, quarantined, conflicts, problems


def point_in_time_events(dataset: ReconciliationResult, cutoff: datetime) -> tuple[Event, ...]:
    """Resolve event-level duplicates from the rows visible to the historical snapshot."""
    base = []
    # Fully assembled line events are visible only when the confirmed common availability time is known.
    line_keys = {event.business_key for event, _ in dataset._source_events if event.transaction.granularity == "line"}
    for event in dataset.events:
        t = event.transaction
        if event.business_key in line_keys and t.occurred_at < cutoff and t.available_at is not None and t.available_at <= cutoff:
            base.append(event)
    eligible = [
        (event, mode) for event, mode in dataset._source_events
        if event.business_key not in line_keys and event.transaction.occurred_at < cutoff
        and event.transaction.available_at is not None and event.transaction.available_at <= cutoff
    ]
    event_rows, _, _, _, _ = _reconcile_rows(eligible, dataset._unique_sources)
    return tuple(sorted([*base, *event_rows], key=lambda e: (
        e.transaction.occurred_at, e.transaction.customer_id, e.transaction.event_id or "", e.lineage
    )))


def reconcile_datasets(sources: tuple[Table, ...], mappings: tuple[ConfirmedMapping, ...],
                       merge_plan: MergePlan, context: AnalysisContext, *, standardized: bool = False) -> ReconciliationResult:
    ids = tuple(table.source.source_id for table in sources)
    if not ids or len(set(ids)) != len(ids) or set(ids) != set(merge_plan.source_ids) or len(ids) != len(merge_plan.source_ids) or not merge_plan.compatibility_confirmed:
        raise EngineError("Append requires explicitly confirmed compatible sources and namespaces")
    by_source = {mapping.source_id: mapping for mapping in mappings}
    if len(by_source) != len(mappings) or set(ids) != set(by_source):
        raise EngineError("Exactly one confirmed mapping is required for each source")
    relevant = [m.policy for m in mappings if m.policy.amount_mode != "none"]
    if len(relevant) > 1 and (
        not merge_plan.monetary_semantics_confirmed or len({m.purchase_amount_basis for m in relevant}) > 1
    ):
        raise EngineError("Monetary semantics across exports require an explicitly compatible basis")
    rows_by_source, lineage, seen, problems = {}, [], {}, Counter()
    records, kept, duplicate, rejected, quarantined, conflicts = [], [], 0, 0, 0, 0
    all_fields = set()
    for table in sources:
        name = table.source.source_id
        mapping = by_source[name]
        if set(table.metadata_fields) & set(mapping.policy.field_map.values()):
            raise EngineError("Historical metadata views are separate from canonical transaction semantics")
        if table.source.role not in {"transactions", "order_lines", "supplemental"}:
            raise EngineError("Only transaction-bearing tables can be appended")
        binding = context.version("mapping", stable_hash([mapping.manifest.model_dump(mode="json"), mapping.policy.model_dump(mode="json")]))
        if mapping.binding != binding or mapping.scope_id != context.version("source", name, table.fingerprint) or mapping.manifest.dataset_fingerprint != table.fingerprint:
            raise EngineError("Mapping is stale or belongs to a different scope", code="invalid_transition")
        count = len(table.rows)
        rows_by_source[name] = count
        policy_digest = stable_hash([mapping.policy.model_dump(mode="json"), mapping.manifest.scope])
        lineage.append(SourceLineage(source_id=name, fingerprint=table.fingerprint, mapping_digest=policy_digest, input_rows=count, upstream_sources=list(table.upstream)))
        if table.fingerprint in seen:
            if seen[table.fingerprint] != policy_digest:
                raise EngineError("Repeated source was mapped with inconsistent policies")
            duplicate += count
            continue
        seen[table.fingerprint] = policy_digest
        all_fields.update(mapping.policy.field_map)
        if mapping.policy.currency:
            all_fields.add("currency")
        if mapping.policy.amount_mode != "none":
            all_fields.add("monetary")
        if mapping.policy.immediate_availability_confirmed:
            all_fields.add("available_at")
        for ordinal, row in enumerate(table.records(), 1):
            try:
                event, issues = _normalize(row, mapping, context, merge_plan, name, ordinal, standardized=standardized)
                if merge_plan.coverage and not merge_plan.coverage.observed.start <= event.transaction.occurred_at < merge_plan.coverage.observed.end_exclusive:
                    raise ValueError("outside declared coverage")
                records.append((event, mapping.policy.amount_mode))
                problems.update(issues)
            except (ValueError, ValidationError, OverflowError):
                rejected += 1
                problems["invalid_record"] += 1
    kept, row_duplicates, quarantined, conflicts, dispositions = _reconcile_rows(records, len(seen))
    duplicate += row_duplicates
    problems.update(dispositions)
    kept.sort(key=lambda e: (e.transaction.occurred_at, e.transaction.customer_id, e.transaction.event_id or "", e.lineage))
    warnings = [Limitation(code=code, detail=detail, affected_outputs=["canonical_dataset", "customer_features"])
                for code, detail in (
                    ("unverified_coverage", "No verified observation boundaries were supplied"),
                    ("unresolved_rows", "One or more rows require a source or reconciliation decision"),
                ) if (code == "unverified_coverage" and (merge_plan.coverage is None or merge_plan.coverage.boundary_source == "observed_rows"))
                or (code == "unresolved_rows" and (rejected or quarantined))]
    input_rows = sum(rows_by_source.values())
    accepted = input_rows - rejected - quarantined - duplicate
    scope = context.version("dataset-scope")
    plan_hash = stable_hash(merge_plan.model_dump(mode="json"))
    version = DatasetVersionManifest(
        dataset_version=context.version("dataset", stable_hash([r.model_dump(mode="json") for r in lineage]),
                                        plan_hash, context.scope.preprocessing_version, context.scope.code_revision),
        scope_id=scope, source_manifest=lineage, merge_policy_digest=plan_hash,
        preprocessing_version=context.scope.preprocessing_version, code_revision=context.scope.code_revision,
        contract_version="1.0.0", coverage=merge_plan.coverage,
    )
    counts = [
        QualityIssue(code=code, affected_rows=count, action="exclude" if code == "invalid_record" else "retain" if code.startswith("invalid_optional") else "quarantine", detail="Canonical normalization disposition")
        for code, count in sorted(problems.items())
    ]
    missing = []
    for name, predicate in (
        ("unverified event semantics", lambda t: t.event_kind == "unknown"),
        ("unknown availability", lambda t: t.available_at is None),
        ("missing purchase money", lambda t: t.event_kind == "purchase" and t.monetary is None),
    ):
        count = sum(predicate(e.transaction) for e in kept)
        if count:
            missing.append(name)
            counts.append(QualityIssue(code=key(name), affected_rows=count, action="retain", detail="Retained with limited analytical support"))
    values_by_currency = defaultdict(list)
    for event in kept:
        money = event.transaction.monetary
        if money and money.basis == "gross_purchase":
            values_by_currency[money.currency].append(Decimal(money.amount))
    outliers = {}
    with localcontext() as arithmetic:
        arithmetic.prec = 100
        for currency, values in values_by_currency.items():
            if len(values) >= 4:
                q1, _, q3 = quantiles(values, n=4, method="inclusive")
                width = Decimal("1.5") * (q3 - q1)
                outliers[currency] = sum(value < q1 - width or value > q3 + width for value in values)
    report = ReconciliationReport(
        input_source_count=len(sources), input_rows=input_rows, input_rows_per_source=rows_by_source,
        accepted_rows=accepted, rejected_rows=rejected, quarantined_rows=quarantined, duplicate_rows_removed=duplicate,
        conflicting_records=conflicts, canonical_records=len(kept),
        unique_purchase_events=sum(e.transaction.event_kind == "purchase" for e in kept),
        money_by_currency_and_basis=money_totals(kept), coverage=merge_plan.coverage, warnings=warnings,
        quality=QualityReport(input_rows=input_rows, output_rows=len(kept), quarantined_rows=quarantined, issues=counts, limitations=warnings),
        missing_policies=missing, monetary_outliers_by_currency=outliers,
    )
    fields = frozenset(all_fields)
    adjustment_support = all(m.policy.adjustments_complete for m in mappings)
    modules = frozenset.intersection(*(frozenset(m.manifest.scope) for m in mappings))
    events = tuple(kept)
    semantics = stable_hash(merge_plan.model_dump(mode="json", exclude={"source_ids", "coverage"}))
    return ReconciliationResult(version, report, events, fields, adjustment_support,
        _seal(context, version, report, events, fields, adjustment_support, tuple(records), len(seen), modules, semantics),
        tuple(records), len(seen), modules, semantics)


def canonical_metadata(dataset: ReconciliationResult, context: AnalysisContext) -> CanonicalDataset:
    """Produce the Phase 10.0 canonical envelope for a scoped result."""
    verify_dataset(dataset, context)
    coverage = dataset.report.coverage
    if coverage is None:
        if not dataset.events:
            raise EngineError("Canonical metadata requires observation evidence", code="insufficient_data")
        first = dataset.events[0].transaction.occurred_at
        last = dataset.events[-1]
        end = last.transaction.occurred_at
        if last.precision == "date":
            end = (end.astimezone(ZoneInfo(last.local_zone)) + timedelta(days=1)).astimezone(end.tzinfo)
        else:
            end += timedelta(microseconds=1)
        coverage = Coverage(observed=TimeRange(start=first, end_exclusive=end),
                            timezone_evidence="Mapped source timestamps; boundary inferred from rows",
                            boundary_source="observed_rows", gaps=[], left_truncation="possible", right_censoring="possible")
    row_artifact = Artifact(artifact_id=dataset.version.dataset_version, media_type="application/json",
                            sha256=stable_hash([event.transaction.model_dump(mode="json") for event in dataset.events]),
                            schema_id="CanonicalTransaction", schema_version="1.0.0", row_count=len(dataset.events))
    if not all(event.is_keyed for event in dataset.events):
        raise EngineError("Phase 10.0 canonical metadata requires an identified uniqueness key; scoped observations remain available",
                          code="insufficient_data")
    return CanonicalDataset(
        canonical_dataset_id=dataset.version.dataset_version,
        raw_dataset_id=stable_hash([s.fingerprint for s in dataset.version.source_manifest]),
        mapping_id=stable_hash([s.mapping_digest for s in dataset.version.source_manifest]),
        rows=row_artifact, coverage=coverage, uniqueness_key=["customer_id", "event_id"],
        provenance=[Transformation(
            stage="event_aggregation", mode="deterministic", rule_version=dataset.version.preprocessing_version,
            input_artifacts=[Artifact(artifact_id=src.source_id, media_type="application/octet-stream", sha256=src.fingerprint)
                             for src in dataset.version.source_manifest],
            parameters={"merge_policy_digest": dataset.version.merge_policy_digest},
        )], quality=dataset.report.quality,
    )
