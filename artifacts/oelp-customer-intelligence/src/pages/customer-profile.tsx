import type { Phase10CustomerProfileResponse } from '@workspace/api-client-react';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';

const titleBySection: Record<string, string> = {
  behavior: 'Behavioral changes',
  reliability: 'Prediction reliability',
  explainability: 'Prediction explanations',
  trajectories: 'Purchase trajectory',
  lifecycle: 'Customer lifecycle',
  functional: 'Functional trajectory and cluster',
};

type Scope = { output: string; horizon_days: number; currency: string | null };
type ForecastRow = Phase10CustomerProfileResponse['forecasts'][number] & Scope & { estimand?: string };
function isForecastRow(row: Phase10CustomerProfileResponse['forecasts'][number]): row is ForecastRow {
  return typeof row.output === 'string' && typeof row.horizon_days === 'number'
    && (row.currency === null || typeof row.currency === 'string')
    && (row.estimand === undefined || typeof row.estimand === 'string');
}
type Fields = ReadonlyArray<readonly [string, unknown]>;

const text = (value: unknown) => typeof value === 'string' ? value : null;
const number = (value: unknown) => typeof value === 'number' && Number.isFinite(value) ? value : null;
const object = (value: unknown): Record<string, unknown> => value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {};
const objects = (value: unknown) => Array.isArray(value) ? value.map(object) : [];
const date = (value: unknown) => text(value)?.replace('T00:00:00Z', '') ?? null;
const percent = (value: unknown) => typeof value === 'number' && Number.isFinite(value) ? (value * 100).toFixed(1) + '%' : null;
const pretty = (value: string) => value.replaceAll('_', ' ');

function label(value: unknown) {
  if (value === true) return 'Yes';
  if (value === false) return 'No';
  return text(value) ?? number(value) ?? 'Unavailable';
}

function Metrics({ fields }: { fields: Fields }) {
  return <dl>{fields.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{label(value)}</dd></div>)}</dl>;
}

function Limitations({ values }: { values: unknown }) {
  const limitations = Array.isArray(values) ? values.filter((item): item is string => typeof item === 'string') : [];
  return limitations.length ? <ul aria-label="Evidence limitations">{[...new Set(limitations)].map((item) => <li key={item}>{item}</li>)}</ul> : null;
}

export function customerSectionTitle(section: string) {
  return titleBySection[section] ?? pretty(section);
}

function ProfileRecord({ section, row }: { section: string; row: Record<string, unknown> }) {
  if (section === 'behavior') {
    return <><Metrics fields={[
      ['Change direction', row.direction], ['Elapsed wait (days)', row.elapsed_wait_days], ['Cadence (days)', row.cadence_days],
      ['Cadence reference', row.cadence_reference], ['Completed intervals', row.completed_intervals],
      ['Purchase rate change', row.rate_change], ['Relative rate change', percent(row.rate_fraction_change)],
    ]} /><Limitations values={row.limitations} /></>;
  }
  if (section === 'reliability') {
    return <><Metrics fields={[
      ['Forecast horizon (days)', row.days], ['Release status', row.availability], ['Model scope', row.actual_model_scope],
      ['Completed history intervals', row.history_intervals], ['Fallback used', row.fallback],
    ]} /><Limitations values={row.warnings} /></>;
  }
  if (section === 'explainability') {
    const contributions = objects(object(row.hazard).contributions);
    return <><Metrics fields={[
      ['Forecast horizon (days)', row.horizon], ['Model scope', row.actual_model_scope],
      ['Calibrated purchase probability', percent(row.calibrated_probability)],
    ]} />
      {contributions.length ? <div className="ci-table-wrap" role="region" tabIndex={0} aria-label="Saved model contributions"><table>
        <thead><tr><th scope="col">Feature</th><th scope="col">Observed input</th><th scope="col">Log-odds contribution</th></tr></thead>
        <tbody>{contributions.map((factor, index) => <tr key={index}><th scope="row">{label(factor.feature)}</th><td>{label(factor.original_input)}</td><td>{label(factor.effect)}</td></tr>)}</tbody>
      </table></div> : <p>No individual hazard contribution was released.</p>}
      <Limitations values={row.limitations} /></>;
  }
  if (section === 'trajectories') {
    const bins = objects(row.bins).map((bin, index) => ({
      index: index + 1, date: date(object(bin.interval).start), purchases: number(bin.count), coverage: label(bin.mask),
    }));
    return <><Metrics fields={[
      ['First observed purchase', date(row.first_observed)], ['Supported bins', row.support], ['Trajectory eligible', row.eligible],
      ['Purchase-rate slope', row.slope], ['Purchase-rate variability', row.variability],
      ['Recent minus reference purchase rate', row.recent_minus_reference],
    ]} />
      {bins.length ? <>
        {bins.some((bin) => bin.purchases !== null) && <div style={{ width: '100%', minWidth: 0, height: 190 }} aria-hidden="true">
          <ResponsiveContainer><LineChart data={bins} margin={{ top: 10, right: 12, bottom: 8, left: 0 }}>
            <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="index" /><YAxis allowDecimals={false} /><Tooltip />
            <Line dataKey="purchases" name="Observed purchases" stroke="#356854" isAnimationActive={false} />
          </LineChart></ResponsiveContainer>
        </div>}
        <div className="ci-table-wrap" role="region" tabIndex={0} aria-label="Purchase counts and observation coverage"><table>
          <thead><tr><th scope="col">Bin</th><th scope="col">Start</th><th scope="col">Purchases</th><th scope="col">Observation status</th></tr></thead>
          <tbody>{bins.map((bin) => <tr key={bin.index}><th scope="row">{bin.index}</th><td>{label(bin.date)}</td><td>{label(bin.purchases)}</td><td>{pretty(String(bin.coverage))}</td></tr>)}</tbody>
        </table></div>
      </> : <p>No trajectory bins were released.</p>}</>;
  }
  if (section === 'lifecycle') {
    return <Metrics fields={[
      ['Prior stage', row.source], ['Next stage', row.destination], ['From', date(row.start_cutoff)], ['To', date(row.end_cutoff)],
    ]} />;
  }
  if (section === 'functional') {
    return <Metrics fields={[
      ['Trajectory cluster', row.cluster_id], ['Reconstruction RMSE', row.reconstruction_rmse],
      ['Component scores', Array.isArray(row.scores) ? row.scores.filter((value) => number(value) !== null).join(', ') : null],
      ['Unsupported reason', row.unsupported_reason],
    ]} />;
  }
  return null;
}

export function hasCustomerSectionView(section: string) {
  return Object.hasOwn(titleBySection, section);
}

export function ProfileRecords({ section, rows }: { section: string; rows: Array<Record<string, unknown>> }) {
  if (!titleBySection[section]) return null;
  return <div>{rows.map((row, index) => <ProfileRecord key={index} section={section} row={row} />)}</div>;
}

const forecastLabels: Record<string, string> = {
  purchase_clock: 'Purchase clock',
  purchase_probability: 'Purchase probability',
  stochastic_retention: 'Stochastic retention',
  purchase_window: 'Conditional purchase window',
  median_purchase_date: 'Median purchase date',
  conditional_spending: 'Conditional spending',
  unconditional_revenue: 'Expected gross revenue',
  next_order: 'Conditional next-order spending',
};

function forecastDisplay(row: ForecastRow | undefined) {
  if (!row || row.value == null) return 'Unavailable';
  const info = object(row.value);
  if (row.output === 'purchase_clock') {
    const points = objects(info.points);
    const last = points.at(-1);
    const value = last ? percent(last.cumulative_purchase_probability) : null;
    return value === null ? 'Unavailable' : value + ' cumulative purchase probability';
  }
  if (row.output === 'purchase_window') {
    const lower = date(info.lower);
    const upper = date(info.upper);
    return lower && upper ? lower + ' to ' + upper : 'Unavailable';
  }
  if (row.output === 'stochastic_retention') {
    const value = percent(info.estimate);
    return value ? value + (typeof info.estimand === 'string' ? ' · ' + pretty(info.estimand) : '') : 'Unavailable';
  }
  if (row.output === 'purchase_probability') return percent(row.value) ?? 'Unavailable';
  const value = text(row.value) ?? number(row.value);
  return value === null ? 'Unavailable' : row.currency ? row.currency + ' ' + value : String(value);
}

export function ProfileForecasts({ forecasts, scopes }: { forecasts: Phase10CustomerProfileResponse['forecasts']; scopes: Scope[] }) {
  const scopeKey = (scope: Scope) => JSON.stringify([scope.output, scope.horizon_days, scope.currency]);
  const delivered = forecasts.filter(isForecastRow);
  const rows = new Map(delivered.map((row) => [scopeKey(row), row]));
  const covered = new Map(scopes.map((scope) => [scopeKey(scope), scope]));
  for (const row of delivered) covered.set(scopeKey(row), row);

  return <section className="ci-profile-section">
    <h4>Saved customer forecasts</h4>
    {covered.size ? <div className="ci-table-wrap" role="region" tabIndex={0} aria-label="Saved forecast outputs by horizon"><table>
      <thead><tr><th scope="col">Output</th><th scope="col">Horizon</th><th scope="col">Estimate</th><th scope="col">Estimand and limitations</th></tr></thead>
      <tbody>{Array.from(covered, ([key, scope]) => {
        const row = rows.get(key);
        return <tr key={key}>
          <th scope="row">{forecastLabels[scope.output] ?? pretty(scope.output)}</th>
          <td>{scope.horizon_days} days</td>
          <td>{forecastDisplay(row)}</td>
          <td>{row?.estimand ? pretty(row.estimand) : 'No estimate was delivered'}<Limitations values={row?.limitations} /></td>
        </tr>;
      })}</tbody>
    </table></div> : <p>No customer forecast scope was released for this result.</p>}
  </section>;
}
