"""Dataset-independent adapters for the preserved notebook research functions."""

import numpy as np

from src import purchase_clock as pc, temporal_framework as tf


def fit_purchase_clock_bundle(training_features, training_outcomes, validation_features, validation_outcomes):
    """Fit Notebook 06's TRAIN-only segment transform and hazard candidates."""
    from src import temporal_framework as tf

    transform = tf.fit_historical_segmentation_transform(training_features, fit_role="TRAIN")
    training = tf.apply_historical_segmentation_transform(training_features, transform)
    validation = tf.apply_historical_segmentation_transform(validation_features, transform)
    periods = pc.make_person_period_data(training, training_outcomes)
    global_model = pc.fit_global_hazard(periods)
    selection = pc.fit_personalized_hazard(periods, validation, validation_outcomes)
    bundle = {
        "global": global_model,
        "segment": pc.fit_segment_hazard(periods, global_model, alpha=20, min_at_risk=20),
        "personalized_pipeline": selection["pipeline"],
        "segment_transform": transform,
        "metadata": {
            "model_version": pc.MODEL_VERSION,
            "population_median_gap_days": float(training["Median_Gap_days"].dropna().median()),
        },
    }
    return bundle, selection


def purchase_probability_sensitivities(purchase_bundle, prepared, training, predictions):
    """Batch the notebook's single-input sensitivity contrasts for saved results.

    The fitted segment stays fixed for numeric substitutions. Each feature is
    changed independently to its TRAIN median, or TRAIN mode for the segment.
    """
    fields = [*pc.NUMERIC_FEATURES, "Hist_Segment"]
    reference = {feature: float(training[feature].median()) if training[feature].notna().any() else np.nan
                 for feature in pc.NUMERIC_FEATURES}
    reference["Hist_Segment"] = training.Hist_Segment.mode().iloc[0]
    baseline = predictions[[f"personalized_P{h}" for h in pc.HORIZONS]].to_numpy()
    by_feature = {}
    pipeline = purchase_bundle["personalized_pipeline"]
    for feature in fields:
        modified = prepared.assign(**{feature: reference[feature]})
        curve = pc.hazards_to_cumulative_probabilities(pc.predict_hazard_matrix(pipeline, modified))
        contrasts = baseline - curve[[f"purchase_{h}d" for h in pc.HORIZONS]].to_numpy()
        by_feature[feature] = contrasts
    return by_feature
