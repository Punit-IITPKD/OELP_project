"""Deterministic insights from the scoped payloads of one governed execution."""

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal

from .common import Contract, Digest, NonnegativeInt, Probability, TimeRange, Token, UtcTime
from .ingestion import ProductionAnalysisContext, stable_hash

FAMILIES = {
    "revenue_trend": "statistics", "revenue_concentration": "statistics", "segment_profile": "segmentation",
    "repeat_purchasing": "statistics", "behavior_change": "behavior", "expected_purchasers": "forecasts",
    "expected_gross_revenue": "forecasts", "monetary_bias": "reliability", "revenue_exposure": "exposure",
    "lifecycle_transition": "lifecycle", "cohort_retention": "cohorts", "data_drift": "drift",
    "predictive_reliability": "reliability", "data_quality": "preparation",
}


class InsightEvidence(Contract):
    insight_id: Digest
    rule: Token
    rule_version: Literal["1.0.0"] = "1.0.0"
    classification: Literal["descriptive", "model_based", "independent_evaluation", "reference_scenario"]
    source: Token
    source_digest: Digest
    dataset_version: Digest
    scope: Digest
    cutoff: UtcTime
    period: TimeRange | None
    metric: Token
    value: float
    unit: Token
    currency: Token | None
    population: Token
    denominator: NonnegativeInt
    comparison: Token | None
    coverage: Probability | None
    limitation: Token
    priority: Literal["informational", "operational_review"]
    statement: Token


class InsightEvidenceSet(Contract):
    findings: list[InsightEvidence]
    families: dict[Token, Literal[
        "FINDING", "NO_QUALIFYING_FINDING", "INSUFFICIENT_EVIDENCE", "UNAVAILABLE_PREREQUISITE", "UNAUTHORIZED",
    ]]


@dataclass(frozen=True)
class Measurement:
    value: float
    unit: str
    population: str
    denominator: int
    limitation: str
    currency: str | None = None
    coverage: float | None = None
    comparison: str | None = None
    period: TimeRange | None = None
    classification: str = "descriptive"
    review: bool = False


def _revenue_trend(stats):
    periods = [row for row in stats.periods if row.covered and row.purchases_observed > 0]
    complete = {row.currency for row in stats.monetary if row.known_orders == row.eligible_purchase_orders}
    if len(periods) < 2 or not complete:
        return None
    pairs = [(a, b) for a, b in zip(periods, periods[1:]) if a.interval.end_exclusive == b.interval.start
             and a.interval.end_exclusive - a.interval.start == b.interval.end_exclusive - b.interval.start]
    if not pairs:
        return None
    left, right = pairs[-1]
    currency = sorted(complete)[0]
    a, b = [Decimal(row.gross_observed_by_currency.get(currency, "0")) for row in (left, right)]
    return Measurement(float(b - a), "gross_currency_change", "Verified purchases in two equally long covered periods",
        left.purchases_observed + right.purchases_observed, "Observed gross spending varies with order volume and customer mix.",
        currency, 1., left.interval.start.isoformat(), right.interval)


def _measure(rule, value):
    if rule == "revenue_trend":
        return _revenue_trend(value)
    if rule == "revenue_concentration":
        rows = [row for row in value.monetary if row.known_orders == row.eligible_purchase_orders
                and row.known_customers >= 10 and row.top_customer_share is not None]
        if rows:
            row = sorted(rows, key=lambda r: r.currency)[0]
            return Measurement(row.top_customer_share, "share", "Customers with verified gross orders in this currency",
                row.known_customers, "Share of observed gross revenue held by the largest customer.", row.currency, 1.)
    elif rule == "segment_profile" and value.fitted and value.sizes:
        key = min(value.sizes, key=lambda k: (-value.sizes[k], k))
        return Measurement(value.sizes[key]/value.assigned, "share", "Assigned customers",
            value.assigned, "Profile uses the largest stable fitted segment.", coverage=value.coverage, comparison=key)
    elif rule == "repeat_purchasing" and value.customers:
        return Measurement(value.repeat_customers/value.customers, "share", "Observed purchasers",
            value.customers, "First observed purchase can follow earlier unobserved activity.", coverage=1.)
    elif rule == "behavior_change":
        support = sum(row.direction != "insufficient" for row in value.rows)
        if support:
            observed = value.counts.get("deterioration", 0)
            return Measurement(observed/support, "share", "Customers with comparable covered history windows", support,
                "Covered-window deterioration describes transactions without identifying churn.",
                coverage=support/len(value.rows), review=observed > 0)
    elif rule == "expected_purchasers":
        horizons = sorted({row.horizon_days for row in value.timing})
        for horizon in horizons:
            rows = [row for row in value.timing if row.horizon_days == horizon]
            scores = [1-row.no_purchase_probability for row in rows if row.no_purchase_probability is not None]
            if scores:
                return Measurement(sum(scores), "expected_customers", "Customers with released purchase probabilities",
                    len(scores), "This model-based expectation applies only to the released customer population.",
                    coverage=len(scores)/len(rows), comparison=f"{horizon} days", classification="model_based")
    elif rule == "expected_gross_revenue":
        rows = [row.forecast for row in value.monetary]
        scored = [r for r in rows if r.expected_horizon_revenue is not None and r.expected_horizon_revenue.expected_total is not None]
        if scored and len({(r.currency, r.window.horizon_days) for r in scored}) == 1:
            total = sum((Decimal(r.expected_horizon_revenue.expected_total.amount) for r in scored), Decimal(0))
            return Measurement(float(total), "gross_currency", "Customers with released gross forecasts",
                len(scored), "Gross forecast covers the included population.", scored[0].currency, len(scored)/len(rows),
                f"{scored[0].window.horizon_days} days", classification="model_based")
    elif rule == "monetary_bias":
        for task, score in sorted(value.monetary_metrics.items()):
            if score.count and score.bias is not None:
                return Measurement(score.bias, "signed_model_currency_error", "Mature independent monetary outcomes",
                    score.count, "Signed expected less observed amount per eligible outcome.",
                    coverage=score.coverage, comparison=task, classification="independent_evaluation")
    elif rule == "revenue_exposure" and value.paired and value.summed_positive_exposure is not None:
        return Measurement(float(value.summed_positive_exposure), "gross_currency", "Customers with matched forecasts and reference",
            value.paired, "Positive reference shortfalls do not identify realized losses.", value.currency,
            value.paired/value.population, value.reference_id, classification="reference_scenario", review=True)
    elif rule == "lifecycle_transition":
        rows = [row for row in value.transitions if row.source.startswith(value.segment_artifact_id[:12])
                and row.destination.startswith(value.segment_artifact_id[:12]) and row.source != row.destination]
        if rows:
            row = max(rows, key=lambda item: (item.count, item.start_cutoff, item.source, item.destination))
            return Measurement(row.proportion, "share", "Observed customers in the same origin segment", row.source_denominator,
                "Movement uses the same frozen segment definition at each cutoff.", comparison=row.source + " to " + row.destination,
                period=TimeRange(start=row.start_cutoff, end_exclusive=row.end_cutoff))
    elif rule == "cohort_retention":
        rows = [row for row in value.cells if row.age == 1 and row.mature and row.eligible_denominator]
        n = sum(row.eligible_denominator for row in rows)
        if n:
            return Measurement(sum(row.active_members for row in rows)/n, "share", "Members in fully mature age-one cohort cells", n,
                "The second age period is aligned on first observed purchase.", coverage=1.)
    elif rule == "data_drift":
        rows = [row for row in value.features if row.ks_distance is not None]
        if rows:
            row = max(rows, key=lambda item: (item.ks_distance, item.feature))
            return Measurement(row.ks_distance, "KS_distance", "Current customers with supported comparison features",
                row.current_support, "Distribution drift describes a change in inputs.", comparison=row.feature,
                coverage=row.current_support/value.current_population, review="DISTRIBUTION_DRIFT" in value.decisions)
    elif rule == "predictive_reliability":
        for row in value.horizons:
            if row.score is not None and row.score.brier is not None:
                return Measurement(row.score.brier, "brier", "Mature independent purchase outcomes", row.score.count,
                    "Population accuracy does not quantify confidence for an individual customer.",
                    coverage=row.score.coverage, comparison=f"{row.days} days", classification="independent_evaluation")
    elif rule == "data_quality" and value.input_rows:
        total = value.rejected_rows + value.quarantined_rows
        return Measurement(total/value.input_rows, "share", "Rows submitted for reconciliation", value.input_rows,
            "Share of rows rejected or quarantined by the engine.", coverage=1., review=total > 0)
    return None


def derive_insights(payloads, prepared, context: ProductionAnalysisContext, cutoff, sections,
                    selected_outputs, descriptive_money) -> InsightEvidenceSet:
    """Accept only the in-process projections and verified preparation from this execution."""
    findings, states = [], {}
    for rule, section in FAMILIES.items():
        if ((rule in {"revenue_trend", "revenue_concentration"} and not descriptive_money)
            or (rule == "expected_purchasers" and "purchase_probability" not in selected_outputs)
            or (rule == "expected_gross_revenue" and "unconditional_revenue" not in selected_outputs)
            or (rule == "monetary_bias" and not set(selected_outputs) & {
                "conditional_spending", "unconditional_revenue", "next_order"
            })):
            states[rule] = "UNAUTHORIZED"
            continue
        if section != "preparation" and section not in sections:
            states[rule] = "UNAVAILABLE_PREREQUISITE"
            continue
        value = prepared.dataset.report if section == "preparation" else getattr(payloads, section)
        if value is None:
            states[rule] = "UNAVAILABLE_PREREQUISITE"
            continue
        metric = _measure(rule, value)
        if metric is not None and rule == "monetary_bias":
            forecast = payloads.forecasts
            currencies = {item.forecast.currency for item in forecast.monetary} if forecast else set()
            metric = replace(metric, currency=next(iter(currencies))) if len(currencies) == 1 else None
        if metric is None:
            states[rule] = "INSUFFICIENT_EVIDENCE"
            continue
        if not metric.value and rule in {"behavior_change", "data_quality", "revenue_trend"}:
            states[rule] = "NO_QUALIFYING_FINDING"
            continue
        serialized = value.model_dump(mode="json", exclude={"elapsed_seconds"} if section == "segmentation" else None)
        digest = stable_hash(serialized)
        scope = context.version("insight-scope")
        key = context.version("business-insight", rule, "1.0.0", cutoff.isoformat(), digest)
        findings.append(InsightEvidence(insight_id=key, rule=rule, classification=metric.classification, source=section,
            source_digest=digest, dataset_version=prepared.dataset.version.dataset_version, scope=scope, cutoff=cutoff,
            period=metric.period, metric=rule, value=metric.value, unit=metric.unit, currency=metric.currency,
            population=metric.population, denominator=metric.denominator, comparison=metric.comparison, coverage=metric.coverage,
            limitation=metric.limitation, priority="operational_review" if metric.review else "informational",
            statement=f"{rule.replace('_', ' ').capitalize()} measured {metric.value:.6g} {metric.currency or metric.unit} on {metric.denominator} eligible units."))
        states[rule] = "FINDING"
    return InsightEvidenceSet(findings=findings, families=states)
