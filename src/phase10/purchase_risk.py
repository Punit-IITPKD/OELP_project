"""Retrospective 60-day non-purchase estimates from confirmed purchase history."""
from __future__ import annotations

from datetime import timedelta
from collections import Counter, defaultdict
from typing import Literal

from pydantic import Field

from .common import Contract


class PurchaseRiskRow(Contract):
    customer_id: str
    probability_no_purchase: float = Field(ge=0, le=1)
    historical_purchase_count: int
    probability_no_purchase_30d: float | None = Field(default=None, ge=0, le=1, exclude_if=lambda value: value is None)
    probability_no_purchase_90d: float | None = Field(default=None, ge=0, le=1, exclude_if=lambda value: value is None)


class PurchaseRiskEvaluation(Contract):
    model: Literal["population", "recency", "purchase_history"]
    validation_brier: float = Field(ge=0, le=1)
    test_roc_auc: float = Field(ge=0, le=1)
    test_brier: float = Field(ge=0, le=1)


class ObservedRepeatCohort(Contract):
    first_observed_month: str
    eligible_customers: int
    returning_customers: int


def observed_repeat_cohorts(purchases, through):
    """First-to-second conversion among buyers with complete 30-day follow-up."""
    by_customer = defaultdict(list)
    for item in purchases:
        by_customer[item.customer_id].append(item.occurred_at)
    eligible, returned = Counter(), Counter()
    for dates in by_customer.values():
        dates.sort()
        first = dates[0]
        follow_up = first + timedelta(days=30)
        if follow_up > through:
            continue
        month = first.strftime("%Y-%m")
        eligible[month] += 1
        if len(dates) > 1 and dates[1] <= follow_up:
            returned[month] += 1
    return [ObservedRepeatCohort(first_observed_month=month, eligible_customers=total,
                                 returning_customers=returned[month]) for month, total in sorted(eligible.items())]


class PurchaseRiskSummary(Contract):
    status: Literal["available", "unavailable"]
    as_of: str
    horizon_days: Literal[30, 60, 90] = 60
    scored_customers: int = 0
    validation_customers: int = 0
    roc_auc: float | None = None
    brier_score: float | None = None
    risk_bands: list[int] = Field(default_factory=list)
    reason: str | None = None
    test_customers: int | None = Field(default=None, exclude_if=lambda value: value is None)
    selected_model: Literal["population", "recency", "purchase_history"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    comparison: list[PurchaseRiskEvaluation] | None = Field(default=None, exclude_if=lambda value: value is None)


def score_purchase_history(purchases, horizon: Literal[30, 60, 90] = 60):
    import numpy as np
    import pandas as pd
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import brier_score_loss, roc_auc_score
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    from src.temporal_framework import compute_future_targets, compute_historical_features

    start = min(item.occurred_at for item in purchases)
    end = max(item.occurred_at for item in purchases)
    # The last known instant is used to establish validation maturity.
    as_of = max(end + timedelta(microseconds=1), max(item.available_at or item.occurred_at for item in purchases))
    available_days = (end - start).days
    minimum_days = 3 * (horizon + 1) + 27

    def unavailable(reason):
        return PurchaseRiskSummary(status="unavailable", as_of=as_of.isoformat(), horizon_days=horizon, reason=reason), []

    if available_days < minimum_days:
        return unavailable(f"At least {minimum_days} days of purchase history are needed for this horizon.")
    orders = pd.DataFrame({
        "Customer ID": [item.customer_id for item in purchases],
        "Invoice": [item.event_id for item in purchases],
        "PurchaseDate": pd.to_datetime([item.occurred_at for item in purchases], utc=True),
        "AvailableAt": pd.to_datetime([item.available_at or item.occurred_at for item in purchases], utc=True),
    })
    features = ["Recency", "Frequency", "Tenure_obs_days", "PurchaseRate_per_obs_day", "Recent_Orders"]

    def snapshot(cutoff):
        visible = orders[orders["AvailableAt"] <= cutoff]
        return compute_historical_features(visible, cutoff, include_monetary=False).set_index("Customer ID")

    def labeled(cutoff):
        values = snapshot(cutoff)
        mature = orders[orders["AvailableAt"] <= cutoff + timedelta(days=horizon + 1)]
        target = compute_future_targets(mature, values.reset_index(), cutoff, end, horizons=[horizon],
                                        include_monetary=False, include_cutoff=True)
        return values.assign(no_purchase=1 - target.set_index("Customer ID")[f"Purchased_{horizon}d"])

    # Leave a day between closed outcome windows and the next feature snapshot.
    cutoffs = [end - timedelta(days=windows * (horizon + 1) - 1, hours=12) for windows in (4, 3, 2, 1)]
    if ((orders["AvailableAt"] - orders["PurchaseDate"]) > pd.Timedelta(days=1)).any():
        return unavailable("Delayed records require reviewed historical availability for model evaluation.")
    train_cutoffs = cutoffs[:2] if available_days >= 4 * (horizon + 1) + 26 else cutoffs[1:2]
    train = pd.concat([labeled(cutoff) for cutoff in train_cutoffs])
    validation, test = (labeled(cutoff) for cutoff in cutoffs[2:])
    if any(frame["no_purchase"].value_counts().reindex([0, 1], fill_value=0).min() < 10
           for frame in (train, validation, test)):
        return unavailable("There are too few buyers or non-buyers in the historical evaluation windows.")
    population_rate = float(train["no_purchase"].mean())
    predictors = {"population": lambda frame: np.full(len(frame), population_rate)}
    for name, columns in (("recency", ["Recency"]), ("purchase_history", features)):
        model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000))
        model.fit(train[columns], train["no_purchase"])
        predictors[name] = lambda frame, model=model, columns=columns: model.predict_proba(frame[columns])[:, 1]
    validation_scores = {name: float(brier_score_loss(validation["no_purchase"], predict(validation)))
                         for name, predict in predictors.items()}
    selected = min(validation_scores, key=validation_scores.__getitem__)
    comparison = []
    for name, predict in predictors.items():
        checked = predict(test)
        comparison.append(PurchaseRiskEvaluation(
            model=name, validation_brier=validation_scores[name],
            test_roc_auc=float(roc_auc_score(test["no_purchase"], checked)),
            test_brier=float(brier_score_loss(test["no_purchase"], checked)),
        ))
    evaluated = next(item for item in comparison if item.model == selected)
    latest = snapshot(as_of)
    scores = predictors[selected](latest)
    ranking = sorted(
        (PurchaseRiskRow(customer_id=customer, probability_no_purchase=float(risk), historical_purchase_count=int(count))
         for customer, risk, count in zip(latest.index, scores, latest["Frequency"], strict=True)),
        key=lambda row: (-row.probability_no_purchase, row.customer_id),
    )
    return PurchaseRiskSummary(
        status="available", as_of=as_of.isoformat(), horizon_days=horizon, scored_customers=len(ranking),
        validation_customers=len(validation), test_customers=len(test), selected_model=selected, comparison=comparison,
        roc_auc=evaluated.test_roc_auc, brier_score=evaluated.test_brier,
        risk_bands=np.histogram(scores, bins=[0, .2, .4, .6, .8, 1])[0].tolist(),
    ), ranking
