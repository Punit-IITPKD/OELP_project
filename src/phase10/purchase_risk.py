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
    days_since_last_purchase: int | None = Field(default=None, ge=0, exclude_if=lambda value: value is None)
    median_observed_gap_days: float | None = Field(default=None, ge=0, exclude_if=lambda value: value is None)
    probability_no_purchase_30d: float | None = Field(default=None, ge=0, le=1, exclude_if=lambda value: value is None)
    probability_no_purchase_90d: float | None = Field(default=None, ge=0, le=1, exclude_if=lambda value: value is None)


class PurchaseRiskEvaluation(Contract):
    model: Literal["population", "recency", "purchase_history"]
    validation_brier: float = Field(ge=0, le=1)
    test_roc_auc: float = Field(ge=0, le=1)
    test_brier: float = Field(ge=0, le=1)


class PurchaseRiskCalibrationBin(Contract):
    mean_prediction: float = Field(ge=0, le=1)
    observed_fraction: float = Field(ge=0, le=1)
    customers: int = Field(gt=0)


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
    calibration: list[PurchaseRiskCalibrationBin] | None = Field(default=None, exclude_if=lambda value: value is None)
    expected_purchasing_customers: float | None = Field(default=None, exclude_if=lambda value: value is None)
    reconciled_customers: int | None = Field(default=None, exclude_if=lambda value: value is None)


def reconcile_purchase_risk(estimates):
    """Project each customer's current estimates onto a non-increasing sequence."""
    from math import fsum

    available = sorted(((item, rows) for item, rows in estimates if rows), key=lambda entry: entry[0].horizon_days)
    if not available:
        return
    indexed = [{row.customer_id: row for row in rows} for _, rows in available]
    revised = 0
    for customer in indexed[0]:
        rows = [group[customer] for group in indexed if customer in group]
        values = [row.probability_no_purchase for row in rows]
        if not any(a < b for a, b in zip(values, values[1:])):
            continue
        # Pool adjacent violators with equal weight per horizon.
        blocks = []
        for value in values:
            blocks.append((value, 1))
            while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] < blocks[-1][0] / blocks[-1][1]:
                right, left = blocks.pop(), blocks.pop()
                blocks.append((left[0] + right[0], left[1] + right[1]))
        adjusted = [total / size for total, size in blocks for _ in range(size)]
        for row, score in zip(rows, adjusted, strict=True):
            row.probability_no_purchase = score
        revised += 1
    for item, rows in available:
        rows.sort(key=lambda row: (-row.probability_no_purchase, row.customer_id))
        bands = [0] * 5
        for row in rows:
            bands[min(4, int(row.probability_no_purchase * 5))] += 1
        item.risk_bands = bands
        item.expected_purchasing_customers = fsum(1 - row.probability_no_purchase for row in rows)
        item.reconciled_customers = revised


def timing_features(orders, cutoff):
    """Apply the research timing definitions without monetary aggregations."""
    from src.temporal_framework import _compute_gap_stats

    history = orders[orders["PurchaseDate"] < cutoff]
    summary = history.groupby("Customer ID").agg(
        FirstPurchaseDate=("PurchaseDate", "min"),
        LastPurchaseDate=("PurchaseDate", "max"),
        Frequency=("Invoice", "nunique"),
    ).reset_index()
    summary["Recency"] = (cutoff - summary["LastPurchaseDate"]).dt.days
    summary["Tenure_obs_days"] = (cutoff - summary["FirstPurchaseDate"]).dt.total_seconds() / 86400
    summary["PurchaseRate_per_obs_day"] = summary["Frequency"] / summary["Tenure_obs_days"]
    summary = summary.merge(_compute_gap_stats(history), on="Customer ID", how="left")
    recent = history[history["PurchaseDate"] >= cutoff - timedelta(days=90)]
    counts = recent.groupby("Customer ID")["Invoice"].nunique()
    summary["Recent_Orders"] = summary["Customer ID"].map(counts).fillna(0).astype(int)
    summary["cutoff_date"] = cutoff
    return summary


def score_purchase_history(purchases, horizon: Literal[30, 60, 90] = 60):
    import numpy as np
    import pandas as pd
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import brier_score_loss, roc_auc_score
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from src.prediction_reliability import compute_calibration_bins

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
        return timing_features(visible, cutoff).set_index("Customer ID")

    def labeled(cutoff):
        values = snapshot(cutoff)
        end_of_window = cutoff + timedelta(days=horizon)
        future = orders.loc[(orders["PurchaseDate"] >= cutoff) & (orders["PurchaseDate"] <= end_of_window)
                            & (orders["AvailableAt"] <= end_of_window + timedelta(days=1)), "Customer ID"]
        return values.assign(no_purchase=(~values.index.isin(future)).astype(int))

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
    test_predictions = predictors[selected](test)
    targets = test["no_purchase"].to_numpy()
    bins = compute_calibration_bins(test_predictions, targets, np.linspace(0, 1, 6))
    calibration = [
        PurchaseRiskCalibrationBin(mean_prediction=row.mean_predicted_probability,
                                   observed_fraction=row.observed_purchase_rate, customers=row.customer_count)
        for row in bins.itertuples(index=False) if row.customer_count
    ]
    latest = snapshot(as_of)
    scores = predictors[selected](latest)
    ranking = sorted(
        (PurchaseRiskRow(customer_id=customer, probability_no_purchase=float(risk),
                         historical_purchase_count=int(count), days_since_last_purchase=int(recency),
                         median_observed_gap_days=float(gap) if np.isfinite(gap) else None)
         for customer, risk, count, recency, gap in zip(latest.index, scores, latest["Frequency"],
                                                       latest["Recency"], latest["Median_Gap_days"], strict=True)),
        key=lambda row: (-row.probability_no_purchase, row.customer_id),
    )
    return PurchaseRiskSummary(
        status="available", as_of=as_of.isoformat(), horizon_days=horizon, scored_customers=len(ranking),
        validation_customers=len(validation), test_customers=len(test), selected_model=selected, comparison=comparison,
        calibration=calibration,
        roc_auc=evaluated.test_roc_auc, brier_score=evaluated.test_brier,
        risk_bands=np.histogram(scores, bins=[0, .2, .4, .6, .8, 1])[0].tolist(),
    ), ranking
