import type { ReactNode } from 'react';
import { CohortRetentionHeatmap, ForecastAvailability, LifecycleTransitions, SavedAnalyticsView, type SavedOutput } from './saved-result-views';

export type BusinessSectionsPanelProps = {
  sections: Array<{
    id: string;
    label: string;
    category?: string;
    context?: string;
    module: string;
    state: string | null;
    payloadAvailable?: boolean;
    reasons: string[];
    limitation: string;
    requestedOutputs?: string[];
    deliveredOutputs?: string[];
    unavailableOutputs?: string[];
    eligiblePopulation?: number | null;
    deliveredPopulation?: number | null;
    coverage?: number | null;
  }>;
  activeSectionId: string;
  onSelectSection(id: string): void;
  outputAvailability?: SavedOutput[];
  sectionData?: Record<string, unknown> | null;
  sectionModule: string;
  modulePresent: boolean | null;
  sectionLoading?: boolean;
  sectionError?: boolean;
  onRetrySection(): void;
  supplementaryInsights?: Record<string, unknown> | null;
  supplementaryInsightsPresent?: boolean | null;
  supplementaryInsightsState?: string | null;
  supplementaryInsightsReasons?: string[];
  supplementaryInsightsLoading?: boolean;
  supplementaryInsightsError?: boolean;
  onRetryInsights?(): void;
  segmentation?: {
    population: number | null;
    assigned: number | null;
    unassigned: number | null;
    coverage: number | null;
    sizes: Array<{ segment: string; customers: number }>;
  } | null;
  businessIntelligence?: ReactNode;
};

type FieldSpec = {
  key: string;
  label: string;
  nested?: string[];
  records?: string[];
};

const VIEW_FIELDS: Record<string, FieldSpec[]> = {
  'executive-overview': [
    { key: 'customers', label: 'Customers' },
    { key: 'repeat_customers', label: 'Repeat customers' },
    { key: 'verified_purchases', label: 'Verified purchases' },
    { key: 'source_rows', label: 'Source rows' },
    { key: 'canonical_rows', label: 'Canonical rows' },
    { key: 'single_purchase_fraction', label: 'Single-purchase fraction' },
    { key: 'top_purchase_share', label: 'Top purchase share' },
    { key: 'amount_coverage', label: 'Amount coverage' },
    { key: 'coverage', label: 'Observation window', nested: ['start', 'end_exclusive'] },
    { key: 'monetary', label: 'Monetary summary', nested: ['currency', 'known_orders', 'eligible_purchase_orders', 'known_customers', 'gross_known', 'refunds_known', 'net_complete', 'mean_per_eligible_customer', 'top_customer_share'] },
    { key: 'frequency_histogram', label: 'Frequency histogram' },
    { key: 'distributions', label: 'Persisted distributions' },
    { key: 'seasonal_conclusion', label: 'Seasonal conclusion' },
    { key: 'denominator_definition', label: 'Denominator definition' },
  ],
  'data-quality': [
    { key: 'source_rows', label: 'Source rows' },
    { key: 'canonical_rows', label: 'Canonical rows' },
    { key: 'verified_purchases', label: 'Verified purchases' },
    { key: 'rejected_rows', label: 'Rejected rows' },
    { key: 'quarantined_rows', label: 'Quarantined rows' },
    { key: 'duplicate_rows', label: 'Duplicate rows' },
    { key: 'amount_coverage', label: 'Amount coverage' },
    { key: 'observation_verified', label: 'Observation verified' },
    { key: 'unavailable_fields', label: 'Unavailable fields' },
    { key: 'denominator_definition', label: 'Denominator definition' },
  ],
  segmentation: [
    { key: 'population', label: 'Population' },
    { key: 'fit_customers', label: 'Fit customers' },
    { key: 'assigned', label: 'Assigned' },
    { key: 'unassigned', label: 'Unassigned' },
    { key: 'coverage', label: 'Assignment coverage' },
    { key: 'sizes', label: 'Segment sizes', records: ['segment', 'customers', 'share'] },
    { key: 'limitations', label: 'Limitations' },
  ],
  'customer-directory': [
    { key: 'population', label: 'Population' },
    { key: 'assigned', label: 'Assigned' },
    { key: 'coverage', label: 'Assignment coverage' },
    { key: 'sizes', label: 'Segment sizes', records: ['segment', 'customers', 'share'] },
  ],
  'stochastic-retention': [
    { key: 'currency', label: 'Currency' },
    { key: 'days', label: 'Planning horizon (days)' },
    { key: 'contact_authorization_supplied', label: 'Contact authorization supplied' },
    { key: 'scenarios', label: 'Persisted scenarios', records: ['eligible', 'cost', 'hypothetical_incremental_gross', 'hypothetical_gross_less_campaign_cost', 'break_even_probability_gain', 'unsupported_probability_inputs', 'objective'] },
    { key: 'limitations', label: 'Limitations' },
  ],
  'purchase-clock': [
    { key: 'origin', label: 'Forecast origin' },
    { key: 'timing', label: 'Saved purchase-clock records', records: ['horizon_days', 'elapsed_days', 'typical_completed_gap_days', 'completed_gaps', 'median_date.predicted_at', 'model_scope', 'fallback_used'] },
  ],
  'purchase-forecasting': [
    { key: 'origin', label: 'Forecast origin' },
    { key: 'timing', label: 'Saved purchase probability records', records: ['horizon_days', 'retention.estimate', 'no_purchase_probability', 'latent_activity_probability', 'median_date.predicted_at', 'conditional_window_test_coverage', 'fallback_used'] },
  ],
  'purchase-value': [
    { key: 'origin', label: 'Forecast origin' },
    { key: 'monetary', label: 'Saved purchase-value records', records: ['forecast.currency', 'forecast.purchase_probability', 'forecast.revenue_method', 'direct_estimate.amount', 'direct_estimate.currency', 'direct_estimate.basis'] },
  ],
  'behavioral-change': [
    { key: 'cutoff', label: 'Cutoff' },
    { key: 'counts', label: 'Persisted change counts' },
    { key: 'rows', label: 'Customer-level records' },
    { key: 'limitations', label: 'Limitations' },
  ],
  'prediction-reliability': [
    { key: 'horizons', label: 'Persisted horizon evidence', records: ['days', 'status', 'mathematical_support', 'authorized', 'score.brier', 'score.log_loss', 'score.roc_auc', 'score.rmse', 'score.bias', 'baseline.brier', 'baseline.log_loss', 'window.empirical_coverage', 'window.abstained', 'window.released'] },
    { key: 'monetary_metrics', label: 'Persisted monetary metrics' },
    { key: 'monetary_baselines', label: 'Persisted monetary baselines' },
    { key: 'customers', label: 'Customer-level support records' },
    { key: 'limitations', label: 'Limitations' },
  ],
  'explainable-predictions': [
    { key: 'rows', label: 'Persisted explanation records' },
  ],
  'revenue-exposure': [
    { key: 'cutoff', label: 'Cutoff' },
    { key: 'days', label: 'Horizon (days)' },
    { key: 'currency', label: 'Currency' },
    { key: 'population', label: 'Population', nested: ['definition', 'denominator', 'included', 'exclusion_reason'] },
    { key: 'forecast_eligible', label: 'Forecast eligible' },
    { key: 'paired', label: 'Paired observations' },
    { key: 'projected_total', label: 'Projected total', nested: ['amount', 'currency', 'basis'] },
    { key: 'paired_forecast_total', label: 'Paired forecast total', nested: ['amount', 'currency', 'basis'] },
    { key: 'paired_reference_total', label: 'Paired reference total', nested: ['amount', 'currency', 'basis'] },
    { key: 'signed_portfolio_shortfall', label: 'Signed portfolio shortfall', nested: ['amount', 'currency', 'basis'] },
    { key: 'summed_positive_exposure', label: 'Summed positive exposure', nested: ['amount', 'currency', 'basis'] },
    { key: 'top_decile_share', label: 'Top-decile share' },
    { key: 'limitations', label: 'Limitations' },
  ],
  'retention-planning': [
    { key: 'currency', label: 'Currency' },
    { key: 'days', label: 'Planning horizon (days)' },
    { key: 'contact_authorization_supplied', label: 'Contact authorization supplied' },
    { key: 'scenarios', label: 'Persisted scenarios', records: ['eligible', 'cost', 'hypothetical_incremental_gross', 'hypothetical_gross_less_campaign_cost', 'break_even_probability_gain', 'unsupported_probability_inputs', 'objective'] },
    { key: 'limitations', label: 'Limitations' },
  ],
  'customer-trajectories': [
    { key: 'cutoff', label: 'Cutoff' },
    { key: 'configuration', label: 'Persisted configuration', nested: ['bin_days', 'bins', 'minimum_observed_bins', 'alignment', 'currency'] },
    { key: 'customers', label: 'Customer-level trajectory records' },
    { key: 'limitations', label: 'Limitations' },
  ],
  'functional-data-analysis': [
    { key: 'population', label: 'Population', nested: ['definition', 'denominator', 'included', 'exclusion_reason'] },
    { key: 'eligible', label: 'Eligible population' },
    { key: 'heldout_reconstruction_rmse', label: 'Held-out reconstruction RMSE' },
    { key: 'evidence', label: 'Persisted evidence', nested: ['method', 'split', 'status'] },
    { key: 'customers', label: 'Customer-level functional records' },
  ],
  'trajectory-clustering': [
    { key: 'population', label: 'Population', nested: ['definition', 'denominator', 'included', 'exclusion_reason'] },
    { key: 'eligible', label: 'Eligible population' },
    { key: 'heldout_reconstruction_rmse', label: 'Held-out reconstruction RMSE' },
    { key: 'evidence', label: 'Persisted evidence', nested: ['method', 'split', 'status'] },
    { key: 'customers', label: 'Customer-level cluster records' },
  ],
  'customer-lifecycle': [
    { key: 'periods', label: 'Persisted lifecycle periods', records: ['cutoff', 'first_observed', 'unassigned', 'known_population'] },
    { key: 'transitions', label: 'Persisted transitions', records: ['start_cutoff', 'end_cutoff', 'source', 'destination', 'count', 'source_denominator', 'proportion'] },
    { key: 'comparable_people_per_pair', label: 'Comparable people per pair' },
    { key: 'limitations', label: 'Limitations' },
  ],
  'cohort-retention': [
    { key: 'currency', label: 'Currency' },
    { key: 'cells', label: 'Persisted cohort cells', records: ['cohort_start', 'age', 'members', 'eligible_denominator', 'mature', 'active_members', 'period_purchase_retention', 'cumulative_repeat_retention', 'gross', 'cumulative_gross', 'per_eligible_member', 'per_active_member', 'monetary_complete'] },
    { key: 'limitations', label: 'Limitations' },
  ],
  'dataset-drift': [
    { key: 'reference_version', label: 'Reference dataset version' },
    { key: 'current_version', label: 'Current dataset version' },
    { key: 'decisions', label: 'Persisted drift decisions' },
    { key: 'reference_population', label: 'Reference population' },
    { key: 'current_population', label: 'Current population' },
    { key: 'newly_observed', label: 'Newly observed' },
    { key: 'absent_from_current', label: 'Absent from current' },
    { key: 'segment_reference', label: 'Reference segment distribution' },
    { key: 'segment_current', label: 'Current segment distribution' },
    { key: 'segment_comparable', label: 'Comparable segment population' },
    { key: 'reference_invalid_rows', label: 'Reference invalid rows' },
    { key: 'current_invalid_rows', label: 'Current invalid rows' },
    { key: 'features', label: 'Persisted feature drift records', records: ['feature', 'reference_support', 'current_support', 'ks_distance'] },
    { key: 'performance_brier_change', label: 'Brier score change' },
    { key: 'performance_log_loss_change', label: 'Log loss change' },
    { key: 'performance_coverage_change', label: 'Coverage change' },
    { key: 'monetary_bias_change', label: 'Monetary bias change' },
    { key: 'limitations', label: 'Limitations' },
  ],
};

const PRIVATE_OR_INTERNAL_KEY = /(^id$|customer.?id|artifact|storage|object.?key|signed.?url|path|uri|signature|digest|locator|workspace.?key|lineage.?key|dataset_version)/i;

function pathValue(source: Record<string, unknown>, path: string): unknown {
  return path.split('.').reduce<unknown>((current, part) => {
    if (!current || typeof current !== 'object' || Array.isArray(current)) return undefined;
    return (current as Record<string, unknown>)[part];
  }, source);
}

function scalarLabel(value: unknown): string | null {
  if (value === null) return 'Null in saved result';
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') return String(value);
  return null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value));
}

function fieldLabel(value: unknown, spec: FieldSpec): string {
  const scalar = scalarLabel(value);
  if (scalar !== null) return scalar;
  if (Array.isArray(value)) {
    if (spec.records?.length && value.some(isRecord)) {
      const records = value.filter(isRecord);
      const rows = records.slice(0, 5).map((record, index) => {
        const cells = spec.records
          ?.filter((key) => !PRIVATE_OR_INTERNAL_KEY.test(key) && pathValue(record, key) !== undefined)
          .map((key) => `${key.split('.').map((part) => part.replaceAll('_', ' ')).join(' ')}: ${scalarLabel(pathValue(record, key)) ?? 'Structured value saved'}`) ?? [];
        return cells.length ? `Record ${index + 1} — ${cells.join(' · ')}` : '';
      }).filter(Boolean);
      if (records.length > rows.length) rows.push(`${records.length - rows.length} additional persisted records`);
      return rows.join(' | ') || `${value.length} persisted records`;
    }
    const values = value.map(scalarLabel).filter((item): item is string => item !== null);
    return values.length ? values.join(', ') : `${value.length} persisted records`;
  }
  if (isRecord(value) && spec.nested) {
    const entries = spec.nested
      .filter((key) => !PRIVATE_OR_INTERNAL_KEY.test(key) && value[key] !== undefined)
      .map((key) => `${key.replaceAll('_', ' ')}: ${scalarLabel(value[key]) ?? 'Structured value saved'}`);
    return entries.length ? entries.join(' · ') : 'Structured value saved';
  }
  if (isRecord(value) && spec.key === 'counts') {
    const entries = Object.entries(value)
      .filter(([key, child]) => !PRIVATE_OR_INTERNAL_KEY.test(key) && (typeof child === 'number' || typeof child === 'string'))
      .map(([key, child]) => `${key.replaceAll('_', ' ')}: ${String(child)}`);
    return entries.length ? entries.join(' · ') : 'No count values supplied';
  }
  if (isRecord(value)) {
    const entries = Object.entries(value)
      .filter(([key, child]) => !PRIVATE_OR_INTERNAL_KEY.test(key) && (typeof child === 'string' || typeof child === 'number' || typeof child === 'boolean' || child === null))
      .slice(0, 6)
      .map(([key, child]) => `${key.replaceAll('_', ' ')}: ${scalarLabel(child)}`);
    return entries.length ? entries.join(' · ') : 'Structured value saved';
  }
  return 'Not supplied';
}

function resultPayload(data: Record<string, unknown> | null | undefined, module: string) {
  if (!data) return null;
  if (isRecord(data[module])) return data[module] as Record<string, unknown>;
  if (isRecord(data.payload)) return data.payload;
  return data;
}

function resultFields(viewId: string, data: Record<string, unknown> | null | undefined, module: string) {
  const payload = resultPayload(data, module);
  if (!payload) return [];
  return (VIEW_FIELDS[viewId] ?? [])
    .filter((field) => !PRIVATE_OR_INTERNAL_KEY.test(field.key))
    .map((field) => ({ label: field.label, value: pathValue(payload, field.key), field }))
    .filter(({ value }) => value !== undefined);
}

function insightRecords(data: Record<string, unknown> | null | undefined) {
  const payload = resultPayload(data, 'insights');
  return payload && Array.isArray(payload.insights) ? payload.insights : [];
}

const shown = (value: string | number | null) => value === null ? 'Not reported' : String(value);

const BUSINESS_AREA_ORDER = [
  'Business Overview',
  'Customer Segmentation',
  'Customer Retention and Churn',
  'Revenue and Customer Value',
  'Customer Profiles',
] as const;

const BUSINESS_AREA_CONTEXT: Record<string, string> = {
  'Business Overview': 'Validated summary evidence and data readiness',
  'Customer Segmentation': 'Saved groupings and population comparisons',
  'Customer Retention and Churn': 'Observed behavior, timing, and retention evidence',
  'Revenue and Customer Value': 'Saved forecasts, financial scopes, and evaluation support',
  'Customer Profiles': 'Customer-level evidence is available only through authorized controls',
};

function SegmentProfiles({ payload }: { payload: Record<string, unknown> }) {
  const currency = typeof payload.currency === 'string' ? payload.currency : null;
  const monetary = payload.mode === 'RFM' && currency !== null;
  const profiles = Array.isArray(payload.profiles) ? payload.profiles.filter(isRecord) : [];
  const number = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 });
  if (!profiles.length) return null;

  return <section className="oelp-block">
    <h3>Saved segment profiles</h3>
    <p>{monetary ? 'Recency, frequency and gross purchase value (RFM)' : 'Recency and frequency (RF)'}.
      Values are fitted cluster centers shown in their original units.</p>
    <div className="ci-table-wrap" role="region" aria-label="Saved segment profiles" tabIndex={0}>
      <table>
        <thead><tr><th scope="col">Segment</th><th scope="col">Assigned customers</th>
          <th scope="col">Recency (days)</th><th scope="col">Purchase count</th>
          {monetary && <th scope="col">Gross purchase value ({currency})</th>}</tr></thead>
        <tbody>{profiles.map((profile) => {
          const center = Array.isArray(profile.center) ? profile.center : [];
          const dimensions = monetary ? [0, 1, 2] : [0, 1];
          return <tr key={String(profile.segment)}><th scope="row">{scalarLabel(profile.segment)}</th>
            <td>{scalarLabel(profile.customers)}</td>
            {dimensions.map((index) => <td key={index}>{typeof center[index] === 'number' ? number.format(center[index]) : 'Unavailable'}</td>)}
          </tr>;
        })}</tbody>
      </table>
    </div>
  </section>;
}

function SavedDomainVisual({ viewId, data, module }: { viewId: string; data: Record<string, unknown> | null | undefined; module: string }) {
  const payload = resultPayload(data, module);
  if (!payload) return null;
  if (viewId === 'cohort-retention' && Array.isArray(payload.cells)) {
    return <CohortRetentionHeatmap cells={payload.cells.filter(isRecord)} configuration={isRecord(payload.configuration) ? payload.configuration : undefined} />;
  }
  if (viewId === 'customer-lifecycle' && Array.isArray(payload.transitions) && payload.transitions.length) {
    return <LifecycleTransitions transitions={payload.transitions.filter(isRecord)} />;
  }
  if ((viewId === 'segmentation' || viewId === 'customer-directory') ) {
    const sizes = Array.isArray(payload.sizes)
      ? payload.sizes.filter(isRecord).filter((item) => typeof item.segment === 'string')
      : isRecord(payload.sizes) ? Object.entries(payload.sizes).map(([segment, customers]) => ({ segment, customers })) : [];
    const max = Math.max(...sizes.map((item) => typeof item.customers === 'number' ? item.customers : 0), 0);
    return <>
      <section className="oelp-block"><h3>Saved segment distribution</h3>{sizes.length ? <div className="oelp-bars">{sizes.map((item, index) => <div className="oelp-bar-row" key={`${item.segment}-${index}`}><span>{String(item.segment)}</span><div className="oelp-bar-track"><i style={{ transform: `scaleX(${max > 0 && typeof item.customers === 'number' ? item.customers / max : 0})` }} /></div><b>{item.customers === null ? 'Null' : typeof item.customers === 'number' ? item.customers : 'Not reported'}</b></div>)}</div> : <p className="oelp-no-reasons">No saved segment-size records were returned. This missing evidence is not a zero count.</p>}</section>
      {viewId === 'segmentation' && <SegmentProfiles payload={payload} />}
    </>;
  }
  return null;
}

export default function BusinessSectionsPanel({
  sections,
  activeSectionId,
  onSelectSection,
  sectionData,
  outputAvailability = [],
  sectionModule,
  modulePresent,
  sectionLoading = false,
  sectionError = false,
  onRetrySection,
  supplementaryInsights,
  supplementaryInsightsPresent = false,
  supplementaryInsightsState,
  supplementaryInsightsReasons = [],
  supplementaryInsightsLoading = false,
  supplementaryInsightsError = false,
  onRetryInsights,
  segmentation,
  businessIntelligence,
}: BusinessSectionsPanelProps) {
  const active = sections.find((section) => section.id === activeSectionId);
  const dataFields = active ? resultFields(active.id, sectionData, sectionModule) : [];
  const payload = active?.payloadAvailable ? resultPayload(sectionData, sectionModule) : null;
  const visual = active && payload ? <><SavedDomainVisual viewId={active.id} data={sectionData} module={sectionModule} />
    <SavedAnalyticsView view={active.id} payload={payload} /></> : null;
  const insights = active?.id === 'executive-overview' ? insightRecords(supplementaryInsights) : [];
  const categories = [...BUSINESS_AREA_ORDER, ...new Set(sections.map(({ category }) => category).filter(
    (category): category is string => Boolean(category) && !BUSINESS_AREA_ORDER.includes(category as typeof BUSINESS_AREA_ORDER[number]),
  ))];
  const insightField: FieldSpec = {
    key: 'insights',
    label: 'Saved insight evidence',
    records: ['rule', 'statement', 'evidence_source', 'numerator', 'denominator', 'priority', 'limitation'],
  };

  return (
    <section className="oelp-sections" aria-label="Business intelligence sections">
      <style>{`
        .oelp-sections { --oelp-ink:#203b34; --oelp-muted:#566b60; --oelp-line:#e3dfd3; --oelp-paper:#fcfbf6; --oelp-gold:#c99c58; color:var(--oelp-ink); display:grid; grid-template-columns:minmax(220px,.78fr) minmax(0,1.7fr); gap:18px; align-items:start; font-family:var(--app-font-sans,'DM Sans',sans-serif); }
        .oelp-sections * { box-sizing:border-box; }
        .oelp-nav,.oelp-detail { min-width:0; border:1px solid var(--oelp-line); border-radius:10px; background:var(--oelp-paper); }
        .oelp-nav { overflow:hidden; }
        .oelp-nav-head { padding:18px 18px 14px; border-bottom:1px solid var(--oelp-line); }
        .oelp-kicker { color:#80582f; font:10px var(--app-font-mono,'DM Mono',monospace); letter-spacing:.13em; text-transform:uppercase; }
        .oelp-nav-head h2,.oelp-detail h2 { margin:6px 0 0; font:600 19px/1.2 var(--app-font-serif,'Newsreader',Georgia,serif); letter-spacing:-.025em; }
        .oelp-nav-head p { margin:7px 0 0; color:var(--oelp-muted); font-size:11px; line-height:1.5; }
        .oelp-nav-list { display:grid; gap:10px; padding:10px; max-height:670px; overflow:auto; }
        .oelp-category { min-width:0; }
        .oelp-category-head { display:flex; justify-content:space-between; align-items:baseline; gap:8px; padding:8px 7px 5px; color:#38584b; font:700 10px/1.35 var(--app-font-sans,'DM Sans',sans-serif); }
        .oelp-category-count { flex:0 0 auto; color:#8b948d; font:9px var(--app-font-mono,'DM Mono',monospace); }
        .oelp-category-context { margin:0 7px 5px; color:#839087; font-size:9px; line-height:1.4; }
        .oelp-category-items { display:grid; gap:2px; }
        .oelp-nav-item { width:100%; display:grid; grid-template-columns:minmax(0,1fr) 8px; align-items:center; gap:9px; border:1px solid transparent; border-radius:6px; padding:8px 8px; text-align:left; color:#52665d; background:transparent; font:600 11px/1.35 var(--app-font-sans,'DM Sans',sans-serif); cursor:pointer; }
        .oelp-nav-item:hover { background:#f4f2e9; color:var(--oelp-ink); }
        .oelp-nav-item[aria-pressed="true"] { border-color:#dcd5c3; background:#f2efe4; color:var(--oelp-ink); }
        .oelp-nav-copy { display:grid; gap:3px; }
        .oelp-nav-context { color:#8a958e; font:400 9px/1.35 var(--app-font-sans,'DM Sans',sans-serif); }
        .oelp-nav-item:focus-visible { outline:3px solid #9a7b48; outline-offset:2px; position:relative; z-index:1; }
        .oelp-active-mark { width:6px; height:6px; border-radius:50%; background:transparent; }
        .oelp-nav-item[aria-pressed="true"] .oelp-active-mark { background:var(--oelp-gold); }
        .oelp-detail { padding:clamp(18px,3vw,28px); }
        .oelp-detail-top { display:flex; justify-content:space-between; align-items:flex-start; gap:18px; padding-bottom:18px; border-bottom:1px solid var(--oelp-line); }
        .oelp-module { margin-top:8px; color:var(--oelp-muted); font:10px var(--app-font-mono,'DM Mono',monospace); overflow-wrap:anywhere; }
        .oelp-state { flex:0 0 auto; max-width:44%; padding:6px 9px; border:1px solid #dcd8cc; border-radius:5px; color:#4f675b; background:#f5f3eb; font:10px/1.3 var(--app-font-mono,'DM Mono',monospace); overflow-wrap:anywhere; }
        .oelp-block { padding:18px 0; border-bottom:1px solid var(--oelp-line); }
        .oelp-block:last-child { border-bottom:0; padding-bottom:0; }
        .oelp-block h3 { margin:0 0 10px; color:#52665d; font:10px var(--app-font-mono,'DM Mono',monospace); letter-spacing:.1em; text-transform:uppercase; }
        .oelp-reasons { display:grid; gap:8px; margin:0; padding-left:18px; color:#52665d; font-size:12px; line-height:1.55; }
        .oelp-reasons li::marker { color:var(--oelp-gold); }
        .oelp-no-reasons,.oelp-no-segmentation { color:#5b6b61; font-size:11px; line-height:1.55; }
        .oelp-gap { border:1px solid #e7d5ae; border-left:3px solid var(--oelp-gold); border-radius:6px; padding:12px 14px; color:#655337; background:#f7f2e6; font-size:12px; line-height:1.55; overflow-wrap:anywhere; }
        .oelp-gap strong { display:block; margin-bottom:4px; font:10px var(--app-font-mono,'DM Mono',monospace); letter-spacing:.08em; text-transform:uppercase; }
        .oelp-summary { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:1px; margin:0 0 14px; border:1px solid var(--oelp-line); border-radius:7px; overflow:hidden; background:var(--oelp-line); }
        .oelp-summary div { min-width:0; padding:10px; background:#faf9f4; }
        .oelp-summary dt { color:#5c6f65; font:9px var(--app-font-mono,'DM Mono',monospace); text-transform:uppercase; letter-spacing:.05em; }
        .oelp-summary dd { margin:6px 0 0; color:#315548; font:500 14px var(--app-font-mono,'DM Mono',monospace); overflow-wrap:anywhere; }
        .oelp-segment-list { display:grid; gap:0; border-top:1px solid #eeece4; }
        .oelp-segment-row { display:flex; justify-content:space-between; gap:14px; padding:10px 2px; border-bottom:1px solid #eeece4; color:#52665d; font-size:11px; }
        .oelp-segment-row strong { color:#315548; font:500 11px var(--app-font-mono,'DM Mono',monospace); }
        .oelp-view-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; margin:16px 0 0; }
        .oelp-view-item { min-width:0; padding:12px; border:1px solid #e9e6dc; border-radius:6px; background:#faf9f4; }
        .oelp-view-item span { display:block; color:#5c6f65; font:9px var(--app-font-mono,'DM Mono',monospace); text-transform:uppercase; letter-spacing:.06em; }
        .oelp-view-item strong { display:block; margin-top:7px; color:#315548; font:500 12px/1.45 var(--app-font-mono,'DM Mono',monospace); overflow-wrap:anywhere; }
        .oelp-chart { min-width:0; overflow:hidden; height:250px; margin:12px 0; }
        .oelp-chart .recharts-cartesian-axis-tick-value { fill:#52665d; font-size:10px; }
        .oelp-chart .recharts-cartesian-axis-label { fill:#52665d; font-size:10px; }
        .oelp-chart .recharts-cartesian-axis-line { stroke:#9aa79d; }
        .oelp-chart .recharts-cartesian-grid line { stroke:#d9ddd4; }
        .oelp-chart .recharts-tooltip-wrapper { font:11px var(--app-font-sans,'DM Sans',sans-serif); }
        .ci-dashboard .recharts-cartesian-axis-tick-value { fill:#52665d; font-size:10px; }
        .ci-dashboard .recharts-cartesian-axis-label { fill:#52665d; font-size:10px; }
        .ci-dashboard .recharts-cartesian-axis-line { stroke:#9aa79d; }
        .ci-dashboard .recharts-cartesian-grid line { stroke:#d9ddd4; }
        .ci-dashboard .recharts-tooltip-wrapper { font:11px var(--app-font-sans,'DM Sans',sans-serif); }
        .oelp-data-table { width:100%; border-collapse:collapse; color:#315548; font-size:11px; }
        .oelp-data-table th,.oelp-data-table td { padding:8px; text-align:left; border-bottom:1px solid #e6e2d8; white-space:nowrap; }
        .oelp-data-table th { background:#f6f4eb; }
        .oelp-sr-only { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); }
        .oelp-selected-customers { columns: 3 130px; overflow-wrap:anywhere; }
        .oelp-view-item strong.multiline { white-space:pre-line; }
         .oelp-heatmap-wrap { width:100%; overflow:auto; border:1px solid #e6e2d8; border-radius:7px; }
         .oelp-heatmap { min-width:540px; border-collapse:separate; border-spacing:1px; background:#e8e4d9; }
         .oelp-heatmap th,.oelp-heatmap td { padding:9px; text-align:left; color:#405c4f; font:10px var(--app-font-mono,'DM Mono',monospace); white-space:nowrap; }
         .oelp-heatmap td { min-width:86px; vertical-align:top; }
         .oelp-heatmap td small { display:block; margin-top:5px; color:#566b60; font-size:8px; }
         .oelp-visual-note { margin:8px 0 0; color:#566b60; font-size:9px; }
         .oelp-lifecycle { list-style:none; display:grid; gap:0; margin:0; padding:0 0 0 12px; border-left:1px solid #d9d3c4; }
         .oelp-lifecycle li { display:grid; grid-template-columns:minmax(0,1fr) auto; gap:14px; position:relative; padding:4px 0 17px 17px; }
         .oelp-lifecycle-mark { position:absolute; left:-16px; top:8px; width:7px; height:7px; border:2px solid #fcfbf6; border-radius:50%; background:#bc9657; box-shadow:0 0 0 1px #bc9657; }
         .oelp-lifecycle strong { display:block; color:#405c4f; font-size:11px; }
         .oelp-lifecycle strong span { color:#bf9550; padding:0 4px; }
         .oelp-lifecycle small { display:block; margin-top:5px; color:#5c6f65; font:9px var(--app-font-mono,'DM Mono',monospace); }
         .oelp-lifecycle li > b { text-align:right; color:#355548; font:500 11px var(--app-font-mono,'DM Mono',monospace); }
         .oelp-lifecycle li > b small { font-size:8px; font-weight:400; }
         .oelp-bars { display:grid; gap:10px; }
         .oelp-bar-row { display:grid; grid-template-columns:minmax(80px,.65fr) minmax(90px,1.5fr) 54px; align-items:center; gap:10px; color:#52665d; font-size:10px; }
         .oelp-bar-track { height:8px; overflow:hidden; border-radius:5px; background:#eeece4; }
         .oelp-bar-track i { display:block; height:100%; transform-origin:left center; border-radius:inherit; background:#8baf98; }
         .oelp-bar-row b { text-align:right; color:#355548; font:500 10px var(--app-font-mono,'DM Mono',monospace); }
        .oelp-output-block { display:grid; gap:8px; }
        .oelp-output-block p { margin:0; color:#566b60; font-size:11px; line-height:1.5; }
        .oelp-output-block strong { color:#425a4e; }
        .oelp-list { display:flex; flex-wrap:wrap; gap:6px; margin-top:7px; }
        .oelp-chip { padding:5px 8px; border:1px solid #e3dfd3; border-radius:4px; color:#52665d; background:#faf9f4; font:9px var(--app-font-mono,'DM Mono',monospace); }
        .oelp-loading { height:72px; margin-top:15px; border-radius:6px; background:linear-gradient(100deg,#eeece4 20%,#f8f7f1 45%,#eeece4 70%); background-size:200% 100%; animation:oelp-shimmer 1.4s ease infinite; }
        .oelp-loading-copy { display:block; margin-top:7px; color:#68776e; font-size:10px; }
        .oelp-retry { border:0; margin:8px 0 0; padding:0; color:#315548; background:none; font:700 11px var(--app-font-sans,sans-serif); text-decoration:underline; cursor:pointer; }
        @keyframes oelp-shimmer { to { background-position:-200% 0; } }
        @media(max-width:760px) { .oelp-sections { grid-template-columns:1fr; gap:12px; } .oelp-nav-list { display:flex; max-height:none; overflow-x:auto; padding:9px; scroll-snap-type:x proximity; } .oelp-category { flex:0 0 min(78vw,245px); scroll-snap-align:start; } .oelp-category-items { gap:3px; } .oelp-nav-item { min-height:46px; } .oelp-summary { grid-template-columns:repeat(2,minmax(0,1fr)); } .oelp-chart { height:235px; margin:8px 0; } }
        @media(prefers-reduced-motion:no-preference) { .oelp-nav-item { transition:background-color .15s ease,color .15s ease; } }
      `}</style>
      <nav className="oelp-nav" aria-label="Analysis section navigation">
        <div className="oelp-nav-head">
          <div className="oelp-kicker">Phase 10 / saved review</div>
          <h2>Business areas</h2>
          <p>Choose a business question. Only saved module evidence is shown; missing values are not treated as zero.</p>
        </div>
        <div className="oelp-nav-list">
          {categories.map((category) => {
            const items = sections.filter((section) => (section.category ?? 'Business Overview') === category);
            if (!items.length) return null;
            return <section className="oelp-category" aria-label={category} key={category}>
              <div className="oelp-category-head"><span>{category}</span><span className="oelp-category-count">{String(items.length).padStart(2, '0')} views</span></div>
              <p className="oelp-category-context">{BUSINESS_AREA_CONTEXT[category] ?? 'Saved module views'}</p>
              <div className="oelp-category-items">
                {items.map((section) => (
                  <button
                    className="oelp-nav-item"
                    type="button"
                    key={section.id}
                    aria-pressed={section.id === activeSectionId}
                    onClick={() => onSelectSection(section.id)}
                  >
                    <span className="oelp-nav-copy"><span>{section.label}</span>{section.context && <span className="oelp-nav-context">{section.context}</span>}</span>
                    <span className="oelp-active-mark" aria-hidden="true" />
                  </button>
                ))}
              </div>
            </section>;
          })}
        </div>
      </nav>

      <div className="oelp-detail" aria-live="polite">
        {!active ? (
          <div className="oelp-no-segmentation">Choose a saved-result view to review. No metrics are implied before a saved section is selected.</div>
        ) : (
          <>
            <header className="oelp-detail-top">
              <div>
                <div className="oelp-kicker">Persisted module view</div>
                <h2>{active.label}</h2>
                <div className="oelp-module">{active.category ?? 'Saved business area'} · saved evidence</div>
              </div>
              <span className="oelp-state" aria-label={`Saved result state: ${active.state ?? 'Loading saved result'}`}>
                {active.state ?? 'Loading saved result'}
              </span>
            </header>
            <section className="oelp-block" aria-labelledby="oelp-reasons-heading">
              <h3 id="oelp-reasons-heading">Saved reasons and limitations</h3>
              {active.reasons.length
                ? <ul className="oelp-reasons">{active.reasons.map((reason, index) => <li key={`${index}-${reason}`}>{reason}</li>)}</ul>
                : <p className="oelp-no-reasons">No reasons supplied by this result.</p>}
            </section>
            {(active.requestedOutputs?.length || active.deliveredOutputs?.length || active.unavailableOutputs?.length) ? (
              <section className="oelp-block oelp-output-block" aria-label="Persisted output availability">
                {active.requestedOutputs?.length ? <p><strong>Requested outputs</strong><span className="oelp-list">{active.requestedOutputs.map((item) => <span className="oelp-chip" key={`requested-${item}`}>{item}</span>)}</span></p> : null}
                {active.deliveredOutputs?.length ? <p><strong>Delivered outputs</strong><span className="oelp-list">{active.deliveredOutputs.map((item) => <span className="oelp-chip" key={`delivered-${item}`}>{item}</span>)}</span></p> : null}
                {active.unavailableOutputs?.length ? <p><strong>Unavailable outputs</strong><span className="oelp-list">{active.unavailableOutputs.map((item) => <span className="oelp-chip" key={`unavailable-${item}`}>{item}</span>)}</span></p> : null}
                <dl className="oelp-summary">
                  <div><dt>Eligible population</dt><dd>{shown(active.eligiblePopulation ?? null)}</dd></div>
                  <div><dt>Delivered population</dt><dd>{shown(active.deliveredPopulation ?? null)}</dd></div>
                  <div><dt>Coverage</dt><dd>{shown(active.coverage ?? null)}</dd></div>
                  <div><dt>Module state</dt><dd>{active.state ?? 'Not reported'}</dd></div>
                </dl>
              </section>
            ) : null}
            {active.limitation ? <aside className="oelp-block" aria-label="Section limitation"><div className="oelp-gap"><strong>Section limitation</strong>{active.limitation}</div></aside> : null}

            {active.id === 'executive-overview' && businessIntelligence}

            {active.id === 'customer-directory' ? (
              <p className="oelp-gap"><strong>Customer directory</strong><a href="#customer-directory-controls">Open authorized customer filters and profiles</a>.</p>
            ) : null}

            {visual}
            {active.module === 'forecasts' && modulePresent && <ForecastAvailability view={active.id} outputs={outputAvailability} />}

            {active.id === 'executive-overview' ? (
              <section className="oelp-block" aria-label="Saved insights module">
                <h3>Saved insight evidence</h3>
                {supplementaryInsightsPresent ? <p className="oelp-no-reasons">Saved insights state: {supplementaryInsightsState ?? 'Not reported'}</p> : null}
                {supplementaryInsightsPresent && supplementaryInsightsReasons.length ? <ul className="oelp-reasons">{supplementaryInsightsReasons.map((reason, index) => <li key={`${index}-${reason}`}>{reason}</li>)}</ul> : null}
                {supplementaryInsightsPresent === null ? <div className="oelp-loading" role="status" aria-label="Loading saved insights state" /> :
                  !supplementaryInsightsPresent ? <div className="oelp-gap" role="status"><strong>Insights module absent</strong>No persisted insights module is listed in this result.</div> :
                    supplementaryInsightsLoading ? <div role="status" aria-label="Loading saved insights"><div className="oelp-loading" /><span className="oelp-loading-copy">Loading saved insight records…</span></div> :
                      supplementaryInsightsError ? <div className="oelp-gap" role="alert"><strong>Saved insights unavailable</strong>Insight details could not be read for this result.<button type="button" className="oelp-retry" onClick={onRetryInsights}>Retry insights</button></div> :
                        ['AVAILABLE', 'PARTIALLY_AVAILABLE', 'LIMITED'].includes(supplementaryInsightsState ?? '') ? insights.length
                          ? <div className="oelp-view-grid"><div className="oelp-view-item"><span>{insightField.label}</span><strong className="multiline">{fieldLabel(insights, insightField)}</strong></div></div>
                          : <p className="oelp-no-segmentation">The saved insights module returned no insight records. No substitute or zero-valued insight is shown.</p>
                          : <div className="oelp-gap" role="status">
                            <strong>{supplementaryInsightsState ?? 'Insights state not reported'}</strong>
                            {`The saved insights module is ${supplementaryInsightsState ?? 'unavailable'}; no executive insight claims are presented.`}
                          </div>}
              </section>
            ) : null}

            {modulePresent === null ? (
              <section className="oelp-block" aria-label="Loading saved module">
                <h3>Persisted details</h3>
                <div role="status" aria-label="Loading saved module state"><div className="oelp-loading" /><span className="oelp-loading-copy">Checking saved module availability…</span></div>
              </section>
            ) : modulePresent && active.payloadAvailable ? (
              <section className="oelp-block" aria-label={`Persisted ${active.label} details`}>
                <h3>Persisted details</h3>
                {sectionLoading ? <div role="status" aria-label={`Loading persisted ${active.label} details`}><div className="oelp-loading" /><span className="oelp-loading-copy">Loading saved fields for {active.label}…</span></div> :
                  sectionError ? <div className="oelp-gap" role="alert"><strong>Saved module unavailable</strong>The {active.module} section could not be read for this result.<button type="button" className="oelp-retry" onClick={onRetrySection}>Retry module details</button></div> :
                    dataFields.length ? <div className="oelp-view-grid">
                      {dataFields.map(({ label, value, field }) => <div className="oelp-view-item" key={field.key}>
                        <span>{label}</span>
                        <strong>{fieldLabel(value, field)}</strong>
                      </div>)}
                    </div> : <p className="oelp-no-segmentation">No saved fields were returned for this view. This is unavailable evidence, not a zero-valued result.</p>}
              </section>
            ) : modulePresent ? (
              <div className="oelp-gap" role="status">
                <strong>{active.state ?? 'Module output unavailable'}</strong>
                {active.limitation || `The saved ${active.module} module did not provide an available ${active.label.toLowerCase()} payload.`}
              </div>
            ) : (
              <div className="oelp-gap" role="status">
                <strong>Module absent from saved result</strong>
                This result does not list the {active.module} module. No section request was made.
              </div>
            )}

            {segmentation && (
              <section className="oelp-block" aria-labelledby="oelp-segmentation-heading">
                <h3 id="oelp-segmentation-heading">Persisted segmentation summary</h3>
                <dl className="oelp-summary">
                  <div><dt>Population</dt><dd>{shown(segmentation.population)}</dd></div>
                  <div><dt>Assigned</dt><dd>{shown(segmentation.assigned)}</dd></div>
                  <div><dt>Unassigned</dt><dd>{shown(segmentation.unassigned)}</dd></div>
                  <div><dt>Coverage</dt><dd>{shown(segmentation.coverage)}</dd></div>
                </dl>
                {segmentation.sizes.length ? (
                  <div className="oelp-segment-list" aria-label="Saved segment sizes">
                    {segmentation.sizes.map((item, index) => <div className="oelp-segment-row" key={`${index}-${item.segment}`}><span>{item.segment}</span><strong>{String(item.customers)}</strong></div>)}
                  </div>
                ) : <p className="oelp-no-segmentation">No segment sizes supplied.</p>}
              </section>
            )}
          </>
        )}
      </div>
    </section>
  );
}
