import { Link, useLocation } from 'react-router-dom';
import { FormEvent, useEffect, useMemo, useRef, useState } from 'react';
import {
  confirmPhase10Dependencies,
  createPhase10Export,
  getGetIngestionWorkflowQueryKey,
  downloadPhase10Export,
  getGetPhase10CustomerQueryKey,
  getGetPhase10ResultQueryKey,
  getGetPhase10SectionQueryKey,
  getListPhase10ModelsQueryKey,
  getListPhase10ResultsQueryKey,
  pagePhase10Directory,
  pagePhase10Forecasts,
  pagePhase10Section,
  submitPhase10Campaign,
  useCompareSavedPhase10Results,
  useGetIngestionWorkflow,
  useGetPhase10Result,
  useGetPhase10Customer,
  useGetPhase10Section,
  useListPhase10Models,
  useListPhase10Results,
} from '@workspace/api-client-react';
import type { Phase10CampaignConfig, Phase10CustomerProfileResponse, Phase10CustomerResultsRequest, Phase10DirectoryPageRequest, Phase10ExecutionSelection, Phase10ExportRequest, Phase10ReferenceScenario, Phase10ResultContinuation, Phase10SectionPage } from '@workspace/api-client-react';
import { ArrowDownRight, ArrowRight, Check, CircleAlert, Clock3, Download, LockKeyhole, Search, ShieldCheck } from 'lucide-react';
import { CampaignReferenceFields, CampaignConstraints, createReference, parseCampaignConstraints } from './customer-campaign';
import { customerSectionTitle, ProfileForecasts, ProfileRecords, hasCustomerSectionView } from './customer-profile';
import { CohortRetentionHeatmap, DriftFeatures, LifecycleTransitions, RetentionSelections } from './saved-result-views';
import BusinessSectionsPanel from './BusinessSectionsPanel';
import BusinessIntelligenceDashboard from './BusinessIntelligenceDashboard';
import { structuredApiError } from './phase10-workflow-requests';

const BUSINESS_SECTION_DEFINITIONS = [
  { id: 'executive-overview', label: 'Business performance summary', category: 'Business Overview', context: 'Saved operating summary and observation periods', module: 'statistics', limitation: 'No persisted statistics module is available in this result.' },
  { id: 'data-quality', label: 'Data quality', category: 'Business Overview', context: 'Reconciliation, verification, and field coverage', module: 'statistics', limitation: 'No persisted statistics module is available in this result.' },
  { id: 'segmentation', label: 'Customer segments', category: 'Customer Segmentation', context: 'Saved segment assignments and fitted profiles', module: 'segmentation', limitation: 'No persisted segmentation module is available in this result.' },
  { id: 'dataset-drift', label: 'Dataset changes', category: 'Customer Segmentation', context: 'Saved population and feature comparisons', module: 'drift', limitation: 'No persisted drift module is available in this result.' },
  { id: 'trajectory-clustering', label: 'Customer trajectory groups', category: 'Customer Segmentation', context: 'Saved group assignments and fit evidence', module: 'functional', limitation: 'No persisted functional module is available in this result.' },
  { id: 'stochastic-retention', label: 'Retention estimates', category: 'Customer Retention and Churn', context: 'Saved retention estimates and their stated scope', module: 'forecasts', limitation: 'No persisted forecasts module is available in this result.' },
  { id: 'purchase-clock', label: 'Purchase timing', category: 'Customer Retention and Churn', context: 'Saved timing evidence and purchase rhythm', module: 'forecasts', limitation: 'No persisted forecasts module is available in this result.' },
  { id: 'behavioral-change', label: 'Changes in customer behavior', category: 'Customer Retention and Churn', context: 'Saved changes in observed purchase behavior', module: 'behavior', limitation: 'No persisted behavior module is available in this result.' },
  { id: 'retention-planning', label: 'Retention planning scenarios', category: 'Customer Retention and Churn', context: 'Saved scenario allocations and constraints', module: 'retention', limitation: 'No persisted retention module is available in this result.' },
  { id: 'customer-lifecycle', label: 'Lifecycle movement', category: 'Customer Retention and Churn', context: 'Saved lifecycle states and transitions', module: 'lifecycle', limitation: 'No persisted lifecycle module is available in this result.' },
  { id: 'cohort-retention', label: 'Repeat purchasing by cohort', category: 'Customer Retention and Churn', context: 'Saved retention by cohort and observation age', module: 'cohorts', limitation: 'No persisted cohorts module is available in this result.' },
  { id: 'purchase-forecasting', label: 'Purchase likelihood', category: 'Customer Retention and Churn', context: 'Saved purchase probability scopes and horizons', module: 'forecasts', limitation: 'No persisted forecasts module is available in this result.' },
  { id: 'purchase-value', label: 'Customer purchase value', category: 'Revenue and Customer Value', context: 'Saved purchase-window and monetary estimates', module: 'forecasts', limitation: 'No persisted forecasts module is available in this result.' },
  { id: 'revenue-exposure', label: 'Revenue exposure summary', category: 'Revenue and Customer Value', context: 'Saved gross forecast and reference totals', module: 'exposure', limitation: 'No persisted exposure module is available in this result.' },
  { id: 'prediction-reliability', label: 'Forecast reliability', category: 'Revenue and Customer Value', context: 'Saved evaluation support and release states', module: 'reliability', limitation: 'No persisted reliability module is available in this result.' },
  { id: 'customer-directory', label: 'Customer profiles', category: 'Customer Profiles', context: 'Authorized profile lookup is server-paged below', module: 'segmentation', limitation: 'No persisted segmentation module is available in this result. Customer rows remain available only through the bounded, server-authorized lookup below.' },
  { id: 'explainable-predictions', label: 'Forecast explanations', category: 'Customer Profiles', context: 'Saved explanation records and limitations', module: 'explainability', limitation: 'No persisted explainability module is available in this result.' },
  { id: 'customer-trajectories', label: 'Purchase patterns over time', category: 'Customer Profiles', context: 'Saved customer-level trajectory evidence', module: 'trajectories', limitation: 'No persisted trajectories module is available in this result.' },
  { id: 'functional-data-analysis', label: 'Customer pattern analysis', category: 'Customer Profiles', context: 'Saved functional representation and reconstruction', module: 'functional', limitation: 'No persisted functional module is available in this result.' },
] as const;

const OUTPUTS: { value: Phase10CustomerResultsRequest['output']; label: string; description: string }[] = [
  { value: 'purchase_clock', label: 'Purchase clock', description: 'Time-to-purchase output' },
  { value: 'purchase_probability', label: 'Purchase probability', description: 'Probability output' },
  { value: 'stochastic_retention', label: 'Stochastic retention', description: 'Retention output' },
  { value: 'purchase_window', label: 'Purchase window', description: 'Purchase-window output' },
  { value: 'median_purchase_date', label: 'Median purchase date', description: 'Date output' },
  { value: 'conditional_spending', label: 'Conditional spending', description: 'Spending output' },
  { value: 'unconditional_revenue', label: 'Unconditional revenue', description: 'Revenue output' },
  { value: 'next_order', label: 'Next order', description: 'Next-order output' },
];

const INTERNAL_REFERENCE_KEY = /(^id$|(?:^|_)(?:id|ids)$|customer.?id|model.?id|workflow.?id|evidence.?id|dataset.?version|result.?id|export.?id|artifact|storage|object.?key|signed.?url|path|uri|url|sha.?256|digest|signature|locator|workspace.?key|lineage.?key)/i;

function asText(value: unknown) {
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') return String(value);
  return '';
}

function textList(value: unknown) {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is string => typeof item === 'string' && item.trim().length > 0);
}

function numericValue(value: unknown) {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function record(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value));
}

function safeValue(value: unknown): string {
  if (value === null) return 'Null in saved result';
  if (value === undefined) return 'Not reported';
  if (typeof value === 'string') {
    if (/^https?:\/\//i.test(value)) return 'Private link omitted';
    return value.length > 500 ? `${value.slice(0, 500)}…` : value;
  }
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return pretty(value);
}

function isResultContinuation(value: unknown): value is Phase10ResultContinuation {
  return record(value) && typeof value.result_id === 'string'
    && typeof value.filter_digest === 'string' && typeof value.signature === 'string'
    && typeof value.chunk === 'number' && typeof value.offset === 'number';
}

function structuredError(value: unknown) {
  const data = record(value) && 'data' in value ? value.data : value;
  const responseError = structuredApiError(data);
  if (responseError) return responseError;
  if (record(value) && typeof value.code === 'string' && typeof value.message === 'string') {
    return { code: value.code, message: value.message };
  }
  return null;
}

function DisplaySavedRows({ section, rows }: { section: string; rows: Array<Record<string, unknown>> }) {
  if (section === 'cohorts') return <CohortRetentionHeatmap cells={rows} />;
  if (section === 'drift') return <DriftFeatures features={rows} />;
  if (section === 'lifecycle') return <LifecycleTransitions transitions={rows} />;
  if (section === 'retention') return <RetentionSelections scenarios={rows} />;
  if (hasCustomerSectionView(section)) return <ProfileRecords section={section} rows={rows} />;
  return <div className="ci-table-wrap" role="region" aria-label={section + ' persisted rows'} tabIndex={0}>
    <table><thead><tr><th>Persisted field</th><th>Saved value</th></tr></thead>
      <tbody>{rows.map((row, index) => Object.entries(row).filter(([key]) => !INTERNAL_REFERENCE_KEY.test(key))
        .map(([key, value]) => <tr key={index + '-' + key}><td>{key.replaceAll('_', ' ')}</td><td>{safeValue(value)}</td></tr>))}</tbody>
    </table>
  </div>;
}

function SavedSectionRecords({ resultId, section }: { resultId: string; section: string }) {
  const [page, setPage] = useState<Phase10SectionPage | null>(null);
  const [rows, setRows] = useState<Record<string, unknown>[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const load = async (continuation?: string | null) => {
    if (busy) return;
    setBusy(true); setError('');
    try {
      const next = await pagePhase10Section(resultId, section, { limit: 200, ...(continuation ? { continuation } : {}) });
      setPage(next);
      setRows((current) => continuation ? [...current, ...next.rows.filter(record)] : next.rows.filter(record));
    } catch { setError('Saved records could not be paged for this module.'); }
    finally { setBusy(false); }
  };
  return <section className="ci-section-records">
    <div className="ci-section-records-head"><div><div className="ci-overline">SAVED RECORD PAGE</div><h3>Read authorized module rows</h3><p>Each request is bounded to 200 rows. Continuation is followed only when the backend returns a token.</p></div><button type="button" className="ci-next-page" disabled={busy} onClick={() => void load()}>{busy ? 'Requesting…' : 'Load saved rows'}<ArrowDownRight size={14} /></button></div>
    {error && <p role="alert" className="ci-lookup-feedback error">{error}</p>}
    {page && <><div className="ci-lookup-summary"><div><span>Rows returned</span><strong>{page.returned_count}</strong></div><div><span>Total population</span><strong>{page.total_population === null ? 'Not reported' : page.total_population}</strong></div><div><span>Matching population</span><strong>{page.matching_population === null ? 'Not reported' : page.matching_population}</strong></div></div>
      {rows.length ? <DisplaySavedRows section={section} rows={rows} /> : <div className="ci-inline-state">This response contained no rows. A continuation may still be present.</div>}
      {page.continuation && <button type="button" className="ci-next-page" disabled={busy} onClick={() => void load(page.continuation)}>{busy ? 'Loading…' : 'Load next saved page'}<ArrowRight size={14} /></button>}
    </>}
  </section>;
}

type CustomerForecastScope = {
  output: Phase10CustomerResultsRequest['output'];
  horizon_days: number;
  currency: string | null;
};
type ProfileSectionDelivery = Phase10CustomerProfileResponse['section_delivery'][string];

function appendUniqueRecords(existing: Record<string, unknown>[], incoming: Record<string, unknown>[], key: (row: Record<string, unknown>) => unknown) {
  const seen = new Set(existing.map(key));
  const next = [...existing];
  for (const row of incoming) {
    const id = key(row);
    if (seen.has(id)) continue;
    seen.add(id);
    next.push(row);
  }
  return next;
}

function ContinuationPanel({ resultId, forecastScopes }: { resultId: string; forecastScopes: CustomerForecastScope[] }) {
  const directoryRequestVersion = useRef(0);
  const profileRequestVersion = useRef(0);
  const forecastRequestVersion = useRef(0);
  const [customerId, setCustomerId] = useState('');
  const [segment, setSegment] = useState('');
  const [behavior, setBehavior] = useState('');
  const [forecastAvailable, setForecastAvailable] = useState('');
  const [directory, setDirectory] = useState<Phase10SectionPage | null>(null);
  const [directoryRows, setDirectoryRows] = useState<Record<string, unknown>[]>([]);
  const [directoryBusy, setDirectoryBusy] = useState(false);
  const [directoryError, setDirectoryError] = useState('');
  const [selectedCustomer, setSelectedCustomer] = useState('');
  const customerDetailQuery = useGetPhase10Customer(resultId, selectedCustomer, { query: { enabled: Boolean(resultId && selectedCustomer), queryKey: getGetPhase10CustomerQueryKey(resultId, selectedCustomer) } });
  const [profilePages, setProfilePages] = useState<Record<string, Record<string, unknown>[]>>({});
  const [profileDeliveryOverrides, setProfileDeliveryOverrides] = useState<Record<string, ProfileSectionDelivery>>({});
  const [profilePageBusy, setProfilePageBusy] = useState<Record<string, boolean>>({});
  const [profilePageErrors, setProfilePageErrors] = useState<Record<string, string>>({});
  const [forecastOutput, setForecastOutput] = useState<Phase10CustomerResultsRequest['output']>(forecastScopes[0]?.output ?? 'purchase_probability');
  const [horizon, setHorizon] = useState(String(forecastScopes[0]?.horizon_days ?? ''));
  const [forecastCurrency, setForecastCurrency] = useState(forecastScopes[0]?.currency ?? '');
  const [forecastRows, setForecastRows] = useState<Record<string, unknown>[]>([]);
  const [forecastPage, setForecastPage] = useState<Record<string, unknown> | null>(null);
  const [forecastRequest, setForecastRequest] = useState<Phase10CustomerResultsRequest | null>(null);
  const [forecastContinuation, setForecastContinuation] = useState<Phase10ResultContinuation | null>(null);
  const [forecastBusy, setForecastBusy] = useState(false);
  const [forecastError, setForecastError] = useState('');
  const forecastScopeKey = JSON.stringify(forecastScopes);
  const scopesForOutput = forecastScopes.filter((scope) => scope.output === forecastOutput);
  const scopeHorizons = Array.from(new Set(scopesForOutput.map((scope) => scope.horizon_days))).sort((a, b) => a - b);
  const scopesForHorizon = scopesForOutput.filter((scope) => scope.horizon_days === Number(horizon));
  const scopeCurrencies = Array.from(new Set(scopesForHorizon.map((scope) => scope.currency).filter((value): value is string => Boolean(value))));
  const selectedForecastScope = scopesForHorizon.find((scope) => (scope.currency ?? '') === forecastCurrency) ?? null;
  const profile = customerDetailQuery.data;
  const profileSections = record(profile?.sections) ? profile.sections : {};
  const profileSectionNames = Array.from(new Set([...Object.keys(profileSections), ...Object.keys(profile?.section_delivery ?? {})]));
  const profileRowsFor = (section: string) => {
    const initial = Array.isArray(profileSections[section]) ? profileSections[section].filter(record) : [];
    return appendUniqueRecords([], [...initial, ...(profilePages[section] ?? [])], (row) => JSON.stringify(row));
  };
  const deliveryFor = (section: string) => profileDeliveryOverrides[section] ?? profile?.section_delivery?.[section] ?? null;
  const filters = useMemo(() => ({
    limit: 200,
    ...(customerId.trim() ? { customer_id: customerId.trim() } : {}),
    ...(segment.trim() ? { segment: segment.trim() } : {}),
    ...(behavior.trim() ? { behavior: behavior.trim() } : {}),
    ...(forecastAvailable ? { forecast_available: forecastAvailable === 'yes' } : {}),
  }), [customerId, segment, behavior, forecastAvailable]);
  const clearForecastPaging = () => {
    forecastRequestVersion.current += 1;
    setForecastBusy(false);
    setForecastRows([]);
    setForecastPage(null);
    setForecastRequest(null);
    setForecastContinuation(null);
    setForecastError('');
  };
  useEffect(() => {
    const currentIsAvailable = forecastScopes.some((scope) =>
      scope.output === forecastOutput && scope.horizon_days === Number(horizon) && (scope.currency ?? '') === forecastCurrency);
    if (currentIsAvailable) return;
    const first = forecastScopes[0];
    if (first) {
      setForecastOutput(first.output);
      setHorizon(String(first.horizon_days));
      setForecastCurrency(first.currency ?? '');
    } else {
      setHorizon('');
      setForecastCurrency('');
    }
    clearForecastPaging();
  }, [forecastScopeKey]);
  const clearPages = () => {
    directoryRequestVersion.current += 1;
    profileRequestVersion.current += 1;
    setDirectoryBusy(false);
    setDirectory(null); setDirectoryRows([]);
    setSelectedCustomer('');
    setProfilePages({}); setProfileDeliveryOverrides({}); setProfilePageBusy({}); setProfilePageErrors({});
    clearForecastPaging();
    setDirectoryError('');
  };
  useEffect(() => { clearPages(); }, [resultId, filters]);

  const loadDirectory = async (continuation?: string | null) => {
    if (!resultId || directoryBusy) return;
    const version = ++directoryRequestVersion.current;
    setDirectoryBusy(true); setDirectoryError('');
    const request: Phase10DirectoryPageRequest = { ...filters, ...(continuation ? { continuation } : {}) };
    try {
      const page = await pagePhase10Directory(resultId, request);
      if (version !== directoryRequestVersion.current) return;
      setDirectory(page);
      setDirectoryRows((prior) => appendUniqueRecords(
        continuation ? prior : [], page.rows.filter(record), (row) => row.customer_id ?? JSON.stringify(row),
      ));
    } catch {
      if (version === directoryRequestVersion.current) setDirectoryError('The authorized directory request could not be completed.');
    } finally {
      if (version === directoryRequestVersion.current) setDirectoryBusy(false);
    }
  };
  const loadCustomer = (id: string) => {
    profileRequestVersion.current += 1;
    setProfilePages({}); setProfileDeliveryOverrides({}); setProfilePageBusy({}); setProfilePageErrors({});
    clearForecastPaging();
    setSelectedCustomer(id);
  };
  const loadMoreProfileSection = async (section: string) => {
    const delivery = deliveryFor(section);
    if (!selectedCustomer || !delivery?.continuation || profilePageBusy[section]) return;
    const version = profileRequestVersion.current;
    setProfilePageBusy((current) => ({ ...current, [section]: true }));
    setProfilePageErrors((current) => ({ ...current, [section]: '' }));
    try {
      const page = await pagePhase10Section(resultId, section, {
        limit: 200,
        customer_id: selectedCustomer,
        continuation: delivery.continuation,
      });
      if (version !== profileRequestVersion.current) return;
      setProfilePages((current) => ({
        ...current,
        [section]: appendUniqueRecords(current[section] ?? [], page.rows.filter(record), (row) => JSON.stringify(row)),
      }));
      setProfileDeliveryOverrides((current) => ({
        ...current,
        [section]: {
          returned_count: delivery.returned_count + page.returned_count,
          complete: page.continuation === null,
          continuation: page.continuation,
          total_matching: page.matching_population ?? delivery.total_matching ?? (page.continuation === null ? delivery.returned_count + page.returned_count : null),
          reason: page.continuation ? 'MORE_RECORDS_AVAILABLE' : null,
        },
      }));
    } catch {
      if (version === profileRequestVersion.current) {
        setProfilePageErrors((current) => ({ ...current, [section]: 'More authorized records could not be loaded. The original profile remains available.' }));
      }
    } finally {
      if (version === profileRequestVersion.current) setProfilePageBusy((current) => ({ ...current, [section]: false }));
    }
  };
  const forecastIds = useMemo(() => directoryRows.map((row) => row.customer_id).filter((id): id is string | number => typeof id === 'string' || typeof id === 'number').map(String), [directoryRows]);
  const loadForecasts = async (continuation?: Phase10ResultContinuation | null) => {
    if (!resultId || !forecastIds.length || !selectedForecastScope || forecastBusy) return;
    const version = ++forecastRequestVersion.current;
    setForecastBusy(true); setForecastError('');
    const baseRequest: Phase10CustomerResultsRequest = continuation && forecastRequest
      ? forecastRequest
      : {
          output: forecastOutput,
          horizon_days: selectedForecastScope.horizon_days,
          customer_ids: forecastIds.slice(0, 5000),
          limit: 200,
          ...(selectedForecastScope.currency ? { currency: selectedForecastScope.currency } : {}),
        };
    if (continuation && !forecastRequest) {
      setForecastError('The saved page request is no longer available. Start a new forecast request.');
      setForecastBusy(false);
      return;
    }
    const request: Phase10CustomerResultsRequest = {
      ...baseRequest,
      ...(continuation ? { continuation } : {}),
    };
    try {
      const response = await pagePhase10Forecasts(resultId, request);
      const pageRows: Record<string, unknown>[] = record(response) && Array.isArray(response.rows)
        ? response.rows.map((row) => ({ ...row }))
        : [];
      if (version !== forecastRequestVersion.current) return;
      setForecastRows((current) => appendUniqueRecords(
        continuation ? current : [], pageRows, (row) => row.customer_id ?? JSON.stringify(row),
      ));
      setForecastPage(record(response) ? response : null);
      setForecastRequest(baseRequest);
      setForecastContinuation(record(response) && isResultContinuation(response.continuation) ? response.continuation : null);
    } catch {
      if (version === forecastRequestVersion.current) setForecastError('The requested forecast page is unavailable for these authorized customer records.');
    } finally {
      if (version === forecastRequestVersion.current) setForecastBusy(false);
    }
  };

  return <section id="customer-directory-controls" className="ci-operations" aria-label="Authorized records and backend operations">
    <div className="ci-panel">
      <div className="ci-panel-head"><div><div className="ci-overline">SERVER-PAGED RECORDS</div><h2>Customer directory</h2></div><span className="ci-count">200 rows per request maximum</span></div>
      <form className="ci-directory-filters" onSubmit={(event) => { event.preventDefault(); clearPages(); void loadDirectory(); }}>
        <label>Customer ID<input value={customerId} onChange={(event) => setCustomerId(event.target.value)} /></label>
        <label>Segment<input value={segment} onChange={(event) => setSegment(event.target.value)} /></label>
        <label>Behavior<input value={behavior} onChange={(event) => setBehavior(event.target.value)} /></label>
        <label>Forecast availability<select value={forecastAvailable} onChange={(event) => setForecastAvailable(event.target.value)}><option value="">Any</option><option value="yes">Available</option><option value="no">Unavailable</option></select></label>
        <button className="ci-submit" type="submit" disabled={directoryBusy}>{directoryBusy ? 'Requesting…' : 'Apply filters'}<Search size={15} /></button>
      </form>
      {directoryError && <p className="ci-lookup-feedback error" role="alert">{directoryError}</p>}
      {directory && <><div className="ci-lookup-summary"><div><span>Rows returned</span><strong>{directory.returned_count}</strong></div><div><span>Matching population</span><strong>{directory.matching_population === null ? 'Not reported' : directory.matching_population}</strong></div><div><span>Total population</span><strong>{directory.total_population === null ? 'Not reported' : directory.total_population}</strong></div></div>
        {directoryRows.length ? <div className="ci-table-wrap" role="region" aria-label="Authorized customer directory" tabIndex={0}><table><thead><tr><th>Authorized customer</th><th>Persisted fields</th></tr></thead><tbody>{directoryRows.map((row, index) => {
          const id = row.customer_id;
          return <tr key={`${String(id)}-${index}`}><td>{id === undefined || id === null ? 'Not reported' : <button className="ci-inline-button" type="button" onClick={() => void loadCustomer(String(id))}>{String(id)}</button>}</td><td>{Object.entries(row).filter(([key]) => !INTERNAL_REFERENCE_KEY.test(key) && key !== 'customer_id').map(([key, value]) => `${key.replaceAll('_', ' ')}: ${safeValue(value)}`).join(' · ') || 'No other persisted fields returned'}</td></tr>;
        })}</tbody></table></div> : <div className="ci-inline-state">This page returned no rows. A continuation token, when present, remains available.</div>}
        {directory.continuation && <button className="ci-next-page" disabled={directoryBusy} onClick={() => void loadDirectory(directory.continuation)}>{directoryBusy ? 'Loading…' : 'Load next page'}<ArrowRight size={14} /></button>}
      </>}
      {selectedCustomer && <div className="ci-customer-detail">
        <h3>Authorized customer profile</h3><p>Customer key {selectedCustomer} · all profile and forecast values are persisted server responses.</p>
        {customerDetailQuery.isLoading ? <div className="ci-detail-skeleton" role="status" aria-label="Loading customer detail"><span /><span /></div> :
          customerDetailQuery.isError ? <p role="alert">Detail is unavailable or access was denied.</p> :
            !profile ? <p>No detail values were returned.</p> : <>
              {record(profile.directory) && <section className="ci-profile-section"><h4>Directory summary</h4><dl>{Object.entries(profile.directory).filter(([key]) => !INTERNAL_REFERENCE_KEY.test(key) && key !== 'customer_id').map(([key, value]) => <div key={key}><dt>{key.replaceAll('_', ' ')}</dt><dd>{safeValue(value)}</dd></div>)}</dl></section>}
              {profileSectionNames.map((section) => {
                const rows = profileRowsFor(section);
                const delivery = deliveryFor(section);
                return <section className="ci-profile-section" key={section}>
                  <h4>{customerSectionTitle(section)}</h4>
                  {delivery && <p className="ci-no-data">Delivered {delivery.returned_count} records · {delivery.complete ? 'complete' : delivery.reason === 'MORE_RECORDS_AVAILABLE' ? 'more records available' : delivery.reason === 'RESOURCE_LIMIT' ? 'resource limit reached' : 'partial or unavailable'}{delivery.total_matching !== null ? ` · ${delivery.total_matching} matching` : ''}</p>}
                  {rows.length ? hasCustomerSectionView(section) ? <ProfileRecords section={section} rows={rows} /> : <div className="ci-table-wrap"><table><thead><tr><th>Saved field</th><th>Saved value</th></tr></thead><tbody>{rows.map((row, rowIndex) => Object.entries(row).filter(([key]) => !INTERNAL_REFERENCE_KEY.test(key)).map(([key, value]) => <tr key={`${rowIndex}-${key}`}><td>{key.replaceAll('_', ' ')}</td><td>{safeValue(value)}</td></tr>))}</tbody></table></div> : <p className="ci-inline-state">{delivery?.reason === 'RESOURCE_LIMIT' ? 'The server could not deliver this section within its resource limit.' : 'No profile records were returned for this section.'}</p>}
                  {profilePageErrors[section] && <p role="alert" className="ci-lookup-feedback error">{profilePageErrors[section]}</p>}
                  {delivery?.continuation && <button type="button" className="ci-next-page" disabled={Boolean(profilePageBusy[section])} onClick={() => void loadMoreProfileSection(section)}>{profilePageBusy[section] ? 'Loading…' : `Load more ${section.replaceAll('_', ' ')} records`}<ArrowRight size={14} /></button>}
                </section>;
              })}
              <ProfileForecasts forecasts={profile.forecasts} scopes={forecastScopes} />
            </>}
      </div>}
    </div>
    <div className="ci-panel">
      <div className="ci-panel-head"><div><div className="ci-overline">AUTHORIZED CUSTOMER RESULTS</div><h2>Timing-only and financial forecast review</h2></div></div>
      <p className="ci-no-data">Choose only a saved output and horizon. Timing and retention outputs can be reviewed without monetary values or currency; financial outputs use their saved currency. These rows are persisted server responses, not a new intervention-effect estimate.</p>
      {forecastScopes.length ? <div className="ci-directory-filters">
        <label>Saved output<select aria-label="Forecast output" value={forecastOutput} onChange={(event) => {
          const value = event.target.value as Phase10CustomerResultsRequest['output'];
          const first = forecastScopes.find((scope) => scope.output === value);
          setForecastOutput(value); setHorizon(String(first?.horizon_days ?? '')); setForecastCurrency(first?.currency ?? ''); clearForecastPaging();
        }}>{Array.from(new Set(forecastScopes.map((scope) => scope.output))).map((value) => <option key={value} value={value}>{OUTPUTS.find((item) => item.value === value)?.label ?? value}</option>)}</select></label>
        <label>Saved horizon<select aria-label="Forecast horizon" value={horizon} onChange={(event) => {
          const value = event.target.value;
          const first = forecastScopes.find((scope) => scope.output === forecastOutput && scope.horizon_days === Number(value));
          setHorizon(value); setForecastCurrency(first?.currency ?? ''); clearForecastPaging();
        }}>{scopeHorizons.map((value) => <option key={value} value={value}>{value} days</option>)}</select></label>
        {scopeCurrencies.length > 0 && <label>Saved currency<select aria-label="Forecast currency" value={forecastCurrency} onChange={(event) => { setForecastCurrency(event.target.value); clearForecastPaging(); }}>{scopeCurrencies.map((value) => <option key={value} value={value}>{value}</option>)}</select></label>}
        <button className="ci-submit" disabled={forecastBusy || !forecastIds.length || !selectedForecastScope} onClick={() => void loadForecasts()}>{forecastBusy ? 'Requesting…' : `Request saved forecasts (${forecastIds.length})`}<ArrowDownRight size={15} /></button>
      </div> : <div className="ci-inline-state">No saved forecast scopes are available for this result. No new forecast is inferred from the customer directory.</div>}
      {forecastError && <p role="alert" className="ci-lookup-feedback error">{forecastError}</p>}
      {forecastPage && <div className="ci-persisted-response"><strong>Server-persisted page data</strong><p>{forecastRows.length} rows collected across pages · this page returned {numericValue(forecastPage.returned_count) ?? (Array.isArray(forecastPage.rows) ? forecastPage.rows.length : 0)} · matching population {numericValue(forecastPage.matching_population) ?? 'Not reported'}</p>
        {forecastRows.length ? <div className="ci-table-wrap" role="region" aria-label="Persisted customer forecast rows" tabIndex={0}><table><thead><tr><th>Customer</th><th>Saved forecast</th><th>Horizon</th><th>Currency</th><th>Estimand</th></tr></thead><tbody>{forecastRows.map((row, index) => <tr key={`${String(row.customer_id ?? 'row')}-${index}`}><td>{safeValue(row.customer_id)}</td><td>{safeValue(row.value)}</td><td>{safeValue(row.horizon_days)}</td><td>{safeValue(row.currency)}</td><td>{safeValue(row.estimand)}</td></tr>)}</tbody></table></div> : <p className="ci-inline-state">This page returned no customer rows. The signed continuation remains available if the server supplied one.</p>}
        {forecastContinuation && <button className="ci-next-page" disabled={forecastBusy} onClick={() => void loadForecasts(forecastContinuation)}>{forecastBusy ? 'Loading…' : 'Load next forecast page'}<ArrowRight size={14} /></button>}
      </div>}
    </div>
  </section>;
}

type GovernedModelSummary = { id: string; model_version?: string; workflow_id: string; evidence_id: string; created_at: string };

function RetentionExportPanel({
  resultId,
  datasetVersion,
  cutoff,
  model,
  workflowRevision,
  dependencyApproval,
  forecastScopes,
  horizons,
  currencies,
  availableSections,
  modelsCount,
  modelsLoading,
  modelsError,
  workflowLoading,
  workflowError,
  refreshResults,
}: {
  resultId: string;
  datasetVersion: string | null;
  cutoff: string;
  model: GovernedModelSummary | null;
  workflowRevision: number | null;
  dependencyApproval: 'prepared' | 'confirmable' | 'unavailable';
  forecastScopes: CustomerForecastScope[];
  horizons: number[];
  currencies: string[];
  availableSections: string[];
  modelsCount: number;
  modelsLoading: boolean;
  modelsError: boolean;
  workflowLoading: boolean;
  workflowError: boolean;
  refreshResults: () => unknown;
}) {
  const [campaignNotice, setCampaignNotice] = useState('');
  const [campaignError, setCampaignError] = useState('');
  const [campaignResponse, setCampaignResponse] = useState<unknown>(null);
  const job = record(campaignResponse) ? campaignResponse : null;
  const jobId = asText(job?.job_id);
  const initialWorkflow = record(job?.workflow) ? job.workflow : null;
  const campaignWorkflowId = model?.workflow_id ?? '';
  const savedWorkflow = useGetIngestionWorkflow(campaignWorkflowId, {
    query: {
      queryKey: [...getGetIngestionWorkflowQueryKey(campaignWorkflowId), 'campaign', jobId],
      enabled: Boolean(jobId && campaignWorkflowId && !initialWorkflow?.result_id),
      refetchInterval: (query) => {
        const current = query.state.data;
        if (!record(current)) return 2000;
        return current.job_id === jobId && ['queued', 'running'].includes(String(current.status)) ? 2000 : false;
      },
    },
  });
  const workflowState = record(savedWorkflow.data) && savedWorkflow.data.job_id === jobId ? savedWorkflow.data : initialWorkflow;
  const campaignStatus = asText(workflowState?.status ?? job?.job_status ?? job?.status);
  const savedCampaignResult = asText(workflowState?.result_id);
  useEffect(() => {
    if (savedCampaignResult) void refreshResults();
  }, [savedCampaignResult]);
  const [campaignBusy, setCampaignBusy] = useState(false);
  const [approvedConsent, setApprovedConsent] = useState('');
  const [days, setDays] = useState('');
  const [currency, setCurrency] = useState('');
  const [contactCost, setContactCost] = useState('');
  const [ranking, setRanking] = useState<Phase10CampaignConfig['ranking']>('nonpurchase_risk');
  const [referenceDraft, setReferenceDraft] = useState({
    id: '', method: 'approved_user_scenario' as Phase10ReferenceScenario['method'],
    evidence: '', interpretation: '', limitations: '', amounts: '',
  });
  const [constraints, setConstraints] = useState({ interventionCost: '', costs: '', eligible: '', segments: '', limits: '' });
  const [scenarioId, setScenarioId] = useState('');
  const [scenarioBudget, setScenarioBudget] = useState('');
  const [probabilityGain, setProbabilityGain] = useState('');
  const [maximumContacts, setMaximumContacts] = useState('100');
  const campaignDraftKey = JSON.stringify([ranking, days, currency, contactCost, scenarioId, scenarioBudget,
    probabilityGain, maximumContacts, constraints, referenceDraft, workflowRevision]);
  const [format, setFormat] = useState<Phase10ExportRequest['format']>('pdf');
  const [sections, setSections] = useState<string[]>([]);
  const [reportDetail, setReportDetail] = useState<NonNullable<Phase10ExportRequest['detail']>>('aggregate');
  const [reportCustomerIds, setReportCustomerIds] = useState('');
  const [reportHorizons, setReportHorizons] = useState<number[]>([]);
  const [reportCurrency, setReportCurrency] = useState('');
  const [exportError, setExportError] = useState('');
  const [exportNotice, setExportNotice] = useState('');
  const [exportBusy, setExportBusy] = useState(false);
  const readyModules = availableSections.join('|');
  const readyHorizons = horizons.join('|');
  const readyCurrencies = currencies.join('|');
  const campaignScopeKey = JSON.stringify(forecastScopes);
  const hasOutput = (output: CustomerForecastScope['output'], horizon: number) =>
    forecastScopes.some((scope) => scope.output === output && scope.horizon_days === horizon);
  const supportsStrategy = (strategy: Phase10CampaignConfig['ranking'], horizon: number) => {
    if (strategy === 'nonpurchase_risk') return hasOutput('purchase_probability', horizon);
    if (strategy === 'expected_gross' || strategy === 'exposure') return forecastScopes.some(
      (scope) => scope.output === 'unconditional_revenue' && scope.horizon_days === horizon && Boolean(scope.currency),
    );
    if (strategy === 'revenue_weighted_risk') return hasOutput('purchase_probability', horizon) && hasOutput('unconditional_revenue', horizon);
    if (strategy === 'hypothetical_value_per_cost') return hasOutput('purchase_probability', horizon) && hasOutput('conditional_spending', horizon);
    return false;
  };
  const strategyOptions: Phase10CampaignConfig['ranking'][] = [
    'nonpurchase_risk', 'expected_gross', 'exposure', 'revenue_weighted_risk', 'hypothetical_value_per_cost',
  ];
  const campaignRankings = strategyOptions.filter((strategy) =>
    forecastScopes.some((scope) => supportsStrategy(strategy, scope.horizon_days)));
  const campaignHorizons = Array.from(new Set(forecastScopes.map((scope) => scope.horizon_days)
    .filter((value) => supportsStrategy(ranking, value)))).sort((a, b) => a - b);
  const requiredMoneyOutput = ranking === 'expected_gross' || ranking === 'exposure' || ranking === 'revenue_weighted_risk'
    ? 'unconditional_revenue'
    : ranking === 'hypothetical_value_per_cost' ? 'conditional_spending' : null;
  const currenciesForDays = requiredMoneyOutput
    ? Array.from(new Set(forecastScopes.filter((scope) => scope.output === requiredMoneyOutput && scope.horizon_days === Number(days))
      .map((scope) => scope.currency).filter((value): value is string => Boolean(value)))).sort()
    : [];
  const hasCampaignPrerequisites = Boolean(model && workflowRevision !== null && datasetVersion && campaignRankings.length);

  useEffect(() => {
    const nextRanking = campaignRankings.includes(ranking) ? ranking : campaignRankings[0] ?? 'nonpurchase_risk';
    if (nextRanking !== ranking) {
      setRanking(nextRanking);
      setDays('');
      return;
    }
    const options = forecastScopes.map((scope) => scope.horizon_days)
      .filter((value, index, all) => all.indexOf(value) === index)
      .filter((value) => supportsStrategy(nextRanking, value))
      .sort((a, b) => a - b);
    const nextDays = options.includes(Number(days)) ? Number(days) : options[0];
    if (nextDays !== undefined && String(nextDays) !== days) setDays(String(nextDays));
    if (nextRanking !== 'nonpurchase_risk') {
      const moneyOutput = nextRanking === 'expected_gross' || nextRanking === 'exposure' || nextRanking === 'revenue_weighted_risk'
        ? 'unconditional_revenue'
        : nextRanking === 'hypothetical_value_per_cost' ? 'conditional_spending' : null;
      const nextCurrencies = moneyOutput
        ? forecastScopes.filter((scope) => scope.output === moneyOutput && scope.horizon_days === nextDays)
          .map((scope) => scope.currency).filter((value): value is string => Boolean(value))
        : [];
      if (!nextCurrencies.includes(currency)) setCurrency(nextCurrencies[0] ?? '');
    }
  }, [campaignScopeKey, ranking, days, currency]);
  useEffect(() => {
    const options = readyModules ? readyModules.split('|') : [];
    setSections((current) => {
      const retained = current.filter((item) => options.includes(item));
      return retained.length ? retained : options.slice(0, 2);
    });
  }, [readyModules]);
  useEffect(() => {
    const options = readyHorizons ? readyHorizons.split('|').map(Number).filter(Number.isInteger) : [];
    setReportHorizons((current) => {
      const retained = current.filter((item) => options.includes(item));
      return retained.length ? retained : options.slice(0, 1);
    });
  }, [readyHorizons]);
  useEffect(() => {
    const options = readyCurrencies ? readyCurrencies.split('|') : [];
    if (reportCurrency && !options.includes(reportCurrency)) setReportCurrency('');
  }, [readyCurrencies, reportCurrency]);

  const createCampaign = async (event: FormEvent) => {
    event.preventDefault();
    setCampaignError(''); setCampaignNotice(''); setCampaignBusy(true); setCampaignResponse(null);
    try {
      const decimal = /^-?(0|[1-9][0-9]*)(\.[0-9]+)?$/;
      const parsedDays = Number(days);
      const parsedContacts = Number(maximumContacts);
      const parsedGain = probabilityGain === '' ? undefined : Number(probabilityGain);
      if (!hasCampaignPrerequisites || !model || workflowRevision === null || !datasetVersion) {
        throw new Error('This saved result has no compatible governed model and evidence-supported campaign scope.');
      }
      if (!supportsStrategy(ranking, parsedDays)) {
        throw new Error('The selected strategy requires timing or monetary evidence that is not available at this horizon.');
      }
      if (ranking === 'nonpurchase_risk' && !/^[A-Z]{3}$/.test(currency)) {
        throw new Error('Enter a three-letter campaign budget currency for the timing-only nonpurchase-risk strategy.');
      }
      if (ranking !== 'nonpurchase_risk' && !currenciesForDays.includes(currency)) {
        throw new Error('Choose the saved currency for the selected financial forecast strategy and horizon.');
      }
      if (!decimal.test(contactCost) || Number(contactCost) < 0 || !decimal.test(scenarioBudget) || Number(scenarioBudget) < 0) {
        throw new Error('Costs and scenario budget must be nonnegative decimal amounts.');
      }
      if (!scenarioId.trim() || scenarioId.trim() !== scenarioId || !Number.isInteger(parsedContacts) || parsedContacts < 1 || parsedContacts > 100000) {
        throw new Error('Provide a scenario ID and a maximum contact count from 1 to 100,000.');
      }
      if (ranking === 'hypothetical_value_per_cost' && parsedGain === undefined) {
        throw new Error('Enter an assumed absolute probability gain for hypothetical value per cost.');
      }
      if (parsedGain !== undefined && (!Number.isFinite(parsedGain) || parsedGain < 0 || parsedGain > 1)) {
        throw new Error('Optional absolute probability gain must be between 0 and 1.');
      }
      const campaignConstraints = parseCampaignConstraints(contactCost, constraints);
      const reference = ranking === 'exposure'
        ? createReference(referenceDraft, datasetVersion, cutoff, parsedDays, currency)
        : undefined;
      const campaign: Phase10CampaignConfig = {
        currency,
        days: parsedDays,
        ...campaignConstraints,
        maximum_contacts: parsedContacts,
        ranking,
        scenarios: [{
          scenario_id: scenarioId,
          budget: scenarioBudget,
          ...(parsedGain === undefined ? {} : { absolute_probability_gain: parsedGain }),
        }],
      };
      const execution: Phase10ExecutionSelection = {
        operation: 'predict',
        workflow_revision: workflowRevision,
        approved_dataset_version: datasetVersion,
        model_id: model.id,
        evidence_id: model.evidence_id,
      };
      if (dependencyApproval === 'unavailable') {
        throw new Error('Retention optimization was neither approved in preparation nor eligible for confirmation.');
      }
      if (dependencyApproval === 'confirmable') {
        if (approvedConsent !== campaignDraftKey) throw new Error('Confirm the exact scenario and its retention dependency.');
        const consent = await confirmPhase10Dependencies(model.workflow_id, {
          modules: ['retention_optimization'],
          run: {
            production_request: { analysis: {
              sections: ['retention'], cutoff, horizons: [parsedDays], campaign, ...(reference ? { reference } : {}),
            } },
            execution,
          },
        });
        execution.acknowledgment_reference = consent.acknowledgment_reference;
      }
      const response = await submitPhase10Campaign(resultId, {
        campaign: { ...campaign }, execution, ...(reference ? { reference: { ...reference } } : {}),
      });
      setCampaignResponse(response); setCampaignNotice('Campaign scenario submitted. The backend response is authoritative.');
    } catch (error) {
      const structured = structuredError(error);
      setCampaignError(structured ? `${structured.message} (${structured.code})` : error instanceof Error ? error.message : 'Campaign request failed.');
    }
    finally { setCampaignBusy(false); }
  };
  const createExport = async () => {
    setExportError(''); setExportNotice('');
    if (!sections.length || sections.length > 14 || sections.some((section) => !availableSections.includes(section))) { setExportError('Select only sections saved in this result.'); return; }
    const customerIds = Array.from(new Set(reportCustomerIds.split(/[\s,;]+/).map((id) => id.trim()).filter(Boolean)));
    if (reportDetail === 'customer' && (!customerIds.length || customerIds.length > 200)) {
      setExportError('Customer-level exports require 1–200 customer IDs. The server still decides whether each ID is authorized.');
      return;
    }
    if (reportDetail === 'customer' && format === 'pdf' && customerIds.length > 20) {
      setExportError('Customer PDF reports are limited to 20 requested IDs. Reduce the customer list or choose CSV/XLSX.');
      return;
    }
    if (reportHorizons.some((value) => !horizons.includes(value))) {
      setExportError('Choose only saved horizons from this result.');
      return;
    }
    setExportBusy(true);
    try {
      const receipt = await createPhase10Export(resultId, {
        format,
        sections,
        detail: reportDetail,
        ...(reportDetail === 'customer' ? { customer_ids: customerIds } : {}),
        ...(reportHorizons.length ? { horizons: reportHorizons } : {}),
        ...(reportCurrency ? { currency: reportCurrency } : {}),
      });
      const blob = await downloadPhase10Export(resultId, receipt.export_id, { responseType: 'blob' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url; link.download = `oelp-phase10-export.${format}`;
      document.body.appendChild(link); link.click(); link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setExportNotice(`Server-generated ${format.toUpperCase()} downloaded (${receipt.bytes} bytes).`);
    } catch (error) {
      const structured = structuredError(error);
      if (structured && ['REPORT_RESOURCE_LIMIT', 'PDF_REPORT_RESOURCE_LIMIT'].includes(structured.code)) {
        setExportError(`${structured.message} (${structured.code}) Reduce selected sections, customers, or horizons and retry.`);
      } else if (structured) {
        setExportError(`${structured.message} (${structured.code})`);
      } else {
        setExportError('Export generation or download failed. Private storage locators are not exposed.');
      }
    }
    finally { setExportBusy(false); }
  };
  return <section className="ci-panel ci-ops-panel">
    <div className="ci-panel-head"><div><div className="ci-overline">SERVER-OWNED ACTIONS</div><h2>Retention scenarios and reports</h2></div></div>
    <div className="ci-ops-grid">
      <form onSubmit={createCampaign}>
        <h3>Submit a retention campaign scenario</h3>
        <p>Nonpurchase-risk planning uses saved purchase-probability evidence and accepts an independently supplied campaign currency and contact costs. Financial rankings remain limited to their saved monetary estimands, matching horizons, and currencies.</p>
        <p className="ci-no-data">Saved governed model records returned for this workspace: {modelsCount}. Model identifiers are kept out of the visible report.</p>
        {modelsLoading || workflowLoading ? <p role="status">Checking model and workflow authorization…</p> :
          modelsError || workflowError ? <p role="alert">The workspace model or workflow could not be checked. Campaign evaluation is unavailable.</p> :
            !hasCampaignPrerequisites ? <p role="status">Campaign planning requires a compatible saved model and a strategy-specific released timing or monetary scope. Timing-only nonpurchase-risk planning does not require a monetary forecast.</p> :
              <>
                <div className="ci-directory-filters">
                  <label>Strategy<select aria-label="Campaign ranking" value={ranking} onChange={(event) => {
                    setRanking(event.target.value as Phase10CampaignConfig['ranking']);
                    setDays('');
                  }}>{campaignRankings.map((value) => <option key={value} value={value}>{value.replaceAll('_', ' ')}</option>)}</select></label>
                  <label>Saved horizon<select aria-label="Campaign horizon" value={days} onChange={(event) => {
                    const value = event.target.value;
                    const nextCurrencies = forecastScopes.filter((scope) => scope.output === requiredMoneyOutput && scope.horizon_days === Number(value))
                      .map((scope) => scope.currency).filter((item): item is string => Boolean(item));
                    setDays(value);
                    if (ranking !== 'nonpurchase_risk' && !nextCurrencies.includes(currency)) setCurrency(nextCurrencies[0] ?? '');
                  }}>{campaignHorizons.map((value) => <option key={value} value={value}>{value} days</option>)}</select></label>
                  {ranking === 'nonpurchase_risk'
                    ? <label>Campaign budget currency<input aria-label="Campaign budget currency" value={currency} onChange={(event) => setCurrency(event.target.value.toUpperCase())} maxLength={3} placeholder="e.g. INR" /></label>
                    : <label>Saved forecast currency<select aria-label="Campaign currency" value={currency} onChange={(event) => setCurrency(event.target.value)}>{currenciesForDays.map((value) => <option key={value} value={value}>{value}</option>)}</select></label>}
                  <label>Maximum contacts<input aria-label="Maximum contacts" type="number" min="1" max="100000" step="1" value={maximumContacts} onChange={(event) => setMaximumContacts(event.target.value)} /></label>
                  <label>Default contact cost<input aria-label="Default contact and intervention cost" inputMode="decimal" value={contactCost} onChange={(event) => setContactCost(event.target.value)} placeholder="Enter a nonnegative amount" /></label>
                  <label>Scenario ID<input aria-label="Scenario ID" value={scenarioId} onChange={(event) => setScenarioId(event.target.value)} placeholder="Enter a unique scenario ID" /></label>
                  <label>Scenario budget<input aria-label="Scenario budget" inputMode="decimal" value={scenarioBudget} onChange={(event) => setScenarioBudget(event.target.value)} placeholder="Enter a nonnegative amount" /></label>
                  <label>Assumed absolute probability gain<input aria-label="Absolute probability gain" type="number" min="0" max="1" step="any" required={ranking === 'hypothetical_value_per_cost'} value={probabilityGain} onChange={(event) => setProbabilityGain(event.target.value)} placeholder="0 to 1" /></label>
                </div>
                <CampaignConstraints value={constraints} onChange={setConstraints} />
                {ranking === 'exposure' && <CampaignReferenceFields value={referenceDraft} onChange={setReferenceDraft} />}
                {ranking === 'hypothetical_value_per_cost' && <p>Estimated benefit holds conditional spending fixed under the stated gain assumption. This is a hypothetical allocation.</p>}
                {dependencyApproval === 'confirmable' && <label>
                  <input type="checkbox" checked={approvedConsent === campaignDraftKey}
                    onChange={(event) => setApprovedConsent(event.target.checked ? campaignDraftKey : '')} />
                  Approve the retention-optimization dependency for these exact scenario inputs.
                </label>}
                {dependencyApproval === 'unavailable' && <p role="status">Retention optimization is unavailable under the original data assessment. Review the workflow readiness for details.</p>}
                <button className="ci-submit" disabled={campaignBusy || !scenarioId.trim() || !contactCost || !scenarioBudget
                  || dependencyApproval === 'unavailable' || (dependencyApproval === 'confirmable' && approvedConsent !== campaignDraftKey)}>{campaignBusy ? 'Submitting…' : 'Submit scenario'}<ArrowRight size={15} /></button>
              </>}
        {campaignError && <p className="ci-lookup-feedback error" role="alert">{campaignError}</p>}
        {campaignNotice && <p className="ci-lookup-feedback success" role="status">{campaignNotice}</p>}
        {campaignResponse !== null && <p className="ci-inline-state" role="status">
          Job status {campaignStatus || 'not reported'}.
          {savedCampaignResult
            ? <> <Link to={'/customer-dashboard?result=' + encodeURIComponent(savedCampaignResult) + '&section=retention-planning'}>Open saved allocation</Link></>
            : ['queued', 'running'].includes(campaignStatus) ? ' Allocation appears after the worker finishes.' : ''}
        </p>}
      </form>
      <div>
        <h3>Build an approved result export</h3>
        <p>CSV, XLSX, and PDF files are generated and downloaded by the server from this saved result. Only authorized sections, scopes, and customer IDs are accepted.</p>
        <label>Format<select value={format} onChange={(event) => setFormat(event.target.value as Phase10ExportRequest['format'])}><option value="pdf">PDF</option><option value="xlsx">XLSX</option><option value="csv">CSV</option></select></label>
        <label>Report detail<select value={reportDetail} onChange={(event) => setReportDetail(event.target.value as NonNullable<Phase10ExportRequest['detail']>)}><option value="aggregate">Aggregate</option><option value="customer">Customer-level</option></select></label>
        {reportDetail === 'customer' && <label>Customer IDs<textarea value={reportCustomerIds} onChange={(event) => setReportCustomerIds(event.target.value)} rows={3} placeholder="Enter 1–200 IDs, separated by commas or new lines" /><small>The server enforces customer access. PDF customer exports accept at most 20 IDs.</small></label>}
        <fieldset className="ci-export-sections"><legend>Saved horizons (optional)</legend>
          {horizons.length ? horizons.map((value) => <label key={value}><input type="checkbox" checked={reportHorizons.includes(value)} onChange={(event) => setReportHorizons((current) => event.target.checked ? [...new Set([...current, value])] : current.filter((item) => item !== value))} />{value} days</label>) : <p>No forecast horizons are available for this result.</p>}
        </fieldset>
        {currencies.length > 0 && <label>Saved currency scope<select value={reportCurrency} onChange={(event) => setReportCurrency(event.target.value)}><option value="">All applicable currencies</option>{currencies.map((value) => <option key={value} value={value}>{value}</option>)}</select></label>}
        <fieldset className="ci-export-sections"><legend>Included saved sections</legend>
          {availableSections.length ? availableSections.map((section) => <label key={section}><input type="checkbox" checked={sections.includes(section)} onChange={(event) => setSections((current) => event.target.checked ? (current.length < 14 ? [...current, section] : current) : current.filter((item) => item !== section))} />{section.replaceAll('_', ' ')}</label>) : <p>No exportable sections are listed in this result.</p>}
        </fieldset>
        <button className="ci-submit" onClick={() => void createExport()} disabled={exportBusy || !resultId || !sections.length || !availableSections.length}>{exportBusy ? 'Preparing download…' : 'Create and download'}<Download size={15} /></button>
        {exportError && <p role="alert" className="ci-lookup-feedback error">{exportError}</p>}
        {exportNotice && <p role="status" className="ci-lookup-feedback success">{exportNotice}</p>}
      </div>
    </div>
  </section>;
}

function ResultComparisonPanel({ resultId, results }: { resultId: string; results: ResultCardData[] }) {
  const [sourceResultId, setSourceResultId] = useState('');
  const candidates = results.filter((result) => result.id !== resultId);
  useEffect(() => { setSourceResultId(''); }, [resultId]);
  const comparisonQuery = useCompareSavedPhase10Results(resultId, { source_result_id: sourceResultId }, {
    query: { enabled: Boolean(resultId && sourceResultId && sourceResultId !== resultId) },
  });
  const comparison = record(comparisonQuery.data) ? comparisonQuery.data : null;
  const changes = comparison && record(comparison.statistics_change)
    ? Object.entries(comparison.statistics_change).filter((entry): entry is [string, number] => typeof entry[1] === 'number' && Number.isFinite(entry[1]))
    : [];
  const forecastScopes = comparison && Array.isArray(comparison.comparable_forecast_scopes)
    ? comparison.comparable_forecast_scopes.filter(record)
    : [];
  const reasons = comparison ? textList(comparison.reasons) : [];
  const source: Record<string, unknown> = comparison && record(comparison.source) ? comparison.source : {};
  const destination: Record<string, unknown> = comparison && record(comparison.destination) ? comparison.destination : {};
  const version = (value: unknown) => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value) ? value : null;
  const versionState = (left: unknown, right: unknown) => {
    const baseline = version(left), selected = version(right);
    return baseline && selected ? (baseline === selected ? 'Same version' : 'Different versions') : 'Version unavailable';
  };
  const evaluationMode = (snapshot: Record<string, unknown>) => {
    const evaluation = record(snapshot.evaluation) ? snapshot.evaluation : {};
    const provenance = record(evaluation.provenance) ? evaluation.provenance : {};
    return typeof provenance.mode === 'string' ? provenance.mode.replaceAll('_', ' ') : 'Unavailable';
  };
  const reasonLabels: Record<string, string> = {
    STATISTICS_OBSERVATION_OR_DENOMINATOR_INCOMPATIBLE: 'The observation windows or population denominators differ.',
    NO_COMPARABLE_FORECAST_SCOPE: 'No saved forecast shares the required model, dataset, cutoff, horizon, currency and population.',
    PERFORMANCE_COMPARISON_REQUIRES_GOVERNED_EVIDENCE: 'Predictive performance requires signed evaluation evidence from a distinct mature monitoring interval.',
  };
  const metricLabels: Record<string, string> = {
    customers: 'Customers',
    repeat_customers: 'Repeat customers',
    verified_purchases: 'Verified purchases',
  };
  return <section className="ci-panel" aria-label="Saved result comparison">
    <style>{".ci-version-digest { overflow-wrap:anywhere; min-width:0; }"}</style>
    <div className="ci-panel-head"><div><div className="ci-overline">IMMUTABLE RESULT COMPARISON</div><h2>Compare saved runs</h2></div></div>
    <p className="ci-no-data">This read-only comparison uses compatible saved evidence only. It does not rerun a model or infer a causal effect; the server enforces workspace-owner access.</p>
    <label className="ci-field" htmlFor="ci-comparison-source">Compare against a saved result
      <select id="ci-comparison-source" aria-label="Compare against a saved result" value={sourceResultId} onChange={(event) => setSourceResultId(event.target.value)} disabled={!candidates.length}>
        <option value="">Choose a baseline run</option>
        {candidates.map((result) => <option value={result.id} key={result.id}>{result.cutoff} · {result.status}</option>)}
      </select>
    </label>
    {!candidates.length ? <p className="ci-inline-state">At least two saved results in this workspace are required.</p> :
      sourceResultId && comparisonQuery.isLoading ? <p role="status">Comparing authorized saved evidence…</p> :
        sourceResultId && comparisonQuery.isError ? <p role="alert" className="ci-lookup-feedback error">The server could not compare these saved results. Access or evidence compatibility may be limited.</p> :
          comparison ? <>
            <div className="ci-lookup-summary">
              <div><span>Baseline cutoff</span><strong>{record(comparison.source) ? asText(comparison.source.cutoff) || 'Not reported' : 'Not reported'}</strong></div>
              <div><span>Selected cutoff</span><strong>{record(comparison.destination) ? asText(comparison.destination.cutoff) || 'Not reported' : 'Not reported'}</strong></div>
              <div><span>Compatible forecast scopes</span><strong>{forecastScopes.length}</strong></div>
            </div>
            <div className="ci-comparison-results">
              <h3>Version comparability</h3>
              <dl>
                <div><dt>Dataset versions</dt><dd>{versionState(source.dataset_version, destination.dataset_version)}</dd></div>
                <div><dt>Model versions</dt><dd>{versionState(source.model_id, destination.model_id)}</dd></div>
                <div><dt>Baseline evaluation evidence</dt><dd>{evaluationMode(source)}</dd></div>
                <div><dt>Selected evaluation evidence</dt><dd>{evaluationMode(destination)}</dd></div>
              </dl>
              <details>
                <summary>View saved dataset and model versions</summary>
                <dl>
                  <div><dt>Baseline dataset</dt><dd className="ci-version-digest">{version(source.dataset_version) ?? 'Unavailable'}</dd></div>
                  <div><dt>Selected dataset</dt><dd className="ci-version-digest">{version(destination.dataset_version) ?? 'Unavailable'}</dd></div>
                  <div><dt>Baseline model</dt><dd className="ci-version-digest">{version(source.model_id) ?? 'Unavailable'}</dd></div>
                  <div><dt>Selected model</dt><dd className="ci-version-digest">{version(destination.model_id) ?? 'Unavailable'}</dd></div>
                </dl>
              </details>
              <h3>Compatible statistics changes</h3>
              {changes.length ? <dl>{changes.map(([key, value]) => <div key={key}><dt>{metricLabels[key] ?? key.replaceAll('_', ' ')}</dt><dd>{value > 0 ? `+${value}` : String(value)}</dd></div>)}</dl> : <p>No statistics delta was returned for a compatible observation window and denominator.</p>}
              <h3>Comparable forecast scopes</h3>
              {forecastScopes.length ? <ul>{forecastScopes.map((scope, index) => <li key={index}>{(asText(scope.output) || 'Output not reported').replaceAll('_', ' ')} · {typeof scope.horizon_days === 'number' ? `${scope.horizon_days} days` : 'Horizon not reported'} · {asText(scope.currency) || 'Currency not reported'}</li>)}</ul> : <p>No forecast scopes were reported as comparable.</p>}
              {reasons.length > 0 && <><h3>Why some comparisons were omitted</h3><ul>{reasons.map((reason) => <li key={reason}>{reasonLabels[reason] ?? reason.replaceAll('_', ' ')}</li>)}</ul></>}
            </div>
          </> : sourceResultId ? <p className="ci-inline-state">No comparison response is available.</p> : null}
  </section>;
}

function pretty(value: unknown) {
  if (value === null || value === undefined) return 'Not provided';
  if (typeof value === 'string') return value;
  const redact = (input: unknown): unknown => {
    if (Array.isArray(input)) return input.map(redact);
    if (input && typeof input === 'object') {
      return Object.fromEntries(Object.entries(input as Record<string, unknown>)
        .filter(([key]) => !INTERNAL_REFERENCE_KEY.test(key))
        .map(([key, child]) => [key, redact(child)]));
    }
    return input;
  };
  try { return JSON.stringify(redact(value), null, 2); } catch { return String(value); }
}

function ResultStatus({ status }: { status: string }) {
  return <span className={`ci-status ci-status-${status.toLowerCase()}`}><span />{status}</span>;
}

type ResultCardData = { id: string; dataset_version: string; cutoff: string; contract_version?: string; model_id?: string | null; status: string; section_artifact_counts?: Record<string, unknown> };
function ResultCard({ result, selected, onSelect }: { result: ResultCardData; selected: boolean; onSelect: () => void }) {
  return <button type="button" className={`ci-result-card${selected ? ' selected' : ''}`} onClick={onSelect} aria-pressed={selected}>
    <span className="ci-result-card-top"><ResultStatus status={result.status} /><span className="ci-result-date">{result.cutoff}</span></span>
    <strong>Saved dataset snapshot</strong>
    <span className="ci-result-meta">Contract {result.contract_version ?? 'Not reported'}</span>
    <span className="ci-result-card-bottom"><span>{result.model_id ? 'Model linked' : 'No model linked'}</span><span>{result.section_artifact_counts ? `${Object.keys(result.section_artifact_counts).length} artifact-count entries` : 'Artifact counts not reported'}</span></span>
  </button>;
}

export default function CustomerDashboard() {
  const resultsQuery = useListPhase10Results({ query: { enabled: true, queryKey: getListPhase10ResultsQueryKey() } });
  const rawResults = record(resultsQuery.data) && Array.isArray(resultsQuery.data.results) ? resultsQuery.data.results : [];
  const results = rawResults.filter((item): item is ResultCardData => record(item)
    && typeof item.id === 'string' && typeof item.dataset_version === 'string'
    && typeof item.cutoff === 'string' && typeof item.status === 'string')
    .map((item) => ({
      id: item.id, dataset_version: item.dataset_version, cutoff: item.cutoff,
      status: item.status, model_id: typeof item.model_id === 'string' ? item.model_id : null,
      ...(typeof item.contract_version === 'string' ? { contract_version: item.contract_version } : {}),
      ...(record(item.section_artifact_counts) ? { section_artifact_counts: item.section_artifact_counts } : {}),
    }));
  const { search } = useLocation();
  const requestedResult = new URLSearchParams(search).get('result') ?? '';
  const [selection, setSelection] = useState({ search, id: '' });
  const selectedId = selection.search === search && selection.id ? selection.id : requestedResult;
  const activeId = results.some((result) => result.id === selectedId) ? selectedId : results[0]?.id ?? '';
  const summaryQuery = useGetPhase10Result(activeId, { query: { enabled: Boolean(activeId), queryKey: getGetPhase10ResultQueryKey(activeId) } });
  const summary = summaryQuery.data;
  const modelsQuery = useListPhase10Models({ query: { enabled: true, queryKey: getListPhase10ModelsQueryKey() } });
  const rawModels = record(modelsQuery.data) && Array.isArray(modelsQuery.data.models) ? modelsQuery.data.models : [];
  const governedModels = rawModels.filter((item): item is GovernedModelSummary => record(item)
    && typeof item.id === 'string' && typeof item.workflow_id === 'string'
    && typeof item.evidence_id === 'string' && typeof item.created_at === 'string');
  const matchingModel = summary?.model_id
    ? governedModels.find((model) => (model.model_version ?? model.id) === summary.model_id) ?? null
    : null;
  const modelWorkflowId = matchingModel?.workflow_id ?? '';
  const modelWorkflowQuery = useGetIngestionWorkflow(modelWorkflowId, {
    query: { enabled: Boolean(modelWorkflowId), queryKey: getGetIngestionWorkflowQueryKey(modelWorkflowId) },
  });
  const workflow = record(modelWorkflowQuery.data) ? modelWorkflowQuery.data : null;
  const workflowRevision = numericValue(workflow?.revision);
  const preparedManifest = record(workflow?.prepared_manifest) ? workflow.prepared_manifest : null;
  const assessment = record(workflow?.assessment) ? workflow.assessment : null;
  const sufficiency = record(assessment?.sufficiency) ? assessment.sufficiency : null;
  const decisions = Array.isArray(sufficiency?.decisions) ? sufficiency.decisions : [];
  const retentionDependency = decisions.find((decision) => record(decision) && decision.module === 'retention_optimization');
  const dependencyApproval = !preparedManifest || textList(preparedManifest.modules).includes('retention_optimization')
    ? 'prepared'
    : record(retentionDependency) && retentionDependency.state === 'UNAVAILABLE' && retentionDependency.reason_code === 'dependency_unavailable'
      ? 'confirmable'
      : 'unavailable';
  const availableModules = Array.from(new Set((summary?.sections ?? [])
    .filter((section) => ['AVAILABLE', 'PARTIALLY_AVAILABLE', 'LIMITED'].includes(section.state))
    .map((section) => section.module)));
  const availableForecastScopes = (summary?.availability ?? []).filter((scope) =>
    scope.section === 'forecasts' && ['AVAILABLE', 'PARTIALLY_AVAILABLE', 'LIMITED'].includes(scope.state));
  const customerForecastScopes: CustomerForecastScope[] = availableForecastScopes.flatMap((scope) => {
    if (!OUTPUTS.some((item) => item.value === scope.output)
      || typeof scope.horizon_days !== 'number' || !Number.isInteger(scope.horizon_days) || scope.horizon_days < 1) return [];
    return [{
      output: scope.output as Phase10CustomerResultsRequest['output'],
      horizon_days: scope.horizon_days,
      currency: typeof scope.currency === 'string' ? scope.currency : null,
    }];
  });
  const reportHorizons = Array.from(new Set(availableForecastScopes
    .map((scope) => scope.horizon_days)
    .filter((days): days is number => typeof days === 'number' && Number.isInteger(days) && days > 0))).sort((a, b) => a - b);
  const reportCurrencies = Array.from(new Set(availableForecastScopes
    .map((scope) => scope.currency)
    .filter((value): value is string => typeof value === 'string' && /^[A-Z]{3}$/.test(value)))).sort();
  const availableReportSections = Array.from(new Set([
    ...Object.keys(summary?.section_artifact_counts ?? {}),
    ...(summary?.availability ?? []).map((scope) => scope.section),
  ])).filter((section) => typeof section === 'string' && section.length > 0);
  const linkedSection = new URLSearchParams(search).get('section');
  const [sectionSelection, setSectionSelection] = useState({ search, id: '' });
  const activeBusinessSectionId = sectionSelection.search === search && sectionSelection.id
    ? sectionSelection.id
    : BUSINESS_SECTION_DEFINITIONS.some(({ id }) => id === linkedSection) && linkedSection ? linkedSection : 'executive-overview';
  const activeDefinition = BUSINESS_SECTION_DEFINITIONS.find((item) => item.id === activeBusinessSectionId);
  const selectedModule = activeDefinition?.module ?? '';
  const moduleResult = summary?.sections.find((entry) => entry.module === selectedModule);
  const insightsResult = activeBusinessSectionId === 'executive-overview'
    ? summary?.sections.find((entry) => entry.module === 'insights')
    : undefined;
  const segmentationModuleResult = summary?.sections.find((entry) => entry.module === 'segmentation');
  const sectionPayloadAvailable = availableModules.some((module) => module === selectedModule);
  const insightsPayloadAvailable = activeBusinessSectionId === 'executive-overview' && availableModules.includes('insights');
  const segmentationPayloadAvailable = activeBusinessSectionId === 'executive-overview' && availableModules.includes('segmentation');
  const sectionQuery = useGetPhase10Section(activeId, selectedModule, {
    query: { enabled: Boolean(activeId && sectionPayloadAvailable), queryKey: getGetPhase10SectionQueryKey(activeId, selectedModule) },
  });
  const insightsQuery = useGetPhase10Section(activeId, 'insights', {
    query: { enabled: Boolean(activeId && insightsPayloadAvailable), queryKey: getGetPhase10SectionQueryKey(activeId, 'insights') },
  });
  const segmentationQuery = useGetPhase10Section(activeId, 'segmentation', {
    query: { enabled: Boolean(activeId && segmentationPayloadAvailable), queryKey: getGetPhase10SectionQueryKey(activeId, 'segmentation') },
  });
  const [output, setOutput] = useState<Phase10CustomerResultsRequest['output']>(customerForecastScopes[0]?.output ?? 'purchase_probability');
  const [horizon, setHorizon] = useState(String(customerForecastScopes[0]?.horizon_days ?? ''));
  const [currency, setCurrency] = useState(customerForecastScopes[0]?.currency ?? '');
  const [customerIds, setCustomerIds] = useState('');
  const [lookupError, setLookupError] = useState('');
  const [lookupNotice, setLookupNotice] = useState('');
  const [lastRequest, setLastRequest] = useState<Phase10CustomerResultsRequest | null>(null);
  const [lookupResponse, setLookupResponse] = useState<unknown>(null);
  const [lookupBusy, setLookupBusy] = useState(false);
  const [lookupContinuation, setLookupContinuation] = useState<Phase10ResultContinuation | null>(null);
  const [lookupRowsCollected, setLookupRowsCollected] = useState<Record<string, unknown>[]>([]);
  const lookupScopeKey = JSON.stringify(customerForecastScopes);
  const lookupScopesForOutput = customerForecastScopes.filter((scope) => scope.output === output);
  const lookupHorizons = Array.from(new Set(lookupScopesForOutput.map((scope) => scope.horizon_days))).sort((a, b) => a - b);
  const lookupScopesForHorizon = lookupScopesForOutput.filter((scope) => scope.horizon_days === Number(horizon));
  const lookupCurrencies = Array.from(new Set(lookupScopesForHorizon.map((scope) => scope.currency).filter((value): value is string => Boolean(value))));
  const selectedLookupScope = lookupScopesForHorizon.find((scope) => (scope.currency ?? '') === currency) ?? null;
  useEffect(() => {
    const currentAvailable = customerForecastScopes.some((scope) =>
      scope.output === output && scope.horizon_days === Number(horizon) && (scope.currency ?? '') === currency);
    if (currentAvailable) return;
    const first = customerForecastScopes[0];
    setOutput(first?.output ?? 'purchase_probability');
    setHorizon(first ? String(first.horizon_days) : '');
    setCurrency(first?.currency ?? '');
    setLookupResponse(null);
    setLookupRowsCollected([]);
    setLookupContinuation(null);
    setLastRequest(null);
  }, [lookupScopeKey]);

  const submitLookup = (event: FormEvent) => {
    event.preventDefault();
    setLookupError('');
    setLookupNotice('');
    const ids = Array.from(new Set(customerIds.split(/[\s,;]+/).map((id) => id.trim()).filter(Boolean)));
    if (!ids.length) { setLookupError('Enter at least one customer ID to request results.'); return; }
    if (ids.length > 200) { setLookupError('A single lookup can include up to 200 customer IDs.'); return; }
    if (!selectedLookupScope) { setLookupError('Choose an output, horizon, and currency that are authorized in this saved result.'); return; }
    const payload: Phase10CustomerResultsRequest = {
      output: selectedLookupScope.output,
      horizon_days: selectedLookupScope.horizon_days,
      customer_ids: ids,
      limit: Math.min(ids.length, 200),
      ...(selectedLookupScope.currency ? { currency: selectedLookupScope.currency } : {}),
    };
    setLastRequest(payload); setLookupBusy(true); setLookupResponse(null); setLookupRowsCollected([]); setLookupContinuation(null);
    void pagePhase10Forecasts(activeId, payload).then((response) => {
      setLookupResponse(response);
      setLookupRowsCollected(record(response) && Array.isArray(response.rows) ? response.rows.map((row) => ({ ...row })) : []);
      setLookupContinuation(record(response) && isResultContinuation(response.continuation) ? response.continuation : null);
      setLookupNotice('Lookup completed. Returned rows are shown below; access is determined by the server.');
    }).catch(() => setLookupError('This lookup could not be completed. The server may have denied access or the requested results may be unavailable. No customer authorization is implied.'))
      .finally(() => setLookupBusy(false));
  };

  const lookupRows = lookupRowsCollected;
  const requestNextPage = () => {
    if (!lastRequest || !lookupContinuation || lookupBusy) return;
    setLookupError('');
    setLookupNotice('');
    setLookupBusy(true);
    void pagePhase10Forecasts(activeId, { ...lastRequest, continuation: lookupContinuation }).then((response) => {
      setLookupResponse(response);
      setLookupRowsCollected((current) => [
        ...current,
        ...(record(response) && Array.isArray(response.rows) ? response.rows.map((row) => ({ ...row })) : []),
      ]);
      setLookupContinuation(record(response) && isResultContinuation(response.continuation) ? response.continuation : null);
      setLookupNotice('Next page loaded. Access remains determined by the server.');
    }).catch(() => setLookupError('The next page could not be loaded. No customer authorization is implied.'))
      .finally(() => setLookupBusy(false));
  };
  const chosenOutput = OUTPUTS.find((item) => item.value === output);
  const resetLookupPaging = () => {
    setLookupError(''); setLookupNotice(''); setLookupResponse(null); setLookupRowsCollected([]);
    setLookupContinuation(null); setLastRequest(null);
  };
  const businessSections = BUSINESS_SECTION_DEFINITIONS.map((definition) => {
    const sectionModuleResult = summary?.sections.find((entry) => entry.module === definition.module);
    const state = typeof sectionModuleResult?.state === 'string' ? sectionModuleResult.state : summary ? 'NOT_IN_SAVED_RESULT' : null;
    const moduleHasNoUsableOutput = Boolean(state && ['NOT_REQUESTED', 'PENDING', 'NEEDS_DATA', 'NEEDS_CONFIRMATION', 'ABSTAINED', 'UNAVAILABLE', 'FAILED'].includes(state));
    const reasons = [
      ...textList(sectionModuleResult?.reasons),
      ...textList(sectionModuleResult?.limitations),
    ].filter((reason, index, all) => all.indexOf(reason) === index);
    return {
      ...definition,
      state,
      payloadAvailable: Boolean(state && ['AVAILABLE', 'PARTIALLY_AVAILABLE', 'LIMITED'].includes(state)),
      reasons,
      requestedOutputs: textList(sectionModuleResult?.requested_outputs),
      deliveredOutputs: textList(sectionModuleResult?.delivered_outputs),
      unavailableOutputs: textList(sectionModuleResult?.unavailable_outputs),
      eligiblePopulation: numericValue(sectionModuleResult?.eligible_population),
      deliveredPopulation: numericValue(sectionModuleResult?.delivered_population),
      coverage: numericValue(sectionModuleResult?.coverage),
      limitation: !sectionModuleResult
        ? definition.limitation
        : moduleHasNoUsableOutput
          ? `The saved ${definition.module} module is ${state}. No ${definition.label.toLowerCase()} values are presented without an available saved payload.`
          : '',
    };
  });
  const segmentPayload = selectedModule === 'segmentation' && sectionQuery.data
    ? sectionQuery.data as Record<string, unknown>
    : null;
  const segmentSizes = segmentPayload?.sizes && typeof segmentPayload.sizes === 'object'
    ? Object.entries(segmentPayload.sizes as Record<string, unknown>)
      .filter((entry): entry is [string, number] => typeof entry[1] === 'number')
      .map(([segment, customers]) => ({ segment, customers }))
    : [];
  const businessSegmentation = activeBusinessSectionId === 'segmentation' && segmentPayload
    ? {
        population: typeof segmentPayload.population === 'number' ? segmentPayload.population : null,
        assigned: typeof segmentPayload.assigned === 'number' ? segmentPayload.assigned : null,
        unassigned: typeof segmentPayload.unassigned === 'number' ? segmentPayload.unassigned : null,
        coverage: typeof segmentPayload.coverage === 'number' ? segmentPayload.coverage : null,
        sizes: segmentSizes,
      }
    : null;
  const listFailed = resultsQuery.isError;
  return <main className="ci-dashboard">
    <header className="ci-heading">
      <div>
        <div className="ci-eyebrow"><span className="ci-eyebrow-mark" /> OELP / CONTROLLED RESULTS</div>
        <h1>Customer intelligence</h1>
        <p>Review saved Phase 10 evidence by business question. Module states, saved reasons, and explicit limitations remain visible before any authorized customer-level lookup.</p>
      </div>
      <div className="ci-boundary"><ShieldCheck size={17} /><span><strong>Private workspace</strong><small>Customer access is owner-only and server-enforced.</small></span></div>
    </header>

    <div className="ci-context-strip">
      <div><span className="ci-context-index">01</span><span><strong>Approved pipeline</strong><small>Phase 10 result records only</small></span></div>
      <ArrowRight className="ci-context-arrow" size={15} />
      <div><span className="ci-context-index">02</span><span><strong>Read-only review</strong><small>Metadata and authorized sections</small></span></div>
      <ArrowRight className="ci-context-arrow" size={15} />
      <div><span className="ci-context-index">03</span><span><strong>Bounded lookup</strong><small>Up to 200 requested customer IDs</small></span></div>
    </div>

    <BusinessSectionsPanel
      sections={businessSections}
      activeSectionId={activeBusinessSectionId}
      onSelectSection={(id) => setSectionSelection({ search, id })}
      sectionData={sectionQuery.data ?? null}
      outputAvailability={summary?.availability ?? []}
      sectionModule={selectedModule}
      sectionLoading={Boolean(activeId && sectionPayloadAvailable && sectionQuery.isLoading)}
      sectionError={Boolean(activeId && sectionPayloadAvailable && sectionQuery.isError)}
      modulePresent={summary ? Boolean(moduleResult) : null}
      onRetrySection={() => void sectionQuery.refetch()}
      supplementaryInsights={insightsQuery.data ?? null}
      supplementaryInsightsPresent={summary ? Boolean(insightsResult) : null}
      supplementaryInsightsState={typeof insightsResult?.state === 'string' ? insightsResult.state : null}
      supplementaryInsightsReasons={[
        ...textList(insightsResult?.reasons),
        ...textList(insightsResult?.limitations),
      ]}
      supplementaryInsightsLoading={Boolean(insightsPayloadAvailable && insightsQuery.isLoading)}
      supplementaryInsightsError={Boolean(insightsPayloadAvailable && insightsQuery.isError)}
      onRetryInsights={() => void insightsQuery.refetch()}
      segmentation={businessSegmentation}
      businessIntelligence={activeBusinessSectionId === 'executive-overview' ? <BusinessIntelligenceDashboard
        statistics={sectionQuery.data ?? null}
        segmentation={segmentationQuery.data ?? null}
        statisticsState={typeof moduleResult?.state === 'string' ? moduleResult.state : null}
        statisticsReasons={[...textList(moduleResult?.reasons), ...textList(moduleResult?.limitations)]}
        statisticsLoading={Boolean(activeId && sectionPayloadAvailable && sectionQuery.isLoading)}
        statisticsError={Boolean(activeId && sectionPayloadAvailable && sectionQuery.isError)}
        onRetryStatistics={() => void sectionQuery.refetch()}
        segmentationState={typeof segmentationModuleResult?.state === 'string' ? segmentationModuleResult.state : null}
        segmentationReasons={[...textList(segmentationModuleResult?.reasons), ...textList(segmentationModuleResult?.limitations)]}
        segmentationLoading={Boolean(activeId && segmentationPayloadAvailable && segmentationQuery.isLoading)}
        segmentationError={Boolean(activeId && segmentationPayloadAvailable && segmentationQuery.isError)}
        onRetrySegmentation={() => void segmentationQuery.refetch()}
      /> : undefined}
    />

    {activeId && <>
      {moduleResult && ['AVAILABLE', 'PARTIALLY_AVAILABLE', 'LIMITED'].includes(moduleResult.state) && <SavedSectionRecords key={`${activeId}-${selectedModule}`} resultId={activeId} section={selectedModule} />}
      <ContinuationPanel key={activeId} resultId={activeId} forecastScopes={customerForecastScopes} />
      {summary && <RetentionExportPanel
        key={`actions-${activeId}`}
        resultId={activeId}
        datasetVersion={summary.dataset_version}
        cutoff={summary.cutoff}
        model={matchingModel}
        workflowRevision={workflowRevision}
        dependencyApproval={dependencyApproval}
        forecastScopes={customerForecastScopes}
        horizons={reportHorizons}
        currencies={reportCurrencies}
        availableSections={availableReportSections}
        modelsCount={governedModels.length}
        modelsLoading={modelsQuery.isLoading}
        modelsError={modelsQuery.isError}
        workflowLoading={modelWorkflowQuery.isLoading}
        workflowError={modelWorkflowQuery.isError}
        refreshResults={resultsQuery.refetch}
      />}
      <ResultComparisonPanel key={`compare-${activeId}`} resultId={activeId} results={results} />
    </>}

    <div className="ci-main-grid">
      <section className="ci-panel ci-results-panel" aria-labelledby="ci-results-heading">
        <div className="ci-panel-head">
          <div><div className="ci-overline">RESULT REGISTER</div><h2 id="ci-results-heading">Available runs</h2></div>
          {!resultsQuery.isLoading && !listFailed && <span className="ci-count">{results.length} {results.length === 1 ? 'run' : 'runs'}</span>}
        </div>
        {resultsQuery.isLoading ? <div className="ci-result-skeletons" role="status" aria-label="Loading Phase 10 results"><span /><span /><span /></div> :
          listFailed ? <div className="ci-state ci-state-error" role="alert"><CircleAlert size={19} /><div><strong>Result register unavailable</strong><p>Results could not be loaded. Try again without leaving this workspace.</p><button type="button" className="ci-inline-button" onClick={() => void resultsQuery.refetch()}>Retry loading</button></div></div> :
              results.length ? <div className="ci-result-list">{results.map((result) => <ResultCard key={result.id} result={result} selected={activeId === result.id} onSelect={() => { resetLookupPaging(); setSelection({ search, id: result.id }); }} />)}</div> :
              <div className="ci-empty">
                <div className="ci-empty-icon"><Clock3 size={21} /></div>
                <div className="ci-overline">NO PERSISTED RESULTS</div>
                <h3>Nothing to review yet</h3>
                 <p>No persisted Phase 10 results are available for this workspace. Upload, descriptive statistics, and segmentation workflows are available; no sample or substitute result is shown.</p>
                <span className="ci-empty-note"><LockKeyhole size={13} /> No sample customers or substitute results are shown.</span>
              </div>}
        <div className="ci-register-foot"><span>Result register</span><span>Approved Phase 10 only</span></div>
      </section>

      <section className="ci-panel ci-detail-panel" aria-labelledby="ci-detail-heading">
        <div className="ci-panel-head">
          <div><div className="ci-overline">RUN DETAIL</div><h2 id="ci-detail-heading">Analysis record</h2></div>
          {summary && <ResultStatus status={summary.status} />}
        </div>
        {!activeId ? <div className="ci-state ci-state-muted"><div className="ci-empty-icon"><Search size={20} /></div><strong>Select a persisted run</strong><p>Run metadata and available sections will appear here.</p></div> :
          summaryQuery.isLoading ? <div className="ci-detail-skeleton" role="status" aria-label="Loading result details"><span /><span /><span /><span /></div> :
            summaryQuery.isError ? <div className="ci-state ci-state-error" role="alert"><CircleAlert size={19} /><div><strong>Run details unavailable</strong><p>The selected record could not be opened. The result may no longer be available.</p><button type="button" className="ci-inline-button" onClick={() => void summaryQuery.refetch()}>Retry details</button></div></div> :
              summary ? <>
                <div className="ci-record-meta">
                  <div><span>Dataset version</span><strong>Recorded snapshot</strong></div>
                  <div><span>Cutoff</span><strong>{summary.cutoff}</strong></div>
                  <div><span>Contract version</span><strong>{summary.contract_version}</strong></div>
                  <div><span>Model</span><strong>{summary.model_id ? 'Linked to saved result' : 'Not specified'}</strong></div>
                </div>
                <div className="ci-sections">
                  <div className="ci-section-head"><span>Saved module records</span><span>{summary.sections.length} listed</span></div>
                  {summary.sections.length ? <p className="ci-no-data">Use the section navigation above to review only module data present in this saved result.</p> : <div className="ci-inline-state">No module records are listed in this run.</div>}
                </div>
                <div className="ci-availability">
                  <div className="ci-section-head"><span>Availability information</span><span>{Array.isArray(summary.availability) ? `${summary.availability.length} entries` : 'Not reported'}</span></div>
                  {summary.availability?.length ? <ul>{summary.availability.map((item, index) => <li key={index}>{Object.entries(item).filter(([key]) => !INTERNAL_REFERENCE_KEY.test(key)).map(([key, value]) => <span key={key}><b>{key.replaceAll('_', ' ')}</b> {asText(value) || pretty(value)}</span>)}</li>)}</ul> : <p className="ci-no-data">No availability details were returned for this run.</p>}
                </div>
              </> : <div className="ci-state ci-state-muted"><strong>Run details are unavailable</strong></div>}
      </section>
    </div>

    <section className="ci-lookup-panel" aria-labelledby="ci-lookup-heading">
      <div className="ci-lookup-intro">
        <div className="ci-lookup-symbol"><Search size={19} /></div>
        <div><div className="ci-overline">CUSTOMER-LEVEL ACCESS</div><h2 id="ci-lookup-heading">Request bounded rows</h2>
          <p>Read-only lookup for customer IDs you are authorized to access. The server makes the access decision for each request.</p></div>
      </div>
      {!activeId ? <div className="ci-lookup-unavailable"><LockKeyhole size={16} /><span>Choose a persisted Phase 10 result before requesting customer rows.</span></div> :
        <form className="ci-lookup-form" onSubmit={submitLookup}>
          <div className="ci-form-main">
            <div className="ci-field ci-field-customer"><label htmlFor="ci-customer-ids">Customer IDs</label><textarea id="ci-customer-ids" value={customerIds} onChange={(event) => setCustomerIds(event.target.value)} placeholder="Enter IDs separated by commas or new lines" rows={3} aria-describedby="ci-ids-hint" /><small id="ci-ids-hint">Maximum 200 IDs per lookup. A denied lookup does not establish authorization.</small></div>
            <div className="ci-form-options">
              <div className="ci-field"><label htmlFor="ci-output">Saved output</label><select id="ci-output" value={output} disabled={!customerForecastScopes.length} onChange={(event) => {
                const value = event.target.value as Phase10CustomerResultsRequest['output'];
                const first = customerForecastScopes.find((scope) => scope.output === value);
                setOutput(value); setHorizon(first ? String(first.horizon_days) : ''); setCurrency(first?.currency ?? ''); resetLookupPaging();
              }}>{Array.from(new Set(customerForecastScopes.map((scope) => scope.output))).map((value) => <option key={value} value={value}>{OUTPUTS.find((item) => item.value === value)?.label ?? value}</option>)}</select><small>{chosenOutput?.description}</small></div>
              <div className="ci-field"><label htmlFor="ci-horizon">Saved horizon</label><select id="ci-horizon" value={horizon} disabled={!lookupHorizons.length} onChange={(event) => {
                const value = event.target.value;
                const first = customerForecastScopes.find((scope) => scope.output === output && scope.horizon_days === Number(value));
                setHorizon(value); setCurrency(first?.currency ?? ''); resetLookupPaging();
              }}>{lookupHorizons.map((value) => <option key={value} value={value}>{value} days</option>)}</select><small>Only saved authorized horizons are selectable.</small></div>
              {lookupCurrencies.length > 0 && <div className="ci-field"><label htmlFor="ci-currency">Saved currency</label><select id="ci-currency" value={currency} onChange={(event) => { setCurrency(event.target.value); resetLookupPaging(); }}>{lookupCurrencies.map((value) => <option key={value} value={value}>{value}</option>)}</select><small>Must match a saved forecast scope.</small></div>}
            </div>
          </div>
          {!customerForecastScopes.length && <p className="ci-inline-state">No authorized saved forecast scopes are available for this result. Customer forecasts cannot be requested here.</p>}
          <div className="ci-submit-row">
            <span className="ci-submit-note"><LockKeyhole size={13} /> Request is limited to the selected result and entered IDs.</span>
            <button type="submit" className="ci-submit" disabled={lookupBusy || !activeId || !selectedLookupScope}>{lookupBusy ? 'Requesting rows…' : 'Request customer rows'}<ArrowDownRight size={16} /></button>
          </div>
          {lookupError && <div className="ci-lookup-feedback error" role="alert"><CircleAlert size={16} /><span>{lookupError}</span></div>}
          {lookupNotice && !lookupBusy && <div className="ci-lookup-feedback success" role="status"><Check size={16} /><span>{lookupNotice}</span></div>}
        </form>}
      {lookupResponse !== null && <div className="ci-lookup-results">
        <div className="ci-lookup-results-head"><div><div className="ci-overline">LOOKUP RESPONSE</div><h3>Returned rows</h3></div><span>{lookupRows.length} rows collected</span></div>
        <div className="ci-lookup-summary">
          <div><span>Requested IDs</span><strong>{lastRequest?.customer_ids.length ?? 0}</strong></div>
          <div><span>Result population</span><strong>{record(lookupResponse) && typeof lookupResponse.total_population === 'number' ? lookupResponse.total_population : 'Not reported'}</strong></div>
          <div><span>Rows in latest page</span><strong>{record(lookupResponse) && Array.isArray(lookupResponse.rows) ? lookupResponse.rows.length : 0}</strong></div>
          <div><span>Continuation</span><strong>{lookupContinuation ? 'Available' : 'Not returned'}</strong></div>
        </div>
        {lookupRows.length ? <div className="ci-table-wrap" role="region" aria-label="Customer result rows; scroll horizontally to view all columns" tabIndex={0}>
          <table><thead><tr><th>Persisted response fields</th><th>Value</th></tr></thead>
            <tbody>{lookupRows.map((row, index) => Object.entries(row).filter(([key]) => !INTERNAL_REFERENCE_KEY.test(key)).map(([key, value]) => <tr key={`${index}-${key}`}><td>{key.replaceAll('_', ' ')}</td><td className="ci-value-cell">{safeValue(value)}</td></tr>))}</tbody>
          </table>
        </div> : <div className="ci-inline-state">The request returned no customer rows. This does not indicate whether any customer ID is authorized.</div>}
        {lookupContinuation && <button type="button" className="ci-next-page" disabled={lookupBusy} onClick={requestNextPage}>{lookupBusy ? 'Loading…' : 'Load next signed page'}<ArrowRight size={14} /></button>}
        {lookupContinuation && <div className="ci-continuation-row"><div className="ci-continuation-note"><Clock3 size={14} /> More results are available. They load only when requested.</div><button type="button" className="ci-next-page" onClick={requestNextPage} disabled={!lastRequest || lookupBusy}>{lookupBusy ? 'Loading next page…' : 'Load next page'}<ArrowRight size={14} /></button></div>}
        <p className="ci-response-foot">Internal artifact references are withheld. The customer access decision remains server-enforced.</p>
      </div>}
    </section>
    <footer className="ci-footer"><span>OELP · Controlled customer intelligence</span><span>Private results are separate from the public historical research demo.</span></footer>
  </main>;
}
