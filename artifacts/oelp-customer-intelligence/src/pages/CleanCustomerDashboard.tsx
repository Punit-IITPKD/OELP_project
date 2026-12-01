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

function HistoricalPurchaseRisk({ id, result, additional, segments = [], unassigned = 0, mode = 'risk', initialRanking = '' }: {
  id: string; result: Record<string, unknown>; additional: Record<string, unknown>[]; mode?: 'risk' | 'actions' | 'forecasts';
  segments?: { id: string; segment: string }[]; unassigned?: number;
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
  const [riskRange, setRiskRange] = useState('');
  const [segment, setSegment] = useState('');
  const [frequency, setFrequency] = useState('');
  const [minimumSpending, setMinimumSpending] = useState('');
  const [direction, setDirection] = useState('descending');
  const membership = useQuery({
    queryKey: ['retention-membership', id], enabled: !!segment, staleTime: Infinity, retry: false,
    queryFn: ({ signal }) => collectSavedRows((continuation) =>
      pagePhase10Directory(id, { limit: 200, continuation }, { signal })),
  });
  const scores = useQuery({
    queryKey: ['historical-purchase-risk', id, selectedHorizon, ranking],
    queryFn: ({ signal }) => collectSavedRows((continuation) => pagePhase10Section(id, 'statistics', {
      limit: 200, continuation, ...(rankedHorizon ? { horizon_days: rankedHorizon } : {}),
      ...(rankedHorizon && ranking ? { rank_by: ranking } : {}),
    }, { signal })),
    enabled: selected.status === 'available' && mode !== 'forecasts',
    staleTime: Infinity,
    retry: false,
  });
  const memberIDs = segment && membership.data ? new Set(membership.data.filter((row) =>
    segment === outsideFittedSegments ? row.segment === null : row.segment === segment,
  ).map((row) => valueText(row.customer_id))) : undefined;
  const valueCurrency = (scores.data ?? []).find((row) => row.value_currency)?.value_currency as string | undefined;
  const filtered = (scores.data ?? []).filter((row) => {
    const risk = numeric(row.probability_no_purchase);
    const purchases = numeric(row.historical_purchase_count) ?? 0;
    return (!customer || valueText(row.customer_id).toLowerCase().includes(customer.toLowerCase()))
      && (!segment || !!memberIDs?.has(valueText(row.customer_id)))
      && (!riskRange || (risk != null && Math.min(4, Math.floor(risk * 5)) === Number(riskRange)))
      && (!frequency || (frequency === 'frequent' ? purchases >= 5 : purchases >= 2 && purchases < 5))
      && (!minimumSpending || (row.value_currency === valueCurrency && row.observed_gross != null && Number(row.observed_gross) >= Number(minimumSpending)));
  });
  if (direction === 'ascending') filtered.reverse();
  const offset = Number(continuation ?? 0);
  if (result.status !== 'available') return <p>{valueText(result.reason)}</p>;
  const bands = Array.isArray(selected.risk_bands) ? selected.risk_bands.map((value, i) =>
    ({ range: `${i * 20}–${(i + 1) * 20}%`, customers: numeric(value) })) : [];
  const comparisons = Array.isArray(selected.comparison) ? selected.comparison.map(record) : [];
  const calibration = Array.isArray(selected.calibration) ? selected.calibration.map(record) : [];
  const riskCount = bands.at(-1)?.customers;
  const rankedRows = filtered.slice(offset, offset + limit);
  const focused = rankedRows.find((row) => row.customer_id === openCustomer);
  const effects = Object.entries(record(record(record(focused?.prediction_details)[selectedHorizon]).feature_sensitivity))
    .flatMap(([feature, value]) => typeof value === 'number' ? [{ feature, value }] : [])
    .sort((a, b) => Math.abs(b.value) - Math.abs(a.value));
  const portfolioEffects = Object.entries(record(selected.mean_absolute_feature_sensitivity))
    .flatMap(([feature, value]) => typeof value === 'number' ? [{ feature, value }] : [])
    .sort((a, b) => b.value - a.value);
  const usesResearchModel = selected.selected_model === 'personalized_hazard';
  const exportRanking = (rows: typeof rankedRows, full = false, matchingOnly = false) => {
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
    download.download = `${predictionRanking[method].filename}-${horizon}-days-${full ? 'all' : matchingOnly ? 'filtered' : continuation ? `page${limit}` : `top${limit}`}.csv`;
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
    {typeof selected.as_of === 'string' && Number.isFinite(Date.parse(selected.as_of)) &&
      <p>Based on purchase history through {new Intl.DateTimeFormat('en-GB', { dateStyle: 'long', timeZone: 'UTC' }).format(new Date(selected.as_of))}.</p>}
    {selected.status !== 'available' && <p>{valueText(selected.reason)}</p>}
    {selected.status === 'available' && <>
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
      <p>ROC AUC measures how well the model ranks customers by risk. A lower Brier score means probabilities were closer to observed outcomes. Calibration points near the diagonal indicate better agreement.</p>
      {calibration.length > 0 && <div className="clean-analysis-chart" role="img" aria-label="Independent test calibration for the selected horizon">
        <ResponsiveContainer><ScatterChart accessibilityLayer>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis dataKey="mean_prediction" label={{ value: 'Predicted non-purchase probability', position: 'insideBottom', offset: -8 }} name="Predicted non-purchase probability" type="number" domain={[0, 1]} tickFormatter={(value) => percent(100 * value)} />
          <YAxis dataKey="observed_fraction" label={{ value: 'Observed non-purchase rate', angle: -90, position: 'insideLeft' }} name="Observed non-purchase rate" type="number" domain={[0, 1]} tickFormatter={(value) => percent(100 * value)} width={56} />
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
        <XAxis dataKey="range" name="Non-purchase probability" /><YAxis name="Customers" allowDecimals={false} width={56} /><Tooltip />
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
      {segments.length + unassigned > 0 && <label>Customer segment<select value={segment} onChange={(e) => { setSegment(e.target.value); setContinuation(null); }}>
        <option value="">All customers</option>{segments.map((row) => <option value={row.id} key={row.id}>{row.segment}</option>)}
        {unassigned > 0 && <option value={outsideFittedSegments}>Outside fitted segments</option>}
      </select></label>}
      <label>Risk range<select value={riskRange} onChange={(e) => { setRiskRange(e.target.value); setContinuation(null); }}>
        <option value="">Any risk</option>{[0, 1, 2, 3, 4].map((k) => <option key={k} value={k}>{k * 20}–{(k + 1) * 20}%</option>)}
      </select></label>
      <label>Purchase frequency<select value={frequency} onChange={(e) => { setFrequency(e.target.value); setContinuation(null); }}>
        <option value="">Any frequency</option><option value="occasional">2–4 purchases</option><option value="frequent">5+ purchases</option>
      </select></label>
      {valueCurrency && <label>Minimum historical spending ({valueCurrency})<input type="number" min="0" value={minimumSpending}
        onChange={(e) => { setMinimumSpending(e.target.value); setContinuation(null); }} /></label>}
      <label>Sort direction<select value={direction} onChange={(e) => { setDirection(e.target.value); setContinuation(null); }}>
        <option value="descending">Highest first</option><option value="ascending">Lowest first</option>
      </select></label>
      <button className="button secondary" type="button" onClick={() => {
        setDraft(''); setCustomer(''); setSegment(''); setRiskRange(''); setFrequency(''); setMinimumSpending('');
        setDirection('descending'); setRanking(initialRanking); setContinuation(null);
      }}>Clear filters</button>
      <button className="button secondary" type="button" disabled={!filtered.length}
        onClick={() => exportRanking(filtered, false, true)}>Export matching customers</button>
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
    {scores.isSuccess && (!segment || membership.isSuccess) && <p>{count(filtered.length)} matching customers</p>}
    {segment && membership.isError && <p role="alert">Customer segments could not be loaded.</p>}
    {scores.isLoading && <p role="status">Loading customer scores…</p>}
    {scores.isError && <p role="alert">Customer scores could not be loaded.</p>}
    {scores.isSuccess && !rankedRows.length && <p>No customer records match this view. Older runs can be re-analyzed to build the new rankings.</p>}
    {rankedRows.length > 0 && <div className="ci-table-wrap"><table>
      <thead><tr><th scope="col">CustomerID</th><th scope="col">{selectedHorizon || '60'}-day risk</th>
        <th scope="col">Past purchases</th><th scope="col">Days since last purchase</th><th scope="col">{usesResearchModel ? 'Model median gap (days)' : 'Observed median gap (days)'}</th>
        {ranking && <><th scope="col">Priority score</th><th scope="col">Observed gross</th></>}
      </tr></thead>
      <tbody>{rankedRows.map((row) => <tr key={valueText(row.customer_id)}>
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
    {offset + limit < filtered.length && <button type="button" className="button secondary"
      onClick={() => setContinuation(String(offset + limit))}>Next customers</button>}
    </details>}
  </>;
}

function ResearchCustomers({ id, cutoff, timing, health, horizon = 60, currency, allowed }: {
  id: string; cutoff: string; timing?: boolean; health?: boolean; horizon?: number; currency?: string; allowed?: Set<string>;
}) {
  const [search, setSearch] = useState('');
  const [next, setNext] = useState<string>();
  const [focus, setFocus] = useState('');
  const [exportState, setExportState] = useState('');
  const [limit, setLimit] = useState(10);
  const [cadence, setCadence] = useState('');
  const [direction, setDirection] = useState('descending');
  const results = useQuery({
    queryKey: [timing ? 'clock-model-rows' : 'research-forecast-customers', id],
    staleTime: Infinity,
    retry: false,
    queryFn: ({ signal }) => collectSavedRows((continuation) => pagePhase10Section(id, 'statistics', {
      limit: 200, continuation, ...(timing ? { rank_by: 'research_opportunities' as const } : {}),
    }, { signal })),
  });
  const fmtMoney = (value: unknown) => typeof value === 'number' && currency ? money(String(value), currency) : '';
  const matching = (results.data ?? []).filter((row) => (!allowed || allowed.has(valueText(row.customer_id)))
    && (!search || valueText(row.customer_id).toLowerCase().includes(search.toLowerCase()))
    && (!cadence || valueText(record(row.research_timing).delay_status) === cadence));
  if (direction === 'ascending') matching.reverse();
  const offset = Number(next ?? 0);
  const rows = matching.slice(offset, offset + limit);
  const selected = rows.find((row) => row.customer_id === focus);
  const selectedTiming = record(selected?.research_timing);
  const survival = Array.isArray(selectedTiming.survival) ? selectedTiming.survival : [];
  const exportRows = async () => {
    setExportState('Preparing export…');
    try {
      const exported = matching;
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
      <label>Search by CustomerID<input value={search} onChange={(e) => { setSearch(e.target.value); setNext(undefined); setFocus(''); }} /></label>
      {timing && <label>Personal cadence<select value={cadence} onChange={(e) => { setCadence(e.target.value); setNext(undefined); }}>
        <option value="">All cadence statuses</option>
        {['Within personal cadence', 'Past personal cadence', 'Insufficient personal cadence'].map((status) =>
          <option value={status} key={status}>{status}</option>)}
      </select></label>}
      <label>Customers per page<select value={limit} onChange={(e) => { setLimit(Number(e.target.value)); setNext(undefined); }}>
        {[10, 50, 100].map((size) => <option key={size} value={size}>Top {size}</option>)}
      </select></label>
      <label>Sort direction<select value={direction} onChange={(e) => { setDirection(e.target.value); setNext(undefined); }}>
        <option value="descending">Saved order</option><option value="ascending">Reverse saved order</option>
      </select></label>
      <button className="button secondary" type="button" onClick={() => {
        setSearch(''); setCadence(''); setDirection('descending'); setNext(undefined); setFocus('');
      }}>Clear filters</button>
      <button className="button secondary" type="button" disabled={!matching.length || exportState === 'Preparing export…'}
        onClick={() => void exportRows()}>Export matching {timing ? 'timing' : 'forecast'} predictions</button>
      {exportState && <span role="status">{exportState}</span>}
    </div>
    {results.isSuccess && <p>{count(matching.length)} matching customers</p>}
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
    {offset + limit < matching.length && <button className="button secondary" type="button" onClick={() => { setNext(String(offset + limit)); setFocus(''); }}>Next customers</button>}
  </>;
}

async function collectSavedRows(fetchPage: (token?: string) => Promise<{ rows: Record<string, unknown>[]; continuation?: string | null }>) {
  const rows: Record<string, unknown>[] = [];
  let token: string | undefined;
  do {
    const page = await fetchPage(token);
    rows.push(...page.rows);
    token = page.continuation ?? undefined;
  } while (token);
  return rows;
}

function downloadCustomerRows(filename: string, fields: string[], rows: Record<string, unknown>[]) {
  const cell = (value: unknown) => {
    const raw = value == null ? '' : String(value);
    const safe = typeof value === 'string' && /^[\s]*[=+\-@]/.test(raw) ? "'" + raw : raw;
    return '"' + safe.replaceAll('"', '""') + '"';
  };
  const csv = [fields, ...rows.map((row) => fields.map((field) => row[field]))]
    .map((row) => row.map(cell).join(',')).join('\r\n');
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

function ClockBar({ title, x, y, rows, insight }: {
  title: string; x: string; y: string; rows: { bucket: string; customers: number }[]; insight: string;
}) {
  return <section className="panel"><h2 className="panel-title">{title}</h2>
    <div className="clean-analysis-chart" role="img" aria-label={title}>
      <ResponsiveContainer><BarChart data={rows} margin={{ bottom: 29, left: 12 }} accessibilityLayer>
        <XAxis dataKey="bucket" tick={{ fontSize: 11 }} label={{ value: x, position: 'insideBottom', offset: -18 }} />
        <YAxis width={52} label={{ value: y, angle: -90, position: 'insideLeft' }} />
        <Tooltip formatter={(value: number) => count(value)} /><Bar dataKey="customers" name={y} fill="#526b91" isAnimationActive={false} />
      </BarChart></ResponsiveContainer>
    </div><p>{insight}</p>
  </section>;
}

function ResearchTimingView({ id, analysis, allowed }: { id: string; analysis: Record<string, unknown>; allowed?: Set<string> }) {
  const timing = record(analysis.research_timing);
  const forecast = Array.isArray(timing.expected_first_purchases) ? timing.expected_first_purchases : [];
  const records = useQuery({
    queryKey: ['clock-model-rows', id], enabled: !!allowed && !!forecast.length, staleTime: Infinity, retry: false,
    queryFn: ({ signal }) => collectSavedRows((continuation) =>
      pagePhase10Section(id, 'statistics', { rank_by: 'research_opportunities', limit: 200, continuation }, { signal })),
  });
  if (!forecast.length) return <p>Model-based timing is unavailable for this saved analysis.</p>;
  if (allowed && records.isPending) return <p role="status">Loading saved purchase curves…</p>;
  if (allowed && records.isError) return <p role="alert">Saved purchase curves could not be loaded.</p>;
  const curves = allowed ? (records.data ?? []).filter((row) => allowed.has(valueText(row.customer_id)))
    .map((row) => record(row.research_timing)).filter((row) => Array.isArray(row.survival) && row.survival.length === 9) : null;
  if (curves?.length === 0) return <p>No eligible model predictions match this selection.</p>;
  const eligible = curves?.length ?? numeric(analysis.scored_customers) ?? 0;
  const survival = curves ? Array.from({ length: 9 }, (_, i) => curves.reduce((sum, row) =>
    sum + Number((row.survival as number[])[i]), 0) / curves.length)
    : (Array.isArray(timing.mean_survival) ? timing.mean_survival.map(Number) : []);
  const counts = curves ? survival.map((p, i) => Math.max(0, ((survival[i - 1] ?? 1) - p) * eligible)) : forecast.map(Number);
  const calendar = counts.map((customers, i) => ({ bucket: `${i * 10 + 1}–${(i + 1) * 10}`, customers: Math.round(customers * 10) / 10 }));
  const peak = calendar.reduce((best, row) => row.customers > best.customers ? row : best, calendar[0]);
  const bounds = [30, 60, 90, 180, Infinity];
  const waiting = curves ? bounds.map((end, i) => curves.filter((row) =>
    Number(row.waiting_days) >= (bounds[i - 1] ?? 0) && Number(row.waiting_days) < end).length)
    : (Array.isArray(timing.waiting_bins) ? timing.waiting_bins.map(Number) : []);
  const cadence = curves ? curves.reduce<Record<string, number>>((totals, row) => {
    const status = valueText(row.delay_status);
    totals[status] = (totals[status] ?? 0) + 1;
    return totals;
  }, {}) : record(timing.delay_counts);
  const cutoff = valueText(analysis.as_of);
  return <>
    <p>{count(eligible)} eligible repeat customers in the model-based views below.</p>
    <div className="clean-analysis-metrics">
      <Metric title="Customers with a median purchase window"
        value={count(curves ? curves.filter((row) => row.median_end != null).length : numeric(timing.median_window_customers))} />
      <Metric title="Expected buyers in the first 30 days" value={count(counts.slice(0, 3).reduce((total, value) => total + value, 0))} />
    </div>
    <ClockBar title="Expected Purchase Calendar" x="Upcoming 10-day intervals" y="Expected returning customers" rows={calendar}
      insight={`Each bar shows expected next purchases. Days ${peak.bucket} offer the largest opportunity, with about ${count(peak.customers)} expected buyers.`} />
    <section className="panel"><h2 className="panel-title">Customer Survival Curve</h2>
      <div className="clean-analysis-chart" role="img" aria-label="Customer Survival Curve">
        <ResponsiveContainer><LineChart data={[1, ...survival].map((p, i) => ({ days: i * 10, probability: 100 * p }))}
          margin={{ bottom: 29, left: 14 }} accessibilityLayer>
          <XAxis dataKey="days" label={{ value: 'Days after prediction cutoff', position: 'insideBottom', offset: -18 }} />
          <YAxis domain={[0, 100]} unit="%" width={52} label={{ value: 'Probability of no purchase', angle: -90, position: 'insideLeft' }} />
          <Tooltip formatter={(value: number) => percent(value)} /><Line type="stepAfter" dataKey="probability" name="Probability of no purchase" stroke="#526b91" />
        </LineChart></ResponsiveContainer>
      </div>
      <p>The curve shows the share of eligible customers still waiting to make their next purchase. Expected purchasing shares are
        {' '}{[30, 60, 90].map((day) => `${percent(100 * (1 - survival[day / 10 - 1]))} by day ${day}`).join(', ')}.</p>
    </section>
    <ClockBar title="Current Customer Waiting Time" x="Days since last purchase" y="Number of customers"
      rows={waiting.map((customers, i) => ({ bucket: ['0–29', '30–59', '60–89', '90–179', '180+'][i], customers }))}
      insight={`${count(waiting[0])} customers purchased within the past 30 days. ${count(waiting[4])} last purchased at least 180 days ago.`} />
    <ClockBar title="Personalized Purchasing Cadence" x="Personal cadence status" y="Number of customers"
      rows={Object.entries(cadence).map(([bucket, customers]) => ({ bucket, customers: Number(customers) }))}
      insight={`${count(Number(cadence['Past personal cadence'] ?? 0))} customers are past their typical interval, and ${count(Number(cadence['Within personal cadence'] ?? 0))} are within it. Insufficient history means too few intervals to estimate a personal cadence.`} />
    <Panel title="Upcoming purchase opportunities">
      <p>Ordered by 30-day purchase probability. Select a customer to see their prediction and purchase history.</p>
      <ResearchCustomers key={allowed ? 'filtered' : 'all'} id={id} cutoff={cutoff} timing allowed={allowed} />
    </Panel>
  </>;
}

function ResearchRevenueView({ id, analyses }: { id: string; analyses: Record<string, unknown>[] }) {
  const supported = analyses.filter((row) => row.research_revenue).sort((a, b) => Number(a.horizon_days) - Number(b.horizon_days));
  const [horizon, setHorizon] = useState(60);
  const [health, setHealth] = useState(false);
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
  return <Panel title="Revenue forecasts and model health">
    <label>Revenue horizon<select value={activeHorizon} onChange={(event) => setHorizon(Number(event.target.value))}>
      {supported.map((row) => <option key={Number(row.horizon_days)} value={Number(row.horizon_days)}>{valueText(row.horizon_days)} days</option>)}
    </select></label>
      <div className="clean-analysis-metrics">
        <Metric title="Expected purchasing customers" value={count(numeric(analysis.expected_purchasing_customers))} />
        <Metric title="Expected transactions" value={count(numeric(revenue.expected_transactions))} />
        <Metric title="Expected next-order revenue" value={cash(revenue.expected_next_order_revenue)} />
        <Metric title="Expected total horizon revenue" value={cash(revenue.expected_total_revenue)} />
      </div>
      {revenue.raw_cumulative != null && <p>Raw first-order revenue {cash(record(revenue.raw_cumulative).expected_next_order_revenue)}.
        {' '}The forecasts shown above reconcile cumulative estimates across horizons. The export includes both versions.</p>}
      <p>The next-order forecast counts each purchasing customer’s first order. Total horizon revenue includes all expected orders.
        Gross-spend quartiles compare observed spending within the same currency. Use the historical forecast errors below when interpreting these estimates.</p>
      <h3>Expected next-order and total horizon revenue</h3>
      <div className="clean-analysis-chart" role="img" aria-label="Expected next-order and total horizon revenue">
        <ResponsiveContainer><BarChart data={backtest}><XAxis dataKey="horizon" name="Forecast horizon" /><YAxis width={75} /><Tooltip /><Legend />
          <Bar dataKey="nextOrder" name={`First orders (${currency})`} fill="#518571" />
          <Bar dataKey="horizonRevenue" name={`All orders (${currency})`} fill="#6571c0" />
        </BarChart></ResponsiveContainer>
      </div>
    <>
      <p>Held-out window starts {valueText(revenue.test_cutoff).slice(0, 10)}. Amounts in {currency}. Horizons overlap and should be read separately.</p>
      <h3>Held-out actual versus predicted gross revenue</h3>
      <div className="clean-analysis-chart" role="img" aria-label="Held-out actual versus predicted gross revenue">
        <ResponsiveContainer><BarChart data={backtest}><XAxis dataKey="horizon" name="Forecast horizon" /><YAxis width={75} /><Tooltip /><Legend />
          <Bar dataKey="actual" name="Actual gross revenue" fill="#518571" /><Bar dataKey="forecast" name="Forecast gross revenue" fill="#6571c0" />
        </BarChart></ResponsiveContainer>
      </div>
      <h3>Held-out actual versus predicted transactions</h3>
      <div className="clean-analysis-chart" role="img" aria-label="Held-out actual versus predicted transactions">
        <ResponsiveContainer><BarChart data={backtest}><XAxis dataKey="horizon" name="Forecast horizon" /><YAxis /><Tooltip /><Legend />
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
    </>
    <label>Customer table<select value={health ? 'backtest' : 'forecast'} onChange={(event) => setHealth(event.target.value === 'backtest')}>
      <option value="forecast">Projected spending and revenue</option><option value="backtest">Historical forecast comparison</option>
    </select></label>
    <ResearchCustomers key={`${activeHorizon}-${health}`} id={id} cutoff={valueText(analysis.as_of)} horizon={activeHorizon} currency={currency} health={health} />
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

const outsideFittedSegments = 'outside-fitted-segments';
const outsideFittedLabel = 'Outside fitted segments';

function SegmentDirectory({ id, segments, unassigned }: {
  id: string; segments: { id: string; segment: string; customers: number }[]; unassigned: number;
}) {
  const [draft, setDraft] = useState('');
  const [customer, setCustomer] = useState('');
  const [selectedCustomer, setSelectedCustomer] = useState('');
  const [segment, setSegment] = useState('');
  const [pageSize, setPageSize] = useState(10);
  const [direction, setDirection] = useState('ascending');
  const [next, setNext] = useState<string>();
  const [exporting, setExporting] = useState(false);
  const [failed, setFailed] = useState(false);
  const load = async (limit: number, continuation?: string, signal?: AbortSignal) => {
    const options = { limit, ...(customer ? { customer_id: customer } : {}), ...(continuation ? { continuation } : {}) };
    if (segment === outsideFittedSegments) {
      const page = await pagePhase10Directory(id, { ...options, limit: 200 }, { signal });
      return { ...page, rows: page.rows.filter((row) => row.segment === null) };
    }
    return pagePhase10Section(id, 'segmentation', { ...options, ...(segment ? { segment } : {}) }, { signal });
  };
  const assignments = useQuery({
    queryKey: ['segmentation-assignments', id, segment, customer],
    queryFn: ({ signal }) => collectSavedRows((token) => load(200, token, signal)),
    staleTime: Infinity,
    retry: false,
  });
  const matching = [...(assignments.data ?? [])];
  if (direction === 'descending') matching.reverse();
  const offset = Number(next ?? 0);
  const rows = matching.slice(offset, offset + pageSize);
  const names = new Map(segments.map((item) => [item.id, item.segment]));
  const segmentLabel = (value: unknown) => value === null ? outsideFittedLabel : names.get(valueText(value)) ?? valueText(value);
  const exportAssignments = async () => {
    setExporting(true);
    setFailed(false);
    try {
      const rows = [['CustomerID', 'SegmentID', 'Segment', 'AnalyticalResultID']];
      for (const row of matching) {
        rows.push([valueText(row.customer_id), valueText(row.segment), segmentLabel(row.segment), id]);
      }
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
      <label>Segment<select value={segment} onChange={(event) => { setSegment(event.target.value); setSelectedCustomer(''); setNext(undefined); }}>
        <option value="">All segments</option>
        {segments.map((item) => <option key={item.id} value={item.id}>{item.segment}</option>)}
        {unassigned > 0 && <option value={outsideFittedSegments}>{outsideFittedLabel} ({count(unassigned)})</option>}
      </select></label>
      <form onSubmit={(event) => { event.preventDefault(); setCustomer(draft); setNext(undefined); }}>
        <label>Search by CustomerID<input value={draft} onChange={(event) => setDraft(event.target.value)} /></label>
        <button className="button secondary" type="submit">Search</button>
      </form>
      <label>Customers per page<select value={pageSize} onChange={(e) => { setPageSize(Number(e.target.value)); setNext(undefined); }}>
        {[10, 50, 100].map((size) => <option key={size} value={size}>Top {size}</option>)}
      </select></label>
      <label>CustomerID order<select value={direction} onChange={(e) => { setDirection(e.target.value); setNext(undefined); }}>
        <option value="ascending">Ascending</option><option value="descending">Descending</option>
      </select></label>
      <button className="button secondary" type="button" onClick={() => {
        setDraft(''); setCustomer(''); setSegment(''); setDirection('ascending'); setSelectedCustomer(''); setNext(undefined);
      }}>Clear filters</button>
      <button className="button secondary" type="button" disabled={exporting || !rows.length}
        onClick={() => void exportAssignments()}>Export matching assignments</button>
    </div>
    {assignments.isSuccess && <p>{count(matching.length)} matching customers</p>}
    {failed && <p role="alert">The segment export could not be downloaded.</p>}
    {assignments.isLoading && <p role="status">Loading customer segment assignments…</p>}
    {assignments.isError && <p role="alert">Customer segment assignments could not be loaded.</p>}
    {assignments.isSuccess && !rows.length && <p>No customer assignments match this view.</p>}
    {!!rows.length && <div className="ci-table-wrap"><table><thead><tr><th>CustomerID</th><th>Segment</th></tr></thead>
      <tbody>{rows.map((row) => <tr key={valueText(row.customer_id)}>
        <th scope="row"><button type="button" className="intelligence-customer-link"
          onClick={() => setSelectedCustomer(valueText(row.customer_id))}>{valueText(row.customer_id)}</button></th><td>{segmentLabel(row.segment)}</td>
      </tr>)}</tbody></table></div>}
    <SavedCustomerDetail id={id} customer={selectedCustomer} />
    {next && <button className="button secondary" type="button" onClick={() => setNext(undefined)}>First page</button>}
    {offset + pageSize < matching.length && <button className="button secondary" type="button"
      onClick={() => setNext(String(offset + pageSize))}>Next customers</button>}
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

function PurchaseClock({ id, analysis, summary, segments, unassigned }: {
  id: string; analysis: Record<string, unknown>; summary: Record<string, unknown>;
  segments: { id: string; segment: string }[]; unassigned: number;
}) {
  const [segment, setSegment] = useState('');
  const directory = useQuery({
    queryKey: ['clock-segment-directory', id], enabled: Boolean(segment), retry: false, staleTime: Infinity,
    queryFn: ({ signal }) => collectSavedRows((continuation) => pagePhase10Directory(id, { limit: 200, continuation }, { signal })),
  });
  const allowed = segment && directory.data ? new Set(directory.data.filter((row) =>
    segment === outsideFittedSegments ? row.segment === null : row.segment === segment,
  ).map((row) => valueText(row.customer_id))) : undefined;
  return <div className="intelligence-panel purchase-clock-stack">
    <label>Customer segment<select value={segment} onChange={(event) => setSegment(event.target.value)}>
      <option value="">All customers</option>
      {segments.map((item) => <option value={item.id} key={item.id}>{item.segment}</option>)}
      {unassigned > 0 && <option value={outsideFittedSegments}>Outside fitted segments ({count(unassigned)})</option>}
    </select></label>
    {segment && !allowed ? directory.isError ? <p role="alert">The saved customer segments could not be loaded.</p>
      : <p role="status">Loading customers in this segment…</p> : <>
      <ResearchTimingView key={`model-${segment}`} id={id} analysis={analysis} allowed={allowed} />
      <PurchaseClockView key={`observed-${segment}`} id={id} summary={summary} allowed={allowed} />
    </>}
  </div>;
}

function PurchaseClockView({ id, summary, allowed }: { id: string; summary: Record<string, unknown>; allowed?: Set<string> }) {
  const [insufficient, setInsufficient] = useState(false);
  const [continuation, setContinuation] = useState<string>();
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState('');
  const [limit, setLimit] = useState(10);
  const [customer, setCustomer] = useState('');
  const history = useQuery({
    queryKey: ['clock-observed-history', id], enabled: Boolean(summary.as_of), staleTime: Infinity, retry: false,
    queryFn: ({ signal }) => Promise.all((['clock_eligible', 'clock_insufficient'] as const).map((rank_by) =>
      collectSavedRows((token) => pagePhase10Section(id, 'statistics', { rank_by, limit: 200, continuation: token }, { signal })))),
  });
  const inSegment = (row: Record<string, unknown>) => !allowed || allowed.has(valueText(row.customer_id));
  const population = (history.data ?? []).flat().filter(inSegment);
  const totals = allowed ? population.reduce<Record<string, number>>((acc, row) => {
    const status = valueText(row.status);
    acc[status] = (acc[status] ?? 0) + 1;
    return acc;
  }, {}) : record(summary.counts);
  const counts = Object.entries(totals).map(([bucket, customers]) => ({ bucket, customers: Number(customers) }));
  const matches = (history.data?.[insufficient ? 1 : 0] ?? []).filter((row) =>
    inSegment(row) && (!status || valueText(row.status) === status) && (!search || valueText(row.customer_id).toLowerCase().includes(search.toLowerCase())));
  const offset = Number(continuation ?? 0);
  const rows = matches.slice(offset, offset + limit);
  const selected = matches.find((row) => row.customer_id === customer);
  if (!summary.as_of) return <p>Re-analyze a complete purchase history to build this timing view.</p>;
  return <>
    <p>Observed cadence through {valueText(summary.as_of).slice(0, 10)}. Personal cadence requires three completed intervals.</p>
    {(!allowed || history.isSuccess) && <ClockBar title="Customer Timing and Overdue Status" x="Historical timing status" y="Number of customers"
      rows={counts} insight={`${count(counts.reduce((sum, row) => sum + row.customers, 0))} customers are represented. ${count(counts.filter((row) => /overdue/i.test(row.bucket)).reduce((sum, row) => sum + row.customers, 0))} are past their historical cadence. Upcoming and expected-window customers are near or before their cadence date. Significantly overdue customers are further past it. Insufficient history means fewer than three completed intervals. These are observed cadence classifications.`} />}
    <label>Search by CustomerID<input value={search} onChange={(event) => { setSearch(event.target.value); setContinuation(undefined); setCustomer(''); }} /></label>
    <label>History group<select value={insufficient ? 'insufficient' : 'eligible'} onChange={(event) => {
      setStatus(''); setInsufficient(event.target.value === 'insufficient'); setContinuation(undefined); setCustomer('');
    }}>
      <option value="eligible">Customers with personal cadence</option><option value="insufficient">Insufficient personal history</option>
    </select></label>
    {!insufficient && <label>Timing status<select value={status} onChange={(event) => { setStatus(event.target.value); setContinuation(undefined); }}>
      <option value="">All timing statuses</option>{['Upcoming', 'Expected window', 'Overdue', 'Significantly overdue'].map((value) =>
        <option key={value} value={value}>{value}</option>)}
    </select></label>}
    <label>Customers per page<select value={limit} onChange={(event) => { setLimit(Number(event.target.value)); setContinuation(undefined); }}>
      {[10, 50, 100].map((size) => <option key={size} value={size}>Top {size}</option>)}
    </select></label>
    <button className="button secondary" type="button" onClick={() => {
      setSearch(''); setStatus(''); setInsufficient(false); setContinuation(undefined); setCustomer('');
    }}>Clear timing filters</button>
    <button className="button secondary" type="button" disabled={!matches.length} onClick={() => downloadCustomerRows('observed-customer-timing.csv',
      ['customer_id', 'status', 'completed_intervals', 'waiting_days', 'cadence_reference_date', 'days_overdue', 'conditional_median_date'], matches)}>
      Export matching timing records
    </button>
    {history.isError && <p role="alert">Customer timing records could not be loaded.</p>}
    {history.isLoading && <p role="status">Loading customer timing records…</p>}
    {history.isSuccess && <p>{count(matches.length)} matching customers</p>}
    {history.isSuccess && <div className="ci-table-wrap"><table>
      <thead><tr><th>CustomerID</th><th>Status</th><th>Completed intervals</th><th>Waiting days</th><th>Cadence date</th><th>Days past cadence</th><th>Empirical next-purchase date</th></tr></thead>
      <tbody>{rows.map((row) => <tr key={valueText(row.customer_id)}>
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
    {offset + limit < matches.length && <button type="button" className="button secondary" onClick={() => {
      setContinuation(String(offset + limit)); setCustomer('');
    }}>Next customers</button>}
  </>;
}

function FirstPurchaseOpportunities({ id, total }: { id: string; total: number | undefined }) {
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const [limit, setLimit] = useState(10);
  const data = useQuery({
    queryKey: ['first-purchase-opportunities', id], enabled: Boolean(total), staleTime: Infinity, retry: false,
    queryFn: ({ signal }) => collectSavedRows((continuation) => pagePhase10Section(id, 'statistics', {
      rank_by: 'first_purchase', limit: 200, continuation,
    }, { signal })),
  });
  const matches = (data.data ?? []).filter((row) => valueText(row.customer_id).toLowerCase().includes(search.toLowerCase()));
  if (!total) return null;
  return <Panel title="First-to-second purchase opportunities">
    <p><strong>{count(total)}</strong> customers made one observed purchase. Start with the most recent buyers when reviewing onboarding or follow-up.</p>
    <div className="clean-analysis-controls">
      <label>Search by CustomerID<input value={search} onChange={(event) => { setSearch(event.target.value); setOffset(0); }} /></label>
      <label>Customers per page<select value={limit} onChange={(event) => { setLimit(Number(event.target.value)); setOffset(0); }}>
        {[10, 50, 100].map((size) => <option key={size} value={size}>Top {size}</option>)}
      </select></label>
      <button className="button secondary" type="button" onClick={() => { setSearch(''); setOffset(0); }}>Clear filters</button>
      <button className="button secondary" type="button" disabled={!matches.length} onClick={() =>
        downloadCustomerRows('first-purchase-opportunities.csv', ['customer_id', 'last_purchase'], matches)}>Export matching customers</button>
    </div>
    {data.isSuccess && <p>{count(matches.length)} matching customers</p>}
    {data.isError && <p role="alert">The first-purchase list could not be loaded.</p>}
    {data.data && <div className="ci-table-wrap"><table>
      <thead><tr><th>CustomerID</th><th>Last observed purchase</th><th>Why review</th><th>Suggested action</th></tr></thead>
      <tbody>{matches.slice(offset, offset + limit).map((row) => <tr key={valueText(row.customer_id)}>
        <th scope="row">{valueText(row.customer_id)}</th><td>{valueText(row.last_purchase).slice(0, 10)}</td>
        <td>One observed purchase</td><td>Review onboarding or a second-purchase follow-up.</td>
      </tr>)}</tbody>
    </table></div>}
    {offset > 0 && <button type="button" className="button secondary" onClick={() => setOffset(offset - limit)}>Previous page</button>}
    {offset + limit < matches.length && <button type="button" className="button secondary" onClick={() => setOffset(offset + limit)}>Next page</button>}
  </Panel>;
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

export default function CleanCustomerDashboard({ page }: { page?: string }) {
  const [search, setSearch] = useSearchParams();
  const { hash } = useLocation();
  const params = useParams();
  const view = page ?? params.view;
  const titles: Record<string, string> = {
    segmentation: 'Customer Segmentation', growth: 'Customer Growth', risk: 'Retention Intelligence',
    clock: 'Personalized Purchase Clock', forecasts: 'Forecasts & Model Health',
    actions: 'Business Action Centre',
  };
  const introductions: Record<string, string> = {
    segmentation: 'Identify customer groups based on purchasing behaviour and understand what distinguishes them.',
    growth: 'Track newly observed customers, returning customers and repeat-purchase conversion.',
    risk: 'Understand which customers are likely to return, identify customers at risk of inactivity, and prioritize retention using spending and engagement. Select 30, 60 or 90 days to explore future purchasing behaviour.',
    clock: 'See when customers are likely to return and identify unusual purchasing delays.',
    forecasts: 'Estimate future revenue and transaction activity while evaluating prediction reliability.',
    actions: 'Use saved customer insights to prioritize appropriate engagement strategies.',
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
  const unassignedCustomers = numeric(segmentation.data?.unassigned) ?? 0;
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
      <div><h1>{pageTitle ?? 'Customer Intelligence Dashboard'}</h1><p>{introductions[view ?? ''] ?? 'Understand overall business performance and customer activity.'}</p></div>
      <div className="intelligence-header-actions">
        {view !== 'risk' && observation?.start && <span className="intelligence-period"><CalendarRange size={16} aria-hidden="true" />
          {observation.start.slice(0, 10)} to {observation.end_exclusive.slice(0, 10)}
          <small>Exclusive end</small></span>}
        {summary.data && <Reanalyze key={id} id={id} onResult={openResult} />}
      </div>
    </div>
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
          {view === 'segmentation' && (sizes.length > 0 || unassignedCustomers > 0) && <div className="intelligence-panel">
            <SegmentDirectory key={id} id={id} segments={sizes} unassigned={unassignedCustomers} />
          </div>}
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
          {view === 'clock' && <PurchaseClock key={id} id={id} analysis={historicalRisk} summary={record(stats?.observed_clock)}
            segments={sizes} unassigned={unassignedCustomers} />}
          {view === 'forecasts' && <div className="intelligence-panel"><ResearchRevenueView key={id} id={id} analyses={[historicalRisk, ...riskHorizons]} /></div>}
          {show('risk', 'forecasts', 'actions') && <div className="intelligence-panel intelligence-risk" id="risk">
            <Panel title={view === 'clock' ? 'Observed purchase cadence' : view === 'actions' ? 'Customers to review for re-engagement' : 'Retention & Purchase Risk'}>
              {historicalRisk.status ? <HistoricalPurchaseRisk key={`${id}:${view ?? ''}`} id={id}
                result={historicalRisk} additional={riskHorizons} segments={sizes} unassigned={unassignedCustomers} mode={view === 'forecasts' || view === 'actions' ? view : 'risk'}
                initialRanking={view === 'actions' ? monetary.length ? 'value_priority' : 'engagement_priority' : ''} /> :
                summary.data && <p>No approved forecasts were saved for this run.</p>}
            </Panel>
          </div>}
          {view === 'actions' && <div className="intelligence-panel"><HypotheticalCampaign key={id}
            customers={numeric(historicalRisk.scored_customers) ?? 0}
            currency={monetary.length === 1 ? monetary[0].currency : undefined} /></div>}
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
          {show('overview') && <div className="intelligence-panel intelligence-insights"><Panel title="Key Business Insights">
            {frequentBuyers !== null && <Metric title="Customers with three or more purchases" value={count(frequentBuyers)} />}
            {observations.length > 0 && <ul>{observations.map((text) => <li key={text}>{text}</li>)}</ul>}
          </Panel></div>}
          {show('forecasts') && <div className="intelligence-panel intelligence-forecasts" id="forecasts">
            <Panel title="Purchase &amp; Revenue Forecasts">
              {forecasts.length > 0 ? <Predictions key={id} id={id} scopes={forecasts} />
                : <p className="intelligence-note"><Clock size={15} aria-hidden="true" /> Purchase-date and revenue forecasts require a reviewed model and source evidence.</p>}
            </Panel>
          </div>}
        </>}
  </div>;
}
