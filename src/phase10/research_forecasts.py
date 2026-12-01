"""Research spending forecasts and separately estimated order-level quantities."""

from datetime import timedelta

import numpy as np
import pandas as pd
from pydantic import Field
from sklearn.isotonic import isotonic_regression

from src import spending_model as spending, temporal_framework as temporal

from .common import Contract


class ResearchRevenueRow(Contract):
    conditional_spending: float
    expected_total_revenue: float
    conditional_next_order_amount: float
    expected_next_order_revenue: float
    expected_transactions: float
    historical_segment: str
    raw_cumulative: dict[str, float] | None = Field(default=None, exclude_if=lambda value: value is None)
    holdout_actual_revenue: float | None = Field(default=None, exclude_if=lambda value: value is None)
    holdout_predicted_revenue: float | None = Field(default=None, exclude_if=lambda value: value is None)


class ForecastError(Contract):
    mae: float
    rmse: float
    customers: int
    middle_80_percent_residuals: list[float] | None = Field(default=None, exclude_if=lambda value: value is None)


class ResearchRevenueSummary(Contract):
    currency: str
    model_version: str
    train_cutoff: str
    validation_cutoff: str
    test_cutoff: str
    expected_transactions: float
    expected_next_order_revenue: float
    expected_total_revenue: float
    holdout_actual_revenue: float
    holdout_predicted_revenue: float
    holdout_actual_transactions: int
    holdout_predicted_transactions: float
    holdout_buyers: int
    holdout_revenue_error_quantiles: list[float]
    metrics: dict[str, ForecastError]
    raw_cumulative: dict[str, float] | None = Field(default=None, exclude_if=lambda value: value is None)
    mean_absolute_adjustment: dict[str, float] | None = Field(default=None, exclude_if=lambda value: value is None)


class ResearchTimingRow(Contract):
    survival: list[float]
    waiting_days: float
    completed_intervals: int
    regularized_cadence_days: float | None
    delay_ratio: float | None
    delay_status: str
    history_sufficiency: str
    median_window: str | None
    median_start: str | None
    median_end: str | None
    quantile_window_start: str | None
    quantile_window_end: str | None
    recent_purchases: list[str]
    recent_intervals_days: list[float]


class ResearchTimingSummary(Contract):
    expected_first_purchases: list[float]
    mean_survival: list[float]
    median_window_customers: int
    delay_counts: dict[str, int]
    waiting_bins: list[int]


def forecast_research_revenue(orders, current, test, test_targets, current_clock, test_clock,
                              test_cutoff, horizon, currency):
    """Keep Notebook 07 horizon spending distinct from first-order and count targets."""
    validation_cutoff = test_cutoff - pd.Timedelta(days=horizon + 1)
    train_cutoff = validation_cutoff - pd.Timedelta(days=horizon + 1)

    def snapshot(cutoff):
        features = temporal.compute_historical_features(orders.loc[orders.AvailableAt.le(cutoff)], cutoff)
        return features if features.empty else features.loc[features.Frequency.ge(2)].copy()

    training, validation = snapshot(train_cutoff), snapshot(validation_cutoff)
    if training.empty or validation.empty:
        return None, {}, None

    def targets(frame, cutoff, available_by):
        return temporal.compute_future_targets(
            orders.loc[orders.AvailableAt.le(available_by)], frame, cutoff,
            cutoff + pd.Timedelta(days=horizon), horizons=[horizon],
        )

    train_y = targets(training, train_cutoff, validation_cutoff)
    val_y = targets(validation, validation_cutoff, test_cutoff)
    order_col, spend_col = f"FutureOrders_{horizon}d", f"FutureRevenue_{horizon}d"
    if train_y[order_col].gt(0).sum() < 10 or val_y[order_col].gt(0).sum() < 10:
        return None, {}, None
    transform = temporal.fit_historical_segmentation_transform(training)
    train = temporal.apply_historical_segmentation_transform(training, transform)
    val = temporal.apply_historical_segmentation_transform(validation, transform)
    models = spending.fit_horizon_models(train, train_y, val, val_y, horizon)
    bundle = {"horizon_models": {horizon: models}, "segment_transforms": {horizon: transform}}

    def next_order_targets(labels, cutoff, available_by):
        end = cutoff + pd.Timedelta(days=horizon)
        eligible = orders.loc[orders.PurchaseDate.gt(cutoff) & orders.PurchaseDate.le(end)
                              & orders.AvailableAt.le(available_by)]
        first = eligible.sort_values(["PurchaseDate", "Invoice"]).groupby("Customer ID")["GrossRevenue"].first()
        return labels.assign(**{spend_col: labels["Customer ID"].map(first).fillna(0.0)})

    def count_targets(labels):
        return labels.assign(**{spend_col: labels[order_col]})

    next_order_model = spending.fit_personalized_conditional(
        train, next_order_targets(train_y, train_cutoff, validation_cutoff),
        val, next_order_targets(val_y, validation_cutoff, test_cutoff), horizon,
    )
    count_model = spending.fit_personalized_conditional(
        train, count_targets(train_y), val, count_targets(val_y), horizon,
    )

    def predict(frame, predictions):
        result = spending.predict_expected_revenue(bundle, frame, predictions).set_index("Customer ID")
        segmented = spending.apply_spending_segmentation(bundle, frame, horizon)
        # A first order is part of total horizon spending. Preserve the
        # research total and bound the separately estimated first-order amount.
        result["next_order"] = np.minimum(
            spending.predict_personalized_conditional(next_order_model, segmented),
            result[f"personalized_conditional_revenue_{horizon}d"],
        )
        probability = result[f"purchase_probability_{horizon}d"]
        result["unconditional_first_order"] = result.next_order * probability
        result["transactions"] = np.maximum(1, spending.predict_personalized_conditional(count_model, segmented)) * probability
        result["historical_segment"] = segmented["Hist_Segment"].to_numpy()
        return result

    forecast = predict(current, current_clock)
    evaluated = predict(test, test_clock)
    test_y = test_targets.set_index("Customer ID").loc[evaluated.index]
    actual = test_y[spend_col]
    buy = test_y[order_col].gt(0)
    next_actual = next_order_targets(test_y.reset_index(), test_cutoff, current["cutoff_date"].iloc[0]).set_index("Customer ID")
    estimate_col = f"personalized_expected_revenue_{horizon}d"
    conditional_col = f"personalized_conditional_revenue_{horizon}d"

    def error(actual, predicted):
        metrics = spending.evaluate_expected_revenue(actual, predicted)
        return ForecastError(
            mae=metrics["mae"], rmse=metrics["rmse"], customers=len(actual),
            middle_80_percent_residuals=np.quantile(np.asarray(actual) - np.asarray(predicted), [0.1, 0.9]).tolist(),
        )

    metrics = {
        "personalized_horizon_revenue": error(actual, evaluated[estimate_col]),
        "historical_rate_baseline": error(actual, evaluated[f"historical_rate_expected_{horizon}d"]),
        "segment_revenue_baseline": error(actual, evaluated[f"segment_expected_revenue_{horizon}d"]),
        "conditional_horizon_spending": error(actual[buy], evaluated.loc[buy, conditional_col]),
        "conditional_next_order": error(next_actual.loc[buy, spend_col], evaluated.loc[buy, "next_order"]),
        "transaction_count": error(test_y[order_col], evaluated.transactions),
    }
    rows = {customer: ResearchRevenueRow(
        conditional_spending=float(row[conditional_col]), expected_total_revenue=float(row[estimate_col]),
        conditional_next_order_amount=float(row.next_order),
        expected_next_order_revenue=float(row.unconditional_first_order),
        expected_transactions=float(row.transactions), historical_segment=row.historical_segment,
        holdout_actual_revenue=float(actual.at[customer]) if customer in actual.index else None,
        holdout_predicted_revenue=float(evaluated.at[customer, estimate_col]) if customer in evaluated.index else None,
    ) for customer, row in forecast.iterrows()}
    return ResearchRevenueSummary(
        currency=currency, model_version=spending.MODEL_VERSION, train_cutoff=train_cutoff.isoformat(),
        validation_cutoff=validation_cutoff.isoformat(), test_cutoff=test_cutoff.isoformat(),
        expected_transactions=float(forecast.transactions.sum()),
        expected_next_order_revenue=float(forecast.unconditional_first_order.sum()),
        expected_total_revenue=float(forecast[estimate_col].sum()), holdout_actual_revenue=float(actual.sum()),
        holdout_predicted_revenue=float(evaluated[estimate_col].sum()), holdout_actual_transactions=int(test_y[order_col].sum()),
        holdout_predicted_transactions=float(evaluated.transactions.sum()), holdout_buyers=int(buy.sum()),
        holdout_revenue_error_quantiles=np.quantile(actual - evaluated[estimate_col], [0.1, 0.9]).tolist(),
        metrics=metrics,
    ), rows, pd.DataFrame({
        "expected_total_revenue": evaluated[estimate_col],
        "expected_next_order_revenue": evaluated.unconditional_first_order,
        "expected_transactions": evaluated.transactions,
        "buyer_probability": evaluated[f"purchase_probability_{horizon}d"],
        "actual_expected_total_revenue": actual,
        "actual_expected_next_order_revenue": next_actual[spend_col],
        "actual_expected_transactions": test_y[order_col],
    })

_CUMULATIVE = ("expected_total_revenue", "expected_next_order_revenue", "expected_transactions")


def _project_cumulative(values, buyer_probabilities):
    corrected = np.stack([
        np.apply_along_axis(isotonic_regression, 1, values[:, :, k])
        for k in range(len(_CUMULATIVE))
    ], axis=2)
    corrected[:, :, 1] = np.minimum(corrected[:, :, 1], corrected[:, :, 0])
    corrected[:, :, 2] = np.maximum(corrected[:, :, 2], buyer_probabilities)
    return corrected

def reconcile_research_revenue(forecasts, purchase_probabilities):
    """Apply minimum squared adjustment across supported horizons, then enforce component bounds."""
    horizons = sorted(h for h, (summary, _, _) in forecasts.items() if summary is not None)
    if len(horizons) < 2:
        return

    rows = [forecasts[h][1] for h in horizons]
    customers = list(rows[0])
    if any(set(group) != set(customers) for group in rows):
        raise ValueError("Cumulative forecasts require matching customer cohorts.")
    probabilities = purchase_probabilities.set_index("Customer ID", verify_integrity=True)
    live_probabilities = probabilities.loc[customers, [f"personalized_P{h}" for h in horizons]].to_numpy()
    live_raw = np.array([[[getattr(group[c], metric) for metric in _CUMULATIVE] for group in rows] for c in customers])
    live_final = _project_cumulative(live_raw, live_probabilities)
    test_frames = [forecasts[h][2] for h in horizons]
    test_ids = test_frames[0].index
    test_cutoffs = {forecasts[h][0].test_cutoff for h in horizons}
    if len(test_cutoffs) != 1 or any(
        not frame.index.is_unique or len(frame.index) != len(test_ids)
        or not test_ids.isin(frame.index).all() for frame in test_frames
    ):
        raise ValueError("Cumulative forecast validation requires matching test cutoffs and customer cohorts.")
    test_frames = [frame.loc[test_ids] for frame in test_frames]
    test_raw = np.stack([frame[list(_CUMULATIVE)].to_numpy() for frame in test_frames], axis=1)
    test_final = _project_cumulative(test_raw, np.column_stack([frame.buyer_probability for frame in test_frames]))

    for j, horizon in enumerate(horizons):
        summary, group, _ = forecasts[horizon]
        summary.raw_cumulative = {metric: getattr(summary, metric) for metric in _CUMULATIVE}
        summary.mean_absolute_adjustment = dict(zip(
            _CUMULATIVE, np.abs(live_final[:, j] - live_raw[:, j]).mean(axis=0).tolist(), strict=True,
        ))
        for k, metric in enumerate(_CUMULATIVE):
            setattr(summary, metric, float(live_final[:, j, k].sum()))
            actual = test_frames[j][f"actual_{metric}"].to_numpy()
            for version, prediction in (("raw", test_raw[:, j, k]), ("final", test_final[:, j, k])):
                errors = actual - prediction
                summary.metrics[f"{version}_{metric}"] = ForecastError(
                    mae=float(np.abs(errors).mean()), rmse=float(np.sqrt(np.square(errors).mean())),
                    customers=len(errors), middle_80_percent_residuals=np.quantile(errors, [0.1, 0.9]).tolist(),
                )
        summary.holdout_predicted_revenue = float(test_final[:, j, 0].sum())
        summary.holdout_predicted_transactions = float(test_final[:, j, 2].sum())
        summary.holdout_revenue_error_quantiles = summary.metrics["final_expected_total_revenue"].middle_80_percent_residuals
        test_revenue = dict(zip(test_ids, test_final[:, j, 0], strict=True))
        for i, customer in enumerate(customers):
            row = group[customer]
            row.raw_cumulative = {
                metric: getattr(row, metric)
                for metric in (*_CUMULATIVE, "conditional_spending", "conditional_next_order_amount")
            }
            for k, metric in enumerate(_CUMULATIVE):
                setattr(row, metric, float(live_final[i, j, k]))
            probability = live_probabilities[i, j]
            if probability > 0:
                row.conditional_spending = row.expected_total_revenue / probability
                row.conditional_next_order_amount = row.expected_next_order_revenue / probability
            if customer in test_revenue:
                row.holdout_predicted_revenue = float(test_revenue[customer])


def summarize_research_timing(orders, predictions, cutoff):
    """Project the existing nine survival points without interpolating beyond support."""
    days = range(10, 91, 10)
    survival_columns = [f"personalized_survival_{day}d" for day in days]
    traces = (orders.loc[orders.AvailableAt.le(cutoff) & orders.PurchaseDate.lt(cutoff)]
              .groupby("Customer ID").PurchaseDate)
    history = {customer: sorted(set(times)) for customer, times in traces}

    def window(curve, threshold):
        return next((day for day, survival in zip(days, curve, strict=True) if 1 - survival >= threshold), None)

    def date_after(days):
        return (cutoff + timedelta(days=days)).isoformat()

    rows = {}
    for customer, values in predictions.set_index("Customer ID").iterrows():
        curve = values[survival_columns].astype(float).tolist()
        low, median, high = (window(curve, q) for q in (0.25, 0.5, 0.75))
        instants = history[customer][-13:]
        intervals = len(history[customer]) - 1
        delay_status = ("Insufficient personal cadence" if intervals < 3 else
                        "Past personal cadence" if values.delay_ratio >= 1 else "Within personal cadence")
        rows[customer] = ResearchTimingRow(
            survival=curve, waiting_days=(cutoff-instants[-1]).total_seconds()/86400,
            completed_intervals=intervals,
            regularized_cadence_days=(float(values.regularized_expected_gap_days)
                                      if pd.notna(values.regularized_expected_gap_days) else None),
            delay_ratio=float(values.delay_ratio) if pd.notna(values.delay_ratio) else None,
            delay_status=delay_status, history_sufficiency=str(values.history_sufficiency),
            median_window=values.personalized_median_return_interval,
            median_start=date_after(median-10) if median is not None else None,
            median_end=date_after(median) if median is not None else None,
            quantile_window_start=date_after(low-10) if low is not None and high is not None else None,
            quantile_window_end=date_after(high) if low is not None and high is not None else None,
            recent_purchases=[value.isoformat() for value in instants],
            recent_intervals_days=[(b-a).total_seconds()/86400 for a,b in zip(instants,instants[1:])],
        )
    mean_curve = predictions[survival_columns].mean().to_numpy()
    return ResearchTimingSummary(
        mean_survival=mean_curve.tolist(),
        expected_first_purchases=(-np.diff(np.r_[1.0, mean_curve]) * len(rows)).tolist(),
        median_window_customers=sum(row.median_end is not None for row in rows.values()),
        delay_counts={
            status: sum(row.delay_status == status for row in rows.values())
            for status in sorted({row.delay_status for row in rows.values()})
        },
        waiting_bins=np.histogram([row.waiting_days for row in rows.values()], bins=[0, 30, 60, 90, 180, np.inf])[0].tolist(),
    ), rows
