import { FormEvent, useEffect, useMemo, useState } from 'react';
import {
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
import type { Phase10CampaignConfig, Phase10CustomerResultsRequest, Phase10DirectoryPageRequest, Phase10ExecutionSelection, Phase10ExportRequest, Phase10ResultContinuation, Phase10SectionPage } from '@workspace/api-client-react';
import { ArrowDownRight, ArrowRight, Check, CircleAlert, Clock3, Download, LockKeyhole, Search, ShieldCheck } from 'lucide-react';
import BusinessSectionsPanel from './BusinessSectionsPanel';

const BUSINESS_SECTION_DEFINITIONS = [
  { id: 'executive-overview', label: 'Executive overview', module: 'statistics', limitation: 'No persisted statistics module is available in this result.' },
  { id: 'data-quality', label: 'Data quality and readiness', module: 'statistics', limitation: 'No persisted statistics module is available in this result.' },
  { id: 'segmentation', label: 'Adaptive RF/RFM segmentation', module: 'segmentation', limitation: 'No persisted segmentation module is available in this result.' },
  { id: 'customer-directory', label: 'Customer directory', module: 'segmentation', limitation: 'No persisted segmentation module is available in this result. Customer rows remain available only through the bounded, server-authorized lookup below.' },
  { id: 'stochastic-retention', label: 'Stochastic retention', module: 'retention', limitation: 'No persisted retention module is available in this result.' },
  { id: 'purchase-clock', label: 'Personalized Purchase Clock', module: 'forecasts', limitation: 'No persisted forecasts module is available in this result.' },
  { id: 'purchase-forecasting', label: 'Purchase forecasting', module: 'forecasts', limitation: 'No persisted forecasts module is available in this result.' },
  { id: 'purchase-value', label: 'Purchase value', module: 'forecasts', limitation: 'No persisted forecasts module is available in this result.' },
  { id: 'behavioral-change', label: 'Behavioral change', module: 'behavior', limitation: 'No persisted behavior module is available in this result.' },
  { id: 'prediction-reliability', label: 'Prediction reliability', module: 'reliability', limitation: 'No persisted reliability module is available in this result.' },
  { id: 'explainable-predictions', label: 'Explainable predictions', module: 'explainability', limitation: 'No persisted explainability module is available in this result.' },
  { id: 'revenue-exposure', label: 'Revenue exposure', module: 'exposure', limitation: 'No persisted exposure module is available in this result.' },
  { id: 'retention-planning', label: 'Retention planning', module: 'retention', limitation: 'No persisted retention module is available in this result.' },
  { id: 'customer-trajectories', label: 'Customer trajectories', module: 'trajectories', limitation: 'No persisted trajectories module is available in this result.' },
  { id: 'functional-data-analysis', label: 'Functional Data Analysis', module: 'functional', limitation: 'No persisted functional module is available in this result.' },
  { id: 'trajectory-clustering', label: 'Trajectory clustering', module: 'functional', limitation: 'No persisted functional module is available in this result.' },
  { id: 'customer-lifecycle', label: 'Customer lifecycle', module: 'lifecycle', limitation: 'No persisted lifecycle module is available in this result.' },
  { id: 'cohort-retention', label: 'Cohort retention', module: 'cohorts', limitation: 'No persisted cohorts module is available in this result.' },
  { id: 'dataset-drift', label: 'Dataset comparison and drift', module: 'drift', limitation: 'No persisted drift module is available in this result.' },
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
const PRIVATE_ACTION_RESPONSE_KEY = /(^id$|(?:^|_)(?:id|ids)$|customer.?id|model.?id|workflow.?id|evidence.?id|dataset.?version|export.?id|artifact|storage|object.?key|signed.?url|path|uri|url|digest|signature|locator)/i;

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

function safeActionSummary(value: unknown, depth = 0): unknown {
  if (depth > 4) return 'Nested response omitted';
  if (Array.isArray(value)) return value.slice(0, 20).map((item) => safeActionSummary(item, depth + 1));
  if (record(value)) {
    return Object.fromEntries(Object.entries(value)
      .filter(([key]) => !PRIVATE_ACTION_RESPONSE_KEY.test(key))
      .map(([key, child]) => [key, safeActionSummary(child, depth + 1)]));
  }
  if (typeof value === 'string') {
    if (/^https?:\/\//i.test(value)) return 'Private link omitted';
    return value.length > 500 ? `${value.slice(0, 500)}…` : value;
  }
  return value;
}

function isResultContinuation(value: unknown): value is Phase10ResultContinuation {
  return record(value) && typeof value.result_id === 'string'
    && typeof value.filter_digest === 'string' && typeof value.signature === 'string'
    && typeof value.chunk === 'number' && typeof value.offset === 'number';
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
      {rows.length ? <div className="ci-table-wrap" role="region" aria-label={`${section} persisted rows`} tabIndex={0}><table><thead><tr><th>Persisted field</th><th>Saved value</th></tr></thead><tbody>{rows.map((row, index) => Object.entries(row).filter(([key]) => !INTERNAL_REFERENCE_KEY.test(key)).map(([key, value]) => <tr key={`${index}-${key}`}><td>{key.replaceAll('_', ' ')}</td><td>{safeValue(value)}</td></tr>))}</tbody></table></div> : <div className="ci-inline-state">This response contained no rows. A continuation may still be present.</div>}
      {page.continuation && <button type="button" className="ci-next-page" disabled={busy} onClick={() => void load(page.continuation)}>{busy ? 'Loading…' : 'Load next saved page'}<ArrowRight size={14} /></button>}
    </>}
  </section>;
}

function ContinuationPanel({ resultId }: { resultId: string }) {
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
  const [forecastOutput, setForecastOutput] = useState<Phase10CustomerResultsRequest['output']>('purchase_probability');
  const [horizon, setHorizon] = useState('30');
  const [forecasts, setForecasts] = useState<unknown>(null);
  const [forecastContinuation, setForecastContinuation] = useState<unknown>(null);
  const [forecastBusy, setForecastBusy] = useState(false);
  const [forecastError, setForecastError] = useState('');
  const filters = useMemo(() => ({
    limit: 200,
    ...(customerId.trim() ? { customer_id: customerId.trim() } : {}),
    ...(segment.trim() ? { segment: segment.trim() } : {}),
    ...(behavior.trim() ? { behavior: behavior.trim() } : {}),
    ...(forecastAvailable ? { forecast_available: forecastAvailable === 'yes' } : {}),
  }), [customerId, segment, behavior, forecastAvailable]);
  const clearPages = () => {
    setDirectory(null); setDirectoryRows([]); setForecasts(null); setForecastContinuation(null);
    setSelectedCustomer('');
    setDirectoryError(''); setForecastError('');
  };
  useEffect(() => { clearPages(); }, [resultId, filters]);

  const loadDirectory = async (continuation?: string | null) => {
    if (!resultId || directoryBusy) return;
    setDirectoryBusy(true); setDirectoryError('');
    const request: Phase10DirectoryPageRequest = { ...filters, ...(continuation ? { continuation } : {}) };
    try {
      const page = await pagePhase10Directory(resultId, request);
      setDirectory(page);
      setDirectoryRows((prior) => continuation ? [...prior, ...page.rows.filter(record)] : page.rows.filter(record));
    } catch {
      setDirectoryError('The authorized directory request could not be completed.');
    } finally { setDirectoryBusy(false); }
  };
  const loadCustomer = async (id: string) => {
    setSelectedCustomer(id);
  };
  const forecastIds = useMemo(() => directoryRows.map((row) => row.customer_id).filter((id): id is string | number => typeof id === 'string' || typeof id === 'number').map(String), [directoryRows]);
  const loadForecasts = async (continuation?: unknown) => {
    const days = Number(horizon);
    if (!resultId || !forecastIds.length || !Number.isInteger(days) || days < 1 || forecastBusy) return;
    setForecastBusy(true); setForecastError('');
    const request: Phase10CustomerResultsRequest = {
      output: forecastOutput, horizon_days: days, customer_ids: forecastIds.slice(0, 5000), limit: 200,
      ...(isResultContinuation(continuation) ? { continuation } : {}),
    };
    try {
      const response = await pagePhase10Forecasts(resultId, request);
      setForecasts(response);
      const next = record(response) ? response.continuation : null;
      setForecastContinuation(next ?? null);
    } catch { setForecastError('The requested forecast page is unavailable for these authorized customer records.'); }
    finally { setForecastBusy(false); }
  };

  return <section className="ci-operations" aria-label="Authorized records and backend operations">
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
      {selectedCustomer && <div className="ci-customer-detail"><h3>Authorized customer detail</h3><p>Customer key {selectedCustomer} · retrieved through the server detail endpoint.</p>{customerDetailQuery.isLoading ? <div className="ci-detail-skeleton" aria-label="Loading customer detail"><span /><span /></div> : customerDetailQuery.isError ? <p role="alert">Detail is unavailable or access was denied.</p> : customerDetailQuery.data ? <pre>{safeValue(customerDetailQuery.data)}</pre> : <p>No detail values were returned.</p>}</div>}
    </div>
    <div className="ci-panel">
      <div className="ci-panel-head"><div><div className="ci-overline">AUTHORIZED CUSTOMER RESULTS</div><h2>Forecast paging</h2></div></div>
      <p className="ci-no-data">Forecast requests use only customer IDs returned by the authorized directory. Values are persisted server responses; no forecast is inferred here.</p>
      <div className="ci-directory-filters">
        <label>Output<select value={forecastOutput} onChange={(event) => { setForecastOutput(event.target.value as Phase10CustomerResultsRequest['output']); setForecasts(null); setForecastContinuation(null); }}><option value="purchase_clock">Purchase clock</option><option value="purchase_probability">Purchase probability</option><option value="stochastic_retention">Stochastic retention</option><option value="purchase_window">Purchase window</option><option value="median_purchase_date">Median purchase date</option><option value="conditional_spending">Conditional spending</option><option value="unconditional_revenue">Unconditional revenue</option><option value="next_order">Next order</option></select></label>
        <label>Forecast horizon (days)<input type="number" min="1" step="1" value={horizon} onChange={(event) => { setHorizon(event.target.value); setForecasts(null); setForecastContinuation(null); }} /></label>
        <button className="ci-submit" disabled={forecastBusy || !forecastIds.length} onClick={() => void loadForecasts()}>{forecastBusy ? 'Requesting…' : `Request forecasts (${forecastIds.length})`}<ArrowDownRight size={15} /></button>
      </div>
      {forecastError && <p role="alert" className="ci-lookup-feedback error">{forecastError}</p>}
      {forecasts !== null && <div className="ci-persisted-response"><strong>Server response</strong><pre>{safeValue(forecasts)}</pre>{Boolean(forecastContinuation) && <button className="ci-next-page" disabled={forecastBusy} onClick={() => void loadForecasts(forecastContinuation)}>{forecastBusy ? 'Loading…' : 'Load next forecast page'}<ArrowRight size={14} /></button>}</div>}
    </div>
  </section>;
}

type GovernedModelSummary = { id: string; workflow_id: string; evidence_id: string; created_at: string };

function RetentionExportPanel({
  resultId,
  datasetVersion,
  model,
  workflowRevision,
  horizons,
  currencies,
  availableSections,
  modelsCount,
  modelsLoading,
  modelsError,
  workflowLoading,
  workflowError,
}: {
  resultId: string;
  datasetVersion: string | null;
  model: GovernedModelSummary | null;
  workflowRevision: number | null;
  horizons: number[];
  currencies: string[];
  availableSections: string[];
  modelsCount: number;
  modelsLoading: boolean;
  modelsError: boolean;
  workflowLoading: boolean;
  workflowError: boolean;
}) {
  const [campaignNotice, setCampaignNotice] = useState('');
  const [campaignError, setCampaignError] = useState('');
  const [campaignResponse, setCampaignResponse] = useState<unknown>(null);
  const [campaignBusy, setCampaignBusy] = useState(false);
  const [days, setDays] = useState('');
  const [currency, setCurrency] = useState('');
  const [contactCost, setContactCost] = useState('');
  const [ranking, setRanking] = useState<Phase10CampaignConfig['ranking']>('nonpurchase_risk');
  const [scenarioId, setScenarioId] = useState('');
  const [scenarioBudget, setScenarioBudget] = useState('');
  const [probabilityGain, setProbabilityGain] = useState('');
  const [maximumContacts, setMaximumContacts] = useState('100');
  const [format, setFormat] = useState<Phase10ExportRequest['format']>('pdf');
  const [sections, setSections] = useState<string[]>([]);
  const [exportError, setExportError] = useState('');
  const [exportNotice, setExportNotice] = useState('');
  const [exportBusy, setExportBusy] = useState(false);
  const readyModules = availableSections.join('|');
  const readyHorizons = horizons.join('|');
  const readyCurrencies = currencies.join('|');
  const hasCampaignPrerequisites = Boolean(model && workflowRevision !== null && datasetVersion && horizons.length && currencies.length);

  useEffect(() => {
    const options = readyHorizons ? readyHorizons.split('|') : [];
    if (!options.includes(days)) setDays(options[0] ?? '');
  }, [readyHorizons, days]);
  useEffect(() => {
    const options = readyCurrencies ? readyCurrencies.split('|') : [];
    if (!options.includes(currency)) setCurrency(options[0] ?? '');
  }, [readyCurrencies, currency]);
  useEffect(() => {
    const options = readyModules ? readyModules.split('|') : [];
    setSections((current) => {
      const retained = current.filter((item) => options.includes(item));
      return retained.length ? retained : options.slice(0, 2);
    });
  }, [readyModules]);

  const createCampaign = async (event: FormEvent) => {
    event.preventDefault();
    setCampaignError(''); setCampaignNotice(''); setCampaignBusy(true); setCampaignResponse(null);
    try {
      const decimal = /^-?(0|[1-9][0-9]*)(\.[0-9]+)?$/;
      const parsedDays = Number(days);
      const parsedContacts = Number(maximumContacts);
      const parsedGain = probabilityGain === '' ? undefined : Number(probabilityGain);
      if (!hasCampaignPrerequisites || !model || workflowRevision === null || !datasetVersion) {
        throw new Error('This saved result has no compatible governed model and forecast scope for campaign evaluation.');
      }
      if (!horizons.includes(parsedDays) || !currencies.includes(currency)) {
        throw new Error('Choose a horizon and currency already available in this saved result.');
      }
      if (!decimal.test(contactCost) || Number(contactCost) < 0 || !decimal.test(scenarioBudget) || Number(scenarioBudget) < 0) {
        throw new Error('Costs and scenario budget must be nonnegative decimal amounts.');
      }
      if (!scenarioId.trim() || scenarioId.trim() !== scenarioId || !Number.isInteger(parsedContacts) || parsedContacts < 1 || parsedContacts > 100000) {
        throw new Error('Provide a scenario ID and a maximum contact count from 1 to 100,000.');
      }
      if (parsedGain !== undefined && (!Number.isFinite(parsedGain) || parsedGain < 0 || parsedGain > 1)) {
        throw new Error('Optional absolute probability gain must be between 0 and 1.');
      }
      const campaign: Phase10CampaignConfig = {
        currency,
        days: parsedDays,
        default_contact_and_intervention_cost: contactCost,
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
      const response = await submitPhase10Campaign(resultId, { campaign: { ...campaign }, execution });
      setCampaignResponse(response); setCampaignNotice('Campaign scenario submitted. The backend response is authoritative.');
    } catch (error) { setCampaignError(error instanceof Error ? error.message : 'Campaign request failed.'); }
    finally { setCampaignBusy(false); }
  };
  const createExport = async () => {
    setExportError(''); setExportNotice('');
    if (!sections.length || sections.length > 14 || sections.some((section) => !availableSections.includes(section))) { setExportError('Select only sections saved in this result.'); return; }
    setExportBusy(true);
    try {
      const receipt = await createPhase10Export(resultId, { format, sections });
      const blob = await downloadPhase10Export(resultId, receipt.export_id);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url; link.download = `oelp-phase10-export.${format}`;
      document.body.appendChild(link); link.click(); link.remove(); URL.revokeObjectURL(url);
      setExportNotice(`Server-generated ${format.toUpperCase()} downloaded (${receipt.bytes} bytes).`);
    } catch { setExportError('Export generation or download failed. Private storage locators are not exposed.'); }
    finally { setExportBusy(false); }
  };
  return <section className="ci-panel ci-ops-panel">
    <div className="ci-panel-head"><div><div className="ci-overline">SERVER-OWNED ACTIONS</div><h2>Retention scenarios and exports</h2></div></div>
    <div className="ci-ops-grid">
      <form onSubmit={createCampaign}>
        <h3>Submit a retention campaign scenario</h3>
        <p>Scenario evaluation and outcomes are generated by the backend. This form uses an existing authorized model and only horizons and currencies saved with this result.</p>
        <p className="ci-no-data">Saved governed model records returned for this workspace: {modelsCount}. Model identifiers are kept out of the visible report.</p>
        {modelsLoading || workflowLoading ? <p role="status">Checking model and workflow authorization…</p> :
          modelsError || workflowError ? <p role="alert">The workspace model or workflow could not be checked. Campaign evaluation is unavailable.</p> :
            !hasCampaignPrerequisites ? <p role="status">A compatible saved model and released forecast scope are required. No model is trained from this page.</p> :
              <>
                <div className="ci-directory-filters">
                  <label>Saved horizon<select aria-label="Campaign horizon" value={days} onChange={(event) => setDays(event.target.value)}>{horizons.map((value) => <option key={value} value={value}>{value} days</option>)}</select></label>
                  <label>Saved currency<select aria-label="Campaign currency" value={currency} onChange={(event) => setCurrency(event.target.value)}>{currencies.map((value) => <option key={value} value={value}>{value}</option>)}</select></label>
                  <label>Ranking<select aria-label="Campaign ranking" value={ranking} onChange={(event) => setRanking(event.target.value as Phase10CampaignConfig['ranking'])}><option value="nonpurchase_risk">Nonpurchase risk</option><option value="expected_gross">Expected gross</option><option value="exposure">Exposure</option><option value="revenue_weighted_risk">Revenue-weighted risk</option><option value="hypothetical_value_per_cost">Hypothetical value per cost</option></select></label>
                  <label>Maximum contacts<input aria-label="Maximum contacts" type="number" min="1" max="100000" step="1" value={maximumContacts} onChange={(event) => setMaximumContacts(event.target.value)} /></label>
                  <label>Default contact and intervention cost<input aria-label="Default contact and intervention cost" inputMode="decimal" value={contactCost} onChange={(event) => setContactCost(event.target.value)} placeholder="Enter a nonnegative amount" /></label>
                  <label>Scenario ID<input aria-label="Scenario ID" value={scenarioId} onChange={(event) => setScenarioId(event.target.value)} placeholder="Enter a unique scenario ID" /></label>
                  <label>Scenario budget<input aria-label="Scenario budget" inputMode="decimal" value={scenarioBudget} onChange={(event) => setScenarioBudget(event.target.value)} placeholder="Enter a nonnegative amount" /></label>
                  <label>Absolute probability gain (optional)<input aria-label="Absolute probability gain" type="number" min="0" max="1" step="0.001" value={probabilityGain} onChange={(event) => setProbabilityGain(event.target.value)} placeholder="0 to 1" /></label>
                </div>
                <button className="ci-submit" disabled={campaignBusy || !scenarioId.trim() || !contactCost || !scenarioBudget}>{campaignBusy ? 'Submitting…' : 'Submit scenario'}<ArrowRight size={15} /></button>
              </>}
        {campaignError && <p className="ci-lookup-feedback error" role="alert">{campaignError}</p>}
        {campaignNotice && <p className="ci-lookup-feedback success" role="status">{campaignNotice}</p>}
        {campaignResponse !== null && <pre className="ci-persisted-response">{pretty(safeActionSummary(campaignResponse))}</pre>}
      </form>
      <div>
        <h3>Build an approved result export</h3>
        <p>Exports are created and downloaded using result and export identifiers only. No private object address is displayed.</p>
        <label>Format<select value={format} onChange={(event) => setFormat(event.target.value as Phase10ExportRequest['format'])}><option value="pdf">PDF</option><option value="xlsx">XLSX</option><option value="csv">CSV</option></select></label>
        <fieldset className="ci-export-sections"><legend>Included saved sections</legend>
          {availableSections.length ? availableSections.map((module) => <label key={module}><input type="checkbox" checked={sections.includes(module)} onChange={(event) => setSections((current) => event.target.checked ? (current.length < 14 ? [...current, module] : current) : current.filter((item) => item !== module))} />{module}</label>) : <p>No exportable modules are listed in this result.</p>}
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
  const metricLabels: Record<string, string> = {
    customers: 'Customers',
    repeat_customers: 'Repeat customers',
    verified_purchases: 'Verified purchases',
  };
  return <section className="ci-panel" aria-label="Saved result comparison">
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
              <h3>Compatible statistics changes</h3>
              {changes.length ? <dl>{changes.map(([key, value]) => <div key={key}><dt>{metricLabels[key] ?? key.replaceAll('_', ' ')}</dt><dd>{value > 0 ? `+${value}` : String(value)}</dd></div>)}</dl> : <p>No statistics delta was returned for a compatible observation window and denominator.</p>}
              <h3>Comparable forecast scopes</h3>
              {forecastScopes.length ? <ul>{forecastScopes.map((scope, index) => <li key={index}>{(asText(scope.output) || 'Output not reported').replaceAll('_', ' ')} · {typeof scope.horizon_days === 'number' ? `${scope.horizon_days} days` : 'Horizon not reported'} · {asText(scope.currency) || 'Currency not reported'}</li>)}</ul> : <p>No forecast scopes were reported as comparable.</p>}
              {reasons.length > 0 && <><h3>Why some comparisons were omitted</h3><ul>{reasons.map((reason) => <li key={reason}>{reason.replaceAll('_', ' ')}</li>)}</ul></>}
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
    <span className="ci-result-card-bottom"><span>{result.model_id ? 'Model linked' : 'No model linked'}</span><span>{Object.keys(result.section_artifact_counts ?? {}).length} artifact-count entries</span></span>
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
  const [selectedId, setSelectedId] = useState('');
  const activeId = results.some((result) => result.id === selectedId) ? selectedId : results[0]?.id ?? '';
  const summaryQuery = useGetPhase10Result(activeId, { query: { enabled: Boolean(activeId), queryKey: getGetPhase10ResultQueryKey(activeId) } });
  const summary = summaryQuery.data;
  const modelsQuery = useListPhase10Models({ query: { enabled: true, queryKey: getListPhase10ModelsQueryKey() } });
  const rawModels = record(modelsQuery.data) && Array.isArray(modelsQuery.data.models) ? modelsQuery.data.models : [];
  const governedModels = rawModels.filter((item): item is GovernedModelSummary => record(item)
    && typeof item.id === 'string' && typeof item.workflow_id === 'string'
    && typeof item.evidence_id === 'string' && typeof item.created_at === 'string');
  const matchingModel = summary?.model_id ? governedModels.find((model) => model.id === summary.model_id) ?? null : null;
  const modelWorkflowId = matchingModel?.workflow_id ?? '';
  const modelWorkflowQuery = useGetIngestionWorkflow(modelWorkflowId, {
    query: { enabled: Boolean(modelWorkflowId), queryKey: getGetIngestionWorkflowQueryKey(modelWorkflowId) },
  });
  const workflowRevision = numericValue(record(modelWorkflowQuery.data) ? modelWorkflowQuery.data.revision : null);
  const availableModules = Array.from(new Set((summary?.sections ?? [])
    .filter((section) => ['AVAILABLE', 'PARTIALLY_AVAILABLE', 'LIMITED'].includes(section.state))
    .map((section) => section.module)));
  const availableForecastScopes = (summary?.availability ?? []).filter((scope) =>
    scope.section === 'forecasts' && ['AVAILABLE', 'PARTIALLY_AVAILABLE', 'LIMITED'].includes(scope.state));
  const campaignHorizons = Array.from(new Set(availableForecastScopes
    .map((scope) => scope.horizon_days)
    .filter((days): days is number => typeof days === 'number' && Number.isInteger(days) && days > 0))).sort((a, b) => a - b);
  const campaignCurrencies = Array.from(new Set(availableForecastScopes
    .map((scope) => scope.currency)
    .filter((value): value is string => typeof value === 'string' && /^[A-Z]{3}$/.test(value)))).sort();
  const [activeBusinessSectionId, setActiveBusinessSectionId] = useState('executive-overview');
  const activeDefinition = BUSINESS_SECTION_DEFINITIONS.find((item) => item.id === activeBusinessSectionId);
  const selectedModule = activeDefinition?.module ?? '';
  const moduleResult = summary?.sections.find((entry) => entry.module === selectedModule);
  const insightsResult = activeBusinessSectionId === 'executive-overview'
    ? summary?.sections.find((entry) => entry.module === 'insights')
    : undefined;
  const sectionQuery = useGetPhase10Section(activeId, selectedModule, {
    query: { enabled: Boolean(activeId && selectedModule && moduleResult), queryKey: getGetPhase10SectionQueryKey(activeId, selectedModule) },
  });
  const insightsQuery = useGetPhase10Section(activeId, 'insights', {
    query: { enabled: Boolean(activeId && activeBusinessSectionId === 'executive-overview' && insightsResult), queryKey: getGetPhase10SectionQueryKey(activeId, 'insights') },
  });
  const [output, setOutput] = useState<Phase10CustomerResultsRequest['output']>('purchase_probability');
  const [horizon, setHorizon] = useState('30');
  const [currency, setCurrency] = useState('');
  const [customerIds, setCustomerIds] = useState('');
  const [lookupError, setLookupError] = useState('');
  const [lookupNotice, setLookupNotice] = useState('');
  const [lastRequest, setLastRequest] = useState<Phase10CustomerResultsRequest | null>(null);
  const [lookupResponse, setLookupResponse] = useState<unknown>(null);
  const [lookupBusy, setLookupBusy] = useState(false);
  const [lookupContinuation, setLookupContinuation] = useState<Phase10ResultContinuation | null>(null);

  const submitLookup = (event: FormEvent) => {
    event.preventDefault();
    setLookupError('');
    setLookupNotice('');
    const ids = customerIds.split(/[\s,;]+/).map((id) => id.trim()).filter(Boolean);
    const days = Number(horizon);
    if (!ids.length) { setLookupError('Enter at least one customer ID to request results.'); return; }
    if (ids.length > 200) { setLookupError('A single lookup can include up to 200 customer IDs.'); return; }
    if (!Number.isInteger(days) || days < 1) { setLookupError('Horizon must be a whole number of at least one day.'); return; }
    const payload: Phase10CustomerResultsRequest = {
      output,
      horizon_days: days,
      customer_ids: ids,
      limit: Math.min(ids.length, 200),
      ...(currency.trim() ? { currency: currency.trim() } : {}),
    };
    setLastRequest(payload); setLookupBusy(true); setLookupResponse(null); setLookupContinuation(null);
    void pagePhase10Forecasts(activeId, payload).then((response) => {
      setLookupResponse(response);
      setLookupContinuation(record(response) && isResultContinuation(response.continuation) ? response.continuation : null);
      setLookupNotice('Lookup completed. Returned rows are shown below; access is determined by the server.');
    }).catch(() => setLookupError('This lookup could not be completed. The server may have denied access or the requested results may be unavailable. No customer authorization is implied.'))
      .finally(() => setLookupBusy(false));
  };

  const lookupRows = record(lookupResponse) && Array.isArray(lookupResponse.rows) ? lookupResponse.rows.filter(record) : [];
  const requestNextPage = () => {
    if (!lastRequest || !lookupContinuation || lookupBusy) return;
    setLookupError('');
    setLookupNotice('');
    setLookupBusy(true);
    void pagePhase10Forecasts(activeId, { ...lastRequest, continuation: lookupContinuation }).then((response) => {
      setLookupResponse(response);
      setLookupContinuation(record(response) && isResultContinuation(response.continuation) ? response.continuation : null);
      setLookupNotice('Next page loaded. Access remains determined by the server.');
    }).catch(() => setLookupError('The next page could not be loaded. No customer authorization is implied.'))
      .finally(() => setLookupBusy(false));
  };
  const chosenOutput = OUTPUTS.find((item) => item.value === output);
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
        <h1>Customer results</h1>
        <p>Review private outputs from the approved Phase 10 pipeline, then request only the customer rows needed for your analysis.</p>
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
      onSelectSection={setActiveBusinessSectionId}
      sectionData={sectionQuery.data ?? null}
      sectionModule={selectedModule}
      sectionLoading={Boolean(activeId && moduleResult && sectionQuery.isLoading)}
      sectionError={Boolean(activeId && moduleResult && sectionQuery.isError)}
      modulePresent={summary ? Boolean(moduleResult) : null}
      onRetrySection={() => void sectionQuery.refetch()}
      supplementaryInsights={insightsQuery.data ?? null}
      supplementaryInsightsPresent={summary ? Boolean(insightsResult) : null}
      supplementaryInsightsState={typeof insightsResult?.state === 'string' ? insightsResult.state : null}
      supplementaryInsightsReasons={[
        ...textList(insightsResult?.reasons),
        ...textList(insightsResult?.limitations),
      ]}
      supplementaryInsightsLoading={Boolean(activeBusinessSectionId === 'executive-overview' && insightsResult && insightsQuery.isLoading)}
      supplementaryInsightsError={Boolean(activeBusinessSectionId === 'executive-overview' && insightsResult && insightsQuery.isError)}
      onRetryInsights={() => void insightsQuery.refetch()}
      segmentation={businessSegmentation}
    />

    {activeId && <>
      {moduleResult && ['AVAILABLE', 'PARTIALLY_AVAILABLE', 'LIMITED'].includes(moduleResult.state) && <SavedSectionRecords key={`${activeId}-${selectedModule}`} resultId={activeId} section={selectedModule} />}
      <ContinuationPanel key={activeId} resultId={activeId} />
      {summary && <RetentionExportPanel
        key={`actions-${activeId}`}
        resultId={activeId}
        datasetVersion={summary.dataset_version}
        model={matchingModel}
        workflowRevision={workflowRevision}
        horizons={campaignHorizons}
        currencies={campaignCurrencies}
        availableSections={availableModules}
        modelsCount={governedModels.length}
        modelsLoading={modelsQuery.isLoading}
        modelsError={modelsQuery.isError}
        workflowLoading={modelWorkflowQuery.isLoading}
        workflowError={modelWorkflowQuery.isError}
      />}
      <ResultComparisonPanel key={`compare-${activeId}`} resultId={activeId} results={results} />
    </>}

    <div className="ci-main-grid">
      <section className="ci-panel ci-results-panel" aria-labelledby="ci-results-heading">
        <div className="ci-panel-head">
          <div><div className="ci-overline">RESULT REGISTER</div><h2 id="ci-results-heading">Available runs</h2></div>
          {!resultsQuery.isLoading && !listFailed && <span className="ci-count">{results.length} {results.length === 1 ? 'run' : 'runs'}</span>}
        </div>
        {resultsQuery.isLoading ? <div className="ci-result-skeletons" aria-label="Loading Phase 10 results"><span /><span /><span /></div> :
          listFailed ? <div className="ci-state ci-state-error" role="alert"><CircleAlert size={19} /><div><strong>Result register unavailable</strong><p>Results could not be loaded. Try again without leaving this workspace.</p><button type="button" className="ci-inline-button" onClick={() => void resultsQuery.refetch()}>Retry loading</button></div></div> :
            results.length ? <div className="ci-result-list">{results.map((result) => <ResultCard key={result.id} result={result} selected={activeId === result.id} onSelect={() => { setLookupResponse(null); setLookupContinuation(null); setSelectedId(result.id); setLastRequest(null); setLookupNotice(''); setLookupError(''); }} />)}</div> :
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
          summaryQuery.isLoading ? <div className="ci-detail-skeleton" aria-label="Loading result details"><span /><span /><span /><span /></div> :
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
                  <div className="ci-section-head"><span>Availability information</span><span>{summary.availability?.length ?? 0} entries</span></div>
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
              <div className="ci-field"><label htmlFor="ci-output">Output</label><select id="ci-output" value={output} onChange={(event) => setOutput(event.target.value as Phase10CustomerResultsRequest['output'])}>{OUTPUTS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select><small>{chosenOutput?.description}</small></div>
              <div className="ci-field"><label htmlFor="ci-horizon">Horizon (days)</label><input id="ci-horizon" type="number" min="1" step="1" value={horizon} onChange={(event) => setHorizon(event.target.value)} required /><small>Whole number, at least 1</small></div>
              <div className="ci-field"><label htmlFor="ci-currency">Currency <span>(optional)</span></label><input id="ci-currency" value={currency} onChange={(event) => setCurrency(event.target.value)} maxLength={12} placeholder="For example, GBP" /><small>Used when relevant to the output</small></div>
            </div>
          </div>
          <div className="ci-submit-row">
            <span className="ci-submit-note"><LockKeyhole size={13} /> Request is limited to the selected result and entered IDs.</span>
            <button type="submit" className="ci-submit" disabled={lookupBusy || !activeId}>{lookupBusy ? 'Requesting rows…' : 'Request customer rows'}<ArrowDownRight size={16} /></button>
          </div>
          {lookupError && <div className="ci-lookup-feedback error" role="alert"><CircleAlert size={16} /><span>{lookupError}</span></div>}
          {lookupNotice && !lookupBusy && <div className="ci-lookup-feedback success" role="status"><Check size={16} /><span>{lookupNotice}</span></div>}
        </form>}
      {lookupResponse !== null && <div className="ci-lookup-results">
        <div className="ci-lookup-results-head"><div><div className="ci-overline">LOOKUP RESPONSE</div><h3>Returned rows</h3></div><span>{lookupRows.length} rows returned</span></div>
        <div className="ci-lookup-summary">
          <div><span>Requested IDs</span><strong>{lastRequest?.customer_ids.length ?? 0}</strong></div>
          <div><span>Result population</span><strong>{record(lookupResponse) && typeof lookupResponse.total_population === 'number' ? lookupResponse.total_population : 'Not reported'}</strong></div>
          <div><span>Rows on this page</span><strong>{lookupRows.length}</strong></div>
          <div><span>Continuation</span><strong>{lookupContinuation ? 'Available' : 'Not returned'}</strong></div>
        </div>
        {lookupRows.length ? <div className="ci-table-wrap" role="region" aria-label="Customer result rows; scroll horizontally to view all columns" tabIndex={0}>
          <table><thead><tr><th>Persisted response fields</th><th>Value</th></tr></thead>
            <tbody>{lookupRows.map((row, index) => Object.entries(row).filter(([key]) => !INTERNAL_REFERENCE_KEY.test(key)).map(([key, value]) => <tr key={`${index}-${key}`}><td>{key.replaceAll('_', ' ')}</td><td className="ci-value-cell">{safeValue(value)}</td></tr>))}</tbody>
          </table>
        </div> : <div className="ci-inline-state">The request returned no customer rows. This does not indicate whether any customer ID is authorized.</div>}
        {lookupContinuation && <div className="ci-continuation-row"><div className="ci-continuation-note"><Clock3 size={14} /> More results are available. They load only when requested.</div><button type="button" className="ci-next-page" onClick={requestNextPage} disabled={!lastRequest || lookupBusy}>{lookupBusy ? 'Loading next page…' : 'Load next page'}<ArrowRight size={14} /></button></div>}
        <p className="ci-response-foot">Internal artifact references are withheld. The customer access decision remains server-enforced.</p>
      </div>}
    </section>
    <footer className="ci-footer"><span>OELP · Controlled customer intelligence</span><span>Private results are separate from the public historical research demo.</span></footer>
  </main>;
}
