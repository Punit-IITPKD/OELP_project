import { useEffect, useState } from 'react';
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { BarChart3, CalendarRange, CircleDollarSign, Clock, RefreshCw, Repeat2, ShoppingCart, Users } from 'lucide-react';
import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis } from 'recharts';
import {
  getListPhase10ResultsQueryKey, pagePhase10Directory, pagePhase10Forecasts, pagePhase10Section, reanalyzeStandardizedDataset,
  useGetIngestionWorkflow, useGetPhase10Result, useGetPhase10Section, useListPhase10Results,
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

function HistoricalPurchaseRisk({ id, result, additional }: {
  id: string; result: Record<string, unknown>; additional: Record<string, unknown>[];
}) {
  const [continuation, setContinuation] = useState<string | null>(null);
  const [selectedHorizon, setSelectedHorizon] = useState(valueText(result.horizon_days));
  const scores = useQuery({
    queryKey: ['historical-purchase-risk', id, continuation],
    queryFn: () => pagePhase10Section(id, 'statistics', { limit: 10, ...(continuation ? { continuation } : {}) }),
    enabled: result.status === 'available',
    retry: false,
  });
  if (result.status !== 'available') return <p>{valueText(result.reason)}</p>;
  const selected = [result, ...additional].find((row) => valueText(row.horizon_days) === selectedHorizon) ?? result;
  const bands = Array.isArray(selected.risk_bands) ? selected.risk_bands.map((value, i) =>
    ({ range: `${i * 20}–${(i + 1) * 20}%`, customers: numeric(value) })) : [];
  const comparisons = Array.isArray(selected.comparison) ? selected.comparison.map(record) : [];
  const calibration = Array.isArray(selected.calibration) ? selected.calibration.map(record) : [];
  const extraColumns = additional.filter((row) => row.status === 'available' && [30, 90].includes(Number(row.horizon_days)));
  return <>
    {additional.length > 0 && <label>Prediction horizon<select value={selectedHorizon} onChange={(event) => setSelectedHorizon(event.target.value)}>
      {[result, ...additional].sort((a, b) => Number(a.horizon_days) - Number(b.horizon_days)).map((row) =>
        <option key={valueText(row.horizon_days)} value={valueText(row.horizon_days)}>{valueText(row.horizon_days)} days</option>)}
    </select></label>}
    <p>Chance of no purchase in {valueText(selected.horizon_days)} days, using history through {valueText(selected.as_of).slice(0, 10)}.</p>
    {selected.status !== 'available' && <p>{valueText(selected.reason)}</p>}
    {selected.status === 'available' && <>
    <div className="clean-analysis-metrics">
      <Metric title="Customers scored" value={count(numeric(selected.scored_customers))} />
      <Metric title="Expected purchasing customers" value={count(numeric(selected.expected_purchasing_customers))} />
      <Metric title={selected.test_customers == null ? 'Historical ROC AUC' : 'Independent test ROC AUC'} value={numeric(selected.roc_auc)?.toFixed(3) ?? ''} />
      <Metric title={selected.test_customers == null ? 'Historical Brier score' : 'Independent test Brier score'} value={numeric(selected.brier_score)?.toFixed(3) ?? ''} />
    </div>
    {comparisons.length > 0 && <details>
      <summary>Model comparison on historical data</summary>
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
    {bands.length > 0 && <div className="clean-analysis-chart" role="img" aria-label={`Customers by ${selected.horizon_days ?? 60}-day non-purchase risk`}>
      <ResponsiveContainer><BarChart data={bands} accessibilityLayer>
        <CartesianGrid strokeDasharray="3 3" vertical={false} />
        <XAxis dataKey="range" /><YAxis allowDecimals={false} width={56} /><Tooltip />
        <Bar dataKey="customers" name="Customers" fill="#526b91" radius={[3, 3, 0, 0]} isAnimationActive={false} />
      </BarChart></ResponsiveContainer>
    </div>}
    </>}
    <details className="intelligence-risk-records">
    <summary>Customers ranked by {valueText(result.horizon_days) || '60'}-day non-purchase risk</summary>
    {scores.isLoading && <p role="status">Loading customer scores…</p>}
    {scores.isError && <p role="alert">Customer scores could not be loaded.</p>}
    {(scores.data?.rows.length ?? 0) > 0 && <div className="ci-table-wrap"><table>
      <thead><tr><th scope="col">Workspace customer ID</th><th scope="col">{valueText(result.horizon_days) || '60'}-day risk</th>
        {extraColumns.map((item) => <th scope="col" key={valueText(item.horizon_days)}>{valueText(item.horizon_days)}-day risk</th>)}
        <th scope="col">Past purchases</th><th scope="col">Days since last purchase</th><th scope="col">Median observed gap (days)</th></tr></thead>
      <tbody>{scores.data?.rows.map((row) => <tr key={valueText(row.customer_id)}>
        <th scope="row">{valueText(row.customer_id)}</th>
        <td>{typeof row.probability_no_purchase === 'number' ? percent(row.probability_no_purchase * 100) : ''}</td>
        {extraColumns.map((item) => {
          const horizon = valueText(item.horizon_days);
          const probability = numeric(row[`probability_no_purchase_${horizon}d`]);
          return <td key={horizon}>{probability == null ? '' : percent(probability * 100)}</td>;
        })}
        <td>{count(numeric(row.historical_purchase_count))}</td>
        <td>{count(numeric(row.days_since_last_purchase))}</td>
        <td>{count(numeric(row.median_observed_gap_days))}</td>
      </tr>)}</tbody>
    </table></div>}
    {continuation && <button type="button" className="button secondary" onClick={() => setContinuation(null)}>Back to highest risk</button>}
    {scores.data?.continuation && <button type="button" className="button secondary"
      onClick={() => setContinuation(scores.data!.continuation ?? null)}>Next customers</button>}
    </details>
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
      ? [{ month: row.first_observed_month, returnRate: 100 * returning / eligible }] : [];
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
  const sizes = Object.entries(record(segmentation.data?.sizes)).flatMap(([id, value], index) =>
    typeof value === 'number' ? [{ id, segment: revenueBySegment.get(id)?.label ?? `Segment ${index + 1}`, customers: value }] : []);
  const profileRows: unknown[] = Array.isArray(segmentation.data?.profiles) ? segmentation.data.profiles : [];
  const profiles = profileRows.flatMap((item) => {
    const row = record(item);
    const [recency, frequency] = Array.isArray(row.center) ? row.center.map(numeric) : [];
    return typeof row.segment === 'string' && recency != null && frequency != null
      ? [{ segment: row.segment, recency, frequency }] : [];
  });
  const months = (stats?.monthly_customer_trends ?? []).map((month) => ({
    month: month.month,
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

  return <div className="clean-analysis intelligence-dashboard">
    <div className="clean-analysis-heading">
      <div><h1>Customer Intelligence Dashboard</h1><p>Customer segments, purchase risk, and business performance</p></div>
      <div className="intelligence-header-actions">
        {observation?.start && <span className="intelligence-period"><CalendarRange size={16} aria-hidden="true" />
          {observation.start.slice(0, 10)} to {observation.end_exclusive.slice(0, 10)}
          <small>Exclusive end</small></span>}
        {summary.data && <Reanalyze key={id} id={id} onResult={openResult} />}
      </div>
    </div>
    {summary.data && <nav className="intelligence-tabs" aria-label="Dashboard sections">
      <a href="#overview">Business Overview</a><a href="#segmentation">Segmentation</a><a href="#growth">Customer Growth</a>
      <a href="#risk">Retention &amp; Risk</a><a href="#forecasts">Forecasts</a><a href="#revenue">Revenue</a>
      <Link to={`/advanced-results?result=${encodeURIComponent(id)}`}>Detailed insights and reports</Link>
    </nav>}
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
          <div className="clean-analysis-metrics intelligence-kpis" id="overview">
            <Metric title="Customers" value={count(kpis?.unique_customers ?? numeric(stats?.customers))} />
            <Metric title="Purchases" value={count(kpis?.completed_purchases ?? numeric(stats?.verified_purchases))} />
            <Metric title="Repeat purchase rate" value={kpis?.repeat_purchase_rate.value == null ? '' : percent(kpis.repeat_purchase_rate.value * 100)} />
            {monetary.length ? monetary.map((item) =>
              <Metric key={item.currency} title={`Gross revenue (${item.currency})`} value={money(item.gross_purchase_revenue, item.currency)} />)
              : null}
            {monetary.length === 1 && monetary[0].average_transaction_value != null &&
              <Metric title="Average order value" value={money(monetary[0].average_transaction_value, monetary[0].currency)} />}
          </div>
          <div className="intelligence-panel intelligence-segmentation" id="segmentation">
            <Panel title="Customer Segmentation">
              {sizes.length ? <><Segments sizes={sizes} profiles={profiles} />
                {typeof segmentation.data?.assigned === 'number' && typeof segmentation.data?.population === 'number' &&
                  <p className="intelligence-note">{count(segmentation.data.assigned)} of {count(segmentation.data.population)} customers assigned</p>}</>
                : <p className="intelligence-note">No segment assignments were saved for this run.</p>}
            </Panel>
          </div>
          <div className="intelligence-panel intelligence-risk" id="risk">
            <Panel title="Retention &amp; Purchase Risk">
              {historicalRisk.status ? <HistoricalPurchaseRisk key={id} id={id} result={historicalRisk} additional={riskHorizons} /> :
                summary.data && <p>No approved forecasts were saved for this run.</p>}
            </Panel>
          </div>
          <div className="intelligence-panel intelligence-growth" id="growth">
          {months.some((month) => month.active != null || month.returning != null) ? <Panel title="Customer Growth & Retention">
            <div className="clean-analysis-chart" role="img" aria-label="Active and returning customers by month">
              <ResponsiveContainer><LineChart data={months} accessibilityLayer>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="month" minTickGap={24} /><YAxis allowDecimals={false} width={56} />
                <Tooltip /><Legend />
                <Line dataKey="active" name="Active customers" stroke="#3072eb" strokeWidth={2} connectNulls={false} isAnimationActive={false} />
                <Line dataKey="returning" name="Returning customers" stroke="#8153df" strokeWidth={2} connectNulls={false} isAnimationActive={false} />
              </LineChart></ResponsiveContainer>
            </div>
          </Panel> : <Panel title="Customer Growth"><p className="intelligence-note">Monthly trends are unavailable for this run.</p></Panel>}
          </div>
          <div className="intelligence-panel intelligence-cohorts">
          {repeatCohorts.length > 0 && <Panel title="Do newly observed buyers return within 30 days?">
            <div className="clean-analysis-chart" role="img" aria-label="30-day first-to-second purchase conversion by month">
              <ResponsiveContainer><BarChart data={repeatCohorts} accessibilityLayer>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="month" minTickGap={24} /><YAxis domain={[0, 100]} width={56} tickFormatter={percent} />
                <Tooltip formatter={(value: number) => percent(value)} />
                <Bar dataKey="returnRate" name="Returned within 30 days" fill="#587f69" radius={[3, 3, 0, 0]} isAnimationActive={false} />
              </BarChart></ResponsiveContainer>
            </div>
          </Panel>}
          </div>
          <div className="intelligence-panel intelligence-revenue" id="revenue"><Panel title="Revenue Intelligence">
            {!monetary.length && stats?.monetary_kpis?.unavailable_reason && <p>{stats.monetary_kpis.unavailable_reason}</p>}
            {monetary.length > 0 && <RevenueChart key={id} currencies={monetary.map((item) => item.currency)} months={stats?.monthly_revenue_trends ?? []} />}
          </Panel></div>
          <div className="intelligence-panel intelligence-insights"><Panel title="Key Business Insights">
            {frequentBuyers !== null && <Metric title="Customers with three or more purchases" value={count(frequentBuyers)} />}
            {observations.length > 0 && <ul>{observations.map((text) => <li key={text}>{text}</li>)}</ul>}
          </Panel></div>
          <div className="intelligence-panel intelligence-forecasts" id="forecasts">
            <Panel title="Purchase &amp; Revenue Forecasts">
              {forecasts.length > 0 ? <Predictions key={id} id={id} scopes={forecasts} />
                : <p className="intelligence-note"><Clock size={15} aria-hidden="true" /> Purchase-date and revenue forecasts require a reviewed model and source evidence.</p>}
            </Panel>
          </div>
        </>}
  </div>;
}
