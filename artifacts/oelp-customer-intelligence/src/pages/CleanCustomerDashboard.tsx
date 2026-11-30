import { useState } from 'react';
import { useQueries, useQuery } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import {
  pagePhase10Directory, pagePhase10Forecasts, pagePhase10Section, useGetPhase10Result, useGetPhase10Section, useListPhase10Results,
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
  return <div className="clean-analysis-metric"><span>{title}</span><strong>{value}</strong></div>;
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
      <Metric title="Customers in historical validation" value={count(numeric(selected.validation_customers))} />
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
    </details>}
    {bands.length > 0 && <div className="clean-analysis-chart" role="img" aria-label={`Customers by ${selected.horizon_days ?? 60}-day non-purchase risk`}>
      <ResponsiveContainer><BarChart data={bands} accessibilityLayer>
        <CartesianGrid strokeDasharray="3 3" vertical={false} />
        <XAxis dataKey="range" /><YAxis allowDecimals={false} width={56} /><Tooltip />
        <Bar dataKey="customers" name="Customers" fill="#526b91" radius={[3, 3, 0, 0]} />
      </BarChart></ResponsiveContainer>
    </div>}
    </>}
    <h3>Customers ranked by {valueText(result.horizon_days) || '60'}-day non-purchase risk</h3>
    {scores.isLoading && <p role="status">Loading customer scores…</p>}
    {scores.isError && <p role="alert">Customer scores could not be loaded.</p>}
    {(scores.data?.rows.length ?? 0) > 0 && <div className="ci-table-wrap"><table>
      <thead><tr><th scope="col">Workspace customer ID</th><th scope="col">{valueText(result.horizon_days) || '60'}-day risk</th>
        {extraColumns.map((item) => <th scope="col" key={valueText(item.horizon_days)}>{valueText(item.horizon_days)}-day risk</th>)}
        <th scope="col">Past purchases</th></tr></thead>
      <tbody>{scores.data?.rows.map((row) => <tr key={valueText(row.customer_id)}>
        <th scope="row">{valueText(row.customer_id)}</th>
        <td>{typeof row.probability_no_purchase === 'number' ? percent(row.probability_no_purchase * 100) : ''}</td>
        {extraColumns.map((item) => {
          const horizon = valueText(item.horizon_days);
          const probability = numeric(row[`probability_no_purchase_${horizon}d`]);
          return <td key={horizon}>{probability == null ? '' : percent(probability * 100)}</td>;
        })}
        <td>{count(numeric(row.historical_purchase_count))}</td>
      </tr>)}</tbody>
    </table></div>}
    {continuation && <button type="button" className="button secondary" onClick={() => setContinuation(null)}>Back to highest risk</button>}
    {scores.data?.continuation && <button type="button" className="button secondary"
      onClick={() => setContinuation(scores.data!.continuation ?? null)}>Next customers</button>}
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
    typeof value === 'number' ? [{ segment: revenueBySegment.get(id)?.label ?? `Segment ${index + 1}`, customers: value }] : []);
  const months = (stats?.monthly_customer_trends ?? []).map((month) => ({
    month: month.month,
    active: month.status === 'unavailable' ? null : month.active_customers,
    returning: month.status === 'unavailable' ? null : month.returning_customers,
  }));

  return <div className="content clean-analysis">
    <div className="clean-analysis-heading">
      <h1>Customer dashboard</h1>
      {summary.data && <Link className="button secondary" to={`/advanced-results?result=${encodeURIComponent(id)}`}>
        Detailed insights and reports
      </Link>}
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
          <div className="clean-analysis-metrics">
            <Metric title="Customers" value={count(kpis?.unique_customers ?? numeric(stats?.customers))} />
            <Metric title="Purchases" value={count(kpis?.completed_purchases ?? numeric(stats?.verified_purchases))} />
            <Metric title="Repeat purchase rate" value={kpis?.repeat_purchase_rate.value == null ? '' : percent(kpis.repeat_purchase_rate.value * 100)} />
            {monetary.length ? monetary.map((item) =>
              <Metric key={item.currency} title={`Gross revenue (${item.currency})`} value={money(item.gross_purchase_revenue, item.currency)} />)
              : null}
          </div>
          {months.some((month) => month.active != null || month.returning != null) && <Panel title="How many customers came back?">
            <div className="clean-analysis-chart" role="img" aria-label="Active and returning customers by month">
              <ResponsiveContainer><LineChart data={months} accessibilityLayer>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="month" minTickGap={24} /><YAxis allowDecimals={false} width={56} />
                <Tooltip /><Legend />
                <Line dataKey="active" name="Active customers" stroke="#526b91" strokeWidth={2} connectNulls={false} />
                <Line dataKey="returning" name="Returning customers" stroke="#587f69" strokeWidth={2} connectNulls={false} />
              </LineChart></ResponsiveContainer>
            </div>
          </Panel>}
          {repeatCohorts.length > 0 && <Panel title="Do newly observed buyers return within 30 days?">
            <div className="clean-analysis-chart" role="img" aria-label="30-day first-to-second purchase conversion by month">
              <ResponsiveContainer><BarChart data={repeatCohorts} accessibilityLayer>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="month" minTickGap={24} /><YAxis domain={[0, 100]} width={56} tickFormatter={percent} />
                <Tooltip formatter={(value: number) => percent(value)} />
                <Bar dataKey="returnRate" name="Returned within 30 days" fill="#587f69" radius={[3, 3, 0, 0]} />
              </BarChart></ResponsiveContainer>
            </div>
          </Panel>}
          {sizes.length > 0 && <Panel title="How are customers grouped?">
            <div className="clean-analysis-chart" role="img" aria-label="Number of customers in each segment">
              <ResponsiveContainer><BarChart data={sizes} accessibilityLayer>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="segment" /><YAxis allowDecimals={false} width={56} /><Tooltip />
                <Bar dataKey="customers" name="Customers" fill="#526b91" radius={[3, 3, 0, 0]} />
              </BarChart></ResponsiveContainer>
            </div>
          </Panel>}
          <Panel title="Revenue">
            {!monetary.length && stats?.monetary_kpis?.unavailable_reason && <p>{stats.monetary_kpis.unavailable_reason}</p>}
            {monetary.length > 0 && <RevenueChart key={id} currencies={monetary.map((item) => item.currency)} months={stats?.monthly_revenue_trends ?? []} />}
          </Panel>
          <Panel title="Data insights">
            {frequentBuyers !== null && <Metric title="Customers with three or more purchases" value={count(frequentBuyers)} />}
            {observations.length > 0 && <ul>{observations.map((text) => <li key={text}>{text}</li>)}</ul>}
          </Panel>
          <Panel title="Predictions">
            {historicalRisk.status ? <HistoricalPurchaseRisk key={id} id={id} result={historicalRisk} additional={riskHorizons} /> :
              forecasts.length > 0 ? <Predictions key={id} id={id} scopes={forecasts} />
              : summary.data && <p>No approved forecasts were saved for this run.</p>}
          </Panel>
        </>}
  </div>;
}
