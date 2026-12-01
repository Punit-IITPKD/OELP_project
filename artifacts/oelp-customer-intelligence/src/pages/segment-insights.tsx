
import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Bar, BarChart, CartesianGrid, Cell, Legend, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis, ZAxis } from 'recharts';
import { pagePhase10Directory, pagePhase10Section } from '@workspace/api-client-react';
import { Panel } from '../components/app-shared';

type Row = Record<string, unknown>;
type Page = { rows: Row[]; continuation?: string | null };
type Horizon = 30 | 60 | 90;
export type SegmentSize = { id: string; segment: string; customers: number };
export type SegmentCentre = { segment: string; recency: number; frequency: number; gross?: number };
export type SegmentComparison = SegmentSize & { share: number; revenueShare: number | null; gross?: string | null; profile?: SegmentCentre };
type Customer = { id: string; unassignedReason?: string; segment: string | null; recency?: number; frequency: number; gross?: string; currency?: string };
type Profile = { meanRecency?: number; medianRecency?: number; meanFrequency?: number; medianFrequency?: number; repeatRate?: number };

export const segmentColors = ['#3072eb', '#8153df', '#197f69', '#ae5267', '#677532'];
const unassignedColor = '#c56a18';
const days = 86_400_000;
const riskBands = ['0–20%', '20–40%', '40–60%', '60–80%', '80–100%'];
const riskColors = ['#3072eb', '#54a49a', '#b6a33e', '#dd8a36', '#b22945'];
const horizonOptions = [30, 60, 90] as const;
const formatter = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 });
const num = (value: unknown) => typeof value === 'number' && Number.isFinite(value) ? value : undefined;
const str = (value: unknown) => typeof value === 'string' ? value : undefined;
const display = (value: number | undefined) => value == null ? '—' : formatter.format(value);
const pct = (value: number | undefined) => value == null ? '—' : `${display(value * 100)}%`;
const cash = (gross?: string | number | null, currency?: string | null) => {
  if (gross == null || !currency || !Number.isFinite(Number(gross))) return '—';
  try { return new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(Number(gross)); }
  catch { return `${display(Number(gross))} ${currency}`; }
};

async function collect(fetchPage: (continuation?: string) => Promise<Page>) {
  const rows: Row[] = [];
  const seen = new Set<string>();
  let next: string | undefined;
  do {
    const page = await fetchPage(next);
    rows.push(...page.rows);
    next = page.continuation ?? undefined;
    if (next && seen.has(next)) throw new Error('Repeated result continuation');
    if (next) seen.add(next);
  } while (next);
  return rows;
}

const mean = (values: number[]) => values.length ? values.reduce((total, value) => total + value, 0) / values.length : undefined;
const median = (values: number[]) => {
  if (!values.length) return undefined;
  const sorted = [...values].sort((a, b) => a - b);
  const half = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[half] : (sorted[half - 1] + sorted[half]) / 2;
};

export function summarizeSegmentRisk(customers: Customer[], predictions: Row[]) {
  const eligible = customers.filter((customer) => customer.frequency > 1);
  const probabilities = new Map(predictions.flatMap((row) => {
    const id = str(row.customer_id);
    const p = num(row.probability_no_purchase);
    const count = num(row.historical_purchase_count);
    return id && p != null && p >= 0 && p <= 1 && count != null && count > 1 ? [[id, p] as const] : [];
  }));
  const scores = eligible.flatMap(({ id }) => probabilities.has(id) ? [probabilities.get(id)!] : []);
  const bands = [0, 0, 0, 0, 0];
  for (const p of scores) bands[Math.min(4, Math.floor(p * 5))] += 1;
  return { eligible: eligible.length, scored: scores.length, average: mean(scores),
    expected: scores.length ? scores.reduce((total, p) => total + 1 - p, 0) : undefined,
    high: bands[4], bands: bands.map((n) => scores.length ? n * 100 / scores.length : undefined) };
}

export function useSegmentEvidence(id: string, enabled: boolean, cutoff: unknown) {
  const query = useQuery({
    queryKey: ['segmentation-population', id],
    enabled,
    retry: false,
    staleTime: Infinity,
    queryFn: ({ signal }) => collect((continuation) => pagePhase10Directory(id, { limit: 200, continuation }, { signal })),
  });
  const points = useMemo(() => (query.data ?? []).flatMap((row): Customer[] => {
    const customer = str(row.customer_id);
    const frequency = num(row.observed_purchase_count);
    if (!customer || frequency == null) return [];
    const elapsed = (Date.parse(str(cutoff) ?? '') - Date.parse(str(row.last_observed_purchase) ?? '')) / days;
    return [{ id: customer, segment: str(row.segment) ?? null, frequency,
      recency: num(row.recency_days) ?? (Number.isFinite(elapsed) && elapsed >= 0 ? elapsed : undefined),
      currency: str(row.value_currency), gross: str(row.observed_gross), unassignedReason: str(row.unassigned_reason) }];
  }), [query.data, cutoff]);
  const grouped = useMemo(() => {
    const groups = new Map<string | null, Customer[]>();
    for (const customer of points) {
      const group = groups.get(customer.segment) ?? [];
      group.push(customer);
      groups.set(customer.segment, group);
    }
    return groups;
  }, [points]);
  return { points, grouped, loading: query.isFetching, failed: query.isError };
}

function describe(customers: Customer[]): Profile {
  const recency = customers.flatMap(({ recency }) => recency == null ? [] : [recency]);
  const frequencies = customers.map(({ frequency }) => frequency);
  return { meanRecency: mean(recency), medianRecency: median(recency), meanFrequency: mean(frequencies),
    medianFrequency: median(frequencies), repeatRate: customers.length ? frequencies.filter((n) => n > 1).length / customers.length : undefined };
}

export function describeSegment(customers: Customer[], population: Customer[], grossPerCustomer?: number, peerGross?: number,
                                centre?: SegmentCentre, typicalCentre?: SegmentCentre) {
  const profile = describe(customers);
  const typical = describe(population);
  const early = (profile.meanRecency ?? centre?.recency ?? Infinity) <= (typical.meanRecency ?? typicalCentre?.recency ?? Infinity);
  const frequent = (profile.meanFrequency ?? centre?.frequency ?? 0) >= (typical.meanFrequency ?? typicalCentre?.frequency ?? 0);
  const higherValue = grossPerCustomer != null && peerGross != null && grossPerCustomer > peerGross;
  const name = higherValue
    ? frequent ? `${early ? 'Recently Active' : 'Less Recent'} High-Value Buyers` : `${early ? 'Recent' : 'Less Recent'} Occasional High-Spending Buyers`
    : `${early ? 'Recently Active' : 'Less Recent'} ${frequent ? 'Frequent' : 'Infrequent'} Buyers`;
  const action = early
    ? frequent ? 'Consider loyalty benefits and relevant cross-sells.' : 'Consider a second-purchase follow-up or product recommendation.'
    : frequent ? 'Review these historically frequent buyers for a win-back campaign.' : 'Test a low-cost re-engagement message before offering incentives.';
  return { ...profile, name, action };
}

function CustomerTooltip({ active, payload }: { active?: boolean; payload?: { payload?: Row }[] }) {
  const row = payload?.[0]?.payload;
  if (!active || !row) return null;
  return <div style={{ background: '#fff', color: '#203b34', border: '1px solid #c4ccc7', padding: 8 }}>
    <strong>{str(row.id) ?? 'Fitted cluster centre'}</strong>
    <div>Recency {display(num(row.recency))} days</div>
    <div>Purchase frequency {display(num(row.frequency))}</div>
    {row.gross != null && <div>Measured gross {cash(str(row.gross), str(row.currency))}</div>}
  </div>;
}

export function SegmentInsights({ id, comparison, evidence, currency, projection, risk }: {
  id: string; comparison: SegmentComparison[]; evidence: ReturnType<typeof useSegmentEvidence>;
  currency?: string | null; projection: Row; risk: Row[];
}) {
  const available = horizonOptions.filter((horizon) => risk.some((row) => row.horizon_days === horizon && row.status === 'available'));
  const [selected, setSelected] = useState<Horizon>(60);
  const horizon = available.includes(selected) ? selected : available[0];
  const primary = risk[0]?.horizon_days;
  const scores = useQuery({
    queryKey: ['segmentation-scores', id, horizon],
    enabled: horizon != null,
    retry: false,
    staleTime: Infinity,
    queryFn: async ({ signal }) => {
      const rows = await collect((continuation) => pagePhase10Section(id, 'statistics', {
        limit: 200, continuation, ...(horizon && horizon !== primary ? { horizon_days: horizon } : {}),
      }, { signal }));
      const expected = num(risk.find((row) => row.horizon_days === horizon)?.scored_customers);
      if (expected != null && expected !== rows.length) throw new Error('Incomplete saved predictions');
      return rows;
    },
  });
  const predictions = scores.data ?? [];
  const predictedMoney = new Map(predictions.map((row) => [str(row.customer_id), row]));
  const cohorts = comparison.map((segment, i) => {
    const points = evidence.grouped.get(segment.id) ?? [];
    return { ...segment, color: segmentColors[i % segmentColors.length], points, profileStats: describe(points),
      riskStats: summarizeSegmentRisk(points, predictions), grossPerCustomer: segment.gross == null ? undefined : Number(segment.gross) / segment.customers };
  });
  const unassigned = evidence.grouped.get(null) ?? [];
  const riskData = cohorts.filter((row) => row.riskStats.scored > 0)
    .map((row) => ({ segment: row.segment, ...Object.fromEntries(riskBands.map((band, i) => [band, row.riskStats.bands[i]])) }));
  const evaluation = Array.isArray(projection.candidates) ? (projection.candidates as Row[]).find((row) => row.k === cohorts.length) : undefined;
  const research = projection.methodology === 'notebook05_rfm';
  const ready = !evidence.loading && !evidence.failed && cohorts.every((row) => row.points.length === row.customers);
  const riskReady = ready && scores.isSuccess;
  const highestRisk = riskReady ? [...cohorts].filter((row) => row.riskStats.average != null)
    .sort((a, b) => (b.riskStats.average ?? 0) - (a.riskStats.average ?? 0))[0] : undefined;
  const pointWithMoney = (point: Customer) => {
    const row = predictedMoney.get(point.id);
    return { ...point, gross: point.gross ?? str(row?.observed_gross), currency: point.currency ?? str(row?.value_currency) };
  };
  return <>
    <Panel title="Customer recency and purchase frequency">
      {evidence.loading && <p role="status">Loading saved customer points…</p>}
      {evidence.failed && <p role="alert">Saved customer points could not be loaded.</p>}
      {!evidence.loading && !evidence.failed && !ready && <p role="alert">Saved customer points did not reconcile with segment counts.</p>}
      <div className="clean-analysis-chart" role="img" aria-label="Segment assignments and fitted cluster centres by recency and purchase frequency">
        <ResponsiveContainer><ScatterChart margin={{ top: 10, right: 14, left: 10, bottom: 35 }} accessibilityLayer>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis dataKey="recency" type="number" name="Recency" label={{ value: 'Recency (days)', position: 'insideBottom', offset: -10 }} />
          <YAxis dataKey="frequency" type="number" name="Purchase frequency" width={58} label={{ value: 'Purchase frequency', angle: -90, position: 'insideLeft' }} />
          <ZAxis dataKey="size" type="number" range={[16, 190]} domain={[1, 12]} />
          <Tooltip content={<CustomerTooltip />} />
          <Legend />
          {cohorts.map((row) => <Scatter key={row.id} name={row.segment}
            data={row.points.filter((point) => point.recency != null).map((point) => ({ ...pointWithMoney(point), size: 1 }))}
            fill={row.color} fillOpacity={0.35} isAnimationActive={false} />)}
          {unassigned.length > 0 && <Scatter name="Unassigned" data={unassigned.filter((row) => row.recency != null).map((row) => ({ ...pointWithMoney(row), size: 3 }))}
            fill={unassignedColor} fillOpacity={0.65} isAnimationActive={false} />}
          <Scatter name="Fitted cluster centres" shape="diamond" data={cohorts.flatMap((row) => row.profile ? [{ ...row.profile, size: 12, color: row.color }] : [])}
            stroke="#172a25" strokeWidth={2} isAnimationActive={false}>
            {cohorts.filter((row) => row.profile).map((row) => <Cell key={row.id} fill={row.color} />)}
          </Scatter>
        </ScatterChart></ResponsiveContainer>
      </div>
      {unassigned.length > 0 && <details><summary>Unassigned customers ({display(unassigned.length)})</summary>
        <div className="ci-table-wrap"><table><thead><tr><th>CustomerID</th><th>Reason</th></tr></thead>
          <tbody>{unassigned.map((row) => <tr key={row.id}><th scope="row">{row.id}</th><td>{row.unassignedReason ?? (projection.mode === 'RF' ? 'Outside the saved distance threshold' : 'No individual reason recorded')}</td></tr>)}</tbody></table></div>
      </details>}
    </Panel>
    <Panel title="Retention risk by customer segment">
      {horizon == null ? <p>Saved repeat-customer risk scores are unavailable for this comparison.</p> : <>
        <label>Retention horizon <select value={horizon} onChange={(event) => setSelected(Number(event.target.value) as Horizon)}>
          {available.map((option) => <option key={option} value={option}>{option} days</option>)}
        </select></label>
        <p>Risk bands use scored repeat customers as the denominator. High risk starts at 80% non-purchase probability.</p>
        {(scores.isFetching || evidence.loading) && <p role="status">Loading saved segment scores…</p>}
        {scores.isError && <p role="alert">Saved retention scores could not be reconciled.</p>}
        {highestRisk && <p><strong>{highestRisk.segment}</strong> has the highest average non-purchase probability
          ({pct(highestRisk.riskStats.average)} across {display(highestRisk.riskStats.scored)} scored repeat customers).</p>}
        {riskReady && riskData.length > 0 && <div className="clean-analysis-chart" role="img" aria-label="Stacked non-purchase risk bands by segment">
          <ResponsiveContainer><BarChart data={riskData} accessibilityLayer>
            <XAxis dataKey="segment" interval={0} height={50} tick={{ fontSize: 10 }} /><YAxis domain={[0, 100]} tickFormatter={(value) => `${value}%`} />
            <Tooltip formatter={(value: number) => `${display(value)}%`} /><Legend />
            {riskBands.map((band, i) => <Bar key={band} dataKey={band} stackId="risk" fill={riskColors[i]} isAnimationActive={false} />)}
          </BarChart></ResponsiveContainer>
        </div>}
        {riskReady && riskData.length === 0 && <p>No repeat-customer scores matched the assigned segments.</p>}
      </>}
    </Panel>
    <Panel title="Segment comparison">
      <div className="ci-table-wrap" tabIndex={0} role="region" aria-label="Segment comparison">
        <table><thead><tr>{['Segment', 'Assigned customers', 'Mean recency (days)', 'Median recency (days)', 'Mean purchases',
          'Median purchases', 'Repeat-purchase rate', 'Measured gross', 'Revenue share', 'Measured revenue per customer',
          'Eligible repeat customers', 'Scored repeat customers', 'Average non-purchase probability', 'Expected returning customers',
          'High-risk customers'].map((title) => <th key={title} scope="col">{title}</th>)}</tr></thead>
          <tbody>{cohorts.map((row) => {
            const stats = ready ? row.profileStats : {};
            const predictions = riskReady ? row.riskStats : undefined;
            return <tr key={row.id}><th scope="row">{row.segment}</th><td>{display(row.customers)}</td>
              <td>{display(stats.meanRecency)}</td><td>{display(stats.medianRecency)}</td>
              <td>{display(stats.meanFrequency)}</td><td>{display(stats.medianFrequency)}</td><td>{pct(stats.repeatRate)}</td>
              <td>{cash(row.gross, currency)}</td><td>{pct(row.revenueShare == null ? undefined : row.revenueShare / 100)}</td>
              <td>{cash(row.grossPerCustomer, currency)}</td><td>{ready ? display(row.riskStats.eligible) : '—'}</td>
              <td>{display(predictions?.scored)}</td><td>{pct(predictions?.average)}</td>
              <td>{display(predictions?.expected)}</td><td>{predictions?.scored ? display(predictions.high) : '—'}</td></tr>;
          })}</tbody>
        </table>
      </div>
      {ready && <ul>{cohorts.map((row) => {
        const profile = describeSegment(row.points, evidence.points);
        return <li key={row.id}><strong>{row.segment}.</strong> Typical customer last purchased {display(profile.medianRecency)} days ago
          and made {display(profile.medianFrequency)} purchases. {pct(profile.repeatRate)} purchased more than once.
          {row.revenueShare == null ? '' : ` This segment accounts for ${display(row.revenueShare)}% of measured gross.`}
          {riskReady && row.riskStats.scored > 0 ? ` ${display(row.riskStats.high)} of ${display(row.riskStats.scored)} scored repeat customers are high risk.` : ''}
          {' '}{profile.action}</li>;
      })}</ul>}
    </Panel>
    <details><summary>How customer segments were created</summary>
      <p>{research ? 'K-means with two clusters fixed by the Notebook 05 methodology.' :
        `Mini-batch K-means selected ${cohorts.length} clusters from candidates that met population and stability requirements.`}
        {' '}{projection.mode === 'RFM' ? 'Recency, frequency and measured gross purchase value (RFM).' : 'Recency and frequency (RF).'}
        {' '}The inputs use log(1 + value) followed by {research ? 'standard scaling' : 'robust scaling'}.</p>
      {evaluation && <p>Silhouette {display(num(evaluation.silhouette))} · Davies–Bouldin {display(num(evaluation.davies_bouldin))} · Stability (adjusted Rand) {display(num(evaluation.stability))}</p>}
      {!research && <p>Candidate selection balanced silhouette, stability and the Davies–Bouldin score, with a penalty for extra clusters.</p>}
      <div className="ci-table-wrap"><table><caption>Fitted cluster centres</caption><thead><tr><th>Segment</th><th>Recency (days)</th><th>Purchase frequency</th>{projection.mode === 'RFM' && <th>Gross purchase value</th>}</tr></thead>
        <tbody>{cohorts.map((row) => <tr key={row.id}><th scope="row">{row.segment}</th><td>{display(row.profile?.recency)}</td><td>{display(row.profile?.frequency)}</td>{projection.mode === 'RFM' && <td>{cash(row.profile?.gross, str(projection.currency))}</td>}</tr>)}</tbody></table></div>
    </details>
  </>;
}
