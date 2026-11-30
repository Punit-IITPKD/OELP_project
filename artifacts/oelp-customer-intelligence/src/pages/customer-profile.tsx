import type { Phase10CustomerProfileResponse } from '@workspace/api-client-react';
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { FunctionalCurve } from './saved-result-views';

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
const date = (value: unknown) => text(value)?.replace(/T00:00:00(?:Z|\+00:00)$/, '') ?? null;
const percent = (value: unknown) => typeof value === 'number' && Number.isFinite(value) ? (value * 100).toFixed(1) + '%' : null;
const pretty = (value: string) => value.replaceAll('_', ' ');
const amount = (value: unknown, currency: unknown) => text(value) !== null && text(currency) !== null ? `${currency} ${value}` : null;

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
    const periods = [['Reference period', object(row.reference)], ['Recent period', object(row.recent)]] as const;
    return <><Metrics fields={[
      ['Change direction', row.direction], ['Elapsed wait (days)', row.elapsed_wait_days], ['Cadence (days)', row.cadence_days],
      ['Cadence reference', row.cadence_reference], ['Completed intervals', row.completed_intervals],
      ['Purchase rate change', row.rate_change], ['Relative rate change', percent(row.rate_fraction_change)],
    ]} />
      {periods.map(([title, period]) => <div key={title}><h5>{title}</h5><Metrics fields={[
        ['From', date(object(period.interval).start)], ['Until (exclusive)', date(object(period.interval).end_exclusive)],
        ['Observation status', text(period.mask) ? pretty(String(period.mask)) : null], ['Exposed days', period.exposure_days],
        ['Purchases', period.count], ['Purchases per exposed day', period.rate], ['Gross purchase amount', amount(period.gross, period.currency)],
      ]} /></div>)}
      <Limitations values={row.limitations} /></>;
  }
  if (section === 'reliability') {
    return <><Metrics fields={[
      ['Forecast horizon (days)', row.days], ['Release status', row.availability], ['Model scope', row.actual_model_scope],
      ['Completed history intervals', row.history_intervals], ['Fallback used', row.fallback],
    ]} /><Limitations values={row.warnings} /></>;
  }
  if (section === 'explainability') {
    const hazard = object(row.hazard);
    const contributions = objects(hazard.contributions);
    return <><Metrics fields={[
      ['Forecast horizon (days)', row.horizon], ['Model scope', row.actual_model_scope],
      ['Calibrated purchase probability', percent(row.calibrated_probability)],
      ['Hazard day', hazard.day], ['Intercept (log odds)', hazard.intercept], ['Reconstructed hazard (log odds)', hazard.reconstructed_log_odds],
    ]} />
      {contributions.length ? <div className="ci-table-wrap" role="region" tabIndex={0} aria-label="Saved model contributions"><table>
        <thead><tr><th scope="col">Feature</th><th scope="col">Observed input</th><th scope="col">Log-odds contribution</th></tr></thead>
        <tbody>{contributions.map((factor, index) => <tr key={index}><th scope="row">{label(factor.feature)}</th><td>{label(factor.original_input)}</td><td>{label(factor.effect)}</td></tr>)}</tbody>
      </table></div> : <p>No individual hazard contribution was released.</p>}
      {objects(row.monetary).map((target, index) => <div key={index}>
        <h5>{pretty(String(label(target.target)))}</h5>
        <Metrics fields={[
          ['Method', target.method], ['Predicted amount', target.predicted_amount], ['Intercept (log scale)', target.intercept_on_log_scale],
        ]} />
        {objects(target.contributions_on_log_scale).length > 0 && <div className="ci-table-wrap" role="region" tabIndex={0} aria-label="Saved monetary contributions">
          <table><thead><tr><th scope="col">Feature</th><th scope="col">Observed input</th><th scope="col">Contribution on log scale</th></tr></thead>
            <tbody>{objects(target.contributions_on_log_scale).map((factor, item) => <tr key={item}>
              <th scope="row">{label(factor.feature)}</th><td>{label(factor.original_input)}</td><td>{label(factor.effect)}</td>
            </tr>)}</tbody></table>
        </div>}
      </div>)}
      <Limitations values={row.limitations} /></>;
  }
  if (section === 'trajectories') {
    const bins = objects(row.bins).map((bin, index) => ({
      index: index + 1, date: date(object(bin.interval).start), purchases: number(bin.count), coverage: label(bin.mask),
      rate: bin.rate, gross: amount(bin.gross, bin.currency), recency: bin.recency_days, gap: bin.mean_completed_gap_days, exposure: bin.exposure_days,
    }));
    return <><Metrics fields={[
      ['First observed purchase', date(row.first_observed)], ['Supported bins', row.support], ['Trajectory eligible', row.eligible],
      ['Grid alignment', text(row.alignment) ? pretty(String(row.alignment)) : null], ['Days per bin', row.bin_days],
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
          <thead><tr>{['Bin', 'Start', 'Purchases', 'Purchases per exposed day', 'Gross', 'Recency (days)', 'Mean completed gap (days)', 'Exposed days', 'Observation status'].map((name) => <th key={name} scope="col">{name}</th>)}</tr></thead>
          <tbody>{bins.map((bin) => <tr key={bin.index}><th scope="row">{bin.index}</th>{[bin.date, bin.purchases, bin.rate, bin.gross, bin.recency, bin.gap, bin.exposure, pretty(String(bin.coverage))].map((value, index) => <td key={index}>{label(value)}</td>)}</tr>)}</tbody>
        </table></div>
      </> : <p>No trajectory bins were released.</p>}</>;
  }
  if (section === 'lifecycle') {
    return <Metrics fields={[
      ['Prior stage', row.source], ['Next stage', row.destination], ['From', date(row.start_cutoff)], ['To', date(row.end_cutoff)],
    ]} />;
  }
  if (section === 'functional') {
    const reconstruction = object(row.reconstruction);
    return <><Metrics fields={[
      ['Trajectory cluster', row.cluster_id], ['Reconstruction RMSE', row.reconstruction_rmse],
      ['Component scores', Array.isArray(row.scores) ? row.scores.filter((value) => number(value) !== null).join(', ') : null],
      ['Unsupported reason', row.unsupported_reason],
    ]} />
    <FunctionalCurve label="Reconstructed customer trajectory" values={reconstruction.values} grid={reconstruction} representation={reconstruction} /></>;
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
  if (row.output === 'median_purchase_date') return date(value) ?? 'Unavailable';
  return value === null ? 'Unavailable' : row.currency ? row.currency + ' ' + value : String(value);
}

function PurchaseClock({ clocks }: { clocks: ForecastRow[] }) {
  if (!clocks.length) return null;
  return <section aria-label="Customer purchase clock"><h5>Customer purchase clock</h5>
    <p>Each point gives the cumulative probability of a purchase by that day after the forecast reference date. Any conditional date or window assumes a purchase within its supported horizon.</p>
    {clocks.map((row) => {
      const clock = object(row.value);
      const points = objects(clock.points).flatMap((point) => {
        const day = number(point.through_day);
        return day === null ? [] : [{ day, probability: number(point.cumulative_purchase_probability) }];
      });
      return <div key={row.horizon_days}>
        <h6>{row.horizon_days}-day forecast</h6>
        <Metrics fields={[
          ['Last observed purchase', date(clock.last_purchase)], ['Forecast reference date', date(object(clock.window).as_of)],
          ['Elapsed wait (days)', clock.elapsed_days], ['Typical completed gap (days)', clock.typical_completed_gap_days],
          ['Completed gaps', clock.completed_gaps], ['Model scope', clock.model_scope],
        ]} />
        {points.some((point) => point.probability !== null) && <>
          <div style={{ width: '100%', minWidth: 0, height: 210 }} aria-hidden="true">
            <ResponsiveContainer width="100%" height="100%"><LineChart data={points} margin={{ top: 10, right: 15, bottom: 25, left: 0 }}>
              <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="day" type="number" domain={['dataMin', 'dataMax']}
                label={{ value: 'Days after forecast reference date', position: 'insideBottom', offset: -12 }} />
              <YAxis domain={[0, 1]} tickFormatter={(value) => percent(value) ?? ''} />
              <Tooltip formatter={(value) => percent(value) ?? 'Unavailable'} />
              <Line dataKey="probability" name="Cumulative purchase probability" stroke="#2b6652" dot isAnimationActive={false} />
            </LineChart></ResponsiveContainer>
          </div>
          <details><summary>View saved probability points</summary>
            <div className="ci-table-wrap" role="region" tabIndex={0} aria-label={`${row.horizon_days}-day purchase clock points`}><table>
              <thead><tr><th scope="col">Through day</th><th scope="col">Cumulative purchase probability</th></tr></thead>
              <tbody>{points.map((point) => <tr key={point.day}><th scope="row">{point.day}</th><td>{label(percent(point.probability))}</td></tr>)}</tbody>
            </table></div>
          </details>
        </>}
      </div>;
    })}
  </section>;
}

const moneyEstimands = ['conditional_spending', 'unconditional_revenue', 'next_order'];

function MonetaryForecasts({ forecasts }: { forecasts: ForecastRow[] }) {
  const scopes = new Map<string, { label: string; currency: string; values: Array<{ horizon: string; amount: number }> }>();
  for (const row of forecasts) {
    if (!moneyEstimands.includes(row.output) || !row.currency || typeof row.value !== 'string') continue;
    const amount = Number(row.value);
    if (!Number.isFinite(amount)) continue;
    const key = `${row.output}:${row.currency}`;
    if (!scopes.has(key)) scopes.set(key, { label: forecastLabels[row.output], currency: row.currency, values: [] });
    scopes.get(key)?.values.push({ horizon: `${row.horizon_days} days`, amount });
  }
  return [...scopes].map(([key, { label, currency, values }]) => <figure key={key} style={{ margin: '1rem 0', minWidth: 0 }} aria-label={`${label} in ${currency}`}>
    <figcaption>{label} · {currency}</figcaption>
    <div style={{ width: '100%', minWidth: 0, height: 175 }} aria-hidden="true">
      <ResponsiveContainer width="100%" height="100%"><BarChart data={values} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
        <CartesianGrid vertical={false} strokeDasharray="3 3" /><XAxis dataKey="horizon" /><YAxis width={65} />
        <Tooltip formatter={(value) => `${currency} ${value}`} /><Bar name={label} dataKey="amount" fill="#2b6652" isAnimationActive={false} />
      </BarChart></ResponsiveContainer>
    </div>
  </figure>);
}

export function ProfileForecasts({ forecasts, scopes }: { forecasts: Phase10CustomerProfileResponse['forecasts']; scopes: Scope[] }) {
  const scopeKey = (scope: Scope) => JSON.stringify([scope.output, scope.horizon_days, scope.currency]);
  const delivered = forecasts.filter(isForecastRow);
  const rows = new Map(delivered.map((row) => [scopeKey(row), row]));
  const covered = new Map(scopes.map((scope) => [scopeKey(scope), scope]));
  for (const row of delivered) covered.set(scopeKey(row), row);

  return <section className="ci-profile-section">
    <h4>Saved customer forecasts</h4>
    <PurchaseClock clocks={delivered.filter((row) => row.output === 'purchase_clock' && row.value != null)} />
    <MonetaryForecasts forecasts={delivered} />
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
