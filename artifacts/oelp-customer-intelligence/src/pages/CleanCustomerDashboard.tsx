import { useEffect, useState } from 'react';
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom';
import { BarChart3, CalendarRange, CircleDollarSign, Clock, RefreshCw, Repeat2, ShoppingCart, Users } from 'lucide-react';
import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis } from 'recharts';
import {
  getListPhase10ResultsQueryKey, pagePhase10Directory, pagePhase10Forecasts, pagePhase10Section, reanalyzeStandardizedDataset,
  useGetIngestionWorkflow, useGetPhase10Customer, useGetPhase10Result, useGetPhase10Section, useListPhase10Results,
} from '@workspace/api-client-react';
import type { Phase10OutputAvailability } from '@workspace/api-client-react';
import { Panel } from '../components/app-shared';
import { SavedAnalyticsView } from './saved-result-views';

const delivered = new Set(['AVAILABLE', 'PARTIALLY_AVAILABLE', 'LIMITED']);
const number = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 });
const count = (value: number | null | undefined) => value == null ? '' : number.format(value);
const percent = (value: number | null | undefined) => value == null ? '' : `${number.format(value)}%`;
const money = (value: string | null | undefined, currency: string) =>
  value == null || !Number.isFinite(Number(value)) ? '' :
    new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(Number(value));
const label = (value: string) => value.replaceAll('_', ' ').replace(/^./, (letter) => letter.toUpperCase());

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function numeric(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined;
}

function valueText(value: unknown): string {
  if (typeof value === 'number') return count(value);
  if (typeof value === 'string') return value;
  const fields = record(value);
  return Object.entries(fields).filter(([, entry]) => typeof entry === 'number' || typeof entry === 'string')
    .map(([key, entry]) => `${label(key)}: ${typeof entry === 'number' ? count(entry) : entry}`).join(' · ');
}

function Metric({ title, value }: { title: string; value: string }) {
  const Icon = title === 'Customers' ? Users : title === 'Purchases' ? ShoppingCart : title.includes('revenue') || title.includes('order value') ? CircleDollarSign : title.includes('Repeat') ? Repeat2 : BarChart3;
  return <div className="clean-analysis-metric"><i aria-hidden="true"><Icon size={18} /></i><div>
    <strong className={value.length > 11 ? 'intelligence-long-value' : undefined}>{value}</strong><span>{title}</span>
  </div></div>;
}

const chartColors = ['#3072eb', '#8153df', '#ed9a36', '#1da783', '#d14c79'];

function Segments({ sizes, profiles }: {
  sizes: { id: string; segment: string; customers: number }[];
  profiles: { segment: string; recency: number; frequency: number }[];
}) {
  const total = sizes.reduce((sum, item) => sum + item.customers, 0);
  return <div className="intelligence-segment">
    <div><div className="clean-analysis-chart" role="img" aria-label="Number of customers in each segment">
      <ResponsiveContainer><PieChart>
        <Pie data={sizes} dataKey="customers" nameKey="segment" innerRadius="54%" outerRadius="87%" isAnimationActive={false}>
          {sizes.map((item, index) => <Cell key={item.segment} fill={chartColors[index % chartColors.length]} />)}
        </Pie>
        <Tooltip formatter={(value: number) => count(value)} />
      </PieChart></ResponsiveContainer>
    </div><ul className="intelligence-legend">{sizes.map((item, index) => <li key={item.segment}>
      <i style={{ backgroundColor: chartColors[index % chartColors.length] }} />
      <span>{item.segment}<small>{count(item.customers)} customers</small></span>
      <strong>{total > 0 ? percent(100 * item.customers / total) : ''}</strong>
    </li>)}</ul></div>
    {profiles.length > 0 && <div className="intelligence-segment-profile">
      <strong>Fitted recency and frequency by segment</strong>
      <div className="clean-analysis-chart" role="img" aria-label="Recency and purchase count of fitted segment centres">
        <ResponsiveContainer><ScatterChart margin={{ top: 10, right: 14, left: 4, bottom: 30 }} accessibilityLayer>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis dataKey="recency" name="Recency" unit=" days" type="number" label={{ value: 'Days since purchase', position: 'insideBottom', offset: -12 }} />
          <YAxis dataKey="frequency" name="Purchases" type="number" width={42} />
          <Tooltip formatter={(value: number) => count(value)} />
          <Scatter name="Fitted segment centres" data={profiles} isAnimationActive={false}>
            {profiles.map((row) => <Cell key={row.segment} fill={chartColors[Math.max(sizes.findIndex((item) => item.id === row.segment), 0) % chartColors.length]} />)}
          </Scatter>
        </ScatterChart></ResponsiveContainer>
      </div>
    </div>}
  </div>;
}

function Reanalyze({ id, onResult }: { id: string; onResult: (id: string) => void }) {
  const [workflowId, setWorkflowId] = useState('');
  const [sending, setSending] = useState(false);
  const [message, setMessage] = useState('');
  const workflow = useGetIngestionWorkflow(workflowId, {
    query: { enabled: !!workflowId, refetchInterval: workflowId ? 1500 : false },
  });
  const result = record(workflow.data);
  const resultId = typeof result.result_id === 'string' ? result.result_id : '';
  const status = valueText(result.status);
  useEffect(() => {
    if (resultId) onResult(resultId);
    else if (status === 'failed' || status === 'cancelled') {
      setWorkflowId('');
      setMessage('The new analysis did not complete. The saved result is still available.');
    }
  }, [resultId, status, onResult]);
  const enqueue = async () => {
    setSending(true);
    setMessage('');
    try {
      const receipt = await reanalyzeStandardizedDataset(id);
      if (receipt.result_id) onResult(receipt.result_id);
      else setWorkflowId(receipt.workflow_id);
    } catch (error) {
      const body = record(record(error).data).detail;
      setMessage(valueText(record(body).message ?? body) || 'Re-analysis could not be started.');
    } finally {
      setSending(false);
    }
  };
  const stages: Record<string, string> = {
    queued: 'Waiting for the analysis worker', loading_prepared: 'Loading validated transactions',
    statistics: 'Calculating metrics and predictions', segmentation: 'Grouping customers',
    behavior: 'Checking customer activity', trajectories: 'Calculating trajectories', functional: 'Analyzing purchase patterns',
    lifecycle: 'Comparing customer segments',
  };
  const stage = valueText(result.progress_stage).split(':')[0];
  return <div className="intelligence-reanalyze">
    <button type="button" className="button secondary" disabled={sending || !!workflowId} onClick={() => void enqueue()}>
      <RefreshCw aria-hidden="true" size={16} /> Re-analyze Dataset
    </button>
    {!!workflowId && <span role="status">{stages[stage] ?? 'Waiting for the analysis worker'}</span>}
    {message && <span role="alert">{message}</span>}
  </div>;
}

const predictionRanking = {
  '': { title: 'Highest purchase risk', filename: 'purchase-risk',
    explanation: 'Ranks customers by their estimated chance of no purchase in the selected period.' },
  value_priority: { title: 'Highest financial retention priority', filename: 'financial-retention-priority',
    explanation: 'Risk × historical gross percentile within currency. Use this ranking to prioritize customers with higher comparable spending.' },
  engagement_priority: { title: 'Highest engagement-based retention priority', filename: 'engagement-retention-priority',
    explanation: 'Risk × observed purchase-count percentile. Use this ranking to prioritize historically frequent buyers.' },
};

function HistoricalPurchaseRisk({ id, createdAt, sourceFiles, observationStart, observationEnd, showProvenance, result, additional, mode = 'risk', initialRanking = '' }: {
  id: string; createdAt?: string; sourceFiles?: string[]; observationStart?: string; observationEnd?: string; showProvenance?: boolean; result: Record<string, unknown>; additional: Record<string, unknown>[]; mode?: 'risk' | 'actions' | 'forecasts';
  initialRanking?: '' | 'value_priority' | 'engagement_priority';
}) {
  const [continuation, setContinuation] = useState<string | null>(null);
  const [selectedHorizon, setSelectedHorizon] = useState(valueText(result.horizon_days));
  const [limit, setLimit] = useState(10);
  const [draft, setDraft] = useState('');
  const [customer, setCustomer] = useState('');
  const [openCustomer, setOpenCustomer] = useState('');
  const [ranking, setRanking] = useState(initialRanking);
  const [exportingAll, setExportingAll] = useState(false);
  const [exportError, setExportError] = useState('');
  const selected = [result, ...additional].find((row) => valueText(row.horizon_days) === selectedHorizon) ?? result;
  const primaryHorizon = selectedHorizon === valueText(result.horizon_days);
  const horizon = Number(selectedHorizon);
  const rankedHorizon = (!primaryHorizon || ranking) && (horizon === 30 || horizon === 60 || horizon === 90) ? horizon : null;
  const scores = useQuery({
    queryKey: ['historical-purchase-risk', id, selectedHorizon, limit, ranking, customer, continuation],
    queryFn: async ({ signal }) => {
      let next = continuation;
      do {
        const page = await pagePhase10Section(id, 'statistics', {
          limit, ...(rankedHorizon ? { horizon_days: rankedHorizon } : {}),
          ...(rankedHorizon && ranking ? { rank_by: ranking } : {}),
          ...(customer ? { customer_id: customer } : {}), ...(next ? { continuation: next } : {}),
        }, { signal });
        if (!customer || page.rows.length || !page.continuation) return page;
        next = page.continuation;
      } while (next);
      throw new Error('Missing result page');
    },
    enabled: selected.status === 'available' && mode !== 'forecasts',
    retry: false,
  });
  if (result.status !== 'available') return <p>{valueText(result.reason)}</p>;
  const bands = Array.isArray(selected.risk_bands) ? selected.risk_bands.map((value, i) =>
    ({ range: `${i * 20}–${(i + 1) * 20}%`, customers: numeric(value) })) : [];
  const comparisons = Array.isArray(selected.comparison) ? selected.comparison.map(record) : [];
  const calibration = Array.isArray(selected.calibration) ? selected.calibration.map(record) : [];
  const riskCount = bands.at(-1)?.customers;
  const rankedRows = scores.data?.rows ?? [];
  const focused = rankedRows.find((row) => row.customer_id === openCustomer);
  const effects = Object.entries(record(record(record(focused?.prediction_details)[selectedHorizon]).feature_sensitivity))
    .flatMap(([feature, value]) => typeof value === 'number' ? [{ feature, value }] : [])
    .sort((a, b) => Math.abs(b.value) - Math.abs(a.value));
  const portfolioEffects = Object.entries(record(selected.mean_absolute_feature_sensitivity))
    .flatMap(([feature, value]) => typeof value === 'number' ? [{ feature, value }] : [])
    .sort((a, b) => b.value - a.value);
  const usesResearchModel = selected.selected_model === 'personalized_hazard';
  const modelVersion = valueText(record(record(rankedRows[0]?.prediction_details)[selectedHorizon]).model_version);
  const modelName = usesResearchModel ? 'Research Purchase Clock'
    : selected.selected_model === 'purchase_history' ? 'Purchase-history classifier'
    : selected.selected_model === 'recency' ? 'Recency-only classifier'
    : selected.selected_model === 'population' ? 'Population baseline' : 'Historical purchase-risk estimate';
  const exportRanking = (rows: typeof rankedRows, full = false) => {
    const method = full ? '' : ranking;
    const exportFields = ['CustomerID', 'NoPurchaseProbability', 'ObservedPurchases', 'RecencyDays',
      'LastObservedPurchase', 'ObservedTenureDays', 'PurchasesPerObservedDay', 'RecentOrders',
      'RawPurchaseProbability', 'RawNoPurchaseProbability', 'ReconciledNoPurchaseProbability',
      'ObservedGross', 'Currency', 'NormalizedCustomerValue', 'EngagementPercentile', 'PriorityScore',
      'HorizonDays', 'PredictionCutoff', 'RankingMethod', 'ModelVersion', 'AnalyticalResultID',
      'ModelMonetaryGross', 'ModelAverageOrderValue', 'ModelSpendPerObservedDay', 'ModelMedianGapDays', 'ModelHistoricalSegment'];
    const csvCell = (item: unknown) => {
      const text = item == null ? '' : String(item);
      // Spreadsheet applications can evaluate leading formula markers in CSV.
      const escaped = typeof item === 'string' && /^[\s]*[=+\-@]/.test(item) ? "'" + text : text;
      return '"' + escaped.replaceAll('"', '""') + '"';
    };
    const csv = [
      exportFields,
      ...rows.map((row) => {
        const details = record(record(row.prediction_details)[selectedHorizon]);
        const raw = numeric(details.raw_no_purchase_probability);
        return [row.customer_id, row.probability_no_purchase, row.historical_purchase_count,
          row.days_since_last_purchase, row.last_observed_purchase, details.observed_tenure_days,
          details.purchases_per_observed_day, details.recent_orders, raw == null ? null : 1 - raw, raw,
          raw == null ? null : row.probability_no_purchase, row.observed_gross, row.value_currency,
          row.priority_basis === 'gross_percentile' ? row.value_percentile : null, row.engagement_percentile,
          (method || row.priority_basis === 'gross_percentile') ? row.priority_score : null, horizon, selected.as_of, predictionRanking[method].filename, details.model_version, id, details.monetary_gross, details.average_order_value,
          details.spend_per_observed_day, details.median_gap_days, details.historical_segment];
      }),
    ].map((row) => row.map(csvCell).join(',')).join('\r\n');
    const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
    const download = document.createElement('a');
    download.href = url;
    download.download = `${predictionRanking[method].filename}-${horizon}-days-${full ? 'all' : continuation ? `page${limit}` : `top${limit}`}.csv`;
    download.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  };
  const exportAll = async () => {
    setExportingAll(true);
    setExportError('');
    try {
      const rows: typeof rankedRows = [];
      let next: string | null | undefined;
      do {
        const page = await pagePhase10Section(id, 'statistics', {
          limit: 200,
          ...(!primaryHorizon && rankedHorizon ? { horizon_days: rankedHorizon } : {}),
          ...(next ? { continuation: next } : {}),
        });
        rows.push(...page.rows);
        next = page.continuation;
      } while (next);
      if (rows.length !== numeric(selected.scored_customers)) throw new Error('Incomplete prediction export');
      exportRanking(rows, true);
    } catch {
      setExportError('The complete prediction export could not be downloaded. Try again.');
    } finally {
      setExportingAll(false);
    }
  };
  return <>
    {additional.length > 0 && <label>Prediction horizon<select value={selectedHorizon} onChange={(event) => {
      setSelectedHorizon(event.target.value); setContinuation(null);
    }}>
      {[result, ...additional].sort((a, b) => Number(a.horizon_days) - Number(b.horizon_days)).map((row) =>
        <option key={valueText(row.horizon_days)} value={valueText(row.horizon_days)}>{valueText(row.horizon_days)} days</option>)}
    </select></label>}
    <p>Chance of no purchase in {valueText(selected.horizon_days)} days, using history through {valueText(selected.as_of).slice(0, 10)}.</p>
    {selected.status !== 'available' && <p>{valueText(selected.reason)}</p>}
    {selected.status === 'available' && <>
    {showProvenance && <section aria-label="Prediction provenance">
      <dl className="clean-analysis-controls">
        {sourceFiles?.length ? <div><dt>Dataset</dt><dd>{sourceFiles.join(', ')}</dd></div> : null}
        <div><dt>Active model</dt><dd>{modelName}</dd></div>
        <div><dt>Model version</dt><dd>{modelVersion || (scores.isLoading ? 'Loading...' : 'Unavailable in this view')}</dd></div>
        <div><dt>Temporal modelling</dt><dd>Event time at source precision, converted to UTC</dd></div>
        {observationStart && observationEnd && <div><dt>Observation window</dt><dd>
          <time dateTime={observationStart}>{observationStart}</time> to <time dateTime={observationEnd}>{observationEnd}</time> (exclusive)
        </dd></div>}
        <div><dt>Analytical result ID</dt><dd><code>{id}</code></dd></div>
        <div><dt>Prediction cutoff</dt><dd><time dateTime={valueText(selected.as_of)}>{valueText(selected.as_of)}</time></dd></div>
        <div><dt>Forecast horizon</dt><dd>{horizon} days</dd></div>
        <div><dt>Analysis created</dt><dd>{createdAt ? <time dateTime={createdAt}>{new Date(createdAt).toLocaleString()}</time> : 'Unavailable'}</dd></div>
        <div><dt>Model status</dt><dd>{usesResearchModel ? 'Research model active' : 'Timing-only or historical classifier'}</dd></div>
        <div><dt>Ranking method</dt><dd>{predictionRanking[ranking].title}</dd></div>
      </dl>
      {usesResearchModel && <p>Timestamped purchases retain their time of day. Date-only purchases use midnight in the source timezone. Distinct invoices count separately. Model gaps use distinct observed instants and are unavailable when fewer than two instants are observed.</p>}
      {!usesResearchModel && <p>This saved run uses the earlier timing-only methodology. Re-analyze to use the Research Purchase Clock when the source meets its requirements.</p>}
    </section>}
    <div className="clean-analysis-metrics">
      <Metric title="Eligible repeat customers" value={count(numeric(selected.eligible_repeat_customers))} />
      <Metric title="Customers scored" value={count(numeric(selected.scored_customers))} />
      <Metric title="Expected purchasing customers" value={selected.expected_purchasing_customers == null ? '' : count(Math.round(Number(selected.expected_purchasing_customers)))} />
      <Metric title={selected.test_customers == null ? 'Historical ROC AUC' : 'Independent test ROC AUC'} value={numeric(selected.roc_auc)?.toFixed(3) ?? ''} />
      <Metric title={selected.test_customers == null ? 'Historical Brier score' : 'Independent test Brier score'} value={numeric(selected.brier_score)?.toFixed(3) ?? ''} />
    </div>
    {mode !== 'actions' && comparisons.length > 0 && <details open={mode === 'forecasts' || undefined}>
      <summary>Model comparison on historical data</summary>
      <p>{selected.selected_model === 'personalized_hazard'
        ? 'The research Purchase Clock combines conditional non-purchase probabilities across 10-day intervals.'
        : 'Timing-only fallback. The research Purchase Clock requires comparable gross purchase amounts and sufficient history in each evaluation window.'}</p>
      <p>{count(numeric(selected.test_customers))} customers in the independent test period.</p>
      <div className="ci-table-wrap"><table>
        <thead><tr><th scope="col">Model</th><th scope="col">Validation Brier</th><th scope="col">Test ROC AUC</th><th scope="col">Test Brier</th></tr></thead>
        <tbody>{comparisons.map((row) => <tr key={valueText(row.model)}>
          <th scope="row">{label(valueText(row.model))}{row.model === selected.selected_model ? ' (selected)' : ''}</th>
          <td>{numeric(row.validation_brier)?.toFixed(3)}</td>
          <td>{numeric(row.test_roc_auc)?.toFixed(3)}</td>
          <td>{numeric(row.test_brier)?.toFixed(3)}</td>
        </tr>)}</tbody>
      </table></div>
      {calibration.length > 0 && <div className="clean-analysis-chart" role="img" aria-label="Independent test calibration for the selected horizon">
        <ResponsiveContainer><ScatterChart accessibilityLayer>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis dataKey="mean_prediction" name="Predicted risk" type="number" domain={[0, 1]} tickFormatter={(value) => percent(100 * value)} />
          <YAxis dataKey="observed_fraction" name="Observed non-purchase" type="number" domain={[0, 1]} tickFormatter={(value) => percent(100 * value)} width={56} />
          <ReferenceLine segment={[{ x: 0, y: 0 }, { x: 1, y: 1 }]} stroke="#6b7290" strokeDasharray="4 3" />
          <Tooltip formatter={(value: number) => percent(100 * value)} />
          <Scatter name="Historical groups" data={calibration} fill="#8153df" />
        </ScatterChart></ResponsiveContainer>
      </div>}
      {numeric(selected.reconciled_customers) ? <p>Current estimates were aligned across horizons for {count(numeric(selected.reconciled_customers))} customers. Test metrics evaluate the original model for this horizon.</p> : null}
    </details>}
    {mode === 'forecasts' && portfolioEffects.length > 0 && <details>
      <summary>Model sensitivity across scored customers</summary>
      <p>Mean absolute change in purchase probability when each input is replaced with its typical training value.</p>
      <ul>{portfolioEffects.map(({ feature, value }) => <li key={feature}>{label(feature)} · {count(100 * value)} percentage points</li>)}</ul>
    </details>}
    {mode === 'risk' && bands.length > 0 && <div className="clean-analysis-chart" role="img" aria-label={`Customers by ${selected.horizon_days ?? 60}-day non-purchase risk`}>
      <ResponsiveContainer><BarChart data={bands} accessibilityLayer>
        <CartesianGrid strokeDasharray="3 3" vertical={false} />
        <XAxis dataKey="range" /><YAxis allowDecimals={false} width={56} /><Tooltip />
        <Bar dataKey="customers" name="Customers" fill="#526b91" radius={[3, 3, 0, 0]} isAnimationActive={false} />
      </BarChart></ResponsiveContainer>
    </div>}
    {riskCount != null && <p className="intelligence-note">{count(riskCount)} of {count(numeric(selected.scored_customers))} scored customers are in the 80–100% risk band. Review those customers first when the goal is re-engagement.</p>}
    </>}
    {mode !== 'forecasts' && <details className="intelligence-risk-records" open={mode === 'actions' || undefined}>
    <summary>{ranking ? `Customer priorities over ${selectedHorizon || '60'} days` : `Customers ranked by ${selectedHorizon || '60'}-day non-purchase risk`}</summary>
    <div className="clean-analysis-controls">
      <label>Customers per page<select value={limit} onChange={(event) => { setLimit(Number(event.target.value)); setContinuation(null); }}>
        {[10, 50, 100].map((size) => <option key={size} value={size}>Top {size}</option>)}
      </select></label>
      <label>Rank customers by<select value={ranking} onChange={(event) => { setRanking(event.target.value as typeof ranking); setContinuation(null); }}>
        <option value="">Non-purchase risk</option><option value="value_priority">Risk × historical gross percentile</option>
        <option value="engagement_priority">Risk × observed purchase-count percentile</option>
      </select></label>
      <form onSubmit={(event) => { event.preventDefault(); setCustomer(draft); setContinuation(null); }}>
        <label>Search by CustomerID<input value={draft} onChange={(event) => setDraft(event.target.value)} /></label>
        <button type="submit" className="button secondary">Search</button>
      </form>
      <button className="button secondary" type="button" disabled={!rankedRows.length} onClick={() => exportRanking(rankedRows)}>Export displayed customers</button>
      <button className="button secondary" type="button" disabled={exportingAll || selected.status !== 'available'} onClick={exportAll}>
        {exportingAll ? 'Preparing prediction export…' : 'Export all eligible predictions'}
      </button>
    </div>
    {exportError && <p role="alert">{exportError}</p>}
    {rankedRows.length > 0 && !rankedRows.some((row) => row.prediction_details) &&
      <p>Re-analyze this dataset to include raw probabilities and model features in the export.</p>}
    <p>{predictionRanking[ranking].explanation}</p>
    {scores.isLoading && <p role="status">Loading customer scores…</p>}
    {scores.isError && <p role="alert">Customer scores could not be loaded.</p>}
    {scores.isSuccess && !rankedRows.length && <p>No customer records match this view. Older runs can be re-analyzed to build the new rankings.</p>}
    {(scores.data?.rows.length ?? 0) > 0 && <div className="ci-table-wrap"><table>
      <thead><tr><th scope="col">CustomerID</th><th scope="col">{selectedHorizon || '60'}-day risk</th>
        <th scope="col">Past purchases</th><th scope="col">Days since last purchase</th><th scope="col">{usesResearchModel ? 'Model median gap (days)' : 'Observed median gap (days)'}</th>
        {ranking && <><th scope="col">Priority score</th><th scope="col">Observed gross</th></>}
      </tr></thead>
      <tbody>{scores.data?.rows.map((row) => <tr key={valueText(row.customer_id)}>
        <th scope="row"><button className="intelligence-customer-link" type="button" onClick={() => setOpenCustomer(valueText(row.customer_id))}>{valueText(row.customer_id)}</button></th>
        <td>{typeof row.probability_no_purchase === 'number' && <div className="intelligence-risk-value">
          <span>{percent(row.probability_no_purchase * 100)}</span>
          <meter min={0} max={1} low={0.4} high={0.8} optimum={0} value={row.probability_no_purchase} aria-hidden="true" />
        </div>}</td>
        <td>{count(numeric(row.historical_purchase_count))}</td>
        <td>{count(numeric(row.days_since_last_purchase))}</td>
        <td>{count(numeric(row.median_observed_gap_days))}</td>
        {ranking && <><td>{numeric(row.priority_score)?.toFixed(3)}</td>
          <td>{typeof row.observed_gross === 'string' && typeof row.value_currency === 'string' ? money(row.observed_gross, row.value_currency) : ''}</td></>}
      </tr>)}</tbody>
    </table></div>}
    {focused && <section className="intelligence-customer-detail" aria-label="Customer purchase information">
      <h3>{valueText(focused.customer_id)}</h3>
      <p>{count(numeric(focused.historical_purchase_count))} observed purchases
        {focused.last_observed_purchase ? ` · Last purchase ${valueText(focused.last_observed_purchase).slice(0, 10)}` : ''}.</p>
      <p>{percent(100 * (numeric(focused.probability_no_purchase) ?? 0))} estimated chance of no purchase within {selectedHorizon || '60'} days.</p>
      {numeric(focused.clock_days_overdue) != null && <p>Cadence reference date {valueText(focused.clock_reference_date).slice(0, 10)}.</p>}
      <CustomerTimingAction timing={record(focused.research_timing)} lastPurchase={focused.last_observed_purchase} />
      {!focused.research_timing && (numeric(focused.probability_no_purchase) ?? 0) >= 0.8 &&
        <p>Consider a re-engagement check-in. This customer is in the highest displayed risk band.</p>}
      {effects.length > 0 && <div>
        <h4>What moved this model&rsquo;s purchase estimate</h4>
        <p>Each comparison replaces one input with its typical training value. The changes are separate predictive associations.</p>
        <ul>{effects.slice(0, 5).map(({ feature, value }) => <li key={feature}>
          {label(feature)} · {value > 0 ? '+' : ''}{count(value * 100)} percentage points relative to the replacement
        </li>)}</ul>
      </div>}
      {focused.historical_purchase_count === 1 && <p>Consider a second-purchase follow-up. Only one purchase appears in this history.</p>}
    </section>}
    {continuation && <button type="button" className="button secondary" onClick={() => setContinuation(null)}>Back to first page</button>}
    {scores.data?.continuation && <button type="button" className="button secondary"
      onClick={() => setContinuation(scores.data!.continuation ?? null)}>Next customers</button>}
    </details>}
  </>;
}

function ResearchCustomers({ id, cutoff, timing, health, horizon = 60, currency }: {
  id: string; cutoff: string; timing?: boolean; health?: boolean; horizon?: number; currency?: string;
}) {
  const [draft, setDraft] = useState('');
  const [search, setSearch] = useState('');
  const [next, setNext] = useState<string>();
  const [focus, setFocus] = useState('');
  const [exportState, setExportState] = useState('');
  const page = (limit: number, continuation?: string, customer?: string, signal?: AbortSignal) =>
    pagePhase10Section(id, 'statistics', {
      limit, ...(timing ? { rank_by: 'research_opportunities' as const } : {}),
      ...(continuation ? { continuation } : {}), ...(customer ? { customer_id: customer } : {}),
    }, { signal });
  const results = useQuery({
    queryKey: ['research-forecast-customers', id, timing, search, next],
    queryFn: async ({ signal }) => {
      let token = next;
      for (;;) {
        const data = await page(25, token, search, signal);
        if (data.rows.length || !data.continuation || !search) return data;
        token = data.continuation;
      }
    }, retry: false,
  });
  const fmtMoney = (value: unknown) => typeof value === 'number' && currency ? money(String(value), currency) : '';
  const rows = results.data?.rows ?? [];
  const selected = rows.find((row) => row.customer_id === focus);
  const selectedTiming = record(selected?.research_timing);
  const survival = Array.isArray(selectedTiming.survival) ? selectedTiming.survival : [];
  const exportRows = async () => {
    setExportState('Preparing export…');
    try {
      const exported: (typeof rows) = [];
      let token: string | undefined;
      do {
        const result = await page(200, token);
        token = result.continuation ?? undefined;
        exported.push(...result.rows);
      } while (token);
      const fields = timing
        ? ['waiting_days', 'completed_intervals', 'regularized_cadence_days', 'delay_status', 'history_sufficiency',
          'delay_ratio', 'median_start', 'median_end', 'quantile_window_start', 'quantile_window_end', 'survival', 'recent_purchases', 'recent_intervals_days']
        : ['conditional_spending', 'conditional_next_order_amount', 'expected_transactions', 'expected_next_order_revenue',
          'expected_total_revenue', 'historical_segment', 'holdout_actual_revenue', 'holdout_predicted_revenue'];
      const cell = (value: unknown) => {
        const raw = Array.isArray(value) ? JSON.stringify(value) : value == null ? '' : String(value);
        const escaped = typeof value === 'string' && /^[\s]*[=+\-@]/.test(raw) ? "'" + raw : raw;
        return '"' + escaped.replaceAll('"', '""') + '"';
      };
      const csv = [
        ['CustomerID', 'ResultID', 'PredictionCutoff', 'ObservedPurchases', 'LastPurchase', ...(timing ? [] : ['HorizonDays', 'Currency']), ...fields, ...(timing ? [] : ['RawTotalRevenue', 'RawFirstOrderRevenue', 'RawTransactions', 'RawConditionalSpend', 'RawConditionalFirstOrder'])],
        ...exported.map((row) => {
          const data = timing ? record(row.research_timing) : record(record(row.research_revenue)[String(horizon)]);
          return [row.customer_id, id, cutoff, row.historical_purchase_count, row.last_observed_purchase, ...(timing ? [] : [horizon, currency]), ...fields.map((field) => data[field]),
            ...(timing ? [] : ['expected_total_revenue', 'expected_next_order_revenue', 'expected_transactions', 'conditional_spending', 'conditional_next_order_amount']
              .map((metric) => record(data.raw_cumulative)[metric]))];
        }),
      ].map((line) => line.map(cell).join(',')).join('\r\n');
      const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
      const link = document.createElement('a');
      link.href = url;
      link.download = timing ? 'research-purchase-timing.csv' : `research-revenue-${horizon}-days.csv`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 0);
      setExportState('');
    } catch {
      setExportState('Export failed. Please try again.');
    }
  };
  return <>
    <div className="clean-analysis-controls">
      <form onSubmit={(event) => { event.preventDefault(); setSearch(draft); setNext(undefined); setFocus(''); }}>
        <label>Search by CustomerID<input value={draft} onChange={(event) => setDraft(event.target.value)} /></label>
        <button className="button secondary" type="submit">Search</button>
      </form>
      <button className="button secondary" type="button" disabled={results.isLoading || exportState === 'Preparing export…'}
        onClick={() => void exportRows()}>Export all {timing ? 'timing' : 'revenue'} predictions</button>
      {exportState && <span role="status">{exportState}</span>}
    </div>
    {results.isLoading && <p role="status">Loading predictions…</p>}
    {results.isError && <p role="alert">Customer forecasts could not be loaded.</p>}
    {results.isSuccess && rows.length === 0 && <p>No customers match this search.</p>}
    {rows.length > 0 && <div className="ci-table-wrap"><table>
      <thead><tr><th>CustomerID</th>{timing
        ? ['Last purchase', 'Purchases', 'Waiting days', '30-day purchase chance', 'Median purchase window', 'Cadence status'].map((name) => <th key={name}>{name}</th>)
        : health ? ['Held-out actual revenue', 'Held-out predicted revenue'].map((name) => <th key={name}>{name}</th>)
        : ['Observed gross', 'Historical order average', 'Gross-spend quartile', 'Conditional horizon spend', 'Conditional next order', 'Expected transactions', 'Expected next-order revenue', 'Expected horizon revenue'].map((name) => <th key={name}>{name}</th>)}</tr></thead>
      <tbody>{rows.map((row) => {
        const clock = record(row.research_timing);
        const value = record(record(row.research_revenue)[String(horizon)]);
        const p30 = numeric(row.probability_no_purchase_30d);
        const valuePercentile = numeric(row.value_percentile);
        const historical = record(record(row.prediction_details)[String(horizon)]);
        return <tr key={valueText(row.customer_id)}>
          <th scope="row">{timing
            ? <button type="button" className="intelligence-customer-link" onClick={() => setFocus(valueText(row.customer_id))}>{valueText(row.customer_id)}</button>
            : <button type="button" className="intelligence-customer-link" onClick={() => setFocus(valueText(row.customer_id))}>{valueText(row.customer_id)}</button>}</th>
          {timing ? <><td>{valueText(row.last_observed_purchase).slice(0, 10)}</td><td>{count(numeric(row.historical_purchase_count))}</td>
            <td>{count(numeric(clock.waiting_days))}</td><td>{p30 == null ? '' : percent(100 * (1 - p30))}</td>
            <td>{clock.median_end ? `${valueText(clock.median_start).slice(0, 10)} to ${valueText(clock.median_end).slice(0, 10)}` : 'Not reached by day 90'}</td>
            <td>{valueText(clock.delay_status)}</td></> :
            health ? <><td>{fmtMoney(value.holdout_actual_revenue) || 'Outside held-out cohort'}</td>
              <td>{fmtMoney(value.holdout_predicted_revenue)}</td></> :
            <><td>{currency ? money(valueText(row.observed_gross) || undefined, currency) : ''}</td>
              <td>{fmtMoney(historical.average_order_value)}</td>
              <td>{valuePercentile == null ? '' : `Q${Math.min(4, Math.floor(4 * valuePercentile) + 1)} · ${percent(100 * valuePercentile)} percentile`}</td>
              <td>{fmtMoney(value.conditional_spending)}</td><td>{fmtMoney(value.conditional_next_order_amount)}</td>
              <td>{count(numeric(value.expected_transactions))}</td><td>{fmtMoney(value.expected_next_order_revenue)}</td>
              <td>{fmtMoney(value.expected_total_revenue)}</td></>}
        </tr>;
      })}</tbody>
    </table></div>}
    {!timing && selected && <SavedCustomerDetail id={id} customer={focus} />}
    {timing && selected && <section aria-label="Individual purchase survival">
      <h3>{focus}</h3>
      <p>{valueText(selectedTiming.history_sufficiency)}. {count(numeric(selectedTiming.completed_intervals))} distinct completed intervals.
        {' '}Regularized cadence {count(numeric(selectedTiming.regularized_cadence_days))} days.</p>
      <p>{selectedTiming.quantile_window_end
        ? `Model-implied 25th–75th percentile window: ${valueText(selectedTiming.quantile_window_start).slice(0, 10)} to ${valueText(selectedTiming.quantile_window_end).slice(0, 10)}.`
        : 'The model does not reach both purchase quantiles by day 90. A central window is unavailable.'}</p>
      <div className="clean-analysis-chart" role="img" aria-label="Individual non-purchase survival curve">
        <ResponsiveContainer><LineChart data={[1, ...survival].map((item, i) => ({ day: i * 10, survival: 100 * Number(item) }))}>
          <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="day" unit="d" /><YAxis domain={[0, 100]} unit="%" /><Tooltip />
          <Line type="stepAfter" dataKey="survival" name="Chance of no purchase" stroke="#5367c4" isAnimationActive={false} />
        </LineChart></ResponsiveContainer>
      </div>
      <h4>Most recent observed purchase instants</h4>
      <ol>{(Array.isArray(selectedTiming.recent_purchases) ? selectedTiming.recent_purchases : []).map((value, index) => {
        const gaps = Array.isArray(selectedTiming.recent_intervals_days) ? selectedTiming.recent_intervals_days : [];
        return <li key={valueText(value)}>{valueText(value)}{index > 0 && ` · gap ${count(numeric(gaps[index - 1]))} days`}</li>;
      })}</ol>
    </section>}
    {next && <button className="button secondary" type="button" onClick={() => { setNext(undefined); setFocus(''); }}>First page</button>}
    {results.data?.continuation && <button className="button secondary" type="button" onClick={() => { setNext(results.data?.continuation ?? undefined); setFocus(''); }}>Next customers</button>}
  </>;
}

function ResearchTimingView({ id, analysis }: { id: string; analysis: Record<string, unknown> }) {
  const timing = record(analysis.research_timing);
  const points = Array.isArray(timing.expected_first_purchases) ? timing.expected_first_purchases : [];
  if (!points.length) return <p>Stochastic timing is unavailable for this run. Observed timing is shown when sufficient history is available.</p>;
  const mean = Array.isArray(timing.mean_survival) ? timing.mean_survival : [];
  const waiting = Array.isArray(timing.waiting_bins) ? timing.waiting_bins : [];
  const delay = Object.entries(record(timing.delay_counts)).map(([bucket, customers]) => ({ bucket, customers }));
  const cutoff = valueText(analysis.as_of);
  const buckets = points.map((customers, index) => ({
    bucket: new Date(Date.parse(cutoff) + (index + 1) * 864000000).toISOString().slice(5, 10), customers,
  }));
  return <Panel title="Research Purchase Clock">
    <div className="clean-analysis-metrics">
      <Metric title="Customers with a median purchase window" value={count(numeric(timing.median_window_customers))} />
      <Metric title="Expected buyers in the first 30 days" value={count(points.slice(0, 3).reduce((sum, v) => sum + Number(v), 0))} />
    </div>
    <p>Calendar bars show expected first purchases in each 10-day interval. The survival curve shows the expected share still waiting.
      Cadence status uses a history-based delay heuristic. Individual windows are model quantiles.</p>
    <div className="clean-analysis-chart" role="img" aria-label="Expected purchase calendar by ten-day interval">
      <ResponsiveContainer><BarChart data={buckets}><XAxis dataKey="bucket" /><YAxis /><Tooltip /><Bar dataKey="customers" name="Expected first purchasers" fill="#5672a1" /></BarChart></ResponsiveContainer>
    </div>
    <div className="clean-analysis-chart" role="img" aria-label="Portfolio non-purchase survival curve">
      <ResponsiveContainer><LineChart data={[1, ...mean].map((v, i) => ({ day: i * 10, survival: Number(v) * 100 }))}>
        <XAxis dataKey="day" unit="d" /><YAxis domain={[0, 100]} unit="%" /><Tooltip /><Line type="stepAfter" dataKey="survival" name="Share still waiting" stroke="#6571c0" />
      </LineChart></ResponsiveContainer>
    </div>
    <div className="clean-analysis-chart" role="img" aria-label="Observed waiting time distribution">
      <ResponsiveContainer><BarChart data={waiting.map((customers, i) => ({ bucket: ['0–29d','30–59d','60–89d','90–179d','180+d'][i], customers }))}>
        <XAxis dataKey="bucket" /><YAxis /><Tooltip /><Bar dataKey="customers" fill="#518571" />
      </BarChart></ResponsiveContainer>
    </div>
    <div className="clean-analysis-chart" role="img" aria-label="Customers by personal cadence status">
      <ResponsiveContainer><BarChart data={delay}><XAxis dataKey="bucket" tick={{ fontSize: 11 }} /><YAxis /><Tooltip /><Bar dataKey="customers" fill="#9465b0" /></BarChart></ResponsiveContainer>
    </div>
    <h3>Upcoming purchase opportunities</h3>
    <p>Ordered by 30-day purchase probability. Select a customer to see their curve and observed history.</p>
    <ResearchCustomers id={id} cutoff={cutoff} timing />
  </Panel>;
}

function ResearchRevenueView({ id, analyses, health }: { id: string; analyses: Record<string, unknown>[]; health?: boolean }) {
  const supported = analyses.filter((row) => row.research_revenue).sort((a, b) => Number(a.horizon_days) - Number(b.horizon_days));
  const [horizon, setHorizon] = useState(60);
  const analysis = supported.find((row) => row.horizon_days === horizon) ?? supported[0];
  if (!analysis) return <p>Research revenue forecasts are unavailable. They require comparable gross purchase amounts and mature historical training and validation windows.</p>;
  const activeHorizon = Number(analysis.horizon_days);
  const revenue = record(analysis.research_revenue);
  const currency = valueText(revenue.currency);
  const cash = (value: unknown) => money(numeric(value)?.toString(), currency);
  const backtest = supported.map((row) => {
    const item = record(row.research_revenue);
    return { horizon: `${row.horizon_days} days`, actual: item.holdout_actual_revenue, forecast: item.holdout_predicted_revenue,
      actualTransactions: item.holdout_actual_transactions, forecastTransactions: item.holdout_predicted_transactions,
      nextOrder: item.expected_next_order_revenue, horizonRevenue: item.expected_total_revenue };
  });
  return <Panel title={health ? 'Chronological revenue backtest' : 'Research spending and revenue forecast'}>
    <label>Revenue horizon<select value={activeHorizon} onChange={(event) => setHorizon(Number(event.target.value))}>
      {supported.map((row) => <option key={Number(row.horizon_days)} value={Number(row.horizon_days)}>{valueText(row.horizon_days)} days</option>)}
    </select></label>
    {health ? <>
      <p>Held-out window starts {valueText(revenue.test_cutoff).slice(0, 10)}. Amounts in {currency}. Horizons overlap and should be read separately.</p>
      <div className="clean-analysis-chart" role="img" aria-label="Held-out actual versus predicted gross revenue">
        <ResponsiveContainer><BarChart data={backtest}><XAxis dataKey="horizon" /><YAxis width={75} /><Tooltip /><Legend />
          <Bar dataKey="actual" name="Actual gross revenue" fill="#518571" /><Bar dataKey="forecast" name="Forecast gross revenue" fill="#6571c0" />
        </BarChart></ResponsiveContainer>
      </div>
      <div className="clean-analysis-chart" role="img" aria-label="Held-out actual versus predicted transactions">
        <ResponsiveContainer><BarChart data={backtest}><XAxis dataKey="horizon" /><YAxis /><Tooltip /><Legend />
          <Bar dataKey="actualTransactions" name="Observed transactions" fill="#518571" />
          <Bar dataKey="forecastTransactions" name="Forecast transactions" fill="#6571c0" />
        </BarChart></ResponsiveContainer>
      </div>
      <p>Held-out transaction count {count(numeric(revenue.holdout_actual_transactions))}, forecast {count(numeric(revenue.holdout_predicted_transactions))}.</p>
      <div className="ci-table-wrap"><table><thead><tr><th>Model or target</th><th>Customers</th><th>MAE</th><th>RMSE</th><th>Middle 80% of held-out errors</th></tr></thead>
        <tbody>{Object.entries(record(revenue.metrics)).map(([name, raw]) => {
          const metric = record(raw);
          const fmt = ['transaction_count', 'raw_expected_transactions', 'final_expected_transactions'].includes(name) ? (v: unknown) => count(numeric(v)) : cash;
          return <tr key={name}><th>{label(name)}</th><td>{count(numeric(metric.customers))}</td>
            <td>{fmt(metric.mae)}</td><td>{fmt(metric.rmse)}</td>
            <td>{Array.isArray(metric.middle_80_percent_residuals) ? metric.middle_80_percent_residuals.map(fmt).join(' to ') : ''}</td></tr>;
        })}</tbody></table></div>
      <p>Errors are actual minus forecast across held-out customers. These ranges describe historical error dispersion.</p>
      {revenue.raw_cumulative != null && <p>Rows marked raw or final compare the horizon-specific forecasts with the cumulative adjustment on the same held-out customers.</p>}
      <h3>Customer backtest results</h3>
      <ResearchCustomers key={activeHorizon} id={id} cutoff={valueText(analysis.as_of)} horizon={activeHorizon} currency={currency} health />
    </> : <>
      <div className="clean-analysis-metrics">
        <Metric title="Expected purchasing customers" value={count(numeric(analysis.expected_purchasing_customers))} />
        <Metric title="Expected transactions" value={count(numeric(revenue.expected_transactions))} />
        <Metric title="Expected next-order revenue" value={cash(revenue.expected_next_order_revenue)} />
        <Metric title="Expected total horizon revenue" value={cash(revenue.expected_total_revenue)} />
      </div>
      {revenue.raw_cumulative != null && <p>Raw first-order revenue {cash(record(revenue.raw_cumulative).expected_next_order_revenue)}.
        {' '}The forecasts shown above reconcile cumulative estimates across horizons. The export includes both versions.</p>}
      <p>The next-order forecast counts each purchasing customer’s first order. Total horizon revenue includes all expected orders.
        Gross-spend quartiles compare observed spending within the same currency. Use the held-out errors in Forecasts &amp; Model Health when interpreting these estimates.</p>
      <div className="clean-analysis-chart" role="img" aria-label="Expected next-order and total horizon revenue">
        <ResponsiveContainer><BarChart data={backtest}><XAxis dataKey="horizon" /><YAxis width={75} /><Tooltip /><Legend />
          <Bar dataKey="nextOrder" name={`First orders (${currency})`} fill="#518571" />
          <Bar dataKey="horizonRevenue" name={`All orders (${currency})`} fill="#6571c0" />
        </BarChart></ResponsiveContainer>
      </div>
      <ResearchCustomers key={activeHorizon} id={id} cutoff={valueText(analysis.as_of)} horizon={activeHorizon} currency={currency} />
    </>}
  </Panel>;
}

function CustomerTimingAction({ timing, lastPurchase }: { timing: Record<string, unknown>; lastPurchase: unknown }) {
  const date = valueText(lastPurchase).slice(0, 10);
  if (timing.delay_status === 'Past personal cadence' && date && numeric(timing.regularized_cadence_days) != null) {
    return <p>Review this customer&rsquo;s account before outreach. Their last purchase was {date}, and they are past their observed purchase cadence.</p>;
  }
  const start = valueText(timing.median_start).slice(0, 10);
  const end = valueText(timing.median_end).slice(0, 10);
  if (timing.delay_status === 'Within personal cadence' && start && end) {
    return <p>Consider scheduling a reminder between {start} and {end}, the model&rsquo;s median purchase window for this customer.</p>;
  }
  return null;
}

function SavedCustomerDetail({ id, customer }: { id: string; customer: string }) {
  const profile = useGetPhase10Customer(id, customer, { query: { enabled: Boolean(customer), retry: false } });
  if (!customer) return null;
  if (profile.isLoading) return <p role="status">Loading customer profile…</p>;
  if (profile.isError) return <p role="alert">The saved customer profile could not be loaded.</p>;
  const summary = record(profile.data?.sections);
  const first = (value: unknown) => record(Array.isArray(value) ? value[0] : value);
  const stats = first(summary.statistics);
  const segment = first(summary.segmentation);
  const timing = record(stats.research_timing);
  const money60 = record(record(stats.research_revenue)['60']);
  const p60 = numeric(stats.probability_no_purchase);
  const currency = valueText(stats.value_currency);
  return <section aria-label="Saved customer profile">
    <h3>{customer}</h3>
    <dl className="clean-analysis-controls">
      {segment.segment != null && <div><dt>Segment ID</dt><dd>{valueText(segment.segment)}</dd></div>}
      {stats.historical_purchase_count != null && <div><dt>Observed purchases</dt><dd>{count(numeric(stats.historical_purchase_count))}</dd></div>}
      {stats.last_observed_purchase != null && <div><dt>Last purchase</dt><dd>{valueText(stats.last_observed_purchase)}</dd></div>}
      {p60 != null && <div><dt>60-day non-purchase risk</dt><dd>{percent(100 * p60)}</dd></div>}
      {timing.median_window != null && <div><dt>Median purchase window</dt><dd>{valueText(timing.median_window)}</dd></div>}
      {currency && money60.expected_total_revenue != null && <div><dt>60-day expected gross revenue</dt>
        <dd>{money(numeric(money60.expected_total_revenue)?.toString(), currency)}</dd></div>}
    </dl>
    <CustomerTimingAction timing={timing} lastPurchase={stats.last_observed_purchase} />
  </section>;
}

function UnassignedCustomers({ id, total }: { id: string; total: number }) {
  const customers = useQuery({
    queryKey: ['unassigned-segment-customers', id],
    staleTime: Infinity,
    retry: false,
    queryFn: async ({ signal }) => {
      const ids = new Set<string>();
      let continuation: string | undefined;
      do {
        const page = await pagePhase10Directory(id, { limit: 200, continuation }, { signal });
        for (const row of page.rows) {
          if (row.segment === null && typeof row.customer_id === 'string') ids.add(row.customer_id);
        }
        continuation = page.continuation ?? undefined;
      } while (continuation);
      if (ids.size !== total) throw new Error('Unassigned customer count did not reconcile');
      return [...ids];
    },
  });
  return <Panel title={`Unassigned customers (${count(total)})`}>
    {customers.isPending && <p role="status">Loading CustomerIDs…</p>}
    {customers.isError && <p role="alert">Unassigned CustomerIDs could not be loaded.</p>}
    {customers.data && <ul aria-label="Unassigned CustomerIDs">
      {customers.data.map((customer) => <li key={customer}>{customer}</li>)}
    </ul>}
  </Panel>;
}

function SegmentDirectory({ id, segments }: { id: string; segments: { id: string; segment: string }[] }) {
  const [draft, setDraft] = useState('');
  const [customer, setCustomer] = useState('');
  const [selectedCustomer, setSelectedCustomer] = useState('');
  const [segment, setSegment] = useState('');
  const [next, setNext] = useState<string>();
  const [exporting, setExporting] = useState(false);
  const [failed, setFailed] = useState(false);
  const load = (limit: number, continuation?: string, signal?: AbortSignal) => pagePhase10Section(id, 'segmentation', {
    limit, ...(customer ? { customer_id: customer } : {}), ...(segment ? { segment } : {}),
    ...(continuation ? { continuation } : {}),
  }, { signal });
  const assignments = useQuery({
    queryKey: ['segmentation-assignments', id, segment, customer, next],
    queryFn: async ({ signal }) => {
      let token = next;
      for (;;) {
        const page = await load(25, token, signal);
        if (page.rows.length || !page.continuation) return page;
        token = page.continuation;
      }
    }, retry: false,
  });
  const names = new Map(segments.map((item) => [item.id, item.segment]));
  const exportAssignments = async () => {
    setExporting(true);
    setFailed(false);
    try {
      const rows = [['CustomerID', 'SegmentID', 'Segment', 'AnalyticalResultID']];
      let token: string | undefined;
      do {
        const page = await load(200, token);
        for (const row of page.rows) {
          const key = valueText(row.segment);
          rows.push([valueText(row.customer_id), key, names.get(key) ?? key, id]);
        }
        token = page.continuation ?? undefined;
      } while (token);
      const escape = (value: string) => '"' + (/^[\s]*[=+\-@]/.test(value) ? "'" + value : value).replaceAll('"', '""') + '"';
      const blob = new Blob([rows.map((row) => row.map(escape).join(',')).join('\r\n')], { type: 'text/csv;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = segment || customer ? 'customer-segments-filtered.csv' : 'customer-segments-all.csv';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 0);
    } catch {
      setFailed(true);
    } finally {
      setExporting(false);
    }
  };
  return <Panel title="Customer segment assignments">
    <div className="clean-analysis-controls">
      <label>Segment<select value={segment} onChange={(event) => { setSegment(event.target.value); setNext(undefined); }}>
        <option value="">All segments</option>
        {segments.map((item) => <option key={item.id} value={item.id}>{item.segment}</option>)}
      </select></label>
      <form onSubmit={(event) => { event.preventDefault(); setCustomer(draft); setNext(undefined); }}>
        <label>Search by CustomerID<input value={draft} onChange={(event) => setDraft(event.target.value)} /></label>
        <button className="button secondary" type="submit">Search</button>
      </form>
      <button className="button secondary" type="button" disabled={exporting || !assignments.data?.rows.length}
        onClick={() => void exportAssignments()}>Export matching assignments</button>
    </div>
    {failed && <p role="alert">The segment export could not be downloaded.</p>}
    {assignments.isLoading && <p role="status">Loading customer segment assignments…</p>}
    {assignments.isError && <p role="alert">Customer segment assignments could not be loaded.</p>}
    {assignments.isSuccess && !assignments.data.rows.length && <p>No customer assignments match this view.</p>}
    {!!assignments.data?.rows.length && <div className="ci-table-wrap"><table><thead><tr><th>CustomerID</th><th>Segment</th></tr></thead>
      <tbody>{assignments.data.rows.map((row) => <tr key={valueText(row.customer_id)}>
        <th scope="row"><button type="button" className="intelligence-customer-link"
          onClick={() => setSelectedCustomer(valueText(row.customer_id))}>{valueText(row.customer_id)}</button></th><td>{names.get(valueText(row.segment)) ?? valueText(row.segment)}</td>
      </tr>)}</tbody></table></div>}
    <SavedCustomerDetail id={id} customer={selectedCustomer} />
    {next && <button className="button secondary" type="button" onClick={() => setNext(undefined)}>First page</button>}
    {assignments.data?.continuation && <button className="button secondary" type="button"
      onClick={() => setNext(assignments.data?.continuation ?? undefined)}>Next customers</button>}
  </Panel>;
}

function HypotheticalCampaign({ customers, currency }: { customers: number; currency?: string }) {
  const [assumptions, setAssumptions] = useState({
    population: String(customers), capacity: '', budget: '', contact: '', incentive: '',
    uplift: '', spend: '', margin: '',
  });
  const fields = [
    ['population', 'Target customers'], ['capacity', 'Campaign capacity'], ['budget', 'Campaign budget'],
    ['contact', 'Contact cost per customer'], ['incentive', 'Incentive cost per incremental buyer'],
    ['uplift', 'Incremental response uplift (%)'], ['spend', 'Expected gross spend per incremental buyer'],
    ['margin', 'Contribution margin (%)'],
  ] as const;
  const { population, capacity, budget, contact, incentive, uplift, spend, margin } =
    Object.fromEntries(fields.map(([key]) => [key, Number(assumptions[key])])) as Record<keyof typeof assumptions, number>;
  const rate = uplift / 100;
  const unitCost = contact + rate * incentive;
  const countTarget = Math.min(population, capacity, unitCost > 0 ? Math.floor(budget / unitCost) : Infinity);
  const valid = !!currency && fields.every(([key]) => assumptions[key].trim() !== '' && Number.isFinite(Number(assumptions[key]))
    && Number(assumptions[key]) >= 0) && Number.isInteger(population) && Number.isInteger(capacity)
    && population <= customers && uplift <= 100 && margin <= 100 && countTarget > 0;
  const incremental = countTarget * rate;
  const gross = incremental * spend;
  const contribution = gross * margin / 100;
  const cost = countTarget * unitCost;
  const net = contribution - cost;
  const marginalContribution = spend * margin / 100 - incentive;
  const breakEven = marginalContribution > 0 ? contact / marginalContribution : null;
  const cash = (value: number) => money(String(value), currency ?? '');
  return <Panel title="Hypothetical campaign economics">
    <p>Enter assumptions in {currency || 'one comparable currency'}. Incentives are charged to incremental buyers. Uplift is an assumption about intervention response.</p>
    {!currency ? <p>A campaign forecast requires comparable spending in one currency.</p> : <>
      <div className="clean-analysis-controls campaign-assumptions">{fields.map(([key, title]) =>
        <label key={key}>{title}<input type="number" min={0} value={assumptions[key]}
          onChange={(event) => setAssumptions({ ...assumptions, [key]: event.target.value })}
          step={key === 'population' || key === 'capacity' ? 1 : 'any'} /></label>)}</div>
      {valid ? <div className="clean-analysis-metrics">
        <Metric title="Customers contacted" value={count(countTarget)} />
        <Metric title="Expected incremental buyers" value={count(incremental)} />
        <Metric title="Expected incremental gross revenue" value={cash(gross)} />
        <Metric title="Campaign cost" value={cash(cost)} />
        <Metric title="Incremental contribution" value={cash(contribution)} />
        <Metric title="Net benefit" value={cash(net)} />
        <Metric title="ROI" value={cost > 0 ? percent(100 * net / cost) : 'Unavailable at zero cost'} />
        <Metric title="Break-even uplift" value={breakEven == null || breakEven > 1 ? 'Unreachable under these assumptions' : percent(breakEven * 100)} />
      </div> : <p>Enter valid assumptions and a budget and capacity that allow at least one contact. The target population cannot exceed {count(customers)} scored customers.</p>}
    </>}
  </Panel>;
}

function PurchaseClockView({ id, summary }: { id: string; summary: Record<string, unknown> }) {
  const [insufficient, setInsufficient] = useState(false);
  const [continuation, setContinuation] = useState<string>();
  const [customer, setCustomer] = useState('');
  const records = useQuery({
    queryKey: ['purchase-clock-records', id, insufficient, continuation],
    queryFn: () => pagePhase10Section(id, 'statistics', {
      rank_by: insufficient ? 'clock_insufficient' : 'clock_eligible', limit: 25,
      ...(continuation ? { continuation } : {}),
    }),
    enabled: Boolean(summary.as_of), retry: false,
  });
  const counts = Object.entries(record(summary.counts)).map(([status, customers]) => ({ status, customers }));
  const selected = records.data?.rows.find((row) => row.customer_id === customer);
  if (!summary.as_of) return <p>Re-analyze a complete purchase history to build this timing view.</p>;
  return <>
    <p>Observed cadence through {valueText(summary.as_of).slice(0, 10)}. Personal cadence requires three completed intervals.</p>
    <div className="clean-analysis-metrics">{counts.map((row) => <Metric key={row.status} title={row.status} value={count(numeric(row.customers))} />)}</div>
    <div className="clean-analysis-chart" role="img" aria-label="Customer counts by observed purchase timing status">
      <ResponsiveContainer><BarChart data={counts} accessibilityLayer>
        <XAxis dataKey="status" tick={{ fontSize: 11 }} /><YAxis allowDecimals={false} label={{ value: 'Customers', angle: -90, position: 'insideLeft' }} />
        <Tooltip /><Bar dataKey="customers" name="Customers" fill="#526b91" isAnimationActive={false} />
      </BarChart></ResponsiveContainer>
    </div>
    <p className="intelligence-note">The cadence date adds the median completed gap to the last purchase. The empirical next-purchase estimate uses only intervals longer than the current wait and requires at least three such intervals. Neither date guarantees a purchase.</p>
    <label>History group<select value={insufficient ? 'insufficient' : 'eligible'} onChange={(event) => {
      setInsufficient(event.target.value === 'insufficient'); setContinuation(undefined); setCustomer('');
    }}>
      <option value="eligible">Customers with personal cadence</option><option value="insufficient">Insufficient personal history</option>
    </select></label>
    {records.isError && <p role="alert">Customer timing records could not be loaded.</p>}
    {records.isLoading && <p role="status">Loading customer timing records…</p>}
    {records.data && <div className="ci-table-wrap"><table>
      <thead><tr><th>CustomerID</th><th>Status</th><th>Completed intervals</th><th>Waiting days</th><th>Cadence date</th><th>Days past cadence</th><th>Empirical next-purchase date</th></tr></thead>
      <tbody>{records.data.rows.map((row) => <tr key={valueText(row.customer_id)}>
        <th scope="row"><button type="button" className="intelligence-customer-link" onClick={() => setCustomer(valueText(row.customer_id))}>{valueText(row.customer_id)}</button></th>
        <td>{valueText(row.status)}</td><td>{count(numeric(row.completed_intervals))}</td>
        <td>{count(numeric(row.waiting_days))}</td><td>{valueText(row.cadence_reference_date).slice(0, 10)}</td>
        <td>{row.days_overdue == null ? '' : count(Math.max(0, Number(row.days_overdue)))}</td>
        <td>{valueText(row.conditional_median_date).slice(0, 10)}</td>
      </tr>)}</tbody>
    </table></div>}
    {selected && <section aria-label="Recent observed purchases"><h3>{customer} — recent purchases</h3>
      <ol>{(Array.isArray(selected.recent_purchases) ? selected.recent_purchases : []).map((purchase) =>
        <li key={valueText(purchase)}>{valueText(purchase).slice(0, 10)}</li>)}</ol></section>}
    {records.data?.continuation && <button type="button" className="button secondary" onClick={() => {
      setContinuation(records.data?.continuation ?? undefined); setCustomer('');
    }}>Next customers</button>}
  </>;
}

function FirstPurchaseOpportunities({ id, total }: { id: string; total: number | undefined }) {
  const [continuation, setContinuation] = useState<string>();
  const data = useQuery({
    queryKey: ['first-purchase-opportunities', id, continuation],
    queryFn: () => pagePhase10Section(id, 'statistics', {
      rank_by: 'first_purchase', limit: 25, ...(continuation ? { continuation } : {}),
    }),
    enabled: Boolean(total), retry: false,
  });
  if (!total) return null;
  return <Panel title="First-to-second purchase opportunities">
    <p><strong>{count(total)}</strong> customers made one observed purchase. Start with the most recent buyers when reviewing onboarding or follow-up.</p>
    {data.isError && <p role="alert">The first-purchase list could not be loaded.</p>}
    {data.data && <div className="ci-table-wrap"><table>
      <thead><tr><th>CustomerID</th><th>Last observed purchase</th><th>Why review</th><th>Suggested action</th></tr></thead>
      <tbody>{data.data.rows.map((row) => <tr key={valueText(row.customer_id)}>
        <th scope="row">{valueText(row.customer_id)}</th><td>{valueText(row.last_purchase).slice(0, 10)}</td>
        <td>One observed purchase</td><td>Review onboarding or a second-purchase follow-up.</td>
      </tr>)}</tbody>
    </table></div>}
    {data.data?.continuation && <button type="button" className="button secondary" onClick={() => setContinuation(data.data?.continuation ?? undefined)}>Next first-time buyers</button>}
  </Panel>;
}

function BehaviourView({ id, sections }: { id: string; sections: Set<string> }) {
  const behavior = useGetPhase10Section(id, 'behavior', { query: { enabled: sections.has('behavior') } });
  const functional = useGetPhase10Section(id, 'functional', { query: { enabled: sections.has('functional') } });
  const lifecycle = useGetPhase10Section(id, 'lifecycle', { query: { enabled: sections.has('lifecycle') } });
  const trajectories = useGetPhase10Section(id, 'trajectories', { query: { enabled: sections.has('trajectories') } });
  const [continuation, setContinuation] = useState<string>();
  const records = useQuery({
    queryKey: ['behaviour-customers', id, continuation],
    queryFn: () => pagePhase10Section(id, 'behavior', { limit: 25, ...(continuation ? { continuation } : {}) }),
    enabled: sections.has('behavior'), retry: false,
  });
  const directions: Record<string, string> = { improvement: 'Improving', deterioration: 'Deteriorating', no_material_change: 'Stable', insufficient: 'Insufficient history', mixed: 'Mixed signals' };
  const groups = Object.entries(record(behavior.data?.counts));
  return <>
    {groups.length > 0 && <Panel title="How is engagement changing?">
      <div className="clean-analysis-metrics">{groups.map(([direction, total]) =>
        <Metric key={direction} title={directions[direction] ?? label(direction)} value={count(numeric(total))} />)}</div>
      {numeric(record(behavior.data?.counts).deterioration) != null &&
        <p className="intelligence-note">{count(numeric(record(behavior.data?.counts).deterioration))} customers showed deteriorating engagement across the saved comparison windows. Review these customers before selecting a follow-up.</p>}
    </Panel>}
    {records.data?.rows.length ? <Panel title="Customer behaviour changes"><div className="ci-table-wrap"><table>
      <thead><tr><th>CustomerID</th><th>Observed direction</th><th>Daily purchase-rate change</th><th>Suggested review</th></tr></thead>
      <tbody>{records.data.rows.map((row) => <tr key={valueText(row.customer_id)}>
        <th scope="row">{valueText(row.customer_id)}</th><td>{directions[valueText(row.direction)] ?? valueText(row.direction)}</td>
        <td>{numeric(row.rate_change)?.toFixed(3)}</td>
        <td>{row.direction === 'deterioration' ? 'Check for reduced engagement before contacting.' : ''}</td>
      </tr>)}</tbody>
    </table></div>{records.data.continuation && <button type="button" className="button secondary" onClick={() => setContinuation(records.data?.continuation ?? undefined)}>Next customers</button>}</Panel> : null}
    {lifecycle.data && <Panel title="Lifecycle movement"><SavedAnalyticsView view="customer-lifecycle" payload={record(lifecycle.data)} /></Panel>}
    {trajectories.data && <Panel title="Purchase trajectories"><SavedAnalyticsView view="customer-trajectories" payload={record(trajectories.data)} /></Panel>}
    {functional.data && <Panel title="Trajectory groups and shapes">
      <SavedAnalyticsView view="trajectory-clustering" payload={record(functional.data)} />
      <SavedAnalyticsView view="functional-data-analysis" payload={record(functional.data)} />
    </Panel>}
    {!['behavior', 'functional', 'lifecycle', 'trajectories'].some((section) => sections.has(section)) &&
      <p>No behavioural sections were saved. Review the observation coverage and history in Detailed Insights.</p>}
  </>;
}

const forecastLabels: Record<string, string> = {
  purchase_probability: 'Chance of a purchase',
  conditional_spending: 'Expected spend if they purchase',
  unconditional_revenue: 'Expected revenue',
  purchase_window: 'Expected purchase window',
  median_purchase_date: 'Median purchase date',
};

function Predictions({ id, scopes }: { id: string; scopes: Phase10OutputAvailability[] }) {
  const [selectedCustomer, setSelectedCustomer] = useState('');
  const [customerDraft, setCustomerDraft] = useState<string | null>(null);
  const groups = [...new Map(scopes.map((scope) => [`${scope.output}:${scope.currency ?? ''}`, scope])).values()];
  const [selectedScope, setSelectedScope] = useState(() => {
    const probability = groups.findIndex((group) => group.output === 'purchase_probability');
    return probability >= 0 ? probability : Math.max(0, groups.findIndex((group) => group.currency));
  });
  const scope = groups[selectedScope] ?? groups[0];
  const directory = useQuery({
    queryKey: ['clean-analysis-forecast-directory', id],
    queryFn: () => pagePhase10Directory(id, { limit: 25, forecast_available: true }),
    enabled: Boolean(scope), retry: false,
  });
  const ids = (directory.data?.rows ?? []).flatMap((row) => typeof row.customer_id === 'string' ? [row.customer_id] : []);
  const customer = selectedCustomer || ids[0] || '';
  const horizons = scopes.filter((item) => item.output === scope.output && item.currency === scope.currency)
    .map((item) => item.horizon_days!).sort((a, b) => a - b);
  const forecasts = useQueries({
    queries: horizons.map((horizon) => ({
      queryKey: ['clean-analysis-forecast-values', id, scope.output, horizon, scope.currency, customer],
      queryFn: () => pagePhase10Forecasts(id, {
        customer_ids: [customer], output: scope.output, horizon_days: horizon,
        ...(scope.currency ? { currency: scope.currency } : {}),
      }),
      enabled: Boolean(customer), retry: false,
    })),
  });
  const values = forecasts.map((query, index) => {
    const raw = query.data?.rows.find((row) => row.customer_id === customer)?.value;
    const value = scope.output === 'purchase_probability' && typeof raw === 'number' ? raw * 100
      : scope.currency && typeof raw === 'string' && Number.isFinite(Number(raw)) ? Number(raw) : null;
    return { horizon: horizons[index], value, text: value === null ? valueText(raw) : '' };
  });
  const predictionLabel = forecastLabels[scope.output] ?? label(scope.output);
  const formatValue = (value: number) => scope.currency ? money(String(value), scope.currency) : percent(value);
  return <>
    <div className="clean-analysis-controls">
      <label>Prediction<select value={selectedScope} onChange={(event) => setSelectedScope(Number(event.target.value))}>
        {groups.map((item, i) => <option key={i} value={i}>{forecastLabels[item.output] ?? label(item.output)}{item.currency ? ` (${item.currency})` : ''}</option>)}
      </select></label>
      <form onSubmit={(event) => { event.preventDefault(); setSelectedCustomer(customerDraft?.trim() ?? customer); }}>
        <label>Customer ID<input list="clean-analysis-customers" value={customerDraft ?? customer}
          onChange={(event) => setCustomerDraft(event.target.value)} /></label>
        <button type="submit" className="button secondary">Show</button>
      </form>
      <datalist id="clean-analysis-customers">{ids.map((key) => <option key={key} value={key} />)}</datalist>
    </div>
    {values.length === 1 && values[0].value !== null && <Metric title={`${values[0].horizon} days ahead`} value={formatValue(values[0].value)} />}
    {values.some((item) => item.value !== null) && <div className="clean-analysis-chart" role="img" aria-label={predictionLabel + ' by days ahead'}>
      <ResponsiveContainer><LineChart data={values} accessibilityLayer>
        <CartesianGrid strokeDasharray="3 3" vertical={false} />
        <XAxis dataKey="horizon" type="number" domain={['dataMin', 'dataMax']} tickFormatter={(day) => `${day} days`} />
        <YAxis width={76} domain={scope.output === 'purchase_probability' ? [0, 100] : [0, 'auto']} tickFormatter={formatValue} />
        <Tooltip labelFormatter={(day) => `${day} days ahead`} formatter={(value: number) => formatValue(value)} />
        <Line dataKey="value" name={predictionLabel} stroke="#526b91" strokeWidth={2} connectNulls={false} dot={{ r: 5 }} />
      </LineChart></ResponsiveContainer>
    </div>}
    {values.some((item) => item.text) && <div className="clean-analysis-metrics">
      {values.filter((item) => item.text).map((item) => <Metric key={item.horizon} title={`${item.horizon} days ahead`} value={item.text} />)}
    </div>}
    {forecasts.some((query) => query.isError) && <p role="alert">Some saved predictions could not be loaded.</p>}
    {customer && forecasts.every((query) => query.isSuccess) && values.every((item) => item.value === null && !item.text) &&
      <p>No saved prediction for this customer.</p>}
  </>;
}

function RevenueChart({ currencies, months }: {
  currencies: string[];
  months: { month: string; by_currency: { currency: string; gross_purchase_revenue: string | null }[] }[];
}) {
  const [selected, setSelected] = useState(currencies[0]);
  const currency = currencies.includes(selected) ? selected : currencies[0];
  const values = months.map((month) => {
    const gross = month.by_currency.find((row) => row.currency === currency)?.gross_purchase_revenue;
    return { month: month.month, gross: gross == null || !Number.isFinite(Number(gross)) ? null : Number(gross) };
  });
  return <>
    {currencies.length > 1 && <label>Currency<select value={currency} onChange={(event) => setSelected(event.target.value)}>
      {currencies.map((item) => <option key={item}>{item}</option>)}
    </select></label>}
    {values.some((item) => item.gross !== null) && <div className="clean-analysis-chart" role="img" aria-label={`Monthly gross revenue in ${currency}`}>
      <ResponsiveContainer><BarChart data={values} accessibilityLayer>
        <CartesianGrid strokeDasharray="3 3" vertical={false} />
        <XAxis dataKey="month" minTickGap={24} />
        <YAxis width={76} tickFormatter={(value) => count(value)} />
        <Tooltip formatter={(value: number) => money(String(value), currency)} />
        <Bar dataKey="gross" name={`Gross revenue (${currency})`} fill="#587f69" radius={[3, 3, 0, 0]} />
      </BarChart></ResponsiveContainer>
    </div>}
  </>;
}

export default function CleanCustomerDashboard() {
  const [search, setSearch] = useSearchParams();
  const { hash } = useLocation();
  const { view } = useParams();
  const titles: Record<string, string> = {
    segmentation: 'Customer Segmentation', growth: 'Customer Growth', risk: 'Retention Intelligence',
    clock: 'Personalized Purchase Clock', revenue: 'Revenue Intelligence', forecasts: 'Forecasts & Model Health',
    actions: 'Business Action Centre', behavior: 'Behavioural Analysis',
  };
  const pageTitle = view ? titles[view] : undefined;
  const show = (...sections: string[]) => !pageTitle || sections.includes(view ?? '');
  const queryClient = useQueryClient();
  const results = useListPhase10Results();
  const rawResults: unknown[] = Array.isArray(results.data?.results) ? results.data.results : [];
  const options = rawResults.flatMap((item) => {
    const entry = record(item);
    return typeof entry.id === 'string' ? [{ id: entry.id, date: valueText(entry.created_at ?? entry.cutoff) }] : [];
  });
  const id = search.get('result') || options[0]?.id || '';
  const summary = useGetPhase10Result(id, { query: { enabled: Boolean(id), retry: false } });
  const sections = new Set(summary.data?.sections.filter((section) => delivered.has(section.state)).map((section) => section.module));
  const statistics = useGetPhase10Section(id, 'statistics', { query: { enabled: sections.has('statistics'), retry: false } });
  const segmentation = useGetPhase10Section(id, 'segmentation', { query: { enabled: sections.has('segmentation'), retry: false } });
  const stats = statistics.data;
  const historicalRisk = record(stats?.historical_purchase_risk);
  const riskHorizons = Array.isArray(stats?.additional_purchase_risk_horizons) ? stats.additional_purchase_risk_horizons.map(record) : [];
  const savedCohorts: unknown[] = Array.isArray(stats?.observed_repeat_cohorts) ? stats.observed_repeat_cohorts : [];
  const repeatCohorts = savedCohorts.flatMap((value) => {
    const row = record(value);
    const eligible = numeric(row.eligible_customers);
    const returning = numeric(row.returning_customers);
    return eligible && returning !== undefined && typeof row.first_observed_month === 'string'
      ? [{ month: row.first_observed_month, returnRate: 100 * returning / eligible, eligible, returning }] : [];
  });
  const kpis = stats?.business_kpis;
  const monetary = stats?.monetary_kpis?.by_currency.filter((item) => item.status !== 'unavailable') ?? [];
  const observations = Array.from(new Set([
    ...(stats?.business_observations ?? []), ...(segmentation.data?.business_observations ?? []),
  ].filter((item) => !['repeat-purchase-rate', 'monetary-analysis-unavailable'].includes(item.id)).map((item) => item.statement))).slice(0, 3);
  const forecasts = (summary.data?.availability ?? []).filter((item) =>
    item.section === 'forecasts' && delivered.has(item.state) && Boolean(item.horizon_days) && (item.delivered ?? 0) > 0);
  const frequency = Object.entries(record(stats?.frequency_histogram));
  const frequentBuyers = frequency.length ? frequency.reduce((total, [purchases, customers]) =>
    total + (Number(purchases) >= 3 ? numeric(customers) ?? 0 : 0), 0) : null;
  const contribution = segmentation.data?.revenue_contribution;
  const revenueBySegment = new Map(contribution?.segments.map((row) => [row.segment_id, row]));
  const profileRows: unknown[] = Array.isArray(segmentation.data?.profiles) ? segmentation.data.profiles : [];
  const segmentNames = new Map(profileRows.map((item) => {
    const profile = record(item);
    return [valueText(profile.segment), valueText(profile.label)];
  }));
  const sizes = Object.entries(record(segmentation.data?.sizes)).flatMap(([id, value], index) =>
    typeof value === 'number' ? [{
      id, segment: segmentNames.get(id) || revenueBySegment.get(id)?.label || `Segment ${index + 1}`, customers: value,
    }] : []);
  const profiles = profileRows.flatMap((item) => {
    const row = record(item);
    const [recency, frequency] = Array.isArray(row.center) ? row.center.map(numeric) : [];
    return typeof row.segment === 'string' && recency != null && frequency != null
      ? [{ segment: row.segment, recency, frequency }] : [];
  });
  const engagedSegment = [...profiles].sort((a, b) => b.frequency - a.frequency || a.recency - b.recency)[0];
  const engagedSegmentName = sizes.find((item) => item.id === engagedSegment?.segment)?.segment;
  const assignedTotal = sizes.reduce((sum, item) => sum + item.customers, 0);
  const segmentComparison = sizes.map((item) => ({
    ...item,
    share: assignedTotal ? 100 * item.customers / assignedTotal : 0,
    revenueShare: revenueBySegment.get(item.id)?.revenue_contribution_percentage ?? null,
    gross: revenueBySegment.get(item.id)?.gross_purchase_revenue,
    profile: profiles.find((profile) => profile.segment === item.id),
  }));
  const highestMeasuredRevenue = [...segmentComparison].filter((item) => item.revenueShare != null)
    .sort((a, b) => (b.revenueShare ?? 0) - (a.revenueShare ?? 0))[0];
  const latestCohort = repeatCohorts.at(-1);
  const months = (stats?.monthly_customer_trends ?? []).map((month) => ({
    month: month.coverage_status === 'complete' ? month.month : `${month.month}*`,
    coverage: month.coverage_status,
    newCustomers: month.status === 'unavailable' ? null : month.newly_observed_customers,
    active: month.status === 'unavailable' ? null : month.active_customers,
    returning: month.status === 'unavailable' ? null : month.returning_customers,
  }));
  const observation = kpis?.observation;
  const openResult = (resultId: string) => {
    if (resultId === id) return;
    void queryClient.invalidateQueries({ queryKey: getListPhase10ResultsQueryKey() });
    setSearch({ result: resultId });
  };
  useEffect(() => {
    if (hash && stats) document.getElementById(hash.slice(1))?.scrollIntoView({ block: 'start' });
  }, [hash, stats, segmentation.data]);

  return <div className={`clean-analysis intelligence-dashboard${pageTitle ? ' intelligence-dedicated' : ''}`}>
    <div className="clean-analysis-heading">
      <div><h1>{pageTitle ?? 'Customer Intelligence Dashboard'}</h1>{!pageTitle && <p>Customer segments, purchase risk, and business performance</p>}</div>
      <div className="intelligence-header-actions">
        {observation?.start && <span className="intelligence-period"><CalendarRange size={16} aria-hidden="true" />
          {observation.start.slice(0, 10)} to {observation.end_exclusive.slice(0, 10)}
          <small>Exclusive end</small></span>}
        {summary.data && <Reanalyze key={id} id={id} onResult={openResult} />}
      </div>
    </div>
    {summary.data && !pageTitle && <Link className="intelligence-report-link" to={`/advanced-results?result=${encodeURIComponent(id)}`}>Detailed insights and reports</Link>}
    {options.length > 1 && <label>Saved analysis<select value={id}
      onChange={(event) => setSearch({ result: event.target.value })}>
      {!options.some((option) => option.id === id) && <option value={id}>Current analysis</option>}
      {options.map((option, i) => <option value={option.id} key={option.id}>
        {option.date ? new Date(option.date).toLocaleString() : `Analysis ${i + 1}`}
      </option>)}
    </select></label>}
    {results.isLoading || summary.isLoading ? <p role="status">Loading analysis…</p> :
      results.isError || summary.isError || statistics.isError ? <p role="alert">Could not load this analysis.</p> :
        !id ? <Link className="button" to="/upload">Upload data</Link> : <>
          {show('overview') && <div className="clean-analysis-metrics intelligence-kpis" id="overview">
            <Metric title="Customers" value={count(kpis?.unique_customers ?? numeric(stats?.customers))} />
            <Metric title="Purchases" value={count(kpis?.completed_purchases ?? numeric(stats?.verified_purchases))} />
            <Metric title="Repeat purchase rate" value={kpis?.repeat_purchase_rate.value == null ? '' : percent(kpis.repeat_purchase_rate.value * 100)} />
            {monetary.length ? monetary.map((item) =>
              <Metric key={item.currency} title={`Gross revenue (${item.currency})`} value={money(item.gross_purchase_revenue, item.currency)} />)
              : null}
            {monetary.length === 1 && monetary[0].average_transaction_value != null &&
              <Metric title="Average order value" value={money(monetary[0].average_transaction_value, monetary[0].currency)} />}
          </div>}
          {view === 'segmentation' && sizes.length > 0 && <div className="intelligence-panel">
            <SegmentDirectory key={id} id={id} segments={sizes} />
          </div>}
          {view === 'segmentation' && typeof segmentation.data?.unassigned === 'number' && segmentation.data.unassigned > 0 &&
            <div className="intelligence-panel"><UnassignedCustomers id={id} total={segmentation.data.unassigned} /></div>}
          {view === 'segmentation' && segmentComparison.length > 0 && <div className="intelligence-panel">
            <Panel title="Segment profiles and commercial contribution">
              <div className="clean-analysis-chart" role="img" aria-label="Segment share of assigned customers compared with measured gross revenue share">
                <ResponsiveContainer><BarChart data={segmentComparison} accessibilityLayer>
                  <XAxis dataKey="segment" /><YAxis domain={[0, 100]} tickFormatter={percent} /><Tooltip formatter={(value: number) => percent(value)} /><Legend />
                  <Bar dataKey="share" name="Share of assigned customers" fill="#3072eb" isAnimationActive={false} />
                  <Bar dataKey="revenueShare" name="Share of measured gross revenue" fill="#8153df" isAnimationActive={false} />
                </BarChart></ResponsiveContainer>
              </div>
              {highestMeasuredRevenue && <p className="intelligence-note">{highestMeasuredRevenue.segment} accounts for {percent(highestMeasuredRevenue.share)} of assigned customers and {percent(highestMeasuredRevenue.revenueShare)} of measured gross revenue. Review this segment when prioritizing existing customer relationships.</p>}
              <div className="ci-table-wrap"><table>
                <thead><tr><th>Segment</th><th>Assigned customers</th><th>Fitted recency (days)</th><th>Fitted purchase count</th><th>Measured gross</th><th>Revenue share</th></tr></thead>
                <tbody>{segmentComparison.map((item) => <tr key={item.id}><th scope="row">{item.segment}</th><td>{count(item.customers)}</td>
                  <td>{count(item.profile?.recency)}</td><td>{count(item.profile?.frequency)}</td>
                  <td>{contribution?.currency ? money(item.gross, contribution.currency) : ''}</td><td>{percent(item.revenueShare)}</td>
                </tr>)}</tbody>
              </table></div>
            </Panel>
          </div>}
          {show('segmentation') && <div className="intelligence-panel intelligence-segmentation" id="segmentation">
            <Panel title="Customer Segmentation">
              {sizes.length ? <><Segments sizes={sizes} profiles={profiles} />
                {typeof segmentation.data?.assigned === 'number' && typeof segmentation.data?.population === 'number' &&
                  <p className="intelligence-note">{count(segmentation.data.assigned)} of {count(segmentation.data.population)} customers assigned</p>}
                {engagedSegment && engagedSegmentName && <p className="intelligence-note">
                  {engagedSegmentName} had the highest fitted purchase frequency ({count(engagedSegment.frequency)}),
                  with a fitted recency of {count(engagedSegment.recency)} days. Review this group for repeat-purchase and loyalty opportunities.
                </p>}</>
                : <p className="intelligence-note">No segment assignments were saved for this run.</p>}
            </Panel>
          </div>}
          {view === 'clock' && <div className="intelligence-panel"><ResearchTimingView key={id} id={id} analysis={historicalRisk} /></div>}
          {view === 'revenue' && <div className="intelligence-panel"><ResearchRevenueView key={id} id={id} analyses={[historicalRisk, ...riskHorizons]} /></div>}
          {view === 'forecasts' && <div className="intelligence-panel"><ResearchRevenueView key={id} id={id} analyses={[historicalRisk, ...riskHorizons]} health /></div>}
          {view === 'clock' && <div className="intelligence-panel"><Panel title="Customer timing and overdue status">
            <PurchaseClockView key={id} id={id} summary={record(stats?.observed_clock)} />
          </Panel></div>}
          {view === 'behavior' && <div className="intelligence-panel intelligence-behaviour"><BehaviourView key={id} id={id} sections={sections} /></div>}
          {show('risk', 'forecasts', 'actions') && <div className="intelligence-panel intelligence-risk" id="risk">
            <Panel title={view === 'clock' ? 'Observed purchase cadence' : view === 'actions' ? 'Customers to review for re-engagement' : 'Retention & Purchase Risk'}>
              {historicalRisk.status ? <HistoricalPurchaseRisk key={`${id}:${view ?? ''}`} id={id} showProvenance={view === 'risk'}
                createdAt={valueText(record(summary.data).created_at) || options.find((option) => option.id === id)?.date}
                observationStart={observation?.start ?? undefined} observationEnd={observation?.end_exclusive ?? undefined}
                sourceFiles={Array.isArray(record(summary.data).source_files) ? (record(summary.data).source_files as unknown[]).map(valueText) : undefined}
                result={historicalRisk} additional={riskHorizons} mode={view === 'forecasts' || view === 'actions' ? view : 'risk'}
                initialRanking={view === 'actions' ? monetary.length ? 'value_priority' : 'engagement_priority' : ''} /> :
                summary.data && <p>No approved forecasts were saved for this run.</p>}
            </Panel>
          </div>}
          {view === 'actions' && <div className="intelligence-panel"><HypotheticalCampaign key={id}
            customers={numeric(historicalRisk.scored_customers) ?? 0}
            currency={monetary.length === 1 ? monetary[0].currency : undefined} /></div>}
          {view === 'actions' && <div className="intelligence-panel"><Panel title="Campaign planning">
            <Link className="button secondary" to={`/advanced-results?result=${encodeURIComponent(id)}&section=retention-planning`}>Open saved campaign scenarios</Link>
          </Panel></div>}
          {view === 'actions' && <div className="intelligence-panel"><FirstPurchaseOpportunities key={id}
            id={id} total={numeric(record(stats?.observed_clock).first_purchase_customers)} /></div>}
          {show('growth') && <div className="intelligence-panel intelligence-growth" id="growth">
          {months.some((month) => month.active != null || month.returning != null) ? <Panel title="Customer Growth & Retention">
            <div className="clean-analysis-chart" role="img" aria-label="Active and returning customers by month">
              <ResponsiveContainer><LineChart data={months} accessibilityLayer>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="month" minTickGap={24} /><YAxis allowDecimals={false} width={56} />
                <Tooltip /><Legend />
                <Line dataKey="active" name="Active customers" stroke="#3072eb" strokeWidth={2} connectNulls={false} isAnimationActive={false} />
                <Line dataKey="returning" name="Returning customers" stroke="#8153df" strokeWidth={2} connectNulls={false} isAnimationActive={false} />
                {view === 'growth' && <Line dataKey="newCustomers" name="Newly observed customers" stroke="#167d68" strokeWidth={2} connectNulls={false} isAnimationActive={false} />}
              </LineChart></ResponsiveContainer>
            </div>
            {months.some((month) => month.coverage !== 'complete') && <p className="intelligence-note">* Partial or unverified month. Its count is shown for the observed portion. Compare complete months when assessing growth.</p>}
          </Panel> : <Panel title="Customer Growth"><p className="intelligence-note">Monthly trends are unavailable for this run.</p></Panel>}
          </div>}
          {show('growth') && <div className="intelligence-panel intelligence-cohorts">
          {repeatCohorts.length > 0 && <Panel title="Do newly observed buyers return within 30 days?">
            <div className="clean-analysis-chart" role="img" aria-label="30-day first-to-second purchase conversion by month">
              <ResponsiveContainer><BarChart data={repeatCohorts} accessibilityLayer>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="month" minTickGap={24} /><YAxis domain={[0, 100]} width={56} tickFormatter={percent} />
                <Tooltip formatter={(value: number) => percent(value)} />
                <Bar dataKey="returnRate" name="Returned within 30 days" fill="#587f69" radius={[3, 3, 0, 0]} isAnimationActive={false} />
              </BarChart></ResponsiveContainer>
            </div>
            {latestCohort && <p className="intelligence-note">In the latest cohort with full follow-up ({latestCohort.month}),
              {count(latestCohort.returning)} of {count(latestCohort.eligible)} buyers ({percent(latestCohort.returnRate)}) purchased again within 30 days. Use this cohort as a starting point when reviewing first-purchase follow-up.</p>}
          </Panel>}
          </div>}
          {show('revenue') && <div className="intelligence-panel intelligence-revenue" id="revenue"><Panel title="Revenue Intelligence">
            {!monetary.length && stats?.monetary_kpis?.unavailable_reason && <p>{stats.monetary_kpis.unavailable_reason}</p>}
            {monetary.length > 0 && <RevenueChart key={id} currencies={monetary.map((item) => item.currency)} months={stats?.monthly_revenue_trends ?? []} />}
          </Panel></div>}
          {view === 'revenue' && monetary.length > 0 && <div className="intelligence-panel">
            <Panel title="Revenue drivers by month and currency">
              <div className="clean-analysis-metrics">{monetary.flatMap((item) => [
                <Metric key={`total-${item.currency}`} title={`Observed gross (${item.currency})`} value={money(item.gross_purchase_revenue, item.currency)} />,
                <Metric key={`aov-${item.currency}`} title={`Average measured order (${item.currency})`} value={money(item.average_transaction_value, item.currency)} />,
              ])}</div>
              <p className="intelligence-note">Gross is measured purchase value in each currency. Average measured order value divides that gross by purchases with monetary values. Partial months are excluded from month-over-month comparisons.</p>
              <div className="ci-table-wrap"><table>
                <thead><tr><th>Month</th><th>Coverage</th><th>Currency</th><th>Measured purchases</th><th>Gross revenue</th><th>Average measured order</th><th>Comparable growth</th></tr></thead>
                <tbody>{(stats?.monthly_revenue_trends ?? []).flatMap((month) => month.by_currency.map((item) => <tr key={`${month.month}-${item.currency}`}>
                  <th scope="row">{month.month}</th><td>{label(month.coverage_status)}</td><td>{item.currency}</td>
                  <td>{count(item.monetary_purchase_count)}</td><td>{money(item.gross_purchase_revenue, item.currency)}</td>
                  <td>{item.monetary_purchase_count && item.gross_purchase_revenue != null ? money(String(Number(item.gross_purchase_revenue) / item.monetary_purchase_count), item.currency) : ''}</td>
                  <td>{percent(item.growth_percentage)}</td>
                </tr>))}</tbody>
              </table></div>
            </Panel>
          </div>}
          {show('overview') && <div className="intelligence-panel intelligence-insights"><Panel title="Key Business Insights">
            {frequentBuyers !== null && <Metric title="Customers with three or more purchases" value={count(frequentBuyers)} />}
            {observations.length > 0 && <ul>{observations.map((text) => <li key={text}>{text}</li>)}</ul>}
          </Panel></div>}
          {show('forecasts', 'revenue') && <div className="intelligence-panel intelligence-forecasts" id="forecasts">
            <Panel title="Purchase &amp; Revenue Forecasts">
              {forecasts.length > 0 ? <Predictions key={id} id={id} scopes={forecasts} />
                : <p className="intelligence-note"><Clock size={15} aria-hidden="true" /> Purchase-date and revenue forecasts require a reviewed model and source evidence.</p>}
            </Panel>
          </div>}
        </>}
  </div>;
}
