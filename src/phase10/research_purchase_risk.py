"""Adapt canonical uploads to the original Notebook 06 purchase clock."""

from datetime import timedelta

import numpy as np
import pandas as pd

from src import purchase_clock as clock, temporal_framework as temporal

from .business_metrics import gross_purchase_money
from .research_adapters import fit_purchase_clock_bundle, purchase_probability_sensitivities
from .research_forecasts import forecast_research_revenue, reconcile_research_revenue, summarize_research_timing
from .purchase_risk import (
    PurchaseRiskCalibrationBin, PurchaseRiskDetails, PurchaseRiskEvaluation,
    PurchaseRiskRow, PurchaseRiskSummary,
)

_RESEARCH_MODELS = {"Global": "global_hazard", "Segment-aware": "segment_hazard",
                    "Personalized": "personalized_hazard"}


def score_research_purchase_risk(purchases):
    """Return None when a dataset cannot support the monetary research model."""
    monetary = [gross_purchase_money(purchase) for purchase in purchases]
    if any(value is None for value in monetary) or len({value.currency for value in monetary}) != 1:
        return None
    # Canonical times are UTC and retain the source precision. The research
    # feature builder counts distinct invoices, then uses unique instants for gaps.
    # Do not floor these instants or merge distinct invoices on the same day.
    orders = pd.DataFrame({
        "Customer ID": [item.customer_id for item in purchases],
        "Invoice": [item.event_id for item in purchases],
        "PurchaseDate": pd.to_datetime([item.occurred_at for item in purchases], utc=True),
        "AvailableAt": pd.to_datetime([item.available_at or item.occurred_at for item in purchases], utc=True),
        "GrossRevenue": [float(value.amount) for value in monetary],
    })
    first, last = orders.PurchaseDate.min(), orders.PurchaseDate.max()
    if ((orders.AvailableAt - orders.PurchaseDate) > pd.Timedelta(days=1)).any():
        return None
    # The notebook uses one shared, fully matured 90-day TRAIN/VAL/TEST schedule.
    # Anchor that schedule to this dataset's end rather than the archive's dates.
    train_cutoff, validation_cutoff, test_cutoff = [
        last - pd.Timedelta(days=window * 91 - 1, hours=12) for window in (3, 2, 1)
    ]
    if train_cutoff - first < pd.Timedelta(days=27):
        return None
    as_of = max(last + pd.Timedelta(microseconds=1), orders.AvailableAt.max())

    def features(cutoff):
        visible = orders.loc[orders.AvailableAt.le(cutoff)]
        values = temporal.compute_historical_features(visible, cutoff)
        return values if values.empty else values.loc[values.Frequency.ge(2)].copy()

    def outcomes(values, cutoff, available_by):
        visible = orders.loc[orders.AvailableAt.le(available_by)]
        end = cutoff + pd.Timedelta(days=90)
        result = temporal.compute_future_targets(visible, values, cutoff, end, horizons=list(clock.HORIZONS))
        result[clock.CENSOR_FLAG_COL] = result[clock.EVENT_FLAG_COL].eq(0).astype(int)
        return result

    train, validation, test, current = (features(cutoff) for cutoff in
                                        (train_cutoff, validation_cutoff, test_cutoff, as_of))
    if any(values.empty for values in (train, validation, test, current)):
        return None
    train_y = outcomes(train, train_cutoff, validation_cutoff)
    validation_y = outcomes(validation, validation_cutoff, test_cutoff)
    test_y = outcomes(test, test_cutoff, as_of)
    for targets in (train_y, validation_y, test_y):
        for horizon in clock.HORIZONS:
            if targets[f"Purchased_{horizon}d"].value_counts().reindex([0, 1], fill_value=0).min() < 10:
                return None

    bundle, _ = fit_purchase_clock_bundle(train, train_y, validation, validation_y)
    validation_metrics, _ = clock.evaluate_purchase_probabilities(
        clock.predict_purchase_clock(bundle, validation), validation_y)
    test_clock = clock.predict_purchase_clock(bundle, test)
    test_metrics, test_calibration = clock.evaluate_purchase_probabilities(test_clock, test_y)
    fitted_features = temporal.apply_historical_segmentation_transform(current, bundle["segment_transform"])
    current_clock = clock.predict_purchase_clock(bundle, current)
    predictions = current_clock.set_index("Customer ID")
    train_transformed = temporal.apply_historical_segmentation_transform(train, bundle["segment_transform"])
    sensitivity = purchase_probability_sensitivities(bundle, fitted_features, train_transformed, current_clock)
    positions = {customer: i for i, customer in enumerate(current_clock["Customer ID"])}
    timing_summary, timing_rows = summarize_research_timing(orders, current_clock, as_of)
    money = {horizon: forecast_research_revenue(
        orders, current, test, test_y, current_clock, test_clock, test_cutoff, horizon, monetary[0].currency,
    ) for horizon in clock.HORIZONS}
    reconcile_research_revenue(money, current_clock)
    by_customer = fitted_features.set_index("Customer ID").to_dict("index")
    estimates = []
    for horizon in (60, 30, 90):
        horizon_index = clock.HORIZONS.index(horizon)
        rows = []
        scores = predictions[f"personalized_survival_{horizon}d"]
        for customer, score in scores.items():
            values = by_customer[customer]
            gap = values["Median_Gap_days"]
            last_purchase = values["LastPurchaseDate"]
            reference = last_purchase + timedelta(days=float(gap)) if (
                predictions.at[customer, "n_historical_gaps"] >= 3 and np.isfinite(gap)) else None
            rows.append(PurchaseRiskRow(
                customer_id=customer, probability_no_purchase=score, historical_purchase_count=values["Frequency"],
                days_since_last_purchase=values["Recency"], last_observed_purchase=last_purchase.isoformat(),
                median_observed_gap_days=float(gap) if np.isfinite(gap) else None,
                clock_reference_date=reference.isoformat() if reference is not None else None,
                clock_days_overdue=(as_of.date() - reference.date()).days if reference is not None else None,
                research_timing=timing_rows[customer] if horizon == 60 else None,
                research_revenue={h: entries[customer] for h, (_, entries, _) in money.items() if customer in entries}
                if horizon == 60 and any(entries for _, entries, _ in money.values()) else None,
                prediction_details={horizon: PurchaseRiskDetails(
                    raw_no_purchase_probability=score, recency=values["Recency"], frequency=values["Frequency"],
                    observed_tenure_days=values["Tenure_obs_days"],
                    purchases_per_observed_day=values["PurchaseRate_per_obs_day"],
                    recent_orders=values["Recent_Orders"], model_version=clock.MODEL_VERSION,
                    monetary_gross=values["Monetary_Gross"], average_order_value=values["AOV"],
                    spend_per_observed_day=values["SpendRate_per_obs_day"],
                    median_gap_days=float(gap) if np.isfinite(gap) else None,
                    historical_segment=values["Hist_Segment"],
                    feature_sensitivity={name: float(effects[positions[customer], horizon_index])
                                         for name, effects in sensitivity.items()},
                )},
            ))
        rows.sort(key=lambda row: (-row.probability_no_purchase, row.customer_id))
        val = validation_metrics.loc[validation_metrics.horizon_days.eq(horizon)].set_index("model")
        tested = test_metrics.loc[test_metrics.horizon_days.eq(horizon)].set_index("model")
        comparison = [PurchaseRiskEvaluation(
            model=code, validation_brier=val.at[name, "brier_score"],
            test_roc_auc=tested.at[name, "roc_auc"], test_brier=tested.at[name, "brier_score"],
        ) for name, code in _RESEARCH_MODELS.items()]
        chosen = comparison[-1]
        bins = test_calibration.loc[test_calibration.horizon_days.eq(horizon)
                                    & test_calibration.model.eq("Personalized")]
        calibration = [PurchaseRiskCalibrationBin(
            mean_prediction=1 - row.mean_predicted, observed_fraction=1 - row.observed_rate, customers=row.n,
        ) for row in bins.itertuples(index=False)]
        estimates.append((PurchaseRiskSummary(
            status="available", as_of=as_of.isoformat(), horizon_days=horizon, scored_customers=len(rows),
            eligible_repeat_customers=len(rows), validation_customers=len(validation), test_customers=len(test),
            selected_model=chosen.model, comparison=comparison, calibration=calibration,
            roc_auc=chosen.test_roc_auc, brier_score=chosen.test_brier,
            expected_purchasing_customers=float((1 - scores).sum()),
            mean_absolute_feature_sensitivity={name: float(np.abs(effects[:, horizon_index]).mean())
                                               for name, effects in sensitivity.items()},
            research_timing=timing_summary if horizon == 60 else None, research_revenue=money[horizon][0],
            risk_bands=np.histogram(scores, bins=[0, .2, .4, .6, .8, 1])[0].tolist(),
        ), rows))
    return estimates
