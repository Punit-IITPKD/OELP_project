"""Bounded source ingestion, aggregate profiling and confirmed semantic mapping."""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from openpyxl import load_workbook
from pydantic import Field, ValidationError, model_validator

from .common import Contract, Digest, ModuleId, NonnegativeInt, PositiveInt, Token, UtcTime, Version
from .data import Ambiguity, AmbiguityDecision, CandidateMapping, ColumnProfile, DatasetProfile, DerivedField, ExcludedField, MappingManifest
from .results import AnalysisError

UTC = timezone.utc
ROLES = {
    "customer_id": ("customerid", "customer", "clientid", "buyerid", "accountid", "custid", "memberid"),
    "occurred_at": ("invoicedate", "orderdate", "purchasedate", "transactiondate", "date", "timestamp"),
    "available_at": ("availableat", "receivedat", "ingestedat", "recordedat"),
    "event_id": ("invoiceno", "invoice", "orderid", "receiptid", "transactionid", "purchaseid"),
    "line_id": ("lineid", "orderlineid", "invoiceline", "line"),
    "related_event_id": ("originalorderid", "relatedeventid", "refundedpurchaseid"),
    "event_kind": ("type", "eventkind", "transactiontype", "ordertype", "status"),
    "monetary": ("sales", "revenue", "amount", "totalvalue", "ordertotal", "linetotal", "total"),
    "quantity": ("quantity", "units", "qty"),
    "unit_price": ("unitprice", "priceperunit", "price"),
    "currency": ("currency", "currencycode", "ccy"),
    "product_id": ("stockcode", "sku", "productid"),
    "category": ("category", "productcategory"),
    "region": ("region", "country", "market"),
    "channel": ("channel", "saleschannel"),
}
SENSITIVE = re.compile(r"email|phone|mobile|fullname|firstname|lastname|customername|^name$|address|passport|ssn|government|card|password|token|secret|demographic|gender|ethnic|religion|birth|^dob$|notes|comment|description")
LEAKAGE = re.compile(r"future|lifetime|target|label|churn|prediction|outcome")
EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
PHONE = re.compile(r"(?:\+|\()[\d ()-]{7,24}\d")
HEADER = re.compile(r"[\w .:/#()&$%+-]{1,120}")


class EngineError(ValueError):
    def __init__(self, message: str, *, code="invalid_request"):
        self.detail = AnalysisError(code=code, message=message, retryable=False, affected_modules=[], details=[])
        super().__init__(message)


def key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def stable_hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class AnalysisScope(Contract):
    workspace_id: Token
    analysis_id: Token
    revision: PositiveInt
    code_revision: Token
    preprocessing_version: Version = "1.0.0"


@dataclass(frozen=True)
class AnalysisContext:
    scope: AnalysisScope
    secret: bytes = field(repr=False)

    def __post_init__(self):
        if len(self.secret) < 32:
            raise EngineError("A workspace-scoped secret of at least 32 bytes is required")

    def bind(self, kind: str, *values: str) -> str:
        payload = json.dumps([self.scope.workspace_id, self.scope.analysis_id, kind, *values], separators=(",", ":"))
        return hmac.new(self.secret, payload.encode(), hashlib.sha256).hexdigest()

    def version(self, kind: str, *values: str) -> str:
        return self.bind(kind, str(self.scope.revision), *values)


@dataclass(frozen=True)
class ProductionAnalysisContext(AnalysisContext):
    """Constructed by the authenticated server. Production signatures have a separate domain."""

    def bind(self, kind: str, *values: str) -> str:
        return super().bind("production-analytics", kind, *values)


def require_research_context(context: AnalysisContext) -> None:
    if isinstance(context, ProductionAnalysisContext):
        raise EngineError("RESEARCH_PATH_UNAVAILABLE_IN_PRODUCTION", code="invalid_transition")


MAX_SOURCE_FILE_BYTES = 60_000_000


class Limits(Contract):
    max_sources: PositiveInt = 32
    max_file_bytes: PositiveInt = MAX_SOURCE_FILE_BYTES
    max_expanded_bytes: PositiveInt = 100_000_000
    max_rows: PositiveInt | None = 200_000
    max_columns: PositiveInt = 128
    max_cell_chars: PositiveInt = 16_384


class SourceDescriptor(Contract):
    source_id: Token
    format: Literal["csv", "xlsx", "table"]
    role: Literal["transactions", "order_headers", "order_lines", "customers", "supplemental"] = "transactions"
    encoding: Literal["utf-8", "utf-8-sig", "cp1252", "latin-1"] = "utf-8-sig"
    delimiter: Literal[",", ";", "\t", "|"] = ","
    sheet: Token | None = None


@dataclass(frozen=True)
class DatasetSource:
    descriptor: SourceDescriptor
    data: bytes | tuple[tuple[object, ...], ...] = field(repr=False)


@dataclass(frozen=True)
class Table:
    source: SourceDescriptor
    fingerprint: str
    columns: tuple[str, ...]
    rows: tuple[tuple[str | None, ...], ...] = field(repr=False)
    upstream: tuple[tuple[str, str], ...] = ()
    metadata_fields: tuple[str, ...] = ()

    def records(self):
        return (dict(zip(self.columns, row, strict=True)) for row in self.rows)


def text_cell(value) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, (str, int, float, Decimal, datetime, date)) and not isinstance(value, bool):
        if isinstance(value, (float, Decimal)) and not Decimal(str(value)).is_finite():
            raise EngineError("Non-finite tabular numbers are unsupported")
        if isinstance(value, datetime) and value.time() == time.min and value.tzinfo is None:
            # Excel date-only number formats are handled before this conversion.
            return value.isoformat(sep=" ")
        return str(value).strip()
    if isinstance(value, bool):
        return "true" if value else "false"
    raise EngineError("Unsupported tabular cell type")


def _pack(descriptor, raw, rows, limits):
    iterator = iter(rows)
    header = next(iterator, ())
    if not header or len(header) > limits.max_columns:
        raise EngineError("A nonempty header within column limits is required")
    names = tuple(text_cell(cell) for cell in header)
    if any(not name or not HEADER.fullmatch(name) or EMAIL.fullmatch(name) or PHONE.fullmatch(name) for name in names):
        raise EngineError("A column header is empty or contains unsupported characters")
    normalized = {key(name) for name in names}
    if "" in normalized or len(normalized) != len(names):
        raise EngineError("Column names must be unique after normalization")
    out = []
    table_chars = sum(map(len, names))
    for row in iterator:
        if len(row) != len(names):
            raise EngineError("A record has an inconsistent number of columns")
        cells = tuple(text_cell(value) for value in row)
        if not any(cell is not None for cell in cells):
            continue
        if any(len(cell) > limits.max_cell_chars for cell in cells if cell is not None):
            raise EngineError("A cell exceeds the configured size limit")
        table_chars += sum(len(cell) for cell in cells if cell is not None)
        if (limits.max_rows is not None and len(out) >= limits.max_rows) or table_chars > limits.max_expanded_bytes:
            raise EngineError("Tabular data exceeds the configured limits")
        out.append(cells)
    if not out:
        raise EngineError("The source contains no nonempty data rows")
    digest = hashlib.sha256(raw).hexdigest() if raw is not None else stable_hash([names, out])
    return Table(descriptor, digest, names, tuple(out))


def _sheet_values(sheet, limits):
    if sheet.max_column and sheet.max_column > limits.max_columns:
        raise EngineError("Workbook sheet exceeds the column limit")
    if limits.max_rows is not None and sheet.max_row and sheet.max_row > limits.max_rows + 1:
        raise EngineError("Workbook sheet exceeds the row limit")
    for row in sheet.iter_rows():
        values = []
        for cell in row:
            value = cell.value
            if cell.data_type in {"f", "e"}:
                value = None
            if isinstance(value, datetime) and not re.search(r"[hs]", cell.number_format, re.I):
                value = value.date()
            values.append(value)
        yield tuple(values)


def read_sources(sources: list[DatasetSource], limits: Limits = Limits()) -> tuple[Table, ...]:
    """Parse owned bytes or a header-plus-rows table. XLSX formulas are ignored."""
    if not sources or len(sources) > limits.max_sources:
        raise EngineError("Source count is missing or exceeds the configured limit")
    tables = []
    upload_bytes = sum(len(source.data) for source in sources if isinstance(source.data, bytes))
    if upload_bytes > limits.max_expanded_bytes:
        raise EngineError('Combined source bytes exceed configured limits')
    for source in sources:
        descriptor, content = source.descriptor, source.data
        try:
            if descriptor.format == "table" and isinstance(content, tuple):
                tables.append(_pack(descriptor, None, content, limits))
                continue
            if not isinstance(content, bytes) or not content or len(content) > limits.max_file_bytes:
                raise EngineError("File is empty, oversized, or inconsistent with its declared format")
            if descriptor.format == "csv":
                rows = csv.reader(io.StringIO(content.decode(descriptor.encoding), newline=""), delimiter=descriptor.delimiter, strict=True)
                tables.append(_pack(descriptor, content, rows, limits))
                continue
            if descriptor.format != "xlsx":
                raise EngineError("Expected a parsed table for this source")
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                members = archive.infolist()
                if len(members) > 10_000 or sum(member.file_size for member in members) > limits.max_expanded_bytes:
                    raise EngineError("Workbook exceeds expanded resource limits")
                if any(member.filename.lower().endswith("vbaproject.bin") for member in members):
                    raise EngineError("Macro-enabled workbooks are unsupported")
            book = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
            try:
                names = [descriptor.sheet] if descriptor.sheet else book.sheetnames
                if len(names) + len(tables) > limits.max_sources:
                    raise EngineError("Workbook exceeds configured source limits")
                for number, sheet_name in enumerate(names, 1):
                    info = descriptor.model_copy(update={
                        "source_id": descriptor.source_id if descriptor.sheet else f"{descriptor.source_id}:sheet:{number}",
                        "sheet": None,
                    })
                    table = _pack(info, content, _sheet_values(book[sheet_name], limits), limits)
                    tables.append(Table(info, stable_hash([table.fingerprint, book.sheetnames.index(sheet_name)]), table.columns, table.rows))
            finally:
                book.close()
        except EngineError:
            raise
        except Exception:
            raise EngineError("Source could not be parsed in the declared format") from None
    if len(tables) > limits.max_sources:
        raise EngineError("Combined source count exceeds configured limits")
    if limits.max_rows is not None and sum(len(table.rows) for table in tables) > limits.max_rows:
        raise EngineError("Combined source rows exceed configured limits")
    if len({table.source.source_id for table in tables}) != len(tables):
        raise EngineError("Source identifiers must be unique")
    return tuple(tables)


def parse_number(value: str | None, mark: str = ".") -> Decimal | None:
    if value is None:
        return None
    other = "," if mark == "." else "."
    number = value.replace("\u00a0", " ").strip()
    grouped = rf"(?:\d+|\d{{1,3}}(?:{re.escape(other)}\d{{3}})+|\d{{1,3}}(?: \d{{3}})+)"
    if len(number) > 32 or not re.fullmatch(rf"[+-]?{grouped}(?:{re.escape(mark)}\d+)?", number):
        raise ValueError("invalid number")
    try:
        return Decimal(number.replace(other, "").replace(" ", "").replace(mark, "."))
    except InvalidOperation:
        raise ValueError("invalid number") from None


def parse_time(value: str | None, order: str | None, zone: str | None) -> tuple[datetime, str]:
    if value is None:
        raise ValueError("required date missing")
    date_only = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}", value))
    if "/" in value:
        left, right, year = map(int, value.split("/"))
        if order is None and left <= 12 and right <= 12 and left != right:
            raise ValueError("ambiguous date convention")
        day_first = order == "DMY" or (order is None and left > 12)
        parsed = datetime(year, right, left) if day_first else datetime(year, left, right)
    else:
        if not re.match(r"\d{4}-\d{2}-\d{2}(?:$|[T ])", value):
            raise ValueError("unsupported timestamp")
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        if not zone:
            raise ValueError("naive timestamp needs an explicit timezone")
        tz = ZoneInfo(zone)
        first, second = parsed.replace(tzinfo=tz, fold=0), parsed.replace(tzinfo=tz, fold=1)
        if first.utcoffset() != second.utcoffset():
            raise ValueError("ambiguous or nonexistent local time")
        parsed = first
    return parsed.astimezone(UTC), "date" if date_only else "timestamp"


class ColumnEvidence(Contract):
    field: Token
    missing_fraction: float
    numeric_fraction: float
    date_fraction: float
    date_ambiguity: NonnegativeInt
    classification: Literal["ordinary", "identifier", "sensitive", "future", "unknown"]
    roles: list[CandidateMapping]
    currency_codes: list[Token]


class SourceProfile(Contract):
    source: SourceDescriptor
    profile: DatasetProfile
    evidence: list[ColumnEvidence]
    identical_rows: NonnegativeInt
    first_observed: UtcTime | None
    last_observed: UtcTime | None
    grain_hint: Literal["event", "line", "unknown"]
    scope_id: Digest
    evidence_seal: Digest


class MappingProposal(Contract):
    source_id: Token
    scope_id: Digest
    manifest: MappingManifest
    automatic_roles: list[Token]


def _fraction(hits, n):
    return hits / n if n else 0.0


def _reads_number(value, mark):
    try:
        return parse_number(value, mark) is not None
    except ValueError:
        return False


def profile_dataset(tables: tuple[Table, ...], context: AnalysisContext, aliases: dict[str, tuple[str, ...]] | None = None) -> tuple[SourceProfile, ...]:
    """Return aggregate evidence. Alias matches also require compatible values."""
    profiles = []
    role_aliases = {role: {*names, *(key(x) for x in (aliases or {}).get(role, ()))} for role, names in ROLES.items()}
    for table in tables:
        evidence, columns, extents = [], [], {}
        count = len(table.rows)
        for name, cells in zip(table.columns, zip(*table.rows, strict=True), strict=True):
            values = [value for value in cells if value is not None]
            n, unique = len(values), len(set(values))
            normalized = key(name)
            direct = any(EMAIL.fullmatch(v) or PHONE.fullmatch(v) or re.fullmatch(r"\d{3}-\d{2}-\d{4}", v) for v in values)
            classification = "sensitive" if SENSITIVE.search(normalized) or direct else "future" if LEAKAGE.search(normalized) else "unknown"
            numeric = sum(_reads_number(v, ".") or _reads_number(v, ",") for v in values)
            parsed, ambiguous = [], 0
            for value in values:
                try:
                    parsed.append(parse_time(value, None, "UTC")[0])
                except ValueError as exc:
                    ambiguous += str(exc) == "ambiguous date convention"
            matches = []
            for role, names in role_aliases.items():
                if normalized not in names or not n or classification == "future" or (classification == "sensitive" and role != "customer_id"):
                    continue
                if role in {"occurred_at", "available_at"} and _fraction(len(parsed) + ambiguous, n) < 0.8:
                    continue
                if role in {"monetary", "quantity", "unit_price"} and _fraction(numeric, n) < 0.8:
                    continue
                if role == "currency" and _fraction(sum(bool(re.fullmatch("[A-Za-z]{3}", v)) for v in values), n) < 0.8:
                    continue
                if role.endswith("_id") and any(len(v) > 128 or any(ch.isspace() for ch in v) for v in values):
                    continue
                if role in {"customer_id", "event_id", "line_id", "related_event_id", "product_id"} and classification != "sensitive":
                    classification = "identifier"
                matches.append(CandidateMapping(
                    semantic_field=role, source_fields=[name], confidence="medium" if ambiguous or direct else "high",
                    evidence="Heuristic alias and compatible values; inspect scope and grain before confirmation",
                ))
                if role == "occurred_at" and parsed and not ambiguous:
                    extents[name] = min(parsed), max(parsed)
            currencies = sorted({v.upper() for v in values if re.fullmatch("[A-Za-z]{3}", v)}) if any(r.semantic_field == "currency" for r in matches) else []
            evidence.append(ColumnEvidence(field=name, missing_fraction=_fraction(count-n, count),
                numeric_fraction=_fraction(numeric, n), date_fraction=_fraction(len(parsed), n), date_ambiguity=ambiguous,
                classification=classification, roles=matches, currency_codes=currencies))
            columns.append(ColumnProfile(field=name, detected_type="date" if parsed else "number" if numeric else "text",
                null_count=count-n, distinct_count=unique, classification=classification if classification != "future" else "unknown"))
        ext = next(iter(extents.values())) if len(extents) == 1 else (None, None)
        event_cols = [e.field for e in evidence if any(c.semantic_field == "event_id" for c in e.roles)]
        grain = "unknown"
        if len(event_cols) == 1:
            column = next(c for c in columns if c.field == event_cols[0])
            if not column.null_count:
                grain = "event" if column.distinct_count == count else "line"
        profile = SourceProfile(
            source=table.source, profile=DatasetProfile(raw_dataset_id=table.source.source_id, fingerprint=table.fingerprint,
                row_count=count, columns=columns, observed_coverage=None, warnings=[]),
            evidence=evidence, identical_rows=count-len(set(table.rows)), first_observed=ext[0], last_observed=ext[1],
            grain_hint=grain, scope_id=context.version("source", table.source.source_id, table.fingerprint),
            evidence_seal="0"*64,
        )
        profiles.append(profile.model_copy(update={"evidence_seal": context.version("profile", _profile_digest(profile))}))
    return tuple(profiles)


def _profile_digest(profile):
    return stable_hash(profile.model_dump(exclude={"evidence_seal"}, mode="json"))


def propose_schema_mapping(profile: SourceProfile, requested_modules: list[ModuleId]) -> MappingProposal:
    choices = [choice for column in profile.evidence for choice in column.roles]
    by_role = {role: [choice for choice in choices if choice.semantic_field == role] for role in ROLES}
    automatic, ambiguities = [], []
    for role, options in by_role.items():
        if len(options) == 1 and options[0].confidence == "high":
            automatic.append(role)
        elif options:
            ambiguities.append(Ambiguity(ambiguity_id=role, semantic_field=role, candidates=options,
                                        question=f"Confirm the source interpretation for {role}"))
    excluded = [ExcludedField(field=column.field, reason="Sensitive, future, or outside the semantic allowlist")
                for column in profile.evidence if not column.roles]
    manifest = MappingManifest(
        mapping_id=stable_hash([profile.scope_id, requested_modules]), dataset_fingerprint=profile.profile.fingerprint,
        status="proposed", scope=requested_modules, candidates=choices, ambiguities=ambiguities, accepted=[],
        decisions=[], confirmed_by=None, confirmed_at=None, relevance=[], derived=[], excluded=excluded,
        minimization_policy="Canonical allowlist only; customer keys are scoped HMAC linkage keys",
        source_timezone=None, granularity_rule=None, transaction_semantics_rule=None, monetary_rule=None,
    )
    return MappingProposal(source_id=profile.source.source_id, scope_id=profile.scope_id, manifest=manifest, automatic_roles=automatic)


class MappingPolicy(Contract):
    field_map: dict[Token, Token]
    source_timezone: Token
    date_order: Literal["DMY", "MDY"] | None = None
    decimal_mark: Literal[".", ","] = "."
    grain: Literal["event", "line", "unknown"]
    event_values: dict[Token, Literal["purchase", "return", "cancellation", "other"]] = Field(default_factory=dict)
    default_kind: Literal["purchase", "unknown"] = "unknown"
    currency: Token | None = None
    amount_mode: Literal["none", "event_total", "line_total", "repeated_event_total", "quantity_times_price"] = "none"
    purchase_amount_basis: Literal["gross_purchase", "net_after_adjustments"] = "gross_purchase"
    currency_policy: Literal["per_currency"] = "per_currency"
    immediate_availability_confirmed: bool = False
    direct_customer_id_approved: bool = False
    refunds_unsigned: bool = False
    adjustments_complete: bool = False
    cancel_value_known: bool = False

    @model_validator(mode="after")
    def policy_consistency(self):
        if self.currency is not None and not re.fullmatch("[A-Z]{3}", self.currency):
            raise ValueError("currency metadata requires an uppercase currency code")
        if self.amount_mode in {"event_total", "line_total", "repeated_event_total"} and "monetary" not in self.field_map:
            raise ValueError("confirmed amount mode requires amount mapping")
        if self.amount_mode == "quantity_times_price" and not {"quantity", "unit_price"} <= self.field_map.keys():
            raise ValueError("quantity times price requires both inputs")
        if self.grain == "line" and "event_id" not in self.field_map:
            raise ValueError("line grain needs event identifiers")
        if (self.grain, self.amount_mode) in {("line", "event_total"), ("event", "line_total"), ("event", "repeated_event_total")}:
            raise ValueError("amount mode conflicts with declared grain")
        if self.amount_mode != "none" and not (self.currency or "currency" in self.field_map):
            raise ValueError("monetary normalization requires confirmed currency")
        if any(not label or label != key(label) for label in self.event_values):
            raise ValueError('event mapping labels must be normalized')
        if self.event_values and "event_kind" not in self.field_map:
            raise ValueError("event value mapping requires a source event field")
        return self


class ConfirmedMapping(Contract):
    source_id: Token
    scope_id: Digest
    manifest: MappingManifest
    policy: MappingPolicy
    binding: Digest


def confirm_schema_mapping(profile: SourceProfile, proposal: MappingProposal, policy: MappingPolicy,
                           context: AnalysisContext, actor: str, confirmed_at: datetime, *,
                           explicit_fields_only: bool = False) -> ConfirmedMapping:
    binding = context.version("source", profile.source.source_id, profile.profile.fingerprint)
    expected = propose_schema_mapping(profile, proposal.manifest.scope)
    if (profile.scope_id != binding or proposal != expected
        or profile.evidence_seal != context.version("profile", _profile_digest(profile))):
        raise EngineError("The mapping proposal is stale or belongs to another source or scope", code="invalid_transition")
    try:
        ZoneInfo(policy.source_timezone)
    except ZoneInfoNotFoundError:
        raise EngineError("Unsupported source timezone") from None
    columns = {column.field: column for column in profile.evidence}
    chosen = {choice.semantic_field: choice.source_fields[0] for choice in proposal.manifest.candidates
              if not explicit_fields_only and choice.semantic_field in proposal.automatic_roles}
    chosen.update(policy.field_map)
    if not {"customer_id", "occurred_at"} <= chosen.keys():
        raise EngineError("Customer key and occurrence timestamp mapping must be confirmed")
    try:
        final_policy = MappingPolicy.model_validate({**policy.model_dump(), "field_map": chosen})
    except ValidationError:
        raise EngineError("Confirmed mapping policy is inconsistent") from None
    accepted, options = [], list(proposal.manifest.candidates)
    for role, source in chosen.items():
        if role not in ROLES or source not in columns:
            raise EngineError("Mapping names an unsupported semantic field or missing column")
        info = columns[source]
        invalid_identifier = info.classification == "identifier" and not role.endswith("_id")
        if invalid_identifier or info.classification == "future" or (
            info.classification == "sensitive" and (role != "customer_id" or not policy.direct_customer_id_approved)
        ):
            raise EngineError("Restricted fields cannot be used under the requested mapping")
        if not explicit_fields_only and role in {"occurred_at", "available_at"} and (
            (info.date_fraction == 0 and not info.date_ambiguity) or (info.date_ambiguity and not policy.date_order)
        ):
            raise EngineError("Timestamp mapping requires valid values and a resolved date convention")
        if not explicit_fields_only and role in {"monetary", "quantity", "unit_price"} and not info.numeric_fraction:
            raise EngineError("A numeric mapping requires parseable values")
        candidate = next((c for c in options if c.semantic_field == role and c.source_fields == [source]), None)
        if candidate is None:
            candidate = CandidateMapping(semantic_field=role, source_fields=[source], confidence="unknown", evidence="Manually confirmed with profile validation")
            options.append(candidate)
        accepted.append(candidate)
    if len(set(chosen.values())) != len(chosen):
        raise EngineError("One source column cannot stand for distinct canonical semantics")
    decisions = [
        AmbiguityDecision(ambiguity_id=a.ambiguity_id, resolution="accepted_mapping" if a.semantic_field in chosen else "exclude",
                          accepted_fields=[chosen[a.semantic_field]] if a.semantic_field in chosen else [],
                          rationale="Explicit source mapping confirmation")
        for a in proposal.manifest.ambiguities
    ]
    excluded = [ExcludedField(field=col.field, reason="Outside the confirmed canonical mapping")
                for col in profile.evidence if col.field not in chosen.values()]
    derived = []
    if final_policy.amount_mode == "quantity_times_price" and "monetary" not in chosen:
        derived.append(DerivedField(field="monetary", inputs=["quantity", "unit_price"],
                                   rule="Confirmed quantity times unit price in matching currency",
                                   rule_version="1.0.0", availability_rule="No earlier than both source inputs"))
    manifest = MappingManifest.model_validate({
        **proposal.manifest.model_dump(), "status": "confirmed", "candidates": options, "accepted": accepted,
        "decisions": decisions, "excluded": excluded, "derived": derived, "confirmed_by": actor, "confirmed_at": confirmed_at,
        "source_timezone": policy.source_timezone, "granularity_rule": policy.grain,
        "transaction_semantics_rule": "Confirmed source event classification", "monetary_rule": policy.amount_mode,
    })
    signature = context.version("mapping", stable_hash([manifest.model_dump(mode="json"), final_policy.model_dump(mode="json")]))
    return ConfirmedMapping(source_id=profile.source.source_id, scope_id=binding, manifest=manifest, policy=final_policy, binding=signature)
